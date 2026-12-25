"""Bound the number of model windows in flight and serialize raster writes."""

import os
from concurrent.futures import ThreadPoolExecutor
from itertools import islice

from rasterio.windows import Window


def model_windows(width, height, size=512):
    for row in range(0, height, size):
        for col in range(0, width, size):
            yield Window(col, row, min(size, width - col), min(size, height - row))


def process_tiles(width, height, calculate, write):
    # A Cloud Run task has two CPUs. Keep only one batch of results in memory.
    workers = int(os.getenv("SNOW_MELT_TILE_WORKERS", "2"))
    if not 1 <= workers <= 4:
        raise ValueError("SNOW_MELT_TILE_WORKERS must be between 1 and 4")
    windows = model_windows(width, height)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        while batch := list(islice(windows, workers)):
            for window, result in zip(batch, pool.map(calculate, batch)):
                write(window, result)


def tiled_profile(profile):
    return profile | {
        "driver": "GTiff",
        "compress": "deflate",
        "tiled": True,
        "blockxsize": 512,
        "blockysize": 512,
        "BIGTIFF": "IF_SAFER",
    }
