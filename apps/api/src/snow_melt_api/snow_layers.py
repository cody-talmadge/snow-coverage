from __future__ import annotations

import io
import importlib.util
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Response

from snow_melt_api.debug_layers import colorize, static_dir, LayerSpec


REGION = "mt_hood"
CM_PER_INCH = 2.54
DEFAULT_SOLAR_MELT_IN = 90.0
DEFAULT_CANOPY_MELT_IN = 90.0
DEFAULT_ELEVATION_ADJUST_IN = 200.0
SNOW_SPECS = {
    "modeled_depth": LayerSpec(
        "modeled_depth", "snow_depth_modeled_30m.tif", "Modeled depth", "cm", (0, 635), "snow_depth"
    ),
    "baseline_depth": LayerSpec(
        "baseline_depth", "snow_depth_baseline_30m.tif", "Baseline depth", "cm", (0, 635), "snow_depth"
    ),
}


def runs_dir(data_root: Path) -> Path:
    return data_root / "runs" / REGION


def latest_run(data_root: Path) -> tuple[dict[str, Any], Path] | None:
    latest_path = runs_dir(data_root) / "latest.json"
    if not latest_path.exists():
        return None
    latest = json.loads(latest_path.read_text(encoding="utf-8"))
    manifest_path = Path(latest["run_manifest_path"])
    if not manifest_path.exists():
        manifest_path = runs_dir(data_root) / latest["run_id"] / "run_manifest.json"
    if not manifest_path.exists():
        return None
    return json.loads(manifest_path.read_text(encoding="utf-8")), manifest_path.parent


def latest_metadata(data_root: Path) -> dict[str, Any]:
    run = latest_run(data_root)
    if run is None:
        return {
            "region": "Mt. Hood pilot area",
            "modelVersion": "not-run",
            "runTimestamp": None,
            "dataFreshness": "No model run yet",
            "sources": [],
        }
    manifest, _run_dir = run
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
        "region": manifest.get("region_name", "Mt. Hood pilot area"),
        "modelVersion": manifest.get("model_version"),
        "runTimestamp": manifest.get("run_timestamp"),
        "dataFreshness": freshness,
        "binaryThreshold": manifest.get("binary_threshold", 0.5),
        "tileUrl": "/api/tiles/snow/{z}/{x}/{y}.png",
        "snowLayers": [
            {
                "id": layer_id,
                "displayName": spec.display_name,
                "units": spec.units,
                "valueRange": list(spec.value_range),
                "colorRamp": spec.color_ramp,
                "tileUrl": f"/api/tiles/snow/{layer_id}/{{z}}/{{x}}/{{y}}.png",
            }
            for layer_id, spec in SNOW_SPECS.items()
        ],
        "primaryLayer": "snowDepth",
        "primaryUnits": "cm",
        "sources": sources,
    }


def snow_tile_response(
    data_root: Path,
    z: int,
    x: int,
    y: int,
    layer: str = "modeled_depth",
    solar_melt_in: float = DEFAULT_SOLAR_MELT_IN,
    canopy_melt_in: float = DEFAULT_CANOPY_MELT_IN,
    elevation_adjust_in: float = DEFAULT_ELEVATION_ADJUST_IN,
) -> Response:
    run = latest_run(data_root)
    if run is None:
        raise HTTPException(status_code=404, detail="No snow model run is available")
    spec = SNOW_SPECS.get(layer)
    if spec is None:
        raise HTTPException(status_code=404, detail="Unknown snow layer")
    _manifest, run_dir = run
    path = run_dir / spec.filename
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"{spec.display_name} raster is missing")
    try:
        import mercantile
        import numpy as np
        import rasterio
        from PIL import Image
        from rasterio.enums import Resampling
        from rasterio.transform import from_bounds
    except ImportError as exc:
        raise HTTPException(status_code=503, detail="Raster tile dependencies are not installed") from exc

    bounds = mercantile.xy_bounds(x, y, z)
    dst = np.full((256, 256), np.nan, dtype="float32")
    dst_transform = from_bounds(bounds.left, bounds.bottom, bounds.right, bounds.top, 256, 256)
    with rasterio.open(path) as source:
        _reproject_band(source, dst, dst_transform, Resampling.bilinear)
    if layer == "modeled_depth":
        solar = _tile_array(static_dir(data_root) / "solar_exposure_30m.tif", dst_transform, Resampling.bilinear)
        canopy = _tile_array(static_dir(data_root) / "canopy_30m.tif", dst_transform, Resampling.bilinear)
        elevation = _tile_array(static_dir(data_root) / "elevation_30m.tif", dst_transform, Resampling.bilinear)
        elevation_range = _elevation_range_m(str(static_dir(data_root)))
        dst = _apply_live_melt(
            dst, solar, canopy, elevation, elevation_range, solar_melt_in, canopy_melt_in, elevation_adjust_in
        )
    rgba = colorize(dst, spec)
    buffer = io.BytesIO()
    Image.fromarray(rgba, mode="RGBA").save(buffer, format="PNG")
    return Response(content=buffer.getvalue(), media_type="image/png")


def inspect_snow_point(
    data_root: Path,
    lat: float,
    lon: float,
    solar_melt_in: float = DEFAULT_SOLAR_MELT_IN,
    canopy_melt_in: float = DEFAULT_CANOPY_MELT_IN,
    elevation_adjust_in: float = DEFAULT_ELEVATION_ADJUST_IN,
) -> dict[str, Any]:
    run = latest_run(data_root)
    if run is None:
        raise HTTPException(status_code=404, detail="No snow model run is available")
    manifest, run_dir = run
    if importlib.util.find_spec("rasterio") is None:
        raise HTTPException(status_code=503, detail="Raster inspection dependencies are not installed")

    samples: dict[str, float | int | None] = {}
    cell = None
    for key, filename in {
        "snowBinary": "snow_binary_30m.tif",
        "baselineSnowDepthCm": "snow_depth_baseline_30m.tif",
        "sweCm": "swe_baseline_30m.tif",
    }.items():
        value, cell = _sample(run_dir / filename, lat, lon, cell)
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
    potential_adjustment_amounts = _live_adjustment_amounts(
        terrain_values["solarExposure"],
        terrain_values["canopyPct"],
        terrain_values["elevationM"],
        _elevation_range_m(str(static_dir(data_root))),
        solar_melt_in,
        canopy_melt_in,
        elevation_adjust_in,
    )
    adjustment_amounts = _actual_adjustment_amounts(samples["baselineSnowDepthCm"], potential_adjustment_amounts)
    snow_depth = _live_modeled_depth(
        samples["baselineSnowDepthCm"],
        adjustment_amounts,
    )
    snow_depth_in = None if snow_depth is None else snow_depth / CM_PER_INCH
    probability = _live_probability(snow_depth, samples["sweCm"])
    binary = None if probability is None else int(probability >= manifest.get("binary_threshold", 0.5))
    return {
        "lat": lat,
        "lon": lon,
        "cell": cell,
        "modelVersion": manifest.get("model_version"),
        "runTimestamp": manifest.get("run_timestamp"),
        "binaryThreshold": manifest.get("binary_threshold", 0.5),
        "sources": manifest.get("sources", []),
        **samples,
        "snowProbability": probability,
        "snowBinary": binary,
        "snowDepthIn": snow_depth_in,
        "liveAdjustments": {
            "solarMeltIn": solar_melt_in,
            "canopyMeltIn": canopy_melt_in,
            "elevationAdjustIn": elevation_adjust_in,
        },
        "liveAdjustmentAmounts": adjustment_amounts,
        "terrain": terrain_values,
    }


def _sample(path: Path, lat: float, lon: float, cell: dict[str, int] | None) -> tuple[float | int | None, dict[str, int] | None]:
    if not path.exists():
        return None, cell
    import rasterio
    from rasterio.warp import transform

    with rasterio.open(path) as dataset:
        xs, ys = transform("EPSG:4326", dataset.crs, [lon], [lat])
        x, y = xs[0], ys[0]
        if not (dataset.bounds.left <= x <= dataset.bounds.right and dataset.bounds.bottom <= y <= dataset.bounds.top):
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


def _apply_live_melt(
    baseline,
    solar,
    canopy,
    elevation,
    elevation_range: tuple[float, float],
    solar_melt_in: float,
    canopy_melt_in: float,
    elevation_adjust_in: float,
):
    import numpy as np

    modeled = baseline.copy()
    valid = np.isfinite(modeled)
    solar_melt_cm = max(solar_melt_in, 0.0) * CM_PER_INCH
    solar_weight = np.clip(np.where(np.isfinite(solar), solar, 0), 0, 1)
    canopy_weight = np.clip(np.where(np.isfinite(canopy), canopy / 100, 0), 0, 1)
    elevation_weight = _elevation_melt_weight(elevation, elevation_range)
    canopy_loss_cm = max(canopy_melt_in, 0.0) * CM_PER_INCH
    elevation_adjust_cm = max(elevation_adjust_in, 0.0) * CM_PER_INCH
    modeled = modeled - (solar_weight * solar_melt_cm)
    modeled = modeled - ((1 - canopy_weight) * canopy_loss_cm)
    modeled = modeled - (elevation_weight * elevation_adjust_cm)
    modeled = np.where(valid, np.maximum(modeled, 0), np.nan).astype("float32")
    return modeled


def _live_modeled_depth(
    baseline_depth_cm: float | int | None,
    adjustment_amounts: dict[str, float],
) -> float | None:
    if baseline_depth_cm is None:
        return None
    total_adjustment_cm = (
        adjustment_amounts["solarMeltIn"] + adjustment_amounts["canopyMeltIn"] + adjustment_amounts["elevationMeltIn"]
    ) * CM_PER_INCH
    return max(float(baseline_depth_cm) - total_adjustment_cm, 0)


def _actual_adjustment_amounts(
    baseline_depth_cm: float | int | None, potential_adjustment_amounts: dict[str, float]
) -> dict[str, float]:
    if baseline_depth_cm is None:
        return {key: 0.0 for key in potential_adjustment_amounts}
    remaining_in = max(float(baseline_depth_cm) / CM_PER_INCH, 0)
    actual: dict[str, float] = {}
    for key in ("solarMeltIn", "canopyMeltIn", "elevationMeltIn"):
        amount = min(potential_adjustment_amounts[key], remaining_in)
        actual[key] = amount
        remaining_in -= amount
    return actual


def _live_adjustment_amounts(
    solar_exposure: float | int | None,
    canopy_pct: float | int | None,
    elevation_m: float | int | None,
    elevation_range: tuple[float, float],
    solar_melt_in: float,
    canopy_melt_in: float,
    elevation_adjust_in: float,
) -> dict[str, float]:
    solar = 0 if solar_exposure is None else min(max(float(solar_exposure), 0), 1)
    canopy = 0 if canopy_pct is None else min(max(float(canopy_pct) / 100, 0), 1)
    elevation_weight = 0 if elevation_m is None else _elevation_melt_weight_scalar(float(elevation_m), elevation_range)
    return {
        "solarMeltIn": solar * max(solar_melt_in, 0.0),
        "canopyMeltIn": (1 - canopy) * max(canopy_melt_in, 0.0),
        "elevationMeltIn": elevation_weight * max(elevation_adjust_in, 0.0),
    }


def _live_probability(snow_depth_cm: float | None, swe_cm: float | int | None) -> float | None:
    if snow_depth_cm is None or swe_cm is None:
        return None
    return min(max(max(snow_depth_cm / 15.0, float(swe_cm) / 8.0), 0), 1)


def _elevation_melt_weight(elevation, elevation_range: tuple[float, float]):
    import numpy as np

    low_m, high_m = elevation_range
    normalized = np.where(np.isfinite(elevation), (elevation - low_m) / (high_m - low_m), 0)
    return np.clip(np.exp(-3.0 * np.maximum(normalized, 0)), 0, 1)


def _elevation_melt_weight_scalar(elevation_m: float, elevation_range: tuple[float, float]) -> float:
    import math

    low_m, high_m = elevation_range
    normalized = max((elevation_m - low_m) / (high_m - low_m), 0)
    return min(max(math.exp(-3.0 * normalized), 0), 1)


@lru_cache(maxsize=8)
def _elevation_range_m(static_path: str) -> tuple[float, float]:
    import numpy as np
    import rasterio

    static_dir_path = Path(static_path)
    with rasterio.open(static_dir_path / "elevation_30m.tif") as elevation_dataset:
        elevation = elevation_dataset.read(1)
        valid = np.isfinite(elevation) & (elevation != elevation_dataset.nodata)
    if not np.any(valid):
        return (0.0, 1.0)
    low_m = float(np.nanpercentile(elevation[valid], 1))
    high_m = float(np.nanpercentile(elevation[valid], 99))
    if high_m <= low_m:
        return (low_m, low_m + 1.0)
    return (low_m, high_m)
