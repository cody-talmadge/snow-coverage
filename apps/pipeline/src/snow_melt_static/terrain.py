from __future__ import annotations

from pathlib import Path

import numpy as np
import rasterio

from snow_melt_static.manifest import checksum_file, utc_now
from snow_melt_static.raster import NODATA_FLOAT, raster_grid_signature

TERRAIN_OUTPUTS = {
    "elevation": "elevation_30m.tif",
    "slope": "slope_degrees_30m.tif",
    "aspect": "aspect_degrees_30m.tif",
    "northness": "northness_30m.tif",
    "southness": "southness_30m.tif",
    "solar": "solar_exposure_30m.tif",
}


def derive_terrain(
    dem_path: Path, output_dir: Path, cell_size_m: float = 30.0
) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    with rasterio.open(dem_path) as dem:
        elevation = dem.read(1).astype("float32")
        dem_nodata = dem.nodata
        profile = dem.profile.copy()

    nodata_mask = np.zeros(elevation.shape, dtype=bool)
    if dem_nodata is not None:
        nodata_mask |= elevation == dem_nodata
    nodata_mask |= ~np.isfinite(elevation)

    slope, aspect = horn_slope_aspect(elevation, nodata_mask, cell_size_m)
    aspect_radians = np.deg2rad(aspect)
    northness = np.cos(aspect_radians).astype("float32")
    northness[aspect == NODATA_FLOAT] = NODATA_FLOAT
    southness = np.where(northness == NODATA_FLOAT, NODATA_FLOAT, -northness).astype("float32")
    solar = np.clip(((1 - northness) / 2) * np.sin(np.deg2rad(slope)), 0, 1).astype("float32")
    solar[(northness == NODATA_FLOAT) | (slope == NODATA_FLOAT)] = NODATA_FLOAT

    outputs = {
        "elevation": np.where(nodata_mask, NODATA_FLOAT, elevation).astype("float32"),
        "slope": slope,
        "aspect": aspect,
        "northness": northness,
        "southness": southness,
        "solar": solar,
    }

    paths: dict[str, Path] = {}
    out_profile = profile | {
        "driver": "GTiff",
        "dtype": "float32",
        "count": 1,
        "nodata": NODATA_FLOAT,
        "compress": "deflate",
    }
    for layer, filename in TERRAIN_OUTPUTS.items():
        path = output_dir / filename
        with rasterio.open(path, "w", **out_profile) as dataset:
            dataset.write(outputs[layer], 1)
        paths[layer] = path

    write_terrain_manifest(output_dir / "terrain_manifest.json", dem_path, paths)
    return paths


def horn_slope_aspect(
    elevation: np.ndarray, nodata_mask: np.ndarray, cell_size_m: float
) -> tuple[np.ndarray, np.ndarray]:
    rows, cols = elevation.shape
    slope = np.full((rows, cols), NODATA_FLOAT, dtype="float32")
    aspect = np.full((rows, cols), NODATA_FLOAT, dtype="float32")
    if rows < 3 or cols < 3:
        return slope, aspect

    z1 = elevation[:-2, :-2]
    z2 = elevation[:-2, 1:-1]
    z3 = elevation[:-2, 2:]
    z4 = elevation[1:-1, :-2]
    z6 = elevation[1:-1, 2:]
    z7 = elevation[2:, :-2]
    z8 = elevation[2:, 1:-1]
    z9 = elevation[2:, 2:]

    dzdx = ((z3 + (2 * z6) + z9) - (z1 + (2 * z4) + z7)) / (8 * cell_size_m)
    dzdy = ((z7 + (2 * z8) + z9) - (z1 + (2 * z2) + z3)) / (8 * cell_size_m)
    window_nodata = (
        nodata_mask[:-2, :-2]
        | nodata_mask[:-2, 1:-1]
        | nodata_mask[:-2, 2:]
        | nodata_mask[1:-1, :-2]
        | nodata_mask[1:-1, 1:-1]
        | nodata_mask[1:-1, 2:]
        | nodata_mask[2:, :-2]
        | nodata_mask[2:, 1:-1]
        | nodata_mask[2:, 2:]
    )
    flat = (dzdx == 0) & (dzdy == 0)
    valid = ~(window_nodata | flat)

    slope_inner = np.rad2deg(np.arctan(np.hypot(dzdx, dzdy))).astype("float32")
    aspect_inner = (np.rad2deg(np.arctan2(-dzdx, dzdy)) + 360).astype("float32") % 360

    slope[1:-1, 1:-1] = np.where(valid, slope_inner, NODATA_FLOAT)
    aspect[1:-1, 1:-1] = np.where(valid, aspect_inner, NODATA_FLOAT)
    return slope, aspect


def write_terrain_manifest(path: Path, dem_path: Path, outputs: dict[str, Path]) -> None:
    manifest = {
        "generated_timestamp": utc_now(),
        "source_dem": str(dem_path),
        "source_dem_grid": raster_grid_signature(dem_path),
        "nodata": NODATA_FLOAT,
        "outputs": {
            layer: {
                "path": str(output_path),
                "checksum_sha256": checksum_file(output_path),
                "grid": raster_grid_signature(output_path),
            }
            for layer, output_path in outputs.items()
        },
    }
    path.write_text(__import__("json").dumps(manifest, indent=2) + "\n", encoding="utf-8")
