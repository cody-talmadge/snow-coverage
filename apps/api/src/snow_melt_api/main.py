from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from snow_melt_api.config import get_allowed_origin_regex, get_allowed_origins, get_data_root
from snow_melt_api.debug_layers import (
    available_layers,
    inspect_point,
    tile_response,
    transport_preview,
)
from snow_melt_api.snow_layers import (
    DEFAULT_CANOPY_MELT_IN,
    DEFAULT_ELEVATION_ADJUST_IN,
    DEFAULT_SOLAR_MELT_IN,
    inspect_snow_point,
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
    allow_methods=["GET", "OPTIONS"],
    allow_headers=["*"],
)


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


@app.get("/api/debug/layers")
def debug_layers() -> dict[str, Any]:
    return {"region": "mt_hood", "layers": available_layers(get_data_root())}


@app.get("/api/debug/tiles/{layer}/{z}/{x}/{y}.png")
def debug_tile(layer: str, z: int, x: int, y: int):
    return tile_response(get_data_root(), layer, z, x, y)


@app.get("/api/tiles/snow/{z}/{x}/{y}.png")
def snow_tile(
    z: int,
    x: int,
    y: int,
    solarMeltIn: float = DEFAULT_SOLAR_MELT_IN,
    canopyMeltIn: float = DEFAULT_CANOPY_MELT_IN,
    elevationAdjustIn: float = DEFAULT_ELEVATION_ADJUST_IN,
):
    return snow_tile_response(
        get_data_root(),
        z,
        x,
        y,
        solar_melt_in=solarMeltIn,
        canopy_melt_in=canopyMeltIn,
        elevation_adjust_in=elevationAdjustIn,
    )


@app.get("/api/tiles/snow/{layer}/{z}/{x}/{y}.png")
def snow_layer_tile(
    layer: str,
    z: int,
    x: int,
    y: int,
    solarMeltIn: float = DEFAULT_SOLAR_MELT_IN,
    canopyMeltIn: float = DEFAULT_CANOPY_MELT_IN,
    elevationAdjustIn: float = DEFAULT_ELEVATION_ADJUST_IN,
):
    return snow_tile_response(
        get_data_root(),
        z,
        x,
        y,
        layer,
        solar_melt_in=solarMeltIn,
        canopy_melt_in=canopyMeltIn,
        elevation_adjust_in=elevationAdjustIn,
    )


@app.get("/api/inspect")
def snow_inspect(
    lat: float,
    lon: float,
    solarMeltIn: float = DEFAULT_SOLAR_MELT_IN,
    canopyMeltIn: float = DEFAULT_CANOPY_MELT_IN,
    elevationAdjustIn: float = DEFAULT_ELEVATION_ADJUST_IN,
) -> dict[str, Any]:
    return inspect_snow_point(
        get_data_root(),
        lat,
        lon,
        solar_melt_in=solarMeltIn,
        canopy_melt_in=canopyMeltIn,
        elevation_adjust_in=elevationAdjustIn,
    )


@app.get("/api/debug/inspect")
def debug_inspect(lat: float, lon: float) -> dict[str, Any]:
    return inspect_point(get_data_root(), lat, lon)


@app.get("/api/debug/transport-preview.geojson")
def debug_transport_preview():
    return transport_preview(get_data_root())
