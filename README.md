# Mt. Hood Snow Coverage

[Open the live map](https://snow-coverage-beta.pages.dev/)

> **App screenshot placeholder:** Add a full screenshot of the map here as `docs/images/mt-hood-app.png`.

Mt. Hood Snow Coverage is an interactive map that estimates current and future snow depth across Mt. Hood. It combines public snow and weather data with local terrain and tree cover to show where snow is forecast to persist or melt on different slopes. This area-by-area view can help people choose routes where they want snow, such as for cross-country skiing, or avoid it, such as when gravel biking.

## Why I built it

I started this project because I kept running into the same problem when planning outdoor routes: general snow maps are useful for the big picture, but conditions around Mt. Hood can change a lot over a short distance.

That matters whether I’m looking for snow for a cross-country ski or hoping a gravel bike route will stay clear of it. A route can cross a snowy region and still have stretches where the snow has melted, or where aspect, elevation, and tree cover have left very different conditions. I wanted a closer look at where snow is likely to stick around along the routes I actually care about.

### Example: Mt. Hood Meadows

The broad regional maps are helpful, but they can miss meaningful changes across nearby slopes. In the example below, this map estimates less snow near the Stadium lift than the OpenSnow map shows. That lower-snow pattern matches what I could see in the webcams. The NOAA map provides a useful view of the broader snow field for context.

> **Comparison screenshot placeholder:** Add the local estimate, OpenSnow, and NOAA reference screenshots here. Suggested files: `docs/images/mt-hood-local-estimate.png`, `docs/images/mt-hood-opensnow.png`, and `docs/images/mt-hood-noaa-reference.png`.
>
> *Example comparison for [date and time]. The project map is an experimental estimate, not a validated snow report. These maps are visual references and may use different inputs, timestamps, and color scales.*

A more localized estimate can help answer practical planning questions: does a route look like it may hold enough snow for skiing, or is a gravel ride likely to avoid it? It’s a planning signal to investigate further, not a guarantee of trail conditions.

## What the project does

- Displays a modeled snow-depth layer for the Mt. Hood pilot area on an interactive map.
- Starts with daily snow-depth and snow-water-equivalent data from [SNODAS at NSIDC](https://nsidc.org/data/g02158/versions/1).
- Combines that baseline with elevation, slope, aspect, solar exposure, and tree-canopy data to estimate local variation on a 30 m grid.
- Lets users inspect modeled values at a point on the map.
- Forecasts snow depth across the mapped area and shows the estimates in 12-hour frames, up to seven days when source data supports it.
- Includes a FastAPI service, a geospatial processing pipeline, and a protected admin console for previewing settings and publishing model runs.

## How it works

The pipeline downloads or accepts local inputs, aligns them to the Mt. Hood pilot grid, and builds a snow baseline from SNODAS depth and SWE. It then applies bounded adjustments based on terrain and canopy data and writes the resulting rasters and run metadata. The web map displays the current estimate and, when available, forecast frames.

The forecast starts with the current snow-depth and SWE rasters. For future weather, it uses National Weather Service temperature and quantitative precipitation forecasts for a representative Mt. Hood location. It adjusts temperature by each grid cell's elevation, estimates snowfall and melt, then updates snow depth across the mapped cells in 12-hour steps. Unlike the resort-wide forecast view in the OpenSnow comparison, this shows how modeled coverage may vary across the area over time. The same NWS point forecast drives the pilot area, so the cell-by-cell detail comes from elevation adjustments and the modeled snowpack, not a separate weather forecast for every cell.

The forecast currently uses a 6.5 °C/km temperature lapse rate, a 10:1 snow-to-liquid ratio, and a temperature-index melt estimate. These are configurable assumptions in a first-pass model, not a calibrated local forecast. Forecast frames stop where the available NWS data no longer supports them.

The analysis grid is 30 m, while the SNODAS source products are about 1 km. The finer grid supports local terrain adjustments; it does not mean the underlying snow observations are measured at 30 m.

Inputs include:

- SNODAS snow depth and snow-water-equivalent data
- USGS 3DEP elevation data
- NLCD tree-canopy data
- Geofabrik transport data for the pilot area
- National Weather Service forecast data

The model and forecast are first-pass heuristics and have not been validated as operational prediction products. Observation layers, calibrated confidence scoring, route summaries, and a backtest or validation report are not implemented yet.

## Run locally

### Requirements

- Node.js 22 or newer
- pnpm 9
- Python 3.12
- GDAL-compatible geospatial Python packages for Rasterio and Fiona

### Setup

```bash
pnpm install

python -m venv apps/api/.venv
apps/api/.venv/bin/python -m pip install -e "apps/api[dev]"

python -m venv apps/pipeline/.venv
apps/pipeline/.venv/bin/python -m pip install -e "apps/pipeline[dev]"

cp .env.example .env
pnpm dev
```

The web app runs at `http://localhost:5173`; the API runs at `http://127.0.0.1:8000`.

To prepare local data and run the model:

```bash
pnpm data:static
pnpm data:terrain
pnpm data:snow
pnpm data:validate
```

The canopy archive is large, and the data pipeline needs network access to retrieve source datasets. See the [public beta deployment guide](docs/public-beta-deployment.md) for deployment setup and the [admin console guide](docs/admin-console.md) for admin configuration.

## Technology

- React, TypeScript, Vite, and MapLibre GL JS
- FastAPI and Python
- Rasterio, NumPy, and GDAL-compatible geospatial tooling
- Terraform, Cloud Run, Cloud Storage, and Cloudflare Pages deployment configuration

## Project layout

- `apps/web` — interactive map and admin console
- `apps/api` — metadata, raster tiles, point inspection, and protected admin endpoints
- `apps/pipeline` — source ingestion, terrain processing, snow modeling, validation, and CLI
- `infra/terraform` — cloud infrastructure foundation
- `docs` — project plan, implementation notes, and operational guides
- `data` — ignored local workspace for downloaded and generated data

## Developer commands

```bash
pnpm dev             # Run web app and API
pnpm dev:web         # Run the web app
pnpm dev:api         # Run the API
pnpm data:static     # Download and prepare static pilot data
pnpm data:terrain    # Derive terrain layers
pnpm data:snow       # Run the current snow model
pnpm data:validate   # Validate generated data
pnpm test            # Run project tests
pnpm lint            # Run linters
pnpm format          # Format frontend, docs, and Python
```

## Architecture

The project separates map display, API access, and geospatial processing. The pipeline turns public inputs into versioned raster runs; the API serves those runs to the map as tiles and point-inspection results.

```mermaid
flowchart LR
  subgraph Sources
    SNODAS[SNODAS snow depth and SWE]
    Terrain[USGS elevation and NLCD tree cover]
    NWS[National Weather Service forecast]
  end

  SNODAS --> Pipeline[Python geospatial pipeline]
  Terrain --> Pipeline
  NWS --> Pipeline
  Pipeline --> Runs[Raster runs and manifests]
  Runs --> API[FastAPI: metadata, map tiles, point inspection]
  API --> Map[React and MapLibre map]
  Admin[Protected admin console] --> API
  API --> Publish[Fixed publish job]
  Publish --> Pipeline
```

The pipeline aligns its inputs to the Mt. Hood grid, derives terrain layers, and writes current snow estimates, forecast frames, and manifests. The API reads the active run and serves map tiles and inspection values. The web app displays those results and the available forecast timeline.

The admin console saves versioned model settings and can start a fixed publish job. That job builds a new run and updates the active publication only after its outputs pass validation. The cloud deployment configuration uses Cloud Run and private Cloud Storage for the API, jobs, and run data; Cloud Scheduler can trigger regular updates. See the [deployment guide](docs/public-beta-deployment.md) for the setup details.
