from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from snow_melt_static.regions import RegionConfig


class ManifestSource(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str
    source_url: str
    retrieval_timestamp: str
    source_timestamp: str | None
    checksum_sha256: str
    license_attribution: str
    native_crs: str | None
    native_resolution: str | None
    clipped_output_path: str


class StaticManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    region_id: str
    pilot_bounds: tuple[float, float, float, float]
    pilot_bounds_crs: str
    model_crs: str
    grid_resolution_m: int
    generated_timestamp: str
    sources: list[ManifestSource]


def utc_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def checksum_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_manifest(path: Path, manifest: StaticManifest) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(manifest.model_dump_json(indent=2) + "\n", encoding="utf-8")


def read_manifest(path: Path) -> StaticManifest:
    return StaticManifest.model_validate(json.loads(path.read_text(encoding="utf-8")))


def base_manifest(region: RegionConfig, sources: list[ManifestSource]) -> StaticManifest:
    return StaticManifest(
        region_id=region.id,
        pilot_bounds=region.bounds,
        pilot_bounds_crs=region.bounds_crs,
        model_crs=region.model_crs,
        grid_resolution_m=region.grid_resolution_m,
        generated_timestamp=utc_now(),
        sources=sources,
    )
