"""Recall of the found VKs against the official races in races.csv (`vk evaluate`)."""

import heapq
import http.client
import json
import math
from dataclasses import dataclass, replace
from pathlib import Path

from shapely.geometry import MultiLineString
from shapely.ops import unary_union

from benchmarks.courses import Race, load_course
from pipeline.config import DATA_DIR, OUT_DIR
from pipeline.dedupe import _line
from pipeline.dem import DEM, climb_of, densify, haversine
from pipeline.graph import Graph, build_graph, is_trail, snap
from pipeline.osm_extract import read_osm
from pipeline.search import find_candidates, find_vks, finishes

FINISH_M = 300.0
START_M = 1000.0  # only for races with no course line
COURSE_WIDTH_M = 50.0
MIN_COVERED = 0.5
# Failed downloads and unreadable files; RuntimeError comes from osmium.
COURSE_ERRORS = (OSError, http.client.HTTPException, ValueError, RuntimeError)


@dataclass
class Result:
    race: Race
    verdict: str  # found, miss, not evaluated, unverified
    note: str = ""
    area: str = ""


def _lines(course: list, lat0: float) -> MultiLineString:
    return MultiLineString([_line(line, lat0) for line in course])


def covered(course: list, paths: list) -> float:
    """Share of the course length within COURSE_WIDTH_M of any of the paths."""
    lat0 = course[0][0][0]
    near = unary_union([_line(p, lat0).buffer(COURSE_WIDTH_M) for p in paths if len(p) > 1])
    line = _lines(course, lat0)
    return line.intersection(near).length / line.length


def match(race: Race, course: list, paths: list) -> int | None:
    """Index of the first path (start to finish) that counts as this race."""
    for i, path in enumerate(paths):
        if haversine(*race.finish, *path[-1]) > FINISH_M:
            continue
        if course:
            if round(covered(course, [path]), 3) >= MIN_COVERED:  # display precision
                return i
        elif haversine(*race.start, *path[0]) <= START_M:
            return i
    return None


def _inside(point: tuple, bbox) -> bool:
    w, s, e, n = bbox
    return s <= point[0] <= n and w <= point[1] <= e


def shortest_path(graph: Graph, a: int, b: int) -> list | None:
    """(lat, lon) points of the shortest trail path from node a to node b."""
    heap, seen, order = [(0.0, 0, a, [graph.nodes[a][:2]])], set(), 0
    while heap:
        dist, _, node, coords = heapq.heappop(heap)
        if node == b:
            return coords
        if node in seen:
            continue
        seen.add(node)
        for edge in graph.adj.get(node, ()):
            if edge.b not in seen:
                order += 1
                heapq.heappush(
                    heap, (dist + edge.length, order, edge.b, coords + list(edge.coords[1:]))
                )
    return None


def _nearest(graph: Graph, point: tuple) -> tuple[float, int]:
    return min((haversine(*point, *v[:2]), n) for n, v in graph.nodes.items())


def _with_finish_marked(race: Race, course: list, graph: Graph, dem, rules: dict) -> str:
    """What happens if the race finish were a marked place in OSM (tried in memory only)."""
    spot = snap(graph, [race.finish], rules["search"]["finish_snap_m"])
    if not spot:
        return "no trail point close enough to the finish to mark it"
    marked = replace(graph, endpoints=graph.endpoints | spot)
    if match(race, course, [c.coords for _, c in find_vks(marked, dem, rules)]) is not None:
        return "marking the finish would be enough"
    if match(race, course, [c.coords for c in find_candidates(marked, dem, rules)]) is not None:
        return (
            "marking the finish is not enough: dedupe (max_overlap) then drops the matching climb"
        )
    return "marking the finish is not enough: the search still finds no matching climb"


def explain(
    race: Race, course: list, graph: Graph, data, dem, rules: dict, candidates: list
) -> str:
    """Why no kept VK matches: every rule the race fails, or that the trail is not on the map."""
    vk = rules["vk"]
    if not graph.nodes:
        return "no trail on the map"
    if match(race, course, [c.coords for c in candidates]) is not None:
        return "dedupe (max_overlap): a matching candidate was dropped for a better scoring VK"
    start_gap, start = _nearest(graph, race.start)
    finish_gap, finish = _nearest(graph, race.finish)
    if course:
        trails = [list(e.coords) for edges in graph.adj.values() for e in edges]
        share = covered(course, trails)
        if share < MIN_COVERED:
            ways = [[(n[1], n[2]) for n in w.nodes] for w in data.ways]
            if covered(course, ways) >= MIN_COVERED:
                lat0 = course[0][0][0]
                line = _lines(course, lat0).buffer(COURSE_WIDTH_M)
                tags = sorted(
                    {
                        f"highway={w.tags.get('highway')} sac_scale={w.tags.get('sac_scale', '-')}"
                        for w, pts in zip(data.ways, ways, strict=True)
                        if len(pts) > 1 and not is_trail(w.tags, vk)
                        and _line(pts, lat0).intersection(line).length > 100
                    }
                )  # fmt: skip
                return (
                    f"surface/technicality: only {share:.0%} of the course is on usable trail; "
                    f"excluded ways along it: {', '.join(tags)}"
                )
            return f"no trail on the map ({share:.0%} of the course is near a usable trail)"
    elif start_gap > START_M or finish_gap > FINISH_M:
        return f"no trail on the map (start {start_gap:.0f} m, finish {finish_gap:.0f} m away)"

    # The organiser's single track is measured as it is; otherwise the shortest trail path.
    path = course[0] if len(course) == 1 else shortest_path(graph, start, finish)
    if path is None:
        return "no trail on the map (start and finish are not connected)"
    dense = densify(list(path))
    ele = dem.sample([p[0] for p in dense], [p[1] for p in dense])
    gain = float(ele[-1] - ele[0])
    descent = climb_of(ele)[1]
    length = sum(haversine(*p, *q) for p, q in zip(path, path[1:], strict=False))
    access = graph.distances(graph.access).get(start, math.inf)
    failed = []
    if gain < vk["min_gain_m"]:
        failed.append(f"min_gain_m: {gain:.0f} m < {vk['min_gain_m']}")
    if round(length) > vk["max_length_km"] * 1000:
        failed.append(f"max_length_km: {length / 1000:.2f} km > {vk['max_length_km']}")
    if descent > vk["max_descent_m"]:
        failed.append(f"max_descent_m: {descent:.0f} m > {vk['max_descent_m']}")
    if ele.max() > vk["max_top_elevation_m"]:
        failed.append(f"max_top_elevation_m: {ele.max():.0f} m")
    if access > vk["max_access_km"] * 1000:
        failed.append(f"max_access_km: start is {access / 1000:.2f} km from a road")
    if not any(haversine(*race.finish, *graph.nodes[n][:2]) <= FINISH_M
               for n in finishes(graph, rules)):  # fmt: skip
        reason = "finish: no summit, peak, hut, saddle or station within 300 m"
        if not failed:
            reason += f"; {_with_finish_marked(race, course, graph, dem, rules)}"
        failed.append(reason)
    if failed:
        return "; ".join(failed)
    return "passes every rule on the course itself; the search kept a different path"


def load_areas(out_dir: Path = OUT_DIR) -> list[dict]:
    """The areas built with `vk build --name`."""
    areas = []
    for meta in sorted((out_dir / "areas").glob("*/area.json")):
        area = json.loads(meta.read_text())
        collection = json.loads((meta.parent / "vks.geojson").read_text())
        area["paths"] = [
            [(c[1], c[0]) for c in f["geometry"]["coordinates"]] for f in collection["features"]
        ]
        areas.append(area)
    return areas


def evaluate(races: list, areas: list, course_of, why) -> list[Result]:
    """course_of(race, area) gives the course lines; why(race, course, area) explains a miss."""
    results = []
    for race in races:
        if race.status != "ok" or not (race.start and race.finish):
            results.append(Result(race, "unverified"))
            continue
        ends = (race.start, race.finish)
        area = next((a for a in areas if all(_inside(p, a["bbox"]) for p in ends)), None)
        if area is None:
            results.append(Result(race, "not evaluated", "no built area"))
            continue
        try:
            course = course_of(race, area)
        except COURSE_ERRORS as e:
            results.append(Result(race, "not evaluated", f"course: {e}", area["name"]))
            continue
        label = "" if course else "no course line"
        i = match(race, course, area["paths"])
        if i is None:
            note = why(race, course, area)
            note = f"{label}: {note}" if label else note
            results.append(Result(race, "miss", note, area["name"]))
        else:
            share = f", {covered(course, [area['paths'][i]]):.0%} of course" if course else ""
            note = f"VK {i + 1}{share}" + (f" ({label})" if label else "")
            results.append(Result(race, "found", note, area["name"]))
    return results


def _recall(results: list) -> str:
    found = sum(r.verdict == "found" for r in results)
    total = found + sum(r.verdict == "miss" for r in results)
    return f"{found}/{total} ({found / total:.0%})" if total else "0/0"


def report(results: list) -> str:
    lines = [f"{r.verdict:13}  {r.race.name}  {r.area}  {r.note}".rstrip() for r in results]
    with_course = [r for r in results if r.race.course]
    without = [r for r in results if not r.race.course]
    lines.append(f"Recall: {_recall(results)}")
    lines.append(f"  with course line: {_recall(with_course)}")
    lines.append(f"  without course line: {_recall(without)}")
    for verdict in ("not evaluated", "unverified"):
        lines.append(f"{verdict}: {sum(r.verdict == verdict for r in results)}")
    return "\n".join(lines)


def run(races: list, areas: list, rules: dict, data_dir: Path = DATA_DIR) -> list[Result]:
    """Evaluate against the built areas, reading their OSM cut and DEM tiles from data_dir."""
    cache = {}

    def extract(area):
        return data_dir / "osm" / f"bbox_{area['name']}.osm.pbf"

    def course_of(race, area):
        return load_course(race.course, extract(area), data_dir)

    def why(race, course, area):
        if area["name"] not in cache:
            box = tuple(area["bbox"])
            dem = DEM([data_dir / "dem" / name for name in area["tiles"]], box)
            data = read_osm(extract(area))
            graph = build_graph(data, dem, rules, box)
            cache[area["name"]] = (graph, data, dem, find_candidates(graph, dem, rules))
        graph, data, dem, candidates = cache[area["name"]]
        return explain(race, course, graph, data, dem, rules, candidates)

    return evaluate(races, areas, course_of, why)


