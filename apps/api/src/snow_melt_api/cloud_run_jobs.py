from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from typing import Any

LOCK_OBJECT = "admin/active-job-lock.json"


def _storage_bucket():
    bucket_name = os.getenv("SNOW_MELT_GCS_CONTROL_BUCKET", "").strip()
    if not bucket_name:
        raise RuntimeError("SNOW_MELT_GCS_CONTROL_BUCKET is required for Cloud Run jobs")
    from google.cloud import storage

    return storage.Client().bucket(bucket_name)


def acquire_job_lock(owner: str, *, lease_hours: int = 6) -> bool:
    from google.api_core.exceptions import GoogleAPIError, PreconditionFailed

    bucket = _storage_bucket()
    blob = bucket.blob(LOCK_OBJECT)
    payload = {
        "owner": owner,
        "created_at": datetime.now(UTC).isoformat(),
        "expires_at": (datetime.now(UTC) + timedelta(hours=lease_hours)).isoformat(),
    }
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


def release_job_lock(owner: str) -> None:
    from google.api_core.exceptions import GoogleAPIError

    bucket = _storage_bucket()
    blob = bucket.blob(LOCK_OBJECT)
    try:
        blob.reload()
        payload: dict[str, Any] = json.loads(blob.download_as_text())
        if payload.get("owner") == owner:
            blob.delete(if_generation_match=blob.generation)
    except (AttributeError, GoogleAPIError, TypeError, ValueError):
        return


def invoke_fixed_job(job_name: str) -> dict[str, Any]:
    project = os.getenv("CLOUD_RUN_PROJECT", "").strip()
    region = os.getenv("CLOUD_RUN_REGION", "").strip()
    if not project or not region or not job_name:
        raise RuntimeError("CLOUD_RUN_PROJECT, CLOUD_RUN_REGION, and Cloud Run Job name are required")
    if not all(character.isalnum() or character in "-_" for character in job_name):
        raise RuntimeError("Configured Cloud Run Job name is invalid")

    import google.auth
    from google.auth.transport.requests import AuthorizedSession

    credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    session = AuthorizedSession(credentials)
    url = (
        "https://run.googleapis.com/v2/projects/"
        f"{project}/locations/{region}/jobs/{job_name}:run"
    )
    response = session.post(url, json={}, timeout=30)
    if response.status_code >= 300:
        raise RuntimeError(f"Cloud Run Job invocation failed ({response.status_code}): {response.text[:1000]}")
    result = response.json()
    if not isinstance(result, dict) or not result.get("name"):
        raise RuntimeError("Cloud Run Jobs API returned no operation name")
    return result
