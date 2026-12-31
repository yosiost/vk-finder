"""The `vk` command."""

import subprocess
from typing import Annotated

import typer

from pipeline.config import DATA_DIR, load_rules
from pipeline.dem import DEM, download_tiles
from pipeline.disk import DiskGuardError, check_disk
from pipeline.graph import build_graph
from pipeline.osm_extract import DEFAULT_REGION, cut_bbox, download_region, read_osm
from pipeline.search import find_candidates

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
):
    """Download data for a small area and list the VK candidates in it."""
    box = parse_bbox(bbox)
    rules = load_rules()
    try:
        pbf = download_region(region, DATA_DIR, rules)
        cut = cut_bbox(pbf, box, DATA_DIR / "osm" / "bbox.osm.pbf", DATA_DIR, rules)
        tiles = download_tiles(box, DATA_DIR, rules)
        check_disk(0, DATA_DIR, rules)
        dem = DEM(tiles, box)
        graph = build_graph(read_osm(cut), dem, rules, box)
    except (DiskGuardError, FileNotFoundError, ValueError, subprocess.CalledProcessError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(1) from None
    if not graph.nodes:
        typer.echo("No trails found. Is the bbox inside the --region extract?", err=True)
        raise typer.Exit(1)
    edges = sum(len(v) for v in graph.adj.values()) // 2
    typer.echo(f"Graph: {len(graph.nodes)} nodes, {edges} edges, {len(graph.access)} access points")
    report(find_candidates(graph, dem, rules))


def report(candidates: list):
    """Print the shortest candidate under each summit. Proper dedupe and scoring are issue #3."""
    best = {}
    for c in sorted(candidates, key=lambda c: c.length_m):
        best.setdefault(c.summit, c)
    typer.echo(f"{len(candidates)} candidates under {len(best)} summits. Shortest per summit:")
    for c in best.values():
        (lat1, lon1), (lat2, lon2) = c.coords[0], c.coords[-1]
        typer.echo(
            f"  {c.length_m / 1000:.2f} km  +{c.gain_m:.0f} m  -{c.descent_m:.0f} m  "
            f"{c.start_ele:.0f} -> {c.top_ele:.0f} m  access {c.access_m:.0f} m  "
            f"official_length: {str(c.official_length).lower()}  "
            f"start {lat1:.5f},{lon1:.5f}  top {lat2:.5f},{lon2:.5f}"
        )


if __name__ == "__main__":
    app()
