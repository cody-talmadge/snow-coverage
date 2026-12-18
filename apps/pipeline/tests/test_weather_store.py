from datetime import UTC, datetime, timedelta

import numpy as np
from rasterio.crs import CRS
from rasterio.transform import from_origin

from snow_melt_static.weather_intervals import WeatherInterval
from snow_melt_static.weather_store import (
    decode_forecast,
    encode_forecast,
    load_forecasts,
    save_forecast,
)


def test_forecast_archive_round_trip_and_grid_validation(tmp_path, monkeypatch):
    monkeypatch.setenv("API_DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("SNOW_MELT_PUBLISH_MODE", "local")
    now = datetime(2026, 12, 6, tzinfo=UTC)
    grid = from_origin(0, 10, 1, 1)
    crs = CRS.from_epsg(32610)
    interval = WeatherInterval(
        now, now + timedelta(hours=1), now, "NDFD", np.array([[1.0]]), np.array([[2.0]])
    )
    content = encode_forecast([interval], grid, crs)
    save_forecast("mt_hood", content, now)
    result = load_forecasts("mt_hood", grid, crs, now, now + timedelta(hours=1))
    assert len(result) == 1
    assert result[0].start == now
    np.testing.assert_array_equal(result[0].precipitation_mm, [[2]])
    assert decode_forecast(content, from_origin(0, 10, 2, 2), crs) == []
