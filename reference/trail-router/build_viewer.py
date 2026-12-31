"""Build a self-contained route-viewer page from a config JSON.

config: {title, sub, osm, dem, routes:[{group, tag, dir, rank}], starts:[[lat,lon,name]],
         closed_ways:[ids], closed_labels:[[lat,lon,text]], places:file|null, out:html}
"""
import json, math, re, io, base64, sys, os
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from PIL import Image
from scipy.ndimage import zoom
import router as R

cfg = json.load(open(sys.argv[1]))
routes_in = []
for r in cfg['routes']:
    summ = {s['rank']: s for s in json.load(open(os.path.join(r['dir'], 'summary.json')))}[r['rank']]
    t = open(os.path.join(r['dir'], f"route_{r['rank']}.gpx")).read()
    pts = [(float(x), float(y), float(z)) for x, y, z in re.findall(r'lat="([\d.]+)" lon="([\d.]+)"><ele>([-\d.]+)', t)]
    routes_in.append((r, summ, pts))
allp = [p for _, _, pts in routes_in for p in pts]
PAD = 0.012
S = min(p[0] for p in allp) - PAD; N = max(p[0] for p in allp) + PAD
W = min(p[1] for p in allp) - PAD / 0.85; E = max(p[1] for p in allp) + PAD / 0.85
COSL = math.cos(math.radians((S + N) / 2))
inside = lambda la, lo: S <= la <= N and W <= lo <= E


def rdp(pts, eps):
    if len(pts) < 3:
        return pts
    a = np.array(pts); xy = np.c_[a[:, 1] * 111320 * COSL, a[:, 0] * 111320]
    keep = np.zeros(len(a), bool); keep[0] = keep[-1] = True
    stack = [(0, len(a) - 1)]
    while stack:
        i, j = stack.pop()
        if j <= i + 1:
            continue
        p, q = xy[i], xy[j]; seg = q - p; L = np.hypot(*seg); mid = xy[i + 1:j]
        dist = np.hypot(*(mid - p).T) if L == 0 else np.abs(seg[0] * (mid[:, 1] - p[1]) - seg[1] * (mid[:, 0] - p[0])) / L
        k = int(np.argmax(dist))
        if dist[k] > eps:
            m = i + 1 + k; keep[m] = True; stack += [(i, m), (m, j)]
    return [pts[i] for i in range(len(pts)) if keep[i]]


def cls_of(t):
    hw = t.get('highway')
    if hw in ('motorway', 'trunk', 'primary', 'secondary', 'motorway_link', 'trunk_link', 'primary_link', 'secondary_link'):
        return 'major'
    if hw in ('tertiary', 'tertiary_link', 'residential', 'unclassified', 'living_street', 'road', 'service', 'pedestrian'):
        return 'minor'
    if hw == 'track':
        return 'track'
    if hw in ('path', 'footway', 'bridleway', 'steps', 'cycleway'):
        return 'path'
    return None


raw = json.load(open(cfg['osm']))
nodes = {e['id']: (e['lat'], e['lon']) for e in raw['elements'] if e['type'] == 'node' and 'lat' in e}
closed = set(cfg.get('closed_ways', []))
ways = []
for e in raw['elements']:
    if e['type'] != 'way':
        continue
    t = e.get('tags', {}); c = cls_of(t)
    if not c or (t.get('service') in ('parking_aisle', 'driveway') and c == 'minor'):
        continue
    pts = [nodes[n] for n in e['nodes'] if n in nodes]
    if len(pts) < 2 or not any(inside(*p) for p in pts):
        continue
    col = t.get('colour', '').split(';')[0]
    col = col if col in ('red', 'blue', 'green', 'black', 'orange', 'purple') else ''
    name = t.get('name:he') or t.get('name') or ''
    flags = [inside(*p) for p in pts]; run = []
    def flush(run):
        if len(run) >= 2:
            ways.append([c, col, name, [[round(q[0], 5), round(q[1], 5)] for q in rdp(run, 3.0)], 1 if e['id'] in closed else 0])
    for i, p in enumerate(pts):
        if flags[i] or (i > 0 and flags[i - 1]) or (i + 1 < len(pts) and flags[i + 1]):
            run.append(p)
        else:
            flush(run); run = []
    flush(run)

dem = R.DEM(cfg['dem'], (S, W, N, E))
a = dem.raw; T = dem.t; inv = ~T
c0, r0 = inv * (W, N); c1, r1 = inv * (E, S)
c0, r0, c1, r1 = max(0, int(math.floor(c0))), max(0, int(math.floor(r0))), int(math.ceil(c1)), int(math.ceil(r1))
sub = a[r0:r1, c0:c1]
west, north = T * (c0, r0); east, south = T * (c0 + sub.shape[1], r0 + sub.shape[0])
up = zoom(sub, 3, order=3)
dx = abs(T.a) * 111320 * COSL / 3; dy = abs(T.e) * 111320 / 3
gy, gx = np.gradient(up, dy, dx)
slope = np.arctan(np.hypot(gx, gy)); aspect = np.arctan2(-gx, gy)
hs = np.clip(np.sin(math.radians(42)) * np.cos(slope) + np.cos(math.radians(42)) * np.sin(slope) * np.cos(math.radians(315) - aspect), 0, 1)
rgba = np.zeros(up.shape + (4,), np.uint8); rgba[..., 0:3] = (40, 46, 52); rgba[..., 3] = np.clip((1 - hs) * 150, 0, 150).astype(np.uint8)
buf = io.BytesIO(); Image.fromarray(rgba, 'RGBA').save(buf, 'PNG')
hill = 'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode()
xs = np.linspace(west, east, sub.shape[1]); ys = np.linspace(north, south, sub.shape[0])
fig = plt.figure(); cs = plt.contour(xs, ys, sub, levels=list(range(100, 1000, 25)))
contours = []
for lev, segs in zip(cs.levels, cs.allsegs):
    for sgm in segs:
        if len(sgm) >= 4:
            pts = rdp([(float(p[1]), float(p[0])) for p in sgm], 4.0)
            contours.append([int(lev), [[round(p[0], 5), round(p[1], 5)] for p in pts]])
plt.close(fig)

routes = []
for r, s, pts in routes_in:
    e = np.array([p[2] for p in pts]); es = np.convolve(np.pad(e, 2, mode='edge'), np.ones(5) / 5, mode='valid')
    cum = [0.0]
    for i in range(len(pts) - 1):
        cum.append(cum[-1] + R.haversine(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1]))
    idx = list(range(0, len(pts), 2)) + [len(pts) - 1]
    trail = sum(v for k, v in s['pct_by_class'].items() if k in ('trail', 'footway', 'steps'))
    routes.append(dict(id=f"{r['group']}-{r['tag']}", group=r['group'], tag=r['tag'], km=s['km'], climb=s['climb_m'],
                       shape=s['shape'], trail=round(trail), minEle=s['min_ele'], maxEle=s['max_ele'],
                       pts=[[round(pts[i][0], 5), round(pts[i][1], 5), round(float(es[i]), 1), round(cum[i] / 1000, 3)] for i in idx]))
places = []
if cfg.get('places') and os.path.exists(cfg['places']):
    places = [p for p in json.load(open(cfg['places'])) if inside(p[0], p[1])]
first = routes_in[0][2]
data = dict(title=cfg['title'], sub=cfg['sub'], bounds=[[south, west], [north, east]], starts=cfg['starts'], ways=ways,
            contours=contours, hill=hill, routes=routes, places=places, closedLabels=cfg.get('closed_labels', []),
            view=[[min(p[0] for p in first), min(p[1] for p in first)], [max(p[0] for p in first), max(p[1] for p in first)]])
tpl = open('viewer/viewer_tpl.html').read()
css = open('/home/claude/viewer_dl/package/dist/leaflet.css').read()
html = tpl.replace('/*TITLE*/', cfg['title']).replace('/*LEAFLET_CSS*/', css).replace('/*DATA*/null', json.dumps(data, ensure_ascii=False, separators=(',', ':')))
open(cfg['out'], 'w').write(html)
open(cfg['out'].replace('.html', '_local.html'), 'w').write(html.replace('https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.js', 'leaflet.js'))
print('ways', len(ways), 'contours', len(contours), 'places', len(places), 'KB', len(html) // 1024)
