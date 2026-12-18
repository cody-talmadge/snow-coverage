import pytest
from fastapi.testclient import TestClient

from snow_melt_api.main import app

client = TestClient(app)


def test_health() -> None:
    response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == "snow-melt-api"
    assert "timestamp" in body


def test_latest_metadata_shape(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_DATA_ROOT", str(tmp_path))
    response = client.get("/api/metadata/latest")

    assert response.status_code == 200
    body = response.json()
    assert body == {
        "region": "Mt. Hood pilot area",
        "modelVersion": "not-run",
        "runTimestamp": None,
        "dataFreshness": "No model run yet",
        "sources": [],
    }


def test_latest_metadata_returns_snow_run(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    run_dir = tmp_path / "runs" / "mt_hood" / "run-1"
    run_dir.mkdir(parents=True)
    manifest = {
        "region_name": "Mt. Hood pilot area",
        "model_version": "snow-heuristic-v0",
        "run_timestamp": "2026-04-23T12:00:00+00:00",
        "binary_threshold": 0.5,
        "sources": [
            {
                "name": "NOHRSC Snow Depth",
                "source_timestamp": None,
                "retrieval_timestamp": "2026-04-23T11:00:00+00:00",
                "url": "https://example.test/nohrsc",
            }
        ],
    }
    (run_dir / "run_manifest.json").write_text(__import__("json").dumps(manifest), encoding="utf-8")
    (tmp_path / "runs" / "mt_hood" / "latest.json").write_text(
        __import__("json").dumps(
            {
                "run_id": "run-1",
                "run_manifest_path": str(run_dir / "run_manifest.json"),
                "run_timestamp": manifest["run_timestamp"],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("API_DATA_ROOT", str(tmp_path))

    response = client.get("/api/metadata/latest")

    assert response.status_code == 200
    body = response.json()
    assert body["modelVersion"] == "snow-heuristic-v0"
    assert body["runTimestamp"] == "2026-04-23T12:00:00+00:00"
    assert body["tileUrl"] == "/api/tiles/snow/{z}/{x}/{y}.png"
    assert [layer["id"] for layer in body["snowLayers"]] == ["modeled_depth", "baseline_depth"]
    assert body["snowLayers"][1]["tileUrl"] == "/api/tiles/snow/baseline_depth/{z}/{x}/{y}.png"


def test_debug_layers_returns_available_layers(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    static_dir = tmp_path / "processed" / "static" / "mt_hood"
    static_dir.mkdir(parents=True)
    (static_dir / "elevation_30m.tif").write_bytes(b"fixture")
    (static_dir / "slope_degrees_30m.tif").write_bytes(b"fixture")
    monkeypatch.setenv("API_DATA_ROOT", str(tmp_path))

    response = client.get("/api/debug/layers")

    assert response.status_code == 200
    body = response.json()
    assert body["region"] == "mt_hood"
    assert [layer["id"] for layer in body["layers"]] == ["elevation", "slope"]
    assert body["layers"][0]["tileUrl"] == "/api/debug/tiles/elevation/{z}/{x}/{y}.png"


def test_unknown_debug_tile_returns_404(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_DATA_ROOT", str(tmp_path))

    response = client.get("/api/debug/tiles/unknown/10/163/366.png")

    assert response.status_code == 404


def test_snow_tile_returns_404_without_run(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_DATA_ROOT", str(tmp_path))

    response = client.get("/api/tiles/snow/10/163/366.png")

    assert response.status_code == 404


def test_unknown_snow_layer_returns_404(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    run_dir = tmp_path / "runs" / "mt_hood" / "run-1"
    run_dir.mkdir(parents=True)
    (run_dir / "run_manifest.json").write_text("{}", encoding="utf-8")
    (tmp_path / "runs" / "mt_hood" / "latest.json").write_text(
        __import__("json").dumps(
            {
                "run_id": "run-1",
                "run_manifest_path": str(run_dir / "run_manifest.json"),
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("API_DATA_ROOT", str(tmp_path))

    response = client.get("/api/tiles/snow/not-a-layer/10/163/366.png")

    assert response.status_code == 404


def test_public_snow_endpoints_do_not_expose_legacy_adjustment_parameters() -> None:
    schema = app.openapi()
    snow_tile_params = schema["paths"]["/api/tiles/snow/{z}/{x}/{y}.png"]["get"]["parameters"]
    inspect_params = schema["paths"]["/api/inspect"]["get"]["parameters"]

    assert {param["name"] for param in snow_tile_params} == {"z", "x", "y"}
    assert {param["name"] for param in inspect_params} == {"lat", "lon"}


def test_transport_preview_endpoint_returns_geojson(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    static_dir = tmp_path / "processed" / "static" / "mt_hood"
    static_dir.mkdir(parents=True)
    (static_dir / "transport_preview.geojson").write_text(
        '{"type":"FeatureCollection","features":[]}', encoding="utf-8"
    )
    monkeypatch.setenv("API_DATA_ROOT", str(tmp_path))

    response = client.get("/api/debug/transport-preview.geojson")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/geo+json")
    assert response.json()["type"] == "FeatureCollection"


def test_forecast_metadata_exposes_snapshot_and_unmodeled_gap(monkeypatch, tmp_path) -> None:
    from snow_melt_api.snow_layers import latest_forecast_metadata

    manifest = {
        "run_timestamp": "2026-12-06T15:05:00Z",
        "forecast_sequence": {
            "source_valid_time": "2026-12-06T06:00:00Z",
            "weather_start_time": "2026-12-06T15:05:00Z",
            "unmodeled_gap_seconds": 32700,
            "gap_assumption": "Snapshot held unchanged until weather starts.",
            "frame_interval_hours": 12,
            "weather_provenance": [
                {
                    "kind": "analysis",
                    "start_time": "2026-12-06T06:00:00Z",
                    "end_time": "2026-12-06T07:00:00Z",
                    "source": "RTMA/MRMS",
                    "issue_time": None,
                }
            ],
            "forecast_filled_gaps": [],
        },
        "frames": [
            {"index": 0, "valid_time": "2026-12-06T06:00:00Z"},
            {"index": 1, "valid_time": "2026-12-06T18:00:00Z"},
        ],
    }
    monkeypatch.setattr(
        "snow_melt_api.snow_layers.latest_forecast_run", lambda _: (manifest, tmp_path)
    )
    result = latest_forecast_metadata(tmp_path)
    assert result["sourceValidTime"] == "2026-12-06T06:00:00Z"
    assert result["weatherStartTime"] == "2026-12-06T15:05:00Z"
    assert result["unmodeledGapSeconds"] == 32700
    assert result["gapAssumption"] == "Snapshot held unchanged until weather starts."
    assert result["weatherProvenance"][0]["kind"] == "analysis"
    assert result["forecastFilledGaps"] == []
    assert result["snapshots"][0]["label"] == "SNODAS estimate"
    assert result["snapshots"][1]["label"] == "Forecast"

    manifest["forecast_sequence"] = {}
    result = latest_forecast_metadata(tmp_path)
    assert result["sourceValidTime"] is None
    assert result["snapshots"][0]["label"] == "Current"


def test_forecast_frame_labels_distinguish_analyzed_and_filled_periods():
    from snow_melt_api.snow_layers import _forecast_frame_label

    sequence = {
        "forecast_handoff_time": "2026-12-07T06:00:00Z",
        "weather_provenance": [{"kind": "analysis"}],
        "forecast_filled_gaps": [],
    }
    frame = {"index": 1, "valid_time": "2026-12-06T18:00:00Z"}
    assert _forecast_frame_label(frame, sequence) == "Analysis-based estimate"
    sequence["forecast_filled_gaps"] = [{"start_time": "2026-12-06T17:00:00Z"}]
    assert _forecast_frame_label(frame, sequence) == "Estimate with forecast-filled weather"
    frame["valid_time"] = "2026-12-07T18:00:00Z"
    assert _forecast_frame_label(frame, sequence) == "Forecast"
