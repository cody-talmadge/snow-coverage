from __future__ import annotations

import os
from pathlib import Path


def project_root() -> Path:
    return Path(__file__).resolve().parents[4]


def data_root() -> Path:
    configured = os.environ.get("API_DATA_ROOT")
    return Path(configured) if configured else project_root() / "data"


def control_root() -> Path:
    configured = os.environ.get("SNOW_MELT_CONTROL_ROOT") or os.environ.get("API_CONTROL_ROOT")
    return Path(configured) if configured else data_root()


def cache_dir() -> Path:
    return data_root() / "cache"


def raw_static_dir() -> Path:
    return data_root() / "raw" / "static"


def processed_static_dir(region_id: str) -> Path:
    configured = os.environ.get("SNOW_MELT_STATIC_ROOT")
    if configured:
        return Path(configured) / region_id
    return data_root() / "processed" / "static" / region_id


def runs_dir(region_id: str) -> Path:
    return data_root() / "runs" / region_id


def regions_dir() -> Path:
    return project_root() / "apps" / "pipeline" / "regions"
