"""Retrieve hourly NOAA RTMA and MRMS analyses on a shared weather grid."""

from __future__ import annotations

import gzip
import json
import ssl
import tempfile
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import certifi
import numpy as np
import rasterio
from rasterio.transform import array_bounds, from_bounds
from rasterio.warp import Resampling, reproject, transform_bounds
from rasterio.windows import Window
from rasterio.windows import from_bounds as window_from_bounds

from snow_melt_static.input_cache import cache_key, restore, store
from snow_melt_static.raster import NODATA_FLOAT
from snow_melt_static.weather_intervals import WeatherInterval

RTMA = "https://noaa-rtma-pds.s3.amazonaws.com"
MRMS = "https://noaa-mrms-pds.s3.amazonaws.com/CONUS/MultiSensor_QPE_01H_Pass2_00.00"


def _get(url: str, byte_range: tuple[int, int] | None = None) -> bytes | None:
    headers = {"User-Agent": "snow-melt/0.1"}
    if byte_range:
        headers["Range"] = f"bytes={byte_range[0]}-{byte_range[1]}"
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(
            request, timeout=120, context=ssl.create_default_context(cafile=certifi.where())
        ) as response:
            if byte_range and response.status != 206:
                raise OSError(f"Server did not honor byte range for {url}")
            return response.read()
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise


def _temperature_grib(valid: datetime) -> bytes | None:
    base = f"{RTMA}/rtma2p5.{valid:%Y%m%d}/rtma2p5.t{valid:%H}z.2dvaranl_ndfd.grb2_wexp"
    index = _get(base + ".idx")
    if index is None:
        return None
    lines = index.decode("utf-8").splitlines()
    for number, line in enumerate(lines):
        if ":TMP:2 m above ground:" in line:
            if number + 1 >= len(lines):
                raise ValueError("RTMA temperature band has no following offset")
            first = int(line.split(":")[1])
            last = int(lines[number + 1].split(":")[1]) - 1
            return _get(base, (first, last))
    raise ValueError("RTMA index is missing 2 m temperature")


def _precipitation_grib(valid: datetime) -> bytes | None:
    url = (
        f"{MRMS}/{valid:%Y%m%d}/MRMS_MultiSensor_QPE_01H_Pass2_00.00_{valid:%Y%m%d-%H}0000.grib2.gz"
    )
    content = _get(url)
    return gzip.decompress(content) if content is not None else None


def weather_grid(target_path: Path):
    with rasterio.open(target_path) as target:
        bounds, crs = target.bounds, target.crs
    width = max(1, int(np.ceil((bounds.right - bounds.left) / 2500.0)))
    height = max(1, int(np.ceil((bounds.top - bounds.bottom) / 2500.0)))
    return (height, width), from_bounds(*bounds, width, height), crs


def _align(content: bytes, valid: datetime, element: str, shape, transform, crs):
    with tempfile.NamedTemporaryFile(suffix=".grib2") as temporary:
        temporary.write(content)
        temporary.flush()
        with rasterio.open(temporary.name) as source:
            tags = source.tags(1)
            if tags.get("GRIB_ELEMENT") != element or int(tags.get("GRIB_VALID_TIME", "0")) != int(
                valid.timestamp()
            ):
                raise ValueError(f"Unexpected {element} analysis valid time or field")
            expected_unit = "[C]" if element == "TMP" else "[mm]"
            if tags.get("GRIB_UNIT") != expected_unit:
                raise ValueError(f"Unexpected {element} units: {tags.get('GRIB_UNIT')}")
            bounds = transform_bounds(
                crs, source.crs, *array_bounds(*shape, transform), densify_pts=21
            )
            raw_window = window_from_bounds(*bounds, transform=source.transform)
            col = max(0, int(np.floor(raw_window.col_off)) - 2)
            row = max(0, int(np.floor(raw_window.row_off)) - 2)
            right = min(source.width, int(np.ceil(raw_window.col_off + raw_window.width)) + 2)
            bottom = min(source.height, int(np.ceil(raw_window.row_off + raw_window.height)) + 2)
            if right <= col or bottom <= row:
                return None
            window = Window(col, row, right - col, bottom - row)
            values = source.read(1, window=window).astype("float32")
            if element != "TMP":
                values[values < 0] = NODATA_FLOAT
            values[~np.isfinite(values)] = NODATA_FLOAT
            aligned = np.full(shape, NODATA_FLOAT, dtype="float32")
            reproject(
                source=values,
                destination=aligned,
                src_transform=source.window_transform(window),
                src_crs=source.crs,
                src_nodata=NODATA_FLOAT,
                dst_transform=transform,
                dst_crs=crs,
                dst_nodata=NODATA_FLOAT,
                resampling=Resampling.bilinear,
            )
    if np.any(~np.isfinite(aligned) | (aligned == NODATA_FLOAT)):
        return None
    return aligned


def get_analyses(start: datetime, end: datetime, target_path: Path):
    """Return complete hourly fields; missing products are left for forecast fill.

    RTMA at the end of each hour approximates that hour's temperature; MRMS
    provides the preceding hour's accumulation. Partial hours are split later.
    """
    shape, transform, crs = weather_grid(target_path)
    valid = start.astimezone(UTC).replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    valid_times = []
    while valid - timedelta(hours=1) < end:
        valid_times.append(valid)
        valid += timedelta(hours=1)

    grid_key = cache_key("analysis-v1", shape, str(transform), str(crs))

    def read_hour(valid):
        key = f"analysis/{grid_key}/{valid:%Y%m%dT%H}.npz"
        with tempfile.TemporaryDirectory() as staging:
            path = Path(staging) / "analysis.npz"
            if restore(key, path):
                with np.load(path, allow_pickle=False) as data:
                    temp, precip = data["temperature"], data["precipitation"]
                if temp.shape == precip.shape == shape:
                    return WeatherInterval(
                        valid - timedelta(hours=1), valid, valid, "RTMA/MRMS", temp, precip
                    ), True
            result = download_hour(valid)
            if result is not None:
                np.savez_compressed(
                    path, temperature=result.temperature_c, precipitation=result.precipitation_mm
                )
                store(key, path)
            return result, False

    def download_hour(valid):
        precipitation = _precipitation_grib(valid)
        if precipitation is None:
            return None
        temperature = _temperature_grib(valid)
        if temperature is None:
            return None
        temp = _align(temperature, valid, "TMP", shape, transform, crs)
        precip = _align(precipitation, valid, "MultiSensor_QPE_01H_Pass2", shape, transform, crs)
        if temp is None or precip is None:
            return None
        return WeatherInterval(valid - timedelta(hours=1), valid, valid, "RTMA/MRMS", temp, precip)

    with ThreadPoolExecutor(max_workers=2) as executor:
        hours = list(executor.map(read_hour, valid_times))
    result = [item for item, _ in hours if item is not None]
    print(
        json.dumps(
            {
                "event": "snow_analysis_cache",
                "hours_requested": len(hours),
                "cache_hits": sum(hit for _, hit in hours),
                "complete_hours": len(result),
            }
        ),
        flush=True,
    )
    return result, transform, crs
