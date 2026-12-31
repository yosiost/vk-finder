"""The `vk` command."""

import json
import re
import subprocess
from typing import Annotated

import typer

from benchmarks.courses import load_races
from benchmarks.evaluate import load_areas, run
from benchmarks.evaluate import report as recall_report
from pipeline.config import DATA_DIR, OUT_DIR, load_rules
from pipeline.dem import DEM, download_tiles
from pipeline.disk import DiskGuardError, check_disk
from pipeline.export import to_geojson, write_geojson
from pipeline.graph import build_graph
from pipeline.osm_extract import DEFAULT_REGION, cut_bbox, download_region, read_osm
from pipeline.review import build_review
from pipeline.search import find_vks

# This is for one small area; larger builds need the tiled pipeline (P3).
MAX_BBOX_DEG2 = 1.0

app = typer.Typer(add_completion=False, no_args_is_help=True)


@app.callback()
def main():
    """Find runnable Vertical Kilometers."""


def parse_bbox(text: str) -> tuple[float, float, float, float]:
    try:
        w, s, e, n = (float(v) for v in text.split(","))
    except ValueError:
        raise typer.BadParameter("expected lon1,lat1,lon2,lat2") from None
    if not (-180 <= w < e <= 180 and -90 <= s < n <= 90):
        raise typer.BadParameter("expected west,south,east,north with west<east and south<north")
    if (e - w) * (n - s) > MAX_BBOX_DEG2:
        raise typer.BadParameter(f"bbox is larger than {MAX_BBOX_DEG2:g} square degree")
    return w, s, e, n


@app.command()
def build(
    bbox: Annotated[str, typer.Option(help="lon1,lat1,lon2,lat2 (west,south,east,north)")],
    region: Annotated[str, typer.Option(help="Geofabrik extract holding the bbox")]
    = DEFAULT_REGION,
    name: Annotated[
        str, typer.Option(help="Keep the result as an area for `vk evaluate`")
    ] = "",
):
    """Download data for a small area and find the VKs in it."""
    box = parse_bbox(bbox)
    if name and not re.fullmatch(r"[a-z0-9-]+", name):
        raise typer.BadParameter("name may hold a-z, 0-9 and -")
    out_dir = OUT_DIR / "areas" / name if name else OUT_DIR
    cut_name = f"bbox_{name}.osm.pbf" if name else "bbox.osm.pbf"
    rules = load_rules()
    try:
        pbf = download_region(region, DATA_DIR, rules)
        cut = cut_bbox(pbf, box, DATA_DIR / "osm" / cut_name, DATA_DIR, rules)
        tiles = download_tiles(box, DATA_DIR, rules)
        check_disk(0, DATA_DIR, rules)
        dem = DEM(tiles, box)
        data = read_osm(cut)
        graph = build_graph(data, dem, rules, box)
    except (DiskGuardError, FileNotFoundError, ValueError, subprocess.CalledProcessError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(1) from None
    if not graph.nodes:
        typer.echo("No trails found. Is the bbox inside the --region extract?", err=True)
        raise typer.Exit(1)
    edges = sum(len(v) for v in graph.adj.values()) // 2
    typer.echo(f"Graph: {len(graph.nodes)} nodes, {edges} edges, {len(graph.access)} access points")
    vks = find_vks(graph, dem, rules)
    collection = to_geojson(vks)
    write_geojson(collection, out_dir / "vks.geojson")
    build_review(collection, data, graph, dem, box, out_dir / "review.html")
    if name:
        area = {"name": name, "bbox": box, "region": region, "tiles": [t.name for t in tiles]}
        (out_dir / "area.json").write_text(json.dumps(area))
    report(vks)
    typer.echo(f"Wrote {out_dir / 'vks.geojson'} and {out_dir / 'review.html'}")


@app.command()
def evaluate():
    """Recall against benchmarks/races.csv over every area built with `vk build --name`."""
    areas = load_areas(OUT_DIR)
    if not areas:
        typer.echo("No built areas. Run `vk build --name <area> --bbox ...` first.", err=True)
        raise typer.Exit(1)
    typer.echo(recall_report(run(load_races(), areas, load_rules(), DATA_DIR)))


def report(vks: list):
    """Print one line per VK, best score first."""
    typer.echo(f"{len(vks)} VKs:")
    for rank, (points, c) in enumerate(vks, 1):
        (lat1, lon1), (lat2, lon2) = c.coords[0], c.coords[-1]
        typer.echo(
            f"  {rank:2}. score {points}  {c.length_m / 1000:.2f} km  +{c.gain_m:.0f} m  "
            f"-{c.descent_m:.0f} m  {c.start_ele:.0f} -> {c.top_ele:.0f} m  "
            f"access {c.access_m:.0f} m  official_length: {str(c.official_length).lower()}  "
            f"official_gain: {str(c.official_gain).lower()}  "
            f"start {lat1:.5f},{lon1:.5f}  top {lat2:.5f},{lon2:.5f}"
        )


if __name__ == "__main__":
    app()
