"""Trail graph: ways split at junctions, with length and climb per edge in both directions."""

import heapq
import math
from dataclasses import dataclass, field, replace

import numpy as np

from pipeline.dem import climb_of, densify, haversine
from pipeline.osm_extract import OsmData

# Longer pieces are split, so a VK can start or top out between two junctions.
MAX_EDGE_M = 200.0
PARKING_SNAP_M = 100.0
ROADS = {
    "primary", "primary_link", "secondary", "secondary_link", "tertiary", "tertiary_link",
    "unclassified", "residential", "living_street", "service", "road", "pedestrian",
}  # fmt: skip


@dataclass(frozen=True)
class Edge:
    """One direction of a trail piece. up/down are metres climbed and lost from a to b."""

    a: int
    b: int
    length: float
    up: float
    down: float
    coords: tuple  # (lat, lon) from a to b
    way_id: int
    marked: bool = False  # has a trail marking (colour or osmc:symbol)
    graded: bool = False  # has a sac_scale difficulty tag

    def reversed(self) -> "Edge":
        return replace(
            self, a=self.b, b=self.a, up=self.down, down=self.up, coords=self.coords[::-1]
        )


@dataclass
class Graph:
    nodes: dict = field(default_factory=dict)  # id -> (lat, lon, ele)
    adj: dict = field(default_factory=dict)  # id -> [Edge leaving it]
    access: set = field(default_factory=set)  # ids on a road or next to parking
    endpoints: set = field(default_factory=set)  # ids at a peak, hut, saddle or station

    def distances(self, sources, cutoff: float = math.inf) -> dict:
        """Network distance in metres from the nearest source, up to cutoff."""
        dist = {n: 0.0 for n in sources}
        heap = [(0.0, n) for n in dist]
        heapq.heapify(heap)
        while heap:
            d, u = heapq.heappop(heap)
            if d > dist[u]:
                continue
            for edge in self.adj.get(u, ()):
                nd = d + edge.length
                if nd <= cutoff and nd < dist.get(edge.b, math.inf):
                    dist[edge.b] = nd
                    heapq.heappush(heap, (nd, edge.b))
        return dist


def _refused(tags: dict) -> bool:
    """Closed to people on foot."""
    foot = tags.get("foot")
    if foot in ("no", "private"):
        return True
    return tags.get("access") in ("no", "private") and foot not in (
        "yes", "designated", "permissive",
    )  # fmt: skip


def is_trail(tags: dict, vk: dict) -> bool:
    """May this way be part of a VK?"""
    if tags.get("highway") not in vk["highways"] or _refused(tags):
        return False
    if set(tags.get("sac_scale", "").split(";")) & set(vk["excluded_sac_scales"]):
        return False
    if vk["exclude_via_ferrata"] and "via_ferrata_scale" in tags:
        return False
    if vk["exclude_climbing"]:
        if "climbing" in tags.get("sport", "").split(";") or tags.get("climbing", "no") != "no":
            return False
    return True


def _length(coords) -> float:
    return sum(haversine(*p, *q) for p, q in zip(coords, coords[1:], strict=False))


def _split(coords: list, max_m: float) -> list[list]:
    """Cut a polyline into equal pieces no longer than max_m."""
    total = _length(coords)
    n = max(1, math.ceil(total / max_m))
    if n == 1:
        return [coords]
    step = total / n
    pieces, piece, walked = [], [coords[0]], 0.0
    for p, q in zip(coords, coords[1:], strict=False):
        d = haversine(*p, *q)
        while len(pieces) < n - 1 and walked + d >= (len(pieces) + 1) * step:
            f = ((len(pieces) + 1) * step - walked) / d
            cut = (p[0] + (q[0] - p[0]) * f, p[1] + (q[1] - p[1]) * f)
            piece.append(cut)
            pieces.append(piece)
            piece = [cut]
        walked += d
        piece.append(q)
    pieces.append(piece)
    return pieces


def build_graph(data: OsmData, dem, rules: dict, bbox=None) -> Graph:
    """Graph of the usable trails in data, clipped to bbox (lon_min, lat_min, lon_max, lat_max)."""
    vk = rules["vk"]

    def inside(node) -> bool:
        if bbox is None:
            return True
        return bbox[0] <= node[2] <= bbox[2] and bbox[1] <= node[1] <= bbox[3]

    trails = [w for w in data.ways if is_trail(w.tags, vk)]
    road_nodes = {
        n[0]
        for w in data.ways
        if w.tags.get("highway") in ROADS and not _refused(w.tags)
        for n in w.nodes
    }

    # A node is a junction if trails meet or cross there, or a road touches it.
    uses: dict[int, int] = {}
    for way in trails:
        for node in way.nodes:
            uses[node[0]] = uses.get(node[0], 0) + 1

    graph = Graph()
    next_id = -1  # ids for the points added by splitting long pieces

    def add_piece(a: int, b: int, coords: list, way):
        dense = densify(coords)
        ele = dem.sample([p[0] for p in dense], [p[1] for p in dense])
        if a == b or np.isnan(ele).any():
            return
        up, down = climb_of(ele)
        edge = Edge(
            a, b, _length(coords), up, down, tuple(coords), way.id,
            marked=bool(way.tags.get("colour") or way.tags.get("osmc:symbol")),
            graded=bool(way.tags.get("sac_scale")),
        )  # fmt: skip
        graph.nodes[a] = (*coords[0], float(ele[0]))
        graph.nodes[b] = (*coords[-1], float(ele[-1]))
        graph.adj.setdefault(a, []).append(edge)
        graph.adj.setdefault(b, []).append(edge.reversed())

    for way in trails:
        segment: list = []
        for i, node in enumerate(way.nodes):
            if not inside(node):
                segment = []
                continue
            segment.append(node)
            end = i == len(way.nodes) - 1 or not inside(way.nodes[i + 1])
            if len(segment) > 1 and (end or uses[node[0]] > 1 or node[0] in road_nodes):
                pieces = _split([(n[1], n[2]) for n in segment], MAX_EDGE_M)
                ids = [segment[0][0]]
                for _ in pieces[1:]:
                    ids.append(next_id)
                    next_id -= 1
                ids.append(segment[-1][0])
                for a, b, coords in zip(ids, ids[1:], pieces, strict=False):
                    add_piece(a, b, coords, way)
                segment = [node]

    graph.access = road_nodes & graph.nodes.keys()
    graph.access |= _snap(graph, data.parking, PARKING_SNAP_M)
    graph.endpoints = _snap(graph, data.endpoints, rules["search"]["finish_snap_m"])
    return graph


def _snap(graph: Graph, points: list, max_m: float) -> set:
    """The nearest node of each (lat, lon) point that has one within max_m."""
    found = set()
    if not graph.nodes or not points:
        return found
    ids = list(graph.nodes)
    lats = np.array([graph.nodes[n][0] for n in ids])
    lons = np.array([graph.nodes[n][1] for n in ids])
    for lat, lon in points:
        # Flat-earth distance is enough at this range.
        dy = (lats - lat) * 111_320
        dx = (lons - lon) * 111_320 * math.cos(math.radians(lat))
        d = np.hypot(dx, dy)
        i = int(d.argmin())
        if d[i] <= max_m:
            found.add(ids[i])
    return found
