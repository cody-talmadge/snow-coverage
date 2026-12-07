# Mt. Hood Snow Coverage

An in-progress local web app and geospatial pipeline for exploring estimated snow coverage in the Mt. Hood pilot area. The repository now includes a working MapLibre web map, a FastAPI service, static geospatial processing, terrain derivatives, and a SNODAS-based snow model. The broader MVP is still incomplete: the current heuristic has not been validated as a user-ready product, and planned observation, confidence, and route-summary features are not implemented.

## Current implementation

- **Web map:** React, TypeScript, Vite, and MapLibre display the Mt. Hood area with a modeled snow-depth raster when a model run is available. The public timeline can step through the current estimate and available 12-hour forecast frames; it labels forecast estimates as experimental and distinguishes forecast valid time from issue time. Clicking the map reports current-model point values. The default local basemap uses OpenStreetMap raster tiles; configure a compliant provider or self-hosted tiles before production use.
- **API:** FastAPI serves health, latest-run metadata, snow raster tiles, snow point inspection, terrain debug layer metadata and tiles, terrain point inspection, and a transport preview. Metadata is read from the latest run manifest when one exists and reports a no-run state otherwise; it is not a stub.
- **Static data pipeline:** The `snow-melt-static` CLI downloads or accepts local inputs for USGS 3DEP elevation, NLCD tree canopy cover, and Geofabrik Oregon transport data. It clips and aligns the pilot data on a 30 m `EPSG:32610` grid and writes local manifests and transport outputs.
- **Terrain derivatives:** The pipeline derives elevation, slope, aspect, northness, southness, and a solar-exposure proxy from the DEM. It validates alignment and value ranges and makes available terrain and canopy rasters inspectable through debug API endpoints.
- **Snow model:** `run-snow` downloads the latest available NOAA/NSIDC SNODAS snow-depth and SWE products, or accepts paired local raster inputs. The configurable `snow-heuristic-v0` model resamples those inputs to the pilot grid, forms a baseline from snow depth and SWE, applies bounded solar, aspect, elevation, and canopy adjustments, and writes modeled depth, probability, binary snow classification, driver rasters, and a run manifest. The API serves snow tiles and point inspection from the latest run.
- **Admin console:** A server-protected single-admin panel shows current/forecast runs and source freshness, previews draft current settings on private tiles, saves immutable current and forecast config versions, and starts a controlled current-plus-forecast publish job. See [admin console setup](docs/admin-console.md) for local setup and the Cloud Run deployment gap.
- **Public beta deployment:** A Terraform foundation and operator runbook cover Cloud Run, private GCS buckets, Cloud Scheduler, Secret Manager, container publishing, static-data upload, and Cloudflare Pages/Access configuration. See [public beta deployment](docs/public-beta-deployment.md). Cloud resources are not deployed by this repository change.

This is not the complete MVP described in [the project plan](docs/snow-melt-mvp-plan.md). MODIS observations, SNOTEL ingestion, calibrated confidence scoring, trail/road segment snow summaries, and a backtest or validation report are not implemented. The current snow heuristic and NWS-based forecast are experimental and have not been validated as operational prediction products. The map does not provide the planned segment summaries or observation layers.

## Prerequisites

- Node.js 22 or newer
- pnpm 9
- Python 3.12
- GDAL-compatible geospatial Python wheels for Rasterio/Fiona. On macOS, install GDAL first if wheels are not available for your Python version.

## Local setup

```bash
pnpm install
python -m venv apps/api/.venv
apps/api/.venv/bin/python -m pip install -e "apps/api[dev]"
python -m venv apps/pipeline/.venv
apps/pipeline/.venv/bin/python -m pip install -e "apps/pipeline[dev]"
cp .env.example .env
pnpm dev
```

The web app runs at `http://localhost:5173` and the API at `http://127.0.0.1:8000`.

To run the frontend locally against a remote API, start only the web server with a
development proxy target, for example:

```bash
DEV_API_PROXY_TARGET=https://snow-coverage-beta.pages.dev pnpm dev:web
```

This forwards `/api` requests to the remote service, including admin requests.

## Configuration

- `VITE_API_BASE_URL`: API base URL for the frontend. Defaults to `http://127.0.0.1:8000`.
- `VITE_MAP_STYLE_URL`: optional MapLibre style URL. If absent, the frontend uses an OpenStreetMap raster tile style intended only for local development. Do not use the public OSM tile fallback for production traffic; configure a compliant provider or self-hosted tiles before deploying.
- `API_ALLOWED_ORIGINS`: comma-separated CORS origins for the FastAPI app.
- `API_DATA_ROOT`: local data directory used by the API for static rasters and model runs. Defaults to this repository's `data/` directory.
- `API_ADMIN_PASSWORD` and `API_ADMIN_SESSION_SECRET`: required server-only secrets for the admin console; use at least 16 and 32 characters. Admin access remains disabled until configured. Keep the API behind HTTPS and retain the secure session cookie default; see [admin console setup](docs/admin-console.md) for local HTTP development.
- `API_ADMIN_COOKIE_SECURE`: defaults to `true`; set to `false` only for local HTTP development.
- `SNOW_MELT_JOB_MODE`: `local` runs the fixed pipeline publish task; `cloud_run` submits the fixed Cloud Run Job after the GCP settings and IAM are configured.
- `API_CONTROL_ROOT`: optional directory or mounted control bucket for immutable settings versions and job history; defaults to `API_DATA_ROOT`.
- `CLOUD_RUN_PROJECT`, `CLOUD_RUN_REGION`, `SNOW_MELT_ADMIN_JOB_NAME`, `SNOW_MELT_GCS_DATA_BUCKET`, `SNOW_MELT_GCS_CONTROL_BUCKET`: server-side Cloud Run Job and storage settings; never expose these as `VITE_*` variables.
- `SNOW_MELT_PIPELINE_PYTHON`: optional absolute server-side path to the pipeline virtualenv Python executable.
- `SNOW_MELT_NWS_USER_AGENT`: user-agent string for NWS forecast requests.
- `SNOW_MELT_DEM_PATH`, `SNOW_MELT_CANOPY_PATH`, `SNOW_MELT_TRANSPORT_PATH`: optional local input overrides for static ingestion.

## Data workflows

The pilot region is configured with bounds `[-122.45, 45.18, -121.25, 45.82]` in `EPSG:4326`, model CRS `EPSG:32610`, and a 30 m grid. Data is stored locally under `data/cache`, `data/raw/static`, `data/processed/static/mt_hood`, and `data/runs/mt_hood`. The NLCD canopy archive is large (roughly 3.5 GB).

Prepare static and terrain inputs, then run the snow model and validate generated outputs:

```bash
pnpm data:static
pnpm data:terrain
pnpm data:snow
pnpm data:validate
```

For a snow run using local depth and SWE GeoTIFFs, provide both paths:

```bash
cd apps/pipeline
.venv/bin/snow-melt-static run-snow --region mt_hood --date 2026-04-23 --snow-depth-path depth.tif --swe-path swe.tif
```

The explicit-date mode requires local inputs; without a date or explicit inputs, `run-snow` fetches the latest available SNODAS archive. The pipeline CLI also supports `ingest`, `derive-terrain`, `validate`, and `manifest` commands.

## API endpoints

- `GET /health`
- `GET /api/metadata/latest`
- `GET /api/forecast/latest`, `GET /api/forecast/inspect?frame=...&lat=...&lon=...`, and `GET /api/tiles/forecast/{frame}/{z}/{x}/{y}.png`
- `GET /api/tiles/snow/{z}/{x}/{y}.png` and `GET /api/tiles/snow/{layer}/{z}/{x}/{y}.png`
- `GET /api/inspect?lat=...&lon=...`
- `GET /api/debug/layers`
- `GET /api/debug/tiles/{layer}/{z}/{x}/{y}.png`
- `GET /api/debug/inspect?lat=...&lon=...`
- `GET /api/debug/transport-preview.geojson`
- Protected admin routes: `POST /api/admin/login`, `GET /api/admin/session`, `POST /api/admin/logout`, `GET /api/admin/overview`, `GET`/`PUT /api/admin/config`, `GET`/`PUT /api/admin/forecast-config`, `GET /api/admin/preview/status`, `GET /api/admin/preview/tiles/{z}/{x}/{y}.png`, `POST /api/admin/preview/inspect`, `GET /api/admin/jobs`, and `POST /api/admin/recalculate`.

Snow endpoints return `404` when no run is available or a requested raster is missing. Debug raster layers are listed only when their local files exist.

## Developer commands

```bash
pnpm dev             # run web and API together
pnpm dev:web         # run Vite only
pnpm dev:api         # run FastAPI only
pnpm data:static     # ingest static Mt. Hood pilot data
pnpm data:terrain    # derive terrain rasters
pnpm data:snow       # download inputs and run the SNODAS-based model
pnpm data:validate   # validate processed outputs
pnpm test:pipeline   # run static pipeline tests
pnpm test            # run frontend and backend tests
pnpm lint            # run frontend eslint and backend ruff
pnpm format          # format frontend/docs and backend Python
```

## Project layout

- `apps/web`: React, TypeScript, Vite, and MapLibre frontend.
- `apps/api`: FastAPI service for metadata, snow tiles and inspection, and terrain debug data.
- `apps/pipeline`: static data ingestion, terrain processing, snow modeling, validation, and CLI.
- `docs/milestones`: implementation notes for completed and planned work.
- `data`: ignored local workspace for cached inputs, processed static data, and model runs.
