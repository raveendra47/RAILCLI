"""Bake composed geometry for unmatched long edges via intermediate stations.

Matcher v2 (offline prep): for network edges that have no HOTOSM geometry
(e.g. limited-stop skip pairs like PER-BZA), run Dijkstra over the station
graph formed by already-matched edges and, when a sane composed track path
exists (length <= 1.35x straight, <= 600 km), emit its polyline into
data/reference/map-edge-geom.json so even the background network layer draws
curved. Bogus mega-edges (>450 km straight) are never candidates.

Requires the v1 matcher output (scripts/match_hotosm_routes.py --all).
Run from project root:  python scripts/compose_edge_geoms.py [--dry-run]
"""

import argparse
import heapq
import json
import shutil
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from match_hotosm_routes import dp_simplify, haversine_m  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
NODES = ROOT / ".pages-build" / "data" / "map-nodes.json"
EDGES = ROOT / ".pages-build" / "data" / "map-edges.json"
GEOM = ROOT / "data" / "reference" / "map-edge-geom.json"

MAX_STRAIGHT_KM = 450.0
MAX_COMPOSED_KM = 600.0
MAX_RATIO = 1.35


def geom_length_m(pts):
    return sum(haversine_m(pts[i], pts[i + 1]) for i in range(len(pts) - 1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    nodes = json.loads(NODES.read_text(encoding="utf-8"))["stations"]
    edges = json.loads(EDGES.read_text(encoding="utf-8"))["edges"]
    geom_doc = json.loads(GEOM.read_text(encoding="utf-8"))
    geoms = geom_doc.get("geoms") or {}
    code_of = [s[0] for s in nodes]
    coord_of = {s[0]: (float(s[3]), float(s[2])) for s in nodes}  # code -> (lon, lat)

    def key(a, b):
        return f"{a}|{b}"  # edges are (minIdx, maxIdx) and nodes are code-sorted

    # Station graph over ALL edges: matched edges at true length,
    # geometry-less edges as straight synthetics with a 2.5x penalty
    # (mirrors the renderer's composeSegmentGeom), so paths prefer real
    # track but can bridge remaining matcher gaps.
    adj = defaultdict(list)
    for ia, ib in edges:
        ca, cb = code_of[ia], code_of[ib]
        pts = geoms.get(key(ca, cb))
        if pts:
            w = geom_length_m([(p[0], p[1]) for p in pts])
            adj[ia].append((ib, w, pts, False))   # stored orientation ia->ib
            adj[ib].append((ia, w, list(reversed(pts)), True))
        else:
            pa, pb = coord_of[ca], coord_of[cb]
            w = haversine_m(pa, pb) * 2.5
            adj[ia].append((ib, w, [pa, pb], False))
            adj[ib].append((ia, w, [pb, pa], True))

    def dijkstra(start, goal):
        dist = {start: 0.0}
        prev = {}
        pq = [(0.0, start)]
        seen = set()
        while pq:
            d, u = heapq.heappop(pq)
            if u in seen:
                continue
            seen.add(u)
            if u == goal:
                break
            for v, w, pts, _rev in adj.get(u, ()):
                nd = d + w
                if nd < dist.get(v, float("inf")):
                    dist[v] = nd
                    prev[v] = (u, pts)
                    heapq.heappush(pq, (nd, v))
        if goal not in prev:
            return None, None
        chain = []
        node = goal
        while node != start:
            pnode, pts = prev[node]
            chain.append(pts)
            node = pnode
        chain.reverse()
        out = []
        for seg in chain:
            for p in seg:
                t = (float(p[0]), float(p[1]))
                if not out or out[-1] != t:
                    out.append(t)
        return out, dist[goal]

    was_len = len(geoms)
    stats = {"candidates": 0, "accepted": 0, "no_path": 0, "ratio_reject": 0, "too_long": 0}
    accepted_keys = []
    for ia, ib in edges:
        ca, cb = code_of[ia], code_of[ib]
        if geoms.get(key(ca, cb)):
            continue
        straight_m = haversine_m(coord_of[ca], coord_of[cb])
        if straight_m / 1000 > MAX_STRAIGHT_KM:
            continue
        stats["candidates"] += 1
        pts, _penalized_m = dijkstra(ia, ib)
        if pts is None:
            stats["no_path"] += 1
            continue
        dist_m = geom_length_m(pts)  # actual length (pathfinding used penalized weights)
        if dist_m / 1000 > MAX_COMPOSED_KM:
            stats["too_long"] += 1
            continue
        if straight_m <= 0 or dist_m / straight_m > MAX_RATIO:
            stats["ratio_reject"] += 1
            continue
        simp = dp_simplify(pts, 0.0003)
        geoms[key(ca, cb)] = [[round(lon, 5), round(lat, 5)] for lon, lat in simp]
        stats["accepted"] += 1
        accepted_keys.append((ca, cb, round(dist_m / 1000), round(dist_m / straight_m, 2)))

    print(f"candidates={stats['candidates']} accepted={stats['accepted']} "
          f"no_path={stats['no_path']} ratio_reject={stats['ratio_reject']} too_long={stats['too_long']}")
    for ca, cb, km, ratio in sorted(accepted_keys, key=lambda x: -x[2])[:15]:
        print(f"  composed {ca}|{cb}: {km}km ratio={ratio}")
    print(f"total geoms now: {len(geoms)} (was {was_len})")

    if args.dry_run:
        print("dry-run: not writing")
        return
    backup = Path.home() / "AppData" / "Local" / "Temp" / "opencode" / "map-edge-geom.v1.json"
    backup.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(GEOM, backup)
    meta = geom_doc.get("meta") or {}
    meta["matched_edges"] = len(geoms)
    meta["composed_edges"] = stats["accepted"]
    geom_doc["meta"] = meta
    geom_doc["geoms"] = geoms
    GEOM.write_text(json.dumps(geom_doc), encoding="utf-8")
    print(f"wrote {GEOM} ({GEOM.stat().st_size/1e6:.2f} MB); v1 backup: {backup}")


if __name__ == "__main__":
    main()
