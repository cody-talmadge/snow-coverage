from __future__ import annotations

import json
import os
import re
import shutil
import ssl
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import certifi
import numpy as np
import rasterio
from pyproj import Transformer

from snow_melt_static.manifest import checksum_file, utc_now
from snow_melt_static.model_config import load_forecast_config, load_model_config
from snow_melt_static.paths import processed_static_dir, runs_dir
from snow_melt_static.raster import (
    NODATA_BYTE,
    NODATA_FLOAT,
    raster_grid_signature,
    raster_value_range,
)
from snow_melt_static.regions import RegionConfig
from snow_melt_static.snow import run_snow_model

NWS_POINT_URL = "https://api.weather.gov/points/45.5,-121.85"
NWS_USER_AGENT = os.getenv("SNOW_MELT_NWS_USER_AGENT", "snow-melt-admin-console/0.1")


def publish_current_and_forecast(region: RegionConfig) -> dict[str, Any]:
    current_config = load_model_config()
    forecast_config = load_forecast_config()
    current_dir = run_snow_model(region, promote=False)
    current_manifest_path = current_dir / "run_manifest.json"
    current_manifest = json.loads(current_manifest_path.read_text(encoding="utf-8"))
    source_timestamp = next(
        (
            source.get("source_timestamp")
            for source in current_manifest.get("sources", [])
            if source.get("source_timestamp")
        ),
        None,
    )
    if not source_timestamp:
        raise ValueError("SNODAS source valid time is required for a forecast sequence")
    source_time = datetime.fromisoformat(source_timestamp).astimezone(UTC)
    weather_start = datetime.fromisoformat(utc_now()).astimezone(UTC)
    if source_time > weather_start:
        raise ValueError("SNODAS source valid time is in the future")
    if (
        os.getenv("SNOW_MELT_JOB_KIND") == "scheduled"
        and source_time.date() != weather_start.date()
    ):
        shutil.rmtree(current_dir, ignore_errors=True)
        return {
            "skipped": True,
            "reason": "Today's SNODAS archive is not available; retaining the previous publication",
        }
    if (
        os.getenv("SNOW_MELT_JOB_KIND") == "scheduled"
        and _published_source_time(region) == source_timestamp
    ):
        shutil.rmtree(current_dir, ignore_errors=True)
        return {"skipped": True, "reason": "Today's SNODAS snapshot is already published"}
    nws, intervals = _get_nws_intervals(
        weather_start,
        int(forecast_config["frame_interval_hours"]),
        int(forecast_config["forecast_horizon_hours"]),
        region,
        anchor=source_time,
    )
    unchanged = _publication_inputs_unchanged(
        region, current_manifest, nws, current_config, forecast_config, weather_start
    )
    if unchanged:
        shutil.rmtree(current_dir, ignore_errors=True)
        return {
            "skipped": True,
            "reason": "SNODAS, static inputs, NWS update time, and saved configs are unchanged",
            "current_run_id": current_manifest["run_id"],
        }

    sequence_dir = runs_dir(region.processed_slug) / f"forecast_{current_manifest['run_id']}"
    sequence_dir.mkdir(parents=True, exist_ok=False)
    frame_metadata = _write_forecast_frames(
        current_dir,
        sequence_dir,
        region,
        current_config,
        forecast_config,
        intervals,
        nws["grid_elevation_m"],
        source_time,
    )
    forecast_manifest = {
        "run_type": "forecast",
        "model_version": "snow-forecast-v0",
        "run_id": sequence_dir.name,
        "run_timestamp": current_manifest["run_timestamp"],
        "current_run_id": current_manifest["run_id"],
        "model_config_version": current_config["version"],
        "model_config": current_config,
        "forecast_config_version": forecast_config["version"],
        "forecast_config": forecast_config,
        "nws": {
            "issue_time": nws["issue_time"],
            "updated_at": nws["updated_at"],
            "retrieval_timestamp": nws["retrieval_timestamp"],
            "point_url": NWS_POINT_URL,
            "grid_data_url": nws["grid_data_url"],
            "grid_elevation_m": nws["grid_elevation_m"],
            "grid_elevation_source": nws["grid_elevation_source"],
        },
        "forecast_sequence": {
            "frame_count": len(frame_metadata),
            "frame_interval_hours": forecast_config["frame_interval_hours"],
            "forecast_horizon_hours": forecast_config["forecast_horizon_hours"],
            "start_valid_time": frame_metadata[0]["valid_time"],
            "end_valid_time": frame_metadata[-1]["valid_time"],
            "source_valid_time": source_time.isoformat().replace("+00:00", "Z"),
            "weather_start_time": weather_start.isoformat().replace("+00:00", "Z"),
            "unmodeled_gap_seconds": (weather_start - source_time).total_seconds(),
            "gap_assumption": "The SNODAS snapshot is held unchanged until forecast weather begins; weather during this gap is not modeled.",
        },
        "frames": frame_metadata,
    }
    forecast_manifest_path = sequence_dir / "run_manifest.json"
    forecast_manifest_path.write_text(
        json.dumps(forecast_manifest, indent=2) + "\n", encoding="utf-8"
    )
    _validate_current_run(current_dir, processed_static_dir(region.processed_slug) / "dem_30m.tif")
    _validate_raster_frames(
        sequence_dir,
        frame_metadata,
        processed_static_dir(region.processed_slug) / "dem_30m.tif",
        forecast_config,
    )

    published = {
        "published_at": utc_now(),
        "current_run_id": current_manifest["run_id"],
        "current_manifest_path": str(current_manifest_path),
        "forecast_run_id": sequence_dir.name,
        "forecast_manifest_path": str(forecast_manifest_path),
    }
    if os.getenv("SNOW_MELT_PUBLISH_MODE", "local").lower() == "gcs":
        return _publish_gcs_release(region, current_dir, sequence_dir, current_manifest, published)

    current_latest_path = runs_dir(region.processed_slug) / "latest.json"
    _write_json_atomically(
        current_latest_path,
        {
            "run_id": current_manifest["run_id"],
            "run_manifest_path": str(current_manifest_path),
            "run_timestamp": current_manifest["run_timestamp"],
            "model_version": current_manifest["model_version"],
        },
    )
    _write_json_atomically(
        runs_dir(region.processed_slug) / "latest_forecast.json",
        {"run_id": sequence_dir.name, "run_manifest_path": str(forecast_manifest_path)},
    )
    publication_path = runs_dir(region.processed_slug) / "latest-publication.json"
    _write_json_atomically(publication_path, published)
    return published


def _publish_gcs_release(
    region: RegionConfig,
    current_dir: Path,
    sequence_dir: Path,
    current_manifest: dict[str, Any],
    published: dict[str, Any],
) -> dict[str, Any]:
    bucket_name = os.getenv("SNOW_MELT_GCS_DATA_BUCKET", "").strip()
    mount_root = Path(os.getenv("SNOW_MELT_PUBLISH_MOUNT", "/mnt/snow-data"))
    if not bucket_name:
        raise ValueError("SNOW_MELT_GCS_DATA_BUCKET is required when SNOW_MELT_PUBLISH_MODE=gcs")

    from google.api_core.exceptions import NotFound
    from google.cloud import storage

    release_id = current_manifest["run_id"]
    release_rel = Path("runs") / region.processed_slug / "releases" / release_id
    final_current_dir = mount_root / release_rel / "current"
    final_forecast_dir = mount_root / release_rel / "forecast"
    current_manifest_path = current_dir / "run_manifest.json"
    forecast_manifest_path = sequence_dir / "run_manifest.json"

    for output in current_manifest.get("outputs", {}).values():
        local_path = Path(output["path"])
        relative_path = local_path.relative_to(current_dir)
        output["path"] = str(final_current_dir / relative_path)
    current_manifest_path.write_text(
        json.dumps(current_manifest, indent=2) + "\n", encoding="utf-8"
    )

    published.update(
        {
            "release_id": release_id,
            "current_manifest_path": str(final_current_dir / current_manifest_path.name),
            "forecast_manifest_path": str(final_forecast_dir / forecast_manifest_path.name),
        }
    )
    client = storage.Client()
    bucket = client.bucket(bucket_name)
    for local_root, destination_root in (
        (current_dir, release_rel / "current"),
        (sequence_dir, release_rel / "forecast"),
    ):
        for local_path in sorted(local_root.rglob("*")):
            if not local_path.is_file():
                continue
            relative_path = local_path.relative_to(local_root).as_posix()
            object_name = f"{destination_root.as_posix()}/{relative_path}"
            blob = bucket.blob(object_name)
            blob.upload_from_filename(str(local_path), if_generation_match=0)
            if not blob.exists(client=client):
                raise OSError(f"Uploaded release object cannot be read: {object_name}")

    pointer_name = f"runs/{region.processed_slug}/latest-publication.json"
    pointer = bucket.blob(pointer_name)
    try:
        pointer.reload(client=client)
        generation = int(pointer.generation)
    except NotFound:
        generation = 0
    pointer.upload_from_string(
        json.dumps(published, indent=2) + "\n",
        content_type="application/json",
        if_generation_match=generation,
    )
    shutil.rmtree(current_dir, ignore_errors=True)
    shutil.rmtree(sequence_dir, ignore_errors=True)
    return published


def _published_source_time(region: RegionConfig) -> str | None:
    if os.getenv("SNOW_MELT_PUBLISH_MODE", "local").lower() == "gcs":
        region_root = (
            Path(os.getenv("SNOW_MELT_PUBLISH_MOUNT", "/mnt/snow-data"))
            / "runs"
            / region.processed_slug
        )
    else:
        region_root = runs_dir(region.processed_slug)
    try:
        publication = json.loads((region_root / "latest-publication.json").read_text())
        current_path = Path(publication["current_manifest_path"])
        current_path.resolve().relative_to(region_root.resolve())
        manifest = json.loads(current_path.read_text())
        return next(
            (
                source.get("source_timestamp")
                for source in manifest.get("sources", [])
                if source.get("source_timestamp")
            ),
            None,
        )
    except (OSError, KeyError, ValueError, json.JSONDecodeError):
        return None


def _publication_inputs_unchanged(
    region: RegionConfig,
    current_manifest: dict[str, Any],
    nws: dict[str, Any],
    current_config: dict[str, Any],
    forecast_config: dict[str, Any],
    weather_start: datetime,
) -> bool:
    if os.getenv("SNOW_MELT_PUBLISH_MODE", "local").lower() == "gcs":
        mount_root = Path(os.getenv("SNOW_MELT_PUBLISH_MOUNT", "/mnt/snow-data"))
        region_root = mount_root / "runs" / region.processed_slug
    else:
        region_root = runs_dir(region.processed_slug)
    publication_path = region_root / "latest-publication.json"
    if not publication_path.is_file():
        return False
    try:
        publication = json.loads(publication_path.read_text(encoding="utf-8"))
        current_path = Path(publication["current_manifest_path"])
        forecast_path = Path(publication["forecast_manifest_path"])
        current_path.resolve().relative_to(region_root.resolve())
        forecast_path.resolve().relative_to(region_root.resolve())
        previous_current = json.loads(current_path.read_text(encoding="utf-8"))
        previous_forecast = json.loads(forecast_path.read_text(encoding="utf-8"))
    except (KeyError, OSError, ValueError, json.JSONDecodeError):
        return False

    def source_checksums(manifest: dict[str, Any]) -> list[str | None]:
        return [source.get("checksum_sha256") for source in manifest.get("sources", [])]

    def static_checksums(manifest: dict[str, Any]) -> dict[str, str | None]:
        return {
            name: value.get("checksum_sha256")
            for name, value in manifest.get("static_inputs", {}).items()
        }

    return (
        previous_forecast.get("forecast_sequence", {}).get("start_valid_time")
        == next(
            (
                source.get("source_timestamp")
                for source in current_manifest.get("sources", [])
                if source.get("source_timestamp")
            ),
            None,
        )
        and previous_forecast.get("forecast_sequence", {}).get("weather_start_time")
        == weather_start.isoformat().replace("+00:00", "Z")
        and previous_current.get("model_config") == current_config
        and source_checksums(previous_current) == source_checksums(current_manifest)
        and static_checksums(previous_current) == static_checksums(current_manifest)
        and previous_forecast.get("nws", {}).get("updated_at") == nws.get("updated_at")
        and previous_forecast.get("forecast_config") == forecast_config
        and previous_forecast.get("model_config") == current_config
    )


def _get_nws_intervals(
    start: datetime,
    interval_hours: int,
    horizon_hours: int,
    region: RegionConfig,
    *,
    anchor: datetime,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    point = _get_json(NWS_POINT_URL)
    grid_url = point["properties"]["forecastGridData"]
    nws = _get_json(grid_url)
    properties = nws["properties"]
    grid_elevation, grid_elevation_source = _grid_elevation_m(point, region)
    temperature = properties["temperature"]["values"]
    precipitation_field = properties.get("quantitativePrecipitation") or {}
    precipitation = precipitation_field.get("values", [])
    if not temperature:
        raise ValueError("NWS forecast has no temperature data for the Mt. Hood grid")
    if not precipitation:
        raise ValueError(
            "NWS forecast has no quantitative precipitation data for the Mt. Hood grid"
        )

    intervals = []
    interval = timedelta(hours=interval_hours)
    elapsed_intervals = max(0, (start - anchor) // interval)
    end = anchor + (elapsed_intervals + 1) * interval
    begin = start
    while end <= start + timedelta(hours=horizon_hours) and len(intervals) < 14:
        temp_c = _weighted_series_average(
            temperature, begin, end, properties["temperature"].get("uom", "")
        )
        if temp_c is None:
            # Publish only the contiguous horizon supported by returned NWS weather data.
            # Do not invent later frames when the upstream forecast ends early.
            break
        if _weighted_series_average(precipitation, begin, end, "") is None:
            # Do not treat gaps in precipitation coverage as dry weather.
            break
        qpf_mm = _series_accumulation_mm(
            precipitation, begin, end, precipitation_field.get("uom", "")
        )
        intervals.append(
            {
                "valid_time": end.isoformat().replace("+00:00", "Z"),
                "temperature_c": temp_c,
                "precipitation_mm": qpf_mm,
                "duration_hours": (end - begin).total_seconds() / 3600,
            }
        )
        begin = end
        end += interval
    if not intervals:
        raise ValueError("NWS temperature forecast does not cover the first future interval")
    return (
        {
            "issue_time": properties.get("generatedAt"),
            "updated_at": properties.get("updateTime"),
            "retrieval_timestamp": utc_now(),
            "grid_data_url": grid_url,
            "grid_elevation_m": grid_elevation,
            "grid_elevation_source": grid_elevation_source,
        },
        intervals,
    )


def _grid_elevation_m(point: dict[str, Any], region: RegionConfig) -> tuple[float, str]:
    point_properties = point.get("properties", {})
    nws_elevation = point_properties.get("elevation")
    if isinstance(nws_elevation, dict) and nws_elevation.get("value") is not None:
        return float(nws_elevation["value"]), "NWS point elevation property"

    coordinates = point.get("geometry", {}).get("coordinates")
    if not isinstance(coordinates, list) or len(coordinates) < 2:
        raise ValueError("NWS point response has neither an elevation nor usable coordinates")
    longitude, latitude = float(coordinates[0]), float(coordinates[1])
    dem_path = processed_static_dir(region.processed_slug) / "dem_30m.tif"
    if not dem_path.is_file():
        raise FileNotFoundError(f"Cannot derive NWS grid elevation; DEM is missing: {dem_path}")
    with rasterio.open(dem_path) as dem:
        transformer = Transformer.from_crs("EPSG:4326", dem.crs, always_xy=True)
        x, y = transformer.transform(longitude, latitude)
        row, column = dem.index(x, y)
        if row < 0 or column < 0 or row >= dem.height or column >= dem.width:
            raise ValueError("NWS representative point falls outside the configured DEM")
        value = float(dem.read(1, window=((row, row + 1), (column, column + 1)))[0, 0])
        if not np.isfinite(value) or (dem.nodata is not None and value == float(dem.nodata)):
            raise ValueError("The DEM has no valid elevation at the NWS representative point")
    return value, "USGS 3DEP DEM sample at NWS representative point"


def _get_json(url: str) -> dict[str, Any]:
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "api.weather.gov":
        raise ValueError("NWS returned an unexpected forecast URL")
    request = urllib.request.Request(
        url, headers={"User-Agent": NWS_USER_AGENT, "Accept": "application/geo+json"}
    )
    context = ssl.create_default_context(cafile=certifi.where())
    with urllib.request.urlopen(request, timeout=60, context=context) as response:
        return json.loads(response.read().decode("utf-8"))


def _series_entries(series: list[dict[str, Any]], begin: datetime, end: datetime):
    for entry in series:
        value = entry.get("value")
        if value is None:
            continue
        raw_start, duration = entry["validTime"].split("/", 1)
        start = datetime.fromisoformat(raw_start)
        match = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?", duration)
        if match is None:
            continue
        seconds = (
            float(match.group(1) or 0) * 3600
            + float(match.group(2) or 0) * 60
            + float(match.group(3) or 0)
        )
        finish = start + timedelta(seconds=seconds)
        overlap_start = max(start, begin)
        overlap_end = min(finish, end)
        overlap = max((overlap_end - overlap_start).total_seconds(), 0)
        if overlap > 0 and seconds > 0:
            yield float(value), overlap, seconds


def _weighted_series_average(
    series: list[dict[str, Any]], begin: datetime, end: datetime, unit: str
) -> float | None:
    samples = list(_series_entries(series, begin, end))
    duration = sum(sample[1] for sample in samples)
    if duration < (end - begin).total_seconds() - 0.001:
        return None
    value = sum(sample[0] * sample[1] for sample in samples) / duration
    if unit.endswith("degF"):
        return (value - 32) * 5 / 9
    return value


def _series_accumulation_mm(
    series: list[dict[str, Any]], begin: datetime, end: datetime, unit: str
) -> float:
    if not series:
        return 0.0
    total = sum(
        value * overlap / duration
        for value, overlap, duration in _series_entries(series, begin, end)
    )
    if "[in_i]" in unit or unit.endswith((":in", "in")):
        return total * 25.4
    return total


def _write_forecast_frames(
    current_dir: Path,
    sequence_dir: Path,
    region: RegionConfig,
    current_config: dict[str, Any],
    forecast_config: dict[str, Any],
    intervals: list[dict[str, Any]],
    grid_elevation_m: float,
    source_time: datetime,
) -> list[dict[str, Any]]:
    static_dir = processed_static_dir(region.processed_slug)
    with rasterio.open(current_dir / "snow_depth_modeled_30m.tif") as ds:
        depth = ds.read(1).astype("float32")
        profile = ds.profile.copy()
    with rasterio.open(current_dir / "swe_baseline_30m.tif") as ds:
        swe = ds.read(1).astype("float32")
    with rasterio.open(static_dir / "elevation_30m.tif") as ds:
        elevation = ds.read(1).astype("float32")
    valid = (depth != NODATA_FLOAT) & (swe != NODATA_FLOAT) & (elevation != NODATA_FLOAT)
    frame_records = []
    _write_forecast_raster(
        sequence_dir / "frame_00_depth_cm.tif", depth, profile, "float32", NODATA_FLOAT
    )
    frame_records.append(_frame_record(sequence_dir, 0, source_time, "frame_00_depth_cm.tif"))
    for index, weather in enumerate(intervals, start=1):
        interval_days = float(weather["duration_hours"]) / 24
        local_temperature = float(weather["temperature_c"]) - (
            float(forecast_config["lapse_rate_c_per_km"])
            * (elevation - float(grid_elevation_m))
            / 1000
        )
        snow_water_cm = float(weather["precipitation_mm"]) / 10
        snowfall_depth_cm = np.where(
            local_temperature <= 0,
            snow_water_cm * float(forecast_config["snow_to_liquid_ratio"]),
            0,
        )
        melt_water_cm = (
            np.maximum(local_temperature, 0)
            * float(forecast_config["temperature_index_melt_mm_swe_per_c_day"])
            * interval_days
            / 10
        )
        depth = np.where(
            valid,
            np.clip(
                depth
                + snowfall_depth_cm
                - melt_water_cm * float(forecast_config["snow_to_liquid_ratio"]),
                0,
                1000,
            ),
            NODATA_FLOAT,
        ).astype("float32")
        swe = np.where(
            valid, np.maximum(swe + snow_water_cm - melt_water_cm, 0), NODATA_FLOAT
        ).astype("float32")
        filename = f"frame_{index:02d}_depth_cm.tif"
        _write_forecast_raster(sequence_dir / filename, depth, profile, "float32", NODATA_FLOAT)
        frame_records.append(
            _frame_record(
                sequence_dir,
                index,
                datetime.fromisoformat(weather["valid_time"]),
                filename,
            )
        )
    return frame_records


def _frame_record(
    directory: Path, index: int, valid_time: datetime, filename: str
) -> dict[str, Any]:
    path = directory / filename
    return {
        "index": index,
        "valid_time": valid_time.isoformat().replace("+00:00", "Z"),
        "depth_path": filename,
        "checksum_sha256": checksum_file(path),
        "grid": raster_grid_signature(path),
    }


def _write_forecast_raster(
    path: Path, data: np.ndarray, profile: dict[str, Any], dtype: str, nodata: float
) -> None:
    output_profile = profile.copy()
    output_profile.update(driver="GTiff", count=1, dtype=dtype, nodata=nodata, compress="deflate")
    with rasterio.open(path, "w", **output_profile) as dataset:
        dataset.write(data.astype(dtype), 1)


def _validate_current_run(run_dir: Path, dem_path: Path) -> None:
    manifest = json.loads((run_dir / "run_manifest.json").read_text(encoding="utf-8"))
    current_config = load_model_config()
    if manifest.get("model_config_version") != current_config.get("version"):
        raise ValueError("Current run config version does not match the requested saved version")
    if manifest.get("model_config") != current_config:
        raise ValueError("Current run config snapshot is incomplete or inconsistent")
    dem_grid = raster_grid_signature(dem_path)
    outputs = {
        "snow_depth_baseline_30m.tif": ("snow_depth_baseline", NODATA_FLOAT),
        "snow_depth_snodas_30m.tif": ("snow_depth_snodas", NODATA_FLOAT),
        "snow_depth_modeled_30m.tif": ("snow_depth_modeled", NODATA_FLOAT),
        "swe_baseline_30m.tif": ("swe_baseline", NODATA_FLOAT),
        "snow_probability_30m.tif": ("snow_probability", NODATA_FLOAT),
        "snow_binary_30m.tif": ("snow_binary", NODATA_BYTE),
        "model_drivers_30m.tif": ("model_drivers", NODATA_FLOAT),
    }
    for filename, (output_name, nodata) in outputs.items():
        path = run_dir / filename
        if not path.is_file():
            raise ValueError(f"Current run output missing: {filename}")
        grid = raster_grid_signature(path)
        for key in ("crs", "transform", "width", "height", "bounds"):
            if dem_grid[key] != grid[key]:
                raise ValueError(f"Current run grid mismatch: {filename} {key}")
        if grid["nodata"] != nodata:
            raise ValueError(f"Current run nodata mismatch: {filename}")
        expected_checksum = manifest.get("outputs", {}).get(output_name, {}).get("checksum_sha256")
        if not expected_checksum or checksum_file(path) != expected_checksum:
            raise ValueError(f"Current run checksum mismatch: {filename}")


def _validate_raster_frames(
    directory: Path,
    frames: list[dict[str, Any]],
    dem_path: Path,
    forecast_config: dict[str, Any],
) -> None:
    manifest = json.loads((directory / "run_manifest.json").read_text(encoding="utf-8"))
    if manifest.get("forecast_config_version") != forecast_config.get("version"):
        raise ValueError(
            "Forecast manifest config version does not match the requested saved version"
        )
    if manifest.get("forecast_config") != forecast_config:
        raise ValueError("Forecast manifest config snapshot is incomplete or inconsistent")
    current_config = load_model_config()
    if (
        manifest.get("model_config_version") != current_config.get("version")
        or manifest.get("model_config") != current_config
    ):
        raise ValueError("Forecast manifest current config snapshot is incomplete or inconsistent")
    if not 2 <= len(frames) <= 15:
        raise ValueError(
            f"Forecast sequence must contain frame 0 and 1-14 available future frames, got {len(frames)}"
        )
    dem_grid = raster_grid_signature(dem_path)
    previous_time = None
    interval = int(forecast_config["frame_interval_hours"])
    for index, frame in enumerate(frames):
        if frame.get("index") != index:
            raise ValueError("Forecast frame indices are not contiguous")
        valid_time = datetime.fromisoformat(frame["valid_time"])
        if previous_time is not None and (
            valid_time <= previous_time
            or (valid_time - previous_time) % timedelta(hours=interval) != timedelta(0)
            or (index > 1 and valid_time - previous_time != timedelta(hours=interval))
        ):
            raise ValueError("Forecast valid times do not match the configured frame interval")
        previous_time = valid_time
        path = directory / frame["depth_path"]
        if checksum_file(path) != frame.get("checksum_sha256"):
            raise ValueError(f"Forecast frame checksum mismatch: frame {index}")
        grid = raster_grid_signature(path)
        for key in ("crs", "transform", "width", "height", "bounds"):
            if dem_grid[key] != grid[key]:
                raise ValueError(f"Forecast frame grid mismatch: frame {frame['index']} {key}")
        if grid["nodata"] != NODATA_FLOAT:
            raise ValueError(f"Forecast frame nodata mismatch: frame {frame['index']}")
        value_min, value_max = raster_value_range(path)
        if value_min < 0 or value_max > 1000:
            raise ValueError(f"Forecast depth outside 0..1000 cm: frame {index}")


def _write_json_atomically(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_name(f".{path.name}.tmp")
    temporary_path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    temporary_path.replace(path)
