import pytest
from pyproj import Geod

from pipeline.tiles import Tile, tiles_for_bbox

GEOD = Geod(ellps="WGS84")


@pytest.mark.parametrize(
    "tile, name",
    [(Tile(45, 6), "N45E006"), (Tile(-1, -1), "S01W001"), (Tile(0, 0), "N00E000")],
)
def test_names_round_trip(tile, name):
    assert tile.name == name
    assert Tile.from_name(name) == tile


def test_bad_names_and_corners():
    with pytest.raises(ValueError):
        Tile.from_name("45E006")
    with pytest.raises(ValueError):
        Tile(90, 0)


def test_bounds():
    assert Tile(45, 6).bounds == (6, 45, 7, 46)


@pytest.mark.parametrize("tile", [Tile(0, 6), Tile(45, 6), Tile(-46, -70), Tile(69, 20)])
def test_margin_is_at_least_5_km_on_every_side(tile):
    lon_min, lat_min, lon_max, lat_max = tile.buffered_bounds()
    w, s, e, n = tile.bounds
    gaps = [GEOD.inv(w, s, w, lat_min)[2], GEOD.inv(w, n, w, lat_max)[2]]
    for lat in (s, n):
        gaps += [GEOD.inv(w, lat, lon_min, lat)[2], GEOD.inv(e, lat, lon_max, lat)[2]]
    assert min(gaps) >= 5000
    assert max(gaps) < 5600  # and not much more


def test_tiles_for_bbox():
    assert tiles_for_bbox(6.8, 45.85, 7.05, 46.05) == [
        Tile(45, 6),
        Tile(45, 7),
        Tile(46, 6),
        Tile(46, 7),
    ]
    assert tiles_for_bbox(6, 45, 7, 46) == [Tile(45, 6)]
    with pytest.raises(ValueError):
        tiles_for_bbox(7, 45, 6, 46)
