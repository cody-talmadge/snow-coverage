import os
from pathlib import Path


def get_allowed_origins() -> list[str]:
    raw_origins = os.getenv(
        "API_ALLOWED_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173",
    )
    return [origin.strip() for origin in raw_origins.split(",") if origin.strip()]


def get_allowed_origin_regex() -> str:
    return os.getenv(
        "API_ALLOWED_ORIGIN_REGEX",
        r"^https?://(localhost|127\.0\.0\.1):\d+$",
    )


def get_data_root() -> Path:
    configured = os.getenv("API_DATA_ROOT")
    if configured:
        return Path(configured)
    return Path(__file__).resolve().parents[4] / "data"


def get_control_root() -> Path:
    configured = os.getenv("API_CONTROL_ROOT") or os.getenv("SNOW_MELT_CONTROL_ROOT")
    return Path(configured) if configured else get_data_root()
