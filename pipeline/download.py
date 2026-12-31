"""Guarded downloads: size is known and checked against the disk limits before any byte is saved."""

import shutil
import urllib.error
import urllib.request
from pathlib import Path

from pipeline.config import DATA_DIR
from pipeline.disk import GB, DiskGuardError, check_disk

MAX_FILE_BYTES = 3 * GB


def download(url: str, dest: Path, data_dir: Path = DATA_DIR, rules: dict | None = None) -> bool:
    """Save url to dest unless it is already there. Returns False if the server has no such file."""
    if dest.exists():
        return True
    request = urllib.request.Request(url, headers={"User-Agent": "vk-finder"})
    try:
        response = urllib.request.urlopen(request, timeout=60)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return False
        raise
    with response:
        length = response.headers.get("Content-Length")
        if length is None:
            raise DiskGuardError(f"Refused: {url} does not say how large it is.")
        size = int(length)
        if size > MAX_FILE_BYTES:
            raise DiskGuardError(
                f"Refused: {url} is {size / GB:.1f} GB, over {MAX_FILE_BYTES / GB:.0f} GB. "
                "Use a smaller regional extract."
            )
        check_disk(size, data_dir, rules)
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(dest.name + ".part")
        try:
            with open(part, "wb") as f:
                shutil.copyfileobj(response, f, 1 << 20)
            if part.stat().st_size != size:
                raise OSError(f"incomplete download of {url}")
            part.replace(dest)
        finally:
            part.unlink(missing_ok=True)
    return True
