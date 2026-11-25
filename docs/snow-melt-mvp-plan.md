# Mt. Hood Snow Coverage MVP Plan

## Summary

Build a greenfield web app that estimates current localized snow coverage around Mt. Hood by combining coarse public snow products with terrain, canopy, and recent observations.

The MVP focuses on backcountry usefulness: how likely a trail, road, or map cell is snow-covered right now. It does not attempt to provide avalanche guidance, road safety guidance, 3-7 day forecasting, or seasonal melt-out prediction in the first version.

The first implementation should be transparent and inspectable. Use a physics-informed heuristic first, then create validation outputs that can support a future machine-learning model once enough labeled history exists.

## Product Goals

- Show current estimated snow coverage across the Mt. Hood / northern Oregon pilot area.
- Localize coarse public snow products using slope, aspect, elevation, solar exposure, and tree canopy.
- Summarize estimated snow coverage along trails and roads.
- Make uncertainty visible so users can distinguish high-confidence snow/no-snow from low-confidence estimates.
- Provide enough source metadata that users can see when the model was run and which public inputs were used.

## Non-Goals For MVP

- Avalanche forecasting or safety recommendations.
- Road closure prediction or emergency access guidance.
- 3-7 day snow forecasts.
- Seasonal melt-out date prediction.
- Full Western US coverage.
- ML-first modeling.
- Production-grade mobile native apps.

## Pilot Region

Use Mt. Hood / northern Oregon as the first region. The pilot bounds should include:

- Government Camp and Timberline access.
- Hood River side access zones.
- North and east side trail/road approaches.
- Sandy/Boring approach corridors where snowline transitions matter.
- Common recreation trails and forest roads near the mountain.

Finalize the exact bounding box during Milestone 2 after confirming data volume and available trail/road coverage.

## Recommended Architecture

### Frontend

- TypeScript.
- React.
- MapLibre GL.
- Vite.
- Tailwind or CSS modules, selected when the repo is scaffolded.

### Backend/API

- Prefer FastAPI for the MVP because it fits naturally with the Python geospatial pipeline.
- Keep the API thin: serve metadata, point inspection, trail/road summaries, station metadata, and tile references.
- Avoid making the API responsible for heavy raster computation at request time.

### Processing Pipeline

- Python.
- Core libraries: `rasterio`, `rioxarray`, `xarray`, `geopandas`, `pyproj`, `shapely`, `numpy`, `scipy`.
- Pipeline outputs should be deterministic and versioned by run timestamp and model config version.
- Development should support cached local inputs to avoid repeatedly downloading large public datasets.

### Storage

- Start with local filesystem storage.
- Use paths that can later map cleanly to object storage.
- Store derived rasters as Cloud Optimized GeoTIFFs where practical.
- Store web-facing tiles as pre-rendered raster tiles, MBTiles, or PMTiles depending on frontend delivery needs.
- Use PostGIS only if server-side trail/road segment querying becomes materially simpler than flat files.

## Data Sources

### Snow Baseline

- NOAA NOHRSC National Snow Analyses.
- Use gridded snow depth and/or SWE as the coarse baseline.
- Preserve source timestamp, product identifier, native resolution, and nodata masks.

### Satellite Observation And Validation

- NASA MODIS snow products.
- Add VIIRS later if useful.
- Treat cloud-free snow/no-snow observations as strong evidence for validation and recent correction.
- Mask clouds aggressively and avoid over-trusting satellite observations under dense canopy or in steep terrain.

### Station Validation

- NRCS SNOTEL stations near Mt. Hood.
- Use station trends for validation and plausibility checks, not as direct high-resolution ground truth.
- Preserve station elevation and distance to modeled cells.

### Terrain

- USGS 3DEP DEM.
- Derive elevation, slope, aspect, northness/southness, eastness/westness, hillshade proxy, and potential solar exposure.

### Canopy

- NLCD Tree Canopy Cover.
- Use percent tree canopy cover as a static feature.
- Treat canopy carefully because it can both reduce accumulation under trees and reduce direct solar melt.

### Trails, Roads, And Basemap

- Use OpenStreetMap-derived trail and road geometries from a compliant source such as Geofabrik extracts, Overpass, or another OSM-compatible provider.
- Do not depend on public `tile.openstreetmap.org` for production traffic.
- Ensure OSM attribution is visible anywhere OSM-derived data or tiles are displayed.

## Data Pipeline

1. Define pilot bounds.
2. Download or load cached source datasets.
3. Normalize rasters to a shared CRS and grid.
4. Generate terrain derivatives from DEM.
5. Resample canopy to the model grid.
6. Ingest coarse snow baseline.
7. Ingest recent satellite observations where available.
8. Ingest SNOTEL station data for validation.
9. Run the localized snow model.
10. Generate confidence raster.
11. Segment trails/roads and summarize snow probability per segment.
12. Export web-ready tiles and API metadata.
13. Produce validation report.

## Model Design

Use a physics-informed heuristic for MVP.

The model should start from the coarse public snow estimate and apply local adjustments:

- Higher elevation increases snow persistence.
- North-facing aspects increase snow persistence.
- South-facing and high-solar-exposure slopes decrease snow persistence.
- Dense canopy modifies both accumulation and melt; keep the first implementation conservative.
- Recent cloud-free satellite snow/no-snow observations strongly influence the estimate.
- Nearby SNOTEL persistence should prevent implausibly fast modeled melt-out at similar high elevations.

The model should output:

- Snow probability raster.
- Default binary snow/no-snow mask.
- Confidence raster.
- Model metadata.
- Trail/road segment snow summaries.

Model coefficients should live in a versioned config file so tuning does not require code changes.

## Confidence Design

Confidence should decrease when:

- Source snow data is stale.
- Satellite data is cloudy or missing.
- Public snow baseline and satellite observation disagree.
- Terrain is steep or highly variable within the cell.
- Canopy is dense enough to obscure satellite observations.
- The cell is far from relevant validation stations.

Confidence should increase when:

- Recent public snow data, satellite observations, and station trends agree.
- Terrain is simple and source rasters align cleanly.
- The cell is near observed cloud-free snow/no-snow evidence.

## API Shape

Initial endpoints:

- `GET /api/metadata/latest`
- `GET /api/tiles/snow/{z}/{x}/{y}.png`
- `GET /api/tiles/confidence/{z}/{x}/{y}.png`
- `GET /api/inspect?lat=...&lon=...`
- `GET /api/segments?bbox=...`
- `GET /api/stations`

Point inspection should return:

- Snow probability.
- Confidence.
- Binary snow/no-snow classification.
- Elevation.
- Slope.
- Aspect.
- Canopy cover.
- Source timestamps.
- Model version.
- Short explanation of the main model drivers for that point.

Segment summaries should return:

- Segment ID.
- Geometry.
- Road/trail name when available.
- Estimated snow-covered percent.
- Mean snow probability.
- Mean confidence.
- Elevation range.
- Last model run timestamp.

## Frontend Behavior

- Default map opens to Mt. Hood.
- Snow probability overlay is enabled by default.
- Trails and roads are visible above the snow layer.
- Trail/road segments are colored by estimated percent snow-covered.
- A layer control toggles snow probability, confidence, trails/roads, SNOTEL stations, and debug terrain/aspect layers.
- Clicking a map cell opens point inspection.
- Clicking a trail/road segment opens segment inspection.
- The UI displays model run timestamp and data freshness.
- The UI clearly states that outputs are estimates and not safety-critical guidance.

## Validation Strategy

- Backtest on historical cloud-free satellite observation days.
- Compare localized model against the coarse baseline near snowline and melt-margin zones.
- Track false snow and false bare-ground separately.
- Compare station-adjacent modeled trends to SNOTEL trends.
- Manually inspect known Mt. Hood areas:
  - Timberline / Government Camp.
  - North-side forest roads.
  - Lower-elevation Sandy-side trails.
  - Exposed south-facing slopes.
  - Shaded north-facing drainages.

The MVP should be considered successful only if it improves on the coarse baseline around melt margins and communicates uncertainty clearly.

## Milestones

### Milestone 1: Repo Scaffold And Map Shell

Goal: establish the project structure and load a basic Mt. Hood map.

Detailed plan: [Milestone 1: Repo Scaffold And Map Shell](milestones/01-repo-scaffold-and-map-shell.md)

Expected deliverables:

- Repository scaffold.
- Frontend app shell.
- Backend/API scaffold.
- Basic MapLibre map centered on Mt. Hood.
- Visible map attribution.
- Initial documentation structure.
- Developer commands for running the app locally.

Key decisions:

- Monorepo structure.
- Package manager.
- Frontend styling approach.
- API framework.
- Local development command layout.

Validation:

- App starts locally.
- Map loads on desktop and mobile viewport sizes.
- Attribution is visible.
- Basic tests or smoke checks run.

### Milestone 2: Static Pilot Data Ingestion

Goal: ingest the static data needed for localization and trail/road display.

Expected deliverables:

- Pilot bounds definition.
- DEM acquisition path.
- Canopy acquisition path.
- OSM trail/road extract path.
- Local cache layout.
- Data manifest format.
- Clipped pilot datasets.

Key decisions:

- Exact Mt. Hood bounding box.
- Model CRS.
- Model grid resolution.
- Static source refresh policy.
- Whether trails/roads live in flat files or PostGIS.

Validation:

- Static datasets clip to the same pilot bounds.
- Source metadata is recorded.
- Trail/road geometries render or can be inspected.

### Milestone 3: Terrain Derivatives And Debug Layers

Goal: generate terrain features and expose them for inspection.

Expected deliverables:

- Elevation raster.
- Slope raster.
- Aspect raster.
- Northness/southness and solar exposure proxy.
- Canopy raster aligned to the model grid.
- Debug tiles or local inspection outputs.

Key decisions:

- Nodata behavior at raster edges.
- Slope/aspect algorithm.
- Solar exposure approximation for MVP.
- Raster alignment conventions.

Validation:

- Terrain derivatives match expected values on fixture data.
- Rasters share CRS, transform, resolution, bounds, and nodata handling.
- Debug layers visually match known Mt. Hood terrain.

### Milestone 4: Snow Baseline And First Model Run

Goal: ingest coarse snow data and produce the first localized snow probability raster.

Expected deliverables:

- Snow baseline ingestion.
- Model config file.
- First heuristic snow probability model.
- Binary snow/no-snow threshold.
- Run metadata.
- Snow probability output raster.

Key decisions:

- Which NOHRSC/SNODAS product is primary.
- How to convert snow depth/SWE into baseline probability.
- Initial coefficient values.
- Default snow/no-snow threshold.

Validation:

- Pipeline produces a complete model run.
- Output values are bounded from 0 to 1.
- Snow distribution is plausible for elevation and aspect.
- Metadata records source timestamps and model version.

### Milestone 5: Trail/Road Segment Summaries And Map Styling

Goal: make the model useful for trails and roads.

Expected deliverables:

- Trail/road segmentation.
- Segment-level snow probability summaries.
- Segment tile or API response.
- Frontend trail/road styling by snow-covered percent.
- Segment click inspection panel.

Key decisions:

- Segment length.
- Summary statistic definitions.
- Minimum confidence display threshold.
- Whether to display separate road and trail styling.

Validation:

- Segment summaries match raster values on test fixtures.
- Long routes are split into usable segments.
- Frontend remains responsive in the pilot area.

### Milestone 6: Observations And Validation Pipeline

Goal: add satellite and station evidence for model validation and calibration.

Expected deliverables:

- MODIS snow observation ingestion.
- Cloud mask handling.
- SNOTEL station ingestion.
- Backtest runner.
- Validation metrics report.
- Baseline-vs-localized model comparison.

Key decisions:

- Historical validation window.
- Metrics for false snow and false bare-ground.
- Station matching rules.
- How recent observations influence current estimates.

Validation:

- Backtest can run for selected historical dates.
- Report shows performance against satellite observations.
- Localized model is compared against coarse baseline.

### Milestone 7: Confidence, Inspection UX, And MVP Acceptance

Goal: make the app interpretable enough for a useful MVP.

Expected deliverables:

- Confidence scoring.
- Confidence map layer.
- Point inspection endpoint.
- Point inspection UI.
- Source timestamp UI.
- MVP acceptance report.

Key decisions:

- Confidence score formula.
- Explanation text format.
- Data staleness warning thresholds.
- Final acceptance thresholds.

Validation:

- Users can inspect why a point is predicted snow-covered or bare.
- Confidence decreases in known weak-data conditions.
- MVP acceptance report confirms whether the model beats the coarse baseline near melt margins.

## Testing Plan

- Unit tests for terrain feature generation.
- Unit tests for raster alignment and nodata handling.
- Unit tests for model probability bounds.
- API tests for metadata, tiles, inspect, segments, and stations.
- Frontend tests for map load, layer toggles, attribution, point inspection, and segment inspection.
- Pipeline integration test on a tiny clipped fixture area.
- Validation report generation test.

## Acceptance Criteria

- App loads a Mt. Hood map with snow probability overlay.
- Trail and road segments show estimated snow-covered percent.
- User can inspect a point and understand the primary model drivers.
- Latest model run metadata is visible.
- Pipeline can regenerate MVP outputs from public sources or cached fixtures.
- Validation report compares localized model against the coarse baseline.
- OSM attribution and usage are compliant.

## Assumptions

- MVP region is Mt. Hood / northern Oregon.
- MVP predicts current snow coverage only.
- Initial model is physics-informed and inspectable.
- Development can use cached public datasets.
- Production basemap will use a compliant provider or self-hosted tiles.
- Forecasting and seasonal melt-out are future phases.

## References

- NOAA NOHRSC National Snow Analyses: https://www.nohrsc.noaa.gov/
- NSIDC SNODAS overview: https://nsidc.org/data/g02158
- NASA MODIS snow products: https://modis-snow-ice.gsfc.nasa.gov/
- NRCS SNOTEL data: https://www.nrcs.usda.gov/resources/data-and-reports/snow-and-water-interactive-map
- USGS 3DEP: https://www.usgs.gov/3d-elevation-program
- NLCD Tree Canopy Cover: https://www.mrlc.gov/data/type/nlcd-tree-canopy-cover
- OSM tile policy: https://operations.osmfoundation.org/policies/tiles/
