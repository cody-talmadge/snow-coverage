from __future__ import annotations

import json
import os
from pathlib import Path

import click

from snow_melt_static.download import download_to_cache, extract_first_matching
from snow_melt_static.forecast import publish_current_and_forecast
from snow_melt_static.manifest import (
    ManifestSource,
    base_manifest,
    checksum_file,
    read_manifest,
    utc_now,
    write_manifest,
)
from snow_melt_static.paths import processed_static_dir, raw_static_dir, runs_dir
from snow_melt_static.raster import (
    NODATA_BYTE,
    NODATA_FLOAT,
    clip_canopy,
    clip_dem,
    mosaic_rasters,
    raster_grid_signature,
    raster_value_range,
)
from snow_melt_static.regions import load_region
from snow_melt_static.snow import MODEL_VERSION, run_snow_model
from snow_melt_static.sources import SOURCES
from snow_melt_static.terrain import TERRAIN_OUTPUTS, derive_terrain
from snow_melt_static.transport import clip_transport


def _input_path(env_name: str, source_id: str, refresh: bool) -> Path:
    configured = os.environ.get(env_name)
    if configured:
        return Path(configured)
    return download_to_cache(SOURCES[source_id], refresh=refresh)


def _canopy_input_path(source_id: str, refresh: bool) -> Path:
    configured = os.environ.get("SNOW_MELT_CANOPY_PATH")
    if configured:
        return Path(configured)
    archive = download_to_cache(SOURCES[source_id], refresh=refresh)
    return extract_first_matching(archive, source_id, refresh=refresh)


def _dem_source_ids(source_id: str) -> list[str]:
    if source_id == "usgs_3dep_1_arcsec":
        return ["usgs_3dep_1_arcsec", "usgs_3dep_1_arcsec_n46w122"]
    return [source_id]


def _dem_input_path(source_id: str, refresh: bool) -> Path:
    configured = os.environ.get("SNOW_MELT_DEM_PATH")
    if configured:
        return Path(configured)
    source_ids = _dem_source_ids(source_id)
    paths = [download_to_cache(SOURCES[item], refresh=refresh) for item in source_ids]
    return mosaic_rasters(paths, raw_static_dir() / source_id / "mt_hood_dem_mosaic.tif")


def _source_record(source_id: str, output: Path, retrieval_timestamp: str) -> ManifestSource:
    source = SOURCES[source_id]
    return ManifestSource(
        source_id=source.id,
        source_url=source.url,
        retrieval_timestamp=retrieval_timestamp,
        source_timestamp=source.source_timestamp,
        checksum_sha256=checksum_file(output),
        license_attribution=source.license_attribution,
        native_crs=source.native_crs,
        native_resolution=source.native_resolution,
        clipped_output_path=str(output),
    )


@click.group()
def main() -> None:
    """Static pilot data ingestion tools."""


@main.command()
@click.option("--region", default="mt_hood", show_default=True)
@click.option("--refresh", is_flag=True, help="Re-download cacheable source files.")
def ingest(region: str, refresh: bool) -> None:
    config = load_region(region)
    out_dir = processed_static_dir(config.processed_slug)
    out_dir.mkdir(parents=True, exist_ok=True)

    dem_input = _dem_input_path(config.sources.dem, refresh)
    canopy_input = _canopy_input_path(config.sources.canopy, refresh)
    transport_input = _input_path("SNOW_MELT_TRANSPORT_PATH", config.sources.transport, refresh)

    retrieval_timestamp = utc_now()
    dem_output = clip_dem(dem_input, out_dir / "dem_30m.tif", config)
    canopy_output = clip_canopy(canopy_input, out_dir / "canopy_30m.tif", config)
    transport_output, preview_output, count = clip_transport(
        transport_input,
        out_dir / "transport.gpkg",
        out_dir / "transport_preview.geojson",
        config,
    )

    manifest = base_manifest(
        config,
        [
            *[
                _source_record(source_id, dem_output, retrieval_timestamp)
                for source_id in _dem_source_ids(config.sources.dem)
            ],
            _source_record(config.sources.canopy, canopy_output, retrieval_timestamp),
            _source_record(config.sources.transport, transport_output, retrieval_timestamp),
        ],
    )
    write_manifest(out_dir / "static_manifest.json", manifest)
    click.echo(f"Wrote {dem_output}")
    click.echo(f"Wrote {canopy_output}")
    click.echo(f"Wrote {transport_output} with {count} features")
    click.echo(f"Wrote {preview_output}")
    click.echo(f"Wrote {out_dir / 'static_manifest.json'}")


@main.command("derive-terrain")
@click.option("--region", default="mt_hood", show_default=True)
def derive_terrain_command(region: str) -> None:
    config = load_region(region)
    out_dir = processed_static_dir(config.processed_slug)
    dem = out_dir / "dem_30m.tif"
    canopy = out_dir / "canopy_30m.tif"
    if not dem.exists():
        raise click.ClickException(f"Missing DEM input: {dem}")
    if not canopy.exists():
        raise click.ClickException(f"Missing canopy input: {canopy}")

    outputs = derive_terrain(dem, out_dir)
    for output in outputs.values():
        click.echo(f"Wrote {output}")
    click.echo(f"Wrote {out_dir / 'terrain_manifest.json'}")


@main.command("run-snow")
@click.option("--region", default="mt_hood", show_default=True)
@click.option("--date", "run_date", type=click.DateTime(formats=["%Y-%m-%d"]))
@click.option("--snow-depth-path", type=click.Path(path_type=Path, exists=True))
@click.option("--swe-path", type=click.Path(path_type=Path, exists=True))
def run_snow_command(
    region: str, run_date: click.DateTime | None, snow_depth_path: Path | None, swe_path: Path | None
) -> None:
    config = load_region(region)
    if (snow_depth_path is None) != (swe_path is None):
        raise click.ClickException("--snow-depth-path and --swe-path must be provided together")
    try:
        out_dir = run_snow_model(
            config,
            requested_date=run_date.date() if run_date else None,
            snow_depth_path=snow_depth_path,
            swe_path=swe_path,
        )
    except (FileNotFoundError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"Wrote snow run {out_dir}")


@main.command()
@click.option("--region", default="mt_hood", show_default=True)
def validate(region: str) -> None:
    config = load_region(region)
    out_dir = processed_static_dir(config.processed_slug)
    dem = out_dir / "dem_30m.tif"
    canopy = out_dir / "canopy_30m.tif"
    transport = out_dir / "transport.gpkg"
    manifest_path = out_dir / "static_manifest.json"
    terrain_manifest = out_dir / "terrain_manifest.json"
    terrain_paths = [out_dir / filename for filename in TERRAIN_OUTPUTS.values()]
    for path in (
        dem,
        canopy,
        transport,
        out_dir / "transport_preview.geojson",
        manifest_path,
        terrain_manifest,
        *terrain_paths,
    ):
        if not path.exists():
            raise click.ClickException(f"Missing processed output: {path}")

    dem_sig = raster_grid_signature(dem)
    canopy_sig = raster_grid_signature(canopy)
    for key in ("crs", "transform", "width", "height", "bounds"):
        if dem_sig[key] != canopy_sig[key]:
            raise click.ClickException(f"Raster grid mismatch for {key}")
    if dem_sig["crs"] != config.model_crs:
        raise click.ClickException(f"DEM CRS is {dem_sig['crs']}, expected {config.model_crs}")
    if dem_sig["nodata"] != NODATA_FLOAT:
        raise click.ClickException("DEM nodata policy mismatch")
    if canopy_sig["nodata"] != NODATA_BYTE:
        raise click.ClickException("Canopy nodata policy mismatch")

    canopy_min, canopy_max = raster_value_range(canopy)
    if canopy_min < 0 or canopy_max > 100:
        raise click.ClickException(f"Canopy values outside 0-100: {canopy_min}..{canopy_max}")

    expected_ranges = {
        "elevation_30m.tif": (-500.0, 5000.0),
        "slope_degrees_30m.tif": (0.0, 90.0),
        "aspect_degrees_30m.tif": (0.0, 360.0),
        "northness_30m.tif": (-1.0, 1.0),
        "southness_30m.tif": (-1.0, 1.0),
        "solar_exposure_30m.tif": (0.0, 1.0),
    }
    for terrain_path in terrain_paths:
        terrain_sig = raster_grid_signature(terrain_path)
        for key in ("crs", "transform", "width", "height", "bounds"):
            if dem_sig[key] != terrain_sig[key]:
                raise click.ClickException(f"Terrain grid mismatch for {terrain_path.name}: {key}")
        if terrain_sig["nodata"] != NODATA_FLOAT:
            raise click.ClickException(f"Terrain nodata policy mismatch: {terrain_path.name}")
        value_min, value_max = raster_value_range(terrain_path)
        expected_min, expected_max = expected_ranges[terrain_path.name]
        if value_min < expected_min or value_max > expected_max:
            raise click.ClickException(
                f"Terrain values outside expected range for {terrain_path.name}: "
                f"{value_min}..{value_max}"
            )

    read_manifest(manifest_path)
    json.loads(terrain_manifest.read_text(encoding="utf-8"))
    _validate_latest_snow_run(config)
    click.echo("Static outputs are valid.")


@main.command("publish-sequence")
@click.option("--region", default="mt_hood", show_default=True)
def publish_sequence_command(region: str) -> None:
    """Build, validate, and promote one current plus forecast sequence."""
    config = load_region(region)
    try:
        published = publish_current_and_forecast(config)
    except (FileNotFoundError, ValueError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(json.dumps(published, indent=2))


@main.command("manifest")
@click.option("--region", default="mt_hood", show_default=True)
def show_manifest(region: str) -> None:
    config = load_region(region)
    manifest_path = processed_static_dir(config.processed_slug) / "static_manifest.json"
    if not manifest_path.exists():
        raise click.ClickException(f"Missing manifest: {manifest_path}")
    click.echo(read_manifest(manifest_path).model_dump_json(indent=2))


def _validate_latest_snow_run(config) -> None:
    run_root = runs_dir(config.processed_slug)
    publication_path = run_root / "latest-publication.json"
    latest_path = run_root / "latest.json"
    if publication_path.exists():
        latest = json.loads(publication_path.read_text(encoding="utf-8"))
        manifest_path = Path(latest["current_manifest_path"])
    elif latest_path.exists():
        latest = json.loads(latest_path.read_text(encoding="utf-8"))
        manifest_path = Path(latest["run_manifest_path"])
    else:
        return
    if not manifest_path.exists():
        raise click.ClickException(f"Latest snow manifest is missing: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("model_version") != MODEL_VERSION:
        raise click.ClickException(f"Unexpected snow model version: {manifest.get('model_version')}")
    threshold = manifest.get("binary_threshold")
    if not isinstance(threshold, (int, float)) or not 0 <= threshold <= 1:
        raise click.ClickException("Snow binary threshold is invalid")
    if not manifest.get("model_config_version") or not manifest.get("model_config"):
        raise click.ClickException("Snow model configuration snapshot is missing")
    if not manifest.get("run_timestamp"):
        raise click.ClickException("Snow run timestamp is missing")
    if not manifest.get("sources"):
        raise click.ClickException("Snow source metadata is missing")

    dem = processed_static_dir(config.processed_slug) / "dem_30m.tif"
    dem_sig = raster_grid_signature(dem)
    run_dir = manifest_path.parent
    expected = {
        "snow_depth_baseline_30m.tif": NODATA_FLOAT,
        "snow_depth_modeled_30m.tif": NODATA_FLOAT,
        "swe_baseline_30m.tif": NODATA_FLOAT,
        "snow_probability_30m.tif": NODATA_FLOAT,
        "snow_binary_30m.tif": NODATA_BYTE,
        "model_drivers_30m.tif": NODATA_FLOAT,
    }
    if "snow_depth_snodas" in manifest.get("outputs", {}):
        expected["snow_depth_snodas_30m.tif"] = NODATA_FLOAT
    for filename, nodata in expected.items():
        path = run_dir / filename
        if not path.exists():
            raise click.ClickException(f"Missing snow run output: {path}")
        sig = raster_grid_signature(path)
        for key in ("crs", "transform", "width", "height", "bounds"):
            if dem_sig[key] != sig[key]:
                raise click.ClickException(f"Snow run grid mismatch for {filename}: {key}")
        if sig["nodata"] != nodata:
            raise click.ClickException(f"Snow nodata policy mismatch for {filename}")

    probability_min, probability_max = raster_value_range(run_dir / "snow_probability_30m.tif")
    if probability_min < 0 or probability_max > 1:
        raise click.ClickException(f"Snow probability outside 0..1: {probability_min}..{probability_max}")

    import rasterio

    with rasterio.open(run_dir / "snow_binary_30m.tif") as dataset:
        values = dataset.read(1)
        valid = values[values != NODATA_BYTE]
        if valid.size and not set(valid.tolist()).issubset({0, 1}):
            raise click.ClickException("Snow binary output contains values outside 0, 1, 255")
