import numpy as np

from snow_melt_static.forecast import _terrain_melt_factor
from snow_melt_static.raster import NODATA_BYTE, NODATA_FLOAT


def test_terrain_melt_factor_and_legacy_defaults():
    solar = np.array([1, 0, NODATA_FLOAT], dtype="float32")
    south = np.array([1, 0, NODATA_FLOAT], dtype="float32")
    canopy = np.array([0, 100, NODATA_BYTE], dtype="float32")
    np.testing.assert_allclose(_terrain_melt_factor(solar, south, canopy, {}), [1, 1, 1])
    config = {"solar_melt_increase": 0.2, "south_facing_melt_increase": 0.3,
              "canopy_melt_reduction": 0.4}
    np.testing.assert_allclose(_terrain_melt_factor(solar, south, canopy, config), [1.5, 0.6, 1])
