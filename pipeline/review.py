"""A self-contained review page: VK lines on a hillshade map; a click shows the numbers.

Ported from reference/trail-router/build_viewer.py, without contour lines (they need matplotlib).
"""

import base64
import json
import math
import warnings
from pathlib import Path

import numpy as np
from rasterio.errors import NotGeoreferencedWarning
from rasterio.io import MemoryFile

from pipeline.graph import ROADS

TEMPLATE = Path(__file__).with_name("review.html")
MAX_PIXELS = 1500  # longest side of the hillshade image


def hillshade_png(dem, bbox: tuple) -> bytes:
    """Transparent PNG shading the bbox, lit from the north-west."""
    w, s, e, n = bbox
    step = max(dem.dx / 3, (e - w) / MAX_PIXELS, (n - s) / MAX_PIXELS)
    width, height = max(2, round((e - w) / step)), max(2, round((n - s) / step))
    lons = w + (np.arange(width) + 0.5) * (e - w) / width
    lats = n - (np.arange(height) + 0.5) * (n - s) / height
    ele = dem.sample(*np.meshgrid(lats, lons, indexing="ij"))
    ele = np.where(np.isnan(ele), 0.0, ele)
    dy = (n - s) / height * 111_320
    dx = (e - w) / width * 111_320 * math.cos(math.radians((s + n) / 2))
    gy, gx = np.gradient(ele, dy, dx)
    slope, aspect = np.arctan(np.hypot(gx, gy)), np.arctan2(-gx, gy)
    altitude, azimuth = math.radians(42), math.radians(315)
    light = np.sin(altitude) * np.cos(slope) + np.cos(altitude) * np.sin(slope) * np.cos(
        azimuth - aspect
    )
    rgba = np.empty((4, height, width), np.uint8)
    rgba[0], rgba[1], rgba[2] = 40, 46, 52
    rgba[3] = np.clip((1 - np.clip(light, 0, 1)) * 150, 0, 150).astype(np.uint8)
    with warnings.catch_warnings(), MemoryFile() as memory:
        warnings.simplefilter("ignore", NotGeoreferencedWarning)
        with memory.open(driver="PNG", width=width, height=height, count=4, dtype="uint8") as out:
            out.write(rgba)
        return memory.read()


def _points(coords) -> list:
    return [[round(lat, 5), round(lon, 5)] for lat, lon in coords]


def build_review(collection: dict, data, graph, dem, bbox: tuple, path: Path):
    """Write the page for the VKs in `collection` (see export.to_geojson)."""
    w, s, e, n = bbox

    def inside(lat, lon):
        return s <= lat <= n and w <= lon <= e

    trails = [
        _points(edge.coords) for edges in graph.adj.values() for edge in edges if edge.a < edge.b
    ]
    roads = [
        _points((p[1], p[2]) for p in way.nodes)
        for way in data.ways
        if way.tags.get("highway") in ROADS and any(inside(p[1], p[2]) for p in way.nodes)
    ]
    page = {
        "bounds": [[s, w], [n, e]],
        "hill": "data:image/png;base64," + base64.b64encode(hillshade_png(dem, bbox)).decode(),
        "trails": trails,
        "roads": roads,
        "places": [[lat, lon, name] for lat, lon, name in data.places if inside(lat, lon)],
        "vks": collection,
    }
    # "<\/" keeps a name from OSM from closing the script element.
    text = json.dumps(page, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(TEMPLATE.read_text(encoding="utf-8").replace("/*DATA*/null", text), "utf-8")
