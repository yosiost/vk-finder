"""Copernicus GLO-30: download named tiles, sample elevations, measure climb.

Ported from reference/trail-router/router.py. The settings (sample every 10 m, 5-sample moving
average, 2 m hysteresis, no blur or correction) were validated against a barometric watch.
"""

import math
from pathlib import Path

import numpy as np
import rasterio
from rasterio.windows import Window

from pipeline.config import DATA_DIR
from pipeline.download import download
from pipeline.tiles import Tile, tiles_for_bbox

BUCKET_URL = "https://copernicus-dem-30m.s3.amazonaws.com"
SAMPLE_M = 10.0
SMOOTH = 5
HYSTERESIS_M = 2.0
PAD_DEG = 0.01


def tile_stem(tile: Tile) -> str:
    name = tile.name  # like N45E006
    return f"Copernicus_DSM_COG_10_{name[:3]}_00_{name[3:]}_00_DEM"


def download_tiles(
    bbox: tuple[float, float, float, float], data_dir: Path = DATA_DIR, rules: dict | None = None
) -> list[Path]:
    """Fetch the tiles under bbox (lon_min, lat_min, lon_max, lat_max), padding included."""
    w, s, e, n = bbox
    paths = []
    for tile in tiles_for_bbox(w - PAD_DEG, s - PAD_DEG, e + PAD_DEG, n + PAD_DEG):
        stem = tile_stem(tile)
        dest = data_dir / "dem" / f"{stem}.tif"
        if download(f"{BUCKET_URL}/{stem}/{stem}.tif", dest, data_dir, rules):
            paths.append(dest)  # a missing tile is open sea
    if not paths:
        raise FileNotFoundError(f"no GLO-30 tile exists for bbox {bbox}")
    return paths


class DEM:
    """Elevations for one small bbox, read from one or more tiles onto a single grid.

    Each tile is read through a window clipped to that tile, and the pixels are placed at their
    own position. An unclipped window would be read short and shift every elevation.
    """

    def __init__(self, paths: list[Path], bbox: tuple[float, float, float, float]):
        w, s, e, n = bbox
        with rasterio.open(paths[0]) as first:
            self.dx, self.dy = first.transform.a, -first.transform.e
            origin_x, origin_y = first.transform.c, first.transform.f
        col0 = math.floor((w - PAD_DEG - origin_x) / self.dx)
        col1 = math.ceil((e + PAD_DEG - origin_x) / self.dx)
        row0 = math.floor((origin_y - (n + PAD_DEG)) / self.dy)
        row1 = math.ceil((origin_y - (s - PAD_DEG)) / self.dy)
        self.x0 = origin_x + col0 * self.dx  # west edge of the grid
        self.y0 = origin_y - row0 * self.dy  # north edge of the grid
        self.a = np.full((row1 - row0, col1 - col0), np.nan)
        for path in paths:
            with rasterio.open(path) as ds:
                t = ds.transform
                if not (math.isclose(t.a, self.dx) and math.isclose(-t.e, self.dy)):
                    raise ValueError("DEM tiles have different pixel sizes; use a bbox that does "
                                     "not cross a GLO-30 latitude band (50°, 60°, ...)")
                # Where this tile starts on the grid.
                left = round((t.c - self.x0) / self.dx)
                top = round((self.y0 - t.f) / self.dy)
                c0, c1 = max(left, 0), min(left + ds.width, self.a.shape[1])
                r0, r1 = max(top, 0), min(top + ds.height, self.a.shape[0])
                if c0 >= c1 or r0 >= r1:
                    continue
                data = ds.read(1, window=Window(c0 - left, r0 - top, c1 - c0, r1 - r0))
                self.a[r0:r1, c0:c1] = data

    def sample(self, lats, lons) -> np.ndarray:
        """Bilinear elevations; NaN where there is no DEM data."""
        height, width = self.a.shape
        col = (np.asarray(lons, dtype=float) - self.x0) / self.dx
        row = (self.y0 - np.asarray(lats, dtype=float)) / self.dy
        inside = (col >= 0) & (col <= width) & (row >= 0) & (row <= height)
        col = np.clip(col - 0.5, 0, width - 1)
        row = np.clip(row - 0.5, 0, height - 1)
        c0 = np.minimum(np.floor(col).astype(int), width - 2)
        r0 = np.minimum(np.floor(row).astype(int), height - 2)
        fc, fr = col - c0, row - r0
        a = self.a
        v = (
            a[r0, c0] * (1 - fc) * (1 - fr)
            + a[r0, c0 + 1] * fc * (1 - fr)
            + a[r0 + 1, c0] * (1 - fc) * fr
            + a[r0 + 1, c0 + 1] * fc * fr
        )
        return np.where(inside, v, np.nan)


def haversine(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def densify(coords: list, step: float = SAMPLE_M) -> list:
    """Resample a polyline of (lat, lon) about every step metres, keeping its vertices."""
    out = [coords[0]]
    for (la1, lo1), (la2, lo2) in zip(coords, coords[1:], strict=False):
        n = max(1, int(haversine(la1, lo1, la2, lo2) // step))
        for k in range(1, n + 1):
            f = k / n
            out.append((la1 + (la2 - la1) * f, lo1 + (lo2 - lo1) * f))
    return out


def climb_of(elev, smooth: int = SMOOTH, hysteresis: float = HYSTERESIS_M) -> tuple[float, float]:
    """Cumulative (gain, loss) of a profile, with smoothing and hysteresis against DEM noise."""
    e = np.asarray(elev, dtype=float)
    if len(e) >= smooth:
        k = np.ones(smooth) / smooth
        e = np.convolve(np.pad(e, smooth // 2, mode="edge"), k, mode="valid")
    gain = loss = 0.0
    ref = e[0]
    for v in e[1:]:
        if v - ref >= hysteresis:
            gain += v - ref
            ref = v
        elif ref - v >= hysteresis:
            loss += ref - v
            ref = v
    return float(gain), float(loss)
