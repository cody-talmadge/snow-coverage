import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin
from rasterio.warp import transform

from snow_melt_api.snow_layers import _sample, _sample_bilinear


def test_bilinear_depth_sampling_interpolates_between_zero_and_snow(tmp_path):
    path = tmp_path / "depth.tif"
    data = np.zeros((3, 3), dtype="float32")
    data[1, 2] = 2.0
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=3,
        width=3,
        count=1,
        dtype=data.dtype,
        crs="EPSG:3857",
        transform=from_origin(0, 3, 1, 1),
        nodata=-9999.0,
    ) as dataset:
        dataset.write(data, 1)

    lon, lat = transform("EPSG:3857", "EPSG:4326", [2.1], [1.5])
    nearest, cell = _sample(path, lat[0], lon[0], None)
    interpolated, interpolated_cell = _sample_bilinear(path, lat[0], lon[0], None)
    zero_lon, zero_lat = transform("EPSG:3857", "EPSG:4326", [1.5], [1.5])
    exact_zero, _ = _sample_bilinear(path, zero_lat[0], zero_lon[0], None)

    assert nearest == 2.0
    assert interpolated == pytest.approx(1.2)
    assert exact_zero == 0.0
    assert cell == interpolated_cell == {"row": 1, "col": 2}
