"""Audit timetable routes for impossible >250 km consecutive-station jumps.

Scans data/Trains/*.json, flags consecutive pairs whose straight-line
distance (master/enrichment coords) exceeds 250 km, classifies each jump
(code-collision suspect / inserted-consistent / scrambled) and writes
reports/timetable_jump_audit.csv. Read-only w.r.t. timetable data.
Run from project root:  python scripts/audit_timetable_jumps.py
"""

import csv
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))

MASTER = ROOT / "data" / "processed" / "station_data_master.csv"
ENRICHMENT = ROOT / "data" / "reference" / "station_enrichment.json"
OUT = ROOT / "reports" / "timetable_jump_audit.csv"


def hav_km(a, b):
    (lon1, lat1), (lon2, lat2) = a, b
    p1, p2 = math.radians(lat1), math.radians(lat2)
    h = math.sin(math.radians(lat2 - lat1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(min(1, math.sqrt(h)))


def norm_name(s):
    s = re.sub(r"[^A-Z0-9 ]", " ", (s or "").upper())
    s = re.sub(r"\b(JN|JUNCTION|STATION|HALT|EXPRESS|EXP)\b", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def load_coords_names():
    coords, names = {}, {}
    if MASTER.exists():
        for r in csv.DictReader(open(MASTER, encoding="utf-8-sig")):
            code = (r.get("code") or "").strip().upper()
            names[code] = r.get("station_name") or ""
            try:
                coords[code] = (float(r["longitude"]), float(r["latitude"]))
            except (ValueError, KeyError, TypeError):
                pass
    if ENRICHMENT.exists():
        raw = json.loads(ENRICHMENT.read_text(encoding="utf-8"))
        for code, v in raw.items():
            code = str(code).upper()
            if code not in coords and isinstance(v, dict) and v.get("lat") is not None and v.get("lng") is not None:
                coords[code] = (float(v["lng"]), float(v["lat"]))
    return coords, names


def iter_trains():
    for path in sorted((ROOT / "data" / "processed" / "Routes").glob("*.json")):
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        items = d.items() if isinstance(d, dict) else [(None, t) for t in d]
        for num, t in items:
            if not isinstance(t, dict):
                continue
            route = t.get("route") or t.get("stations") or t.get("stops") or []
            stops = [s for s in route if isinstance(s, dict) and (s.get("station_code") or s.get("code"))]
            if len(stops) < 2:
                continue
            yield path.name, str(num or t.get("train_number") or "?"), t.get("train_name") or "", stops


def main():
    coords, master_names = load_coords_names()
    rows = []
    trains_scanned = 0
    all_codes = set()
    for fname, num, tname, stops in iter_trains():
        trains_scanned += 1
        codes = [str(s.get("station_code") or s.get("code")).strip().upper() for s in stops]
        all_codes.update(codes)
        dists = []
        for s in stops:
            try:
                dists.append(float(s.get("distance_km")))
            except (TypeError, ValueError):
                dists.append(None)
        for i, (a, b) in enumerate(zip(codes, codes[1:])):
            if a == b or a not in coords or b not in coords:
                continue
            d = hav_km(coords[a], coords[b])
            if d <= 250:
                continue
            ra = norm_name(stops[i].get("station_name") or "")
            rb = norm_name(stops[i + 1].get("station_name") or "")
            name_mismatch = bool(
                (ra and master_names.get(a) and norm_name(master_names[a]) != ra)
                or (rb and master_names.get(b) and norm_name(master_names[b]) != rb))
            monotonic = (
                dists[i] is not None and dists[i + 1] is not None
                and (i == 0 or dists[i - 1] is None or dists[i - 1] <= dists[i])
                and dists[i] <= dists[i + 1]
                and (i + 2 >= len(dists) or dists[i + 2] is None or dists[i + 1] <= dists[i + 2]))
            if name_mismatch:
                cls = "code_collision_suspect"
            elif monotonic:
                cls = "inserted_consistent"
            else:
                cls = "scrambled"
            rows.append({
                "train": num, "train_name": tname, "file": fname, "index": i,
                "a_code": a, "a_name_route": stops[i].get("station_name") or "",
                "a_name_master": master_names.get(a, ""), "b_code": b,
                "b_name_route": stops[i + 1].get("station_name") or "",
                "b_name_master": master_names.get(b, ""),
                "haversine_km": round(d), "km_field_a": dists[i], "km_field_b": dists[i + 1],
                "classification": cls,
            })
    rows.sort(key=lambda r: -r["haversine_km"])
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()) if rows else
                           ["train", "train_name", "file", "index", "a_code", "a_name_route", "a_name_master",
                            "b_code", "b_name_route", "b_name_master", "haversine_km", "km_field_a", "km_field_b", "classification"])
        w.writeheader()
        w.writerows(rows)
    print(f"trains scanned: {trains_scanned}, timetable station codes: {len(all_codes)}")
    print(f"jumps >250km: {len(rows)} by class: {dict(Counter(r['classification'] for r in rows))}")
    by_train = Counter((r["train"], r["train_name"]) for r in rows)
    print("worst trains:", by_train.most_common(10))
    print(f"wrote {OUT}")

    # Map-missing set (timetable stations with no map node)
    nodes = json.loads((ROOT / ".pages-build" / "data" / "map-nodes.json").read_text(encoding="utf-8"))["stations"]
    node_codes = {s[0] for s in nodes}
    missing = sorted(all_codes - node_codes)
    print(f"map nodes: {len(node_codes)}; timetable codes not in map: {len(missing)}")
    print("missing sample:", missing[:20])


if __name__ == "__main__":
    main()
