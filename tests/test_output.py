"""GeoJSON and the review page."""

import json

import numpy as np
from test_search import LAT0, LON0, RULES, ProfileDEM, road, trail

from pipeline.cli import report
from pipeline.export import to_geojson, write_geojson
from pipeline.graph import build_graph
from pipeline.osm_extract import OsmData
from pipeline.review import build_review, hillshade_png
from pipeline.search import find_vks


class GridDEM(ProfileDEM):
    dx = 1 / 3600


def built():
    dem = GridDEM([(0, 1000), (4000, 2050)])
    data = OsmData(ways=[trail(1, 0, 4000), road()], places=[(LAT0, LON0, "</script><b>x")])
    graph = build_graph(data, dem, RULES)
    return dem, data, graph, find_vks(graph, dem, RULES)


def test_geojson_has_one_feature_per_vk_with_the_numbers(tmp_path):
    *_, vks = built()
    write_geojson(to_geojson(vks), tmp_path / "out" / "vks.geojson")
    (feature,) = json.loads((tmp_path / "out" / "vks.geojson").read_text())["features"]
    p = feature["properties"]
    assert set(p) >= {"gain_m", "length_m", "descent_m", "top_ele_m", "score", "start", "finish"}
    assert p["start"] == [LON0, LAT0] == feature["geometry"]["coordinates"][0]  # lon, lat
    assert p["finish"][1] > p["start"][1]
    assert p["score"] == vks[0][0]


def test_review_page_embeds_the_map_and_escapes_names(tmp_path):
    dem, data, graph, vks = built()
    bbox = (LON0 - 0.01, LAT0 - 0.01, LON0 + 0.01, LAT0 + 0.05)
    build_review(to_geojson(vks), data, graph, dem, bbox, tmp_path / "review.html")
    page = (tmp_path / "review.html").read_text()
    assert "data:image/png;base64," in page
    assert '"score":' in page
    assert "</script><b>x" not in page and "<\\/script><b>x" in page


def test_hillshade_is_a_png():
    dem = GridDEM([(0, 1000), (4000, 2050)])
    assert hillshade_png(dem, (LON0, LAT0, LON0 + 0.01, LAT0 + 0.01)).startswith(b"\x89PNG")
    assert np.ndim(dem.sample([LAT0], [LON0])) == 1


def test_report_lists_every_vk(capsys):
    *_, vks = built()
    report(vks)
    out = capsys.readouterr().out
    assert out.startswith("1 VKs:") and f"score {vks[0][0]}" in out
