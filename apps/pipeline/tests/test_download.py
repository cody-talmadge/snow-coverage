import ssl
from io import BytesIO
from pathlib import Path
from urllib.error import URLError
from zipfile import ZipFile

import pytest

from snow_melt_static.download import _download, extract_first_matching
from snow_melt_static.sources import SOURCES


@pytest.mark.parametrize("source", SOURCES.values(), ids=SOURCES.keys())
def test_download_uses_verified_tls_for_all_sources(source, monkeypatch, tmp_path: Path) -> None:
    seen: dict[str, object] = {}

    def fake_urlopen(url, timeout, context):
        seen.update(url=url, timeout=timeout, context=context)
        return BytesIO(b"downloaded data")

    monkeypatch.setattr("snow_melt_static.download.urlopen", fake_urlopen)
    target = tmp_path / "download.bin"

    _download(source.url, target)

    context = seen["context"]
    assert seen["url"] == source.url
    assert seen["timeout"] == 120
    assert isinstance(context, ssl.SSLContext)
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True
    assert target.read_bytes() == b"downloaded data"


def test_download_reports_tls_certificate_verification_failure(monkeypatch, tmp_path: Path) -> None:
    url = "https://example.test/data.zip"

    def fail_verification(url, timeout, context):
        raise URLError(ssl.SSLCertVerificationError("certificate verify failed"))

    monkeypatch.setattr("snow_melt_static.download.urlopen", fail_verification)

    with pytest.raises(RuntimeError, match="TLS certificate verification failed") as exc_info:
        _download(url, tmp_path / "download.bin")

    assert url in str(exc_info.value)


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
