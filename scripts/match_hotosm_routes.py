"""Match schematic map edges (station pairs) to real HOTOSM track geometry.

Offline prep script (like prepare_india_boundaries.py): reads the HOTOSM
OpenStreetMap railways export and the generated map nodes/edges, snaps each
station to the nearest track vertex, pathfinds (A*) along the OSM rail graph
between consecutive timetable stations, and writes simplified polylines to
data/reference/map-edge-geom.json keyed by sorted station-code pair.
build_railtools_pages.py copies/joins this into map-edges.json at build time;
unmatched edges fall back to straight lines in map-view.js.

Usage:
  python scripts/match_hotosm_routes.py --sample 300     # prototype stats only
  python scripts/match_hotosm_routes.py --all            # full run, writes output
"""

import argparse
import heapq
import json
import math
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_HOT = Path(r"D:\Downloads\Compressed\hotosm_ind_railways_osm_geojson\railways.geojson")
DEFAULT_NODES = ROOT / ".pages-build" / "data" / "map-nodes.json"
DEFAULT_EDGES = ROOT / ".pages-build" / "data" / "map-edges.json"
DEFAULT_OUT = ROOT / "data" / "reference" / "map-edge-geom.json"

SIMPLIFY_EPS_DEG = 0.00015   # ~15 m, pre-simplify each OSM way
SNAP_MAX_M = 2000.0
RATIO_MAX = 2.2              # path/straight sanity bound


def haversine_m(a, b):
    lon1, lat1 = a; lon2, lat2 = b
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371000.0 * 2 * math.asin(min(1.0, math.sqrt(h)))


def dp_simplify(points, eps):
    """Iterative Douglas-Peucker on (lon,lat) points, eps in degrees."""
    if len(points) <= 2:
        return points
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        s, e = stack.pop()
        ax, ay = points[s]; bx, by = points[e]
        dx, dy = bx - ax, by - ay
        denom = math.hypot(dx, dy) or 1e-12
        best, idx = -1.0, -1
        for i in range(s + 1, e):
            px, py = points[i]
            d = abs((py - ay) * dx - (px - ax) * dy) / denom
            if d > best:
                best, idx = d, i
        if best > eps and idx > 0:
            keep[idx] = True
            stack.append((s, idx)); stack.append((idx, e))
    return [p for p, k in zip(points, keep) if k]


def key_of(lon, lat):
    return (round(lon, 5), round(lat, 5))


def load_ways(hot_path):
    data = json.loads(hot_path.read_text(encoding="utf-8"))
    ways, total_pts = [], 0
    for f in data["features"]:
        if f["properties"].get("railway") != "rail":
            continue
        geom = f.get("geometry") or {}
        coords = geom.get("coordinates") or []
        if geom.get("type") == "MultiLineString":
            parts = coords
        elif geom.get("type") == "LineString":
            parts = [coords]
        else:
            continue
        for part in parts:
            if len(part) >= 2:
                total_pts += len(part)
                ways.append(part)
    return ways, total_pts


def build_simplified_ways(ways):
    # NOTE: topology is built on ORIGINAL vertices (pre-simplifying ways breaks
    # T-junctions); simplification is applied later to chain geometries only.
    return [[(float(c[0]), float(c[1])) for c in w] for w in ways]


def snap_stations(stations, simp_ways):
    """Snap each (code, lon, lat) to nearest track vertex via grid."""
    # unique vertices
    vcoords = {}
    for w in simp_ways:
        for lon, lat in w:
            vcoords[key_of(lon, lat)] = (lon, lat)
    cell = 0.01
    grid = defaultdict(list)
    for k, (lon, lat) in vcoords.items():
        grid[(int(lon // cell), int(lat // cell))].append(k)
    snaps = {}
    tiers = {"<=250m": 0, "250m-1km": 0, "1-2km": 0, ">2km/none": 0}
    for code, lon, lat in stations:
        cx, cy = int(lon // cell), int(lat // cell)
        best_key, best_d = None, float("inf")
        for ring in range(0, 4):
            for gx in range(cx - ring, cx + ring + 1):
                for gy in range(cy - ring, cy + ring + 1):
                    if max(abs(gx - cx), abs(gy - cy)) != ring:
                        continue
                    for k in grid.get((gx, gy), ()):  # candidates
                        d = haversine_m((lon, lat), vcoords[k])
                        if d < best_d:
                            best_d, best_key = d, k
            if best_d <= 250:
                break
        if best_key is None or best_d > SNAP_MAX_M:
            tiers[">2km/none"] += 1
            snaps[code] = (None, best_d)
        else:
            snaps[code] = (best_key, best_d)
            tiers["<=250m" if best_d <= 250 else "250m-1km" if best_d <= 1000 else "1-2km"] += 1
    return snaps, vcoords, tiers


def build_topo(simp_ways, vcoords, forced_keys):
    """Vertex graph -> topological graph (degree!=2 + forced snap vertices)."""
    vid_of = {k: i for i, k in enumerate(vcoords.keys())}
    vlist = list(vcoords.values())
    vadj = [[] for _ in vlist]
    for w in simp_ways:
        prev = None
        for lon, lat in w:
            v = vid_of[key_of(lon, lat)]
            if prev is not None and v != prev:
                vadj[prev].append(v)
                vadj[v].append(prev)
            prev = v
    topo_id = {}
    tnodes = []
    def topo(v):
        if v not in topo_id:
            topo_id[v] = len(tnodes)
            tnodes.append(vlist[v])
        return topo_id[v]
    forced_v = {vid_of[k] for k in forced_keys if k in vid_of}
    for v in range(len(vlist)):
        if len(vadj[v]) != 2 or v in forced_v:
            topo(v)
    tadj = [[] for _ in tnodes]
    geoms = []
    visited = set()
    for tv, v in enumerate(list(topo_id.keys())):
        for nb in vadj[v]:
            if (min(v, nb), max(v, nb)) in visited:
                continue
            # walk chain v -> nb -> ... until next topo node
            chain = [v, nb]
            visited.add((min(v, nb), max(v, nb)))
            while chain[-1] not in topo_id:
                cur, prevv = chain[-1], chain[-2]
                nxts = [x for x in vadj[cur] if x != prevv]
                if not nxts:
                    break
                nxt = nxts[0]
                visited.add((min(cur, nxt), max(cur, nxt)))
                chain.append(nxt)
            end_t = topo_id.get(chain[-1])
            if end_t is None or end_t == tv:
                continue
            pts = [vlist[x] for x in chain]
            dist = sum(haversine_m(pts[i], pts[i + 1]) for i in range(len(pts) - 1))
            gi = len(geoms)
            geoms.append(dp_simplify(pts, 0.0003))
            tadj[tv].append((end_t, dist, gi, False))
            tadj[end_t].append((tv, dist, gi, True))
    # connector joins: ORIGINAL dead-end topo nodes only, nearest topo node
    # within 60 m, one per dead end (repairs genuine small OSM gaps).
    orig_deg = [len(a) for a in tadj]
    cell = 0.0006
    grid = defaultdict(list)
    for i, (lon, lat) in enumerate(tnodes):
        grid[(int(lon // cell), int(lat // cell))].append(i)
    connectors = 0
    existing = {(min(a, b), max(a, b)) for a in range(len(tnodes)) for b, *_ in tadj[a]}
    for i, (lon, lat) in enumerate(tnodes):
        if orig_deg[i] != 1:
            continue
        cx, cy = int(lon // cell), int(lat // cell)
        best_j, best_d = None, 60.0
        for gx in (cx - 1, cx, cx + 1):
            for gy in (cy - 1, cy, cy + 1):
                for j in grid.get((gx, gy), ()):  # candidates
                    if j == i or (min(i, j), max(i, j)) in existing:
                        continue
                    d = haversine_m((lon, lat), tnodes[j])
                    if d <= best_d:
                        best_j, best_d = j, d
        if best_j is not None:
            gi = len(geoms)
            geoms.append([(lon, lat), tnodes[best_j]])
            tadj[i].append((best_j, best_d, gi, False))
            tadj[best_j].append((i, best_d, gi, True))
            existing.add((min(i, best_j), max(i, best_j)))
            connectors += 1
    return tnodes, tadj, geoms, topo_id, vid_of, connectors


def astar(tadj, tnodes, geoms, start, goal):
    if start == goal:
        return [(tnodes[start][0], tnodes[start][1])], 0.0
    gx, gy = tnodes[goal]
    def h(i):
        return haversine_m(tnodes[i], (gx, gy))
    dist = {start: 0.0}
    prev = {}
    pq = [(h(start), 0.0, start)]
    seen = set()
    while pq:
        _, d, u = heapq.heappop(pq)
        if u in seen:
            continue
        seen.add(u)
        if u == goal:
            break
        for v, w, gi, rev in tadj[u]:
            nd = d + w
            if nd < dist.get(v, float("inf")):
                dist[v] = nd
                prev[v] = (u, gi, rev)
                heapq.heappush(pq, (nd + h(v), nd, v))
    if goal not in prev and goal != start:
        return None, None
    # reconstruct geometry
    chain = []
    node = goal
    total = dist[goal]
    while node != start:
        pnode, gi, rev = prev[node]
        pts = list(reversed(geoms[gi])) if rev else list(geoms[gi])
        chain.append(pts)
        node = pnode
    chain.reverse()
    out = []
    for pts in chain:
        for p in pts:
            if not out or out[-1] != p:
                out.append(p)
    return out, total


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hot", type=Path, default=DEFAULT_HOT)
    ap.add_argument("--nodes", type=Path, default=DEFAULT_NODES)
    ap.add_argument("--edges", type=Path, default=DEFAULT_EDGES)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--sample", type=int, default=0, help="prototype: test N sampled edges, no write")
    ap.add_argument("--all", action="store_true")
    args = ap.parse_args()

    t0 = time.time()
    nodes_data = json.loads(args.nodes.read_text(encoding="utf-8"))["stations"]
    edges_data = json.loads(args.edges.read_text(encoding="utf-8"))["edges"]
    stations = [(str(s[0]), float(s[3]), float(s[2])) for s in nodes_data]  # code, lon, lat
    code_coord = {c: (lon, lat) for c, lon, lat in stations}
    print(f"map nodes={len(stations)} edges={len(edges_data)}")

    ways, total_pts = load_ways(args.hot)
    print(f"hot ways={len(ways)} total points={total_pts}")
    simp = build_simplified_ways(ways)
    print(f"simplified points={sum(len(w) for w in simp)} ({time.time()-t0:.1f}s)")

    snaps, vcoords, tiers = snap_stations(stations, simp)
    print(f"snap tiers: {tiers} unique vertices={len(vcoords)} ({time.time()-t0:.1f}s)")
    forced = {k for k, _ in snaps.values() if k}

    tnodes, tadj, geoms, topo_id, vid_of, connectors = build_topo(simp, vcoords, forced)
    print(f"topo nodes={len(tnodes)} topo edges={len(geoms)} connectors={connectors} ({time.time()-t0:.1f}s)")

    def topo_of(code):
        k, _d = snaps.get(code, (None, float("inf")))
        if k is None:
            return None
        return topo_id.get(vid_of.get(k))

    # candidate edges with both ends snapped
    cand = []
    for ia, ib in edges_data:
        ca, cb = str(nodes_data[ia][0]), str(nodes_data[ib][0])
        ta, tb = topo_of(ca), topo_of(cb)
        if ta is None or tb is None:
            continue
        straight = haversine_m(code_coord[ca], code_coord[cb])
        cand.append((ca, cb, ta, tb, straight))
    print(f"edges with both ends snapped: {len(cand)}/{len(edges_data)}")

    if args.sample:
        step = max(1, len(cand) // args.sample)
        sample = cand[::step][:args.sample]
        longest = sorted(cand, key=lambda e: -e[4])[:30]
        seen = {(a, b) for a, b, *_ in sample}
        sample += [e for e in longest if (e[0], e[1]) not in seen]
    else:
        sample = cand

    matched, failed, ratios = 0, 0, []
    results = {}
    t1 = time.time()
    for ca, cb, ta, tb, straight in sample:
        pts, dist = astar(tadj, tnodes, geoms, ta, tb)
        if pts is None or dist is None:
            failed += 1
            continue
        ratio = dist / straight if straight else 99
        ratios.append(ratio)
        if ratio > RATIO_MAX:
            failed += 1
            continue
        matched += 1
        if args.all:
            simp_pts = dp_simplify(pts, 0.0003)
            results[f"{ca}|{cb}"] = [[round(lon, 5), round(lat, 5)] for lon, lat in simp_pts]
    dt = time.time() - t1
    ratios.sort()
    def pct(p):
        return ratios[min(len(ratios) - 1, int(p * len(ratios)))] if ratios else -1
    print(f"tested={len(sample)} matched={matched} failed={failed} "
          f"match%={matched/max(1,len(sample))*100:.1f} ratio p50={pct(.5):.2f} p90={pct(.9):.2f} max={pct(.999) if ratios else -1:.2f} "
          f"({dt:.1f}s, {dt/max(1,len(sample)):.3f}s/edge)")

    if args.all:
        meta = {"source": "HOTOSM OSM railways export (ODbL)", "generated_by": "scripts/match_hotosm_routes.py",
                "matched_edges": matched, "total_edges": len(edges_data),
                "snap_tiers": tiers, "topo_nodes": len(tnodes), "topo_edges": len(geoms)}
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps({"meta": meta, "geoms": results}), encoding="utf-8")
        print(f"wrote {args.out} ({args.out.stat().st_size/1e6:.2f} MB, {len(results)} geoms)")


if __name__ == "__main__":
    main()
