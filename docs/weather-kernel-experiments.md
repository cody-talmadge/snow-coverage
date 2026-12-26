# Weather kernel optimization experiments

These experiments found a NumPy implementation about 5.7–9.3 times faster than
the committed GDAL tile forecast loop in three synthetic weather scenarios. A C
implementation that processes each cell's entire weather sequence reached about
8.8–11.3 times faster with higher-precision weights. The calculation retains the
30 m output grid and the original per-step snowfall, melt, and depth clipping.
These are local tile compute measurements, not a measured PNW pipeline speedup.

## Prototype comparison

Each number below is a median of three timed calls on the same 512 × 512 tile,
with 239 weather steps. Each call includes plan creation, validity checks, output
allocation, and frame copies. Native library compilation is excluded, as it
would be done when building an image rather than for each tile.

| Implementation | Seconds per tile | Speedup over GDAL | Maximum frame depth difference |
| --- | ---: | ---: | ---: |
| Committed GDAL loop | 3.318 | 1.00× | — |
| NumPy: separable interpolation, cached corrections, reusable buffers | 0.398 | 8.34× | 1.49 cm |
| C: one cell's entire sequence, float64 weights | 0.349 | 9.50× | 0.0000043 cm |
| C: one cell's entire sequence, float32 weights | 0.319 | 10.40× | 1.49 cm |

Source: [paired timings and worker throughput](../data/benchmarks/weather-kernels-parallel.json).

The host is macOS 14.6.1 on ARM64 with 11 logical CPUs. It is not the Linux amd64
Cloud Run worker. The fixtures use random coarse weather fields on a 64 × 64
grid with 2.5 km spacing, 30 m terrain spacing, a varying terrain melt factor,
approximately 5% invalid terrain, and one dry step in three. Temperature values
cross freezing. There are 17 stored frames including the initial state. The
fixtures are synthetic and do not represent a regional weather distribution.

The baseline is the actual `_forecast_tile` function at commit `8ed4b5d`, compiled
unchanged from its source with NumPy and Rasterio in its namespace. This avoids
importing unrelated pipeline dependencies that are absent locally. The
`cached_four_gathers` candidate uses the earlier four-gather cached-weight loop.
The four-gather loop is archived in `scripts/weather_cached_weights.py` so the
earlier comparisons remain reproducible. The best NumPy loop has now replaced
that candidate in the local pipeline change; `working_tree` benchmarks that
integrated function. The C implementation remains an experiment in `scripts/`.

The final integrated NumPy function was timed again against the original loop:
**0.419 s versus 3.221 s (7.68×)** with new temperatures each step, and
**0.337 s versus 1.972 s (5.85×)** with repeated temperatures. Its adverse nodata
case was **3.225 s versus 3.333 s (1.03×)** and matched GDAL's snow frames exactly.
Sources: [integrated unique weather](../data/benchmarks/weather-kernels-integrated-unique.json),
[integrated repeated weather](../data/benchmarks/weather-kernels-integrated-repeated.json),
[integrated nodata](../data/benchmarks/weather-kernels-integrated-nodata.json).

## What was tried

1. **Four full-resolution gathers with cached weights.** Reusing the source
   indices and weights removes repeated geospatial mapping, but still gathers
   and checks four full 30 m arrays per field. This reproduced about **1.86×**.
2. **Separable interpolation.** For north-up grids in the same CRS, the source
   column coordinate depends only on the output column, and the source row
   coordinate depends only on the output row. Interpolate horizontally on the
   few coarse source rows needed by a tile, then vertically to 30 m. Validate
   the small coarse footprint instead of four full-resolution arrays. This
   reached **6.03×** in the staged comparison. Float32 plan storage falls from
   about 12 MiB to 12 KiB for a 512 × 512 tile.
3. **Cache elevation corrections and reuse array buffers.** A tile's elevation
   correction is unchanged while its reference field and weather grid remain
   unchanged. Cache up to four corrections, reuse a scratch array, and perform
   snow and melt operations in place while copying emitted frames. This reached
   **7.37×** in that comparison, and **8.34×** in the latest comparison.
4. **Combine temperature and reference elevation on the coarse grid.** Linear
   interpolation permits interpolating their weighted sum before subtracting
   the terrain elevation adjustment. The implementation tested reached
   **6.09×**, slower than caching the correction separately. It did not add a
   useful gain to the best NumPy version.
5. **Fuse each time step in C.** Combining interpolation, validity handling,
   snowfall, melt, and clipping in one native pass reached **6.93×** in the
   staged comparison. Merely moving that loop into C offered little benefit
   over the improved NumPy algorithm.
6. **Process a whole weather sequence per cell in C.** Keeping each cell's depth
   and temperature in registers avoids writing full intermediate temperature,
   snowfall, and melt arrays each hour. It also avoids interpolating
   precipitation for cells above freezing. This is the native version in the
   latest table. It preserves the original order of weather steps and clips
   depth after every step.
7. **Use higher-precision weights.** Float64 coordinate fractions and
   interpolation intermediates eliminate the observed freezing flips in these
   fixtures, while source fields, terrain, and snow frames remain float32.
   Both precision choices remain available for comparison. Native builds use
   `-O3 -ffp-contract=off`, without fast-math.
8. **Increase tile workers.** Four independent tiles were measured with one,
   two, and four threads. Native code runs through `ctypes`, which releases the
   Python GIL during the call.

Staged results: [initial variants](../data/benchmarks/weather-kernels-unique-native.json).
Ratios in this section are paired with the GDAL baseline measured in each run;
they are not additional gains to multiply together.

## Precision and weather variation

For 239 steps, the fixture contains about 59.5 million valid terrain cell-hours.
Direct comparisons of elevation-adjusted temperature found:

| Scenario | Float32 maximum temperature difference | Float32 freezing flips | Float64-weight freezing flips |
| --- | ---: | ---: | ---: |
| New temperature each step | 0.0000043°C | 3 | 0 |
| Temperature reused for three steps | 0.0000043°C | 6 | 0 |
| New reference elevation each step | 0.0000048°C | 2 | 0 |

The high-precision interpolation's maximum adjusted-temperature difference was
at most 0.00000191°C in these scenarios. All measured errors are well within the
requested 0.1°C tolerance. The user accepted the rare float32 freezing flips.
They can cause a whole interval's precipitation to switch between rain and snow:
the largest float32 snow-depth differences were **1.49 cm**, **3.05 cm**, and
**0.92 cm**, respectively. Small temperature error does not imply equally small
snow-depth error at the freezing threshold.

| Scenario | NumPy with float32 weights | C with float64 weights, sequence per cell |
| --- | ---: | ---: |
| New temperature each step | 7.88× | 9.15× |
| Temperature reused for three steps | 5.68× | 8.78× |
| New reference elevation each step | 9.30× | 11.26× |

Sources: [unique weather](../data/benchmarks/weather-kernels-fast-unique.json),
[reused temperature](../data/benchmarks/weather-kernels-fast-repeated.json),
[changing reference](../data/benchmarks/weather-kernels-fast-changing_reference.json).
Direct temperature diagnostics are stored in
[unique precision](../data/benchmarks/weather-kernels-precise.json),
[reused-temperature precision](../data/benchmarks/weather-kernels-repeated.json),
and [changing-reference precision](../data/benchmarks/weather-kernels-changing_reference.json).

## Fallbacks and correctness checks

The prototypes use GDAL when grids have different CRSs, are rotated, are being
downsampled, or when a target interpolation footprint touches the source edge.
Missing and nonfinite weather samples also retain GDAL's handling. The NumPy
version falls back per field. The C wrapper conservatively falls back for the
entire tile if any required source footprint is incomplete.

A deliberately adverse tile with missing temperature, precipitation, and
reference elevation footprints falls back throughout the run. It measured
**1.01×** for NumPy and **0.99×** for C: effectively no improvement. Its forecast
frames matched GDAL exactly. Regional performance therefore depends on how much
of the active PNW domain qualifies for the fast path.

`scripts/check_weather_kernels.py` passed **44 comparisons** covering complete
coverage, repeated temperatures, changing reference elevations, nodata, NaN,
source edges, downsampling, rotation, another CRS, and a weather grid change
mid-sequence, and strided terrain with a scalar melt factor. It compares output masks and finite-value masks, checks that
initial depth inputs remain unchanged, and checks high-precision snow frames to
0.001 cm against the original loop. The integrated NumPy function also matches
the tested float32 prototype exactly in these cases. These checks supplement the longer
239-step comparisons; they do not establish accuracy for every possible input.

The existing Python environment in the main checkout was subsequently located.
All **53 pipeline tests now pass** through normal pytest, including interpolation
agreement, nodata fallback, and frame snapshot regression tests. See the
[real-data replay status](weather-kernel-real-replay.md) for the remaining data
access blocker and the native buffer fixes found while preparing that replay.

## Parallel throughput

Elapsed seconds to calculate four tiles on the local host, medians of three:

| Kernel | 1 worker | 2 workers | 4 workers | Throughput gain at 4 workers |
| --- | ---: | ---: | ---: | ---: |
| NumPy float32 | 1.658 | 0.898 | 0.594 | 2.79× |
| Native float64 weights | 1.432 | 0.748 | 0.398 | 3.60× |
| Native float32 weights | 1.276 | 0.664 | 0.360 | 3.55× |

This tests thread scalability on the local machine, with shared read-only
synthetic input fields and separate output buffers. Worker count should be
measured again within Cloud Run's CPU and memory limits, including tile I/O.

## Tile dimensions

Larger tiles did not improve normalized compute time for the optimized kernels:

| Tile size | NumPy seconds per tile | NumPy seconds per 512² cells | Native precise seconds per 512² cells |
| --- | ---: | ---: | ---: |
| 256 × 256 | 0.109 | 0.434 | 0.333 |
| 512 × 512 | 0.398 | 0.398 | 0.349 |
| 1024 × 1024 | 1.864 | 0.466 | 0.370 |

The four 256² tiles used for normalization were timed independently, and the
source footprint grows with tile size. These figures exclude the extra file
reads and scheduling needed for more tiles. Keep the existing 512² size for the
NumPy candidate; these results do not support increasing it. Sources:
[256² tiles](../data/benchmarks/weather-kernels-size-256.json),
[512² tiles](../data/benchmarks/weather-kernels-parallel.json),
[1024² tiles](../data/benchmarks/weather-kernels-size-1024.json).

## Reproduce

Run from the repository root using Python with NumPy and Rasterio. Native
experiments also require a C compiler. No production files or publication
pointers are written.

```sh
python3 scripts/benchmark_weather_kernels.py --native --repeats 3 --accuracy
python3 scripts/benchmark_weather_kernels.py --native --scenario repeated --repeats 3
python3 scripts/benchmark_weather_kernels.py --native --scenario changing_reference --repeats 3
python3 scripts/benchmark_weather_kernels.py --native --scenario nodata --repeats 3
python3 scripts/benchmark_weather_kernels.py --native --parallel --variants separable_buffers_cached_reference,native_time_inner_precise,native_time_inner
python3 scripts/check_weather_kernels.py
```

Use `--output path.json` to retain samples and `--size` to change tile dimensions.
Source dimensions and spacing remain fixed; the source must still cover the
chosen tile. The baseline commit is pinned by default and can be changed with
`--baseline-ref`.

## Next validation

The local pipeline change now uses separable NumPy interpolation with cached
corrections and reusable buffers. The native sequence-per-cell implementation
is the faster candidate and would require compiling a small shared library in
the Linux worker image. Keep the GDAL fallback in either implementation.

Replay actual saved weather and terrain tiles on the Cloud Run worker, record
the fraction using the fast path, measure peak memory and CPU utilization, and
compare all emitted frames before estimating regional runtime. Downloads,
terrain preparation, raster reads and writes, checksums, and publication were
excluded here. No GPU benchmark has been run; the CPU experiments already meet
the requested speedup on supported synthetic tiles.

The installed PyTorch reports both CUDA and MPS unavailable. Numba cannot import
with the installed NumPy 2.4.1 because it requires NumPy 2.2 or earlier, so no
Numba timing is claimed. See the [capability check](../data/benchmarks/weather-kernel-hardware.json).
