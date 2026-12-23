import os
from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware

from snow_melt_api.admin import router as admin_router
from snow_melt_api.conditions import router as conditions_router
from snow_melt_api.config import get_allowed_origin_regex, get_allowed_origins, get_data_root
from snow_melt_api.debug_layers import (
    available_layers,
    inspect_point,
    tile_response,
    transport_preview,
)
from snow_melt_api.snow_layers import (
    forecast_inspect,
    forecast_tile_response,
    inspect_snow_point,
    latest_forecast_metadata,
    snow_tile_response,
)
from snow_melt_api.snow_layers import (
    latest_metadata as snow_latest_metadata,
)

app = FastAPI(title="Snow Melt API", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_allowed_origins(),
    allow_origin_regex=get_allowed_origin_regex(),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "OPTIONS"],
    allow_headers=["*"],
)

app.include_router(admin_router)
app.include_router(conditions_router)


@app.get("/health")
def health() -> dict[str, str]:
    return {
        "status": "ok",
        "service": "snow-melt-api",
        "timestamp": datetime.now(UTC).isoformat(),
    }


@app.get("/api/metadata/latest")
def latest_metadata() -> dict[str, Any]:
    return snow_latest_metadata(get_data_root())


@app.get("/api/forecast/latest")
def forecast_metadata() -> dict[str, Any]:
    return latest_forecast_metadata(get_data_root())


@app.get("/api/tiles/forecast/{frame}/{z}/{x}/{y}.png")
def forecast_tile(frame: int, z: int, x: int, y: int):
    return forecast_tile_response(get_data_root(), frame, z, x, y)


@app.get("/api/tiles/v7/forecast/{current_id}/{forecast_id}/{frame}/{z}/{x}/{y}.png")
def versioned_forecast_tile(current_id: str, forecast_id: str, frame: int, z: int, x: int, y: int):
    return forecast_tile_response(
        get_data_root(), frame, z, x, y, current_id=current_id, forecast_id=forecast_id
    )


@app.get("/api/tiles/v7/snow/{current_id}/{layer}/{z}/{x}/{y}.png")
def versioned_snow_tile(current_id: str, layer: str, z: int, x: int, y: int):
    return snow_tile_response(get_data_root(), z, x, y, layer, current_id=current_id)


@app.get("/api/forecast/inspect")
def forecast_point(
    frame: int,
    lat: float = Query(ge=-90, le=90),
    lon: float = Query(ge=-180, le=180),
) -> dict[str, Any]:
    return forecast_inspect(get_data_root(), frame, lat, lon)


@app.get("/api/debug/layers")
def debug_layers() -> dict[str, Any]:
    return {
        "region": os.getenv("SNOW_MELT_REGION", "mt_hood").strip() or "mt_hood",
        "layers": available_layers(get_data_root()),
    }


@app.get("/api/debug/tiles/{layer}/{z}/{x}/{y}.png")
def debug_tile(layer: str, z: int, x: int, y: int):
    return tile_response(get_data_root(), layer, z, x, y)


@app.get("/api/tiles/snow/{z}/{x}/{y}.png")
def snow_tile(
    z: int,
    x: int,
    y: int,
):
    return snow_tile_response(get_data_root(), z, x, y)


@app.get("/api/tiles/snow/{layer}/{z}/{x}/{y}.png")
def snow_layer_tile(
    layer: str,
    z: int,
    x: int,
    y: int,
):
    return snow_tile_response(get_data_root(), z, x, y, layer)


@app.get("/api/inspect")
def snow_inspect(
    lat: float,
    lon: float,
) -> dict[str, Any]:
    return inspect_snow_point(get_data_root(), lat, lon)


@app.get("/api/debug/inspect")
def debug_inspect(lat: float, lon: float) -> dict[str, Any]:
    return inspect_point(get_data_root(), lat, lon)


@app.get("/api/debug/transport-preview.geojson")
def debug_transport_preview():
    return transport_preview(get_data_root())
