"""Backfill station zone/division/etc. from IndianRailInfo Wayback snapshots.

Live IRI is 403-blocked from this machine (even headed Chrome — see
reports/iri_pilot_comparison.csv: the Playwright pilot timed out on all 12
stations), so the working route is the Wayback Machine: every archived
station page is fetched as raw HTML (no verification wall) and parsed with
the pilot's label-anchored parser. Covered incomplete stations (CDX
harvest) are fetched newest-first, preferring snapshots from 2023+;
platforms are only taken from >=2023 snapshots (older captures are stale,
e.g. NDLS recorded 5 platforms pre-2019 vs the actual 16).

Results are staged in data/processed/iri_station_enrichment.json
(fill-only; stations_master.json is NOT modified — merge later via
enrich_master.py). Dry-run is the default; --apply writes the staging file.
HTML is cached under %TEMP%/opencode/iri_station_pilot/ (shared with the
pilot, so pilot fetches are reused) and re-runs skip already-staged codes.

Usage (from project root):
    python scripts/backfill_stations_iri.py --limit 10            # probe
    python scripts/backfill_stations_iri.py --apply               # bulk (likely-operational)
    python scripts/backfill_stations_iri.py --apply --group all   # all covered incomplete
"""

import argparse
import csv
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "scrapers"))
from indiarailinfo_station_pilot import fetch_snapshot, harvest_id_map, parse_snapshot  # noqa: E402

MASTER = ROOT / "data" / "processed" / "Stations" / "stations_master.json"
IRI_IDS = ROOT / "data" / "processed" / "iri_ids.json"
STAGING = ROOT / "data" / "processed" / "iri_station_enrichment.json"
REPORT = ROOT / "reports" / "iri_station_backfill_report.csv"
CLASSIFIED_DIR = ROOT / "data" / "processed" / "incomplete_classified"


def load_json(path: Path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def load_classified(name: str) -> set[str]:
    path = CLASSIFIED_DIR / f"{name}.json"
    if not path.exists():
        return set()
    data = json.loads(path.read_text(encoding="utf-8"))
    recs = data if isinstance(data, list) else data.get("stations", [])
    return {str(r.get("code") or "").upper() for r in recs if isinstance(r, dict)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="write staging enrichment JSON")
    ap.add_argument("--group", choices=["likely", "technical", "all"], default="likely")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--offset", type=int, default=0)
    args = ap.parse_args()

    master = load_json(MASTER, {})
    lookup = master.get("code_lookup") or {}
    incomplete = load_json(ROOT / "data" / "processed" / "incomplete_stations.json", {}).get("stations") or []
    inc_by_code = {s["code"]: s for s in incomplete}
    if args.group == "likely":
        wanted = load_classified("likely_operational")
    elif args.group == "technical":
        wanted = load_classified("technical_infrastructure")
    else:
        wanted = set(inc_by_code)

    staging = load_json(STAGING, {})
    id_map = harvest_id_map()
    # Refresh the on-disk ID cache alongside the in-memory map.
    IRI_IDS.parent.mkdir(parents=True, exist_ok=True)
    IRI_IDS.write_text(
        json.dumps({"stations": {c: {"id": e["id"], "url": e["url"], "ts": e["ts"]}
                                 for c, e in id_map.items()}}, indent=1, ensure_ascii=False),
        encoding="utf-8",
    )

    targets = sorted(c for c in wanted & set(inc_by_code) if c in id_map and c not in staging)
    print(f"[plan] group={args.group} covered targets={len(targets)} staged={len(staging)}", flush=True)
    targets = targets[args.offset:]
    if args.limit:
        targets = targets[: args.limit]

    rows: list[dict] = []
    for code in targets:
        entry = id_map[code]
        name = (lookup.get(code) or {}).get("name") or inc_by_code[code].get("name", "")
        row = {"code": code, "name": name, "status": "", "iri_id": entry["id"],
               "snapshot_ts": entry["ts"], "fetched_at": ""}
        t0 = time.time()
        try:
            html = fetch_snapshot(entry, code)
            f = parse_snapshot(html)
        except Exception as e:
            row["status"] = f"fetch_error:{type(e).__name__}"
            rows.append(row)
            print(f"[iri] {code:6s} {row['status']} ({time.time()-t0:.1f}s)", flush=True)
            continue

        fresh = entry["ts"] >= "2023"
        out = {}
        if f.get("zone_code"):
            out["zone"] = f["zone_code"]
        if f.get("division"):
            out["division"] = f["division"]
        if f.get("state"):
            out["state"] = f["state"]
        if f.get("district"):
            out["district"] = f["district"]
        if f.get("pin"):
            out["pin"] = f["pin"]
        if f.get("elevation"):
            out["elevation"] = f["elevation"]
        if f.get("category"):
            out["category"] = f["category"]
        if f.get("type"):
            out["type"] = f["type"]
        if f.get("platforms") and fresh:
            out["platforms"] = f["platforms"]
        out["iri_id"] = entry["id"]
        out["snapshot_ts"] = entry["ts"]
        out["source"] = "indiarailinfo_wayback"
        staging[code] = out
        row["status"] = "ok" if (out.get("zone") or out.get("division")) else "parsed_empty"
        row["zone"] = out.get("zone", "")
        row["division"] = out.get("division", "")
        row["platforms"] = out.get("platforms", "")
        row["fetched_at"] = datetime.now(timezone.utc).isoformat()
        rows.append(row)
        print(f"[iri] {code:6s} id={entry['id']} ts={entry['ts']} zone={out.get('zone','')} "
              f"div={out.get('division','')} pf={out.get('platforms','-')} ({time.time()-t0:.1f}s)", flush=True)
        time.sleep(0.5)

    REPORT.parent.mkdir(parents=True, exist_ok=True)
    new_file = not REPORT.exists()
    with open(REPORT, "a", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["code", "name", "status", "iri_id", "snapshot_ts",
                                           "fetched_at", "zone", "division", "platforms"],
                           extrasaction="ignore")
        if new_file:
            w.writeheader()
        w.writerows(rows)
    if args.apply:
        STAGING.write_text(json.dumps(staging, indent=1, ensure_ascii=False, sort_keys=True), encoding="utf-8")
        print(f"[apply] wrote {STAGING} ({len(staging)} stations staged)")
    ok = sum(1 for r in rows if r["status"] == "ok")
    print(f"[done] ok={ok}/{len(rows)} apply={args.apply} report={REPORT}")


if __name__ == "__main__":
    main()
