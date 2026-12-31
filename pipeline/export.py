"""Write the VKs as GeoJSON."""

import json
from pathlib import Path


def _lonlat(point) -> list[float]:
    return [round(point[1], 6), round(point[0], 6)]


def to_geojson(vks: list) -> dict:
    """One LineString feature per (score, candidate), running uphill."""
    features = []
    for rank, (points, c) in enumerate(vks, 1):
        features.append(
            {
                "type": "Feature",
                "properties": {
                    "rank": rank,
                    "score": points,
                    "gain_m": round(c.gain_m),
                    "length_m": round(c.length_m),
                    "official_length": c.official_length,
                    "official_gain": c.official_gain,
                    "descent_m": round(c.descent_m),
                    "top_ele_m": round(c.top_ele),
                    "start_ele_m": round(c.start_ele),
                    "access_m": round(c.access_m),
                    "marked_pct": round(100 * c.marked_share),
                    "graded_pct": round(100 * c.graded_share),
                    "start": _lonlat(c.coords[0]),
                    "finish": _lonlat(c.coords[-1]),
                },
                "geometry": {"type": "LineString", "coordinates": [_lonlat(p) for p in c.coords]},
            }
        )
    return {"type": "FeatureCollection", "features": features}


def write_geojson(collection: dict, path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(collection, separators=(",", ":")), encoding="utf-8")
