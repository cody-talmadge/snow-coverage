from pathlib import Path
from zipfile import ZipFile

from snow_melt_static.download import extract_first_matching


def test_extract_first_matching_raster_from_zip(tmp_path: Path, monkeypatch) -> None:
    data_root = tmp_path / "data"
    monkeypatch.setattr("snow_melt_static.download.raw_static_dir", lambda: data_root / "raw" / "static")
    archive = tmp_path / "canopy.zip"
    with ZipFile(archive, "w") as zip_file:
        zip_file.writestr("metadata/readme.txt", "fixture")
        zip_file.writestr("rasters/canopy.tif", b"tif bytes")

    extracted = extract_first_matching(archive, "nlcd_tree_canopy_cover_conus")

    assert extracted == data_root / "raw" / "static" / "nlcd_tree_canopy_cover_conus" / "canopy" / "canopy.tif"
    assert extracted.read_bytes() == b"tif bytes"
