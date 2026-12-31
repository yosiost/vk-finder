"""Synthetic trails running due north: the elevation depends only on the distance from the start."""

import math

import numpy as np
import pytest

from pipeline.config import load_rules
from pipeline.graph import build_graph, is_trail
from pipeline.osm_extract import OsmData, Way
from pipeline.search import find_candidates

LAT0, LON0 = 45.0, 7.0
M_PER_DEG = math.radians(1) * 6371000.0
RULES = load_rules()


def at(metres):
    return (LAT0 + metres / M_PER_DEG, LON0)


class ProfileDEM:
    def __init__(self, profile):
        self.xs, self.zs = zip(*profile, strict=True)

    def sample(self, lats, lons):
        return np.interp((np.asarray(lats) - LAT0) * M_PER_DEG, self.xs, self.zs)


def trail(way_id, first, last, **tags):
    """A way along the line from `first` to `last` metres, with a node every 500 m."""
    marks = sorted({first, last, *range(first - first % 500 + 500, last, 500)})
    return Way(way_id, [(m, *at(m)) for m in marks], {"highway": "path", **tags})


def road(way_id=900):
    """A road touching the trail at 0 m."""
    return Way(way_id, [(0, *at(0)), (-1, LAT0, LON0 + 0.001)], {"highway": "residential"})


def run(profile, ways, rules=RULES, parking=()):
    dem = ProfileDEM(profile)
    graph = build_graph(OsmData(ways=ways, parking=list(parking)), dem, rules)
    return find_candidates(graph, dem, rules)


def relaxed(**vk):
    return {**RULES, "vk": {**RULES["vk"], **vk}}


GOOD = [(0, 1000), (2000, 1500), (2200, 1470), (4200, 2050)]  # 30 m dip


def test_1050_m_in_4_2_km_with_30_m_descent_is_a_candidate():
    # Neighbouring start nodes also qualify; dedupe is issue #3.
    (c,) = [c for c in run(GOOD, [trail(1, 0, 4200), road()]) if c.start == 0]
    assert c.length_m == pytest.approx(4200, abs=5)
    assert c.gain_m == pytest.approx(1080, abs=25)
    assert c.descent_m == pytest.approx(30, abs=7)
    assert c.top_ele == pytest.approx(2050, abs=1)
    assert c.access_m == 0
    assert c.coords[0] == pytest.approx(at(0)) and c.coords[-1] == pytest.approx(at(4200))
    assert c.official_length is True


def test_1050_m_in_6_km_is_a_candidate_without_official_length():
    profile, ways = [(0, 1000), (6000, 2050)], [trail(1, 0, 6000), road()]
    (c,) = [c for c in run(profile, ways) if c.start == 0]
    assert c.length_m == pytest.approx(6000, abs=5)
    assert c.official_length is False


def test_1000_m_in_6_3_km_is_rejected_for_length():
    profile, ways = [(0, 1000), (6300, 2000)], [trail(1, 0, 6300), road()]
    assert not [c for c in run(profile, ways) if c.start == 0]
    longer = run(profile, ways, relaxed(max_length_km=6.5))
    assert [c for c in longer if c.start == 0]  # only the length rejects it


@pytest.mark.parametrize("metres, official", [(4990, True), (5010, False)])
def test_official_length_limit_is_5_km(metres, official):
    profile, ways = [(0, 1000), (metres, 2050)], [trail(1, 0, metres), road()]
    (c,) = [c for c in run(profile, ways) if c.start == 0]
    assert c.official_length is official


def test_an_80_m_dip_is_rejected():
    profile = [(0, 1000), (2000, 1500), (2300, 1420), (4200, 2020)]
    ways = [trail(1, 0, 4200), road()]
    assert run(profile, ways) == []
    assert run(profile, ways, relaxed(max_descent_m=100))


def test_top_above_the_limit_is_rejected():
    profile, ways = [(0, 2850), (4200, 3900)], [trail(1, 0, 4200), road()]
    assert run(profile, ways) == []
    assert run(profile, ways, relaxed(max_top_elevation_m=4000))


def test_a_demanding_alpine_segment_is_rejected():
    def ways(**tags):
        return [trail(1, 0, 2000), trail(2, 2000, 2500, **tags), trail(3, 2500, 4200), road()]

    assert run(GOOD, ways(sac_scale="demanding_alpine_hiking")) == []
    assert run(GOOD, ways(sac_scale="mountain_hiking"))


def test_start_must_be_near_a_road_or_parking():
    profile, way = [(0, 1000), (4000, 2040)], trail(1, 0, 4000)
    assert run(profile, [way]) == []
    assert run(profile, [way], parking=[at(0)])
    assert run(profile, [way], parking=[(LAT0, LON0 + 0.01)]) == []  # too far to snap


def test_vk_starting_and_ending_between_junctions():
    """One long way over a summit: both ends of the VK lie inside it."""
    profile = [(0, 1000), (1000, 1000), (4600, 2060), (6000, 1600)]
    found = run(profile, [trail(1, 0, 6000)], parking=[at(1000)])
    assert found
    best = min(found, key=lambda c: c.length_m)
    assert best.top_ele == pytest.approx(2060, abs=20)
    assert best.length_m < 3700


def test_a_short_dipping_path_does_not_hide_a_longer_smooth_one():
    """Two branches between 2,000 m and 2,500 m: the short one dips, the long one does not."""
    profile = [(0, 1000), (2000, 1500), (2250, 1420), (2500, 1560), (4500, 2100)]

    class TwoBranches(ProfileDEM):
        def sample(self, lats, lons):
            z = super().sample(lats, lons)
            metres = (np.asarray(lats) - LAT0) * M_PER_DEG
            smooth = np.interp(metres, [2000, 2500], [1500, 1560])
            on_detour = np.asarray(lons) > LON0 + 1e-6
            return np.where(on_detour & (metres >= 2000) & (metres <= 2500), smooth, z)

    detour = Way(
        2,
        [(2000, *at(2000)), (7, at(2250)[0], LON0 + 0.003), (2500, *at(2500))],
        {"highway": "path"},
    )
    ways = [trail(1, 0, 4500), detour, road()]
    dem = TwoBranches(profile)
    graph = build_graph(OsmData(ways=ways), dem, RULES)
    (c,) = [c for c in find_candidates(graph, dem, RULES) if c.start == 0]
    assert 2 in c.way_ids
    assert c.descent_m < 10


def test_graph_edges_have_climb_both_ways():
    dem = ProfileDEM([(0, 1000), (150, 1060)])
    graph = build_graph(OsmData(ways=[trail(1, 0, 150)]), dem, RULES)
    (there,), (back,) = graph.adj[0], graph.adj[150]
    assert there.up == back.down == pytest.approx(60, abs=6)
    assert there.down == back.up == 0


def test_bbox_clips_ways():
    dem = ProfileDEM([(0, 1000), (2000, 1500)])
    south, _ = at(400)
    north, _ = at(1600)
    bbox = (LON0 - 1, south, LON0 + 1, north)
    graph = build_graph(OsmData(ways=[trail(1, 0, 2000)]), dem, RULES, bbox)
    assert all(south <= lat <= north for lat, _, _ in graph.nodes.values())
    assert graph.nodes


@pytest.mark.parametrize(
    "tags, usable",
    [
        ({"highway": "path"}, True),
        ({"highway": "steps"}, True),
        ({"highway": "cycleway"}, False),
        ({"highway": "path", "sac_scale": "alpine_hiking"}, True),
        ({"highway": "path", "sac_scale": "difficult_alpine_hiking"}, False),
        ({"highway": "path", "via_ferrata_scale": "2"}, False),
        ({"highway": "path", "sport": "climbing"}, False),
        ({"highway": "path", "access": "private"}, False),
        ({"highway": "path", "access": "private", "foot": "yes"}, True),
        ({"highway": "path", "foot": "no"}, False),
    ],
)
def test_is_trail(tags, usable):
    assert is_trail(tags, RULES["vk"]) is usable


@pytest.mark.parametrize("top, listed", [(1901, True), (1899, False)])
def test_gain_from_900_m_is_listed(top, listed):
    found = run([(0, 1000), (4000, top)], [trail(1, 0, 4000), road()])
    assert any(c.start == 0 for c in found) is listed


@pytest.mark.parametrize("top, official", [(1995, False), (2005, True)])
def test_official_gain_from_1000_m(top, official):
    (c,) = [c for c in run([(0, 1000), (4000, top)], [trail(1, 0, 4000), road()]) if c.start == 0]
    assert c.official_gain is official


@pytest.mark.parametrize("east_m, finish", [(None, False), (80, True), (150, False)])
def test_a_mapped_endpoint_below_a_summit_can_be_a_finish(east_m, finish):
    """The trail climbs on past 4,000 m, so that spot is no local summit."""
    profile = [(0, 1000), (4000, 1980), (5000, 2200)]
    ends = []
    if east_m:
        ends.append((at(4000)[0], LON0 + east_m / (M_PER_DEG * np.cos(np.radians(LAT0)))))
    dem = ProfileDEM(profile)
    data = OsmData(ways=[trail(1, 0, 5000), road()], endpoints=ends)
    found = find_candidates(build_graph(data, dem, RULES), dem, RULES)
    lat = at(4000)[0]
    assert any(c.coords[-1][0] == pytest.approx(lat) for c in found) is finish
