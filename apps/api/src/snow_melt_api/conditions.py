"""Private condition reports and owner review."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import os
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from snow_melt_api.admin import require_admin
from snow_melt_api.config import get_control_root, get_data_root
from snow_melt_api.snow_layers import forecast_inspect, latest_forecast_run, latest_run

router = APIRouter(tags=["conditions"])
REGION = os.getenv("SNOW_MELT_REGION", "mt_hood").strip() or "mt_hood"
BOUNDS_BY_REGION = {
    "mt_hood": (-122.45, 45.18, -121.25, 45.82),
    "pnw": (-124.8, 41.9, -111.0, 49.1),
}
BOUNDS = BOUNDS_BY_REGION.get(REGION, BOUNDS_BY_REGION["mt_hood"])
COVERAGES = {"bare_ground", "patchy_snow", "mostly_snow_covered", "fully_snow_covered"}
SURFACES = {"natural_terrain", "trail", "forest_road", "plowed_road", "groomed_trail", "other"}
LOCK = threading.Lock()
RATE: dict[str, list[float]] = {}
LOGGER = logging.getLogger(__name__)


class ConditionReportInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    submission_id: str = Field(pattern=r"^[0-9a-fA-F-]{36}$")
    lat: float = Field(allow_inf_nan=False)
    lon: float = Field(allow_inf_nan=False)
    observed_at: datetime
    snow_coverage: str
    depth_in: float | None = Field(default=None, ge=0, le=1000)
    surface_type: str | None = None
    notes: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def supported_region(self):
        min_lon, min_lat, max_lon, max_lat = BOUNDS
        if not (min_lat <= self.lat <= max_lat and min_lon <= self.lon <= max_lon):
            raise ValueError(f"Selected location is outside the {REGION} supported reporting area")
        return self

    @field_validator("observed_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("Observation time must include a timezone")
        now = datetime.now(UTC)
        if value.astimezone(UTC) > now + timedelta(minutes=5):
            raise ValueError("Observation time cannot be more than 5 minutes in the future")
        if value.astimezone(UTC) < now - timedelta(days=3650):
            raise ValueError("Observation time must be within the last 10 years")
        return value.astimezone(UTC)

    @field_validator("snow_coverage")
    @classmethod
    def coverage_choice(cls, value: str) -> str:
        if value not in COVERAGES:
            raise ValueError("Choose a valid snow coverage value")
        return value

    @field_validator("surface_type")
    @classmethod
    def surface_choice(cls, value: str | None) -> str | None:
        if value is not None and value not in SURFACES:
            raise ValueError("Choose a valid surface type")
        return value

    @field_validator("notes")
    @classmethod
    def clean_notes(cls, value: str | None) -> str | None:
        return value.strip() or None if value is not None else None


def _utc(value: datetime | None = None) -> str:
    return (value or datetime.now(UTC)).astimezone(UTC).isoformat().replace("+00:00", "Z")


def _csv_safe(value: Any) -> Any:
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + value
    return value


def _local_path() -> Path:
    return Path(
        os.getenv("CONDITION_REPORTS_FILE", str(get_control_root() / "condition-reports.json"))
    )


def _firestore():
    if (
        os.getenv(
            "CONDITION_REPORTS_BACKEND",
            "firestore" if os.getenv("API_ENV") == "production" else "local",
        )
        != "firestore"
    ):
        return None
    from google.cloud import firestore

    return firestore.Client(
        project=os.getenv("GOOGLE_CLOUD_PROJECT") or os.getenv("CLOUD_RUN_PROJECT")
    )


def _get_report(submission_id: str) -> dict[str, Any] | None:
    db = _firestore()
    if db:
        snap = db.collection("condition_reports").document(submission_id).get()
        return snap.to_dict() if snap.exists else None
    path = _local_path()
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text()).get(submission_id)
    except (OSError, json.JSONDecodeError):
        return None


def _save_report(document: dict[str, Any]) -> dict[str, Any]:
    db = _firestore()
    if db:
        from google.cloud import firestore

        ref = db.collection("condition_reports").document(document["submission_id"])
        transaction = db.transaction()

        @firestore.transactional
        def save(tx):
            old = ref.get(transaction=tx)
            if old.exists:
                return old.to_dict()
            tx.create(ref, document)
            return document

        return save(transaction)
    path = _local_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with LOCK:
        try:
            records = json.loads(path.read_text()) if path.exists() else {}
        except (OSError, json.JSONDecodeError):
            records = {}
        existing = records.get(document["submission_id"])
        if existing:
            return existing
        records[document["submission_id"]] = document
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(records, indent=2))
        temp.replace(path)
    return document


def _rate_limit(request: Request) -> None:
    # Cloudflare supplies the client address on proxied requests. Direct origin
    # traffic falls back to the Cloud Run socket peer; never trust X-Forwarded-For.
    cloudflare_ip = (
        request.headers.get("cf-connecting-ip") if request.headers.get("cf-ray") else None
    )
    address = cloudflare_ip or (request.client.host if request.client else "unknown")
    key = hashlib.sha256(address.encode()).hexdigest()
    now = time.time()
    with LOCK:
        recent = [stamp for stamp in RATE.get(key, []) if now - stamp < 3600]
        if len(recent) >= 8:
            raise HTTPException(429, "Please wait before submitting another report")
        RATE[key] = recent + [now]


def _model_context(lat: float, lon: float, observed_at: datetime) -> dict[str, Any]:
    context: dict[str, Any] = {
        "context_status": "missing",
        "model_publication_id": None,
        "model_version": None,
        "estimated_depth_in": None,
        "model_valid_time": None,
        "forecast_lead_hours": None,
        "time_mismatch_seconds": None,
        "raw_snodas_baseline_depth_cm": None,
        "raw_snodas_baseline_valid_time": None,
        "current_publication_timestamp": None,
        "current_publication_estimated_depth_in": None,
    }
    current = None
    forecast = None
    try:
        current = latest_run(get_data_root())
    except Exception as exc:  # noqa: BLE001 - model context is optional by design.
        LOGGER.warning("Could not load current model publication for condition report: %s", exc)
    try:
        forecast = latest_forecast_run(get_data_root())
    except Exception as exc:  # noqa: BLE001 - model context is optional by design.
        LOGGER.warning("Could not load forecast publication for condition report: %s", exc)
    manifest = current[0] if current else {}
    forecast_manifest = forecast[0] if forecast else {}
    context["model_publication_id"] = forecast_manifest.get("run_id") or manifest.get("run_id")
    context["model_version"] = forecast_manifest.get("forecast_config_version") or manifest.get(
        "model_version"
    )
    context["current_publication_timestamp"] = manifest.get("run_timestamp")
    try:
        frames = forecast_manifest.get("frames", [])
        usable = [
            (i, datetime.fromisoformat(f["valid_time"]))
            for i, f in enumerate(frames)
            if f.get("valid_time")
        ]
        past = [(i, t) for i, t in usable if t <= observed_at]
        best = max(past, key=lambda item: item[1]) if past else None
        if best:
            estimate = forecast_inspect(get_data_root(), best[0], lat, lon)
            valid = best[1]
            issue_raw = forecast_manifest.get("run_timestamp")
            issue = datetime.fromisoformat(issue_raw) if issue_raw else valid
            context.update(
                {
                    "estimated_depth_in": estimate.get("snowDepthIn"),
                    "model_valid_time": _utc(valid),
                    "forecast_lead_hours": max(0, round((valid - issue).total_seconds() / 3600, 2)),
                    "time_mismatch_seconds": round((observed_at - valid).total_seconds()),
                    "context_status": "matched_latest_available_frame",
                }
            )
    except Exception as exc:  # noqa: BLE001 - model context is optional by design.
        LOGGER.warning("Could not match a forecast frame to condition report: %s", exc)
    try:
        from snow_melt_api.snow_layers import inspect_snow_point

        current_point = inspect_snow_point(get_data_root(), lat, lon)
        context["raw_snodas_baseline_depth_cm"] = current_point.get("baselineSnowDepthCm")
        context["current_publication_estimated_depth_in"] = current_point.get("snowDepthIn")
        snodas = next(
            (
                source
                for source in manifest.get("sources", [])
                if source.get("name") == "NOHRSC Snow Depth"
            ),
            None,
        )
        context["raw_snodas_baseline_valid_time"] = snodas.get("timestamp") if snodas else None
    except Exception as exc:  # noqa: BLE001 - reports must survive unavailable raster context.
        LOGGER.warning("Could not attach current model baseline to condition report: %s", exc)
    if context["context_status"] == "missing" and (current or forecast):
        context["context_status"] = "no_prediction_at_observation_time"
    return context


@router.post("/api/conditions")
def submit_condition(
    body: ConditionReportInput,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    if idempotency_key and idempotency_key != body.submission_id:
        raise HTTPException(400, "Idempotency key must match submission ID")
    old = _get_report(body.submission_id)
    if old:
        return {"report_id": old["report_id"], "status": "submitted", "duplicate": True}
    _rate_limit(request)
    observed = body.observed_at.astimezone(UTC)
    document = {
        **body.model_dump(),
        "report_id": str(uuid.uuid4()),
        "observed_at": _utc(observed),
        "submitted_at": _utc(),
        "review_status": "new",
        "depth_units": "inches",
        "model_context": _model_context(body.lat, body.lon, observed),
    }
    saved = _save_report(document)
    return {
        "report_id": saved["report_id"],
        "status": "submitted",
        "duplicate": saved is not document,
    }


@router.get("/api/admin/condition-reports")
def list_condition_reports(
    start: str | None = None,
    end: str | None = None,
    review_status: str | None = None,
    response: Response = None,
    _admin: None = Depends(require_admin),
):
    if response is not None:
        response.headers["Cache-Control"] = "private, no-store"
    db = _firestore()
    if db:
        rows = [snap.to_dict() for snap in db.collection("condition_reports").stream()]
    else:
        path = _local_path()
        rows = list(json.loads(path.read_text()).values()) if path.exists() else []
    rows = [
        row
        for row in rows
        if (not start or row["observed_at"] >= start)
        and (not end or row["observed_at"] <= end)
        and (not review_status or row["review_status"] == review_status)
    ]
    rows.sort(key=lambda row: row["observed_at"], reverse=True)
    return {"reports": rows}


@router.get("/api/admin/condition-reports.csv")
def export_condition_reports(
    start: str | None = None,
    end: str | None = None,
    review_status: str | None = None,
    _admin: None = Depends(require_admin),
):
    rows = list_condition_reports(start, end, review_status, Response(), _admin)
    output = io.StringIO()
    fields = [
        "report_id",
        "lat",
        "lon",
        "observed_at",
        "submitted_at",
        "snow_coverage",
        "depth_in",
        "depth_units",
        "surface_type",
        "notes",
        "review_status",
        "model_context",
    ]
    writer = csv.DictWriter(output, fieldnames=fields)
    writer.writeheader()
    for row in rows["reports"]:
        writer.writerow(
            {
                **row,
                "notes": _csv_safe(row.get("notes")),
                "model_context": json.dumps(row.get("model_context", {}), separators=(",", ":")),
            }
        )
    return Response(
        output.getvalue(),
        media_type="text/csv",
        headers={
            "Content-Disposition": "attachment; filename=condition-reports.csv",
            "Cache-Control": "private, no-store",
        },
    )


@router.patch("/api/admin/condition-reports/{report_id}")
def review_condition_report(
    report_id: str, review_status: str, _admin: None = Depends(require_admin)
):
    if review_status not in {"new", "reviewed", "excluded"}:
        raise HTTPException(400, "Invalid review status")
    db = _firestore()
    if db:
        ref = db.collection("condition_reports").where("report_id", "==", report_id).limit(1).get()
        if not ref:
            raise HTTPException(404, "Report not found")
        ref[0].reference.update({"review_status": review_status})
    else:
        path = _local_path()
        with LOCK:
            data = json.loads(path.read_text()) if path.exists() else {}
            row = next((item for item in data.values() if item["report_id"] == report_id), None)
            if not row:
                raise HTTPException(404, "Report not found")
            row["review_status"] = review_status
            path.write_text(json.dumps(data, indent=2))
    return {"report_id": report_id, "review_status": review_status}
