"""Compare experimental 30 m tile kernels with the committed GDAL forecast loop.

Run with Python containing NumPy and Rasterio; no pipeline import is needed.
The baseline functions are compiled unchanged from a pinned Git commit. This
allows the experiment to run even when unrelated pipeline dependencies are absent.
All inputs are synthetic. Results are tile compute timings, not PNW run estimates.
"""

from __future__ import annotations

import argparse
import ast
import ctypes
import hashlib
import json
import platform
import statistics
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import from_origin
from rasterio.warp import Resampling, reproject

ROOT = Path(__file__).resolve().parents[1]
SOURCE = "apps/pipeline/src/snow_melt_static/forecast.py"
NODATA = -9999.0
CONFIG = {
    "snow_to_liquid_ratio": 10,
    "lapse_rate_c_per_km": 6.5,
    "temperature_index_melt_mm_swe_per_c_day": 3,
}


def load_functions(source):
    names = {"_forecast_tile", "_bilinear_plan", "_apply_bilinear_plan"}
    nodes = [
        n
        for n in ast.parse(source).body
        if isinstance(n, ast.FunctionDef) and n.name in names
    ]
    namespace = {
        "np": np,
        "NODATA_FLOAT": NODATA,
        "reproject": reproject,
        "Resampling": Resampling,
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), SOURCE, "exec"), namespace)  # noqa: S102
    return namespace


def separable_plan(source_shape, st, sc, target_shape, tt, tc):
    if sc != tc or st.b or st.d or tt.b or tt.d or st.a <= 0 or st.e >= 0:
        return None
    # Fast path only for upsampling. GDAL's downsampling filter is different.
    if abs(tt.a) > abs(st.a) or abs(tt.e) > abs(st.e):
        return None
    cols = (tt.c + (np.arange(target_shape[1]) + 0.5) * tt.a - st.c) / st.a - 0.5
    rows = (tt.f + (np.arange(target_shape[0]) + 0.5) * tt.e - st.f) / st.e - 0.5
    left, top = np.floor(cols).astype("intp"), np.floor(rows).astype("intp")
    if left.min() < 0 or top.min() < 0:
        return None
    if left.max() + 1 >= source_shape[1] or top.max() + 1 >= source_shape[0]:
        return None
    return (
        left,
        top,
        (cols - left).astype("float32"),
        (rows - top).astype("float32"),
    )


def separable_apply(field, plan):
    left, top, fx, fy = plan
    r0, r1, c0, c1 = top.min(), top.max() + 2, left.min(), left.max() + 2
    # Validate the small coarse-grid footprint, rather than four 30 m gathers.
    footprint = field[r0:r1, c0:c1]
    if np.any(~np.isfinite(footprint) | (footprint == NODATA)):
        return None
    row_strip = field[r0:r1]
    horizontal = row_strip[:, left] * (1 - fx) + row_strip[:, left + 1] * fx
    result = (
        horizontal[top - r0] * (1 - fy[:, None])
        + horizontal[top + 1 - r0] * fy[:, None]
    )
    return result.astype("float32", copy=False)


def precise_plan(*args):
    plan = separable_plan(*args)
    if plan is None:
        return None
    _, st, _, target_shape, tt, _ = args
    left, top, _, _ = plan
    cols = (tt.c + (np.arange(target_shape[1]) + 0.5) * tt.a - st.c) / st.a - 0.5
    rows = (tt.f + (np.arange(target_shape[0]) + 0.5) * tt.e - st.f) / st.e - 0.5
    return left, top, cols - left, rows - top


def native_kernel(baseline, precise=False, time_inner=False):
    """Compile outside timed region; timed calls include dispatch and output buffers."""
    directory = tempfile.TemporaryDirectory(prefix="snow-weather-kernel-")
    library_path = Path(directory.name) / "kernel.so"
    subprocess.run(
        [
            "cc",
            "-O3",
            "-ffp-contract=off",
            "-shared",
            "-fPIC",
            *(["-DPRECISE_WEIGHTS"] if precise else []),
            *(["-DTIME_INNER"] if time_inner else []),
            str(ROOT / "scripts/weather_kernel.c"),
            "-o",
            str(library_path),
        ],
        check=True,
    )
    library = ctypes.CDLL(str(library_path))
    function = library.forecast_kernel
    float_pointer = ctypes.POINTER(ctypes.c_float)
    pointer = ctypes.c_void_p
    function.argtypes = (
        [ctypes.c_int] * 4 + [pointer] * 14 + [ctypes.c_float] * 3 + [pointer] * 3
    )
    function.restype = None

    def run(depth, elevation, valid, factor, steps, config, transform, crs):
        _ = directory, library  # Keep the compiled library alive.
        if not steps:
            return [depth]
        st, sc = steps[0]["weather_transform"], steps[0]["weather_crs"]
        make_plan = precise_plan if precise else separable_plan
        plan = make_plan(
            steps[0]["temperature_c"].shape, st, sc, depth.shape, transform, crs
        )
        if plan is None or any(
            s["weather_transform"] != st or s["weather_crs"] != sc for s in steps
        ):
            return baseline(
                depth, elevation, valid, factor, steps, config, transform, crs
            )
        left, top, fx, fy = plan
        r0, r1, c0, c1 = top.min(), top.max() + 2, left.min(), left.max() + 2
        arrays = []
        for name in (
            "temperature_c",
            "weather_reference_elevation_m",
            "precipitation_mm",
        ):
            fields = [s[name] for s in steps]
            for field in {id(f): f for f in fields}.values():
                if field.shape != steps[0]["temperature_c"].shape:
                    return baseline(
                        depth, elevation, valid, factor, steps, config, transform, crs
                    )
                sample = field[r0:r1, c0:c1]
                if np.any(~np.isfinite(sample) | (sample == NODATA)):
                    return baseline(
                        depth, elevation, valid, factor, steps, config, transform, crs
                    )
                if field.dtype != np.float32 or not field.flags.c_contiguous:
                    return baseline(
                        depth, elevation, valid, factor, steps, config, transform, crs
                    )
            arrays.append(
                (float_pointer * len(steps))(
                    *(f.ctypes.data_as(float_pointer) for f in fields)
                )
            )
        # Real tile reads can be strided views, and the default melt factor is
        # a Python scalar. The C interface needs contiguous typed buffers.
        if (
            np.any(~np.isfinite(depth[valid]))
            or np.any(~np.isfinite(elevation[valid]))
            or np.any(~np.isfinite(np.broadcast_to(factor, depth.shape)[valid]))
        ):
            return baseline(
                depth, elevation, valid, factor, steps, config, transform, crs
            )
        depth = np.ascontiguousarray(depth, dtype="float32")
        elevation = np.ascontiguousarray(elevation, dtype="float32")
        valid = np.ascontiguousarray(valid, dtype="bool")
        factors = np.ascontiguousarray(
            np.broadcast_to(factor, depth.shape), dtype="float32"
        )
        days = np.asarray(
            [float(s["duration_hours"]) / 24 for s in steps], dtype="float32"
        )
        dry = np.asarray([s.get("dry", False) for s in steps], dtype="uint8")
        emit = np.asarray([s.get("emit_frame", True) for s in steps], dtype="uint8")
        output = np.empty((1 + int(emit.sum()), *depth.shape), dtype="float32")
        work, local = np.empty_like(depth), np.empty_like(depth)

        def addr(a):
            return a.ctypes.data

        function(
            *depth.shape,
            steps[0]["temperature_c"].shape[1],
            len(steps),
            addr(left),
            addr(top),
            addr(fx),
            addr(fy),
            addr(depth),
            addr(elevation),
            addr(valid),
            addr(factors),
            *arrays,
            addr(days),
            addr(dry),
            addr(emit),
            float(config["lapse_rate_c_per_km"]),
            float(config["snow_to_liquid_ratio"]),
            float(config["temperature_index_melt_mm_swe_per_c_day"]),
            addr(work),
            addr(local),
            addr(output),
        )
        return list(output)

    return run


def optimized_tile(
    depth,
    elevation,
    valid,
    factor,
    steps,
    config,
    transform,
    crs,
    fused=False,
    precise=False,
):
    """Reuse reference correction and buffers; preserve per-step clipping."""
    frames = [depth.copy()]
    depth = depth.copy()
    lapse = float(config["lapse_rate_c_per_km"])
    ratio = float(config["snow_to_liquid_ratio"])
    rate = float(config["temperature_index_melt_mm_swe_per_c_day"])
    plans, corrections = {}, {}
    previous_key = None
    local = None
    scratch = np.empty_like(depth)
    for step in steps:
        st, sc = step["weather_transform"], step["weather_crs"]
        temp, ref = step["temperature_c"], step["weather_reference_elevation_m"]
        grid_key = (temp.shape, tuple(st), str(sc))
        if grid_key not in plans:
            make_plan = precise_plan if precise else separable_plan
            plans[grid_key] = make_plan(temp.shape, st, sc, depth.shape, transform, crs)
        plan = plans[grid_key]

        def project(field, plan=plan, st=st, sc=sc, shape=depth.shape):
            projected = separable_apply(field, plan) if plan is not None else None
            if projected is None:
                projected = np.full(shape, NODATA, dtype="float32")
                reproject(
                    source=field,
                    destination=projected,
                    src_transform=st,
                    src_crs=sc,
                    src_nodata=NODATA,
                    dst_transform=transform,
                    dst_crs=crs,
                    dst_nodata=NODATA,
                    resampling=Resampling.bilinear,
                )
            return projected

        key = (id(temp), id(ref), grid_key)
        if key != previous_key:
            correction_key = (id(ref), grid_key)
            if correction_key not in corrections:
                z = project(ref)
                ref_valid = (
                    np.isfinite(z) & (z != NODATA) & np.isfinite(elevation) & valid
                )
                if len(corrections) >= 4:
                    corrections.pop(next(iter(corrections)))
                corrections[correction_key] = (
                    lapse * (elevation - z) / 1000,
                    ref_valid,
                )
            correction, ref_valid = corrections[correction_key]
            if fused and plan is not None:
                # Linear interpolation permits combining the two source fields,
                # but this branch requires complete support in BOTH originals.
                ref_fast = separable_apply(ref, plan)
                temp_fast = separable_apply(temp, plan)
                if ref_fast is not None and temp_fast is not None:
                    local = separable_apply(temp + lapse * ref / 1000, plan)
                    local -= lapse * elevation / 1000
                else:
                    local = project(temp)
                    temp_valid = np.isfinite(local) & (local != NODATA)
                    local -= correction
                    local[~(ref_valid & temp_valid)] = NODATA
            else:
                local = project(temp)
                temp_valid = np.isfinite(local) & (local != NODATA)
                local -= correction
                local[~(ref_valid & temp_valid)] = NODATA
            previous_key = key
        if not step.get("dry", False):
            precip = project(step["precipitation_mm"])
            np.divide(precip, 10, out=scratch)
            np.multiply(scratch, ratio, out=scratch)
            snow = (local <= 0) & (local != NODATA) & (precip != NODATA)
            np.add(depth, scratch, out=depth, where=snow)
        np.maximum(local, 0, out=scratch)
        scratch *= rate
        scratch *= factor
        scratch *= float(step["duration_hours"]) / 24
        scratch /= 10
        scratch *= ratio
        depth -= scratch
        np.clip(depth, 0, 1000, out=depth)
        depth[~valid] = NODATA
        if step.get("emit_frame", True):
            frames.append(depth.copy())
    return frames


def fixture(size=512, count=239, scenario="unique"):
    rng = np.random.default_rng(20261225)
    shape = (64, 64)
    st = from_origin(-20_000, 80_000, 2500, 2500)
    tt = from_origin(10_000, 60_000, 30, 30)
    crs = rasterio.crs.CRS.from_epsg(32610)
    depth = rng.uniform(0, 100, (size, size)).astype("float32")
    elevation = rng.uniform(200, 2200, (size, size)).astype("float32")
    valid = rng.uniform(0, 1, (size, size)) > 0.05
    depth[~valid] = NODATA
    factor = rng.uniform(0.8, 1.2, (size, size)).astype("float32")
    reference = rng.uniform(500, 1600, shape).astype("float32")
    steps = []
    temp = None
    for i in range(count):
        if scenario != "repeated" or i % 3 == 0:
            temp = rng.uniform(-8, 12, shape).astype("float32")
        if scenario == "changing_reference":
            reference = rng.uniform(500, 1600, shape).astype("float32")
        precip = rng.uniform(0, 2, shape).astype("float32")
        if scenario == "nodata":
            temp[10, 14] = NODATA
            precip[11, 16] = NODATA
            reference[12, 15] = NODATA
        steps.append(
            {
                "weather_transform": st,
                "weather_crs": crs,
                "temperature_c": temp,
                "precipitation_mm": precip,
                "weather_reference_elevation_m": reference,
                "duration_hours": 1 if i % 7 else 0.5,
                "dry": i % 3 == 0,
                "emit_frame": i % 15 == 14,
            }
        )
    steps[-1]["emit_frame"] = True
    return depth, elevation, valid, factor, steps, CONFIG, tt, crs


def temperature_accuracy(inputs):
    _, elevation, valid, _, steps, config, transform, crs = inputs
    results = {
        name: {"max_temperature_error_c": 0.0, "freezing_decision_changes": 0}
        for name in ("separable", "separable_float64_weights")
    }
    for step in steps:
        st, sc = step["weather_transform"], step["weather_crs"]
        temp, ref = step["temperature_c"], step["weather_reference_elevation_m"]

        def project(field, st=st, sc=sc):
            out = np.full(elevation.shape, NODATA, dtype="float32")
            reproject(
                source=field,
                destination=out,
                src_transform=st,
                src_crs=sc,
                src_nodata=NODATA,
                dst_transform=transform,
                dst_crs=crs,
                dst_nodata=NODATA,
                resampling=Resampling.bilinear,
            )
            return out

        pt, pr = project(temp), project(ref)
        weather_valid = (
            valid & np.isfinite(pt) & (pt != NODATA) & np.isfinite(pr) & (pr != NODATA)
        )
        expected = pt - float(config["lapse_rate_c_per_km"]) * (elevation - pr) / 1000
        for name, make_plan in (
            ("separable", separable_plan),
            ("separable_float64_weights", precise_plan),
        ):
            plan = make_plan(temp.shape, st, sc, elevation.shape, transform, crs)
            actual_t = separable_apply(temp, plan) if plan is not None else None
            actual_r = separable_apply(ref, plan) if plan is not None else None
            if actual_t is None:
                actual_t = pt
            if actual_r is None:
                actual_r = pr
            actual = (
                actual_t
                - float(config["lapse_rate_c_per_km"]) * (elevation - actual_r) / 1000
            )
            record = results[name]
            if np.any(weather_valid):
                error = float(
                    np.max(np.abs(expected[weather_valid] - actual[weather_valid]))
                )
                record["max_temperature_error_c"] = max(
                    record["max_temperature_error_c"], error
                )
            record["freezing_decision_changes"] += int(
                np.sum(((expected <= 0) != (actual <= 0)) & weather_valid)
            )
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--size", type=int, default=512)
    parser.add_argument("--steps", type=int, default=239)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument(
        "--scenario",
        choices=["unique", "repeated", "changing_reference", "nodata"],
        default="unique",
    )
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--baseline-ref", default="8ed4b5d", help="Commit with original GDAL loop"
    )
    parser.add_argument("--native", action="store_true")
    parser.add_argument(
        "--variants", help="Comma-separated variants; GDAL is always timed"
    )
    parser.add_argument(
        "--accuracy", action="store_true", help="Also compare adjusted temperatures"
    )
    parser.add_argument(
        "--parallel",
        action="store_true",
        help="Measure 4-tile throughput at 1, 2, 4 workers",
    )
    args = parser.parse_args()
    original = subprocess.check_output(
        ["git", "show", f"{args.baseline_ref}:{SOURCE}"], cwd=ROOT, text=True
    )
    baseline = load_functions(original)["_forecast_tile"]
    archived_source = (ROOT / "scripts/weather_cached_weights.py").read_text()
    cached = load_functions(archived_source)["_forecast_tile"]
    sep_namespace = load_functions(archived_source)
    sep_namespace["_bilinear_plan"] = separable_plan
    sep_namespace["_apply_bilinear_plan"] = separable_apply
    precise_namespace = load_functions(archived_source)
    precise_namespace["_bilinear_plan"] = precise_plan
    precise_namespace["_apply_bilinear_plan"] = separable_apply
    variants = {
        "gdal": baseline,
        "working_tree": load_functions((ROOT / SOURCE).read_text())["_forecast_tile"],
        "cached_four_gathers": cached,
        "separable": sep_namespace["_forecast_tile"],
        "separable_float64_weights": precise_namespace["_forecast_tile"],
        "separable_buffers_cached_reference": optimized_tile,
        "separable_precise_buffers": lambda *a: optimized_tile(*a, precise=True),
        "combined_source_fields": lambda *a: optimized_tile(*a, fused=True),
    }
    if args.native:
        variants["native_fused_cpu"] = native_kernel(baseline)
        variants["native_fused_cpu_precise"] = native_kernel(baseline, precise=True)
        variants["native_time_inner_precise"] = native_kernel(
            baseline, precise=True, time_inner=True
        )
        variants["native_time_inner"] = native_kernel(baseline, time_inner=True)
    if args.variants:
        selected = set(args.variants.split(",")) | {"gdal"}
        unknown = selected - variants.keys()
        if unknown:
            raise ValueError(f"Unknown variants: {unknown}")
        variants = {
            name: kernel for name, kernel in variants.items() if name in selected
        }
    inputs = fixture(args.size, args.steps, args.scenario)
    expected = baseline(*inputs)
    results = {}
    for name, kernel in variants.items():
        actual = kernel(*inputs)
        max_error = max(
            float(np.max(np.abs(a - b))) for a, b in zip(actual, expected, strict=True)
        )
        samples = []
        for _ in range(args.repeats):
            start = time.perf_counter()
            kernel(*inputs)
            samples.append(time.perf_counter() - start)
        results[name] = {
            "median_seconds": statistics.median(samples),
            "max_depth_error_cm": max_error,
            "samples": samples,
        }
        results[name]["speedup"] = (
            results["gdal"]["median_seconds"] / results[name]["median_seconds"]
        )
        print(json.dumps({"variant": name, **results[name]}), flush=True)
    report = {
        "platform": platform.platform(),
        "numpy_version": np.__version__,
        "rasterio_version": rasterio.__version__,
        "gdal_version": rasterio.__gdal_version__,
        "baseline_ref": args.baseline_ref,
        "source_sha256": hashlib.sha256((ROOT / SOURCE).read_bytes()).hexdigest(),
        "size": args.size,
        "steps": args.steps,
        "scenario": args.scenario,
        "results": results,
    }
    if args.accuracy:
        report["temperature_accuracy"] = temperature_accuracy(inputs)
        print(
            json.dumps({"temperature_accuracy": report["temperature_accuracy"]}),
            flush=True,
        )
    if args.parallel:
        parallel = {}
        for name, kernel in variants.items():
            if name == "gdal":
                continue
            records = {}
            for workers in (1, 2, 4):
                samples = []
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    for _ in range(args.repeats):
                        start = time.perf_counter()
                        outputs = list(
                            pool.map(lambda _, kernel=kernel: kernel(*inputs), range(4))
                        )
                        samples.append(time.perf_counter() - start)
                        for output in outputs:
                            for a, b in zip(output, expected, strict=True):
                                if not np.array_equal(a == NODATA, b == NODATA):
                                    raise AssertionError("Parallel output mask differs")
                        del outputs
                records[workers] = {
                    "four_tiles_median_seconds": statistics.median(samples),
                    "samples": samples,
                }
                print(
                    json.dumps(
                        {"variant": name, "workers": workers, **records[workers]}
                    ),
                    flush=True,
                )
            parallel[name] = records
        report["parallel"] = parallel
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
