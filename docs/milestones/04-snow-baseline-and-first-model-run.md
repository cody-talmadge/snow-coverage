# Milestone 4: Snow Baseline And First Model Run

Milestone 4 adds the first complete local snow model run for the Mt. Hood pilot area.

## Source

The baseline source is NOAA NOHRSC/SNODAS through the NSIDC NOAA archive:

- Data set: `G02158`
- HTTPS archive: `https://noaadata.apps.nsidc.org/NOAA/G02158/masked/`
- Snow depth product code: `us_ssmv11036tS__T0001TTNATS`
- SWE product code: `us_ssmv11034tS__T0001TTNATS`

Latest mode downloads the newest available daily `SNODAS_YYYYMMDD.tar`, extracts the depth/SWE binary grids, converts them to GeoTIFF, and resamples to the model grid. Explicit-date mode is local/cache based and requires `--snow-depth-path` and `--swe-path`.

## Commands

```sh
pnpm data:static
pnpm data:terrain
pnpm data:snow
pnpm data:validate
```

Explicit local inputs:

```sh
cd apps/pipeline
.venv/bin/snow-melt-static run-snow --region mt_hood --date 2026-04-23 --snow-depth-path depth.tif --swe-path swe.tif
```

## Outputs

Each run is written under `data/runs/mt_hood/{run_id}/`:

- `snow_depth_baseline_30m.tif`
- `snow_depth_modeled_30m.tif`
- `swe_baseline_30m.tif`
- `snow_probability_30m.tif`
- `snow_binary_30m.tif`
- `model_drivers_30m.tif`
- `run_manifest.json`

`data/runs/mt_hood/latest.json` points at the newest successful run. Float rasters use nodata `-9999.0`; the binary mask is `uint8` with nodata `255`.

## Model

Model version: `snow-heuristic-v0`.

The primary modeled output is localized snow depth in centimeters:

- Baseline depth is `max(SNODAS depth, SNODAS SWE * 5)`.
- Terrain localization applies a bounded multiplicative factor.
- The coarse public baseline carries the broad elevation-driven snow pattern.
- Solar exposure and canopy in marginal cells reduce depth.
- Solar exposure is the strongest local melt/downweight term.
- Probability is derived from localized depth and SWE for binary classification.
- Binary snow still uses probability threshold `0.5`.

## Validation

`snow-melt-static validate --region mt_hood` still validates static and terrain outputs. If `latest.json` exists, it also validates snow run manifest readability, model version, source metadata, timestamps, nodata policy, probability bounds, binary values, and DEM grid alignment.

## API

- `GET /api/metadata/latest`
- `GET /api/tiles/snow/{z}/{x}/{y}.png`
- `GET /api/inspect?lat=...&lon=...`

Existing debug terrain endpoints remain unchanged.

## Manual Acceptance

Run `pnpm dev` after the data commands. The default map should show localized snow depth beneath roads/trails, the status panel should show the latest run timestamp and freshness, and map clicks should report modeled depth, baseline depth, SWE, probability, binary class, and terrain drivers.
