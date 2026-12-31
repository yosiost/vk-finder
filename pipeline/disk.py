"""Disk guards. Call check_disk() before every download or build step."""

import shutil
from pathlib import Path

from pipeline.config import DATA_DIR, load_rules

GB = 10**9


class DiskGuardError(RuntimeError):
    """A step was refused to protect the disk."""


def dir_size(path: Path) -> int:
    """Bytes in the files under path (0 if it does not exist). Symlinks are skipped."""
    total = 0
    for root, _dirs, files in path.walk():
        for name in files:
            file = root / name
            if not file.is_symlink():
                total += file.stat().st_size
    return total


def check_disk(new_bytes: int, data_dir: Path = DATA_DIR, rules: dict | None = None) -> None:
    """Raise DiskGuardError if a step that adds new_bytes to data_dir must not start."""
    limits = (rules or load_rules())["disk"]
    existing = data_dir
    while not existing.exists():  # data/ may not be created yet
        existing = existing.parent
    free = shutil.disk_usage(existing).free
    if free < limits["min_free_gb"] * GB:
        raise DiskGuardError(
            f"Refused: {free / GB:.1f} GB free, below the {limits['min_free_gb']} GB minimum. "
            "Free some disk space, or lower disk.min_free_gb in config/rules.yaml."
        )
    total = dir_size(data_dir) + new_bytes
    if total > limits["max_data_gb"] * GB:
        raise DiskGuardError(
            f"Refused: {data_dir.name}/ would reach {total / GB:.1f} GB, over the "
            f"{limits['max_data_gb']} GB cap. Delete files in {data_dir}, or raise "
            "disk.max_data_gb in config/rules.yaml."
        )
