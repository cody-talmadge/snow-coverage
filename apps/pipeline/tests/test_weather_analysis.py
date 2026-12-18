from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from snow_melt_static import weather_analysis

VALID = datetime(2026, 12, 16, 6, tzinfo=UTC)


def test_temperature_uses_indexed_byte_range(monkeypatch):
    calls = []

    def get(url, byte_range=None):
        calls.append((url, byte_range))
        if url.endswith(".idx"):
            return b"1:0:d=x:HGT:surface:anl:\n2:100:d=x:TMP:2 m above ground:anl:\n3:200:d=x:DPT:2 m above ground:anl:\n"
        return b"temperature"

    monkeypatch.setattr(weather_analysis, "_get", get)
    assert weather_analysis._temperature_grib(VALID) == b"temperature"
    assert calls[1][1] == (100, 199)


def test_incomplete_analysis_is_left_for_forecast_fill(monkeypatch):
    monkeypatch.setattr(weather_analysis, "weather_grid", lambda _: ((1, 1), "transform", "crs"))
    monkeypatch.setattr(weather_analysis, "_temperature_grib", lambda valid: b"temp")
    monkeypatch.setattr(
        weather_analysis, "_precipitation_grib", lambda valid: None if valid == VALID else b"qpe"
    )
    monkeypatch.setattr(weather_analysis, "_align", lambda *args: np.ones((1, 1)))
    intervals, _, _ = weather_analysis.get_analyses(
        VALID - timedelta(hours=1), VALID + timedelta(hours=1), None
    )
    assert len(intervals) == 1
    assert intervals[0].start == VALID
    assert intervals[0].end == VALID + timedelta(hours=1)


def test_invalid_index_is_not_treated_as_missing(monkeypatch):
    monkeypatch.setattr(weather_analysis, "_get", lambda *args: b"1:0:d=x:HGT:surface:anl:\n")
    with pytest.raises(ValueError, match="missing 2 m temperature"):
        weather_analysis._temperature_grib(VALID)
