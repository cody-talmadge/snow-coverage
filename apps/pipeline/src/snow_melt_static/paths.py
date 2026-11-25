from __future__ import annotations

from pathlib import Path


def project_root() -> Path:
    return Path(__file__).resolve().parents[4]


def data_root() -> Path:
    return project_root() / "data"


def cache_dir() -> Path:
    return data_root() / "cache"


def raw_static_dir() -> Path:
    return data_root() / "raw" / "static"


def processed_static_dir(region_id: str) -> Path:
    return data_root() / "processed" / "static" / region_id


def runs_dir(region_id: str) -> Path:
    return data_root() / "runs" / region_id


def regions_dir() -> Path:
    return project_root() / "apps" / "pipeline" / "regions"
