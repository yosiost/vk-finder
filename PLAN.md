# vk-finder — implementation plan

Find every runnable Vertical Kilometer (VK) on Earth from open data, build one global dataset once,
and serve it as a static map app: "show me the VKs near me" and "show me all VKs".

---

## 1. Definition of a VK (configurable rules)

All thresholds live in `config/rules.yaml` so they can be tuned against benchmarks.

| Rule | Default | Why |
|---|---|---|
| Elevation gain | ≥ 900 m; `official_gain` when ≥ 1,000 m | the definition is 1,000 m, but real courses measure a bit under on the DEM |
| Horizontal length | ≤ 6.0 km; `official_length` when ≤ 5.0 km | official VK races are ~2–5 km (avg grade ≥ ~20%); a hard 5 km cut rejects e.g. 1,000 m on 5.1 km |
| Descent budget | ≤ 50 m cumulative | "continuous" climb; tolerates small dips |
| Top elevation | ≤ 3,800 m | excludes high-altitude terrain that isn't a running VK |
| Surface | OSM `highway` in {path, footway, track, steps, bridleway} | must exist on the map |
| Technicality | exclude `sac_scale` ≥ `demanding_alpine_hiking`, `via_ferrata`, climbing | runnable/hikeable only |
| Access | start ≤ 1.5 km network distance from a road/parking | someone can actually start it |

## 2. Stack

**Processing (Python 3.12, managed with `uv`)**
- `rasterio`, `numpy`: DEM reading and sampling
- `numba`: hot loops (graph search, profile/climb computation)
- `pyosmium` + `osmium-tool` (CLI): extract trails from OSM PBF files
- `shapely` 2, `pyproj`: geometry, metric projections
- Graph: CSR arrays + numba Dijkstra (`networkx` only for prototyping)
- `duckdb` + spatial extension: results store, dedupe queries
- Outputs: GeoParquet (internal), FlatGeobuf/GeoJSON (export)
- `typer`: CLI; `multiprocessing`: per-tile parallelism
- `pytest`, `ruff`

**Data sources**
- DEM: Copernicus GLO-30 (AWS Open Data bucket `copernicus-dem-30m`, no auth); GLO-90 for the cheap relief pre-filter
- Trails: OpenStreetMap via Geofabrik regional PBF extracts
- Benchmarks: official VK race list (curated CSV), OSM route relations named "Vertical…", Strava segments (private research only)

**Web app (static, no backend)**
- `MapLibre GL JS` + `PMTiles` (VK layer built with `tippecanoe`)
- Basemap: Protomaps or OpenFreeMap (free vector basemaps)
- Browser Geolocation API; nearest-VK search client-side (`kdbush` / `flatbush`)
- Vite + TypeScript; hosted on GitHub Pages or Cloudflare Pages

**Repo & CI**
- GitHub repo, MIT license for code; output dataset under ODbL (derived from OSM)
- GitHub Actions: lint + tests on PRs; deploy the web app on `main`
- The global build runs locally or on a rented VM (not in CI: data volume is too large)

## 3. Repo layout

```
vk-finder/
├── config/rules.yaml            # VK definition thresholds
├── pipeline/
│   ├── tiles.py                 # 1°×1° tile grid, 5 km overlap margins
│   ├── prefilter.py             # relief test on GLO-90: keep tiles with ≥1,000 m relief in a 5 km window
│   ├── dem.py                   # GLO-30 download + sampling (clip windows to tile bounds!)
│   ├── osm_extract.py           # osmium: trails per tile, tags kept: highway, sac_scale, colour, osmc:symbol, name, access
│   ├── graph.py                 # split at junctions, per-edge length + directional climb, CSR build
│   ├── search.py                # summit seeds → constrained downhill search
│   ├── dedupe.py                # cluster variants, pick representative
│   ├── score.py                 # quality score
│   └── cli.py                   # vk build --region alps | --tile N45E006 | --global
├── benchmarks/
│   ├── races.csv                # curated official VK races (name, lat, lon, gain, length, url)
│   ├── osm_routes.py            # OSM route relations named Vertical/VK
│   ├── strava_segments.py       # private: Strava segment explore (gitignored data, own API key)
│   └── evaluate.py              # recall/precision vs benchmarks
├── data/                        # gitignored: DEM, PBF, intermediate parquet
├── out/                         # vks.parquet, vks.fgb, vks.pmtiles
├── web/                         # MapLibre app
├── tests/
└── PLAN.md
```

## 4. Algorithm

1. **Pre-filter (cheap):** on GLO-90, mark tiles where max−min elevation within any 5 km window ≥ 1,000 m. Everything else is skipped.
2. **Graph per tile:** OSM trails split at junctions (shared nodes). Each edge stores length, class, tags, and climb in both directions from GLO-30 (sample every 10 m, 50 m smoothing, 2 m hysteresis — validated in the trail-router prototype at ±3–10% vs a barometric watch).
3. **Seeds (finishes):** local highs (highest node within ~300 m network distance), plus the trail point within 100 m of a peak, saddle, hut or lift station (`aerialway=station`); all ≤ top-elevation cap.
4. **Search:** from each seed, Dijkstra *downhill* with cutoff = max length. Edge allowed only if the cumulative counter-climb stays within the descent budget. Any reached node ≥ 900 m below the seed → candidate (start = that node, finish = seed).
5. **Filters:** technicality tags, access distance, top elevation.
6. **Dedupe:** group candidates by finish (seeds within 1 km) and path overlap; within a group keep the best-scoring one; keep a second one only if overlap < 30% (genuinely different ascent).
7. **Score (0–100):** steepness 60 (gain / length, none at 16.7%, full at 40%), minus 10 below 1,000 m of gain, share on marked trails 20 (`colour`/`osmc:symbol`), share with `sac_scale` 15, access distance 5. Descent is not scored. Shown in the app, not only used to filter.

Tile overlap margins (5 km) ensure VKs crossing tile edges are found; dedupe runs again after merging tiles.

## 5. Phases and acceptance criteria

| Phase | Scope | Done when |
|---|---|---|
| **P0 Setup** | repo, uv, CI, rules.yaml, tile grid | tests run in CI |
| **P1 Prototype** | one region (Chamonix valley) end to end | known local VK(s) found; output reviewed on a map |
| **P2 Benchmarks** | races.csv (≥ 30 races), OSM routes, Strava segments for P1 region | `evaluate.py` reports recall vs races; rules tuned |
| **P3 Scale-up** | numba graph/search, parallel tiles; run the Alps | Alps run < 1 day on one machine; recall ≥ 80% on Alpine races |
| **P4 Global** | pre-filter + all mountainous tiles | `out/vks.parquet` + `vks.pmtiles` for the world |
| **P5 Web app** | MapLibre map, "near me", world view, two layers (official races vs found), detail card with profile | deployed on Pages |
| **P6 Refresh** | re-run every few months with fresh OSM | one command rebuilds and redeploys |

## 6. Data volume and compute (estimates)

- GLO-30 world ≈ 26k tiles, ~700 GB; after pre-filter only mountainous tiles are downloaded.
- OSM planet ≈ 80 GB PBF; use Geofabrik regional extracts for mountain regions.
- Scratch disk ~1 TB for a global run; compute ~1–3 days on one machine (or a rented VM for tens of dollars).
- Output: thousands to tens of thousands of VKs, a few MB as PMTiles.

## 7. Risks

- **Map gaps / mis-tagging:** missing trails, via ferratas tagged as `path`. Mitigation: technicality filters, score shown in app, benchmark layer.
- **DEM error on very steep terrain:** 30 m cells can misread gain on ridges and couloirs. Mitigation: calibrate against races and Strava segments; flag low-confidence results.
- **DEM window bug class:** windows crossing tile edges must be clipped (bug found in trail-router). Covered by a test.
- **Strava terms:** segment data is for private validation only; never stored in the repo or shown in the app.
- **Licensing:** OSM-derived dataset must stay ODbL with attribution; Copernicus DEM attribution in the app.

## 8. First steps

1. Create the GitHub repo `vk-finder`, add this PLAN.md, MIT license, `.gitignore` (data/, out/, secrets).
2. `uv init`; add rasterio, numpy, numba, pyosmium, shapely, pyproj, duckdb, typer, pytest, ruff.
3. Download the Geofabrik extract for Rhône-Alpes and the GLO-30 tiles around Chamonix.
4. Implement `graph.py` + `search.py` for one tile (reuse trail-router's graph build and DEM code).
5. Write `benchmarks/races.csv` with the first 10 known VK races and check P1.
