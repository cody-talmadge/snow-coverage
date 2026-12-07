from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from snow_melt_static.forecast import _get_nws_intervals


def _weather(monkeypatch, start="2026-12-06T00:00:00Z", hours=240):
    point = {"properties": {"forecastGridData": "https://api.weather.gov/gridpoints/PQR/139,97"}}
    grid = {
        "properties": {
            "generatedAt": start,
            "updateTime": start,
            "temperature": {
                "uom": "wmoUnit:degC",
                "values": [{"validTime": f"{start}/PT{hours}H", "value": 2}],
            },
            "quantitativePrecipitation": {
                "uom": "wmoUnit:mm",
                "values": [{"validTime": f"{start}/PT{hours}H", "value": hours}],
            },
        }
    }
    monkeypatch.setattr(
        "snow_melt_static.forecast._get_json", lambda url: point if "/points/" in url else grid
    )
    monkeypatch.setattr(
        "snow_melt_static.forecast._grid_elevation_m", lambda point, region: (1000, "test")
    )


def test_partial_first_interval_starts_at_processing_time(monkeypatch):
    _weather(monkeypatch)
    source = datetime(2026, 12, 6, 6, tzinfo=UTC)
    start = datetime(2026, 12, 6, 15, 15, tzinfo=UTC)
    _, intervals = _get_nws_intervals(start, 12, 168, None, anchor=source)
    assert intervals[0]["valid_time"] == "2026-12-06T18:00:00Z"
    assert intervals[0]["duration_hours"] == 2.75
    assert intervals[0]["precipitation_mm"] == pytest.approx(2.75)
    assert intervals[1]["valid_time"] == "2026-12-07T06:00:00Z"
    assert intervals[1]["duration_hours"] == 12
    assert len(intervals) == 14


def test_exact_boundary_selects_following_boundary(monkeypatch):
    _weather(monkeypatch)
    source = datetime(2026, 12, 6, 6, tzinfo=UTC)
    _, intervals = _get_nws_intervals(
        datetime(2026, 12, 6, 18, tzinfo=UTC), 12, 168, None, anchor=source
    )
    assert intervals[0]["valid_time"] == "2026-12-07T06:00:00Z"
    assert intervals[0]["duration_hours"] == 12


def test_daylight_saving_does_not_change_utc_cycles(monkeypatch):
    _weather(monkeypatch, start="2026-03-07T00:00:00Z")
    source = datetime(2026, 3, 7, 6, tzinfo=UTC)
    _, intervals = _get_nws_intervals(
        datetime(2026, 3, 7, 15, tzinfo=UTC), 12, 48, None, anchor=source
    )
    local = [
        datetime.fromisoformat(x["valid_time"]).astimezone(ZoneInfo("America/Los_Angeles"))
        for x in intervals
    ]
    assert all(t.minute == 0 for t in local)
    assert [(t.hour, t.tzname()) for t in local[:3]] == [(10, "PST"), (22, "PST"), (11, "PDT")]


def test_missing_temperature_at_processing_time_does_not_publish(monkeypatch):
    _weather(monkeypatch, start="2026-12-06T16:00:00Z")
    with pytest.raises(ValueError, match="does not cover the first future interval"):
        _get_nws_intervals(
            datetime(2026, 12, 6, 15, tzinfo=UTC),
            12,
            168,
            None,
            anchor=datetime(2026, 12, 6, 6, tzinfo=UTC),
        )


@pytest.mark.parametrize(
    ("archive", "already_published", "reason"),
    [
        ("2026-12-05T06:00:00Z", None, "archive is not available"),
        ("2026-12-06T06:00:00Z", "2026-12-06T06:00:00Z", "already published"),
    ],
)
def test_scheduled_job_retains_publication_if_missing_or_already_used(
    monkeypatch, tmp_path, archive, already_published, reason
):
    import json
    from types import SimpleNamespace

    from snow_melt_static.forecast import publish_current_and_forecast

    current = tmp_path / "current"
    current.mkdir()
    (current / "run_manifest.json").write_text(
        json.dumps({"sources": [{"source_timestamp": archive}]})
    )
    monkeypatch.setenv("SNOW_MELT_JOB_KIND", "scheduled")
    monkeypatch.setattr("snow_melt_static.forecast.load_model_config", dict)
    monkeypatch.setattr("snow_melt_static.forecast.load_forecast_config", dict)
    monkeypatch.setattr("snow_melt_static.forecast.run_snow_model", lambda *a, **k: current)
    monkeypatch.setattr("snow_melt_static.forecast.utc_now", lambda: "2026-12-06T15:00:00Z")
    monkeypatch.setattr(
        "snow_melt_static.forecast._published_source_time", lambda _: already_published
    )
    result = publish_current_and_forecast(SimpleNamespace(processed_slug="mt_hood"))
    assert result["skipped"] is True
    assert reason in result["reason"]
    assert not current.exists()


def test_missing_precipitation_coverage_stops_the_sequence(monkeypatch):
    start = "2026-12-06T00:00:00Z"
    point = {"properties": {"forecastGridData": "https://api.weather.gov/gridpoints/PQR/139,97"}}
    grid = {
        "properties": {
            "temperature": {"values": [{"validTime": f"{start}/PT240H", "value": 2}]},
            "quantitativePrecipitation": {"values": [{"validTime": f"{start}/PT20H", "value": 0}]},
        }
    }
    monkeypatch.setattr(
        "snow_melt_static.forecast._get_json", lambda url: point if "/points/" in url else grid
    )
    monkeypatch.setattr("snow_melt_static.forecast._grid_elevation_m", lambda *args: (1000, "test"))
    _, intervals = _get_nws_intervals(
        datetime(2026, 12, 6, 15, tzinfo=UTC),
        12,
        168,
        None,
        anchor=datetime(2026, 12, 6, 6, tzinfo=UTC),
    )
    assert [frame["valid_time"] for frame in intervals] == ["2026-12-06T18:00:00Z"]
