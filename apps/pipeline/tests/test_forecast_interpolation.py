import numpy as np
import rasterio
from rasterio.transform import from_origin

from snow_melt_static import forecast
from snow_melt_static.raster import NODATA_FLOAT


def _tile_inputs(include_nodata=False):
    source_transform = from_origin(0, 20_000, 2_500, 2_500)
    target_transform = from_origin(5_000, 15_000, 30, 30)
    crs = rasterio.crs.CRS.from_epsg(32610)
    y, x = np.indices((8, 8), dtype="float32")
    temperature = -2 + x * 0.7 + y * 0.2
    precipitation = 1 + x * 0.1 + y * 0.05
    reference = 500 + x * 20 + y * 10
    if include_nodata:
        temperature[2, 2] = NODATA_FLOAT
        precipitation[4, 4] = NODATA_FLOAT
        reference[3, 3] = NODATA_FLOAT
    elevation = np.full((64, 64), 800, dtype="float32")
    depth = np.full((64, 64), 20, dtype="float32")
    valid = np.ones((64, 64), dtype=bool)
    steps = [
        {
            "weather_transform": source_transform,
            "weather_crs": crs,
            "temperature_c": temperature,
            "precipitation_mm": precipitation,
            "weather_reference_elevation_m": reference,
            "duration_hours": 1,
            "dry": False,
            "emit_frame": True,
        }
        for _ in range(3)
    ]
    return depth, elevation, valid, steps, target_transform, crs


def test_cached_bilinear_interpolation_matches_gdal_with_complete_coverage(monkeypatch):
    depth, elevation, valid, steps, transform, crs = _tile_inputs()
    expected = forecast._forecast_tile(
        depth.copy(), elevation, valid, 1, steps, _config(), transform, crs
    )
    plan = forecast._bilinear_plan(
        steps[0]["temperature_c"].shape,
        steps[0]["weather_transform"],
        steps[0]["weather_crs"],
        elevation.shape,
        transform,
        crs,
    )
    fast_temperature = forecast._apply_bilinear_plan(steps[0]["temperature_c"], plan)
    gdal_temperature = np.full(elevation.shape, NODATA_FLOAT, dtype="float32")
    forecast.reproject(
        source=steps[0]["temperature_c"],
        destination=gdal_temperature,
        src_transform=steps[0]["weather_transform"],
        src_crs=crs,
        src_nodata=NODATA_FLOAT,
        dst_transform=transform,
        dst_crs=crs,
        dst_nodata=NODATA_FLOAT,
        resampling=forecast.Resampling.bilinear,
    )
    np.testing.assert_allclose(fast_temperature, gdal_temperature, atol=0.1, rtol=0)
    monkeypatch.setattr(forecast, "_bilinear_plan", lambda *args: None)
    gdal = forecast._forecast_tile(
        depth.copy(), elevation, valid, 1, steps, _config(), transform, crs
    )
    np.testing.assert_allclose(expected[-1], gdal[-1], atol=0.001, rtol=0)


def test_cached_bilinear_path_falls_back_for_nodata_footprints(monkeypatch):
    depth, elevation, valid, steps, transform, crs = _tile_inputs(include_nodata=True)
    cached = forecast._forecast_tile(
        depth.copy(), elevation, valid, 1, steps, _config(), transform, crs
    )
    monkeypatch.setattr(forecast, "_bilinear_plan", lambda *args: None)
    gdal = forecast._forecast_tile(
        depth.copy(), elevation, valid, 1, steps, _config(), transform, crs
    )
    np.testing.assert_array_equal(cached[-1], gdal[-1])


def test_emitted_frames_are_snapshots_and_initial_depth_is_preserved():
    depth, elevation, valid, steps, transform, crs = _tile_inputs()
    for step in steps:
        step["temperature_c"].fill(-5)
        step["precipitation_mm"].fill(10)
    frames = forecast._forecast_tile(
        depth,
        elevation,
        valid,
        1,
        steps,
        {**_config(), "lapse_rate_c_per_km": 0},
        transform,
        crs,
    )
    assert len(frames) == 4
    for index, frame in enumerate(frames):
        np.testing.assert_allclose(frame, 20 + 10 * index)
    np.testing.assert_array_equal(depth, np.full(depth.shape, 20, dtype="float32"))


def _config():
    return {
        "snow_to_liquid_ratio": 10,
        "lapse_rate_c_per_km": 6.5,
        "temperature_index_melt_mm_swe_per_c_day": 3,
    }
