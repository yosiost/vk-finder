"""Score table and dedupe examples from issue #3. Trails run north, as in test_search."""

import math
from types import SimpleNamespace

import pytest
from test_search import LAT0, LON0, M_PER_DEG, RULES, ProfileDEM, at, road, trail

from pipeline.dedupe import dedupe
from pipeline.graph import build_graph
from pipeline.osm_extract import OsmData, Way
from pipeline.score import score
from pipeline.search import find_candidates, find_vks


def east(north_m, east_m):
    return (at(north_m)[0], LON0 + east_m / (M_PER_DEG * math.cos(math.radians(LAT0))))


def vk(coords, length=4000, gain=1050, marked=1.0, graded=1.0, access=0):
    return SimpleNamespace(
        coords=coords, length_m=length, gain_m=gain,
        marked_share=marked, graded_share=graded, access_m=access,
    )  # fmt: skip


@pytest.mark.parametrize(
    "gain, length, marked, graded, access, expected",
    [
        (1000, 3000, 1, 1, 0, 83),
        (1000, 5000, 1, 1, 0, 49),
        (1000, 3000, 0, 0, 0, 48),
        (1000, 6000, 1, 1, 1500, 35),
        (1050, 2500, 0.5, 1, 750, 88),
    ],
)
def test_score_table(gain, length, marked, graded, access, expected):
    assert score(vk([], length, gain, marked, graded, access), RULES) == expected


def test_score_weights_add_up_to_100():
    assert sum(RULES["score"]["weights"].values()) == 100


MAIN = [at(0), at(4000)]


def test_80_percent_overlap_keeps_only_the_higher_score():
    other = [east(800, 800), at(800), at(4000)]  # 3.2 of its 4 km are on the main line
    better, worse = vk(MAIN, marked=1), vk(other, marked=0)
    assert [c for _, c in dedupe([worse, better], RULES)] == [better]


def test_20_percent_overlap_keeps_both():
    other = [east(0, 1000), east(3200, 1000), at(3200), at(4000)]  # 0.8 of 5 km shared
    assert len(dedupe([vk(MAIN), vk(other, length=5000)], RULES)) == 2


def test_overlap_under_summits_more_than_1_km_apart_keeps_both():
    further = [at(0), at(5200)]
    assert len(dedupe([vk(MAIN), vk(further, length=5200)], RULES)) == 2


def test_two_ascents_from_one_trailhead_are_both_found():
    """They share the bottom 800 m, then one swings 600 m east."""
    profile = [(0, 1000), (4000, 2050)]
    detour = Way(
        2,
        [(500, *at(500)), (11, *east(1000, 600)), (12, *east(3500, 600)), (4000, *at(4000))],
        {"highway": "path"},
    )
    ways = [trail(1, 0, 4000), detour, road()]
    dem = ProfileDEM(profile)
    graph = build_graph(OsmData(ways=ways), dem, RULES)
    # The first pass alone only knows the shorter one from the trailhead.
    assert not any(2 in c.way_ids for c in find_candidates(graph, dem, RULES) if c.start == 0)
    vks = [c for _, c in find_vks(graph, dem, RULES)]
    assert sorted(2 in c.way_ids for c in vks) == [False, True]


def test_marked_and_graded_shares_follow_the_tags():
    ways = [
        trail(1, 0, 1000, colour="red"),
        trail(2, 1000, 4000, sac_scale="mountain_hiking"),
        road(),
    ]
    dem = ProfileDEM([(0, 1000), (4000, 2050)])
    graph = build_graph(OsmData(ways=ways), dem, RULES)
    (c,) = [c for c in find_candidates(graph, dem, RULES) if c.start == 0]
    assert c.marked_share == pytest.approx(0.25, abs=0.01)
    assert c.graded_share == pytest.approx(0.75, abs=0.01)


@pytest.mark.parametrize("swing_m", [None, 700, 900])
def test_a_long_detour_does_not_drop_the_second_ascent(swing_m):
    """Two lines from one trailhead meet at 3.5 km; a long way on must not hide the second."""

    def way(way_id, *nodes):
        return Way(way_id, [(n, *pos) for n, pos in nodes], {"highway": "path"})

    junction, summit = (3500, at(3500)), (4000, at(4000))
    ways = [
        trail(1, 0, 3500),
        trail(2, 3500, 4000),
        # About 4.56 km from the same trailhead to the junction.
        way(3, (0, at(0)), (22, east(1000, 1160)), (23, east(2500, 1160)), junction),
        road(),
    ]
    if swing_m:
        ways.append(way(4, junction, (31, east(3600, swing_m)), (32, east(3900, swing_m)), summit))
    dem = ProfileDEM([(0, 1000), (4000, 2050)])
    graph = build_graph(OsmData(ways=ways), dem, RULES)
    vks = [c for _, c in find_vks(graph, dem, RULES)]
    assert sorted(3 in c.way_ids for c in vks) == [False, True]


@pytest.mark.parametrize("gain, expected", [(1000, 83), (999, 73), (950, 69)])
def test_under_official_gain_scores_lower(gain, expected):
    assert score(vk([], 3000, gain), RULES) == expected
