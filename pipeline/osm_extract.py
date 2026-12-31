"""Trails, roads, parking and finish points for a bbox, cut from a regional PBF with osmium."""

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import osmium

from pipeline.config import DATA_DIR
from pipeline.disk import check_disk
from pipeline.download import download

GEOFABRIK_URL = "https://download.geofabrik.de"
DEFAULT_REGION = "europe/france/rhone-alpes"
# PLAN.md tags, plus those the access and technicality filters need.
WAY_TAGS = (
    "highway", "sac_scale", "colour", "osmc:symbol", "name", "access",
    "foot", "via_ferrata_scale", "sport", "climbing",
)  # fmt: skip
# Hiking route relations usually carry the trail marking, not the ways.
RELATION_TAGS = ("colour", "osmc:symbol")
# A region needs a continent and at least one more part, so a continent file cannot be asked for.
_REGION = re.compile(r"[a-z-]+(/[a-z0-9-]+)+")


@dataclass
class Way:
    id: int
    nodes: list  # (node_id, lat, lon)
    tags: dict


@dataclass
class OsmData:
    ways: list = field(default_factory=list)
    parking: list = field(default_factory=list)  # (lat, lon)
    places: list = field(default_factory=list)  # (lat, lon, name), labels for the review map
    endpoints: list = field(default_factory=list)  # (lat, lon) where a climb can clearly end


def _is_label(tags) -> bool:
    return (
        tags.get("place") in ("town", "village")
        or tags.get("natural") in ("peak", "saddle")
        or tags.get("aerialway") == "station"
    )


def _is_endpoint(tags) -> bool:
    """A lift station, peak, hut or saddle."""
    return (
        tags.get("aerialway") == "station"
        or tags.get("natural") in ("peak", "saddle")
        or tags.get("mountain_pass") == "yes"
        or tags.get("tourism") in ("alpine_hut", "wilderness_hut")
    )


def _centre(nodes: list) -> tuple[float, float]:
    return sum(n[1] for n in nodes) / len(nodes), sum(n[2] for n in nodes) / len(nodes)


def pbf_url(region: str) -> str:
    if not _REGION.fullmatch(region):
        raise ValueError(f"not a Geofabrik region: {region!r} (expected like {DEFAULT_REGION})")
    return f"{GEOFABRIK_URL}/{region}-latest.osm.pbf"


def download_region(region: str, data_dir: Path = DATA_DIR, rules: dict | None = None) -> Path:
    url = pbf_url(region)
    dest = data_dir / "osm" / f"{region.replace('/', '_')}.osm.pbf"
    if not download(url, dest, data_dir, rules):
        raise FileNotFoundError(f"Geofabrik has no extract at {url}")
    return dest


def cut_bbox(
    pbf: Path,
    bbox: tuple[float, float, float, float],
    out: Path,
    data_dir: Path = DATA_DIR,
    rules: dict | None = None,
) -> Path:
    check_disk(pbf.stat().st_size, data_dir, rules)  # the cut cannot be larger than its source
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["osmium", "extract", "--bbox", ",".join(map(str, bbox)), "--strategy", "complete_ways",
         "--overwrite", "--output", str(out), str(pbf)],
        check=True,
    )  # fmt: skip
    return out


def read_osm(path: Path) -> OsmData:
    """Ways with a highway tag, parking and finish points from a (small) OSM file."""
    data = OsmData()
    by_id: dict[int, Way] = {}
    for obj in osmium.FileProcessor(str(path)).with_locations():
        if obj.is_node():
            if obj.tags.get("amenity") == "parking":
                data.parking.append((obj.location.lat, obj.location.lon))
            if _is_endpoint(obj.tags):
                data.endpoints.append((obj.location.lat, obj.location.lon))
            if "name" in obj.tags and _is_label(obj.tags):
                data.places.append((obj.location.lat, obj.location.lon, obj.tags["name"]))
        elif obj.is_way():
            nodes = [(n.ref, n.lat, n.lon) for n in obj.nodes if n.location.valid()]
            if not nodes:
                continue
            if obj.tags.get("amenity") == "parking":
                data.parking.append(_centre(nodes))
            if _is_endpoint(obj.tags):
                data.endpoints.append(_centre(nodes))
            if "highway" in obj.tags:
                tags = {k: obj.tags[k] for k in WAY_TAGS if k in obj.tags}
                way = Way(obj.id, nodes, tags)
                data.ways.append(way)
                by_id[obj.id] = way
        elif obj.is_relation() and obj.tags.get("route") in ("hiking", "foot"):
            marks = {k: obj.tags[k] for k in RELATION_TAGS if k in obj.tags}
            for member in obj.members:
                if member.type == "w" and member.ref in by_id:
                    for key, value in marks.items():
                        by_id[member.ref].tags.setdefault(key, value)
    return data
