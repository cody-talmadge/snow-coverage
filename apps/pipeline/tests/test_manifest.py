from pathlib import Path

from snow_melt_static.manifest import (
    ManifestSource,
    StaticManifest,
    checksum_file,
    read_manifest,
    write_manifest,
)


def test_checksum_file_records_sha256(tmp_path: Path) -> None:
    path = tmp_path / "sample.bin"
    path.write_bytes(b"snow-melt")

    assert checksum_file(path) == "07672c1264a4ab537d0c75ef0bf11d12b8b0998d4ff492706506b4f709a9785c"


def test_manifest_round_trip_validates_schema(tmp_path: Path) -> None:
    manifest = StaticManifest(
        region_id="mt_hood",
        pilot_bounds=(-122.45, 45.18, -121.25, 45.82),
        pilot_bounds_crs="EPSG:4326",
        model_crs="EPSG:32610",
        grid_resolution_m=30,
        generated_timestamp="2026-04-23T00:00:00Z",
        sources=[
            ManifestSource(
                source_id="fixture",
                source_url="https://example.test/source.tif",
                retrieval_timestamp="2026-04-23T00:00:00Z",
                source_timestamp=None,
                checksum_sha256="abc",
                license_attribution="fixture",
                native_crs="EPSG:4326",
                native_resolution="30 m",
                clipped_output_path="data/processed/static/mt_hood/dem_30m.tif",
            )
        ],
    )

    path = tmp_path / "static_manifest.json"
    write_manifest(path, manifest)

    assert read_manifest(path) == manifest
