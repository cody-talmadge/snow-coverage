from __future__ import annotations

import json
import os
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from google.api_core.exceptions import GoogleAPIError

from snow_melt_static.forecast import publish_current_and_forecast
from snow_melt_static.input_cache import expire_cloud_inputs
from snow_melt_static.manifest import utc_now
from snow_melt_static.model_config import load_forecast_config, load_model_config
from snow_melt_static.paths import control_root
from snow_melt_static.regions import load_region

LOCK_OBJECT = "admin/active-job-lock.json"


def _jobs_dir() -> Path:
    return control_root() / "admin" / "jobs"


def _read_job(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_job(job: dict[str, Any]) -> None:
    path = _jobs_dir() / f"{job['job_id']}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(json.dumps(job, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def _storage_bucket():
    bucket_name = os.getenv("SNOW_MELT_GCS_CONTROL_BUCKET", "").strip()
    if not bucket_name:
        raise RuntimeError("SNOW_MELT_GCS_CONTROL_BUCKET is required for Cloud Run jobs")
    from google.cloud import storage

    return storage.Client().bucket(bucket_name)


def _acquire_lock(owner: str) -> bool:
    from google.api_core.exceptions import PreconditionFailed

    blob = _storage_bucket().blob(LOCK_OBJECT)
    payload = {
        "owner": owner,
        "created_at": datetime.now(UTC).isoformat(),
        "expires_at": (datetime.now(UTC) + timedelta(hours=6)).isoformat(),
    }
    # Job executions normally finish in minutes. Use a six-hour lease to recover from a
    # terminated execution without allowing a stale lock to block future schedules forever.
    for _attempt in range(2):
        try:
            blob.upload_from_string(json.dumps(payload), content_type="application/json", if_generation_match=0)
            return True
        except PreconditionFailed:
            try:
                blob.reload()
                existing = json.loads(blob.download_as_text())
                expiry = datetime.fromisoformat(str(existing.get("expires_at", "")))
                if expiry > datetime.now(UTC):
                    return False
                blob.delete(if_generation_match=blob.generation)
            except (AttributeError, GoogleAPIError, TypeError, ValueError):
                return False
    return False


def _owns_lock(owner: str) -> bool:
    blob = _storage_bucket().blob(LOCK_OBJECT)
    try:
        blob.reload()
        return json.loads(blob.download_as_text()).get("owner") == owner
    except (AttributeError, GoogleAPIError, TypeError, ValueError):
        return False


def _release_lock(owner: str) -> None:
    blob = _storage_bucket().blob(LOCK_OBJECT)
    try:
        blob.reload()
        if json.loads(blob.download_as_text()).get("owner") == owner:
            blob.delete(if_generation_match=blob.generation)
    except (AttributeError, GoogleAPIError, TypeError, ValueError):
        return


def _pending_admin_job() -> dict[str, Any] | None:
    jobs_dir = _jobs_dir()
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        candidates = []
        if jobs_dir.exists():
            for path in jobs_dir.glob("[0-9a-f]*.json"):
                try:
                    job = _read_job(path)
                except (OSError, json.JSONDecodeError):
                    continue
                if job.get("status") == "queued" and job.get("job_type") == "publish_current_and_forecast":
                    candidates.append(job)
        if candidates:
            return min(candidates, key=lambda item: str(item.get("created_at", "")))
        time.sleep(1)
    return None


def _execute(job: dict[str, Any], *, owns_lock: bool) -> int:
    job_id = str(job["job_id"])
    started_monotonic = time.monotonic()
    job.update({"status": "running", "started_at": utc_now()})
    _write_job(job)
    os.environ["SNOW_MELT_MODEL_CONFIG_VERSION"] = str(job["current_config_version"])
    os.environ["SNOW_MELT_FORECAST_CONFIG_VERSION"] = str(job["forecast_config_version"])
    try:
        region_id = os.getenv("SNOW_MELT_REGION", "mt_hood").strip() or "mt_hood"
        publication = publish_current_and_forecast(load_region(region_id))
        if job.get("job_type") == "scheduled_current_and_forecast":
            # A cleanup failure must not invalidate a release already published.
            try:
                expire_cloud_inputs()
            except (GoogleAPIError, OSError) as exc:
                print(f"Pipeline cache cleanup failed: {exc}", flush=True)
        job.update({
            "status": "success",
            "finished_at": utc_now(),
            "publication": publication,
            "error": None,
        })
        return 0
    except Exception as exc:
        job.update({"status": "failure", "finished_at": utc_now(), "error": str(exc)})
        raise
    finally:
        job["duration_seconds"] = round(time.monotonic() - started_monotonic, 3)
        print(
            json.dumps(
                {
                    "event": "snow_pipeline_job_finished",
                    "job_id": job_id,
                    "job_type": job.get("job_type"),
                    "region": os.getenv("SNOW_MELT_REGION", "mt_hood").strip() or "mt_hood",
                    "status": job.get("status"),
                    "duration_seconds": job["duration_seconds"],
                    "started_at": job.get("started_at"),
                    "finished_at": job.get("finished_at"),
                }
            ),
            flush=True,
        )
        _write_job(job)
        if owns_lock:
            _release_lock(job_id)


def main() -> None:
    kind = os.getenv("SNOW_MELT_JOB_KIND", "admin").strip().lower()
    if kind == "admin":
        job = _pending_admin_job()
        if job is None:
            raise RuntimeError("No queued admin publish request was found")
        job_id = str(job["job_id"])
        if not _owns_lock(job_id):
            raise RuntimeError("The queued admin publish request no longer owns the job lock")
        _execute(job, owns_lock=True)
        return

    if kind != "scheduled":
        raise RuntimeError("SNOW_MELT_JOB_KIND must be admin or scheduled")
    job_id = uuid.uuid4().hex
    if not _acquire_lock(job_id):
        print("Skipped scheduled run: another generation is already active")
        return
    job = {
        "job_id": job_id,
        "job_type": "scheduled_current_and_forecast",
        "status": "queued",
        "created_at": utc_now(),
        "current_config_version": None,
        "forecast_config_version": None,
        "error": None,
    }
    _write_job(job)
    try:
        current = load_model_config()
        forecast = load_forecast_config()
        job["current_config_version"] = current["version"]
        job["forecast_config_version"] = forecast["version"]
        _write_job(job)
    except Exception as exc:
        job.update({"status": "failure", "finished_at": utc_now(), "error": str(exc)})
        _write_job(job)
        _release_lock(job_id)
        raise
    _execute(job, owns_lock=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"Cloud Run snow publish failed: {error}", file=sys.stderr)
        raise
