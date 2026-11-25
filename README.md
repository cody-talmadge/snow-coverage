# Mt. Hood Snow Coverage

Greenfield MVP for estimating localized snow coverage around Mt. Hood. Milestone 1 establishes the app skeleton only: no real snow, terrain, canopy, trail, or raster processing is implemented yet.

## Prerequisites

- Node.js 22 or newer
- pnpm 9
- Python 3.12
- GDAL-compatible geospatial Python wheels for Rasterio/Fiona. On macOS, install GDAL first if wheels are not available for your Python version.

## Local Setup

```bash
pnpm install
python -m venv apps/api/.venv
apps/api/.venv/bin/python -m pip install -e "apps/api[dev]"
python -m venv apps/pipeline/.venv
apps/pipeline/.venv/bin/python -m pip install -e "apps/pipeline[dev]"
cp .env.example .env
pnpm dev
```

The web app runs at `http://localhost:5173` and the API runs at `http://127.0.0.1:8000`.

## Configuration

- `VITE_API_BASE_URL`: API base URL for the frontend. Defaults to `http://127.0.0.1:8000`.
- `VITE_MAP_STYLE_URL`: optional MapLibre style URL. If absent, the frontend uses an OpenStreetMap raster tile style intended only for local development. Do not use the public OSM tile fallback for production traffic; configure a compliant provider or self-hosted tiles before deploying.
- `API_ALLOWED_ORIGINS`: comma-separated CORS origins for the FastAPI app.
- `API_DATA_ROOT`: local data directory for debug rasters. Defaults to this repo's `data/`.

## Developer Commands

```bash
pnpm dev        # run web and API together
pnpm dev:web    # run Vite only
pnpm dev:api    # run FastAPI only
pnpm data:static    # ingest static Mt. Hood pilot data
pnpm data:terrain   # derive terrain debug rasters from DEM/canopy inputs
pnpm data:validate  # validate processed static and terrain outputs
pnpm test:pipeline  # run static pipeline tests
pnpm test       # run frontend and backend tests
pnpm lint       # run frontend eslint and backend ruff
pnpm format     # format frontend/docs and backend Python
```

## Static Data Pipeline

The static pipeline lives in `apps/pipeline` and exposes:

```bash
snow-melt-static ingest --region mt_hood
snow-melt-static derive-terrain --region mt_hood
snow-melt-static validate --region mt_hood
snow-melt-static manifest --region mt_hood
```

The Mt. Hood pilot region is configured with bounds `[-122.45, 45.18, -121.25, 45.82]` in `EPSG:4326`, model CRS `EPSG:32610`, and a `30 m` model grid. The pipeline uses local filesystem storage only: `data/cache`, `data/raw/static`, and `data/processed/static/mt_hood`.

For real ingestion, the pipeline downloads the USGS 3DEP tile, the 2023 NLCD Tree Canopy Cover CONUS zip, and the Geofabrik Oregon extract to `data/cache`. It extracts the canopy GeoTIFF under `data/raw/static`. You can optionally set `SNOW_MELT_DEM_PATH`, `SNOW_MELT_CANOPY_PATH`, or `SNOW_MELT_TRANSPORT_PATH` to use predownloaded files instead. The NLCD canopy zip is large, roughly 3.5 GB.

The local terrain workflow is:

```bash
pnpm data:static && pnpm data:terrain && pnpm data:validate
```

Terrain derivation writes elevation, slope, aspect, northness, southness, and solar exposure GeoTIFFs on the same `30 m` model grid as `dem_30m.tif`. The web app exposes these as terrain debug layers only; they are not snow estimates.

## Project Layout

- `apps/web`: Vite, React, TypeScript, Tailwind, and MapLibre shell.
- `apps/api`: FastAPI service with health and stub metadata endpoints.
- `apps/pipeline`: static geospatial ingestion CLI and tests.
- `docs/milestones`: milestone implementation plans.
- `data`: ignored local data working area for future pipeline cache, source inputs, processed outputs, and model runs.
