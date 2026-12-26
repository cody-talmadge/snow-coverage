"""Exercise prototype output agreement and conservative GDAL fallback cases."""

from __future__ import annotations

import json
import subprocess

import benchmark_weather_kernels as bench
import numpy as np
import rasterio
from affine import Affine
from rasterio.transform import from_origin


def main():
    original = subprocess.check_output(
        ["git", "show", f"8ed4b5d:{bench.SOURCE}"], cwd=bench.ROOT, text=True
    )
    baseline = bench.load_functions(original)["_forecast_tile"]
    kernels = {
        "working_tree": bench.load_functions((bench.ROOT / bench.SOURCE).read_text())[
            "_forecast_tile"
        ],
        "numpy_float32": bench.optimized_tile,
        "numpy_precise": lambda *a: bench.optimized_tile(*a, precise=True),
        "native_time_inner_precise": bench.native_kernel(
            baseline, precise=True, time_inner=True
        ),
    }
    reports = []
    for case in (
        "complete",
        "repeated",
        "changing_reference",
        "nodata",
        "nan",
        "source_edge",
        "downsample",
        "rotated",
        "other_crs",
        "grid_change",
        "strided_scalar_factor",
    ):
        scenario = (
            case if case in ("repeated", "changing_reference", "nodata") else "unique"
        )
        inputs = list(bench.fixture(size=127, count=12, scenario=scenario))
        if case == "nan":
            inputs[4][0]["temperature_c"][10, 14] = np.nan
            inputs[4][0]["weather_reference_elevation_m"][10, 14] = np.nan
        elif case == "source_edge":
            inputs[6] = from_origin(-20_000, 80_000, 30, 30)
        elif case == "downsample":
            inputs[6] = from_origin(10_000, 60_000, 3000, 3000)
        elif case == "rotated":
            inputs[6] = inputs[6] * Affine.rotation(5)
        elif case == "other_crs":
            inputs[6] = from_origin(-123, 46, 0.0003, 0.0003)
            inputs[7] = rasterio.crs.CRS.from_epsg(4326)
        elif case == "grid_change":
            for step in inputs[4][6:]:
                step["weather_transform"] *= Affine.translation(0.1, 0.1)
        elif case == "strided_scalar_factor":
            backing = np.zeros((129, 129), dtype="float32")
            backing[1:-1, 1:-1] = inputs[1]
            inputs[1] = backing[1:-1, 1:-1]
            assert not inputs[1].flags.c_contiguous
            inputs[3] = 1.0
        depth_before = inputs[0].copy()
        expected = baseline(*inputs)
        for name, kernel in kernels.items():
            actual = kernel(*inputs)
            np.testing.assert_array_equal(inputs[0], depth_before)
            max_error = 0.0
            for a, b in zip(actual, expected, strict=True):
                np.testing.assert_array_equal(a == bench.NODATA, b == bench.NODATA)
                np.testing.assert_array_equal(np.isfinite(a), np.isfinite(b))
                max_error = max(max_error, float(np.nanmax(np.abs(a - b))))
                if name not in ("numpy_float32", "working_tree"):
                    np.testing.assert_allclose(a, b, atol=0.001, rtol=0, equal_nan=True)
            if name == "working_tree":
                for a, b in zip(actual, bench.optimized_tile(*inputs), strict=True):
                    np.testing.assert_array_equal(a, b)
            record = {"case": case, "kernel": name, "max_depth_error_cm": max_error}
            reports.append(record)
            print(json.dumps(record), flush=True)
    print(
        f"Passed {len(reports)} comparisons; initial depth inputs retained their values."
    )


if __name__ == "__main__":
    main()
