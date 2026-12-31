"""
Trail loop router — prototype.

Pipeline:
  OSM ways (Overpass JSON) -> routable graph split at junctions
  -> per-edge length + directional climb from a DEM (Copernicus GLO-30)
  -> randomized waypoint search for loops/A-B routes hitting target distance & climb
  -> scored candidates -> GPX files + summary

Usage:
  python router.py --osm data/trails.json --dem data/dem.tif \
      --start LAT,LON --dist 15 --climb 500 [--end LAT,LON] [--iters 1500]
"""
import argparse, json, math, random, heapq, os, sys, time
from collections import defaultdict
import numpy as np
import rasterio
import networkx as nx
from scipy.ndimage import gaussian_filter

# Calibrated against 4 Strava runs (barometric watch) (Nov 2026), after fixing the
# DEM-window registration bug: plain 50 m smoothing + 2 m hysteresis on the raw DEM matches the watch
# (route-level ratio 1.01-1.07, per-edge sums 0.94-1.03). Blur/extra calibration are kept as knobs but off.
BLUR_PX = 0.0
_DEM = None
EDGE_SMOOTH, EDGE_HYST, EDGE_CAL = 5, 2.0, 1.0
ROUTE_SMOOTH, ROUTE_HYST = 5, 2.0

# ---------------------------------------------------------------- surface classes
TRAIL = {"path", "track", "bridleway", "cycleway"}
SEMI = {"footway", "steps", "pedestrian"}
MINOR_ROAD = {"residential", "service", "unclassified", "living_street", "road", "tertiary", "tertiary_link"}
MAJOR_ROAD = {"secondary", "secondary_link", "primary", "primary_link"}
PAVED = {"asphalt", "paved", "concrete", "paving_stones", "sett", "concrete:plates"}


def classify(tags):
    """Return (class, cost multiplier). Multiplier >1 makes the router avoid it."""
    hw = tags.get("highway")
    if tags.get("access") in ("private", "no") or tags.get("foot") == "no":
        return None
    if hw in ("platform",):
        return None
    paved = tags.get("surface") in PAVED
    if hw in TRAIL:
        return ("trail", 1.0) if not paved else ("paved_track", 2.0)
    if hw in SEMI:
        # urban footways are usually paved sidewalks; unpaved/unknown footways are often trails
        if hw == "steps":
            return ("steps", 2.0)
        return ("footway", 1.6 if not paved else 2.5)
    if hw in MINOR_ROAD:
        return ("minor_road", 3.0)
    if hw in MAJOR_ROAD:
        return ("major_road", 10.0)
    return None


def haversine(lat1, lon1, lat2, lon2):
    R = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


# ---------------------------------------------------------------- DEM
class DEM:
    def __init__(self, path, bbox):
        ds = rasterio.open(path)
        s, w, n, e = bbox
        pad = 0.01
        win = rasterio.windows.from_bounds(w - pad, s - pad, e + pad, n + pad, ds.transform).round_offsets().round_lengths()
        # clip to the tile: a window past the tile edge is read clipped, and window_transform would then be
        # misregistered (bug found 2026-11-16: shifted all Machal elevations ~2 km east)
        win = win.intersection(rasterio.windows.Window(0, 0, ds.width, ds.height))
        self.raw = ds.read(1, window=win).astype(np.float64)
        self.blur = gaussian_filter(self.raw, BLUR_PX) if BLUR_PX else self.raw
        self.a = self.raw
        self.t = ds.window_transform(win)

    def sample(self, lats, lons, blurred=False):
        # bilinear interpolation
        inv = ~self.t
        cols, rows = inv * (np.asarray(lons), np.asarray(lats))
        cols, rows = np.asarray(cols) - 0.5, np.asarray(rows) - 0.5
        c0, r0 = np.floor(cols).astype(int), np.floor(rows).astype(int)
        fc, fr = cols - c0, rows - r0
        a = self.blur if blurred else self.raw
        c0 = np.clip(c0, 0, a.shape[1] - 2); r0 = np.clip(r0, 0, a.shape[0] - 2)
        v = (a[r0, c0] * (1 - fc) * (1 - fr) + a[r0, c0 + 1] * fc * (1 - fr)
             + a[r0 + 1, c0] * (1 - fc) * fr + a[r0 + 1, c0 + 1] * fc * fr)
        return v


def densify(coords, step=15.0):
    """Resample a polyline every ~step metres. Returns list of (lat,lon) and cumulative distances."""
    out = [coords[0]]
    for (la1, lo1), (la2, lo2) in zip(coords, coords[1:]):
        d = haversine(la1, lo1, la2, lo2)
        n = max(1, int(d // step))
        for k in range(1, n + 1):
            f = k / n
            out.append((la1 + (la2 - la1) * f, lo1 + (lo2 - lo1) * f))
    return out


def climb_of(elev, smooth=5, hysteresis=2.0):
    """Cumulative gain/loss of an elevation profile, with smoothing + hysteresis to suppress DEM noise."""
    e = np.asarray(elev, dtype=float)
    if len(e) >= smooth:
        k = np.ones(smooth) / smooth
        pad = smooth // 2
        e = np.convolve(np.pad(e, pad, mode="edge"), k, mode="valid")
    gain = loss = 0.0
    ref = e[0]
    for v in e[1:]:
        if v - ref >= hysteresis:
            gain += v - ref; ref = v
        elif ref - v >= hysteresis:
            loss += ref - v; ref = v
    return gain, loss


# ---------------------------------------------------------------- graph
def road_boundary(d, nodes, ref):
    """Longitude of road `ref` as a function of latitude (eastern carriageway). Returns f(lat)->lon."""
    pts = []
    for e in d["elements"]:
        if e["type"] == "way" and ref in e.get("tags", {}).get("ref", "").split(";"):
            pts += [nodes[n] for n in e["nodes"] if n in nodes]
    if not pts:
        raise SystemExit(f"road ref={ref} not found in OSM data")
    bins = defaultdict(lambda: -1e9)
    for la, lo in pts:
        b = round(la, 3)
        bins[b] = max(bins[b], lo)
    ks = sorted(bins)
    lats = np.array(ks); lons = np.array([bins[k] for k in ks])
    return lambda la: float(np.interp(la, lats, lons))  # clamps to end values beyond the road's extent


def build_graph(osm_path, dem_path, east_of_ref=None):
    d = json.load(open(osm_path))
    nodes = {e["id"]: (e["lat"], e["lon"]) for e in d["elements"] if e["type"] == "node"}
    west_ok = None
    if east_of_ref:
        bnd = road_boundary(d, nodes, east_of_ref)
        west_ok = lambda la, lo: lo > bnd(la)
    ways = []
    for e in d["elements"]:
        if e["type"] != "way":
            continue
        c = classify(e.get("tags", {}))
        if c:
            ways.append((e, c))
    # junction = node used by >1 way, or a way endpoint
    use = defaultdict(int)
    for w, _ in ways:
        for nid in w["nodes"]:
            use[nid] += 1
    lats = [p[0] for p in nodes.values()]; lons = [p[1] for p in nodes.values()]
    bbox = (min(lats), min(lons), max(lats), max(lons))
    dem = DEM(dem_path, bbox)

    G = nx.Graph()
    for w, (cls, mult) in ways:
        ns = [n for n in w["nodes"] if n in nodes]
        if len(ns) < 2:
            continue
        seg = [ns[0]]
        for i, nid in enumerate(ns[1:], 1):
            seg.append(nid)
            if use[nid] > 1 or i == len(ns) - 1:
                a, b = seg[0], seg[-1]
                if a != b and (west_ok is None or all(west_ok(*nodes[x]) for x in seg)):
                    coords = [nodes[x] for x in seg]
                    length = sum(haversine(*coords[k], *coords[k + 1]) for k in range(len(coords) - 1))
                    dense = densify(coords, 10)
                    el = dem.sample([p[0] for p in dense], [p[1] for p in dense], blurred=True)
                    g, l = climb_of(el, smooth=EDGE_SMOOTH, hysteresis=EDGE_HYST)
                    g, l = g / EDGE_CAL, l / EDGE_CAL
                    key = (min(a, b), max(a, b))
                    prev = G.get_edge_data(a, b)
                    if prev is None or prev["cost"] > length * mult:
                        G.add_edge(a, b, length=length, cost=length * mult, cls=cls,
                                   name=w.get("tags", {}).get("name", ""),
                                   coords=coords if a < b else coords[::-1],  # stored in key order
                                   up=g if a < b else l, down=l if a < b else g,  # up = climb going min->max
                                   wid=w["id"])
                seg = [nid]
    for n in G.nodes:
        G.nodes[n]["lat"], G.nodes[n]["lon"] = nodes[n]
    _ns = list(G.nodes)
    _el = dem.sample([G.nodes[n]["lat"] for n in _ns], [G.nodes[n]["lon"] for n in _ns])
    for n, e_ in zip(_ns, _el):
        G.nodes[n]["ele"] = float(e_)
    # keep the largest connected component
    big = max(nx.connected_components(G), key=len)
    G = G.subgraph(big).copy()
    global _DEM
    _DEM = dem
    return G, dem


def edge_dir_climb(G, a, b):
    d = G[a][b]
    return d["up"] if a < b else d["down"]


def nearest_node(G, lat, lon, prefer_trail=True):
    best, bd = None, 1e18
    for n, data in G.nodes(data=True):
        if prefer_trail and not any(G[n][m]["cls"] in ("trail", "footway") for m in G[n]):
            continue
        dd = haversine(lat, lon, data["lat"], data["lon"])
        if dd < bd:
            best, bd = n, dd
    return best, bd


# ---------------------------------------------------------------- route evaluation
def route_stats(G, path):
    dist = climb = 0.0
    by_cls = defaultdict(float)
    seen = defaultdict(int)
    for a, b in zip(path, path[1:]):
        d = G[a][b]
        dist += d["length"]; climb += edge_dir_climb(G, a, b)
        by_cls[d["cls"]] += d["length"]
        seen[(min(a, b), max(a, b))] += 1
    repeat = sum(G[k[0]][k[1]]["length"] * (c - 1) for k, c in seen.items() if c > 1)
    coords = path_coords(G, path)
    if _DEM is not None:
        # continuous profile along the whole route: matches the watch (per-edge sums run ~7% low)
        dd = densify(coords, 10)
        climb = climb_of(_DEM.sample([q[0] for q in dd], [q[1] for q in dd]), smooth=ROUTE_SMOOTH, hysteresis=ROUTE_HYST)[0]
    return dict(dist=dist, climb=climb, by_cls=dict(by_cls), repeat=repeat,
                near=near_overlap(coords), edges=set(seen.keys()))


def near_overlap(coords, step=20.0, cell=35.0, gap=400.0):
    """Fraction of the route that runs within ~cell metres of another part of the route that is
    >gap metres away along the route. Catches exact repeats AND returns along a parallel trail."""
    pts = densify(coords, step)
    lat0 = pts[0][0]
    ky = 111320.0; kx = 111320.0 * math.cos(math.radians(lat0))
    xy = [((lo * kx), (la * ky)) for la, lo in pts]
    grid = defaultdict(list)
    for i, (x, y) in enumerate(xy):
        grid[(int(x // cell), int(y // cell))].append(i)
    gi = int(gap // step)
    flagged = 0
    for i, (x, y) in enumerate(xy):
        cx, cy = int(x // cell), int(y // cell)
        hit = False
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for j in grid.get((cx + dx, cy + dy), ()):
                    if abs(i - j) > gi and (xy[j][0] - x) ** 2 + (xy[j][1] - y) ** 2 < cell * cell:
                        hit = True; break
                if hit: break
            if hit: break
        flagged += hit
    return flagged / len(xy)


def band_err(x, lo, hi):
    mid = (lo + hi) / 2
    outside = max(0.0, lo - x, x - hi) / mid
    return outside + 0.15 * abs(x - mid) / mid   # zero-ish inside the band, small pull to the middle


OVERLAP_W = 2.5   # set lower by --allow-out-and-back
REPEAT_W = 1.0


def score(st, D, C):
    """D, C are (lo, hi) tuples."""
    dist_err = band_err(st["dist"], *D)
    climb_err = band_err(st["climb"], *C)
    road = (st["by_cls"].get("minor_road", 0) + st["by_cls"].get("major_road", 0) * 3
            + st["by_cls"].get("paved_track", 0) * 0.5) / st["dist"]
    rep = st["repeat"] / st["dist"]
    return 3.0 * dist_err + 2.0 * climb_err + 2.0 * road + REPEAT_W * rep + OVERLAP_W * st["near"]


def plan_legs(G, stops, penalty=6.0, climb_w=0.0):
    """Shortest (cost-weighted) path through stops; edges already used get penalised to discourage overlap.
    climb_w: metres of 'virtual distance' per metre climbed (and half that per metre descended) -
    >0 makes legs follow contours instead of going straight over the hills."""
    used = set()

    def w(u, v, d):
        k = (min(u, v), max(u, v))
        up = d["up"] if u < v else d["down"]
        dn = d["down"] if u < v else d["up"]
        if climb_w >= 0:
            w_ = d["cost"] + climb_w * (up + 0.5 * dn)
        else:  # negative weight: make uphill edges cheaper (grade-based discount, never below 30% of cost)
            grade = up / max(d["length"], 1.0)
            w_ = d["cost"] * max(0.3, 1.0 + climb_w * 10 * grade)
        return w_ * (penalty if k in used else 1.0)

    full = [stops[0]]
    for s, t in zip(stops, stops[1:]):
        try:
            p = nx.dijkstra_path(G, s, t, weight=w)
        except nx.NetworkXNoPath:
            return None
        for a, b in zip(p, p[1:]):
            used.add((min(a, b), max(a, b)))
        full += p[1:]
    return full


def trim_spurs(path):
    """Remove immediate out-and-back spurs (a->b->a) that legs sometimes create at waypoints."""
    changed = True
    p = list(path)
    while changed:
        changed = False
        for i in range(1, len(p) - 1):
            if p[i - 1] == p[i + 1]:
                p = p[:i] + p[i + 2:]
                changed = True
                break
    return p


def search(G, start, end, Drange, C, iters=1500, seed=1, n_wp=(2, 3), climb_ws=(0.0, 3.0, 8.0, 15.0), oab=False, low_wp=None):
    rng = random.Random(seed)
    D = sum(Drange) / 2
    loop = end == start
    dist_s = nx.single_source_dijkstra_path_length(G, start, weight="length", cutoff=D * 0.75)
    nodes = list(dist_s.keys())
    # candidate waypoints: network-reachable within ~half the target distance, on trail-ish edges
    trailish = [n for n in nodes if G.degree(n) >= 3 and
                sum(G[n][m]["cls"] == "trail" for m in G[n]) >= 2]
    if low_wp is not None:  # steep target: put turnaround points in the valleys
        low = [n for n in trailish if G.nodes[n].get("ele", 1e9) < G.nodes[start]["ele"] - low_wp]
        if len(low) >= 30:
            trailish = low
    results = []
    t0 = time.time()
    for it in range(iters):
        k = rng.choice(n_wp)
        lo, hi = (0.12 * D, 0.5 * D) if loop else (0.05 * D, 0.8 * D)
        if k == 1:  # single turnaround point: it must sit about half the distance away
            lo, hi = 0.35 * D, 0.55 * D
        elif oab:
            lo, hi = 0.08 * D, 0.5 * D
        pool = [n for n in rng.sample(trailish, min(400, len(trailish))) if lo <= dist_s[n] <= hi]
        if len(pool) < k:
            continue
        wps = rng.sample(pool, k)
        if loop:
            # order waypoints by bearing around start so the loop goes "around" instead of zig-zagging
            sl, so = G.nodes[start]["lat"], G.nodes[start]["lon"]
            wps.sort(key=lambda n: math.atan2(G.nodes[n]["lat"] - sl, G.nodes[n]["lon"] - so))
            if rng.random() < 0.5:
                wps.reverse()
        cw = rng.choice(climb_ws)
        pen = rng.choice((1.0, 6.0)) if (oab and k == 1) else 6.0  # 1.0 = come back the same way
        mirror = oab and loop and k >= 2 and rng.random() < 0.5
        if mirror:
            # out-and-back through several waypoints: go out via all of them (nearest first), return the same way
            wps = sorted(wps, key=lambda n: dist_s[n])
            out_ = plan_legs(G, [start] + wps, climb_w=cw, penalty=1.0)
            p = (out_ + out_[::-1][1:]) if out_ else None
            pen = 1.0
        else:
            p = plan_legs(G, [start] + wps + [end], climb_w=cw, penalty=pen)
        if not p:
            continue
        if pen != 1.0:
            p = trim_spurs(p)
        st = route_stats(G, p)
        if st["dist"] < 0.5 * D or st["dist"] > 1.6 * D:
            continue
        st["cw"] = cw; st["pen"] = pen; st["mirror"] = mirror
        results.append((score(st, Drange, C), p, st, wps))
    results.sort(key=lambda r: r[0])
    # local refinement: nudge each waypoint of the best candidates to nearby junctions
    trail_set = set(trailish)
    refined = []
    for sc, p, st, wps in results[:25]:
        best = (sc, p, st, wps)
        for _ in range(16):
            cand = list(best[3])
            j = rng.randrange(len(cand))
            near = [n for n in nx.single_source_dijkstra_path_length(G, cand[j], weight="length", cutoff=900)
                    if n in trail_set and n != cand[j]]
            if not near:
                continue
            cand[j] = rng.choice(near)
            pen2 = best[2].get("pen", 6.0)
            if best[2].get("mirror"):
                cand = sorted(cand, key=lambda n: dist_s.get(n, 1e12))
                o2 = plan_legs(G, [start] + cand, climb_w=best[2]["cw"], penalty=1.0)
                p2 = (o2 + o2[::-1][1:]) if o2 else None
            else:
                p2 = plan_legs(G, [start] + cand + [end], climb_w=best[2]["cw"], penalty=pen2)
            if not p2:
                continue
            if pen2 != 1.0:
                p2 = trim_spurs(p2)
            st2 = route_stats(G, p2); st2["cw"] = best[2]["cw"]; st2["pen"] = pen2; st2["mirror"] = best[2].get("mirror", False)
            s2 = score(st2, Drange, C)
            if s2 < best[0]:
                best = (s2, p2, st2, cand)
        refined.append(best)
    results = sorted(refined + results[25:], key=lambda r: r[0])
    # pick diverse top results
    picked = []
    for r in results:
        if all(len(r[2]["edges"] & q[2]["edges"]) / len(r[2]["edges"] | q[2]["edges"]) < 0.5 for q in picked):
            picked.append(r)
        if len(picked) == 5:
            break
    return picked, len(results), time.time() - t0


# ---------------------------------------------------------------- output
def path_coords(G, path):
    out = []
    for a, b in zip(path, path[1:]):
        c = G[a][b]["coords"]
        if a > b:
            c = c[::-1]
        out += c if not out else c[1:]
    return out


def write_gpx(fn, name, coords, elev):
    with open(fn, "w") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n'
                '<gpx version="1.1" creator="trail-router prototype" xmlns="http://www.topografix.com/GPX/1/1">\n'
                f'<trk><name>{name}</name><trkseg>\n')
        for (la, lo), e in zip(coords, elev):
            f.write(f'<trkpt lat="{la:.6f}" lon="{lo:.6f}"><ele>{e:.1f}</ele></trkpt>\n')
        f.write("</trkseg></trk></gpx>\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--osm", required=True); ap.add_argument("--dem", required=True)
    ap.add_argument("--start", required=True); ap.add_argument("--end")
    ap.add_argument("--dist", required=True, help="km, e.g. 15 or 20-25")
    ap.add_argument("--climb", required=True, help="m, e.g. 500 or 800-1000")
    ap.add_argument("--east-of", help="OSM ref of a road the route must stay east of, e.g. 38")
    ap.add_argument("--allow-out-and-back", action="store_true", help="also try single-turnaround routes; overlap barely penalised")
    ap.add_argument("--iters", type=int, default=1500)
    ap.add_argument("--out", default="out")
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    t = time.time()
    G, dem = build_graph(a.osm, a.dem, east_of_ref=a.east_of)
    print(f"graph: {G.number_of_nodes()} nodes, {G.number_of_edges()} edges, "
          f"{sum(d['length'] for *_, d in G.edges(data=True))/1000:.0f} km  ({time.time()-t:.1f}s)")
    sl, so = map(float, a.start.split(","))
    start, off = nearest_node(G, sl, so)
    print(f"start snapped {off:.0f} m -> node {start}")
    if a.end:
        el, eo = map(float, a.end.split(","))
        end, off2 = nearest_node(G, el, eo)
        print(f"end snapped {off2:.0f} m")
    else:
        end = start
    pass
    rng_ = lambda v, k: tuple(float(x) * k for x in v.split("-")) if "-" in v else (float(v) * k * 0.97, float(v) * k * 1.03)
    D, C = rng_(a.dist, 1000), rng_(a.climb, 1)
    global OVERLAP_W, REPEAT_W
    # crop to what a route of this length can reach (a loop never gets further than half its length)
    reach = nx.single_source_dijkstra_path_length(G, start, weight="length", cutoff=0.62 * D[1])
    G = G.subgraph(reach.keys()).copy()
    print(f"cropped graph: {G.number_of_nodes()} nodes, {G.number_of_edges()} edges")
    steep = (sum(C) / 2) / (sum(D) / 2 / 1000)
    cws = (-0.8, -0.5, -0.25, 0.0, 3.0) if steep > 45 else (0.0, 3.0, 8.0, 15.0)
    print(f"target {steep:.0f} m/km -> climb weights {cws}")
    nwp = (2, 3, 4) if D[1] > 18000 else (2, 3)
    if a.allow_out_and_back:
        OVERLAP_W, REPEAT_W = 0.05, 0.02
        nwp = (1, 1) + nwp
    picked, n, dt = search(G, start, end, D, C, iters=a.iters, seed=a.seed, n_wp=nwp, oab=a.allow_out_and_back, climb_ws=cws,
                           low_wp=140.0 if steep > 45 else None)
    print(f"evaluated {n} candidate routes in {dt:.1f}s")
    summary = []
    for i, (sc, p, st, wps) in enumerate(picked, 1):
        coords = path_coords(G, p)
        dense = densify(coords, step=10)
        el = dem.sample([c[0] for c in dense], [c[1] for c in dense])
        gain, loss = climb_of(el, smooth=ROUTE_SMOOTH, hysteresis=ROUTE_HYST)
        fn = os.path.join(a.out, f"route_{i}.gpx")
        write_gpx(fn, f"Route {i}: {st['dist']/1000:.1f} km +{gain:.0f} m", dense, el)
        names = []
        for x, y in zip(p, p[1:]):
            nm = G[x][y]["name"]
            if nm and (not names or names[-1] != nm):
                names.append(nm)
        info = dict(rank=i, score=round(sc, 3), km=round(st["dist"] / 1000, 2), climb_m=round(gain),
                    descent_m=round(loss), min_ele=round(float(el.min())), max_ele=round(float(el.max())),
                    climb_weight=st.get("cw"), shape="out-and-back" if st["near"] > 0.6 else ("lollipop" if st["near"] > 0.15 else "loop"), pct_by_class={k: round(100 * v / st["dist"], 1) for k, v in sorted(st["by_cls"].items(), key=lambda kv: -kv[1])},
                    repeated_km=round(st["repeat"] / 1000, 2), overlap_pct=round(100 * st["near"], 1), named_ways=names[:15], gpx=fn,
                    waypoints=[(G.nodes[w]["lat"], G.nodes[w]["lon"]) for w in wps])
        summary.append(info)
        print(json.dumps(info, ensure_ascii=False))
    json.dump(summary, open(os.path.join(a.out, "summary.json"), "w"), ensure_ascii=False, indent=1)
    return G, picked


if __name__ == "__main__":
    main()
