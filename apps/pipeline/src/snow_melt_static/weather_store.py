"""Durable immutable copies of forecasts, including bootstrap acquisitions."""

from __future__ import annotations

import hashlib
import io
import json
import os
from datetime import UTC, datetime, timedelta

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
                archive[f"temperature_{index}"].copy(),
                archive[f"precipitation_{index}"].copy(),
                datetime.fromisoformat(entry["available_time"])
                if entry.get("available_time")
                else None,
                archive[f"reference_elevation_{index}"].copy()
                if f"reference_elevation_{index}" in archive.files
                else None,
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
    region: str, transform: Affine, crs: CRS, start: datetime, end: datetime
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
        contents = (blob.download_as_bytes() for blob in objects if relevant(blob.name))
    else:
        directory = runs_dir(region) / "weather-inputs"
        contents = (path.read_bytes() for path in directory.glob("*.npz") if relevant(path.name))
    result = []
    for content in contents:
        result.extend(
            item
            for item in decode_forecast(content, transform, crs)
            if item.start < end and item.end > start
        )
    return result
