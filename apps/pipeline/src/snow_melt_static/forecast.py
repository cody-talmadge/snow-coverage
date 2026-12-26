from __future__ import annotations

import json
import os
import re
import shutil
import ssl
import tempfile
import time
import urllib.request
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import certifi
import numpy as np
import rasterio
from pyproj import Transformer
from rasterio.transform import from_bounds
from rasterio.warp import Resampling, reproject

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
from snow_melt_static.tiles import process_tiles, tiled_profile
from snow_melt_static.weather_analysis import get_analyses, weather_grid
from snow_melt_static.weather_intervals import (
    WeatherInterval,
    select_elapsed_weather_with_assumptions,
    select_future_weather,
)
from snow_melt_static.weather_store import encode_forecast, load_forecasts, save_forecast

NWS_POINT_URL = "https://api.weather.gov/points/45.5,-121.85"
NDFD_GRIB_BASES = (
    "https://tgftp.nws.noaa.gov/SL.us008001/ST.opnl/DF.gr2/DC.ndfd/AR.conus/VP.001-003",
    "https://tgftp.nws.noaa.gov/SL.us008001/ST.opnl/DF.gr2/DC.ndfd/AR.conus/VP.004-007",
)
NWS_USER_AGENT = os.getenv("SNOW_MELT_NWS_USER_AGENT", "snow-melt-admin-console/0.1")
MAX_SPATIAL_NODATA_FRACTION = 0.001


def publish_current_and_forecast(region: RegionConfig) -> dict[str, Any]:
    # Bound GDAL's process-wide block cache; its host-memory default can exceed
    # the Cloud Run worker's memory limit when several analyses are read.
    with rasterio.Env(GDAL_CACHEMAX=128 * 1024 * 1024):
        return _publish_current_and_forecast(region)


def _fill_sparse_grid_nodata(
    values: np.ndarray, invalid: np.ndarray, model_mask: np.ndarray
) -> tuple[np.ndarray | None, int]:
    """Fill sparse in-domain holes by iteratively averaging valid neighbors."""
    filled = values.astype("float32", copy=True)
    missing = invalid & model_mask
    initial_missing_count = int(missing.sum())
    known = model_mask & ~invalid
    height, width = filled.shape

    while np.any(missing):
        padded_values = np.pad(filled, 1, mode="constant")
        padded_known = np.pad(known, 1, mode="constant", constant_values=False)
        neighbor_sum = np.zeros(filled.shape, dtype="float32")
        neighbor_count = np.zeros(filled.shape, dtype="uint8")
        for row_offset in range(3):
            for column_offset in range(3):
                if row_offset == 1 and column_offset == 1:
                    continue
                neighbor_known = padded_known[
                    row_offset : row_offset + height,
                    column_offset : column_offset + width,
                ]
                neighbor_values = padded_values[
                    row_offset : row_offset + height,
                    column_offset : column_offset + width,
                ]
                neighbor_sum += np.where(neighbor_known, neighbor_values, 0)
                neighbor_count += neighbor_known

        can_fill = missing & (neighbor_count > 0)
        if not np.any(can_fill):
            return None, initial_missing_count
        filled[can_fill] = neighbor_sum[can_fill] / neighbor_count[can_fill]
        known |= can_fill
        missing &= ~can_fill

    filled[~model_mask] = 0
    return filled, initial_missing_count


def _log_stage(stage, started, **metrics):
    now = time.monotonic()
    print(
        json.dumps(
            {
                "event": "snow_pipeline_stage_finished",
                "stage": stage,
                "duration_seconds": round(now - started, 3),
                **metrics,
            }
        ),
        flush=True,
    )
    return now


def _publish_current_and_forecast(region: RegionConfig) -> dict[str, Any]:
    current_config = load_model_config()
    forecast_config = load_forecast_config()
    started = time.monotonic()
    current_dir = run_snow_model(region, promote=False)
    current_manifest_path = current_dir / "run_manifest.json"
    current_manifest = json.loads(current_manifest_path.read_text(encoding="utf-8"))
    phase_start = _log_stage(
        "baseline", started, cache_hit=current_manifest.get("baseline_cache_hit")
    )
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
    target_path = processed_static_dir(region.processed_slug) / "dem_30m.tif"
    nws, future = _get_ndfd_intervals(
        weather_start,
        int(forecast_config["frame_interval_hours"]),
        int(forecast_config["forecast_horizon_hours"]),
        region,
        anchor=source_time,
        target_path=target_path,
    )
    if future and not nws.get("issue_time"):
        raise ValueError("NDFD forecast is missing an issue time")
    if future and datetime.fromisoformat(nws["issue_time"]).astimezone(UTC) > weather_start:
        raise ValueError("NDFD issue time is later than the forecast handoff")
    transform = future[0]["weather_transform"] if future else nws["weather_transform"]
    crs = future[0]["weather_crs"] if future else nws["weather_crs"]
    forecast_end = weather_start + timedelta(hours=int(forecast_config["forecast_horizon_hours"]))
    saved = load_forecasts(
        region.processed_slug, transform, crs, source_time, forecast_end, lazy=True
    )
    acquired = datetime.fromisoformat(nws["retrieval_timestamp"]).astimezone(UTC)
    issue = nws.get("issue_time") or nws["retrieval_timestamp"]
    current_future_weather = [
        WeatherInterval(
            datetime.fromisoformat(item["start_time"]),
            datetime.fromisoformat(item["valid_time"]),
            datetime.fromisoformat(issue),
            item.get("source", "NWS NDFD"),
            item["temperature_c"],
            item["precipitation_mm"],
            acquired,
            item.get("weather_reference_elevation_m"),
        )
        for item in future
    ]
    if current_future_weather:
        save_forecast(
            region.processed_slug,
            encode_forecast(current_future_weather, transform, crs),
            acquired,
        )
    phase_start = _log_stage("forecast_inputs", phase_start)
    future_weather = select_future_weather(
        weather_start, forecast_end, current_future_weather, saved
    )
    analyses, analysis_transform, analysis_crs = get_analyses(
        source_time, weather_start, target_path
    )
    if analysis_transform != transform or analysis_crs != crs:
        raise ValueError("Analysis and forecast weather grids do not match")
    if analyses:
        neutral_temperature = np.zeros_like(analyses[0].temperature_c, dtype="float32")
    elif current_future_weather:
        neutral_temperature = np.zeros_like(
            current_future_weather[0].temperature_c, dtype="float32"
        )
    else:
        neutral_temperature = np.zeros(weather_grid(target_path)[0], dtype="float32")
    elapsed = select_elapsed_weather_with_assumptions(
        source_time,
        weather_start,
        analyses,
        saved,
        neutral_temperature,
    )
    if not future_weather:
        frame_delta = timedelta(hours=int(forecast_config["frame_interval_hours"]))
        completed_frames = max(0, (weather_start - source_time) // frame_delta)
        next_frame_time = source_time + (completed_frames + 1) * frame_delta
        if next_frame_time <= weather_start or next_frame_time > forecast_end:
            return _publish_current_only(
                region,
                current_dir,
                current_manifest,
                "Forecast horizon has no future intervals",
            )
        latest_analysis = next(
            (item for item in reversed(elapsed) if item.source == "RTMA/MRMS"), None
        )
        if latest_analysis is None:
            shape, _, _ = weather_grid(target_path)
            temperature = np.zeros(shape, dtype="float32")
            persistence_source = "forecast assumption (neutral temperature; zero precipitation)"
        else:
            temperature = latest_analysis.temperature_c
            persistence_source = (
                "forecast assumption (last observed temperature; zero precipitation)"
            )
        future_weather = [
            WeatherInterval(
                weather_start,
                next_frame_time,
                acquired,
                persistence_source,
                temperature,
                temperature * 0,
                acquired,
            )
        ]
    nws["issue_time"] = nws.get("issue_time") or max(
        item.issue_time for item in future_weather
    ).isoformat().replace("+00:00", "Z")
    weather = elapsed + future_weather
    intervals = _weather_model_intervals(
        weather, source_time, forecast_config, transform, crs, weather_start
    )

    def describe(item, kind):
        observed = item.source == "RTMA/MRMS"
        issue_time = None if observed else item.issue_time.isoformat()
        if "forecast assumption" in item.source:
            weather_kind = "forecast_assumption"
        elif "(saved forecast)" in item.source:
            weather_kind = "forecast_fill"
        else:
            weather_kind = kind
        return {
            "start_time": item.start.isoformat(),
            "end_time": item.end.isoformat(),
            "source": item.source,
            "issue_time": issue_time,
            "kind": weather_kind,
        }

    provenance = [
        describe(item, "analysis" if item.source == "RTMA/MRMS" else "forecast_fill")
        for item in elapsed
    ]
    provenance.extend(describe(item, "forecast") for item in future_weather)
    analysis_handoff = source_time
    for item in elapsed:
        if item.source != "RTMA/MRMS":
            break
        analysis_handoff = item.end

    phase_start = _log_stage("observations_and_selection", phase_start, analyses=len(analyses))
    sequence_dir = runs_dir(region.processed_slug) / f"forecast_{current_manifest['run_id']}"
    sequence_dir.mkdir(parents=True, exist_ok=False)
    frame_metadata = _write_forecast_frames(
        current_dir,
        sequence_dir,
        region,
        current_config,
        forecast_config,
        intervals,
        source_time,
    )
    phase_start = _log_stage(
        "forecast_tiles", phase_start, steps=len(intervals), frames=len(frame_metadata)
    )
    last_frame_time = datetime.fromisoformat(frame_metadata[-1]["valid_time"])
    provenance = [
        {
            **item,
            "end_time": min(datetime.fromisoformat(item["end_time"]), last_frame_time).isoformat(),
        }
        for item in provenance
        if datetime.fromisoformat(item["start_time"]) < last_frame_time
    ]
    actual_horizon_hours = min(
        int(forecast_config["forecast_horizon_hours"]),
        max(
            0,
            int(
                (
                    datetime.fromisoformat(frame_metadata[-1]["valid_time"]) - weather_start
                ).total_seconds()
                // 3600
            ),
        ),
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
            "field_issue_times": nws.get("field_issue_times", {}),
            "download_errors": nws.get("download_errors", []),
            "spatial_nodata_fill_counts": nws.get("spatial_nodata_fill_counts", {}),
            "source": (
                "NWS NDFD CONUS GRIB2"
                if any(item.source == "NWS NDFD" for item in future_weather)
                else "Persistence fallback using observed or neutral temperature"
            ),
            "grid_data_url": nws["grid_data_url"],
            "grid_resolution_m": nws["grid_resolution_m"],
        },
        "forecast_sequence": {
            "frame_count": len(frame_metadata),
            "frame_interval_hours": forecast_config["frame_interval_hours"],
            "forecast_horizon_hours": actual_horizon_hours,
            "start_valid_time": frame_metadata[0]["valid_time"],
            "end_valid_time": frame_metadata[-1]["valid_time"],
            "source_valid_time": source_time.isoformat().replace("+00:00", "Z"),
            "weather_start_time": weather_start.isoformat().replace("+00:00", "Z"),
            "analysis_handoff_time": analysis_handoff.isoformat(),
            "forecast_handoff_time": weather_start.isoformat(),
            "analysis_sources": [
                {
                    "name": "NOAA RTMA 2 m temperature",
                    "url": "https://noaa-rtma-pds.s3.amazonaws.com/",
                },
                {
                    "name": "NOAA MRMS MultiSensor QPE 1 hour Pass 2",
                    "url": "https://noaa-mrms-pds.s3.amazonaws.com/",
                },
            ],
            "unmodeled_gap_seconds": 0,
            "gap_assumption": (
                "Missing future NDFD intervals use the next available forecast temperature "
                "and zero precipitation; if no future NDFD is available, one frame uses "
                "the last observed temperature (or neutral temperature) and zero precipitation."
                if any(item["kind"] == "forecast_assumption" for item in provenance)
                else None
            ),
            "weather_provenance": provenance,
            "forecast_filled_gaps": [
                item for item in provenance if item["kind"] == "forecast_fill"
            ],
            "forecast_assumed_gaps": [
                item for item in provenance if item["kind"] == "forecast_assumption"
            ],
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

    _log_stage("validation", phase_start)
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


def _publish_current_only(
    region: RegionConfig,
    current_dir: Path,
    current_manifest: dict[str, Any],
    forecast_unavailable_reason: str,
) -> dict[str, Any]:
    _validate_current_run(current_dir, processed_static_dir(region.processed_slug) / "dem_30m.tif")
    current_manifest_path = current_dir / "run_manifest.json"
    published = {
        "published_at": utc_now(),
        "current_run_id": current_manifest["run_id"],
        "current_manifest_path": str(current_manifest_path),
        "forecast_run_id": None,
        "forecast_manifest_path": None,
        "forecast_unavailable_reason": forecast_unavailable_reason,
    }
    if os.getenv("SNOW_MELT_PUBLISH_MODE", "local").lower() == "gcs":
        return _publish_gcs_current_only(region, current_dir, current_manifest, published)

    _write_json_atomically(
        runs_dir(region.processed_slug) / "latest.json",
        {
            "run_id": current_manifest["run_id"],
            "run_manifest_path": str(current_manifest_path),
            "run_timestamp": current_manifest["run_timestamp"],
            "model_version": current_manifest["model_version"],
        },
    )
    _write_json_atomically(runs_dir(region.processed_slug) / "latest-publication.json", published)
    return published


def _publish_gcs_current_only(
    region: RegionConfig,
    current_dir: Path,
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
    current_manifest_path = current_dir / "run_manifest.json"
    for output in current_manifest.get("outputs", {}).values():
        local_path = Path(output["path"])
        relative_path = local_path.relative_to(current_dir)
        output["path"] = str(final_current_dir / relative_path)
    current_manifest_path.write_text(
        json.dumps(current_manifest, indent=2) + "\n", encoding="utf-8"
    )
    published["current_manifest_path"] = str(final_current_dir / current_manifest_path.name)

    client = storage.Client()
    bucket = client.bucket(bucket_name)
    for local_path in sorted(current_dir.rglob("*")):
        if not local_path.is_file():
            continue
        relative_path = local_path.relative_to(current_dir).as_posix()
        object_name = f"{(release_rel / 'current').as_posix()}/{relative_path}"
        blob = bucket.blob(object_name)
        blob.upload_from_filename(str(local_path), if_generation_match=0)
        if not blob.exists(client=client):
            raise OSError(f"Uploaded release object cannot be read: {object_name}")

    pointer = bucket.blob(f"runs/{region.processed_slug}/latest-publication.json")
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


def _dem_elevation_on_grid(
    dem_path: Path,
    shape: tuple[int, int],
    transform,
    crs,
) -> np.ndarray:
    """Bilinearly sample DEM elevation at the destination gridpoint centers."""
    elevation = np.full(shape, NODATA_FLOAT, dtype="float32")
    with rasterio.open(dem_path) as dem:
        reproject(
            source=rasterio.band(dem, 1),
            destination=elevation,
            src_transform=dem.transform,
            src_crs=dem.crs,
            src_nodata=dem.nodata if dem.nodata is not None else NODATA_FLOAT,
            dst_transform=transform,
            dst_crs=crs,
            dst_nodata=NODATA_FLOAT,
            resampling=Resampling.bilinear,
        )
    return elevation


def _get_ndfd_intervals(
    start: datetime,
    interval_hours: int,
    horizon_hours: int,
    region: RegionConfig,
    *,
    anchor: datetime,
    target_path: Path,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Load spatial NDFD temperature and QPF fields and align them to the model grid."""
    target_time = start.astimezone(UTC)
    end_limit = target_time + timedelta(hours=horizon_hours)
    with tempfile.TemporaryDirectory(prefix="snow-ndfd-") as temporary:
        download_errors = []
        paths = [
            (name, Path(temporary) / f"{index}-{name}.bin", base)
            for index, base in enumerate(NDFD_GRIB_BASES)
            for name in (("temp", "qpf") if index == 0 else ("temp",))
        ]
        for name, path, base in paths:
            url = f"{base}/ds.{name}.bin"
            request = urllib.request.Request(url, headers={"User-Agent": NWS_USER_AGENT})
            context = ssl.create_default_context(cafile=certifi.where())
            try:
                with urllib.request.urlopen(request, timeout=120, context=context) as response:
                    path.write_bytes(response.read())
            except (OSError, TimeoutError) as error:
                download_errors.append(f"{name} from {base}: {error}")

        with rasterio.open(target_path) as target:
            bounds = target.bounds
            target_crs = target.crs
        resolution = 2500.0
        width = max(1, int(np.ceil((bounds.right - bounds.left) / resolution)))
        height = max(1, int(np.ceil((bounds.top - bounds.bottom) / resolution)))
        coarse_transform = from_bounds(
            bounds.left, bounds.bottom, bounds.right, bounds.top, width, height
        )
        shape = (height, width)
        model_coverage = np.zeros(shape, dtype="float32")
        with rasterio.open(target_path) as target:
            reproject(
                source=rasterio.band(target, 1),
                destination=model_coverage,
                src_transform=target.transform,
                src_crs=target.crs,
                dst_transform=coarse_transform,
                dst_crs=target_crs,
                src_nodata=target.nodata,
                dst_nodata=NODATA_FLOAT,
                resampling=Resampling.average,
            )
        model_mask = model_coverage != NODATA_FLOAT
        fields: dict[str, dict[datetime, np.ndarray]] = {"temp": {}, "qpf": {}}
        temperature_reference_elevations: dict[datetime, np.ndarray] = {}
        native_elevation_cache: dict[tuple[Any, ...], np.ndarray] = {}
        issue_times: list[datetime] = []
        field_issue_times: dict[str, set[datetime]] = {"temp": set(), "qpf": set()}
        spatial_nodata_fill_counts = {"temp": 0, "qpf": 0}
        model_cell_count = int(model_mask.sum())
        if model_cell_count == 0:
            raise ValueError("Static DEM mask has no valid NDFD weather grid cells")
        grid_resolution = None
        for name, path, _ in paths:
            if not path.is_file():
                continue
            with rasterio.open(path) as source:
                grid_resolution = abs(float(source.transform.a))
                for band in range(1, source.count + 1):
                    tags = source.tags(band)
                    valid_epoch = tags.get("GRIB_VALID_TIME")
                    if valid_epoch is None:
                        continue
                    valid_time = datetime.fromtimestamp(int(valid_epoch), UTC)
                    if valid_time < target_time - timedelta(
                        hours=6
                    ) or valid_time > end_limit + timedelta(hours=6):
                        continue
                    ref_epoch = tags.get("GRIB_REF_TIME")
                    if not ref_epoch:
                        raise ValueError(f"NDFD {name} band is missing its issue time")
                    band_issue = datetime.fromtimestamp(int(ref_epoch), UTC)
                    if band_issue > target_time:
                        # Some NDFD files expose bands from an upcoming cycle
                        # before that cycle is valid for this run. Ignore them
                        # and keep earlier issued bands instead of failing the
                        # entire publication later.
                        continue
                    expected_unit = "[C]" if name == "temp" else "[kg/(m^2)]"
                    if tags.get("GRIB_UNIT") != expected_unit:
                        raise ValueError(f"Unexpected NDFD {name} units: {tags.get('GRIB_UNIT')}")
                    issue_times.append(band_issue)
                    field_issue_times[name].add(band_issue)
                    source_array = source.read(band).astype("float32")
                    source_nodata = source.nodata
                    if name == "temp":
                        # NDFD temperatures are located on the native GRIB
                        # grid. Sample the DEM at those native gridpoints,
                        # then warp that field with the temperatures onto the
                        # pipeline's coarse weather grid.
                        native_grid_key = (
                            (source.height, source.width),
                            tuple(source.transform),
                            str(source.crs),
                        )
                        aligned_elevation = native_elevation_cache.get(native_grid_key)
                        if aligned_elevation is None:
                            native_elevation = _dem_elevation_on_grid(
                                target_path,
                                (source.height, source.width),
                                source.transform,
                                source.crs,
                            )
                            aligned_elevation = np.full(shape, NODATA_FLOAT, dtype="float32")
                            reproject(
                                source=native_elevation,
                                destination=aligned_elevation,
                                src_transform=source.transform,
                                src_crs=source.crs,
                                src_nodata=NODATA_FLOAT,
                                dst_transform=coarse_transform,
                                dst_crs=target_crs,
                                dst_nodata=NODATA_FLOAT,
                                resampling=Resampling.bilinear,
                            )
                            native_elevation_cache[native_grid_key] = aligned_elevation
                        temperature_reference_elevations[valid_time] = aligned_elevation
                    aligned = np.full(shape, NODATA_FLOAT, dtype="float32")
                    reproject(
                        source=source_array,
                        destination=aligned,
                        src_transform=source.transform,
                        src_crs=source.crs,
                        src_nodata=source_nodata,
                        dst_transform=coarse_transform,
                        dst_crs=target_crs,
                        dst_nodata=NODATA_FLOAT,
                        resampling=Resampling.bilinear,
                    )
                    fields[name][valid_time] = aligned

    temperature = fields["temp"]
    qpf = fields["qpf"]
    qpf_download_failed = any(error.startswith("qpf from ") for error in download_errors)
    nws_metadata = {
        "issue_time": max(issue_times).isoformat().replace("+00:00", "Z") if issue_times else None,
        "updated_at": None,
        "field_issue_times": {
            key: [time.isoformat().replace("+00:00", "Z") for time in sorted(values)]
            for key, values in field_issue_times.items()
        },
        "retrieval_timestamp": utc_now(),
        "grid_data_url": list(NDFD_GRIB_BASES),
        "grid_resolution_m": grid_resolution,
        "weather_transform": coarse_transform,
        "weather_crs": target_crs,
        "download_errors": download_errors,
        "spatial_nodata_fill_counts": spatial_nodata_fill_counts,
    }
    if not temperature:
        return nws_metadata, []
    intervals: list[dict[str, Any]] = []
    filled_temperatures = {}
    begin = target_time
    while begin < end_limit:
        next_hour = begin.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        end = min(next_hour, end_limit)
        # NDFD QPF is a six-hour accumulation ending at its GRIB valid time.
        qpf_valid = next(
            (
                valid
                for valid in sorted(qpf)
                if valid - timedelta(hours=6) <= begin and valid >= end
            ),
            None,
        )
        temperature_valid = min(temperature, key=lambda valid: abs((valid - begin).total_seconds()))
        if abs((temperature_valid - begin).total_seconds()) > 3 * 3600:
            begin = end
            continue
        if temperature_valid not in filled_temperatures:
            temp_array = temperature[temperature_valid]
            temp_invalid = ~np.isfinite(temp_array) | (temp_array == NODATA_FLOAT)
            temp_missing = temp_invalid & model_mask
            if temp_missing.sum() / model_cell_count > MAX_SPATIAL_NODATA_FRACTION:
                begin = end
                continue
            filled_temperatures[temperature_valid] = _fill_sparse_grid_nodata(
                temp_array, temp_invalid, model_mask
            )
        temp_filled, temp_fill_count = filled_temperatures[temperature_valid]
        if temp_filled is None:
            begin = end
            continue

        if qpf_valid is None:
            # NDFD only emits QPF bands when measurable precipitation is
            # forecast. A missing band therefore represents a dry period when
            # the QPF file was retrieved successfully. If the download failed,
            # keep the forecast usable but record zero precipitation as an
            # explicit assumption.
            qpf_filled = np.zeros(shape, dtype="float32")
            qpf_fill_count = 0
            source = (
                "forecast assumption (NDFD QPF unavailable; zero precipitation)"
                if qpf_download_failed
                else "forecast assumption (NDFD has no QPF band; zero precipitation)"
            )
        else:
            qpf_array = qpf[qpf_valid]
            qpf_invalid = ~np.isfinite(qpf_array) | (qpf_array == NODATA_FLOAT) | (qpf_array < 0)
            qpf_missing = qpf_invalid & model_mask
            if qpf_missing.sum() / model_cell_count > MAX_SPATIAL_NODATA_FRACTION:
                begin = end
                continue
            qpf_filled, qpf_fill_count = _fill_sparse_grid_nodata(
                qpf_array, qpf_invalid, model_mask
            )
            if qpf_filled is None:
                begin = end
                continue
            source = "NWS NDFD"

        spatial_nodata_fill_counts["temp"] = max(
            spatial_nodata_fill_counts["temp"], temp_fill_count
        )
        spatial_nodata_fill_counts["qpf"] = max(spatial_nodata_fill_counts["qpf"], qpf_fill_count)
        # NDFD can have sparse holes inside the PNW mask as well as nodata
        # outside the rectangular model domain. Fill sparse holes from adjacent
        # valid cells and reject intervals with wider missing coverage.
        temp_array = temp_filled
        qpf_array = qpf_filled
        intervals.append(
            {
                "start_time": begin.isoformat().replace("+00:00", "Z"),
                "valid_time": end.isoformat().replace("+00:00", "Z"),
                "temperature_c": temp_array,
                "precipitation_mm": qpf_array * ((end - begin).total_seconds() / 21600),
                "duration_hours": (end - begin).total_seconds() / 3600,
                "weather_transform": coarse_transform,
                "weather_crs": target_crs,
                "weather_reference_elevation_m": temperature_reference_elevations.get(
                    temperature_valid
                ),
                "source": source,
            }
        )
        begin = end
    return nws_metadata, intervals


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


def _terrain_melt_factor(solar, southness, canopy, config):
    """Scale positive-temperature melt; missing terrain data is neutral."""
    solar = np.where(np.isfinite(solar) & (solar != NODATA_FLOAT), np.clip(solar, 0, 1), 0)
    southness = np.where(
        np.isfinite(southness) & (southness != NODATA_FLOAT), np.clip(southness, 0, 1), 0
    )
    canopy = np.where(np.isfinite(canopy) & (canopy != NODATA_BYTE), np.clip(canopy / 100, 0, 1), 0)
    return (
        1
        + solar * float(config.get("solar_melt_increase", 0))
        + southness * float(config.get("south_facing_melt_increase", 0))
    ) * (1 - canopy * float(config.get("canopy_melt_reduction", 0)))


def _weather_model_intervals(weather, source_time, config, transform, crs, handoff_time=None):
    """Split weather at frame boundaries, anchored to the forecast handoff when given."""
    frame_delta = timedelta(hours=int(config["frame_interval_hours"]))
    next_frame = (handoff_time or source_time) + frame_delta
    result = []
    expected = source_time
    for item in weather:
        if item.start != expected:
            raise ValueError(f"Weather intervals are not contiguous at {expected.isoformat()}")
        expected = item.end
        begin = item.start
        while begin < item.end:
            end = min(item.end, next_frame)
            if handoff_time is not None and begin < handoff_time < end:
                end = handoff_time
            fraction = (end - begin).total_seconds() / (item.end - item.start).total_seconds()
            result.append(
                {
                    "valid_time": end.isoformat(),
                    "duration_hours": (end - begin).total_seconds() / 3600,
                    "temperature_c": item.temperature_c,
                    "precipitation_mm": item.precipitation_mm * fraction,
                    "dry": not np.any(item.precipitation_mm),
                    "weather_transform": transform,
                    "weather_crs": crs,
                    "weather_reference_elevation_m": item.reference_elevation_m,
                    "emit_frame": end == next_frame or end == handoff_time,
                    "is_handoff": end == handoff_time and end != next_frame,
                }
            )
            if end == next_frame:
                if (
                    sum(bool(part["emit_frame"]) and not part["is_handoff"] for part in result)
                    == 14
                ):
                    return result
                next_frame += frame_delta
            begin = end
    return result


def _write_forecast_frames(
    current_dir: Path,
    sequence_dir: Path,
    region: RegionConfig,
    current_config: dict[str, Any],
    forecast_config: dict[str, Any],
    intervals: list[dict[str, Any]],
    source_time: datetime,
) -> list[dict[str, Any]]:
    static_dir = processed_static_dir(region.processed_slug)
    depth_path = current_dir / "snow_depth_modeled_30m.tif"
    with rasterio.open(depth_path) as ds:
        profile = tiled_profile(ds.profile)
    profile.update(dtype="float32", nodata=NODATA_FLOAT, count=1)
    frame_steps = [step for step in intervals if step.get("emit_frame", True)]
    frame_paths = [
        sequence_dir / f"frame_{index:02d}_depth_cm.tif" for index in range(len(frame_steps) + 1)
    ]
    # The weather grid is shared. Compute its fallback reference only once per grid.
    references = {}
    steps = []
    for step in intervals:
        reference = step.get("weather_reference_elevation_m")
        if reference is None:
            shape = np.asarray(step["temperature_c"]).shape
            transform, crs = step["weather_transform"], step["weather_crs"]
            key = (shape, tuple(transform), str(crs))
            if key not in references:
                references[key] = _dem_elevation_on_grid(
                    static_dir / "elevation_30m.tif", shape, transform, crs
                )
            reference = references[key]
        steps.append({**step, "weather_reference_elevation_m": reference})

    def calculate(window):
        def read(path):
            with rasterio.open(path) as ds:
                return ds.read(1, window=window).astype("float32", copy=False)

        depth = read(depth_path)
        swe = read(current_dir / "swe_baseline_30m.tif")
        elevation = read(static_dir / "elevation_30m.tif")
        valid = (depth != NODATA_FLOAT) & (swe != NODATA_FLOAT) & (elevation != NODATA_FLOAT)
        melt_factor = 1.0
        if any(
            forecast_config.get(key, 0)
            for key in (
                "solar_melt_increase",
                "south_facing_melt_increase",
                "canopy_melt_reduction",
            )
        ):
            melt_factor = _terrain_melt_factor(
                read(static_dir / "solar_exposure_30m.tif"),
                read(static_dir / "southness_30m.tif"),
                read(static_dir / "canopy_30m.tif"),
                forecast_config,
            )
        return _forecast_tile(
            depth,
            elevation,
            valid,
            melt_factor,
            steps,
            forecast_config,
            rasterio.windows.transform(window, profile["transform"]),
            profile["crs"],
        )

    with ExitStack() as stack:
        writers = [stack.enter_context(rasterio.open(path, "w", **profile)) for path in frame_paths]

        def write(window, frames):
            for writer, data in zip(writers, frames, strict=True):
                writer.write(data, 1, window=window)

        process_tiles(profile["width"], profile["height"], calculate, write)

    records = [_frame_record(sequence_dir, 0, source_time, frame_paths[0].name)]
    for index, step in enumerate(frame_steps, 1):
        record = _frame_record(
            sequence_dir, index, datetime.fromisoformat(step["valid_time"]), frame_paths[index].name
        )
        if step.get("is_handoff"):
            record["is_handoff"] = True
        records.append(record)
    return records


def _bilinear_plan(source_shape, st, sc, target_shape, tt, tc):
    """Cache 1D source indices and weights for supported north-up upsampling."""
    if sc != tc or st.b or st.d or tt.b or tt.d:
        return None
    if st.a <= 0 or st.e >= 0 or tt.a <= 0 or tt.e >= 0:
        return None
    # Fast path only for upsampling. GDAL's downsampling filter is different.
    if abs(tt.a) > abs(st.a) or abs(tt.e) > abs(st.e):
        return None
    cols = (tt.c + (np.arange(target_shape[1]) + 0.5) * tt.a - st.c) / st.a - 0.5
    rows = (tt.f + (np.arange(target_shape[0]) + 0.5) * tt.e - st.f) / st.e - 0.5
    left, top = np.floor(cols).astype("intp"), np.floor(rows).astype("intp")
    if left.min() < 0 or top.min() < 0:
        return None
    if left.max() + 1 >= source_shape[1] or top.max() + 1 >= source_shape[0]:
        return None
    return (
        left,
        top,
        (cols - left).astype("float32"),
        (rows - top).astype("float32"),
    )


def _apply_bilinear_plan(field, plan):
    """Interpolate coarse rows first, then expand vertically onto the tile."""
    field = np.asarray(field, dtype="float32")
    left, top, fx, fy = plan
    r0, r1, c0, c1 = top.min(), top.max() + 2, left.min(), left.max() + 2
    # Validate the small coarse-grid footprint, rather than four 30 m gathers.
    footprint = field[r0:r1, c0:c1]
    if np.any(~np.isfinite(footprint) | (footprint == NODATA_FLOAT)):
        return None
    row_strip = field[r0:r1]
    horizontal = row_strip[:, left] * (1 - fx) + row_strip[:, left + 1] * fx
    result = horizontal[top - r0] * (1 - fy[:, None]) + horizontal[top + 1 - r0] * fy[:, None]
    return result.astype("float32", copy=False)


def _forecast_tile(depth, elevation, valid, melt_factor, steps, config, transform, crs):
    frames = [depth]
    depth = depth.copy()
    ratio = float(config["snow_to_liquid_ratio"])
    lapse = float(config["lapse_rate_c_per_km"])
    melt_rate = float(config["temperature_index_melt_mm_swe_per_c_day"])
    plans, corrections = {}, {}
    previous_key = None
    scratch = np.empty_like(depth)

    def project(field, grid, plan):
        result = _apply_bilinear_plan(field, plan) if plan is not None else None
        if result is None:
            # Preserve GDAL's behavior at source edges and incomplete footprints.
            result = np.full(elevation.shape, NODATA_FLOAT, dtype="float32")
            reproject(
                source=np.asarray(field, dtype="float32"),
                destination=result,
                src_transform=grid[0],
                src_crs=grid[1],
                src_nodata=NODATA_FLOAT,
                dst_transform=transform,
                dst_crs=crs,
                dst_nodata=NODATA_FLOAT,
                resampling=Resampling.bilinear,
            )
        return result

    for step in steps:
        grid = (step["weather_transform"], step["weather_crs"])
        temperature = step["temperature_c"]
        reference = step["weather_reference_elevation_m"]
        grid_key = (temperature.shape, tuple(grid[0]), str(grid[1]))
        if grid_key not in plans:
            plans[grid_key] = _bilinear_plan(
                temperature.shape, grid[0], grid[1], elevation.shape, transform, crs
            )
        plan = plans[grid_key]
        key = (id(temperature), id(reference), grid_key)
        if key != previous_key:
            correction_key = (id(reference), grid_key)
            if correction_key not in corrections:
                reference_elevation = project(reference, grid, plan)
                reference_valid = (
                    valid
                    & np.isfinite(elevation)
                    & np.isfinite(reference_elevation)
                    & (reference_elevation != NODATA_FLOAT)
                )
                # Bound memory even when each interval has its own reference field.
                if len(corrections) >= 4:
                    corrections.pop(next(iter(corrections)))
                corrections[correction_key] = (
                    lapse * (elevation - reference_elevation) / 1000,
                    reference_valid,
                )
            correction, reference_valid = corrections[correction_key]
            local_temperature = project(temperature, grid, plan)
            weather_valid = (
                reference_valid
                & np.isfinite(local_temperature)
                & (local_temperature != NODATA_FLOAT)
            )
            local_temperature -= correction
            local_temperature[~weather_valid] = NODATA_FLOAT
            previous_key = key

        if not step.get("dry", False):
            precip = project(step["precipitation_mm"], grid, plan)
            np.divide(precip, 10, out=scratch)
            np.multiply(scratch, ratio, out=scratch)
            snow = (
                (local_temperature <= 0)
                & (local_temperature != NODATA_FLOAT)
                & (precip != NODATA_FLOAT)
            )
            np.add(depth, scratch, out=depth, where=snow)
        np.maximum(local_temperature, 0, out=scratch)
        scratch *= melt_rate
        scratch *= melt_factor
        scratch *= float(step["duration_hours"]) / 24
        scratch /= 10
        scratch *= ratio
        depth -= scratch
        np.clip(depth, 0, 1000, out=depth)
        depth[~valid] = NODATA_FLOAT
        if step.get("emit_frame", True):
            frames.append(depth.copy())
    return frames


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
        "elevation_reference_30m.tif": ("elevation_reference", NODATA_FLOAT),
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
    if not 2 <= len(frames) <= 16:
        raise ValueError(
            f"Forecast sequence must contain a baseline and 1-15 frames, got {len(frames)}"
        )
    dem_grid = raster_grid_signature(dem_path)
    previous_time = None
    interval = int(forecast_config["frame_interval_hours"])
    baseline_time = datetime.fromisoformat(frames[0]["valid_time"])
    handoff_time = datetime.fromisoformat(manifest["forecast_sequence"]["weather_start_time"])
    if datetime.fromisoformat(frames[-1]["valid_time"]) <= handoff_time:
        raise ValueError("Forecast sequence has no frame after the weather handoff")
    handoff_count = 0
    previous_regular_time = baseline_time
    for index, frame in enumerate(frames):
        if frame.get("index") != index:
            raise ValueError("Forecast frame indices are not contiguous")
        valid_time = datetime.fromisoformat(frame["valid_time"])
        if previous_time is not None and valid_time <= previous_time:
            raise ValueError("Forecast frame times are not increasing")
        if frame.get("is_handoff"):
            handoff_count += 1
            if valid_time != handoff_time or handoff_count > 1:
                raise ValueError("Forecast handoff frame time is invalid")
            previous_regular_time = valid_time
        elif index:
            if valid_time - previous_regular_time != timedelta(hours=interval):
                raise ValueError("Forecast valid times do not match the configured frame interval")
            previous_regular_time = valid_time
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
