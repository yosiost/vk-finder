# vk-finder

Find every runnable Vertical Kilometer (VK: 1,000 m of climb in at most 6 km; from 900 m is listed,
from 1,000 m is marked as official gain, up to 5 km as official length) from open data, and show them on a static map. See [PLAN.md](PLAN.md).

Status: prototype. VKs can be found, scored and reviewed on a map for one small area.

## Build one area

Needs [osmium-tool](https://osmcode.org/osmium-tool/).

```sh
uv run vk build --bbox 6.80,45.89,6.92,45.96   # Chamonix: west,south,east,north
```

The first run downloads the Geofabrik extract (`--region`, default `europe/france/rhone-alpes`,
about 540 MB) and the GLO-30 tiles under the bbox into `data/`. A later run reuses them; delete the
files in `data/osm/` to get fresh OSM data.

It writes `out/vks.geojson` (one line per VK, with its numbers and score) and `out/review.html`.
Open the page in a browser and click a line; it loads Leaflet from cdnjs. Score weights and dedupe
limits are in `config/rules.yaml`.

## Development

Needs [uv](https://docs.astral.sh/uv/).

```sh
uv sync
uv run pytest
uv run ruff check
```

VK thresholds and disk limits are in [config/rules.yaml](config/rules.yaml).

## Licence and attribution

- Code: MIT, see [LICENSE](LICENSE).
- Output dataset: [ODbL](https://opendatacommons.org/licenses/odbl/), because it is derived from
  OpenStreetMap. © OpenStreetMap contributors.
- Elevation: Copernicus DEM. Produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and
  © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and
  ESA; all rights reserved.
