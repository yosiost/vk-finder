"""Keep one of each ascent (PLAN.md section 4, step 6).

Candidates are taken best score first. One is dropped if too much of it runs along an already kept
candidate that tops out near the same place.
"""

import math

from shapely.geometry import LineString

from pipeline.dem import haversine
from pipeline.score import score

_M_PER_DEG = 111_320.0


def same_summit(a: tuple, b: tuple, rules: dict) -> bool:
    """Are two (lat, lon) finishes close enough to count as one summit?"""
    return haversine(*a, *b) <= rules["dedupe"]["summit_km"] * 1000


def _line(coords: list, lat0: float) -> LineString:
    """(lat, lon) points as a line in metres. Flat-earth is enough over a few kilometres."""
    kx = _M_PER_DEG * math.cos(math.radians(lat0))
    return LineString([(lon * kx, lat * _M_PER_DEG) for lat, lon in coords])


def dedupe(candidates: list, rules: dict) -> list[tuple[int, object]]:
    """(score, candidate) for each distinct ascent, best first."""
    if not candidates:
        return []
    cfg = rules["dedupe"]
    lat0 = candidates[0].coords[0][0]
    scored = [(score(c, rules), c) for c in candidates]
    # Ties go to the shorter one; the coordinates make the order repeatable.
    scored.sort(key=lambda sc: (-sc[0], sc[1].length_m, sc[1].coords))
    kept, areas = [], []  # areas[i]: the ground within overlap_width_m of kept[i]
    for points, candidate in scored:
        line = _line(candidate.coords, lat0)
        duplicate = any(
            same_summit(candidate.coords[-1], other.coords[-1], rules)
            and line.intersection(area).length / line.length >= cfg["max_overlap"]
            for (_, other), area in zip(kept, areas, strict=True)
        )
        if not duplicate:
            kept.append((points, candidate))
            areas.append(line.buffer(cfg["overlap_width_m"]))
    return kept
