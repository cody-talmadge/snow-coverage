# How the snow pipeline works

Each refresh starts from the latest daily SNODAS snow estimate. The worker adjusts it for terrain, uses hourly weather to bring it forward to the time of the run, then forecasts snow depth for up to seven days. The map reads the resulting [GeoTIFFs and manifests](#6-validate-and-publish).

The [PNW region](../apps/pipeline/regions/pnw.json) uses a 300 m grid across Oregon, Washington, and Idaho, including Mt. Hood. The separate [Mt. Hood pilot](../apps/pipeline/regions/mt_hood.json) uses 30 m. Both use filenames ending in `_30m.tif`. To determine actual spacing, read the raster transform in the run manifest.

## 1. Prepare the terrain

Static preparation runs when the region, source data, or processing changes. The scheduled worker reads these prepared layers.

1. Join USGS 3DEP elevation tiles and interpolate elevation onto the region grid. Sample NLCD tree canopy cover from the nearest source pixel. For PNW, mask cells outside the three states. [Raster preparation](../apps/pipeline/src/snow_melt_static/raster.py)
2. Estimate the east–west and north–south elevation gradients from each 3 × 3 neighborhood using Horn's method. Their magnitude determines slope. Their direction determines aspect, the compass direction the slope faces.
3. Calculate northness as the cosine of aspect and southness as its negative. A north-facing slope has northness +1 and a south-facing slope has southness +1.
4. Calculate solar exposure as `(1 − northness) / 2 × sin(slope)`. This gives steep south-facing slopes higher values. It represents terrain exposure without tracking the sun's position over time.

The [terrain code](../apps/pipeline/src/snow_melt_static/terrain.py) marks slope and aspect as missing on flat ground, at raster edges, and where the neighborhood contains missing elevation. The snow model excludes cells with missing terrain inputs.

## 2. Start a refresh and select settings

The [scheduler](../infra/terraform/variables.tf) starts a Cloud Run job every two hours by default. The [worker](../apps/pipeline/src/snow_melt_static/cloud_run_job.py) skips a scheduled run if another generation holds the lock. Scheduled runs select the latest saved configuration versions. Manual runs use the versions recorded when the admin queued the job.

The [configuration loader](../apps/pipeline/src/snow_melt_static/model_config.py) falls back to the repository defaults when there is no saved configuration. For a specific release, use the settings recorded in its manifests. The examples below use settings from the PNW run on December 25, 2026 at 09:00 UTC. That release used the regional median for elevation. New runs use the local reference described below.

| Setting | Repository default | Example PNW run |
| --- | ---: | ---: |
| SWE to starting depth multiplier | 5 | 3 |
| Maximum solar reduction | 45% | 85% |
| Maximum south-facing reduction | 0% | 50% |
| Elevation adjustment per 1,000 m | 0% | 50% |
| Maximum canopy reduction | 12% | 50% |
| Snow presence threshold | 0.5 | 0.8 |
| Temperature decrease per kilometer of elevation | 6.5°C | 10°C |
| Snow to liquid ratio | 10:1 | 8:1 |
| Melt per degree above freezing per day | 3 mm SWE | 10 mm SWE |

See the [default snow settings](../apps/pipeline/model_configs/snow-heuristic-v0.json) and [default forecast settings](../apps/pipeline/model_configs/snow-forecast-v0.json). The example used `config-0002` and `forecast-config-0001`.

## 3. Calculate starting snow depth

The [snow model](../apps/pipeline/src/snow_melt_static/snow.py) finds the latest daily SNODAS archive and assigns it a valid time of 06:00 UTC on the archive date. It extracts snow depth and snow water equivalent (SWE), the depth of liquid water the snow would yield if melted. It converts both from millimeters to centimeters and uses bilinear interpolation to align the roughly 1 km inputs to the terrain grid. Missing, nonfinite, and nonpositive samples become zero after interpolation.

For each valid cell, the model calculates `baseline = max(SNODAS depth, SWE × multiplier)`. It starts a terrain multiplier at 1 and applies four adjustments.

| Input | Adjustment to the multiplier |
| --- | --- |
| Solar exposure | Subtract exposure × maximum solar reduction. |
| Southness | Subtract positive southness × maximum south-facing reduction. |
| Elevation | Add the difference from the local SNODAS elevation reference in kilometers × elevation adjustment. Limit this term to ±0.5. |
| Canopy | When baseline depth is strictly between 2 and 60 cm, subtract canopy fraction × maximum canopy reduction. |

The worker averages valid terrain elevations within each native SNODAS depth cell, then interpolates those means onto the model grid. This gives each fine cell a local reference that varies smoothly across coarse cell boundaries. A cell 200 m above its reference gets +0.10 with the example settings. Where the reference is missing, the elevation adjustment is zero. The admin preview reads the published reference and uses the regional median for older releases.

The model limits the combined multiplier to 0.15–1.5 and multiplies it by baseline depth. It limits the result to 0–1,000 cm. For example, 20 cm of snow and 8 cm of SWE give a baseline of 24 cm with the example multiplier of 3. A terrain multiplier of 0.75 gives 18 cm of modeled depth.

The snow probability score takes the larger of two linear ramps. Both configurations above use 0–15 cm for modeled depth and 0–8 cm for SWE. Each ramp rises from 0 to 1 over its range. The binary layer marks snow where the score meets or exceeds the configured threshold.

The worker writes eight rasters covering SNODAS depth, baseline depth, modeled depth, baseline SWE, probability, binary presence, the local elevation reference, and a multiband file containing the baseline and terrain adjustments.

The worker checks the daily archive's HTTP ETag or Last-Modified value. It reuses extracted depth and SWE when the validator matches and downloads again if the server supplies neither. The baseline cache key includes the source checksums, terrain files, region, model settings, and calculation version. The worker checks every cached output against its checksum before reuse. Cloud Run stores these inputs in the data bucket under `pipeline-cache/`. After a successful scheduled publication, the worker removes live cache objects older than 14 days. Local runs use `data/cache/inputs/`.

## 4. Assemble weather for the elapsed and forecast periods

The **handoff** is the timestamp the worker records after building the starting estimate and before requesting fresh weather. The elapsed period runs from the SNODAS valid time to the handoff. The forecast period starts at the handoff. Both use a weather grid with approximately 2.5 km spacing.

### Elapsed weather

The worker requests hourly [RTMA temperature and MRMS Pass 2 precipitation](../apps/pipeline/src/snow_melt_static/weather_analysis.py). Temperature at the end of an hour represents that hour. Precipitation is the accumulation over the preceding hour. Both fields must cover the weather grid for the pair to qualify. The worker caches complete aligned pairs by hour and weather grid. It retries incomplete pairs on later runs. Completed pairs are treated as final until the cache entry expires or is removed.

For each span, [weather selection](../apps/pipeline/src/snow_melt_static/weather_intervals.py) prefers a complete observation pair. Otherwise it chooses the newest saved forecast issued and available by the start of that span. If neither covers it, the worker uses the nearest observed temperature or 0°C when no observations exist, with zero precipitation.

### Future weather

The worker downloads [NDFD temperature and precipitation](../apps/pipeline/src/snow_melt_static/forecast.py) from the National Weather Service. It selects the temperature closest to each interval's start within three hours. It apportions each six-hour precipitation total by the fraction of those six hours in the interval. A missing precipitation band gives zero precipitation. The manifest distinguishes missing bands from failed downloads.

For each field, the worker rejects intervals with more than 0.1% missing coverage inside the model mask. For smaller gaps it repeatedly averages valid neighbors until the holes fill or no further progress is possible.

Fresh forecasts take precedence over saved forecasts. For remaining gaps, the worker uses the next available temperature, or the last available temperature beyond the end of coverage, with zero precipitation. If no future intervals are available, it can publish one persistence frame using the last elapsed temperature or 0°C and zero precipitation. If the next frame falls outside the horizon, it publishes the current estimate alone.

The [weather archive](../apps/pipeline/src/snow_melt_static/weather_store.py) stores usable forecast fields under `runs/<region>/weather-inputs/` for later refreshes. The worker reads archive metadata first and loads the arrays only for selected intervals. The forecast manifest records the source, time range, issue time, and assumptions for each selected interval.

## 5. Advance the snow and write frames

For each interval, the [forecast loop](../apps/pipeline/src/snow_melt_static/forecast.py) interpolates weather onto the terrain grid. NDFD temperature carries a reference elevation sampled from the DEM on the native weather grid. For observations and older forecasts without that field, the worker samples the DEM on the aligned weather grid and interpolates it back to the terrain grid.

The starting model and forecast use 512 × 512 tiles. Each forecast tile advances through the complete weather sequence. A single writer assembles the tiles into the output rasters. The default of two parallel tiles matches the two CPUs in the scheduled worker. Set `SNOW_MELT_TILE_WORKERS` to 1–4 to change the concurrency. Weather inputs and their reference grids are shared. Interpolation uses the full source grid so neighboring pixels are available at tile edges.

For north-up grids in the same CRS, weather interpolation caches one-dimensional source indices and float32 weights per tile and weather grid. It interpolates horizontally on the coarse weather rows first, then vertically onto the terrain cells. Each field's coarse footprint is checked for missing or nonfinite values; incomplete footprints, source edges, rotated grids, CRS changes, and downsampling use GDAL. The tile also caches up to four elevation corrections and reuses snow and melt buffers, copying each emitted frame so later steps cannot change it. See the [kernel experiments](weather-kernel-experiments.md) for timing and precision measurements.

The worker calculates local temperature as `weather temperature − lapse rate × (cell elevation − reference elevation) / 1000`, with elevations in meters. A cell 500 m above the reference is 5°C cooler under the example settings.

| Condition | Depth change in centimeters |
| --- | --- |
| Local temperature at or below 0°C | Add precipitation in mm × snow to liquid ratio ÷ 10. |
| Local temperature above 0°C | Subtract local temperature × melt coefficient × fraction of a day × terrain melt factor × snow to liquid ratio ÷ 10. |

The terrain melt factor is `(1 + solar exposure × solar increase + positive southness × south-facing increase) × (1 − canopy fraction × canopy reduction)`. All three coefficients are zero in the defaults and the example, giving a factor of 1.

With the example settings, 5 mm of precipitation at −2°C adds 4 cm of snow. One hour at +3°C melts 1 cm. Each step limits depth to 0–1,000 cm. Baseline SWE contributes to the validity mask. Each update uses the previous depth directly. The worker reuses adjusted temperatures for consecutive intervals sharing a temperature and reference field. It skips precipitation projection and snowfall calculations for entirely dry intervals.

The normal seven-day sequence contains the starting depth, a handoff frame, and 14 frames spaced 12 hours apart from the handoff. When a frame falls inside a weather interval, the worker splits the interval and apportions precipitation by duration. Each split triggers another depth update.

## 6. Validate and publish

The worker checks configuration snapshots, raster grids, missing-data markers, and checksums. It also checks forecast frame order, spacing, and depth ranges. In Cloud Storage it uploads the release, verifies the objects exist, then updates the publication pointer using a generation check. A failed validation leaves the previous release available.

| Path relative to `runs/<region>/` in Cloud Storage | Contents |
| --- | --- |
| `latest-publication.json` | Active release ID and paths to its manifests |
| `releases/<release-id>/current/run_manifest.json` | SNODAS timestamps, settings, output grids, and checksums |
| `releases/<release-id>/forecast/run_manifest.json` | Weather provenance, handoff time, settings, and frame metadata |
| `releases/<release-id>/forecast/frame_00_depth_cm.tif` | Starting depth. Subsequent numbered files hold later estimates. |

The [API](../apps/api/src/snow_melt_api/snow_layers.py) reads the pointer and uses frame metadata to serve map tiles and point estimates. For deployment and job history, see the [deployment guide](public-beta-deployment.md).

## Example refresh and performance

The December 25, 2026 09:00 UTC PNW release used SNODAS from December 24 at 06:00 UTC. The handoff occurred at 09:00:37 UTC on December 25. The 4,105 × 3,408 grid contained 13,989,840 cells.

The manifest recorded 222 weather intervals. Thirteen frame boundaries fell inside hourly intervals, giving 235 full-grid updates for 16 output frames. That amounts to about 3.29 billion cell updates across the rectangular grid, including masked cells.

The job took 15 minutes 26 seconds. About 13 minutes 44 seconds elapsed between saving the weather archive and uploading the first output. This includes observation retrieval, modeling, raster writes, and validation. The worker logs total job duration, so these timestamps cannot isolate the cost of each stage.

That run predates tiling and caching. It read 20 saved forecast archives totaling about 1.78 GB, while only two selected intervals used saved forecasts. Use it as a historical comparison when evaluating changes. For newer runs, query `snow_pipeline_stage_finished` for baseline, weather, tile, and validation timings. The `snow_analysis_cache` event reports completed and reused observation hours. Compare those with `snow_pipeline_job_finished` for the total duration including publication.
