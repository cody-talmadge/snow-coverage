from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import numpy as np
import rasterio
from rasterio.transform import from_origin

from snow_melt_static.forecast import _weather_model_intervals, _write_forecast_frames
from snow_melt_static.weather_intervals import WeatherInterval


def test_source_transition_applies_snowfall_and_melt_with_actual_durations(tmp_path, monkeypatch):
    static = tmp_path / "static"
    current = tmp_path / "current"
    frames = tmp_path / "frames"
    for directory in (static, current, frames):
        directory.mkdir()
    transform = from_origin(0, 2, 1, 1)
    crs = rasterio.crs.CRS.from_epsg(32610)
    profile = {
        "driver": "GTiff",
        "width": 2,
        "height": 2,
        "count": 1,
        "dtype": "float32",
        "crs": crs,
        "transform": transform,
        "nodata": -9999,
    }
    for directory, filename, value in (
        (current, "snow_depth_modeled_30m.tif", 0),
        (current, "swe_baseline_30m.tif", 0),
        (static, "elevation_30m.tif", 1000),
        (static, "solar_exposure_30m.tif", 0),
        (static, "southness_30m.tif", 0),
        (static, "canopy_30m.tif", 0),
    ):
        with rasterio.open(directory / filename, "w", **profile) as raster:
            raster.write(np.full((2, 2), value, dtype="float32"), 1)
    monkeypatch.setattr("snow_melt_static.forecast.processed_static_dir", lambda _: static)
    start = datetime(2026, 12, 1, tzinfo=UTC)
    a = np.full((2, 2), -1, dtype="float32")
    b = np.full((2, 2), 24, dtype="float32")
    weather = [
        WeatherInterval(
            start, start + timedelta(hours=1), start, "analysis", a, np.full((2, 2), 10)
        ),
        WeatherInterval(
            start + timedelta(hours=1),
            start + timedelta(hours=2),
            start,
            "forecast",
            b,
            np.zeros((2, 2)),
        ),
    ]
    config = {
        "frame_interval_hours": 2,
        "lapse_rate_c_per_km": 0,
        "snow_to_liquid_ratio": 10,
        "temperature_index_melt_mm_swe_per_c_day": 3,
    }
    steps = _weather_model_intervals(weather, start, config, transform, crs)
    records = _write_forecast_frames(
        current, frames, SimpleNamespace(processed_slug="test"), {}, config, steps, start
    )
    assert len(records) == 2
    with rasterio.open(frames / records[1]["depth_path"]) as raster:
        np.testing.assert_allclose(raster.read(1), 7.0)
