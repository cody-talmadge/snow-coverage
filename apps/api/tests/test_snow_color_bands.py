import numpy as np

from snow_melt_api.debug_layers import colorize
from snow_melt_api.snow_layers import SNOW_SPECS


def test_snow_depth_colors_blend_and_saturate_at_60_inches():
    inches = np.array([[0, 0.5, 1, 2, 3, 6, 12, 24, 60, 96, np.nan]], dtype=np.float32)
    rgba = colorize(inches * np.float32(2.54), SNOW_SPECS["modeled_depth"])
    assert rgba[0, 0, 3] == 0
    assert rgba[0, -1, 3] == 0
    assert (rgba[0, 1:8, 3] == 185).all()
    assert (rgba[0, 8:10, 3] == 255).all()
    stops = np.array([
        [93, 193, 235], [68, 145, 228], [87, 103, 218], [132, 75, 203],
        [181, 57, 178], [208, 45, 130], [149, 31, 79],
    ])
    np.testing.assert_allclose(rgba[0, 2:9, :3], stops, atol=1)
    np.testing.assert_allclose(rgba[0, 1, :3], [126, 212, 239], atol=1)
    np.testing.assert_array_equal(rgba[0, 8, :3], rgba[0, 9, :3])
