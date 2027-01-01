"""Race list and course lines.

A course is either `osm:<relation id>` or the URL of the organiser's GPX or KML file. Organisers'
tracks are fetched into data/courses/ and never committed.
"""

import csv
import hashlib
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from benchmarks.osm_routes import read_routes
from pipeline.config import DATA_DIR

RACES_CSV = Path(__file__).with_name("races.csv")
MAX_COURSE_BYTES = 5_000_000


@dataclass
class Race:
    name: str
    start: tuple | None  # (lat, lon); None if not confirmed
    finish: tuple | None
    status: str  # "ok" or "unverified"
    course: str = ""
    url: str = ""


def _point(row: dict, end: str) -> tuple | None:
    lat, lon = row[f"{end}_lat"], row[f"{end}_lon"]
    return (float(lat), float(lon)) if lat and lon else None


def load_races(path: Path = RACES_CSV) -> list[Race]:
    with open(path, newline="", encoding="utf-8") as f:
        return [
            Race(
                row["name"], _point(row, "start"), _point(row, "finish"),
                row["status"], row["course"], row["url"],
            )
            for row in csv.DictReader(f)
        ]  # fmt: skip


def parse_track(text: str | bytes) -> list[list]:
    """(lat, lon) lines from GPX tracks and routes, or KML line strings."""
    root = ET.fromstring(text)
    lines = []
    for element in root.iter():
        tag = element.tag.rsplit("}", 1)[-1]
        if tag in ("trkseg", "rte"):
            lines.append([(float(p.get("lat")), float(p.get("lon"))) for p in element])
        elif tag == "LineString":
            coords = next(c for c in element if c.tag.endswith("coordinates")).text.split()
            lines.append([(float(c.split(",")[1]), float(c.split(",")[0])) for c in coords])
    return [line for line in lines if len(line) > 1]


def load_course(spec: str, extract: Path | None = None, data_dir: Path = DATA_DIR) -> list[list]:
    """The course as lines; empty if the race has none. `extract` is needed for osm: courses."""
    if not spec:
        return []
    if spec.startswith("osm:"):
        wanted = int(spec[4:])
        found = [r["lines"] for r in read_routes(extract) if r["id"] == wanted]
        if not found:
            raise FileNotFoundError(f"OSM relation {wanted} is not in {extract}")
        return found[0]
    path = data_dir / "courses" / f"{hashlib.sha1(spec.encode()).hexdigest()[:12]}.xml"
    if path.exists():
        return _track(path.read_bytes(), spec)
    request = urllib.request.Request(spec, headers={"User-Agent": "Mozilla/5.0 vk-finder"})
    with urllib.request.urlopen(request, timeout=60) as response:
        body = response.read(MAX_COURSE_BYTES + 1)
    if len(body) > MAX_COURSE_BYTES:
        raise ValueError(f"course file is too large: {spec}")
    lines = _track(body, spec)  # an error or bot-check page raises here and is not cached
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)
    return lines


def _track(body: bytes, spec: str) -> list[list]:
    """The lines of a downloaded file; ValueError if it is not a readable track."""
    try:
        lines = parse_track(body)
    except (ET.ParseError, ValueError, TypeError, StopIteration, AttributeError, IndexError) as e:
        raise ValueError(f"not a GPX or KML file: {spec} ({type(e).__name__})") from None
    if not lines:
        raise ValueError(f"no track in {spec}")
    return lines
