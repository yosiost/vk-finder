import io

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from pipeline import download as dl
from pipeline.dem import DEM, climb_of, densify, download_tiles, haversine, tile_stem
from pipeline.disk import DiskGuardError
from pipeline.tiles import Tile

PX = 1 / 1200
NO_LIMITS = {"disk": {"min_free_gb": 0, "max_data_gb": 1}}


def surface(lat, lon):
    """A tilted plane, so any shift in position changes the elevation."""
    return 1000 + 3000 * (np.asarray(lon) - 7) + 5000 * (np.asarray(lat) - 45.5)


def write_tile(path, lon0, lat0):
    """A 1°x1° tile laid out like GLO-30: pixel centres start on the tile corner."""
    transform = from_origin(lon0 - PX / 2, lat0 + 1 + PX / 2, PX, PX)
    cols, rows = np.meshgrid(np.arange(1200), np.arange(1200))
    lons, lats = transform @ (cols + 0.5, rows + 0.5)
    with rasterio.open(
        path, "w", driver="GTiff", width=1200, height=1200, count=1, dtype="float32",
        crs="EPSG:4326", transform=transform,
    ) as ds:  # fmt: skip
        ds.write(surface(lats, lons).astype("float32"), 1)
    return path


def test_window_crossing_the_tile_edge_is_not_shifted(tmp_path):
    """The trail-router bug: the window starts west of the tile, so it must be clipped."""
    east = write_tile(tmp_path / "east.tif", 7, 45)
    dem = DEM([east], (6.995, 45.49, 7.02, 45.51))
    lats, lons = [45.5, 45.495, 45.505], [7.001, 7.01, 7.019]
    np.testing.assert_allclose(dem.sample(lats, lons), surface(lats, lons), atol=0.01)
    assert np.isnan(dem.sample([45.5], [6.997])).all()  # no data west of the only tile


def test_two_tiles_join_without_a_shift(tmp_path):
    paths = [write_tile(tmp_path / "w.tif", 6, 45), write_tile(tmp_path / "e.tif", 7, 45)]
    dem = DEM(paths, (6.99, 45.49, 7.01, 45.51))
    lons = [6.992, 6.9995, 7.0, 7.0005, 7.008]
    lats = [45.5] * len(lons)
    np.testing.assert_allclose(dem.sample(lats, lons), surface(lats, lons), atol=0.01)


def test_download_tiles_asks_only_for_the_bbox(monkeypatch, tmp_path):
    asked = []
    monkeypatch.setattr("pipeline.dem.download", lambda url, *a: asked.append(url) or True)
    download_tiles((6.8, 45.89, 6.92, 45.96), tmp_path)
    stem = tile_stem(Tile(45, 6))
    assert stem == "Copernicus_DSM_COG_10_N45_00_E006_00_DEM"
    assert asked == [f"https://copernicus-dem-30m.s3.amazonaws.com/{stem}/{stem}.tif"]


class FakeResponse(io.BytesIO):
    def __init__(self, body, length):
        super().__init__(body)
        self.headers = {} if length is None else {"Content-Length": str(length)}


@pytest.mark.parametrize("length", [None, 4 * 10**9, 2 * 10**9])
def test_download_refused_before_saving(monkeypatch, tmp_path, length):
    monkeypatch.setattr(dl.urllib.request, "urlopen", lambda *a, **k: FakeResponse(b"x", length))
    with pytest.raises(DiskGuardError):
        dl.download("https://example.invalid/f", tmp_path / "f", tmp_path, NO_LIMITS)
    assert not list(tmp_path.iterdir())


def test_download_saves_whole_files_only(monkeypatch, tmp_path):
    monkeypatch.setattr(dl.urllib.request, "urlopen", lambda *a, **k: FakeResponse(b"abc", 3))
    assert dl.download("https://example.invalid/f", tmp_path / "f", tmp_path, NO_LIMITS)
    assert (tmp_path / "f").read_bytes() == b"abc"
    monkeypatch.setattr(dl.urllib.request, "urlopen", lambda *a, **k: FakeResponse(b"ab", 3))
    with pytest.raises(OSError, match="incomplete"):
        dl.download("https://example.invalid/g", tmp_path / "g", tmp_path, NO_LIMITS)
    assert [p.name for p in tmp_path.iterdir()] == ["f"]


def test_climb_ignores_noise_and_counts_a_dip():
    assert climb_of([100, 101, 100, 101, 100, 101]) == (0, 0)
    ramp = np.concatenate([np.arange(0, 500, 5), np.arange(500, 420, -5), np.arange(420, 1001, 5)])
    gain, loss = climb_of(ramp)
    assert gain == pytest.approx(1080, abs=25)  # smoothing and hysteresis trim a little
    assert loss == pytest.approx(80, abs=15)  # smoothing rounds off sharp turns


def test_densify_spacing():
    points = densify([(45.0, 7.0), (45.001, 7.0)])
    assert points[0] == (45.0, 7.0) and points[-1] == pytest.approx((45.001, 7.0))
    assert max(haversine(*a, *b) for a, b in zip(points, points[1:], strict=False)) < 11.2
