from fastapi.testclient import TestClient
import pytest

from snow_melt_api.main import app
from snow_melt_api.snow_layers import (
    DEFAULT_CANOPY_MELT_IN,
    DEFAULT_ELEVATION_ADJUST_IN,
    DEFAULT_SOLAR_MELT_IN,
    _actual_adjustment_amounts,
    _live_adjustment_amounts,
    _live_modeled_depth,
)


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


def test_snow_adjustment_query_defaults_are_hardcoded() -> None:
    schema = app.openapi()
    snow_tile_params = schema["paths"]["/api/tiles/snow/{z}/{x}/{y}.png"]["get"]["parameters"]
    inspect_params = schema["paths"]["/api/inspect"]["get"]["parameters"]

    snow_tile_defaults = {param["name"]: param["schema"].get("default") for param in snow_tile_params}
    inspect_defaults = {param["name"]: param["schema"].get("default") for param in inspect_params}

    for defaults in (snow_tile_defaults, inspect_defaults):
        assert defaults["solarMeltIn"] == DEFAULT_SOLAR_MELT_IN
        assert defaults["canopyMeltIn"] == DEFAULT_CANOPY_MELT_IN
        assert defaults["elevationAdjustIn"] == DEFAULT_ELEVATION_ADJUST_IN


def test_canopy_adjustment_subtracts_open_area_loss() -> None:
    no_canopy = _live_modeled_depth(100, _live_adjustment_amounts(1, 0, 1500, (0, 3000), 20, 1, 0))
    half_canopy = _live_modeled_depth(100, _live_adjustment_amounts(1, 50, 1500, (0, 3000), 20, 1, 0))
    full_canopy = _live_modeled_depth(100, _live_adjustment_amounts(1, 100, 1500, (0, 3000), 20, 1, 0))

    assert no_canopy == pytest.approx(46.66)
    assert half_canopy == pytest.approx(47.93)
    assert full_canopy == pytest.approx(49.2)


def test_elevation_adjustment_subtracts_less_at_higher_elevation() -> None:
    low_adjustments = _live_adjustment_amounts(0, 100, 0, (0, 3000), 0, 0, 10)
    middle_adjustments = _live_adjustment_amounts(0, 100, 1500, (0, 3000), 0, 0, 10)
    high_adjustments = _live_adjustment_amounts(0, 100, 3000, (0, 3000), 0, 0, 10)
    low = _live_modeled_depth(100, low_adjustments)
    middle = _live_modeled_depth(100, middle_adjustments)
    high = _live_modeled_depth(100, high_adjustments)

    assert low == pytest.approx(74.6)
    assert middle == pytest.approx(94.332, abs=0.001)
    assert high == pytest.approx(98.735, abs=0.001)
    assert low_adjustments["elevationMeltIn"] == pytest.approx(10)
    assert middle_adjustments["elevationMeltIn"] == pytest.approx(2.231, abs=0.001)
    assert high_adjustments["elevationMeltIn"] == pytest.approx(0.498, abs=0.001)


def test_actual_adjustment_amounts_stop_at_available_snow() -> None:
    actual = _actual_adjustment_amounts(
        25.4,
        {
            "solarMeltIn": 4,
            "canopyMeltIn": 4,
            "elevationMeltIn": 10,
        },
    )

    assert actual["solarMeltIn"] == pytest.approx(4)
    assert actual["canopyMeltIn"] == pytest.approx(4)
    assert actual["elevationMeltIn"] == pytest.approx(2)


def test_transport_preview_endpoint_returns_geojson(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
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
