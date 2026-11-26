from snow_melt_static.cli import _dem_source_ids
from snow_melt_static.regions import load_region


def test_mt_hood_region_config() -> None:
    region = load_region("mt_hood")

    assert region.bounds == (-122.45, 45.18, -121.25, 45.82)
    assert region.bounds_crs == "EPSG:4326"
    assert region.model_crs == "EPSG:32610"
    assert region.grid_resolution_m == 30
    assert region.sources.dem == "usgs_3dep_1_arcsec"


def test_mt_hood_dem_source_uses_two_1_arcsecond_tiles() -> None:
    assert _dem_source_ids("usgs_3dep_1_arcsec") == [
        "usgs_3dep_1_arcsec",
        "usgs_3dep_1_arcsec_n46w122",
    ]


def test_model_bounds_reproject_to_utm_zone_10() -> None:
    region = load_region("mt_hood")

    minx, miny, maxx, maxy = region.model_bounds()

    assert 540_000 < minx < 545_000
    assert 5_003_000 < miny < 5_007_000
    assert 634_000 < maxx < 638_000
    assert 5_074_000 < maxy < 5_077_000
