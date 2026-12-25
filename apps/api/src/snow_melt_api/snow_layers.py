from __future__ import annotations

import importlib.util
import io
import json
import math
import os
import re
import threading
import time
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Response

from snow_melt_api.debug_layers import LayerSpec, colorize, static_dir

REGION = os.getenv("SNOW_MELT_REGION", "mt_hood").strip() or "mt_hood"
CM_PER_INCH = 2.54
NODATA_FLOAT = -9999.0
PUBLICATION_CACHE_SECONDS = max(0, int(os.getenv("SNOW_MELT_PUBLICATION_CACHE_SECONDS", "30")))
_PUBLICATION_POINTER_CACHE: dict[str, tuple[float, dict[str, Any] | None]] = {}
_PUBLICATION_POINTER_LOCK = threading.Lock()
IMMUTABLE_TILE_CACHE = "public, max-age=31536000, immutable"
# Public raster tile format: one byte palette index per pixel, decoded by the
# browser as an RGBA PNG. Keep these values in sync with MapView's raster source.
SNOW_TILE_SIZE = 512
MAX_SNOW_TILE_ZOOM = 11
# Public tile URLs include a renderer version (currently v7). Bump it whenever
# tile dimensions or encoding changes so cached PNGs keep their original format.
SNOW_SPECS = {
    "modeled_depth": LayerSpec(
        "modeled_depth", "snow_depth_modeled_30m.tif", "Modeled depth", "cm", (0, 635), "snow_depth"
    ),
    "baseline_depth": LayerSpec(
        "baseline_depth",
        "snow_depth_baseline_30m.tif",
        "Baseline depth",
        "cm",
        (0, 635),
        "snow_depth",
    ),
}


def _indexed_snow_image(data):
    """Encode snow depth as a shared 8-bit PNG palette index.

    Palette index 0 is transparent. Indices 1 through 255 represent the
    current snow-depth color ramp from just above 0 cm through its 60-inch cap.
    """
    import numpy as np
    from PIL import Image

    max_color_depth_cm = 60 * CM_PER_INCH
    color_stops_cm = np.array([0, 1, 2, 3, 6, 12, 24, 60], dtype="float32") * CM_PER_INCH
    colors = np.array(
        [
            (159, 232, 243),
            (93, 193, 235),
            (68, 145, 228),
            (87, 103, 218),
            (132, 75, 203),
            (181, 57, 178),
            (208, 45, 130),
            (149, 31, 79),
        ],
        dtype="uint8",
    )

    palette_depth_cm = np.arange(256, dtype="float32") * (max_color_depth_cm / 255)
    palette_rgb = np.empty((256, 3), dtype="uint8")
    for channel in range(3):
        palette_rgb[:, channel] = np.interp(
            palette_depth_cm, color_stops_cm, colors[:, channel]
        ).astype("uint8")

    palette_alpha = np.zeros(256, dtype="uint8")
    palette_alpha[1:] = np.rint(
        np.interp(
            palette_depth_cm[1:],
            [24 * CM_PER_INCH, max_color_depth_cm],
            [185, 255],
        )
    ).astype("uint8")

    indices = np.zeros(data.shape, dtype="uint8")
    visible = np.isfinite(data) & (data > 0)
    quantized = np.rint(
        np.clip(data[visible], 0, max_color_depth_cm) / max_color_depth_cm * 255
    ).astype("uint8")
    indices[visible] = np.maximum(quantized, 1)

    image = Image.fromarray(indices, mode="P")
    image.putpalette(palette_rgb.reshape(-1).tolist())
    return image, palette_alpha.tobytes()


def runs_dir(data_root: Path) -> Path:
    return data_root / "runs" / REGION


def latest_run(data_root: Path) -> tuple[dict[str, Any], Path] | None:
    publication = _latest_publication(data_root)
    if publication is not None:
        manifest_path = Path(publication.get("current_manifest_path", ""))
        try:
            manifest_path.resolve().relative_to(runs_dir(data_root).resolve())
        except ValueError:
            return None
        if manifest_path.is_file():
            return json.loads(manifest_path.read_text(encoding="utf-8")), manifest_path.parent
    latest_path = runs_dir(data_root) / "latest.json"
    if not latest_path.exists():
        return None
    latest = json.loads(latest_path.read_text(encoding="utf-8"))
    manifest_path = Path(latest.get("run_manifest_path", ""))
    try:
        manifest_path.resolve().relative_to(runs_dir(data_root).resolve())
    except ValueError:
        return None
    if not manifest_path.exists():
        manifest_path = runs_dir(data_root) / latest["run_id"] / "run_manifest.json"
    if not manifest_path.exists():
        return None
    return json.loads(manifest_path.read_text(encoding="utf-8")), manifest_path.parent


def latest_metadata(data_root: Path) -> dict[str, Any]:
    run = latest_run(data_root)
    if run is None:
        return {
            "region": "Pacific Northwest (Oregon, Washington, and Idaho)" if REGION == "pnw" else "Mt. Hood pilot area",
            "modelVersion": "not-run",
            "runTimestamp": None,
            "dataFreshness": "No model run yet",
            "sources": [],
        }
    manifest, _run_dir = run
    run_id = manifest.get("run_id")
    tile_root = f"/api/tiles/v7/snow/{run_id}" if _safe_run_id(run_id) else "/api/tiles/snow"
    sources = [
        {
            "name": source.get("name"),
            "timestamp": source.get("source_timestamp"),
            "retrievedAt": source.get("retrieval_timestamp"),
            "url": source.get("url"),
        }
        for source in manifest.get("sources", [])
    ]
    retrieved = [source.get("retrievedAt") for source in sources if source.get("retrievedAt")]
    freshness = f"Retrieved {max(retrieved)}" if retrieved else "Latest run available"
    return {
        "region": manifest.get(
            "region_name",
            "Pacific Northwest (Oregon, Washington, and Idaho)" if REGION == "pnw" else "Mt. Hood pilot area",
        ),
        "modelVersion": manifest.get("model_version"),
        "runTimestamp": manifest.get("run_timestamp"),
        "dataFreshness": freshness,
        "binaryThreshold": manifest.get("binary_threshold", 0.5),
        "tileUrl": f"{tile_root}/modeled_depth/{{z}}/{{x}}/{{y}}.png"
        if _safe_run_id(run_id)
        else "/api/tiles/snow/{z}/{x}/{y}.png",
        "snowLayers": [
            {
                "id": layer_id,
                "displayName": spec.display_name,
                "units": spec.units,
                "valueRange": list(spec.value_range),
                "colorRamp": spec.color_ramp,
                "tileUrl": f"{tile_root}/{layer_id}/{{z}}/{{x}}/{{y}}.png",
            }
            for layer_id, spec in SNOW_SPECS.items()
        ],
        "primaryLayer": "snowDepth",
        "primaryUnits": "cm",
        "sources": sources,
    }


def _forecast_frame_label(frame: dict[str, Any], sequence: dict[str, Any]) -> str:
    if frame.get("index") == 0:
        return "SNODAS estimate" if sequence.get("source_valid_time") else "Current"
    provenance = sequence.get("weather_provenance") or []
    try:
        valid = datetime.fromisoformat(frame["valid_time"])
        handoff = datetime.fromisoformat(sequence["forecast_handoff_time"])
        if provenance and valid <= handoff:
            gaps = sequence.get("forecast_filled_gaps") or []
            if any(datetime.fromisoformat(gap["start_time"]) < valid for gap in gaps):
                return "Estimate with forecast-filled weather"
            assumed_gaps = sequence.get("forecast_assumed_gaps") or []
            if any(datetime.fromisoformat(gap["start_time"]) < valid for gap in assumed_gaps):
                return "Estimate with assumed weather"
            return "Analysis-based estimate"
        assumed_gaps = sequence.get("forecast_assumed_gaps") or []
        if any(datetime.fromisoformat(gap["start_time"]) < valid for gap in assumed_gaps):
            return "Forecast with assumed weather"
    except (KeyError, TypeError, ValueError):
        pass
    return "Forecast"


def latest_forecast_metadata(data_root: Path) -> dict[str, Any]:
    run = latest_forecast_run(data_root)
    if run is None:
        publication = _latest_publication(data_root)
        unavailable_reason = (publication or {}).get("forecast_unavailable_reason")
        return {
            "available": False,
            "status": (
                f"Current estimate is published; forecast unavailable: {unavailable_reason}."
                if unavailable_reason
                else "No forecast sequence has been published."
            ),
            "snapshots": [],
        }
    manifest, _run_dir = run
    current_id, forecast_id = manifest.get("current_run_id"), manifest.get("run_id")
    versioned = _safe_run_id(current_id) and _safe_run_id(forecast_id)
    nws = manifest.get("nws", {})
    sequence = manifest.get("forecast_sequence", {})
    frames = manifest.get("frames", [])
    interval_hours = sequence.get("frame_interval_hours")
    return {
        "available": True,
        "status": "Experimental forecast; not validated for operational use.",
        "issueTime": nws.get("issue_time") or nws.get("updated_at"),
        "inputUpdateTime": nws.get("updated_at"),
        "sourceValidTime": sequence.get("source_valid_time"),
        "weatherStartTime": sequence.get("weather_start_time"),
        "unmodeledGapSeconds": sequence.get("unmodeled_gap_seconds"),
        "gapAssumption": sequence.get("gap_assumption"),
        "analysisHandoffTime": sequence.get("analysis_handoff_time"),
        "forecastHandoffTime": sequence.get("forecast_handoff_time"),
        "analysisSources": sequence.get("analysis_sources", []),
        "weatherProvenance": sequence.get("weather_provenance", []),
        "forecastFilledGaps": sequence.get("forecast_filled_gaps", []),
        "forecastAssumedGaps": sequence.get("forecast_assumed_gaps", []),
        "frameIntervalHours": interval_hours,
        "currentRunTimestamp": manifest.get("run_timestamp"),
        "horizonHours": sequence.get("forecast_horizon_hours"),
        "confidence": "Low; NWS grid weather is coarse for mountain terrain and this heuristic is unvalidated.",
        "source": nws.get("source", "National Weather Service NDFD gridded forecast"),
        "sourceUrl": nws.get("grid_data_url"),
        "sourceDownloadErrors": nws.get("download_errors", []),
        "spatialNodataFillCounts": nws.get("spatial_nodata_fill_counts", {}),
        "snapshots": [
            {
                "step": frame.get("index"),
                "validTime": frame.get("valid_time"),
                "label": _forecast_frame_label(frame, sequence),
                "tileUrl": (
                    f"/api/tiles/v7/forecast/{current_id}/{forecast_id}/{frame.get('index')}/{{z}}/{{x}}/{{y}}.png"
                    if versioned
                    else f"/api/tiles/forecast/{frame.get('index')}/{{z}}/{{x}}/{{y}}.png"
                ),
            }
            for frame in frames
        ],
    }


def latest_forecast_run(data_root: Path) -> tuple[dict[str, Any], Path] | None:
    pointer = _latest_publication(data_root)
    if pointer is None:
        return None
    manifest_path = Path(pointer.get("forecast_manifest_path") or "")
    try:
        manifest_path.resolve().relative_to(runs_dir(data_root).resolve())
    except ValueError:
        return None
    if not manifest_path.is_file():
        return None
    return json.loads(manifest_path.read_text(encoding="utf-8")), manifest_path.parent


def _latest_publication(data_root: Path) -> dict[str, Any] | None:
    bucket_name = os.getenv("SNOW_MELT_GCS_DATA_BUCKET", "").strip()
    if not bucket_name:
        path = runs_dir(data_root) / "latest-publication.json"
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    now = time.monotonic()
    with _PUBLICATION_POINTER_LOCK:
        cached = _PUBLICATION_POINTER_CACHE.get(bucket_name)
        if cached and now - cached[0] < PUBLICATION_CACHE_SECONDS:
            return cached[1]
    from google.api_core.exceptions import NotFound
    from google.cloud import storage

    blob = storage.Client().bucket(bucket_name).blob(f"runs/{REGION}/latest-publication.json")
    try:
        publication = json.loads(blob.download_as_text())
    except NotFound:
        publication = None
    with _PUBLICATION_POINTER_LOCK:
        _PUBLICATION_POINTER_CACHE[bucket_name] = (now, publication)
    return publication


def _safe_run_id(value: Any) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(r"[A-Za-z0-9_-]+", value))


def forecast_tile_response(
    data_root: Path,
    frame_index: int,
    z: int,
    x: int,
    y: int,
    *,
    current_id: str | None = None,
    forecast_id: str | None = None,
) -> Response:
    run = latest_forecast_run(data_root)
    if run is None:
        raise HTTPException(status_code=404, detail="No published forecast sequence is available")
    manifest, run_dir = run
    if current_id is not None and (
        manifest.get("current_run_id") != current_id or manifest.get("run_id") != forecast_id
    ):
        raise HTTPException(status_code=404, detail="Forecast publication is no longer current")
    frames = manifest.get("frames", [])
    if (
        frame_index < 0
        or frame_index >= len(frames)
        or z < 0
        or z > MAX_SNOW_TILE_ZOOM
        or x < 0
        or y < 0
        or x >= 2**z
        or y >= 2**z
    ):
        raise HTTPException(status_code=404, detail="Forecast frame or tile is unavailable")
    filename = frames[frame_index].get("depth_path", "")
    if not isinstance(filename, str) or Path(filename).name != filename:
        raise HTTPException(status_code=404, detail="Forecast frame path is invalid")
    path = run_dir / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Forecast frame raster is missing")
    try:
        import mercantile
        import numpy as np
        import rasterio
        from rasterio.enums import Resampling
        from rasterio.transform import from_bounds

        if importlib.util.find_spec("PIL") is None:
            raise ImportError("Pillow is not installed")
    except ImportError as exc:
        raise HTTPException(
            status_code=503, detail="Raster tile dependencies are not installed"
        ) from exc
    bounds = mercantile.xy_bounds(x, y, z)
    destination = np.full((SNOW_TILE_SIZE, SNOW_TILE_SIZE), np.nan, dtype="float32")
    transform = from_bounds(
        bounds.left, bounds.bottom, bounds.right, bounds.top, SNOW_TILE_SIZE, SNOW_TILE_SIZE
    )
    with rasterio.open(path) as source:
        _reproject_band(source, destination, transform, Resampling.bilinear)
    buffer = io.BytesIO()
    image, transparency = _indexed_snow_image(destination)
    image.save(buffer, format="PNG", transparency=transparency, compress_level=6)
    return Response(
        content=buffer.getvalue(),
        media_type="image/png",
        headers={"Cache-Control": IMMUTABLE_TILE_CACHE if current_id is not None else "no-cache"},
    )


def forecast_inspect(data_root: Path, frame_index: int, lat: float, lon: float) -> dict[str, Any]:
    run = latest_forecast_run(data_root)
    if run is None:
        raise HTTPException(status_code=404, detail="No published forecast sequence is available")
    manifest, run_dir = run
    frames = manifest.get("frames", [])
    if frame_index < 0 or frame_index >= len(frames):
        raise HTTPException(status_code=404, detail="Forecast frame is unavailable")
    filename = frames[frame_index].get("depth_path", "")
    if not isinstance(filename, str) or Path(filename).name != filename:
        raise HTTPException(status_code=404, detail="Forecast frame path is invalid")
    depth_cm, cell = _sample_bilinear(run_dir / filename, lat, lon, None)
    return {
        "frameIndex": frame_index,
        "validTime": frames[frame_index].get("valid_time"),
        "cell": cell,
        "snowDepthCm": depth_cm,
        "snowDepthIn": None if depth_cm is None else depth_cm / CM_PER_INCH,
        "forecastConfigVersion": manifest.get("forecast_config_version"),
    }


def snow_tile_response(
    data_root: Path,
    z: int,
    x: int,
    y: int,
    layer: str = "modeled_depth",
    *,
    current_id: str | None = None,
) -> Response:
    if z < 0 or z > MAX_SNOW_TILE_ZOOM or x < 0 or y < 0 or x >= 2**z or y >= 2**z:
        raise HTTPException(status_code=404, detail="Snow tile is unavailable")
    run = latest_run(data_root)
    if run is None:
        raise HTTPException(status_code=404, detail="No snow model run is available")
    spec = SNOW_SPECS.get(layer)
    if spec is None:
        raise HTTPException(status_code=404, detail="Unknown snow layer")
    _manifest, run_dir = run
    if current_id is not None and _manifest.get("run_id") != current_id:
        raise HTTPException(status_code=404, detail="Snow publication is no longer current")
    path = run_dir / spec.filename
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"{spec.display_name} raster is missing")
    try:
        import mercantile
        import numpy as np
        import rasterio
        from rasterio.enums import Resampling
        from rasterio.transform import from_bounds

        if importlib.util.find_spec("PIL") is None:
            raise ImportError("Pillow is not installed")
    except ImportError as exc:
        raise HTTPException(
            status_code=503, detail="Raster tile dependencies are not installed"
        ) from exc

    bounds = mercantile.xy_bounds(x, y, z)
    dst = np.full((SNOW_TILE_SIZE, SNOW_TILE_SIZE), np.nan, dtype="float32")
    dst_transform = from_bounds(
        bounds.left, bounds.bottom, bounds.right, bounds.top, SNOW_TILE_SIZE, SNOW_TILE_SIZE
    )
    with rasterio.open(path) as source:
        _reproject_band(source, dst, dst_transform, Resampling.bilinear)
    image, transparency = _indexed_snow_image(dst)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", transparency=transparency, compress_level=6)
    return Response(
        content=buffer.getvalue(),
        media_type="image/png",
        headers={"Cache-Control": IMMUTABLE_TILE_CACHE if current_id is not None else "no-cache"},
    )


def admin_preview_tile_response(
    data_root: Path,
    z: int,
    x: int,
    y: int,
    config: dict[str, Any],
) -> Response:
    run = latest_run(data_root)
    if run is None:
        raise HTTPException(
            status_code=404, detail="No current snow baseline is available for preview"
        )
    _manifest, run_dir = run
    baseline_path = run_dir / "snow_depth_snodas_30m.tif"
    swe_path = run_dir / "swe_baseline_30m.tif"
    if not baseline_path.is_file() or not swe_path.is_file():
        raise HTTPException(
            status_code=409,
            detail="Current run predates draft preview inputs; publish a new sequence first",
        )
    try:
        import mercantile
        from PIL import Image
        from rasterio.enums import Resampling
        from rasterio.transform import from_bounds
    except ImportError as exc:
        raise HTTPException(
            status_code=503, detail="Raster tile dependencies are not installed"
        ) from exc

    bounds = mercantile.xy_bounds(x, y, z)
    dst_transform = from_bounds(bounds.left, bounds.bottom, bounds.right, bounds.top, 256, 256)
    arrays = {
        "snow_depth": _tile_array(baseline_path, dst_transform, Resampling.bilinear),
        "swe": _tile_array(swe_path, dst_transform, Resampling.bilinear),
        "elevation": _tile_array(
            static_dir(data_root) / "elevation_30m.tif", dst_transform, Resampling.bilinear
        ),
        "northness": _tile_array(
            static_dir(data_root) / "northness_30m.tif", dst_transform, Resampling.bilinear
        ),
        "southness": _tile_array(
            static_dir(data_root) / "southness_30m.tif", dst_transform, Resampling.bilinear
        ),
        "solar": _tile_array(
            static_dir(data_root) / "solar_exposure_30m.tif", dst_transform, Resampling.bilinear
        ),
        "canopy": _tile_array(
            static_dir(data_root) / "canopy_30m.tif", dst_transform, Resampling.bilinear
        ),
    }
    reference = run_dir / "elevation_reference_30m.tif"
    elevation_reference = (
        _tile_array(reference, dst_transform, Resampling.bilinear)
        if reference.is_file()
        else _elevation_median_m(str(static_dir(data_root)))
    )
    depth, _probability = _apply_current_config(arrays, config, elevation_reference)
    rgba = colorize(depth, SNOW_SPECS["modeled_depth"])
    buffer = io.BytesIO()
    Image.fromarray(rgba, mode="RGBA").save(buffer, format="PNG")
    return Response(
        content=buffer.getvalue(),
        media_type="image/png",
        headers={"Cache-Control": "private, no-store"},
    )


def admin_preview_inspect(
    data_root: Path,
    lat: float,
    lon: float,
    config: dict[str, Any],
) -> dict[str, Any]:
    run = latest_run(data_root)
    if run is None:
        raise HTTPException(
            status_code=404, detail="No current snow baseline is available for preview"
        )
    manifest, run_dir = run
    if not (run_dir / "snow_depth_snodas_30m.tif").is_file():
        raise HTTPException(
            status_code=409,
            detail="Current run predates draft preview inputs; publish a new sequence first",
        )
    cell = None
    depth, cell = _sample(run_dir / "snow_depth_snodas_30m.tif", lat, lon, cell)
    swe, _ = _sample(run_dir / "swe_baseline_30m.tif", lat, lon, cell)
    terrain = {}
    for key, filename in {
        "elevation": "elevation_30m.tif",
        "northness": "northness_30m.tif",
        "southness": "southness_30m.tif",
        "solar": "solar_exposure_30m.tif",
        "canopy": "canopy_30m.tif",
    }.items():
        terrain[key], _ = _sample(static_dir(data_root) / filename, lat, lon, None)
    if cell is None:
        raise HTTPException(status_code=404, detail="No current baseline covers that point")
    values = {
        key: np_value(value) for key, value in {"snow_depth": depth, "swe": swe, **terrain}.items()
    }
    values["baseline"] = (
        max(values["snow_depth"], values["swe"] * float(config["depth_to_swe_multiplier"]))
        if math.isfinite(values["snow_depth"]) and math.isfinite(values["swe"])
        else float("nan")
    )
    reference = run_dir / "elevation_reference_30m.tif"
    elevation_reference = (
        np_value(_sample(reference, lat, lon, cell)[0])
        if reference.is_file()
        else _elevation_median_m(str(static_dir(data_root)))
    )
    depth, probability = _apply_current_config(
        {key: np_value(value) for key, value in values.items()},
        config,
        elevation_reference,
    )
    depth_value = float(depth) if math.isfinite(float(depth)) else None
    probability_value = float(probability) if math.isfinite(float(probability)) else None
    return {
        "lat": lat,
        "lon": lon,
        "cell": cell,
        "baselineSnowDepthCm": values["baseline"] if math.isfinite(values["baseline"]) else None,
        "previewSnowDepthCm": depth_value,
        "previewSnowDepthIn": None if depth_value is None else depth_value / CM_PER_INCH,
        "previewProbability": probability_value,
        "previewSnowBinary": None
        if probability_value is None
        else int(probability_value >= config["binary_threshold"]),
        "currentConfigPreviewOnly": True,
        "baseRunId": manifest.get("run_id"),
        "terrain": terrain,
    }


def np_value(value: float | None) -> float:
    return float("nan") if value is None else float(value)


def _apply_current_config(arrays, config: dict[str, Any], elevation_reference):
    import numpy as np

    baseline = np.maximum(
        arrays["snow_depth"], arrays["swe"] * float(config["depth_to_swe_multiplier"])
    )
    valid = np.isfinite(baseline) & (baseline != NODATA_FLOAT) & np.isfinite(elevation_reference)
    for key in ("swe", "elevation", "northness", "southness", "solar", "canopy"):
        valid &= np.isfinite(arrays[key])
    solar_factor = -(np.clip(arrays["solar"], 0, 1) * float(config["solar_max_reduction"]))
    aspect_factor = -(
        np.clip(arrays["southness"], 0, 1) * float(config["aspect_southness_max_reduction"])
    )
    elevation_factor = np.clip(
        (arrays["elevation"] - elevation_reference)
        / 1000
        * float(config["elevation_retention_per_1000m"]),
        -0.5,
        0.5,
    )
    canopy_factor = -np.where(
        (baseline > 2) & (baseline < 60),
        np.clip(arrays["canopy"] / 100, 0, 1) * float(config["canopy_marginal_max_reduction"]),
        0,
    )
    factor = np.clip(1 + solar_factor + aspect_factor + elevation_factor + canopy_factor, 0.15, 1.5)
    depth = np.clip(baseline * factor, 0, 1000)
    depth_ramp = config["depth_probability_ramp_cm"]
    swe_ramp = config["swe_probability_ramp_cm"]
    depth_probability = np.clip(
        (depth - depth_ramp[0]) / max(depth_ramp[1] - depth_ramp[0], 0.001), 0, 1
    )
    swe_probability = np.clip(
        (arrays["swe"] - swe_ramp[0]) / max(swe_ramp[1] - swe_ramp[0], 0.001), 0, 1
    )
    probability = np.maximum(depth_probability, swe_probability)
    return np.where(valid, depth, np.nan).astype("float32"), np.where(
        valid, probability, np.nan
    ).astype("float32")


def inspect_snow_point(
    data_root: Path,
    lat: float,
    lon: float,
) -> dict[str, Any]:
    run = latest_run(data_root)
    if run is None:
        raise HTTPException(status_code=404, detail="No snow model run is available")
    manifest, run_dir = run
    if importlib.util.find_spec("rasterio") is None:
        raise HTTPException(
            status_code=503, detail="Raster inspection dependencies are not installed"
        )

    samples: dict[str, float | int | None] = {}
    cell = None
    for key, filename in {
        "snowDepthCm": "snow_depth_modeled_30m.tif",
        "snowProbability": "snow_probability_30m.tif",
        "snowBinary": "snow_binary_30m.tif",
        "baselineSnowDepthCm": "snow_depth_baseline_30m.tif",
        "sweCm": "swe_baseline_30m.tif",
    }.items():
        sampler = _sample_bilinear if key == "snowDepthCm" else _sample
        value, cell = sampler(run_dir / filename, lat, lon, cell)
        samples[key] = value

    terrain_values = {}
    for key, filename in {
        "elevationM": "elevation_30m.tif",
        "northness": "northness_30m.tif",
        "southness": "southness_30m.tif",
        "solarExposure": "solar_exposure_30m.tif",
        "canopyPct": "canopy_30m.tif",
    }.items():
        terrain_values[key], _ = _sample(static_dir(data_root) / filename, lat, lon, None)

    if cell is None:
        raise HTTPException(status_code=404, detail="No snow raster covers that point")
    snow_depth = samples["snowDepthCm"]
    snow_depth_in = None if snow_depth is None else snow_depth / CM_PER_INCH
    return {
        "lat": lat,
        "lon": lon,
        "cell": cell,
        "modelVersion": manifest.get("model_version"),
        "runTimestamp": manifest.get("run_timestamp"),
        "binaryThreshold": manifest.get("binary_threshold", 0.5),
        "sources": manifest.get("sources", []),
        **samples,
        "snowDepthIn": snow_depth_in,
        "terrain": terrain_values,
    }


def _sample_bilinear(
    path: Path, lat: float, lon: float, cell: dict[str, int] | None
) -> tuple[float | None, dict[str, int] | None]:
    """Interpolate depth at a point to match the bilinear snow tile rendering."""
    if not path.exists():
        return None, cell
    import numpy as np
    import rasterio
    from rasterio.warp import transform

    with rasterio.open(path) as dataset:
        xs, ys = transform("EPSG:4326", dataset.crs, [lon], [lat])
        x, y = xs[0], ys[0]
        if not (
            dataset.bounds.left <= x <= dataset.bounds.right
            and dataset.bounds.bottom <= y <= dataset.bounds.top
        ):
            raise HTTPException(status_code=404, detail="Point is outside the snow model grid")

        row, col = dataset.index(x, y)
        if row < 0 or col < 0 or row >= dataset.height or col >= dataset.width:
            raise HTTPException(status_code=404, detail="Point is outside the snow model grid")

        pixel_col, pixel_row = (~dataset.transform) * (x, y)
        center_row, center_col = pixel_row - 0.5, pixel_col - 0.5
        floor_row, floor_col = math.floor(center_row), math.floor(center_col)
        row_fraction, col_fraction = center_row - floor_row, center_col - floor_col
        row_indices = [
            min(max(floor_row, 0), dataset.height - 1),
            min(max(floor_row + 1, 0), dataset.height - 1),
        ]
        col_indices = [
            min(max(floor_col, 0), dataset.width - 1),
            min(max(floor_col + 1, 0), dataset.width - 1),
        ]
        window = dataset.read(
            1,
            window=(
                (min(row_indices), max(row_indices) + 1),
                (min(col_indices), max(col_indices) + 1),
            ),
        )
        row_weights = [1 - row_fraction, row_fraction]
        col_weights = [1 - col_fraction, col_fraction]
        weighted_value = 0.0
        total_weight = 0.0
        for row_index, row_weight in zip(row_indices, row_weights):
            for col_index, col_weight in zip(col_indices, col_weights):
                weight = row_weight * col_weight
                value = window[row_index - min(row_indices), col_index - min(col_indices)]
                if weight <= 0 or not np.isfinite(value):
                    continue
                if dataset.nodata is not None and value == dataset.nodata:
                    continue
                weighted_value += float(value) * weight
                total_weight += weight

        result = weighted_value / total_weight if total_weight > 0 else None
        return result, cell or {"row": row, "col": col}


def _sample(
    path: Path, lat: float, lon: float, cell: dict[str, int] | None
) -> tuple[float | int | None, dict[str, int] | None]:
    if not path.exists():
        return None, cell
    import rasterio
    from rasterio.warp import transform

    with rasterio.open(path) as dataset:
        xs, ys = transform("EPSG:4326", dataset.crs, [lon], [lat])
        x, y = xs[0], ys[0]
        if not (
            dataset.bounds.left <= x <= dataset.bounds.right
            and dataset.bounds.bottom <= y <= dataset.bounds.top
        ):
            raise HTTPException(status_code=404, detail="Point is outside the snow model grid")
        row, col = dataset.index(x, y)
        if row < 0 or col < 0 or row >= dataset.height or col >= dataset.width:
            raise HTTPException(status_code=404, detail="Point is outside the snow model grid")
        raw = dataset.read(1, window=((row, row + 1), (col, col + 1)))[0, 0]
        value = None if raw == dataset.nodata else float(raw)
        if dataset.dtypes[0].startswith("uint") and value is not None:
            value = int(value)
        return value, cell or {"row": row, "col": col}


def _reproject_band(source, destination, dst_transform, resampling):
    import numpy as np
    import rasterio
    from rasterio.warp import reproject

    reproject(
        source=rasterio.band(source, 1),
        destination=destination,
        src_transform=source.transform,
        src_crs=source.crs,
        src_nodata=source.nodata,
        dst_transform=dst_transform,
        dst_crs="EPSG:3857",
        dst_nodata=np.nan,
        resampling=resampling,
    )


def _tile_array(path: Path, dst_transform, resampling):
    import numpy as np
    import rasterio

    data = np.full((256, 256), np.nan, dtype="float32")
    with rasterio.open(path) as source:
        _reproject_band(source, data, dst_transform, resampling)
    return data


@lru_cache(maxsize=8)
def _elevation_median_m(static_path: str) -> float:
    import numpy as np
    import rasterio

    path = Path(static_path) / "elevation_30m.tif"
    with rasterio.open(path) as dataset:
        elevation = dataset.read(1)
        valid = np.isfinite(elevation) & (elevation != dataset.nodata)
    if not np.any(valid):
        return 0.0
    return float(np.median(elevation[valid]))
