# Replay real weather and terrain

The synthetic experiments do not establish a regional speedup. Use
`scripts/benchmark_real_weather.py` to compare the original GDAL calculation,
the integrated NumPy calculation, and both native precision options using
identical captured production inputs. The runner writes a benchmark JSON file
and has no publication calls.

## Current status

The real-data timing comparison has **not run**. This session cannot resolve
`storage.googleapis.com` or `oauth2.googleapis.com`. A local GCP credential loads,
but the saved weather fields are in private Cloud Storage and are not present
in the available local caches. The main checkout has real 30 m Mt. Hood terrain
and modeled snow rasters; those alone are insufficient for an all-real-data test.
No synthetic weather has been substituted for the missing weather archives.

The pipeline environment at
`/Users/cody/Projects/snow-melt/apps/pipeline/.venv/bin/python` was located after
the earlier experiments. All **53 pipeline tests pass** through normal pytest.
The standalone comparisons now cover 44 cases, including strided terrain with a
scalar melt factor. This preparation found and fixed native buffer conversion
issues; the earlier synthetic terrain used contiguous arrays and an array melt
factor and did not expose them.

## Capture actual inputs

Capture tile arguments from the existing **isolated** 30 m replay/profiling job,
after it has loaded real archived weather and constructed real terrain and snow
tiles. Do not run the production publish entry point to obtain a fixture.

The `save_replay` helper accepts a list of `(tile_name, args)` pairs, where `args`
are the exact positional arguments to `_forecast_tile`:

```python
from benchmark_real_weather import save_replay

# Inside an isolated profiler's calculate(window), before running the model:
args = (modeled, elevation, valid, melt_factor, steps, config, tile_transform, crs)
captured.append((f"row-{window.row_off}-col-{window.col_off}", args))

# After the selected tiles have been prepared:
save_replay(
    "weather-replay.npz",
    captured,
    {
        "source_run": forecast_manifest["current_run_id"],
        "weather_sources": actual_archive_object_names,
        "forecast_run": forecast_manifest["run_id"],
        "terrain_source": "USGS 3DEP on the actual 30 m replay grid",
    },
)
```

Retain the exact model settings, durations, dry flags, reference elevations,
grid transforms, masks, and frame boundaries. Avoid selecting only complete
interior tiles: include alpine and lower-elevation tiles, a snow transition,
and a tile with missing weather support if present. Captured arrays must remain
unchanged until saved; protect collection with a lock in a parallel profiler.

The exporter stores each shared array once. Loading restores shared object
identities so repeated temperature fields retain the original cache behavior.
It also preserves Python scalar melt factors. Full weather grids are retained,
so the GDAL baseline receives the same source grid as the original calculation.
NumPy loading disables pickle.

## Run the comparison

Use Python with NumPy and Rasterio, plus a C compiler available as `cc`. Use a
Linux amd64 benchmark image with the intended Cloud Run CPU/memory limits for a
deployment-representative timing result. The current production image does not
install a compiler; prepare a separate benchmark image or compile the native
library in its build stage before using it there. Compilation occurs outside
the timed tile calls.

```sh
python3 scripts/benchmark_real_weather.py weather-replay.npz \
  --repeats 3 --accuracy \
  --output data/cache/benchmarks/weather-kernels-real.json
```

When running outside Git, export the original source from commit `8ed4b5d` and
pass its file as `--baseline-source forecast-original.py`. The runner extracts
the original function without importing the rest of the pipeline.

The runner checks that the target grid uses projected meters at 30 m spacing
(allowing the small transform rounding present in existing rasters). It records
source provenance, source/replay hashes, library versions, tile dimensions, and
valid cells. It compares every emitted frame, records maximum and mean snow
depth differences and affected cell-frame counts, and rejects changed nodata or
nonfinite masks. `--accuracy` also compares adjusted temperatures, counts
freezing-decision changes, and rejects temperature differences over 0.1°C.

Each kernel is warmed up once, then timing order rotates across repetitions.
Loading, native compilation, temperature diagnostics, and output comparisons
are outside the tile compute timings. The result therefore measures forecast
computation, not download, raster-read/write, or full publication time. Native
fallback can legitimately yield GDAL-like times for unsupported inputs.
