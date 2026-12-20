import json
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from snow_melt_api.main import app


def payload(**changes):
    value = {
        "submission_id": "83d1ef6c-cae3-4f84-9c4d-748fa361a8df",
        "lat": 45.5,
        "lon": -121.8,
        "observed_at": datetime.now(UTC).isoformat(),
        "snow_coverage": "patchy_snow",
        "depth_in": None,
        "surface_type": None,
        "notes": None,
    }
    return {**value, **changes}


def test_submission_is_private_and_idempotent(monkeypatch, tmp_path):
    monkeypatch.setenv("CONDITION_REPORTS_BACKEND", "local")
    monkeypatch.setenv("CONDITION_REPORTS_FILE", str(tmp_path / "reports.json"))
    monkeypatch.setenv("API_DATA_ROOT", str(tmp_path / "missing-model"))
    client = TestClient(app)
    response = client.post(
        "/api/conditions",
        json=payload(),
        headers={"Idempotency-Key": "83d1ef6c-cae3-4f84-9c4d-748fa361a8df"},
    )
    assert response.status_code == 200
    assert response.json()["duplicate"] is False
    retry = client.post(
        "/api/conditions",
        json=payload(),
        headers={"Idempotency-Key": "83d1ef6c-cae3-4f84-9c4d-748fa361a8df"},
    )
    assert retry.status_code == 200
    assert retry.json()["duplicate"] is True
    stored = json.loads((tmp_path / "reports.json").read_text())
    report = next(iter(stored.values()))
    assert report["model_context"]["context_status"] == "missing"
    assert report["submitted_at"].endswith("Z")
    assert client.get("/api/admin/condition-reports").status_code in {401, 403, 503}
    assert client.get("/api/admin/condition-reports.csv").status_code in {401, 403, 503}


def test_submission_validates_location_values_and_future_time(monkeypatch, tmp_path):
    monkeypatch.setenv("CONDITION_REPORTS_BACKEND", "local")
    monkeypatch.setenv("CONDITION_REPORTS_FILE", str(tmp_path / "reports.json"))
    client = TestClient(app)
    assert client.post("/api/conditions", json=payload(lat=46)).status_code == 422
    assert client.post("/api/conditions", json=payload(snow_coverage="unknown")).status_code == 422
    future = (datetime.now(UTC) + timedelta(minutes=7)).isoformat()
    assert client.post("/api/conditions", json=payload(observed_at=future)).status_code == 422


def test_submission_rate_limit(monkeypatch, tmp_path):
    from snow_melt_api.conditions import RATE

    RATE.clear()
    monkeypatch.setenv("CONDITION_REPORTS_BACKEND", "local")
    monkeypatch.setenv("CONDITION_REPORTS_FILE", str(tmp_path / "reports.json"))
    client = TestClient(app)
    for index in range(8):
        request = payload(submission_id=f"00000000-0000-4000-8000-{index:012d}")
        assert client.post("/api/conditions", json=request).status_code == 200
    assert (
        client.post(
            "/api/conditions", json=payload(submission_id="99999999-0000-4000-8000-000000000000")
        ).status_code
        == 429
    )


def test_storage_failure_can_be_retried_without_duplicate(monkeypatch, tmp_path):
    from snow_melt_api import conditions

    conditions.RATE.clear()
    monkeypatch.setenv("CONDITION_REPORTS_BACKEND", "local")
    monkeypatch.setenv("CONDITION_REPORTS_FILE", str(tmp_path / "reports.json"))
    monkeypatch.setenv("API_DATA_ROOT", str(tmp_path / "no-model"))
    client = TestClient(app, raise_server_exceptions=False)
    save = conditions._save_report
    monkeypatch.setattr(
        conditions,
        "_save_report",
        lambda document: (_ for _ in ()).throw(OSError("disk unavailable")),
    )
    request = payload()
    assert client.post("/api/conditions", json=request).status_code == 500
    monkeypatch.setattr(conditions, "_save_report", save)
    assert client.post("/api/conditions", json=request).status_code == 200
    assert len(json.loads((tmp_path / "reports.json").read_text())) == 1
