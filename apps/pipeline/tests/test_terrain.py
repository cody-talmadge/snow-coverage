from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import from_origin

from snow_melt_static.raster import NODATA_FLOAT, raster_grid_signature
from snow_melt_static.terrain import derive_terrain, horn_slope_aspect


def test_horn_slope_aspect_for_plane() -> None:
    cell = 30.0
    data = np.tile(np.arange(7, dtype=np.float32) * cell, (7, 1))
    slope, aspect = horn_slope_aspect(data, np.zeros(data.shape, dtype=bool), cell)

    assert np.allclose(slope[1:-1, 1:-1], 45.0, atol=0.01)
    assert np.allclose(aspect[1:-1, 1:-1], 270.0, atol=0.01)


def test_northness_southness_and_solar_orientation() -> None:
    cell = 30.0
    south_facing = np.repeat((np.arange(7, dtype=np.float32) * -cell)[:, None], 7, axis=1)
    north_facing = np.repeat((np.arange(7, dtype=np.float32) * cell)[:, None], 7, axis=1)

    south_slope, south_aspect = horn_slope_aspect(south_facing, np.zeros((7, 7), dtype=bool), cell)
    north_slope, north_aspect = horn_slope_aspect(north_facing, np.zeros((7, 7), dtype=bool), cell)
    south_northness = np.cos(np.deg2rad(south_aspect[3, 3]))
    north_northness = np.cos(np.deg2rad(north_aspect[3, 3]))
    south_solar = ((1 - south_northness) / 2) * np.sin(np.deg2rad(south_slope[3, 3]))
    north_solar = ((1 - north_northness) / 2) * np.sin(np.deg2rad(north_slope[3, 3]))

    assert np.isclose(south_aspect[3, 3], 180, atol=0.01)
    assert np.isclose(north_aspect[3, 3], 0, atol=0.01)
    assert south_northness < 0
    assert north_northness > 0
    assert 0 <= north_solar < south_solar <= 1


def test_nodata_windows_and_edges_are_nodata() -> None:
    data = np.arange(25, dtype=np.float32).reshape(5, 5)
    mask = np.zeros((5, 5), dtype=bool)
    mask[2, 2] = True

    slope, aspect = horn_slope_aspect(data, mask, 30.0)

    assert np.all(slope[0, :] == NODATA_FLOAT)
    assert np.all(slope[:, 0] == NODATA_FLOAT)
    assert np.all(slope[1:4, 1:4] == NODATA_FLOAT)
    assert np.all(aspect[1:4, 1:4] == NODATA_FLOAT)


def test_derived_outputs_share_dem_grid(tmp_path: Path) -> None:
    dem = tmp_path / "dem_30m.tif"
    data = np.arange(100, dtype=np.float32).reshape(10, 10)
    with rasterio.open(
        dem,
        "w",
        driver="GTiff",
        width=10,
        height=10,
        count=1,
        dtype="float32",
        crs="EPSG:32610",
        transform=from_origin(500000, 5100000, 30, 30),
        nodata=NODATA_FLOAT,
    ) as dataset:
        dataset.write(data, 1)

    outputs = derive_terrain(dem, tmp_path)
    dem_sig = raster_grid_signature(dem)

    for path in outputs.values():
        sig = raster_grid_signature(path)
        assert sig["crs"] == dem_sig["crs"]
        assert sig["transform"] == dem_sig["transform"]
        assert sig["bounds"] == dem_sig["bounds"]
        assert sig["width"] == dem_sig["width"]
        assert sig["height"] == dem_sig["height"]
        assert sig["nodata"] == NODATA_FLOAT
