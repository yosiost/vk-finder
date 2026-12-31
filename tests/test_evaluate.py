"""Recall against races, on synthetic courses running due north."""

import csv
import math

import pytest

from benchmarks.courses import RACES_CSV, Race, load_races, parse_track
from benchmarks.evaluate import covered, evaluate, explain, match, report
from benchmarks.osm_routes import is_vk_route
from pipeline.graph import build_graph
from pipeline.osm_extract import OsmData
from pipeline.search import find_candidates
from tests.test_search import LAT0, LON0, M_PER_DEG, RULES, ProfileDEM, at, road, trail


def pt(north, east=0.0):
    return (LAT0 + north / M_PER_DEG, LON0 + east / (M_PER_DEG * math.cos(math.radians(LAT0))))


COURSE = [[pt(0), pt(4000)]]
RACE = Race("synthetic", pt(0), pt(4000), "ok", course="x")


def path(share_until, finish_off=100.0):
    """Follows the course up to share_until metres, swings 500 m east, ends beside the finish."""
    return [pt(0), pt(share_until), pt(share_until, 500), pt(4000, 500), pt(4000, finish_off)]


# The table Yosi confirmed on issue #7.
@pytest.mark.parametrize(
    "vk, found",
    [
        (path(3150), True),  # 1: 80% covered
        (path(1950), True),  # 2: exactly 50% (1,950 m + the 50 m width)
        (path(1150), False),  # 3: 30%
        ([pt(0), pt(3600)], False),  # 4: finish 400 m off, 90% covered
    ],
)
def test_races_with_a_course_line(vk, found):
    assert (match(RACE, COURSE, [vk]) == 0) is found


def test_row_2_covers_exactly_half():
    assert covered(COURSE, [path(1950)]) == pytest.approx(0.5, abs=0.0005)


@pytest.mark.parametrize("start_off, found", [(600, True), (2500, False)])  # rows 5 and 6
def test_races_without_a_course_line(start_off, found):
    vk = [pt(0, start_off), pt(4000, 100)]
    assert (match(RACE, [], [vk]) == 0) is found


AREA = {"name": "a", "bbox": (6.9, 44.9, 7.1, 45.1), "paths": [[pt(0), pt(4000)]]}


def test_match_non_match_no_area_and_unverified():
    races = [
        RACE,
        Race("other top", pt(0, 2000), pt(4000, 2000), "ok"),
        Race("far away", (46.0, 8.0), (46.02, 8.0), "ok"),
        Race("no finish", pt(0), None, "unverified"),
        Race("doubtful", pt(0), pt(4000), "unverified"),
    ]
    results = evaluate(races, [AREA], lambda r, a: COURSE if r.course else [], lambda *_: "why")
    assert [r.verdict for r in results] == [
        "found", "miss", "not evaluated", "unverified", "unverified",
    ]  # fmt: skip
    assert results[1].note == "no course line: why"
    text = report(results)
    assert "Recall: 1/2 (50%)" in text
    assert "with course line: 1/1 (100%)" in text
    assert "without course line: 0/1 (0%)" in text


def why(profile, ways, race, course):
    dem = ProfileDEM(profile)
    data = OsmData(ways=ways)
    graph = build_graph(data, dem, RULES)
    return explain(race, course, graph, data, dem, RULES, find_candidates(graph, dem, RULES))


def test_miss_names_the_length_rule():
    race = Race("long", at(0), at(6500), "ok")
    note = why([(0, 1000), (6500, 1950)], [trail(1, 0, 6500), road()], race, [])
    assert "max_length_km: 6.50 km" in note
    assert "min_gain_m" not in note


def test_miss_with_no_trail():
    race = Race("off the map", pt(0, 3000), pt(4000, 3000), "ok", course="x")
    course = [[pt(0, 3000), pt(4000, 3000)]]
    note = why([(0, 1000), (4000, 2050)], [trail(1, 0, 4000), road()], race, course)
    assert note.startswith("no trail on the map (0%")


def test_miss_on_an_excluded_trail():
    race = Race("ferrata", at(0), at(4000), "ok", course="x")
    ways = [trail(1, 0, 4000, sac_scale="difficult_alpine_hiking"), trail(2, 0, 100), road()]
    note = why([(0, 1000), (4000, 2050)], ways, race, COURSE)
    assert note.startswith("surface/technicality") and "difficult_alpine_hiking" in note


def test_gpx_and_kml_tracks():
    gpx = '<gpx xmlns="g"><trk><trkseg><trkpt lat="1" lon="2"/><trkpt lat="3" lon="4"/>' \
        "</trkseg></trk></gpx>"
    kml = '<kml xmlns="k"><LineString><coordinates> 2,1,9 4,3,9 </coordinates></LineString></kml>'
    assert parse_track(gpx) == parse_track(kml) == [[(1.0, 2.0), (3.0, 4.0)]]


def test_route_names():
    assert is_vk_route({"route": "running", "name": "KV de Manigod"})
    assert is_vk_route({"route": "hiking", "name": "Kilomètre Vertical de Jarrier"})
    assert not is_vk_route({"route": "hiking", "name": "Tour du lac"})
    assert not is_vk_route({"route": "bicycle", "name": "Vertical"})


def test_weak_sources_stay_unverified():
    with open(RACES_CSV, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    strong = {"organiser GPX", "organiser KML", "race page", "OSM route"}
    weak = {"archive site", "Wikipedia", "news article", "federation calendar"}
    for row in rows:
        assert row["source"] in strong | weak, row["name"]
        if row["source"] in weak:
            assert row["status"] == "unverified", row["name"]
        if row["status"] == "unverified":
            assert row["note"], row["name"]  # why it is still unverified


def test_race_list():
    races = load_races()
    assert len(races) >= 30
    assert len({r.name for r in races}) == len(races)
    for race in races:
        assert race.url.startswith("https://")
        assert race.status in ("ok", "unverified")
        if race.status == "ok":
            assert race.start and race.finish
