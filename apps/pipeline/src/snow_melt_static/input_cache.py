"""Local staging for immutable inputs shared between Cloud Run executions."""

import hashlib
import json
import os
import shutil
import tempfile
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path

from snow_melt_static.paths import cache_dir


def cache_key(*inputs):
    return hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()


@lru_cache(maxsize=2)
def _bucket(name):
    from google.cloud import storage

    return storage.Client().bucket(name)


def _blob(key):
    if os.getenv("SNOW_MELT_PUBLISH_MODE", "local").lower() != "gcs":
        return None
    return _bucket(os.environ["SNOW_MELT_GCS_DATA_BUCKET"]).blob(f"pipeline-cache/{key}")


def restore(key: str, destination: Path) -> bool:
    """Only expose a complete file, even when two workers request the same input."""
    local = cache_dir() / "inputs" / key
    destination.parent.mkdir(parents=True, exist_ok=True)
    if local.is_file():
        shutil.copyfile(local, destination)
        return True
    blob = _blob(key)
    if blob is None:
        return False
    from google.api_core.exceptions import NotFound

    with tempfile.TemporaryDirectory(dir=destination.parent) as staging:
        temp = Path(staging) / "download"
        try:
            blob.download_to_filename(str(temp))
        except NotFound:
            return False
        temp.replace(destination)
    return True


def store(key: str, source: Path) -> None:
    blob = _blob(key)
    if blob is not None:
        from google.api_core.exceptions import PreconditionFailed

        try:
            blob.upload_from_filename(str(source), if_generation_match=0)
        except PreconditionFailed:
            pass
        return
    local = cache_dir() / "inputs" / key
    local.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=local.parent) as staging:
        temp = Path(staging) / "upload"
        shutil.copyfile(source, temp)
        temp.replace(local)


def expire_cloud_inputs() -> None:
    if os.getenv("SNOW_MELT_PUBLISH_MODE", "local").lower() != "gcs":
        return
    from google.api_core.exceptions import NotFound, PreconditionFailed

    cutoff = datetime.now(UTC) - timedelta(days=14)
    bucket = _bucket(os.environ["SNOW_MELT_GCS_DATA_BUCKET"])
    for blob in bucket.list_blobs(prefix="pipeline-cache/"):
        if blob.time_created is None or blob.time_created >= cutoff:
            continue
        try:
            blob.delete(if_generation_match=blob.generation)
        except (NotFound, PreconditionFailed):
            continue
