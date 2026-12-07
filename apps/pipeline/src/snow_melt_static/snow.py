from __future__ import annotations

import gzip
import json
import re
import ssl
import tarfile
import urllib.request
import uuid
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import certifi
import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.transform import from_bounds
from rasterio.warp import reproject

from snow_melt_static.manifest import checksum_file, utc_now
from snow_melt_static.model_config import load_model_config
from snow_melt_static.paths import cache_dir, processed_static_dir, runs_dir
from snow_melt_static.raster import NODATA_BYTE, NODATA_FLOAT, raster_grid_signature
from snow_melt_static.regions import RegionConfig

MODEL_VERSION = "snow-heuristic-v0"
BINARY_THRESHOLD = 0.5
SNODAS_ARCHIVE_BASE = "https://noaadata.apps.nsidc.org/NOAA/G02158/masked"
SNODAS_DEPTH_CODE = "us_ssmv11036tS__T0001TTNATS"
SNODAS_SWE_CODE = "us_ssmv11034tS__T0001TTNATS"


def run_snow_model(
    region: RegionConfig,
    *,
    requested_date: date | None = None,
    snow_depth_path: Path | None = None,
    swe_path: Path | None = None,
    promote: bool = True,
) -> Path:
    static_dir = processed_static_dir(region.processed_slug)
    dem_path = static_dir / "dem_30m.tif"
    required = {
        "dem": dem_path,
        "elevation": static_dir / "elevation_30m.tif",
        "northness": static_dir / "northness_30m.tif",
        "southness": static_dir / "southness_30m.tif",
        "solar": static_dir / "solar_exposure_30m.tif",
        "canopy": static_dir / "canopy_30m.tif",
    }
    missing = [str(path) for path in required.values() if not path.exists()]
    if missing:
        raise FileNotFoundError(f"Missing required model inputs: {', '.join(missing)}")

    model_config = load_model_config()
    retrieval_timestamp = utc_now()
    source_mode = "local"
    source_timestamp = None
    source_url = None
    if snow_depth_path is None or swe_path is None:
        if requested_date is not None:
            raise ValueError("Explicit-date runs require --snow-depth-path and --swe-path")
        snow_depth_path, swe_path, source_timestamp, source_url = download_latest_nohrsc(
            region, retrieval_timestamp
        )
        source_mode = "nsidc-snodas-latest"

    run_timestamp = utc_now()
    run_id = _run_id(run_timestamp, requested_date)
    out_dir = runs_dir(region.processed_slug) / run_id
    out_dir.mkdir(parents=True, exist_ok=True)

    depth = _resample_to_dem(snow_depth_path, dem_path)
    swe = _resample_to_dem(swe_path, dem_path, out_dir / "swe_baseline_30m.tif")
    _write_like_dem(dem_path, out_dir / "snow_depth_snodas_30m.tif", depth, "float32", NODATA_FLOAT)
    baseline_depth = _baseline_snow_depth(depth, swe, model_config)
    _write_like_dem(dem_path, out_dir / "snow_depth_baseline_30m.tif", baseline_depth, "float32", NODATA_FLOAT)

    terrain = _read_terrain(required)
    modeled_depth, probability, drivers = _localize_snow_depth(depth, swe, terrain, model_config)
    binary_threshold = float(model_config["binary_threshold"])
    binary = np.where(probability == NODATA_FLOAT, NODATA_BYTE, probability >= binary_threshold).astype(
        "uint8"
    )

    _write_like_dem(dem_path, out_dir / "snow_depth_modeled_30m.tif", modeled_depth, "float32", NODATA_FLOAT)
    _write_like_dem(dem_path, out_dir / "snow_probability_30m.tif", probability, "float32", NODATA_FLOAT)
    _write_like_dem(dem_path, out_dir / "snow_binary_30m.tif", binary, "uint8", NODATA_BYTE)
    _write_driver_bands(dem_path, out_dir / "model_drivers_30m.tif", drivers)

    manifest = {
        "region": region.id,
        "region_name": region.name,
        "run_id": run_id,
        "run_timestamp": run_timestamp,
        "requested_date": requested_date.isoformat() if requested_date else None,
        "model_version": MODEL_VERSION,
        "binary_threshold": binary_threshold,
        "model_config_version": model_config["version"],
        "model_config": model_config,
        "source_mode": source_mode,
        "static_inputs": {
            key: {"path": str(path), "checksum_sha256": checksum_file(path)}
            for key, path in required.items()
        },
        "sources": [
            _source_manifest("NOHRSC Snow Depth", snow_depth_path, retrieval_timestamp, source_timestamp, source_url),
            _source_manifest("NOHRSC Snow Water Equivalent", swe_path, retrieval_timestamp, source_timestamp, source_url),
        ],
        "outputs": {
            name: {
                "path": str(out_dir / filename),
                "checksum_sha256": checksum_file(out_dir / filename),
                "grid": raster_grid_signature(out_dir / filename),
            }
            for name, filename in {
                "snow_depth_baseline": "snow_depth_baseline_30m.tif",
                "snow_depth_snodas": "snow_depth_snodas_30m.tif",
                "snow_depth_modeled": "snow_depth_modeled_30m.tif",
                "swe_baseline": "swe_baseline_30m.tif",
                "snow_probability": "snow_probability_30m.tif",
                "snow_binary": "snow_binary_30m.tif",
                "model_drivers": "model_drivers_30m.tif",
            }.items()
        },
        "formula": {
            "depth_units": "centimeters",
            "baseline_depth": "max(SNODAS snow depth, SNODAS SWE * depth_to_swe_multiplier)",
            "modeled_depth": "baseline_depth * terrain_factor",
            "terrain_factor": "bounded solar, aspect, elevation, and canopy adjustments from the saved model config",
            "probability": "max(configured modeled-depth and SWE probability ramps)",
        },
    }
    (out_dir / "run_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    if promote:
        latest = {
            "run_id": run_id,
            "run_manifest_path": str(out_dir / "run_manifest.json"),
            "run_timestamp": run_timestamp,
            "model_version": MODEL_VERSION,
        }
        latest_path = runs_dir(region.processed_slug) / "latest.json"
        latest_path.parent.mkdir(parents=True, exist_ok=True)
        latest_path.write_text(json.dumps(latest, indent=2) + "\n", encoding="utf-8")
        publication_path = runs_dir(region.processed_slug) / "latest-publication.json"
        publication = {
            "published_at": run_timestamp,
            "current_run_id": run_id,
            "current_manifest_path": str(out_dir / "run_manifest.json"),
            "forecast_run_id": None,
            "forecast_manifest_path": None,
        }
        temporary_path = publication_path.with_name(f".{publication_path.name}.tmp")
        temporary_path.write_text(json.dumps(publication, indent=2) + "\n", encoding="utf-8")
        temporary_path.replace(publication_path)
    return out_dir


def download_latest_nohrsc(
    region: RegionConfig, retrieval_timestamp: str
) -> tuple[Path, Path, str, str]:
    del region, retrieval_timestamp
    archive_url, archive_date = _latest_snodas_archive_url()
    out_dir = cache_dir() / "nohrsc_snodas" / archive_date
    out_dir.mkdir(parents=True, exist_ok=True)
    archive_path = out_dir / f"SNODAS_{archive_date}.tar"
    if not archive_path.exists():
        _download_file(archive_url, archive_path)
    depth, swe = _extract_snodas_products(archive_path, out_dir)
    source_timestamp = datetime.strptime(archive_date, "%Y%m%d").replace(
        hour=6, tzinfo=UTC
    ).isoformat().replace("+00:00", "Z")
    return depth, swe, source_timestamp, archive_url


def _latest_snodas_archive_url() -> tuple[str, str]:
    years = sorted(_list_links(SNODAS_ARCHIVE_BASE, r"\d{4}/"), reverse=True)
    for year in years:
        year_url = f"{SNODAS_ARCHIVE_BASE}/{year.strip('/')}"
        months = sorted(_list_links(year_url, r"\d{2}_[A-Za-z]{3}/"), reverse=True)
        for month in months:
            month_url = f"{year_url}/{month.strip('/')}"
            archives = sorted(_list_links(month_url, r"SNODAS_\d{8}\.tar"), reverse=True)
            if not archives:
                continue
            archive = archives[0]
            match = re.search(r"SNODAS_(\d{8})\.tar", archive)
            if match is not None:
                return f"{month_url}/{archive}", match.group(1)
    raise ValueError("No SNODAS archives were found at NSIDC")


def _list_links(url: str, pattern: str) -> list[str]:
    context = ssl.create_default_context(cafile=certifi.where())
    with urllib.request.urlopen(f"{url}/", timeout=120, context=context) as response:
        html = response.read().decode("utf-8", errors="replace")
    return [link for link in re.findall(r'href="([^"]+)"', html) if re.fullmatch(pattern, link)]


def _download_file(url: str, output_path: Path) -> Path:
    context = ssl.create_default_context(cafile=certifi.where())
    with urllib.request.urlopen(url, timeout=120, context=context) as response:
        output_path.write_bytes(response.read())
    return output_path


def _extract_snodas_products(archive_path: Path, out_dir: Path) -> tuple[Path, Path]:
    depth = _extract_snodas_product(archive_path, out_dir, SNODAS_DEPTH_CODE, "snow_depth_snodas.tif")
    swe = _extract_snodas_product(archive_path, out_dir, SNODAS_SWE_CODE, "swe_snodas.tif")
    return depth, swe


def _extract_snodas_product(archive_path: Path, out_dir: Path, code: str, filename: str) -> Path:
    output_path = out_dir / filename
    if output_path.exists():
        return output_path
    with tarfile.open(archive_path) as archive:
        members = archive.getmembers()
        txt_member = next(
            (
                member
                for member in members
                if member.name.startswith(code) and member.name.endswith(".txt.gz")
            ),
            None,
        )
        dat_member = next(
            (
                member
                for member in members
                if member.name.startswith(code) and member.name.endswith(".dat.gz")
            ),
            None,
        )
        if txt_member is None or dat_member is None:
            raise ValueError(f"SNODAS archive missing product {code}")
        txt_file = archive.extractfile(txt_member)
        dat_file = archive.extractfile(dat_member)
        if txt_file is None or dat_file is None:
            raise ValueError(f"Unable to extract SNODAS product {code}")
        header = _parse_snodas_header(gzip.decompress(txt_file.read()).decode("utf-8", errors="replace"))
        raw = gzip.decompress(dat_file.read())

    rows = int(header["Number of rows"])
    cols = int(header["Number of columns"])
    nodata = int(float(header["No data value"]))
    data = np.frombuffer(raw, dtype=">i2").reshape((rows, cols)).astype("float32")
    data = np.where(data == nodata, NODATA_FLOAT, data / 10.0).astype("float32")
    transform = from_bounds(
        float(header["Minimum x-axis coordinate"]),
        float(header["Minimum y-axis coordinate"]),
        float(header["Maximum x-axis coordinate"]),
        float(header["Maximum y-axis coordinate"]),
        cols,
        rows,
    )
    profile = {
        "driver": "GTiff",
        "height": rows,
        "width": cols,
        "count": 1,
        "dtype": "float32",
        "crs": "EPSG:4326",
        "transform": transform,
        "nodata": NODATA_FLOAT,
        "compress": "deflate",
    }
    with rasterio.open(output_path, "w", **profile) as dataset:
        dataset.write(data, 1)
    return output_path


def _parse_snodas_header(text: str) -> dict[str, str]:
    header: dict[str, str] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        header[key.strip()] = value.strip()
    return header


def _resample_to_dem(source_path: Path, dem_path: Path, output_path: Path | None = None) -> np.ndarray:
    with rasterio.open(dem_path) as dem, rasterio.open(source_path) as source:
        data = np.full((dem.height, dem.width), NODATA_FLOAT, dtype="float32")
        reproject(
            source=rasterio.band(source, 1),
            destination=data,
            src_transform=source.transform,
            src_crs=source.crs,
            src_nodata=source.nodata,
            dst_transform=dem.transform,
            dst_crs=dem.crs,
            dst_nodata=NODATA_FLOAT,
            resampling=Resampling.bilinear,
        )
    data = np.where(np.isfinite(data) & (data != NODATA_FLOAT) & (data > 0), data, 0).astype("float32")
    if output_path is not None:
        _write_like_dem(dem_path, output_path, data, "float32", NODATA_FLOAT)
    return data


def _baseline_snow_depth(depth: np.ndarray, swe: np.ndarray, config: dict[str, Any] | None = None) -> np.ndarray:
    multiplier = float(config["depth_to_swe_multiplier"]) if config else 5.0
    return np.maximum(depth, swe * multiplier).astype("float32")


def _read_terrain(paths: dict[str, Path]) -> dict[str, np.ndarray]:
    terrain: dict[str, np.ndarray] = {}
    for key, path in paths.items():
        with rasterio.open(path) as dataset:
            terrain[key] = dataset.read(1)
    return terrain


def _localize_snow_depth(
    depth: np.ndarray,
    swe: np.ndarray,
    terrain: dict[str, np.ndarray],
    config: dict[str, Any] | None = None,
) -> tuple[np.ndarray, np.ndarray, dict[str, np.ndarray]]:
    config = config or load_model_config()
    valid = (
        np.isfinite(depth)
        & np.isfinite(swe)
        & (depth != NODATA_FLOAT)
        & (swe != NODATA_FLOAT)
        & (terrain["elevation"] != NODATA_FLOAT)
        & (terrain["northness"] != NODATA_FLOAT)
        & (terrain["southness"] != NODATA_FLOAT)
        & (terrain["solar"] != NODATA_FLOAT)
        & (terrain["canopy"] != NODATA_BYTE)
    )
    baseline_depth = _baseline_snow_depth(depth, swe, config)
    solar_factor = -(np.clip(terrain["solar"], 0, 1) * float(config["solar_max_reduction"]))
    aspect_factor = -(
        np.clip(terrain["southness"], 0, 1) * float(config["aspect_southness_max_reduction"])
    )
    valid_elevation = terrain["elevation"] != NODATA_FLOAT
    elevation_median = float(np.median(terrain["elevation"][valid_elevation])) if np.any(valid_elevation) else 0.0
    elevation_factor = np.clip(
        (terrain["elevation"] - elevation_median) / 1000.0
        * float(config["elevation_retention_per_1000m"]),
        -0.5,
        0.5,
    )
    canopy_factor = -np.where(
        (baseline_depth > 2) & (baseline_depth < 60),
        np.clip(terrain["canopy"] / 100, 0, 1) * float(config["canopy_marginal_max_reduction"]),
        0,
    )
    terrain_factor = np.clip(
        1.0 + solar_factor + aspect_factor + elevation_factor + canopy_factor,
        0.15,
        1.5,
    )
    modeled_depth = np.clip(baseline_depth * terrain_factor, 0, 1000)
    depth_ramp = config["depth_probability_ramp_cm"]
    swe_ramp = config["swe_probability_ramp_cm"]
    depth_probability = np.clip(
        (modeled_depth - float(depth_ramp[0])) / max(float(depth_ramp[1]) - float(depth_ramp[0]), 0.001),
        0,
        1,
    )
    swe_probability = np.clip(
        (swe - float(swe_ramp[0])) / max(float(swe_ramp[1]) - float(swe_ramp[0]), 0.001),
        0,
        1,
    )
    probability = np.maximum(depth_probability, swe_probability)
    modeled_depth = np.where(valid, modeled_depth, NODATA_FLOAT).astype("float32")
    probability = np.where(valid, probability, NODATA_FLOAT).astype("float32")
    drivers = {
        "baseline_depth_cm": np.where(valid, baseline_depth, NODATA_FLOAT).astype("float32"),
        "terrain_factor": np.where(valid, terrain_factor, NODATA_FLOAT).astype("float32"),
        "elevation_factor": np.where(valid, elevation_factor, NODATA_FLOAT).astype("float32"),
        "aspect_factor": np.where(valid, aspect_factor, NODATA_FLOAT).astype("float32"),
        "solar_factor": np.where(valid, solar_factor, NODATA_FLOAT).astype("float32"),
        "canopy_factor": np.where(valid, canopy_factor, NODATA_FLOAT).astype("float32"),
    }
    return modeled_depth, probability, drivers


def _coarse_snowline(elevation: np.ndarray, baseline: np.ndarray, valid: np.ndarray) -> float:
    marginal = valid & (baseline >= 0.2) & (baseline <= 0.8)
    if np.any(marginal):
        return float(np.nanmedian(elevation[marginal]))
    snow = valid & (baseline >= BINARY_THRESHOLD)
    if np.any(snow):
        return float(np.nanpercentile(elevation[snow], 20))
    return 1500.0


def _write_like_dem(dem_path: Path, output_path: Path, data: np.ndarray, dtype: str, nodata: float) -> None:
    with rasterio.open(dem_path) as dem:
        profile = dem.profile.copy()
    profile.update(driver="GTiff", count=1, dtype=dtype, nodata=nodata, compress="deflate")
    with rasterio.open(output_path, "w", **profile) as dataset:
        dataset.write(data.astype(dtype), 1)


def _write_driver_bands(dem_path: Path, output_path: Path, drivers: dict[str, np.ndarray]) -> None:
    with rasterio.open(dem_path) as dem:
        profile = dem.profile.copy()
    profile.update(driver="GTiff", count=len(drivers), dtype="float32", nodata=NODATA_FLOAT, compress="deflate")
    with rasterio.open(output_path, "w", **profile) as dataset:
        for index, (name, data) in enumerate(drivers.items(), start=1):
            dataset.write(data.astype("float32"), index)
            dataset.set_band_description(index, name)


def _source_manifest(
    name: str, path: Path, retrieval_timestamp: str,
    source_timestamp: str | None, source_url: str | None,
) -> dict[str, Any]:
    return {
        "name": name,
        "path": str(path),
        "url": source_url,
        "source_timestamp": source_timestamp,
        "retrieval_timestamp": retrieval_timestamp,
        "checksum_sha256": checksum_file(path),
    }


def _run_id(run_timestamp: str, requested_date: date | None) -> str:
    parsed = datetime.fromisoformat(run_timestamp).astimezone(UTC)
    suffix = requested_date.isoformat() if requested_date else "latest"
    return f"{parsed.strftime('%Y%m%dT%H%M%SZ')}_{suffix}_{uuid.uuid4().hex[:8]}"
