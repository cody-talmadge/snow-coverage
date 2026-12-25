"""Durable immutable copies of forecasts, including bootstrap acquisitions."""

from __future__ import annotations

import hashlib
import io
import json
import os
from datetime import UTC, datetime, timedelta
from functools import lru_cache, partial

import numpy as np
from rasterio.crs import CRS
from rasterio.transform import Affine

from snow_melt_static.paths import runs_dir
from snow_melt_static.weather_intervals import WeatherInterval


def encode_forecast(intervals: list[WeatherInterval], transform: Affine, crs: CRS) -> bytes:
    metadata = {
        "version": 2,
        "transform": list(transform)[:6],
        "crs": str(crs),
        "intervals": [
            {
                "start": x.start.isoformat(),
                "end": x.end.isoformat(),
                "issue_time": x.issue_time.isoformat(),
                "source": x.source,
                "available_time": x.available_time.isoformat() if x.available_time else None,
            }
            for x in intervals
        ],
    }
    arrays = {"metadata": np.array(json.dumps(metadata))}
    for index, interval in enumerate(intervals):
        arrays[f"temperature_{index}"] = interval.temperature_c
        arrays[f"precipitation_{index}"] = interval.precipitation_mm
        if interval.reference_elevation_m is not None:
            arrays[f"reference_elevation_{index}"] = interval.reference_elevation_m
    buffer = io.BytesIO()
    np.savez_compressed(buffer, **arrays)
    return buffer.getvalue()


def decode_forecast(content: bytes, transform: Affine, crs: CRS) -> list[WeatherInterval]:
    with np.load(io.BytesIO(content), allow_pickle=False) as archive:
        metadata = json.loads(str(archive["metadata"]))
        return [
            item.resolved()
            for item in _indexed_intervals(metadata, transform, crs, partial(_read_fields, archive))
        ]


def _read_fields(archive, index):
    name = f"reference_elevation_{index}"
    return (
        archive[f"temperature_{index}"],
        archive[f"precipitation_{index}"],
        archive[name] if name in archive.files else None,
    )


def _indexed_intervals(metadata, transform, crs, read_fields):
    if (
        metadata["version"] not in (1, 2)
        or metadata["transform"] != list(transform)[:6]
        or metadata["crs"] != str(crs)
    ):
        return []
    return [
        WeatherInterval(
            datetime.fromisoformat(entry["start"]),
            datetime.fromisoformat(entry["end"]),
            datetime.fromisoformat(entry["issue_time"]),
            entry["source"],
            None,
            None,
            datetime.fromisoformat(entry["available_time"])
            if entry.get("available_time")
            else None,
            load_fields=partial(read_fields, index),
        )
        for index, entry in enumerate(metadata["intervals"])
    ]


def save_forecast(region: str, content: bytes, acquired: datetime) -> None:
    name = (
        acquired.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ-")
        + hashlib.sha256(content).hexdigest()
        + ".npz"
    )
    if os.getenv("SNOW_MELT_PUBLISH_MODE", "local").lower() == "gcs":
        from google.api_core.exceptions import PreconditionFailed
        from google.cloud import storage

        bucket = os.environ["SNOW_MELT_GCS_DATA_BUCKET"]
        blob = storage.Client().bucket(bucket).blob(f"runs/{region}/weather-inputs/{name}")
        try:
            blob.upload_from_string(content, if_generation_match=0)
        except PreconditionFailed:
            pass
    else:
        directory = runs_dir(region) / "weather-inputs"
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / name
        if not path.exists():
            temporary = directory / (name + f".{os.getpid()}.tmp")
            temporary.write_bytes(content)
            temporary.replace(path)


def load_forecasts(
    region: str, transform: Affine, crs: CRS, start: datetime, end: datetime, *, lazy=False
) -> list[WeatherInterval]:
    # NDFD forecasts cannot reach more than seven days beyond their acquisition.
    first = (start.astimezone(UTC) - timedelta(days=7)).strftime("%Y%m%dT%H%M%SZ")
    last = end.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")

    def relevant(name):
        stamp = name.rsplit("/", 1)[-1][:16]
        return first <= stamp <= last and name.endswith(".npz")

    if os.getenv("SNOW_MELT_PUBLISH_MODE", "local").lower() == "gcs":
        from google.cloud import storage

        bucket = os.environ["SNOW_MELT_GCS_DATA_BUCKET"]
        objects = storage.Client().list_blobs(bucket, prefix=f"runs/{region}/weather-inputs/")
        # NPZ is a ZIP archive. Seek to the directory and metadata with range
        # reads, then fetch only the selected members of the original archive.
        sources = (
            partial(blob.open, "rb", chunk_size=256 * 1024)
            for blob in objects
            if relevant(blob.name)
        )
    else:
        directory = runs_dir(region) / "weather-inputs"
        sources = (
            partial(path.open, "rb")
            for path in sorted(directory.glob("*.npz"))
            if relevant(path.name)
        )

    @lru_cache(maxsize=8)
    def read_fields(open_source, index):
        with open_source() as stream, np.load(stream, allow_pickle=False) as archive:
            return _read_fields(archive, index)

    result = []
    for open_source in sources:
        with open_source() as stream, np.load(stream, allow_pickle=False) as archive:
            metadata = json.loads(str(archive["metadata"]))
        intervals = _indexed_intervals(metadata, transform, crs, partial(read_fields, open_source))
        result.extend(
            item if lazy else item.resolved()
            for item in intervals
            if item.start < end and item.end > start
        )
    return result
