"""Deduplicate data/Trains/*.json, backfill metadata from railgrid_trains.json,
sync categorized_trains.json, and export missing active non-suburban trains.

Usage:
    python3 scripts/backfill_trains_from_railgrid.py
"""
from __future__ import annotations

import glob
import json
import os
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TRAINS_DIR = ROOT / "data" / "processed" / "Routes"
RAILGRID_PATH = ROOT / "data" / "processed" / "railgrid_trains.json"
CAT_PATH = ROOT / "data" / "processed" / "Trains" / "categorized_trains.json"
MISSING_OUT = ROOT / "data" / "reference" / "missing_active_trains.json"
STATIONS_PATH = ROOT / "data" / "processed" / "Stations" / "stations_master.json"

FILE_TO_CATEGORY = {
    "Rajdhani.json": "Rajdhani",
    "Shatabdi.json": "Shatabdi",
    "Duronto.json": "Duronto",
    "Vande_Bharat.json": "Vande Bharat",
    "Jan_Shatabdi.json": "Jan Shatabdi",
    "Garib_Rath.json": "Garib Rath",
    "Humsafar.json": "Humsafar",
    "Suvidha.json": "Suvidha",
    "Superfast.json": "Superfast",
    "Express_Mail.json": "Express/Mail",
    "Amrit_Bharat.json": "Amrit Bharat",
    "Namo_Bharat.json": "Namo Bharat RRTS",
    "Passenger_Local.json": "Passenger/Local",
}

# Lower number = higher priority when deduplicating cross-file train numbers.
CANONICAL_PRIORITY = {
    "Namo_Bharat.json": 1,
    "Vande_Bharat.json": 2,
    "Rajdhani.json": 3,
    "Shatabdi.json": 4,
    "Duronto.json": 5,
    "Amrit_Bharat.json": 6,
    "Jan_Shatabdi.json": 7,
    "Garib_Rath.json": 8,
    "Humsafar.json": 9,
    "Suvidha.json": 10,
    "Superfast.json": 11,
    "Express_Mail.json": 12,
    "Passenger_Local.json": 13,
}

DAY_ABBR = {
    "mon": "Mon", "monday": "Mon",
    "tue": "Tue", "tuesday": "Tue",
    "wed": "Wed", "wednesday": "Wed",
    "thu": "Thu", "thursday": "Thu",
    "fri": "Fri", "friday": "Fri",
    "sat": "Sat", "saturday": "Sat",
    "sun": "Sun", "sunday": "Sun",
}
DAY_ORDER = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

TYPE_PRIORITY = {
    "Rajdhani": 1,
    "Shatabdi": 2,
    "Duronto": 3,
    "Vande Bharat": 4,
    "Tejas": 5,
    "Amrit Bharat": 6,
    "Jan Shatabdi": 7,
    "Garib Rath": 8,
    "Humsafar": 9,
    "Antyodaya": 10,
    "Superfast": 11,
    "Express": 12,
    "Mail": 13,
    "Passenger": 14,
    "MEMU": 15,
    "DEMU": 16,
    "Special": 17,
}


def norm_num(val: str) -> str:
    s = str(val or "").strip()
    return s.zfill(5) if s.isdigit() and len(s) < 5 else s


def norm_days(raw_days) -> list[str]:
    if not raw_days:
        return []
    found = set()
    for d in raw_days:
        key = str(d).strip().lower()
        abbr = DAY_ABBR.get(key) or DAY_ABBR.get(key[:3])
        if abbr:
            found.add(abbr)
    return [d for d in DAY_ORDER if d in found]


def main() -> None:
    rg_raw = json.loads(RAILGRID_PATH.read_text(encoding="utf-8"))
    rg_records = rg_raw["trains"] if isinstance(rg_raw, dict) else rg_raw
    rg_by_num: dict[str, dict] = {}
    for rec in rg_records:
        num = norm_num(rec.get("train_number", ""))
        if num:
            rg_by_num[num] = rec

    # 1. Load all data/Trains/*.json files
    files_data: dict[str, dict[str, dict]] = {}
    for path in sorted(TRAINS_DIR.glob("*.json")):
        files_data[path.name] = json.loads(path.read_text(encoding="utf-8"))

    # 2. Deduplicate across files, preserving richest metadata/route on canonical copy
    occurrences: dict[str, list[str]] = {}
    for fname, data in files_data.items():
        for tnum in data:
            occurrences.setdefault(norm_num(tnum), []).append(fname)

    dups_removed = 0
    for tnum, fnames in sorted(occurrences.items()):
        if len(fnames) <= 1:
            continue
        fnames_sorted = sorted(fnames, key=lambda fn: CANONICAL_PRIORITY.get(fn, 99))
        keeper_fn = fnames_sorted[0]
        keeper = files_data[keeper_fn][tnum]
        for drop_fn in fnames_sorted[1:]:
            dropped = files_data[drop_fn].pop(tnum)
            dups_removed += 1
            if not keeper.get("classes") and dropped.get("classes"):
                keeper["classes"] = dropped["classes"]
            if not keeper.get("run_days") and dropped.get("run_days"):
                keeper["run_days"] = dropped["run_days"]
            # Prefer fuller route when same train name
            k_name = str(keeper.get("train_name") or "").strip().upper()
            d_name = str(dropped.get("train_name") or "").strip().upper()
            if k_name == d_name and len(dropped.get("route") or []) > len(keeper.get("route") or []):
                keeper["route"] = dropped["route"]
                keeper["total_stations"] = len(dropped["route"])

    # 3. Backfill RailGrid metadata onto matching trains
    stats = Counter()
    all_local_nums: set[str] = set()
    new_categories: dict[str, list[str]] = {cat: [] for cat in FILE_TO_CATEGORY.values()}

    for fname in sorted(files_data.keys()):
        data = files_data[fname]
        cat_name = FILE_TO_CATEGORY.get(fname, fname[:-5])
        for tnum, rec in data.items():
            num = norm_num(tnum)
            all_local_nums.add(num)
            new_categories.setdefault(cat_name, []).append(num)
            rg = rg_by_num.get(num)
            if not rg:
                continue
            stats["matched"] += 1

            if not rec.get("run_days"):
                rg_days = norm_days(rg.get("operating_days"))
                if rg_days:
                    rec["run_days"] = rg_days
                    stats["run_days_filled"] += 1

            if not rec.get("classes"):
                rg_cls = [str(c).strip().upper() for c in (rg.get("classes") or []) if str(c).strip()]
                if rg_cls:
                    rec["classes"] = rg_cls
                    stats["classes_filled"] += 1

            zone = str(rg.get("zone_code") or "").strip().upper()
            if zone:
                rec["zone_code"] = zone
                stats["zone_code_set"] += 1

            ret = str(rg.get("return_train") or "").strip()
            if ret:
                rec["return_train"] = norm_num(ret)
                stats["return_train_set"] += 1

            status = str(rg.get("train_status") or "").strip().upper()
            if status:
                rec["train_status"] = status
                stats[f"status_{status}"] += 1

        out_path = TRAINS_DIR / fname
        out_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # 4. Sync categorized_trains.json 1:1 with data/Trains/*.json
    cat_doc = json.loads(CAT_PATH.read_text(encoding="utf-8"))
    for k in new_categories:
        new_categories[k] = sorted(set(new_categories[k]))
    cat_doc["categories"] = new_categories
    cat_meta = cat_doc.setdefault("metadata", {})
    cat_meta["total_trains"] = len(all_local_nums)
    cat_meta["deduplicated_cross_file"] = dups_removed
    cat_meta["railgrid_matched"] = stats["matched"]
    cat_meta["railgrid_run_days_filled"] = stats["run_days_filled"]
    cat_meta["railgrid_classes_filled"] = stats["classes_filled"]
    CAT_PATH.write_text(json.dumps(cat_doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # 5. Export missing ACTIVE non-suburban RailGrid trains (+ missing station endpoints)
    sm_doc = json.loads(STATIONS_PATH.read_text(encoding="utf-8"))
    sm_codes = {str(k).strip().upper() for k in sm_doc.get("code_lookup", {}).keys()}
    missing_endpoints = sorted({
        str(r.get(k) or "").strip().upper()
        for r in rg_records
        if r.get("train_status") == "ACTIVE"
        for k in ("origin_code", "destination_code")
        if r.get(k) and str(r.get(k)).strip().upper() not in sm_codes
    })

    missing_trains = []
    for num, rg in rg_by_num.items():
        if num in all_local_nums:
            continue
        if rg.get("train_status") != "ACTIVE":
            continue
        if rg.get("suburban_network"):
            continue
        missing_trains.append({
            "train_number": num,
            "train_name": rg.get("train_name", ""),
            "train_type": rg.get("train_type", ""),
            "service_type": rg.get("service_type", ""),
            "origin_code": rg.get("origin_code", ""),
            "origin_name": rg.get("origin_name", ""),
            "destination_code": rg.get("destination_code", ""),
            "destination_name": rg.get("destination_name", ""),
            "zone_code": rg.get("zone_code"),
            "departure_time": rg.get("departure_time"),
            "arrival_time": rg.get("arrival_time"),
            "total_distance_km": rg.get("total_distance_km"),
            "stop_count": rg.get("stop_count"),
            "classes": rg.get("classes") or [],
            "operating_days": norm_days(rg.get("operating_days")),
            "return_train": norm_num(rg.get("return_train")) if rg.get("return_train") else None,
        })

    missing_trains.sort(key=lambda r: (TYPE_PRIORITY.get(r["train_type"], 99), r["train_number"]))
    MISSING_OUT.parent.mkdir(parents=True, exist_ok=True)
    MISSING_OUT.write_text(
        json.dumps({
            "metadata": {
                "description": "Active non-suburban trains present in RailGrid (2026-11-25) but missing from data/Trains/*.json",
                "count": len(missing_trains),
                "by_type": dict(Counter(r["train_type"] for r in missing_trains).most_common()),
                "missing_endpoint_station_codes": missing_endpoints,
            },
            "trains": missing_trains,
        }, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    print("=== BACKFILL & DEDUPE SUMMARY ===")
    print(f"Duplicates removed across files: {dups_removed}")
    print(f"Unique trains in data/Trains/:   {len(all_local_nums):,}")
    print(f"Sum across category lists:       {sum(len(v) for v in new_categories.values()):,}")
    for k in ("matched", "run_days_filled", "classes_filled", "zone_code_set", "return_train_set", "status_ACTIVE", "status_HISTORICAL"):
        print(f"  {k}: {stats[k]:,}")
    print(f"Missing ACTIVE non-suburban exported: {len(missing_trains):,} -> {MISSING_OUT.relative_to(ROOT)}")
    print(f"Missing active endpoint codes:   {len(missing_endpoints)} -> {missing_endpoints}")


if __name__ == "__main__":
    main()
