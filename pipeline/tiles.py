"""1°×1° tile grid with overlap margins.

A tile is named by its south-west corner, like Copernicus DEM tiles (N45E006).
The margin lets a VK that crosses a tile edge be found whole in at least one tile.
"""

import math
import re
from dataclasses import dataclass

MARGIN_KM = 5.0

# Smallest length of one degree of latitude, and length of one degree of longitude
# at the equator (WGS84). Both make the margin at least as wide as asked.
_KM_PER_DEG_LAT = 110.574
_KM_PER_DEG_LON = 111.319

_NAME = re.compile(r"([NS])(\d{2})([EW])(\d{3})")

Bounds = tuple[float, float, float, float]  # lon_min, lat_min, lon_max, lat_max


@dataclass(frozen=True, order=True)
class Tile:
    lat: int  # south edge, -90..89
    lon: int  # west edge, -180..179

    def __post_init__(self):
        if not (-90 <= self.lat <= 89 and -180 <= self.lon <= 179):
            raise ValueError(f"tile corner out of range: lat={self.lat}, lon={self.lon}")

    @property
    def name(self) -> str:
        ns = "N" if self.lat >= 0 else "S"
        ew = "E" if self.lon >= 0 else "W"
        return f"{ns}{abs(self.lat):02d}{ew}{abs(self.lon):03d}"

    @classmethod
    def from_name(cls, name: str) -> "Tile":
        m = _NAME.fullmatch(name)
        if not m:
            raise ValueError(f"not a tile name: {name!r} (expected like N45E006)")
        ns, lat, ew, lon = m.groups()
        return cls(int(lat) * (1 if ns == "N" else -1), int(lon) * (1 if ew == "E" else -1))

    @property
    def bounds(self) -> Bounds:
        return (self.lon, self.lat, self.lon + 1, self.lat + 1)

    def buffered_bounds(self, margin_km: float = MARGIN_KM) -> Bounds:
        """Bounds widened by at least margin_km on every side.

        Longitude is not wrapped, so tiles at ±180° extend past it.
        """
        dlat = margin_km / _KM_PER_DEG_LAT
        lat_min = max(self.lat - dlat, -90.0)
        lat_max = min(self.lat + 1 + dlat, 90.0)
        # A degree of longitude is shortest at the edge farthest from the equator.
        widest = min(max(abs(lat_min), abs(lat_max)), 89.0)
        dlon = margin_km / (_KM_PER_DEG_LON * math.cos(math.radians(widest)))
        return (self.lon - dlon, lat_min, self.lon + 1 + dlon, lat_max)


def tiles_for_bbox(lon_min: float, lat_min: float, lon_max: float, lat_max: float) -> list[Tile]:
    """Tiles that overlap the bbox. A bbox edge lying on a tile edge adds no extra tile."""
    if not (-180 <= lon_min < lon_max <= 180 and -90 <= lat_min < lat_max <= 90):
        raise ValueError(f"bad bbox: {(lon_min, lat_min, lon_max, lat_max)}")
    return [
        Tile(lat, lon)
        for lat in range(math.floor(lat_min), math.ceil(lat_max))
        for lon in range(math.floor(lon_min), math.ceil(lon_max))
    ]
