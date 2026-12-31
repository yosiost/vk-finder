import shutil

import pytest
import typer
from typer.testing import CliRunner

from pipeline.cli import app, parse_bbox
from pipeline.osm_extract import cut_bbox, pbf_url, read_osm

NO_LIMITS = {"disk": {"min_free_gb": 0, "max_data_gb": 1}}
OSM = """<?xml version="1.0" encoding="UTF-8"?>
<osm version="0.6">
  <node id="1" version="1" lat="45.0" lon="7.0"/>
  <node id="2" version="1" lat="45.001" lon="7.0"/>
  <node id="3" version="1" lat="45.002" lon="7.0"><tag k="amenity" v="parking"/></node>
  <way id="10" version="1">
    <nd ref="1"/><nd ref="2"/>
    <tag k="highway" v="path"/><tag k="sac_scale" v="hiking"/><tag k="surface" v="rock"/>
  </way>
  <relation id="20" version="1">
    <member type="way" ref="10" role=""/>
    <tag k="route" v="hiking"/><tag k="osmc:symbol" v="red:white:red_bar"/>
  </relation>
</osm>
"""


def test_read_osm_keeps_tags_parking_and_route_marks(tmp_path):
    path = tmp_path / "a.osm"
    path.write_text(OSM)
    data = read_osm(path)
    (way,) = data.ways
    assert way.tags == {
        "highway": "path", "sac_scale": "hiking", "osmc:symbol": "red:white:red_bar",
    }  # fmt: skip
    assert way.nodes == [(1, 45.0, 7.0), (2, 45.001, 7.0)]
    assert data.parking == [(45.002, 7.0)]


@pytest.mark.skipif(not shutil.which("osmium"), reason="needs the osmium tool")
def test_cut_bbox(tmp_path):
    path = tmp_path / "a.osm"
    path.write_text(OSM)
    out = cut_bbox(path, (6.9, 44.9, 7.1, 45.1), tmp_path / "cut.osm.pbf", tmp_path, NO_LIMITS)
    assert [w.id for w in read_osm(out).ways] == [10]


def test_region_cannot_be_a_continent():
    assert pbf_url("europe/france/rhone-alpes").endswith("/rhone-alpes-latest.osm.pbf")
    for bad in ("europe", "planet", "../x", "europe/../asia"):
        with pytest.raises(ValueError):
            pbf_url(bad)


def test_bbox_is_checked():
    assert parse_bbox("6.8,45.89,6.92,45.96") == (6.8, 45.89, 6.92, 45.96)
    for bad in ("6,45,7", "7,45,6,46", "0,40,10,50"):
        with pytest.raises(typer.BadParameter):
            parse_bbox(bad)


def test_cli_has_a_build_command():
    result = CliRunner().invoke(app, ["build", "--help"])
    assert result.exit_code == 0
    assert "--bbox" in result.output
