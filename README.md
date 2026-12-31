# vk-finder

Find every runnable Vertical Kilometer (VK: at least 1,000 m of climb in at most 5 km) from open
data, and show them on a static map. See [PLAN.md](PLAN.md).

Status: project setup. No data is downloaded or built yet.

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
