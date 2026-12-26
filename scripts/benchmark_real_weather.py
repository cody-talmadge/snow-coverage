"""Replay captured production forecast tile calls against GDAL, NumPy, and C.

`save_replay` serializes actual `_forecast_tile` arguments before any calculation.
It preserves shared source-array identities on load, since temperature reuse is
part of the computation being measured. This runner never generates weather or
terrain, and never writes pipeline publication files.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import statistics
import subprocess
import time
from pathlib import Path

import benchmark_weather_kernels as bench
import numpy as np
import rasterio
from affine import Affine
from rasterio.crs import CRS

FORMAT = "snow-weather-replay-v1"
FIELDS = ("temperature_c", "precipitation_mm", "weather_reference_elevation_m")


def save_replay(path, cases, provenance):
    """Capture `(name, forecast_tile_args)` pairs from an isolated real replay.

    Required provenance identifies the real source run and weather archive(s).
    Save before calling a kernel. Inputs must remain unchanged while saving.
    Full source fields are retained; they are not cropped to accelerate GDAL.
    """
    if not provenance.get("source_run") or not provenance.get("weather_sources"):
        raise ValueError("Provenance must identify source_run and weather_sources")
    arrays, identities = {}, {}

    def store(array):
        key = id(array)
        if key not in identities:
            name = f"array_{len(arrays)}"
            identities[key] = name
            arrays[name] = np.asarray(array)
        return identities[key]

    records = []
    for name, args in cases:
        depth, elevation, valid, factor, steps, config, transform, crs = args
        record = {
            "name": name,
            "depth": store(depth),
            "elevation": store(elevation),
            "valid": store(valid),
            "factor": store(factor),
            "factor_python_scalar": isinstance(factor, (int, float))
            and not isinstance(factor, np.generic),
            "config": config,
            "transform": list(transform)[:6],
            "crs": str(crs),
            "steps": [],
        }
        for step in steps:
            part = {
                k: v
                for k, v in step.items()
                if k not in (*FIELDS, "weather_transform", "weather_crs")
            }
            part.update({field: store(step[field]) for field in FIELDS})
            part.update(
                weather_transform=list(step["weather_transform"])[:6],
                weather_crs=str(step["weather_crs"]),
            )
            record["steps"].append(part)
        records.append(record)
    metadata = {"format": FORMAT, "provenance": provenance, "cases": records}
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Use an open file so NumPy does not silently append a suffix.
    with path.open("wb") as stream:
        np.savez_compressed(stream, metadata=np.array(json.dumps(metadata)), **arrays)


def load_replay(path):
    with np.load(path, allow_pickle=False) as archive:
        metadata = json.loads(str(archive["metadata"]))
        if metadata.get("format") != FORMAT:
            raise ValueError(
                f"Expected {FORMAT}; ordinary weather archives are not tile replays"
            )
        arrays = {}

        def read(name):
            if name not in arrays:
                arrays[name] = archive[name]
            return arrays[name]

        cases = []
        for record in metadata["cases"]:
            steps = []
            for part in record["steps"]:
                step = dict(part)
                step.update({field: read(part[field]) for field in FIELDS})
                step["weather_transform"] = Affine(*part["weather_transform"])
                step["weather_crs"] = CRS.from_string(part["weather_crs"])
                steps.append(step)
            transform = Affine(*record["transform"])
            crs = CRS.from_string(record["crs"])
            if not crs.is_projected or not np.allclose(crs.linear_units_factor[1], 1):
                raise ValueError(
                    "Replay targets must use a projected CRS measured in meters"
                )
            if not np.allclose(
                (abs(transform.a), abs(transform.e)), (30, 30), atol=0.01
            ):
                raise ValueError("Real-data experiment requires a 30 m terrain grid")
            factor = read(record["factor"])
            if record.get("factor_python_scalar", False):
                factor = factor.item()
            args = (
                read(record["depth"]),
                read(record["elevation"]),
                read(record["valid"]),
                factor,
                steps,
                record["config"],
                transform,
                crs,
            )
            cases.append((record["name"], args))
    if not cases:
        raise ValueError("No captured tiles in replay")
    return metadata["provenance"], cases


def compare_frames(actual, expected):
    result = {
        "max_depth_error_cm": 0.0,
        "mean_depth_error_cm": 0.0,
        "nodata_mask_changes": 0,
        "nonfinite_mask_changes": 0,
        "cell_frames_over_0_1_cm": 0,
    }
    count = 0
    total = 0.0
    for candidate, original in zip(actual, expected, strict=True):
        result["nodata_mask_changes"] += int(
            np.count_nonzero((candidate == bench.NODATA) != (original == bench.NODATA))
        )
        result["nonfinite_mask_changes"] += int(
            np.count_nonzero(np.isfinite(candidate) != np.isfinite(original))
        )
        valid = (
            (original != bench.NODATA) & np.isfinite(original) & np.isfinite(candidate)
        )
        errors = np.abs(candidate[valid] - original[valid])
        if errors.size:
            result["max_depth_error_cm"] = max(
                result["max_depth_error_cm"], float(errors.max())
            )
            result["cell_frames_over_0_1_cm"] += int(np.count_nonzero(errors > 0.1))
            total += errors.sum(dtype="float64")
            count += errors.size
    result["mean_depth_error_cm"] = float(total / count) if count else None
    if result["nodata_mask_changes"] or result["nonfinite_mask_changes"]:
        raise AssertionError(f"Output masks changed: {result}")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("replay", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--baseline-ref", default="8ed4b5d")
    parser.add_argument(
        "--baseline-source",
        type=Path,
        help="Original forecast.py when running outside Git",
    )
    parser.add_argument(
        "--accuracy",
        action="store_true",
        help="Compare adjusted temperature and freezing decisions too",
    )
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    started = time.perf_counter()
    provenance, cases = load_replay(args.replay)
    load_seconds = time.perf_counter() - started
    baseline_source = (
        args.baseline_source.read_text()
        if args.baseline_source
        else subprocess.check_output(
            ["git", "show", f"{args.baseline_ref}:{bench.SOURCE}"],
            cwd=bench.ROOT,
            text=True,
        )
    )
    baseline = bench.load_functions(baseline_source)["_forecast_tile"]
    variants = {
        "gdal": baseline,
        "numpy": bench.load_functions((bench.ROOT / bench.SOURCE).read_text())[
            "_forecast_tile"
        ],
        "native_float32": bench.native_kernel(baseline, time_inner=True),
        "native_precise": bench.native_kernel(baseline, precise=True, time_inner=True),
    }
    with args.replay.open("rb") as stream:
        replay_sha256 = hashlib.file_digest(stream, "sha256").hexdigest()
    report = {
        "provenance": provenance,
        "replay_sha256": replay_sha256,
        "platform": platform.platform(),
        "numpy_version": np.__version__,
        "rasterio_version": rasterio.__version__,
        "gdal_version": rasterio.__gdal_version__,
        "baseline_sha256": hashlib.sha256(baseline_source.encode()).hexdigest(),
        "candidate_sha256": hashlib.sha256(
            (bench.ROOT / bench.SOURCE).read_bytes()
        ).hexdigest(),
        "load_seconds": load_seconds,
        "cases": [],
    }
    for name, inputs in cases:
        expected = baseline(*inputs)
        results = {}
        samples = {variant: [] for variant in variants}
        for variant, kernel in variants.items():
            results[variant] = compare_frames(kernel(*inputs), expected)
        # Rotate order to limit systematic warm-cache and frequency bias.
        order = list(variants)
        for repeat in range(args.repeats):
            for variant in order[repeat % len(order) :] + order[: repeat % len(order)]:
                start = time.perf_counter()
                output = variants[variant](*inputs)
                samples[variant].append(time.perf_counter() - start)
                del output
        for variant, timings in samples.items():
            results[variant].update(
                median_seconds=statistics.median(timings), samples=timings
            )
            results[variant]["speedup"] = (
                results["gdal"]["median_seconds"] / results[variant]["median_seconds"]
            )
        record = {
            "name": name,
            "shape": inputs[0].shape,
            "valid_cells": int(inputs[2].sum()),
            "steps": len(inputs[4]),
            "frames": len(expected),
            "results": results,
        }
        if args.accuracy:
            record["temperature_accuracy"] = bench.temperature_accuracy(inputs)
            for accuracy in record["temperature_accuracy"].values():
                if accuracy["max_temperature_error_c"] > 0.1:
                    raise AssertionError("Temperature error exceeds 0.1°C")
        report["cases"].append(record)
        print(json.dumps(record), flush=True)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n")
    totals = {
        variant: sum(c["results"][variant]["median_seconds"] for c in report["cases"])
        for variant in variants
    }
    report["sum_tile_medians_seconds"] = totals
    report["aggregate_speedup"] = {
        variant: totals["gdal"] / elapsed for variant, elapsed in totals.items()
    }
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"aggregate_speedup": report["aggregate_speedup"]}), flush=True)


if __name__ == "__main__":
    main()
