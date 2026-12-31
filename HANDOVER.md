# Handover — vk-finder

Context for the coding agent picking this up. Read PLAN.md first; this file covers what PLAN.md doesn't.

## Where things are
- Plan: `PLAN.md` (this folder).
- Prior work to reuse: `reference/trail-router/` (copied from the owner's local prototype; see its README) — `router.py` (OSM→graph split at junctions, per-edge directional
  climb from Copernicus GLO-30, DEM sampling), `beam.py` (constructive search), `build_viewer.py` + `viewer/viewer_tpl.html`
  (Leaflet map page with hillshade, contours, marked-trail colours).
- Known-good DEM settings (validated vs a barometric watch, ±3–10%): sample every 10 m, 5-sample moving average,
  2 m hysteresis. Do not add blur/correction factors.
- Known bug class: a DEM window crossing the tile edge must be clipped (`win.intersection(Window(0,0,w,h))`)
  or every elevation is shifted. Add a test for it.

## Owner preferences
- Short, focused answers; concrete step-by-step when asked what to do.
- Frank about trade-offs; say when something didn't work.
- Ask before anything that publishes, pushes to a public place, or creates accounts.

## Setup steps (do these first)
1. `git init`; create the GitHub repo with `gh repo create vk-finder --private --source . --push`
   (owner decides public/private — ask).
2. Add `.gitignore`: `data/`, `out/`, `.env`, `*.pbf`, `*.tif`, `benchmarks/strava_*`.
3. Add `LICENSE` (MIT for code). Note in README: output dataset is ODbL (OSM-derived), Copernicus attribution.
4. `uv init`; deps: rasterio numpy numba pyosmium shapely pyproj duckdb typer; dev: pytest ruff.
5. GitHub Actions: ruff + pytest on PRs.
6. System tools: `brew install osmium-tool tippecanoe`.

## First milestone (P1 in PLAN.md)
- Region: Chamonix valley. Download the Geofabrik Rhône-Alpes extract and GLO-30 tiles N45E006, N45E007
  (AWS Open Data bucket `copernicus-dem-30m`, public, no auth).
- Port graph build + DEM sampling from trail-router into `pipeline/graph.py` and `pipeline/dem.py`.
- Implement summit seeds + downhill search (`pipeline/search.py`) with rules from `config/rules.yaml`.
- Output candidates to GeoJSON and view them with the trail-router viewer template.
- Done when: the known Chamonix VK race course is among the results, and the owner has reviewed the map.

## Open decisions (ask the owner)
- Repo public or private.
- Strava segments for benchmarking need the owner's own Strava API app (client id/secret in `.env`, never committed).
