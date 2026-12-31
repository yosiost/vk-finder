"""OSM route relations named Vertical / VK / KV in the extracts in data/.

Run with `uv run python -m benchmarks.osm_routes`. Writes out/osm_routes.geojson.
"""

import json
import re
from pathlib import Path

import osmium

from pipeline.config import DATA_DIR, OUT_DIR
from pipeline.dem import haversine

ROUTES = ("hiking", "foot", "running", "fitness_trail")
NAME = re.compile(
    r"\bvertical|\bvertikal|\b[vk]k\b|\bkv\b|kilom[eè]tre vertical|chilometro verticale",
    re.IGNORECASE,
)


def is_vk_route(tags) -> bool:
    return tags.get("route") in ROUTES and bool(NAME.search(tags.get("name", "")))


def read_routes(path: Path) -> list[dict]:
    """One dict per matching relation: id, name, tags and the (lat, lon) lines of its ways."""
    relations = []
    for obj in osmium.FileProcessor(str(path), osmium.osm.RELATION):
        if is_vk_route(obj.tags):
            relations.append(
                {
                    "id": obj.id,
                    "name": obj.tags["name"],
                    "tags": {t.k: t.v for t in obj.tags},
                    "ways": [m.ref for m in obj.members if m.type == "w"],
                }
            )
    wanted = {w for r in relations for w in r["ways"]}
    lines = {}
    if wanted:
        processor = osmium.FileProcessor(str(path)).with_locations()
        for obj in processor.with_filter(osmium.filter.EntityFilter(osmium.osm.WAY)):
            if obj.id in wanted:
                lines[obj.id] = [(n.lat, n.lon) for n in obj.nodes if n.location.valid()]
    for r in relations:
        r["lines"] = [lines[w] for w in r.pop("ways") if len(lines.get(w, ())) > 1]
    return relations


def length_m(lines: list) -> float:
    return sum(haversine(*p, *q) for line in lines for p, q in zip(line, line[1:], strict=False))


def extracts(data_dir: Path = DATA_DIR) -> list[Path]:
    """The regional extracts (not the small cuts made from them)."""
    return sorted(p for p in (data_dir / "osm").glob("*.osm.pbf") if not p.name.startswith("bbox"))


def to_geojson(routes: list) -> dict:
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"id": r["id"], "name": r["name"], **r["tags"]},
                "geometry": {
                    "type": "MultiLineString",
                    "coordinates": [[(lon, lat) for lat, lon in line] for line in r["lines"]],
                },
            }
            for r in routes
        ],
    }


def main():
    routes = {r["id"]: r for path in extracts() for r in read_routes(path)}
    for r in sorted(routes.values(), key=lambda r: r["name"]):
        ends = [p for line in r["lines"] for p in (line[0], line[-1])]
        where = f"{ends[0][0]:.4f},{ends[0][1]:.4f}" if ends else "no geometry"
        print(f"{r['id']}  {r['name']}  {length_m(r['lines']) / 1000:.2f} km  near {where}")
    OUT_DIR.mkdir(exist_ok=True)
    (OUT_DIR / "osm_routes.geojson").write_text(json.dumps(to_geojson(list(routes.values()))))
    print(f"{len(routes)} routes from {len(extracts())} extract(s)")


if __name__ == "__main__":
    main()
