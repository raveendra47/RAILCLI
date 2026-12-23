"""Fill missing station coordinates from HOTOSM + datameet (gated, reported).

Targets timetable station codes absent from map nodes (no coords in
enrichment). Sources, in order:
  1. datameet/railways stations.json (code-keyed GeoJSON, CC-BY-SA/CC0 data)
  2. HOTOSM OSM export station points (name + state unique match only)
Conflicts (>2 km apart) or state mismatches are skipped and reported.
Fills ONLY blank latitude/longitude in station_enrichment.json and
station_data_master.csv (backups in %TEMP%/opencode/backups/). Writes
reports/coordinate_fill_report.csv. Does not touch timetable data.

Follow with: matcher (--all) -> compose_edge_geoms -> generator rebuild.
Run from project root:  python scripts/fill_missing_coords.py
"""

import csv
import json
import math
import re
import shutil
import sys
import unicodedata
import urllib.request
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))

ENRICHMENT = ROOT / "data" / "reference" / "station_enrichment.json"
MASTER = ROOT / "data" / "processed" / "station_data_master.csv"
NODES = ROOT / ".pages-build" / "data" / "map-nodes.json"
HOTOSM = Path(r"D:\Downloads\Compressed\hotosm_ind_railways_osm_geojson\railways.geojson")
DATAMEET_URL = "https://raw.githubusercontent.com/datameet/railways/master/stations.json"
REPORT = ROOT / "reports" / "coordinate_fill_report.csv"
BACKUP_DIR = Path.home() / "AppData" / "Local" / "Temp" / "opencode" / "backups"


def strip_acc(s):
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in s if not unicodedata.combining(c))


def norm_name(s):
    s = strip_acc(s).upper()
    s = re.sub(r"[^A-Z0-9 ]", " ", s)
    s = re.sub(r"\b(JN|JUNCTION|STATION|HALT)\b", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def norm_state(s):
    return re.sub(r"[^A-Z0-9]", "", strip_acc(s).upper())


def hav_km(a, b):
    (lon1, lat1), (lon2, lat2) = a, b
    p1, p2 = math.radians(lat1), math.radians(lat2)
    h = math.sin(math.radians(lat2 - lat1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(min(1, math.sqrt(h)))


def valid_india(lat, lon):
    return 5.0 <= lat <= 38.5 and 67.0 <= lon <= 98.5


def main():
    import audit_timetable_jumps as A

    nodes = json.loads(NODES.read_text(encoding="utf-8"))["stations"]
    node_codes = {s[0] for s in nodes}
    tt_codes = set()
    for _f, _n, _name, stops in A.iter_trains():
        for s in stops:
            tt_codes.add((s.get("station_code") or "").upper())
    missing = sorted(tt_codes - node_codes)
    print(f"timetable codes not in map: {len(missing)}")

    master_rows = list(csv.DictReader(open(MASTER, encoding="utf-8-sig")))
    master_by = {r["code"].strip().upper(): r for r in master_rows}
    enrichment = json.loads(ENRICHMENT.read_text(encoding="utf-8"))
    master_name_counts = defaultdict(int)
    for r in master_rows:
        master_name_counts[norm_name(r.get("station_name") or "")] += 1

    # Source 1: datameet code-keyed
    dm = {}
    try:
        req = urllib.request.Request(DATAMEET_URL, headers={"User-Agent": "Mozilla/5.0"})
        dm_doc = json.loads(urllib.request.urlopen(req, timeout=90).read())
        for f in dm_doc.get("features") or []:
            code = str((f.get("properties") or {}).get("code") or "").upper()
            c = (f.get("geometry") or {}).get("coordinates")
            if code and c:
                lat, lon = float(c[1]), float(c[0])
                if valid_india(lat, lon):
                    dm[code] = (lat, lon, (f.get("properties") or {}).get("state") or "")
        print(f"datameet usable coords: {len(dm)}")
    except Exception as e:
        print(f"datameet fetch failed: {type(e).__name__} {e}")

    # Source 2: HOTOSM station points by normalized name
    hot_index = defaultdict(list)
    if HOTOSM.exists():
        gj = json.loads(HOTOSM.read_text(encoding="utf-8"))
        for f in gj["features"]:
            p = f["properties"]
            if p.get("railway") != "station":
                continue
            g = f.get("geometry") or {}
            if g.get("type") == "Point":
                lat, lon = float(g["coordinates"][1]), float(g["coordinates"][0])
            elif g.get("type") == "Polygon":
                ring = g["coordinates"][0]
                lat = sum(c[1] for c in ring) / len(ring)
                lon = sum(c[0] for c in ring) / len(ring)
            else:
                continue
            if not valid_india(lat, lon):
                continue
            for k in {norm_name(p.get(x)) for x in ("name", "name_en", "name_latin")}:
                if k:
                    hot_index[k].append((p, (lat, lon)))
        print(f"HOTOSM station name keys: {len(hot_index)}")
    else:
        print(f"HOTOSM file missing: {HOTOSM}")

    fills, conflicts = {}, []
    for code in missing:
        row = master_by.get(code) or {}
        mstate = norm_state(row.get("state") or "")
        candidates = []
        if code in dm:
            lat, lon, dstate = dm[code]
            if mstate and dstate and norm_state(dstate) != mstate:
                conflicts.append((code, "datameet_state_mismatch"))
            else:
                candidates.append(("datameet", lat, lon))
        key = norm_name(row.get("station_name") or "")
        hits = hot_index.get(key, [])
        # dedupe by feature identity (same feature may register under variants once per key only - key is single)
        if len(hits) == 1 and master_name_counts[key] == 1:
            p, (lat, lon) = hits[0]
            if not mstate or norm_state(p.get("adm1_name") or "") == mstate:
                candidates.append(("hotosm", lat, lon))
        if not candidates:
            continue
        if len(candidates) == 2 and hav_km((candidates[0][2], candidates[0][1]), (candidates[1][2], candidates[1][1])) > 2:
            conflicts.append((code, "source_disagreement"))
            continue
        src, lat, lon = candidates[0]
        fills[code] = (src, lat, lon)

    print(f"gated fills: {len(fills)}; conflicts skipped: {len(conflicts)} {conflicts[:8]}")

    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    for src_file in (ENRICHMENT, MASTER):
        shutil.copyfile(src_file, BACKUP_DIR / (src_file.name + ".bak-coordfill"))
    print(f"backups in {BACKUP_DIR}")

    report_rows = []
    for code, (src, lat, lon) in sorted(fills.items()):
        entry = enrichment.setdefault(code, {"names": {}})
        entry["lat"] = lat
        entry["lng"] = lon
        mrow = master_by.get(code)
        if mrow is not None:
            if not (mrow.get("latitude") or "").strip():
                mrow["latitude"] = str(lat)
            if not (mrow.get("longitude") or "").strip():
                mrow["longitude"] = str(lon)
        report_rows.append({"code": code, "station_name": (master_by.get(code) or {}).get("station_name", ""),
                            "source": src, "latitude": lat, "longitude": lon})
    ENRICHMENT.write_text(json.dumps(enrichment), encoding="utf-8")
    with open(MASTER, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(master_rows[0].keys()))
        w.writeheader()
        w.writerows(master_rows)
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    with open(REPORT, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["code", "station_name", "source", "latitude", "longitude"])
        w.writeheader()
        w.writerows(report_rows)
    from collections import Counter
    print(f"filled {len(report_rows)} by source: {dict(Counter(r['source'] for r in report_rows))}")
    print(f"wrote {REPORT}")


if __name__ == "__main__":
    main()
