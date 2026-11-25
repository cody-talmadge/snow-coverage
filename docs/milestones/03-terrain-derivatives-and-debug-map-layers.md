# Milestone 3: Terrain Derivatives And Debug Map Layers

Milestone 3 derives static terrain features from the Mt. Hood DEM and canopy rasters, validates that every terrain raster remains on the shared `30 m` model grid, and exposes the results through local debug API endpoints and MapLibre layers.

This milestone is still pre-modeling infrastructure. It does not generate snow probability, confidence, SNOTEL integration, MODIS integration, or trail snow summaries.

## Pipeline

The static pipeline now exposes:

```bash
snow-melt-static derive-terrain --region mt_hood
```

The root workspace command is:

```bash
pnpm data:terrain
```

The command reads:

- `data/processed/static/mt_hood/dem_30m.tif`
- `data/processed/static/mt_hood/canopy_30m.tif`

`dem_30m.tif` is clipped from the Milestone 2 DEM mosaic, which combines the USGS 3DEP 1 arc-second `n46w123` and `n46w122` tiles so the raster covers both the western pilot extent and Mt. Hood itself.

It writes terrain outputs to `data/processed/static/mt_hood/`:

- `elevation_30m.tif`
- `slope_degrees_30m.tif`
- `aspect_degrees_30m.tif`
- `northness_30m.tif`
- `southness_30m.tif`
- `solar_exposure_30m.tif`
- `terrain_manifest.json`

## Derivative Conventions

- All terrain outputs use the DEM CRS, transform, bounds, width, height, and resolution.
- Float rasters use nodata `-9999.0`.
- Canopy retains nodata `255`.
- Slope and aspect use a Horn-style `3x3` neighborhood over the `30 m` DEM.
- The outer one-cell border is derivative nodata.
- Any derivative window touching DEM nodata is derivative nodata.
- Aspect is degrees clockwise from north in `0..360`.
- Flat or undefined aspect is nodata.
- `northness = cos(aspect_radians)`.
- `southness = -northness`.
- `solar_exposure = clip(((1 - northness) / 2) * sin(slope_radians), 0, 1)`.

The solar exposure layer is an MVP terrain proxy for local inspection. It is not a physical radiation model.

## Validation

`snow-melt-static validate --region mt_hood` now validates both Milestone 2 static outputs and Milestone 3 terrain outputs.

Validation checks:

- Required static, terrain, transport, and manifest files exist.
- DEM, canopy, and terrain rasters share the model grid where expected.
- DEM and terrain nodata is `-9999.0`.
- Canopy nodata is `255`.
- Canopy values are within `0..100`.
- Terrain value ranges are plausible:
  - elevation: `-500..5000`
  - slope: `0..90`
  - aspect: `0..360`
  - northness: `-1..1`
  - southness: `-1..1`
  - solar exposure: `0..1`
- `static_manifest.json` and `terrain_manifest.json` are readable.

The intended local workflow is:

```bash
pnpm data:static && pnpm data:terrain && pnpm data:validate
```

## API

The FastAPI app now supports `API_DATA_ROOT`, defaulting to this repository's `data/` directory.

Local debug endpoints:

- `GET /api/debug/layers`
- `GET /api/debug/tiles/{layer}/{z}/{x}/{y}.png`
- `GET /api/debug/inspect?lat=...&lon=...`
- `GET /api/debug/transport-preview.geojson`

Available raster debug layer ids:

- `elevation`
- `slope`
- `aspect`
- `northness`
- `southness`
- `solar`
- `canopy`

`/api/debug/layers` returns only layers whose source files exist locally. Each layer includes a display name, units, value range, color ramp id, and tile URL template.

`/api/debug/tiles/{layer}/{z}/{x}/{y}.png` renders local PNG raster tiles from the processed GeoTIFFs. Unknown layers or missing files return `404`.

`/api/debug/inspect` samples available rasters at a clicked latitude/longitude and returns layer values plus source raster cell coordinates. Points outside available raster bounds return `404`.

`/api/debug/transport-preview.geojson` serves the clipped transport preview so local roads and trails can render above the selected debug raster.

## Frontend

The MapLibre app now includes a compact `Debug layers` control.

Behavior:

- Defaults to `elevation` when available.
- Shows one debug raster layer at a time.
- Allows switching between terrain and canopy debug layers.
- Adds the transport preview line layer above the raster layer.
- Updates the legend when the selected raster changes.
- Calls `/api/debug/inspect` on map click.
- Displays clicked-cell terrain and canopy values in the legend panel.

The status panel still reads `/api/metadata/latest`. Because no snow model runs exist yet, it can continue to show pending or no-model-run copy while terrain debug layers are available.

## Test Coverage

Pipeline tests cover:

- Synthetic plane slope/aspect.
- North-facing and south-facing northness/southness signs.
- Solar proxy range and relative south-facing exposure.
- Nodata windows and raster edges.
- Shared DEM grid signatures for derived outputs.

API tests cover:

- Debug layer metadata discovery.
- `404` behavior for unknown tile layers.
- Transport preview GeoJSON response.
- Existing health and metadata endpoints.

Frontend tests cover:

- Debug layer control rendering.
- Debug raster source/layer creation.
- Transport preview source/layer creation.
- Existing map shell and metadata request behavior.

## Manual Acceptance

Run:

```bash
pnpm data:terrain
pnpm data:validate
pnpm dev
```

Open `http://localhost:5173/` and confirm:

- Elevation, slope, aspect, canopy, northness, southness, and solar exposure are selectable when local files exist.
- Roads and trails render above the raster layer.
- Clicking the map returns plausible terrain/canopy values for Mt. Hood and lower approach corridors.
