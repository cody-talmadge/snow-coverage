"""Archived four-gather prototype for reproducible benchmark comparisons."""

import numpy as np
from rasterio.warp import Resampling, reproject

NODATA_FLOAT = -9999.0


def _bilinear_plan(
    source_shape,
    source_transform,
    source_crs,
    target_shape,
    target_transform,
    target_crs,
):
    """Build reusable bilinear gathers when both rasters share a north-up CRS."""
    if source_crs != target_crs:
        return None
    if any(
        value != 0
        for value in (
            source_transform.b,
            source_transform.d,
            target_transform.b,
            target_transform.d,
        )
    ):
        return None
    height, width = target_shape
    rows, columns = np.indices((height, width), dtype="float64")
    x = target_transform.c + (columns + 0.5) * target_transform.a
    y = target_transform.f + (rows + 0.5) * target_transform.e
    inverse = ~source_transform
    source_columns = (inverse.a * x + inverse.b * y + inverse.c) - 0.5
    source_rows = (inverse.d * x + inverse.e * y + inverse.f) - 0.5
    left = np.floor(source_columns).astype("intp")
    top = np.floor(source_rows).astype("intp")
    right = left + 1
    bottom = top + 1
    source_height, source_width = source_shape
    if (
        np.any(left < 0)
        or np.any(top < 0)
        or np.any(right >= source_width)
        or np.any(bottom >= source_height)
    ):
        return None
    column_fraction = source_columns - left
    row_fraction = source_rows - top
    weights = (
        ((1 - column_fraction) * (1 - row_fraction)).astype("float32"),
        (column_fraction * (1 - row_fraction)).astype("float32"),
        ((1 - column_fraction) * row_fraction).astype("float32"),
        (column_fraction * row_fraction).astype("float32"),
    )
    return (top, bottom, left, right, weights)


def _apply_bilinear_plan(field, plan):
    """Interpolate a fully supported source field with cached gather indices."""
    top, bottom, left, right, weights = plan
    samples = (
        field[top, left],
        field[top, right],
        field[bottom, left],
        field[bottom, right],
    )
    if any(
        np.any(~np.isfinite(sample) | (sample == NODATA_FLOAT)) for sample in samples
    ):
        return None
    result = samples[0] * weights[0]
    for sample, weight in zip(samples[1:], weights[1:], strict=True):
        result += sample * weight
    return result


def _forecast_tile(depth, elevation, valid, melt_factor, steps, config, transform, crs):
    frames = [depth]
    ratio = float(config["snow_to_liquid_ratio"])
    lapse = float(config["lapse_rate_c_per_km"])
    melt_rate = float(config["temperature_index_melt_mm_swe_per_c_day"])
    previous_temperature = previous_reference = None
    previous_grid = None
    bilinear_plans = {}

    def project(field, grid):
        # Use the entire source grid so edge pixels can interpolate across tile boundaries.
        result = np.full(elevation.shape, NODATA_FLOAT, dtype="float32")
        reproject(
            source=np.asarray(field, dtype="float32"),
            destination=result,
            src_transform=grid[0],
            src_crs=grid[1],
            src_nodata=NODATA_FLOAT,
            dst_transform=transform,
            dst_crs=crs,
            dst_nodata=NODATA_FLOAT,
            resampling=Resampling.bilinear,
        )
        return result

    for step in steps:
        grid = (step["weather_transform"], step["weather_crs"])
        temperature = step["temperature_c"]
        reference = step["weather_reference_elevation_m"]
        plan_key = (temperature.shape, tuple(grid[0]), str(grid[1]))
        if plan_key not in bilinear_plans:
            bilinear_plans[plan_key] = _bilinear_plan(
                temperature.shape, grid[0], grid[1], elevation.shape, transform, crs
            )
        plan = bilinear_plans[plan_key]

        if reference is not previous_reference or grid != previous_grid:
            reference_elevation = (
                _apply_bilinear_plan(reference, plan) if plan is not None else None
            )
            if reference_elevation is None:
                reference_elevation = project(reference, grid)
        if (
            temperature is not previous_temperature
            or reference is not previous_reference
            or grid != previous_grid
        ):
            projected = (
                _apply_bilinear_plan(temperature, plan) if plan is not None else None
            )
            if projected is None:
                projected = project(temperature, grid)
            weather_valid = (
                valid
                & np.isfinite(projected)
                & (projected != NODATA_FLOAT)
                & np.isfinite(reference_elevation)
                & (reference_elevation != NODATA_FLOAT)
                & np.isfinite(elevation)
            )
            local_temperature = np.full(depth.shape, NODATA_FLOAT, dtype="float32")
            local_temperature[weather_valid] = projected[weather_valid] - (
                lapse
                * (elevation[weather_valid] - reference_elevation[weather_valid])
                / 1000
            )
            previous_temperature, previous_reference, previous_grid = (
                temperature,
                reference,
                grid,
            )

        if not step.get("dry", False):
            precipitation = step["precipitation_mm"]
            precip = (
                _apply_bilinear_plan(precipitation, plan) if plan is not None else None
            )
            if precip is None:
                precip = project(precipitation, grid)
            snowfall = np.where(
                (local_temperature <= 0)
                & (local_temperature != NODATA_FLOAT)
                & (precip != NODATA_FLOAT),
                precip / 10 * ratio,
                0,
            )
            depth = depth + snowfall
        days = float(step["duration_hours"]) / 24
        melt = np.maximum(local_temperature, 0) * melt_rate * melt_factor * days / 10
        depth = np.where(
            valid, np.clip(depth - melt * ratio, 0, 1000), NODATA_FLOAT
        ).astype("float32")
        if step.get("emit_frame", True):
            frames.append(depth)
    return frames
