from __future__ import annotations

import io
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Response

REGION = os.getenv("SNOW_MELT_REGION", "mt_hood").strip() or "mt_hood"


@dataclass(frozen=True)
class LayerSpec:
    id: str
    filename: str
    display_name: str
    units: str
    value_range: tuple[float, float]
    color_ramp: str


LAYERS = {
    "elevation": LayerSpec(
        "elevation", "elevation_30m.tif", "Elevation", "m", (500, 3500), "terrain"
    ),
    "slope": LayerSpec("slope", "slope_degrees_30m.tif", "Slope", "degrees", (0, 60), "magma"),
    "aspect": LayerSpec(
        "aspect", "aspect_degrees_30m.tif", "Aspect", "degrees", (0, 360), "aspect"
    ),
    "northness": LayerSpec(
        "northness", "northness_30m.tif", "Northness", "unitless", (-1, 1), "balance"
    ),
    "southness": LayerSpec(
        "southness", "southness_30m.tif", "Southness", "unitless", (-1, 1), "balance"
    ),
    "solar": LayerSpec(
        "solar", "solar_exposure_30m.tif", "Solar exposure", "unitless", (0, 1), "solar"
    ),
    "canopy": LayerSpec("canopy", "canopy_30m.tif", "Canopy", "%", (0, 100), "canopy"),
}


def static_dir(data_root: Path) -> Path:
    return data_root / "processed" / "static" / REGION


def available_layers(data_root: Path) -> list[dict[str, Any]]:
    layers = []
    for spec in LAYERS.values():
        if (static_dir(data_root) / spec.filename).exists():
            layers.append(
                {
                    "id": spec.id,
                    "displayName": spec.display_name,
                    "units": spec.units,
                    "valueRange": list(spec.value_range),
                    "colorRamp": spec.color_ramp,
                    "tileUrl": f"/api/debug/tiles/{spec.id}/{{z}}/{{x}}/{{y}}.png",
                }
            )
    return layers


def tile_response(data_root: Path, layer: str, z: int, x: int, y: int) -> Response:
    spec = _spec_or_404(data_root, layer)
    try:
        import mercantile
        import numpy as np
        import rasterio
        from PIL import Image
        from rasterio.enums import Resampling
        from rasterio.transform import from_bounds
        from rasterio.warp import reproject
    except ImportError as exc:
        raise HTTPException(
            status_code=503, detail="Raster tile dependencies are not installed"
        ) from exc

    bounds = mercantile.xy_bounds(x, y, z)
    dst = np.full((256, 256), np.nan, dtype="float32")
    with rasterio.open(static_dir(data_root) / spec.filename) as source:
        reproject(
            source=rasterio.band(source, 1),
            destination=dst,
            src_transform=source.transform,
            src_crs=source.crs,
            src_nodata=source.nodata,
            dst_transform=from_bounds(
                bounds.left, bounds.bottom, bounds.right, bounds.top, 256, 256
            ),
            dst_crs="EPSG:3857",
            dst_nodata=np.nan,
            resampling=Resampling.nearest if layer == "canopy" else Resampling.bilinear,
        )

    rgba = colorize(dst, spec)
    buffer = io.BytesIO()
    Image.fromarray(rgba, mode="RGBA").save(buffer, format="PNG")
    return Response(content=buffer.getvalue(), media_type="image/png")


def inspect_point(data_root: Path, lat: float, lon: float) -> dict[str, Any]:
    try:
        import rasterio
        from rasterio.warp import transform
    except ImportError as exc:
        raise HTTPException(
            status_code=503, detail="Raster inspection dependencies are not installed"
        ) from exc

    values = []
    row_col = None
    for spec in LAYERS.values():
        path = static_dir(data_root) / spec.filename
        if not path.exists():
            continue
        with rasterio.open(path) as dataset:
            xs, ys = transform("EPSG:4326", dataset.crs, [lon], [lat])
            x, y = xs[0], ys[0]
            if not (
                dataset.bounds.left <= x <= dataset.bounds.right
                and dataset.bounds.bottom <= y <= dataset.bounds.top
            ):
                continue
            row, col = dataset.index(x, y)
            if row < 0 or col < 0 or row >= dataset.height or col >= dataset.width:
                continue
            value = dataset.read(1, window=((row, row + 1), (col, col + 1)))[0, 0]
            numeric = None if value == dataset.nodata else float(value)
            values.append(
                {
                    "id": spec.id,
                    "displayName": spec.display_name,
                    "units": spec.units,
                    "value": numeric,
                }
            )
            row_col = {"row": row, "col": col}

    if not values:
        raise HTTPException(status_code=404, detail="No debug raster covers that point")
    return {"lat": lat, "lon": lon, "cell": row_col, "values": values}


def transport_preview(data_root: Path) -> Response:
    path = static_dir(data_root) / "transport_preview.geojson"
    if not path.exists():
        raise HTTPException(status_code=404, detail="Transport preview is missing")
    return Response(content=path.read_text(encoding="utf-8"), media_type="application/geo+json")


def colorize(data, spec: LayerSpec):
    import numpy as np

    lo, hi = spec.value_range
    valid = np.isfinite(data)
    visible = valid
    if spec.color_ramp == "snow_depth":
        visible = valid & (data > 0)
    scaled = np.clip((data - lo) / (hi - lo), 0, 1)
    scaled = np.where(valid, scaled, 0)
    rgba = np.zeros((*data.shape, 4), dtype=np.uint8)
    rgba[..., 3] = np.where(visible, 185, 0).astype(np.uint8)
    if spec.color_ramp == "snow_depth":
        # Values are in centimeters; color stops correspond to inch labels.
        stops_cm = np.array([0, 1, 2, 3, 6, 12, 24, 60]) * 2.54
        # Preserve the light-snow overlay while allowing the 60+ color to
        # appear at full strength instead of blending into the basemap.
        rgba[..., 3] = np.rint(np.where(
            visible, np.interp(data, [24 * 2.54, 60 * 2.54], [185, 255]), 0
        )).astype(np.uint8)
        colors = np.array([
            (159, 232, 243), (93, 193, 235), (68, 145, 228), (87, 103, 218),
            (132, 75, 203), (181, 57, 178), (208, 45, 130), (149, 31, 79),
        ], dtype=np.uint8)
        for channel in range(3):
            rgba[..., channel] = np.interp(
                np.where(valid, data, 0), stops_cm, colors[:, channel]
            ).astype(np.uint8)
    elif spec.color_ramp == "aspect":
        radians = np.deg2rad(data)
        rgba[..., 0] = ((np.sin(radians) * 0.5 + 0.5) * 255).astype(np.uint8)
        rgba[..., 1] = ((np.sin(radians + 2.094) * 0.5 + 0.5) * 255).astype(np.uint8)
        rgba[..., 2] = ((np.sin(radians + 4.188) * 0.5 + 0.5) * 255).astype(np.uint8)
    else:
        stops = _ramp(spec.color_ramp)
        for channel in range(3):
            rgba[..., channel] = np.interp(
                scaled, [stop[0] for stop in stops], [stop[1][channel] for stop in stops]
            ).astype(np.uint8)
    rgba[~valid, 3] = 0
    return rgba


def _ramp(name: str) -> list[tuple[float, tuple[int, int, int]]]:
    ramps = {
        "terrain": [(0, (73, 103, 74)), (0.45, (198, 174, 111)), (1, (245, 246, 244))],
        "magma": [(0, (40, 20, 63)), (0.5, (204, 78, 80)), (1, (252, 233, 161))],
        "balance": [(0, (39, 99, 147)), (0.5, (238, 238, 229)), (1, (181, 88, 57))],
        "solar": [(0, (47, 74, 84)), (0.5, (229, 164, 75)), (1, (255, 244, 173))],
        "canopy": [(0, (232, 225, 204)), (0.4, (111, 151, 93)), (1, (24, 74, 46))],
        "snow": [(0, (247, 250, 252)), (0.5, (102, 164, 214)), (1, (20, 74, 128))],
        "snow_depth": [
            (0, (220, 220, 220)),
            (0.008, (220, 255, 255)),
            (0.016, (153, 255, 255)),
            (0.032, (142, 210, 255)),
            (0.048, (132, 181, 255)),
            (0.064, (106, 120, 255)),
            (0.08, (108, 71, 255)),
            (0.12, (141, 25, 255)),
            (0.16, (187, 0, 234)),
            (0.2, (214, 0, 191)),
            (0.3, (193, 0, 116)),
            (0.4, (173, 0, 50)),
            (0.6, (128, 0, 0)),
            (1, (46, 0, 51)),
        ],
    }
    return ramps[name]


def _spec_or_404(data_root: Path, layer: str) -> LayerSpec:
    spec = LAYERS.get(layer)
    if spec is None:
        raise HTTPException(status_code=404, detail="Unknown debug layer")
    if not (static_dir(data_root) / spec.filename).exists():
        raise HTTPException(status_code=404, detail="Debug layer file is missing")
    return spec
