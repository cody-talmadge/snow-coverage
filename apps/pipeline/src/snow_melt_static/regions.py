from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field
from pyproj import Transformer

from snow_melt_static.paths import regions_dir


class StaticSources(BaseModel):
    dem: str
    canopy: str
    transport: str
    boundaries: str | None = None


class RegionConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    name: str
    bounds: tuple[float, float, float, float] = Field(
        description="Bounding box as min longitude, min latitude, max longitude, max latitude."
    )
    bounds_crs: str = "EPSG:4326"
    model_crs: str
    grid_resolution_m: int
    sources: StaticSources
    state_codes: tuple[str, ...] = ()

    @property
    def processed_slug(self) -> str:
        return self.id

    def model_bounds(self) -> tuple[float, float, float, float]:
        minx, miny, maxx, maxy = self.bounds
        transformer = Transformer.from_crs(self.bounds_crs, self.model_crs, always_xy=True)
        xs: list[float] = []
        ys: list[float] = []
        for x, y in ((minx, miny), (minx, maxy), (maxx, miny), (maxx, maxy)):
            tx, ty = transformer.transform(x, y)
            xs.append(tx)
            ys.append(ty)
        return min(xs), min(ys), max(xs), max(ys)


def load_region(region_id: str, config_dir: Path | None = None) -> RegionConfig:
    path = (config_dir or regions_dir()) / f"{region_id}.json"
    with path.open("r", encoding="utf-8") as handle:
        return RegionConfig.model_validate(json.load(handle))
