from __future__ import annotations

from pathlib import Path

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.features import geometry_mask
from rasterio.merge import merge
from rasterio.transform import from_bounds
from rasterio.vrt import WarpedVRT
from rasterio.warp import reproject
from shapely.geometry import mapping

from snow_melt_static.regions import RegionConfig

NODATA_FLOAT = -9999.0
NODATA_BYTE = 255


def output_shape(region: RegionConfig) -> tuple[int, int]:
    minx, miny, maxx, maxy = region.model_bounds()
    width = round((maxx - minx) / region.grid_resolution_m)
    height = round((maxy - miny) / region.grid_resolution_m)
    return max(height, 1), max(width, 1)


def output_transform(region: RegionConfig):
    minx, miny, maxx, maxy = region.model_bounds()
    height, width = output_shape(region)
    return from_bounds(minx, miny, maxx, maxy, width, height)


def clip_reproject_raster(
    source_path: Path,
    output_path: Path,
    region: RegionConfig,
    *,
    dtype: str,
    nodata: float,
    resampling: Resampling,
    mask_geometry=None,
) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    height, width = output_shape(region)
    transform = output_transform(region)

    with rasterio.open(source_path) as source:
        profile = source.profile.copy()
        profile.update(
            driver="GTiff",
            crs=region.model_crs,
            transform=transform,
            width=width,
            height=height,
            count=1,
            dtype=dtype,
            nodata=nodata,
            compress="deflate",
        )
        with rasterio.open(output_path, "w", **profile) as dest:
            reproject(
                source=rasterio.band(source, 1),
                destination=rasterio.band(dest, 1),
                src_transform=source.transform,
                src_crs=source.crs,
                src_nodata=source.nodata,
                dst_transform=transform,
                dst_crs=region.model_crs,
                dst_nodata=nodata,
                resampling=resampling,
            )
    if mask_geometry is not None:
        mask = geometry_mask(
            [mapping(mask_geometry)],
            out_shape=(height, width),
            transform=transform,
            invert=False,
        )
        with rasterio.open(output_path, "r+") as dataset:
            data = dataset.read(1)
            data[mask] = nodata
            dataset.write(data, 1)
    return output_path


def clip_dem(source_path: Path, output_path: Path, region: RegionConfig, mask_geometry=None) -> Path:
    return clip_reproject_raster(
        source_path,
        output_path,
        region,
        dtype="float32",
        nodata=NODATA_FLOAT,
        resampling=Resampling.bilinear,
        mask_geometry=mask_geometry,
    )


def mosaic_rasters(source_paths: list[Path], output_path: Path) -> Path:
    if len(source_paths) == 1:
        return source_paths[0]

    output_path.parent.mkdir(parents=True, exist_ok=True)
    datasets = [rasterio.open(path) for path in source_paths]
    try:
        profile = datasets[0].profile.copy()
        profile.update(driver="GTiff", count=1, compress="deflate", BIGTIFF="YES")
        # Write bounded windows so multi-state 1-arc-second input does not
        # allocate the complete PNW mosaic in RAM before downsampling.
        merge(datasets, dst_path=output_path, mem_limit=64, dst_kwds=profile)
    finally:
        for dataset in datasets:
            dataset.close()
    return output_path


def clip_canopy(source_path: Path, output_path: Path, region: RegionConfig, mask_geometry=None) -> Path:
    output = clip_reproject_raster(
        source_path,
        output_path,
        region,
        dtype="uint8",
        nodata=NODATA_BYTE,
        resampling=Resampling.nearest,
        mask_geometry=mask_geometry,
    )
    with rasterio.open(output, "r+") as dataset:
        data = dataset.read(1)
        data = np.where(data > 100, NODATA_BYTE, data).astype("uint8")
        dataset.write(data, 1)
    return output


def raster_grid_signature(path: Path) -> dict[str, object]:
    with rasterio.open(path) as dataset:
        return {
            "crs": dataset.crs.to_string() if dataset.crs else None,
            "transform": tuple(round(value, 8) for value in dataset.transform),
            "width": dataset.width,
            "height": dataset.height,
            "nodata": dataset.nodata,
            "bounds": tuple(round(value, 3) for value in dataset.bounds),
        }


def raster_value_range(path: Path) -> tuple[float, float]:
    minimum, maximum = float("inf"), float("-inf")
    with rasterio.open(path) as dataset:
        for _, window in dataset.block_windows(1):
            data = dataset.read(1, window=window, masked=True)
            if data.count():
                minimum = min(minimum, float(data.min()))
                maximum = max(maximum, float(data.max()))
    if minimum > maximum:
        return float("nan"), float("nan")
    return minimum, maximum


def read_with_model_grid(source_path: Path, region: RegionConfig):
    with rasterio.open(source_path) as source, WarpedVRT(
        source,
        crs=region.model_crs,
        transform=output_transform(region),
        width=output_shape(region)[1],
        height=output_shape(region)[0],
    ) as vrt:
        return vrt.read(1, masked=True)
