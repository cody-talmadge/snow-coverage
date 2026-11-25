from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import from_bounds

from snow_melt_static.raster import clip_canopy, clip_dem, raster_grid_signature, raster_value_range
from snow_melt_static.regions import RegionConfig, StaticSources


def _tiny_region() -> RegionConfig:
    return RegionConfig(
        id="tiny",
        name="Tiny",
        bounds=(-122.1, 45.1, -122.0, 45.2),
        bounds_crs="EPSG:4326",
        model_crs="EPSG:32610",
        grid_resolution_m=300,
        sources=StaticSources(dem="dem", canopy="canopy", transport="transport"),
    )


def _write_fixture_raster(path: Path, data: np.ndarray, dtype: str, nodata: int | float) -> None:
    transform = from_bounds(-122.2, 45.0, -121.9, 45.3, data.shape[1], data.shape[0])
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=data.shape[1],
        height=data.shape[0],
        count=1,
        dtype=dtype,
        crs="EPSG:4326",
        transform=transform,
        nodata=nodata,
    ) as dataset:
        dataset.write(data.astype(dtype), 1)


def test_clip_reproject_rasters_share_model_grid(tmp_path: Path) -> None:
    region = _tiny_region()
    dem_source = tmp_path / "dem_source.tif"
    canopy_source = tmp_path / "canopy_source.tif"
    _write_fixture_raster(dem_source, np.arange(100, dtype=np.float32).reshape(10, 10), "float32", -9999)
    _write_fixture_raster(canopy_source, np.full((10, 10), 45, dtype=np.uint8), "uint8", 255)

    dem_output = clip_dem(dem_source, tmp_path / "dem_30m.tif", region)
    canopy_output = clip_canopy(canopy_source, tmp_path / "canopy_30m.tif", region)

    dem_sig = raster_grid_signature(dem_output)
    canopy_sig = raster_grid_signature(canopy_output)
    assert dem_sig["crs"] == "EPSG:32610"
    assert dem_sig["transform"] == canopy_sig["transform"]
    assert dem_sig["width"] == canopy_sig["width"]
    assert dem_sig["height"] == canopy_sig["height"]
    assert raster_value_range(canopy_output) == (45.0, 45.0)


def test_clip_canopy_normalizes_values_above_100_to_nodata(tmp_path: Path) -> None:
    region = _tiny_region()
    canopy_source = tmp_path / "canopy_source.tif"
    _write_fixture_raster(canopy_source, np.full((10, 10), 254, dtype=np.uint8), "uint8", 255)

    canopy_output = clip_canopy(canopy_source, tmp_path / "canopy_30m.tif", region)

    with rasterio.open(canopy_output) as dataset:
        data = dataset.read(1)
        assert dataset.nodata == 255
        assert set(np.unique(data)) == {255}
