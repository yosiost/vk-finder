"""Finish seeds and constrained downhill search (PLAN.md section 4, steps 3 to 5)."""

import heapq
from dataclasses import dataclass
from itertools import count

from pipeline.dedupe import dedupe, same_summit
from pipeline.dem import climb_of, densify
from pipeline.graph import Graph

# Labels must save at least this much descent to be kept; limits near-identical variants.
_DESCENT_STEP_M = 1.0
# In the second pass, a metre on an already found path counts this many times extra.
_AVOID_PENALTY = 4.0


@dataclass
class Candidate:
    """A climb from start to summit; coords run uphill."""

    start: int
    summit: int
    length_m: float
    gain_m: float
    descent_m: float
    start_ele: float
    top_ele: float  # highest point of the profile
    access_m: float
    coords: list
    way_ids: list
    official_length: bool
    official_gain: bool
    marked_share: float = 0.0  # share of the length on marked trail
    graded_share: float = 0.0  # share of the length with a sac_scale tag
    pieces: frozenset = frozenset()  # graph pieces used, as frozenset({a, b})


def summits(graph: Graph, radius_m: float, max_top_m: float) -> list[int]:
    """Nodes with nothing higher within radius_m along the trails, and not above max_top_m."""
    found = []
    for node, (_, _, ele) in graph.nodes.items():
        if ele > max_top_m:
            continue
        near = graph.distances([node], radius_m)
        if all((graph.nodes[n][2], n) <= (ele, node) for n in near):
            found.append(node)
    return found


def _check(graph, dem, vk, label, access_m, summit) -> Candidate | None:
    """Measure the whole path on one continuous profile and apply the rules to it."""
    start = label[2]
    coords, way_ids, length = [graph.nodes[start][:2]], [], 0.0
    marked, graded, pieces = 0.0, 0.0, set()
    while label[3] is not None:
        edge = label[4]  # points downhill: parent -> this node
        coords += edge.coords[::-1][1:]
        way_ids.append(edge.way_id)
        length += edge.length
        marked += edge.length * edge.marked
        graded += edge.length * edge.graded
        pieces.add(frozenset((edge.a, edge.b)))
        label = label[3]
    dense = densify(coords)
    ele = dem.sample([p[0] for p in dense], [p[1] for p in dense])
    gain, descent = climb_of(ele)
    start_ele, top = graph.nodes[start][2], float(ele.max())
    if (
        graph.nodes[summit][2] - start_ele < vk["min_gain_m"]
        or round(length) > vk["max_length_km"] * 1000
        or descent > vk["max_descent_m"]
        or top > vk["max_top_elevation_m"]
    ):
        return None
    return Candidate(
        start, summit, length, gain, descent, start_ele, top, access_m, coords, way_ids,
        official_length=round(length) <= vk["official_max_length_km"] * 1000,
        official_gain=round(gain) >= vk["official_gain_m"],
        marked_share=marked / length, graded_share=graded / length, pieces=frozenset(pieces),
    )


def finishes(graph: Graph, rules: dict) -> list[int]:
    """Where a VK may end: local summits, and peaks, huts, saddles and lift stations."""
    max_top = rules["vk"]["max_top_elevation_m"]
    marked = sorted(n for n in graph.endpoints if graph.nodes[n][2] <= max_top)
    local = summits(graph, rules["search"]["summit_radius_m"], max_top)
    return list(dict.fromkeys(local + marked))


def search_from(
    graph: Graph, dem, vk: dict, summit: int, access: dict, avoid: frozenset = frozenset()
) -> list[Candidate]:
    """Walk downhill from a summit; one candidate (the shortest) per start node reached.

    Pieces in `avoid` count as longer when choosing the path (not against the length limit), so a
    different ascent from the same start can be found.

    A path is dropped at a node only if an earlier one there is no longer and loses no more height.
    So a short path with a big dip does not hide a slightly longer one without it, and with `avoid`
    a long detour does not hide a shorter path that was popped later.
    """
    max_length = vk["max_length_km"] * 1000
    top = graph.nodes[summit][2]
    order = count()
    # heap: (cost, tie-break, (length, descent, node, parent label, edge from parent))
    heap = [(0.0, next(order), (0.0, 0.0, summit, None, None))]
    seen: dict[int, list[tuple[float, float]]] = {}  # node -> (length, descent)
    found: dict[int, Candidate] = {}
    while heap:
        cost, _, label = heapq.heappop(heap)
        length, descent, node = label[:3]
        earlier = seen.setdefault(node, [])
        if any(far <= length and descent > lost - _DESCENT_STEP_M for far, lost in earlier):
            continue
        earlier.append((length, descent))
        if (
            node not in found
            and top - graph.nodes[node][2] >= vk["min_gain_m"]
            and node in access
        ):
            candidate = _check(graph, dem, vk, label, access[node], summit)
            if candidate:
                found[node] = candidate
        for edge in graph.adj.get(node, ()):
            new_length = length + edge.length
            # Climbing on the way down is height lost on the way up.
            new_descent = descent + edge.up
            if (
                round(new_length) <= max_length
                and new_descent <= vk["max_descent_m"]
                and graph.nodes[edge.b][2] <= vk["max_top_elevation_m"]
            ):
                new = (new_length, new_descent, edge.b, label, edge)
                penalty = _AVOID_PENALTY if frozenset((edge.a, edge.b)) in avoid else 0.0
                new_cost = cost + edge.length * (1 + penalty)
                heapq.heappush(heap, (new_cost, next(order), new))
    return list(found.values())


def find_candidates(graph: Graph, dem, rules: dict) -> list[Candidate]:
    vk = rules["vk"]
    access = graph.distances(graph.access, vk["max_access_km"] * 1000)
    return [
        c for seed in finishes(graph, rules) for c in search_from(graph, dem, vk, seed, access)
    ]


def find_vks(graph: Graph, dem, rules: dict) -> list[tuple[int, Candidate]]:
    """Scored and deduplicated VKs, best first.

    A second search avoids the paths kept after the first, so that two ascents from the same start
    to the same summit can both be found.
    """
    vk = rules["vk"]
    first = find_candidates(graph, dem, rules)
    kept = dedupe(first, rules)
    access = graph.distances(graph.access, vk["max_access_km"] * 1000)
    second = []
    for summit in sorted({c.summit for c in first}):
        top = graph.nodes[summit][:2]
        near = (c for _, c in kept if same_summit(top, c.coords[-1], rules))
        avoid = frozenset().union(*(c.pieces for c in near))
        second += search_from(graph, dem, vk, summit, access, avoid)
    return dedupe(first + second, rules)
