from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from snow_melt_static.paths import control_root, project_root

DEFAULT_CONFIG_PATH = (
    project_root() / "apps" / "pipeline" / "model_configs" / "snow-heuristic-v0.json"
)
DEFAULT_FORECAST_CONFIG_PATH = (
    project_root() / "apps" / "pipeline" / "model_configs" / "snow-forecast-v0.json"
)


def load_model_config() -> dict[str, Any]:
    config_dir = control_root() / "admin" / "model-configs"
    latest_path = config_dir / "latest.json"
    requested_version = os.environ.get("SNOW_MELT_MODEL_CONFIG_VERSION")
    if requested_version == "default-1":
        return json.loads(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
    if requested_version:
        version = requested_version
    elif latest_path.exists():
        latest = json.loads(latest_path.read_text(encoding="utf-8"))
        version = latest.get("version")
    else:
        return json.loads(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
    if not isinstance(version, str) or not re.fullmatch(r"config-[0-9]{4,}", version):
        raise ValueError("Invalid latest model configuration version")
    path = config_dir / f"{version}.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    if config.get("version") != version or config.get("model_version") != "snow-heuristic-v0":
        raise ValueError("Model configuration metadata is invalid")
    return config


def load_forecast_config() -> dict[str, Any]:
    config_dir = control_root() / "admin" / "forecast-configs"
    requested_version = os.environ.get("SNOW_MELT_FORECAST_CONFIG_VERSION")
    latest_path = config_dir / "latest.json"
    if requested_version == "forecast-default-1":
        return json.loads(DEFAULT_FORECAST_CONFIG_PATH.read_text(encoding="utf-8"))
    if requested_version:
        version = requested_version
    elif latest_path.exists():
        version = json.loads(latest_path.read_text(encoding="utf-8")).get("version")
    else:
        return json.loads(DEFAULT_FORECAST_CONFIG_PATH.read_text(encoding="utf-8"))
    if not isinstance(version, str) or not re.fullmatch(r"forecast-config-[0-9]{4,}", version):
        raise ValueError("Invalid latest forecast configuration version")
    config = json.loads((config_dir / f"{version}.json").read_text(encoding="utf-8"))
    if config.get("version") != version or config.get("model_version") != "snow-forecast-v0":
        raise ValueError("Forecast configuration metadata is invalid")
    return config
