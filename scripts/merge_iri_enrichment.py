"""Merge the IRI Wayback staging enrichment into stations_master.json.

Fill-only: staged zone/division/state values are applied only where the
master record is missing them, with *_source provenance set to
"indiarailinfo_wayback". Existing values are never overwritten (the 38
SCR-vs-SCoR zone disagreements are rename-era naming, master wins).
Coordinates are untouched (IRI snapshots carry none).

Dry-run is the default. --apply writes the master (timestamped backup under
%TEMP%/opencode/backups/ first) after printing before/after incomplete counts.

Usage:
    python scripts/merge_iri_enrichment.py            # dry-run plan
    python scripts/merge_iri_enrichment.py --apply    # merge into master
"""

import argparse
import json
import shutil
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MASTER = ROOT / "data" / "processed" / "Stations" / "stations_master.json"
STAGING = ROOT / "data" / "processed" / "iri_station_enrichment.json"
BACKUP_DIR = Path.home() / "AppData" / "Local" / "Temp" / "opencode" / "backups"
SOURCE_LABEL = "indiarailinfo_wayback"


def missing_fields(rec: dict) -> list[str]:
    out = []
    if not rec.get("zone"):
        out.append("zone")
    if not rec.get("division"):
        out.append("division")
    coords = rec.get("coordinates") or {}
    if not coords.get("lat") or not coords.get("lon"):
        out.append("coordinates")
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="write stations_master.json")
    args = ap.parse_args()

    master = json.loads(MASTER.read_text(encoding="utf-8"))
    staging = json.loads(STAGING.read_text(encoding="utf-8"))
    stations = master["all_stations_list"]
    by_code = {str(r.get("code") or "").upper(): r for r in stations}

    before = {c: missing_fields(r) for c, r in by_code.items() if missing_fields(r)}
    stats: Counter = Counter()
    for code, inc in staging.items():
        rec = by_code.get(code)
        if rec is None:
            stats["not_in_master"] += 1
            continue
        if inc.get("zone") and not rec.get("zone"):
            rec["zone"] = inc["zone"]
            rec["zone_source"] = SOURCE_LABEL
            stats["zone_filled"] += 1
        if inc.get("division") and not rec.get("division"):
            rec["division"] = inc["division"]
            rec["division_source"] = SOURCE_LABEL
            stats["division_filled"] += 1
        if inc.get("state") and not rec.get("state"):
            rec["state"] = inc["state"]
            rec["state_source"] = SOURCE_LABEL
            stats["state_filled"] += 1

    # Rebuild code_lookup from the mutated list (same objects).
    if "code_lookup" in master:
        master["code_lookup"] = {
            r["code"]: r for r in stations if r.get("code")
        }

    meta = master.setdefault("metadata", {})
    sources = meta.setdefault("enriched_sources", [])
    if "data/processed/iri_station_enrichment.json" not in sources:
        sources.append("data/processed/iri_station_enrichment.json")
    meta["enriched_at_fields"] = sorted(
        set(meta.get("enriched_at_fields", [])) | {"zone", "division", "state"}
    )

    after = {c: missing_fields(r) for c, r in by_code.items() if missing_fields(r)}
    print(f"incomplete before: {len(before)} -> after: {len(after)} (resolved {len(before) - len(after)})")
    print("fill stats:", dict(stats))
    print("patterns after:", dict(Counter("+".join(v) for v in after.values())))

    if not args.apply:
        print("dry-run: no files written (pass --apply to merge)")
        return

    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = BACKUP_DIR / f"stations_master.bak-iri-{stamp}.json"
    shutil.copyfile(MASTER, backup)
    print(f"backup: {backup}")
    MASTER.write_text(json.dumps(master, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {MASTER}")


if __name__ == "__main__":
    main()
