from __future__ import annotations

import subprocess
from pathlib import Path

import fiona
from fiona.crs import CRS
from pyproj import Transformer
from shapely.geometry import mapping, shape
from shapely.ops import transform as transform_geometry
from shapely.prepared import prep

from snow_melt_static.paths import raw_static_dir
from snow_melt_static.regions import RegionConfig

KEEP_HIGHWAYS = {"path", "track", "service", "unclassified"}
KEEP_NAMED_ROAD_TYPES = {
    "primary",
    "secondary",
    "tertiary",
    "residential",
    "living_street",
    "road",
}


def should_keep_transport(properties: dict[str, object]) -> bool:
    highway = properties.get("highway")
    if highway in KEEP_HIGHWAYS:
        return True
    return bool(highway in KEEP_NAMED_ROAD_TYPES and properties.get("name"))


def _region_polygon(region: RegionConfig):
    minx, miny, maxx, maxy = region.bounds
    from shapely.geometry import box

    return box(minx, miny, maxx, maxy)


def clip_transport(
    source_path: Path,
    output_path: Path,
    preview_path: Path,
    region: RegionConfig,
    *,
    preview_limit: int = 200,
    mask_geometry=None,
) -> tuple[Path, Path, int]:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if output_path.exists():
        output_path.unlink()
    region_polygon = mask_geometry if mask_geometry is not None else _region_polygon(region)
    prepared_region = prep(region_polygon)
    preview_features: list[dict[str, object]] = []
    kept = 0
    source_path, source_layer = _readable_transport_source(source_path, region)

    with fiona.open(source_path, layer=source_layer) as source:
        src_crs = source.crs_wkt or source.crs
        transformer = Transformer.from_crs(src_crs, region.bounds_crs, always_xy=True)
        schema = {
            "geometry": "Unknown",
            "properties": {
                "highway": "str",
                "name": "str",
                "surface": "str",
                "tracktype": "str",
            },
        }
        with fiona.open(
            output_path,
            "w",
            driver="GPKG",
            layer="transport",
            crs=CRS.from_string(region.bounds_crs),
            schema=schema,
        ) as dest:
            pending: list[dict[str, object]] = []
            for feature in source:
                props = dict(feature["properties"])
                if not should_keep_transport(props):
                    continue
                geom = shape(feature["geometry"])
                geom = transform_geometry(transformer.transform, geom)
                clipped = geom if prepared_region.contains(geom) else geom.intersection(region_polygon)
                if clipped.is_empty:
                    continue
                clean_props = {
                    "highway": props.get("highway"),
                    "name": props.get("name"),
                    "surface": props.get("surface"),
                    "tracktype": props.get("tracktype"),
                }
                out_feature = {"geometry": mapping(clipped), "properties": clean_props}
                pending.append(out_feature)
                kept += 1
                if len(pending) >= 2000:
                    dest.writerecords(pending)
                    pending.clear()
                if len(preview_features) < preview_limit:
                    preview_features.append(
                        {
                            "type": "Feature",
                            "geometry": mapping(clipped),
                            "properties": clean_props,
                        }
                    )
            if pending:
                dest.writerecords(pending)

    preview_path.write_text(
        __import__("json").dumps(
            {"type": "FeatureCollection", "features": preview_features}, indent=2
        )
        + "\n",
        encoding="utf-8",
    )
    return output_path, preview_path, kept


def _readable_transport_source(source_path: Path, region: RegionConfig) -> tuple[Path, str | None]:
    if source_path.suffix.lower() not in {".pbf", ".osm"}:
        return source_path, None

    target = raw_static_dir() / source_path.stem / f"{source_path.stem}_lines.gpkg"
    if target.exists() and target.stat().st_mtime >= source_path.stat().st_mtime:
        return target, "lines"

    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.unlink()
    minx, miny, maxx, maxy = region.bounds
    subprocess.run(
        [
            "ogr2ogr",
            "-f",
            "GPKG",
            str(target),
            str(source_path),
            "lines",
            "-spat",
            str(minx),
            str(miny),
            str(maxx),
            str(maxy),
        ],
        check=True,
    )
    return target, "lines"
