# Mt. Hood Snow Depth Map

Explore estimated snow depth around Mt. Hood and see how it may change as snow melts or new snow falls.

<h3 align="center"><a href="https://snow-coverage-beta.pages.dev/">Open the live map →</a></h3>

![Mt. Hood Snow Depth Estimate map with the depth legend and forecast timeline](docs/images/mt-hood-local-estimate-cropped.webp)

## Using the map

I built this to plan cross-country ski and gravel bike routes around Mt. Hood. Snow can hold on one slope while a nearby valley clears. Click a spot to see its current estimated depth, or drag the timeline to see where snow may melt back or build up again.

## Forecast in action

Watch snow melt back in the lower valleys, then build up again as new snow falls. Higher slopes hold more of their base through the melt. Each frame shows the estimated total depth on the ground in inches.

![Forecast animation showing snow receding in the valleys around Mt. Hood and returning after new snowfall](docs/images/mt-hood-snow-depth-forecast.webp)

## Architecture

```mermaid
flowchart LR
  subgraph Sources
    SNODAS[SNODAS snow depth and SWE]
    Terrain[USGS elevation and NLCD tree cover]
    NWS[NWS gridded forecast]
  end

  SNODAS --> Pipeline[Python geospatial pipeline]
  Terrain --> Pipeline
  NWS --> Pipeline
  Pipeline --> Runs[Versioned rasters and manifests]
  Runs --> API[FastAPI: metadata, map tiles, point inspection]
  API --> Map[React and MapLibre map]
  Admin[Protected admin console] --> API
  API --> Publish[Fixed publish job]
  Publish --> Pipeline
```

- **Align the inputs once.** The Python pipeline uses Rasterio and NumPy to align the source data to a shared grid. It writes the current estimate and forecast frames as GeoTIFFs, with manifests that record the source timestamps, model settings, and output files. See the [current model](apps/pipeline/src/snow_melt_static/snow.py) and [forecast pipeline](apps/pipeline/src/snow_melt_static/forecast.py).
- **Serve the published rasters through the API.** FastAPI reads the published rasters for map tiles and point inspection. Tile URLs include run IDs so a cached tile can stay tied to the run that produced it. The TypeScript frontend uses React and MapLibre to display the depth layer and timeline. See the [API routes](apps/api/src/snow_melt_api/main.py), [tile cache test](apps/api/tests/test_tile_cache.py), and [map frontend](apps/web).
- **Validate each run before it goes live.** The protected admin console can preview model settings and trigger a fixed publish job. The job validates the new rasters before switching the publication pointer. If a run fails validation, the previous release stays live. The cloud setup uses Cloud Run, private Cloud Storage, and Cloudflare Pages. See the [forecast timing and publication tests](apps/pipeline/tests/test_forecast_timing.py), [admin workflow](docs/admin-console.md), and [deployment guide](docs/public-beta-deployment.md).

## Terrain detail compared with OpenSnow

Look at the ridges southeast of Mt. Hood. The local map shows shallower and deeper bands on nearby slopes, which can help you spot where a route might cross from stretches that hold snow into areas that may clear.

| Mt. Hood Snow Depth Map | OpenSnow estimated snow depth |
| --- | --- |
| [![Local snow depth detail around the southeast ridges of Mt. Hood](docs/images/mt-hood-local-comparison-detail.webp)](docs/images/mt-hood-local-estimate-cropped.webp) | [![OpenSnow depth detail around the same Mt. Hood ridges](docs/images/mt-hood-opensnow-comparison-detail.webp)](docs/images/mt-hood-opensnow-cropped.webp) |
| [Full map screenshot](docs/images/mt-hood-local-estimate-cropped.webp) | [Full OpenSnow screenshot](docs/images/mt-hood-opensnow-cropped.webp) |

*Basemap credits: © OpenStreetMap contributors for the local map, Mapbox for the OpenSnow capture.*

## Model assumptions and limitations

The model starts with daily SNODAS snow data at roughly 1 km resolution and uses elevation, slope, aspect, solar exposure, and tree cover to estimate variation on a 30 m grid. The fine detail comes from terrain adjustments applied to coarser inputs. The forecast uses gridded National Weather Service temperature and precipitation, adjusts temperature by elevation, and updates total snow depth with estimated snowfall and melt. The default timeline uses 12-hour frames and can extend up to seven days when weather data supports it.

The map is a planning aid. It has yet to be validated against field observations as a local forecast. See the [snow model notes](docs/snow-model.md) for source data, default coefficients, and how the model handles missing forecast coverage.

## Run locally

You’ll need Node.js 22 or newer, pnpm 9, Python 3.12, and GDAL-compatible geospatial Python packages for Rasterio and Fiona.

```bash
pnpm install

python -m venv apps/api/.venv
apps/api/.venv/bin/python -m pip install -e "apps/api[dev]"

python -m venv apps/pipeline/.venv
apps/pipeline/.venv/bin/python -m pip install -e "apps/pipeline[dev]"

cp .env.example .env
```

Prepare and validate the local model data, then start the web app and API. The pipeline downloads source datasets, including a large canopy archive.

```bash
pnpm data:static
pnpm data:terrain
pnpm data:snow
pnpm data:validate
pnpm dev
```

Open `http://localhost:5173`. The API runs at `http://127.0.0.1:8000`. The commands above generate the current estimate. See the [admin workflow](docs/admin-console.md#versioned-configs-and-publish-job) for publishing forecast frames.

The main entry points are [the web app](apps/web), [the API](apps/api), [the pipeline](apps/pipeline), and [Terraform configuration](infra/terraform). Use `pnpm test` and `pnpm lint` for local checks. [GitHub Actions](.github/workflows/ci.yml) runs both and builds the frontend.
