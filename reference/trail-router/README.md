# Reference: trail-router (read-only)

Copied from the owner's local trail-router prototype (not on GitHub). Not part of the package:
port what's needed into `pipeline/`, don't import from here. Excluded from lint and tests.

What to reuse:
- `router.py`: `DEM` (window clipped to the tile, see the comment at the clip line), `densify`,
  `climb_of` (5-sample smoothing, 2 m hysteresis), `build_graph` (split at junctions, directional
  climb per edge), `haversine`, `classify`.
- `build_viewer.py` + `viewer/viewer_tpl.html`: Leaflet review page for P1 output.

Differences from vk-finder's plan:
- trail-router reads OSM as Overpass JSON; vk-finder uses PBF via pyosmium.
- trail-router uses networkx and scipy; vk-finder moves hot paths to numba/CSR in P3.
- `road_boundary` / `east_of_ref` are specific to the old use case; not needed.
