from __future__ import annotations

import gzip
import io
import json
import tarfile
from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import from_origin

from snow_melt_static.raster import NODATA_BYTE, NODATA_FLOAT, raster_grid_signature
from snow_melt_static.regions import RegionConfig, StaticSources
from snow_melt_static.snow import (
    MODEL_VERSION,
    _extract_snodas_product,
    download_latest_nohrsc,
    run_snow_model,
)


def test_snow_run_writes_expected_outputs(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("snow_melt_static.paths.project_root", lambda: tmp_path)
    region = RegionConfig(
        id="mt_hood",
        name="Mt. Hood pilot area",
        bounds=(-121.9, 45.2, -121.6, 45.5),
        model_crs="EPSG:32610",
        grid_resolution_m=30,
        sources=StaticSources(dem="dem", canopy="canopy", transport="transport"),
    )
    static_dir = tmp_path / "data" / "processed" / "static" / "mt_hood"
    static_dir.mkdir(parents=True)
    transform = from_origin(500000, 5000000, 30, 30)
    profile = {
        "driver": "GTiff",
        "height": 4,
        "width": 4,
        "count": 1,
        "crs": "EPSG:32610",
        "transform": transform,
        "dtype": "float32",
        "nodata": NODATA_FLOAT,
    }
    elevation = np.array(
        [[1200, 1400, 1600, 1800], [1200, 1400, 1600, 1800], [1200, 1400, 1600, 1800], [1200, 1400, 1600, 1800]],
        dtype="float32",
    )
    _write(static_dir / "dem_30m.tif", profile, elevation)
    _write(static_dir / "elevation_30m.tif", profile, elevation)
    _write(static_dir / "northness_30m.tif", profile, np.full((4, 4), 0.8, dtype="float32"))
    _write(static_dir / "southness_30m.tif", profile, np.full((4, 4), -0.8, dtype="float32"))
    _write(static_dir / "solar_exposure_30m.tif", profile, np.full((4, 4), 0.2, dtype="float32"))
    canopy_profile = profile | {"dtype": "uint8", "nodata": NODATA_BYTE}
    _write(static_dir / "canopy_30m.tif", canopy_profile, np.full((4, 4), 20, dtype="uint8"))
    depth = tmp_path / "depth.tif"
    swe = tmp_path / "swe.tif"
    _write(depth, profile, np.array([[0, 5, 15, 35]] * 4, dtype="float32"))
    _write(swe, profile, np.array([[0, 1, 4, 10]] * 4, dtype="float32"))

    run_dir = run_snow_model(region, snow_depth_path=depth, swe_path=swe)

    manifest = json.loads((run_dir / "run_manifest.json").read_text(encoding="utf-8"))
    assert manifest["model_version"] == MODEL_VERSION
    assert all(source["source_timestamp"] is None for source in manifest["sources"])
    assert (tmp_path / "data" / "runs" / "mt_hood" / "latest.json").exists()
    dem_sig = raster_grid_signature(static_dir / "dem_30m.tif")
    for filename in (
        "snow_depth_baseline_30m.tif",
        "snow_depth_modeled_30m.tif",
        "swe_baseline_30m.tif",
        "snow_probability_30m.tif",
        "snow_binary_30m.tif",
        "model_drivers_30m.tif",
    ):
        sig = raster_grid_signature(run_dir / filename)
        assert sig["crs"] == dem_sig["crs"]
        assert sig["transform"] == dem_sig["transform"]
        assert sig["width"] == dem_sig["width"]
        assert sig["height"] == dem_sig["height"]
    with rasterio.open(run_dir / "snow_probability_30m.tif") as dataset:
        probability = dataset.read(1)
        assert np.nanmin(probability) >= 0
        assert np.nanmax(probability) <= 1
        assert probability[0, 3] > probability[0, 1]
    with rasterio.open(run_dir / "snow_depth_modeled_30m.tif") as dataset:
        modeled_depth = dataset.read(1)
        assert modeled_depth[0, 3] > modeled_depth[0, 1]
    with rasterio.open(run_dir / "snow_depth_baseline_30m.tif") as dataset:
        baseline_depth = dataset.read(1)
        assert baseline_depth[0, 2] == 20
        assert np.all(modeled_depth <= baseline_depth)
    with rasterio.open(run_dir / "model_drivers_30m.tif") as dataset:
        drivers = dict(zip(dataset.descriptions, dataset.read()))
        assert np.all(drivers["elevation_factor"] == 0)
        assert np.all(drivers["aspect_factor"] == 0)
    with rasterio.open(run_dir / "snow_binary_30m.tif") as dataset:
        values = set(dataset.read(1).ravel().tolist())
        assert values <= {0, 1, NODATA_BYTE}

    archive_url = "https://example.org/SNODAS_20260426.tar"
    monkeypatch.setattr(
        "snow_melt_static.snow.download_latest_nohrsc",
        lambda region, timestamp: (depth, swe, "2026-04-26T06:00:00Z", archive_url),
    )
    remote_dir = run_snow_model(region)
    remote_manifest = json.loads((remote_dir / "run_manifest.json").read_text(encoding="utf-8"))
    assert remote_manifest["source_mode"] == "nsidc-snodas-latest"
    assert all(source["source_timestamp"] == "2026-04-26T06:00:00Z" for source in remote_manifest["sources"])
    assert all(source["url"] == archive_url for source in remote_manifest["sources"])


def test_download_records_archive_date_and_url(tmp_path: Path, monkeypatch) -> None:
    archive_url = "https://example.org/SNODAS_20260426.tar"
    monkeypatch.setattr("snow_melt_static.snow._latest_snodas_archive_url", lambda: (archive_url, "20260426"))
    monkeypatch.setattr("snow_melt_static.snow.cache_dir", lambda: tmp_path)
    monkeypatch.setattr("snow_melt_static.snow._archive_validator", lambda url: None)
    monkeypatch.setattr("snow_melt_static.snow._download_file", lambda url, path: path.touch())
    monkeypatch.setattr(
        "snow_melt_static.snow._extract_snodas_products",
        lambda archive, out_dir: (out_dir / "depth.tif", out_dir / "swe.tif"),
    )

    _, _, source_timestamp, source_url = download_latest_nohrsc(None, "2026-04-27T00:00:00Z")

    assert source_timestamp == "2026-04-26T06:00:00Z"
    assert source_url == archive_url


def test_extract_snodas_product_reads_big_endian_values(tmp_path: Path) -> None:
    archive_path = tmp_path / "SNODAS_fixture.tar"
    code = "us_ssmv11036tS__T0001TTNATS"
    txt_name = f"{code}2026042605HP001.txt.gz"
    dat_name = f"{code}2026042605HP001.dat.gz"
    header = (
        "Number of rows: 2\n"
        "Number of columns: 2\n"
        "No data value: -9999\n"
        "Minimum x-axis coordinate: -122.0\n"
        "Maximum x-axis coordinate: -121.0\n"
        "Minimum y-axis coordinate: 45.0\n"
        "Maximum y-axis coordinate: 46.0"
    )
    values = np.array([[0, 1000], [2500, -9999]], dtype=">i2")
    with tarfile.open(archive_path, "w") as archive:
        _add_tar_member(archive, txt_name, gzip.compress(header.encode("utf-8")))
        _add_tar_member(archive, dat_name, gzip.compress(values.tobytes()))

    output_path = _extract_snodas_product(archive_path, tmp_path, code, "snow_depth_snodas.tif")

    with rasterio.open(output_path) as dataset:
        data = dataset.read(1)
    assert data[0, 1] == 100
    assert data[1, 0] == 250
    assert data[1, 1] == NODATA_FLOAT


def _write(path: Path, profile: dict, data: np.ndarray) -> None:
    with rasterio.open(path, "w", **profile) as dataset:
        dataset.write(data, 1)


def _add_tar_member(archive: tarfile.TarFile, name: str, data: bytes) -> None:
    info = tarfile.TarInfo(name)
    info.size = len(data)
    archive.addfile(info, io.BytesIO(data))
