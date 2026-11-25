# Milestone 2: Static Pilot Data Ingestion

Milestone 2 adds the first geospatial pipeline layer for the Mt. Hood snow coverage MVP. The pipeline is intentionally separate from the FastAPI app so source download, clipping, reprojection, and manifest generation can run as local batch work.

## Region

- Region id: `mt_hood`
- Bounds: `[-122.45, 45.18, -121.25, 45.82]`
- Bounds CRS: `EPSG:4326`
- Model CRS: `EPSG:32610`
- Grid resolution: `30 m`

The typed region config lives at `apps/pipeline/regions/mt_hood.json`.

## Storage

The pipeline writes only to the local ignored data workspace:

- `data/cache/`: downloaded source archives or files.
- `data/raw/static/`: reserved for unpacked source data.
- `data/processed/static/mt_hood/`: clipped static outputs.
- `data/runs/`: reserved for later model runs.

## Sources

- USGS 3DEP 1 arc-second DEM for elevation. The Mt. Hood pilot bounds span two 1-degree tiles, so ingestion mosaics `n46w123` and `n46w122` before clipping to the model grid.
- NLCD Tree Canopy Cover CONUS annual release for canopy percentage, currently available through 2023.
- Geofabrik Oregon OpenStreetMap extract for paths, tracks, service roads, unclassified roads, and named roads.

The ingestion command downloads cacheable source URLs into `data/cache`, including the 2023 NLCD Tree Canopy Cover CONUS zip from the Forest Service raster gateway. It extracts the canopy GeoTIFF into `data/raw/static`. `SNOW_MELT_DEM_PATH`, `SNOW_MELT_CANOPY_PATH`, and `SNOW_MELT_TRANSPORT_PATH` remain available as environment overrides for predownloaded files. The NLCD canopy zip is large, roughly 3.5 GB.

## Outputs

`snow-melt-static ingest --region mt_hood` writes:

- `dem_30m.tif`
- `canopy_30m.tif`
- `transport.gpkg`
- `transport_preview.geojson`
- `static_manifest.json`

The manifest records source ids, URLs, retrieval timestamps, source timestamps when known, SHA-256 checksums, attribution, native CRS/resolution, clipped output paths, pilot bounds, model CRS, and grid resolution.

## Validation

`snow-melt-static validate --region mt_hood` checks that processed outputs exist, DEM and canopy rasters share CRS, transform, dimensions, bounds, and nodata policy, canopy values are within `0..100`, and the manifest conforms to the schema.

## Test Coverage

The pipeline tests cover region config parsing, bounds reprojection, manifest schema and checksum recording, raster clipping/reprojection on synthetic fixtures, transport filtering, and GeoPackage/GeoJSON preview creation.
