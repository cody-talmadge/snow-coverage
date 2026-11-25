from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class StaticSource:
    id: str
    url: str
    license_attribution: str
    native_crs: str | None = None
    native_resolution: str | None = None
    source_timestamp: str | None = None


SOURCES: dict[str, StaticSource] = {
    "usgs_3dep_1_arcsec": StaticSource(
        id="usgs_3dep_1_arcsec",
        url="https://prd-tnm.s3.amazonaws.com/StagedProducts/Elevation/1/TIFF/current/n46w123/USGS_1_n46w123.tif",
        license_attribution="USGS 3DEP elevation products are public domain; credit U.S. Geological Survey.",
        native_crs="EPSG:4269",
        native_resolution="1 arc-second",
    ),
    "usgs_3dep_1_arcsec_n46w122": StaticSource(
        id="usgs_3dep_1_arcsec_n46w122",
        url="https://prd-tnm.s3.amazonaws.com/StagedProducts/Elevation/1/TIFF/current/n46w122/USGS_1_n46w122.tif",
        license_attribution="USGS 3DEP elevation products are public domain; credit U.S. Geological Survey.",
        native_crs="EPSG:4269",
        native_resolution="1 arc-second",
    ),
    "nlcd_tree_canopy_cover_conus": StaticSource(
        id="nlcd_tree_canopy_cover_conus",
        url="https://data.fs.usda.gov/geodata/rastergateway/treecanopycover/docs/v2023-5/nlcd_tcc_CONUS_2023_v2023-5_wgs84.zip",
        license_attribution="NLCD Tree Canopy Cover, Multi-Resolution Land Characteristics Consortium.",
        native_crs="EPSG:4326",
        native_resolution="30 m",
        source_timestamp="2023 TCC Product Suite v2023.5, released 2025",
    ),
    "geofabrik_oregon_osm": StaticSource(
        id="geofabrik_oregon_osm",
        url="https://download.geofabrik.de/north-america/us/oregon-latest.osm.pbf",
        license_attribution="OpenStreetMap contributors, ODbL 1.0; extract by Geofabrik.",
        native_crs="EPSG:4326",
        native_resolution="vector",
    ),
}
