from __future__ import annotations

import shutil
import ssl
import time
from collections.abc import Iterable
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen
from zipfile import ZipFile

import certifi

from snow_melt_static.paths import cache_dir, raw_static_dir
from snow_melt_static.sources import StaticSource


def download_to_cache(source: StaticSource, filename: str | None = None, refresh: bool = False) -> Path:
    target = cache_dir() / (filename or Path(source.url).name)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and not refresh:
        return target
    _download(source.url, target)
    return target


def _download(url: str, target: Path) -> None:
    context = ssl.create_default_context(cafile=certifi.where())
    temporary = target.with_name(f".{target.name}.part")
    for attempt in range(4):
        try:
            with urlopen(url, timeout=120, context=context) as response, temporary.open("wb") as handle:
                shutil.copyfileobj(response, handle)
            temporary.replace(target)
            return
        except URLError as exc:
            temporary.unlink(missing_ok=True)
            if isinstance(exc.reason, ssl.SSLCertVerificationError):
                raise RuntimeError(  # noqa: TRY004 - certificate failures are runtime network errors.
                    f"TLS certificate verification failed for {url}: {exc.reason}"
                ) from exc
            if attempt == 3:
                raise
        except TimeoutError:
            temporary.unlink(missing_ok=True)
            if attempt == 3:
                raise
        time.sleep(2**attempt)


def extract_first_matching(
    archive_path: Path,
    source_id: str,
    suffixes: Iterable[str] = (".tif", ".tiff"),
    refresh: bool = False,
) -> Path:
    output_dir = raw_static_dir() / source_id / archive_path.stem
    output_dir.mkdir(parents=True, exist_ok=True)
    suffixes = tuple(suffix.lower() for suffix in suffixes)

    with ZipFile(archive_path) as archive:
        members = [
            name
            for name in archive.namelist()
            if not name.endswith("/") and Path(name).suffix.lower() in suffixes
        ]
        if not members:
            raise FileNotFoundError(f"No raster file found in {archive_path}")
        member = members[0]
        target = output_dir / Path(member).name
        if target.exists() and not refresh:
            return target
        with archive.open(member) as source, target.open("wb") as dest:
            shutil.copyfileobj(source, dest)
        return target
