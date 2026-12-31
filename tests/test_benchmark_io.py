"""Course downloads, built areas and `vk evaluate`, with temporary directories and no network."""

import io
import json
import urllib.error

import pytest
from typer.testing import CliRunner

from benchmarks import courses
from benchmarks.courses import Race, load_course
from benchmarks.evaluate import evaluate, load_areas
from pipeline import cli
from pipeline.osm_extract import OsmData
from tests.test_evaluate import AREA, COURSE, RACE, why
from tests.test_search import LAT0, LON0, ProfileDEM, at, road, trail

GPX = (
    b'<gpx xmlns="g"><trk><trkseg><trkpt lat="45.0" lon="7.0"/>'
    b'<trkpt lat="45.01" lon="7.0"/></trkseg></trk></gpx>'
)
URL = "https://example.org/course.gpx"


def serve(monkeypatch, body):
    def urlopen(request, timeout):
        if isinstance(body, Exception):
            raise body
        return io.BytesIO(body)

    monkeypatch.setattr(courses.urllib.request, "urlopen", urlopen)


def test_load_course_caches_a_track(tmp_path, monkeypatch):
    serve(monkeypatch, GPX)
    lines = load_course(URL, data_dir=tmp_path)
    assert lines == [[(45.0, 7.0), (45.01, 7.0)]]
    serve(monkeypatch, urllib.error.URLError("offline"))
    assert load_course(URL, data_dir=tmp_path) == lines


@pytest.mark.parametrize(
    "body",
    [
        b"<!DOCTYPE html><html><body>Checking your browser<br></body></html>",  # not XML
        b"<html><body>Not found</body></html>",  # XML without a track
    ],
)
def test_a_page_that_is_not_a_track_is_not_cached(tmp_path, monkeypatch, body):
    serve(monkeypatch, body)
    with pytest.raises(ValueError):
        load_course(URL, data_dir=tmp_path)
    assert not list(tmp_path.rglob("*.xml"))


def test_one_failing_course_does_not_stop_the_report(tmp_path, monkeypatch):
    serve(monkeypatch, urllib.error.URLError("offline"))
    broken = Race("broken", RACE.start, RACE.finish, "ok", course=URL)

    def course_of(race, area):
        return load_course(race.course, data_dir=tmp_path) if race is broken else COURSE

    first, second = evaluate([broken, RACE], [AREA], course_of, lambda *_: "why")
    assert first.verdict == "not evaluated" and "offline" in first.note
    assert second.verdict == "found"


def test_load_areas_reads_paths_as_lat_lon(tmp_path):
    area = tmp_path / "areas" / "a"
    area.mkdir(parents=True)
    (area / "area.json").write_text(json.dumps({"name": "a", "bbox": [6, 44, 8, 46]}))
    feature = {"geometry": {"coordinates": [[7.0, 45.0], [7.1, 45.1]]}}
    (area / "vks.geojson").write_text(json.dumps({"features": [feature]}))
    (loaded,) = load_areas(tmp_path)
    assert loaded["name"] == "a" and loaded["paths"] == [[(45.0, 7.0), (45.1, 7.1)]]


def test_build_with_a_name_then_evaluate(tmp_path, monkeypatch):
    """The downloads are stubbed; search, export and matching are the real ones."""
    data = OsmData(ways=[trail(1, 0, 4000), road()])
    monkeypatch.setattr(cli, "OUT_DIR", tmp_path / "out")
    monkeypatch.setattr(cli, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(cli, "check_disk", lambda *_: None)
    monkeypatch.setattr(cli, "download_region", lambda *_: tmp_path / "region.pbf")
    monkeypatch.setattr(cli, "cut_bbox", lambda pbf, box, out, *_: out)
    monkeypatch.setattr(cli, "download_tiles", lambda *_: [tmp_path / "tile.tif"])
    monkeypatch.setattr(cli, "DEM", lambda *_: ProfileDEM([(0, 1000), (4000, 2050)]))
    monkeypatch.setattr(cli, "read_osm", lambda _: data)
    monkeypatch.setattr(cli, "build_review", lambda *_: None)
    race = Race("synthetic", at(0), at(4000), "ok")
    monkeypatch.setattr(cli, "load_races", lambda: [race])

    bbox = f"--bbox={LON0 - 0.05},{LAT0 - 0.05},{LON0 + 0.05},{LAT0 + 0.08}"
    runner = CliRunner()
    built = runner.invoke(cli.app, ["build", "--name", "synth", bbox])
    assert built.exit_code == 0, built.output
    area = tmp_path / "out" / "areas" / "synth"
    assert json.loads((area / "area.json").read_text())["tiles"] == ["tile.tif"]
    assert (area / "vks.geojson").exists()

    evaluated = runner.invoke(cli.app, ["evaluate"])
    assert evaluated.exit_code == 0, evaluated.output
    assert "Recall: 1/1 (100%)" in evaluated.output


def test_finish_only_miss_says_marking_it_would_be_enough():
    # The trail goes on climbing past the race finish, so the finish is not a summit.
    race = Race("shoulder", at(0), at(4000), "ok")
    ways = [trail(1, 0, 4500), road()]
    note = why([(0, 1000), (4000, 2050), (4500, 2150)], ways, race, [])
    assert note.startswith("finish:")
    assert note.endswith("marking the finish would be enough")
