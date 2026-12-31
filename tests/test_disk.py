from collections import namedtuple

import pytest

from pipeline import disk
from pipeline.config import load_rules
from pipeline.disk import GB, DiskGuardError, check_disk, dir_size

Usage = namedtuple("Usage", "total used free")


def fake_disk(monkeypatch, free_gb, data_gb):
    monkeypatch.setattr(disk.shutil, "disk_usage", lambda _: Usage(0, 0, int(free_gb * GB)))
    monkeypatch.setattr(disk, "dir_size", lambda _: int(data_gb * GB))


def test_refused_below_free_minimum(monkeypatch, tmp_path):
    fake_disk(monkeypatch, free_gb=15, data_gb=0)
    with pytest.raises(DiskGuardError, match=r"below the 20 GB minimum.*disk\.min_free_gb"):
        check_disk(1 * GB, tmp_path)


def test_refused_over_data_cap(monkeypatch, tmp_path):
    fake_disk(monkeypatch, free_gb=60, data_gb=9.5)
    with pytest.raises(DiskGuardError, match=r"over the 10 GB cap.*disk\.max_data_gb"):
        check_disk(1 * GB, tmp_path)


def test_allowed(monkeypatch, tmp_path):
    fake_disk(monkeypatch, free_gb=60, data_gb=2)
    check_disk(1 * GB, tmp_path)


def test_limits_come_from_rules(monkeypatch, tmp_path):
    fake_disk(monkeypatch, free_gb=15, data_gb=9.5)
    check_disk(1 * GB, tmp_path, {"disk": {"min_free_gb": 10, "max_data_gb": 12}})


def test_missing_data_dir(tmp_path):
    rules = {"disk": {"min_free_gb": 0, "max_data_gb": 1}}
    check_disk(1000, tmp_path / "data" / "dem", rules)


def test_dir_size_counts_nested_files(tmp_path):
    (tmp_path / "a").write_bytes(b"x" * 10)
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b").write_bytes(b"x" * 5)
    (tmp_path / "link").symlink_to(tmp_path / "a")
    assert dir_size(tmp_path) == 15
    assert dir_size(tmp_path / "nope") == 0


def test_shipped_disk_limits():
    assert load_rules()["disk"] == {"min_free_gb": 20, "max_data_gb": 10}
