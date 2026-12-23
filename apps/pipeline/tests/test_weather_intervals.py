from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from snow_melt_static.weather_intervals import (
    MissingWeatherError,
    WeatherInterval,
    select_elapsed_weather,
    select_future_weather,
)

BASE = datetime(2026, 1, 1, tzinfo=UTC)


def interval(start, end, issue, source, precipitation=1):
    return WeatherInterval(
        BASE + timedelta(hours=start),
        BASE + timedelta(hours=end),
        BASE + timedelta(hours=issue),
        source,
        0.0,
        precipitation,
    )


def test_analysis_replaces_forecast_and_splits_accumulation():
    saved = interval(0, 3, -1, "forecast", 9)
    analysis = interval(1, 2, 2, "analysis", 2)
    result = select_elapsed_weather(BASE, BASE + timedelta(hours=3), [analysis], [saved])
    assert [item.source for item in result] == ["forecast", "analysis", "forecast"]
    assert [item.precipitation_mm for item in result] == [3, 2, 3]


def test_newest_available_forecast_is_used_at_each_boundary():
    old = interval(0, 3, -2, "old", 3)
    new = interval(1, 3, 1, "new", 4)
    result = select_elapsed_weather(BASE, BASE + timedelta(hours=3), [], [old, new])
    assert [item.source for item in result] == ["old", "new"]
    assert sum(item.precipitation_mm for item in result) == 5


def test_future_weather_extends_tail_with_last_temperature_and_zero_precipitation():
    last = interval(0, 2, -1, "NWS NDFD", 4)
    result = select_future_weather(BASE, BASE + timedelta(hours=5), [last], [])
    assert [(item.start, item.end) for item in result] == [
        (BASE, BASE + timedelta(hours=2)),
        (BASE + timedelta(hours=2), BASE + timedelta(hours=5)),
    ]
    assert result[-1].source == (
        "forecast assumption (last available temperature; zero precipitation)"
    )
    assert result[-1].temperature_c == last.temperature_c
    assert result[-1].precipitation_mm == 0


def test_missing_interval_is_reported_without_extending_neighbouring_data():
    with pytest.raises(MissingWeatherError) as error:
        select_elapsed_weather(BASE, BASE + timedelta(hours=3), [interval(0, 1, 1, "analysis")], [])
    assert error.value.start == BASE + timedelta(hours=1)
    assert error.value.end == BASE + timedelta(hours=3)


def test_forecast_issued_after_start_does_not_cover_earlier_hours():
    with pytest.raises(MissingWeatherError):
        select_elapsed_weather(BASE, BASE + timedelta(hours=2), [], [interval(0, 2, 1, "late")])


def test_rejects_partial_weather_and_naive_times():
    with pytest.raises(ValueError):
        WeatherInterval(BASE, BASE + timedelta(hours=1), BASE, "partial", None, 0)
    with pytest.raises(ValueError):
        select_elapsed_weather(datetime(2026, 1, 1), BASE, [], [])


def test_model_steps_split_frame_boundaries_and_preserve_precipitation():
    from snow_melt_static.forecast import _weather_model_intervals

    item = interval(0, 3, -1, "forecast", 9)
    steps = _weather_model_intervals([item], BASE, {"frame_interval_hours": 2}, None, None)
    assert [step["duration_hours"] for step in steps] == [2, 1]
    assert [step["precipitation_mm"] for step in steps] == [6, 3]
    assert [step["emit_frame"] for step in steps] == [True, False]


def test_first_refresh_fills_elapsed_gap_and_publishes_forecast(monkeypatch, tmp_path):
    import json
    from types import SimpleNamespace

    import numpy as np
    from rasterio.crs import CRS
    from rasterio.transform import from_origin

    from snow_melt_static.forecast import publish_current_and_forecast

    monkeypatch.setenv("API_DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("SNOW_MELT_PUBLISH_MODE", "local")
    current = tmp_path / "current"
    current.mkdir()
    (current / "run_manifest.json").write_text(
        json.dumps(
            {
                "run_id": "current-run",
                "run_timestamp": BASE.isoformat(),
                "model_version": "test-model",
                "sources": [{"source_timestamp": BASE.isoformat()}],
            }
        )
    )
    pointer = tmp_path / "runs" / "mt_hood" / "latest-publication.json"
    pointer.parent.mkdir(parents=True)
    pointer.write_text('{"previous": true}')
    now = BASE + timedelta(hours=2)
    grid = from_origin(0, 1, 1, 1)
    crs = CRS.from_epsg(32610)
    future = [
        {
            "start_time": now.isoformat(),
            "valid_time": (now + timedelta(hours=1)).isoformat(),
            "temperature_c": np.ones((1, 1)),
            "precipitation_mm": np.ones((1, 1)),
            "weather_transform": grid,
            "weather_crs": crs,
        }
    ]
    monkeypatch.setattr(
        "snow_melt_static.forecast.load_model_config", lambda: {"version": "test-model"}
    )
    monkeypatch.setattr(
        "snow_melt_static.forecast.load_forecast_config",
        lambda: {
            "version": "test-forecast",
            "frame_interval_hours": 12,
            "forecast_horizon_hours": 168,
        },
    )
    monkeypatch.setattr("snow_melt_static.forecast.run_snow_model", lambda *a, **k: current)
    monkeypatch.setattr("snow_melt_static.forecast.utc_now", lambda: now.isoformat())
    monkeypatch.setattr(
        "snow_melt_static.forecast._get_ndfd_intervals",
        lambda *a, **k: (
            {
                "retrieval_timestamp": now.isoformat(),
                "issue_time": now.isoformat(),
                "updated_at": None,
                "grid_data_url": [],
                "grid_resolution_m": 1000,
            },
            future,
        ),
    )
    monkeypatch.setattr("snow_melt_static.forecast.get_analyses", lambda *a: ([], grid, crs))
    monkeypatch.setattr(
        "snow_melt_static.forecast._write_forecast_frames",
        lambda *a, **k: [
            {
                "step": 1,
                "valid_time": (now + timedelta(hours=12)).isoformat(),
                "path": "frame_01_depth_cm.tif",
            }
        ],
    )
    monkeypatch.setattr("snow_melt_static.forecast._validate_current_run", lambda *a: None)
    monkeypatch.setattr("snow_melt_static.forecast._validate_raster_frames", lambda *a: None)
    published = publish_current_and_forecast(SimpleNamespace(processed_slug="mt_hood"))
    assert json.loads(pointer.read_text()) == published
    forecast_manifest = json.loads(Path(published["forecast_manifest_path"]).read_text())
    assumed_gap = forecast_manifest["forecast_sequence"]["forecast_assumed_gaps"][0]
    assert assumed_gap["start_time"] == BASE.isoformat()
    assert assumed_gap["end_time"] == now.isoformat()
    assert len(list((pointer.parent / "weather-inputs").glob("*.npz"))) == 1


def test_issue_time_and_availability_both_control_saved_forecast_selection():
    from dataclasses import replace

    older = interval(0, 3, -2, "older", 3)
    newer = replace(interval(0, 3, -1, "newer", 6), available_time=BASE + timedelta(hours=1))
    re_downloaded_old = replace(older, available_time=BASE + timedelta(hours=2))
    result = select_elapsed_weather(
        BASE, BASE + timedelta(hours=3), [], [older, newer, re_downloaded_old]
    )
    assert [part.source for part in result] == ["older", "newer", "newer"]
    assert sum(part.precipitation_mm for part in result) == 5


def test_handoff_adds_a_current_frame_without_losing_precipitation():
    from snow_melt_static.forecast import _weather_model_intervals

    item = interval(0, 3, -1, "forecast", 9)
    steps = _weather_model_intervals(
        [item], BASE, {"frame_interval_hours": 2}, None, None, BASE + timedelta(hours=1)
    )
    assert [step["duration_hours"] for step in steps] == [1, 2]
    assert [step["is_handoff"] for step in steps] == [True, False]
    assert [step["emit_frame"] for step in steps] == [True, True]
    assert sum(step["precipitation_mm"] for step in steps) == 9


def test_handoff_schedule_emits_14_frames_over_a_full_week():
    from snow_melt_static.forecast import _weather_model_intervals

    handoff = BASE + timedelta(hours=2)
    item = interval(0, 170, -1, "forecast", 170)
    steps = _weather_model_intervals(
        [item], BASE, {"frame_interval_hours": 12}, None, None, handoff
    )
    forecast_frames = [
        step
        for step in steps
        if step["emit_frame"] and not step["is_handoff"]
    ]
    assert len(forecast_frames) == 14
    assert datetime.fromisoformat(forecast_frames[-1]["valid_time"]) == handoff + timedelta(
        hours=168
    )


def test_processing_failure_after_bootstrap_keeps_previous_publication(monkeypatch, tmp_path):
    import json
    from types import SimpleNamespace

    import numpy as np
    from rasterio.crs import CRS
    from rasterio.transform import from_origin

    from snow_melt_static.forecast import publish_current_and_forecast

    monkeypatch.setenv("API_DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("SNOW_MELT_PUBLISH_MODE", "local")
    current = tmp_path / "current"
    current.mkdir()
    (current / "run_manifest.json").write_text(
        json.dumps({"run_id": "new", "sources": [{"source_timestamp": BASE.isoformat()}]})
    )
    pointer = tmp_path / "runs" / "mt_hood" / "latest-publication.json"
    pointer.parent.mkdir(parents=True)
    pointer.write_text('{"previous": true}')
    now = BASE + timedelta(hours=2)
    grid, crs = from_origin(0, 1, 1, 1), CRS.from_epsg(32610)
    values = np.ones((1, 1))
    future = [
        {
            "start_time": now.isoformat(),
            "valid_time": (now + timedelta(hours=1)).isoformat(),
            "temperature_c": values,
            "precipitation_mm": values,
            "weather_transform": grid,
            "weather_crs": crs,
        }
    ]
    monkeypatch.setattr("snow_melt_static.forecast.load_model_config", dict)
    monkeypatch.setattr(
        "snow_melt_static.forecast.load_forecast_config",
        lambda: {"frame_interval_hours": 12, "forecast_horizon_hours": 168},
    )
    monkeypatch.setattr("snow_melt_static.forecast.run_snow_model", lambda *a, **k: current)
    monkeypatch.setattr("snow_melt_static.forecast.utc_now", lambda: now.isoformat())
    monkeypatch.setattr(
        "snow_melt_static.forecast._get_ndfd_intervals",
        lambda *a, **k: (
            {"retrieval_timestamp": now.isoformat(), "issue_time": now.isoformat()},
            future,
        ),
    )
    monkeypatch.setattr(
        "snow_melt_static.forecast.get_analyses",
        lambda *a: ([WeatherInterval(BASE, now, now, "RTMA/MRMS", values, values)], grid, crs),
    )

    def fail(*args):
        raise OSError("frame processing failed")

    monkeypatch.setattr("snow_melt_static.forecast._write_forecast_frames", fail)
    with pytest.raises(OSError, match="frame processing failed"):
        publish_current_and_forecast(SimpleNamespace(processed_slug="mt_hood"))
    assert json.loads(pointer.read_text()) == {"previous": True}
