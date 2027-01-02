"""
extract_incomplete.py
Finds all stations in stations_master.json that still miss any of:
  zone, division, coordinates

Writes:
  data/processed/incomplete_stations.json  (full records + patterns)
  data/processed/incomplete_stations.csv   (flat summary for spreadsheets)
"""

import json
import csv
from pathlib import Path
from collections import Counter

MASTER_PATH = Path("data/processed/Stations/stations_master.json")
OUT_JSON    = Path("data/processed/incomplete_stations.json")
OUT_CSV     = Path("data/processed/incomplete_stations.csv")


def is_missing(v):
    if v is None:
        return True
    if isinstance(v, str) and v.strip() == "":
        return True
    if isinstance(v, (list, dict)) and len(v) == 0:
        return True
    return False


def has_coords(c):
    if not isinstance(c, dict):
        return False
    return c.get("lat") is not None and c.get("lon") is not None


def main():
    with open(MASTER_PATH, encoding="utf-8") as f:
        master = json.load(f)

    stations = master["all_stations_list"]
    print(f"Total stations: {len(stations)}")

    # ---- classify each station by what's missing ----
    incomplete = []
    pattern_count = Counter()

    for r in stations:
        missing = []
        if is_missing(r.get("zone")):
            missing.append("zone")
        if is_missing(r.get("division")):
            missing.append("division")
        if not has_coords(r.get("coordinates")):
            missing.append("coordinates")

        if not missing:
            continue

        pattern = "+".join(missing)
        pattern_count[pattern] += 1

        incomplete.append({
            "code":            r.get("code"),
            "name":            r.get("name"),
            "district":        r.get("district"),
            "state":           r.get("state"),
            "trains_passing":  r.get("trains_passing", 0),
            "missing":         missing,
            "missing_pattern": pattern,
            "current_zone":        r.get("zone"),
            "current_division":    r.get("division"),
            "current_coordinates": r.get("coordinates"),
        })

    print(f"\nStations with at least one missing field: {len(incomplete)}")
    print(f"Fully complete stations: {len(stations) - len(incomplete)}")

    # ---- breakdown by pattern ----
    print("\n=== Breakdown by what's missing ===")
    for pattern, count in pattern_count.most_common():
        print(f"  {pattern:<35s} {count:>5}")

    # ---- trains_passing distribution ----
    print("\n=== How many trains pass through these incomplete stations? ===")
    buckets = Counter()
    for r in incomplete:
        tp = r["trains_passing"] or 0
        if tp == 0:      buckets["0 trains"]      += 1
        elif tp <= 5:    buckets["1-5 trains"]    += 1
        elif tp <= 20:   buckets["6-20 trains"]   += 1
        elif tp <= 50:   buckets["21-50 trains"]  += 1
        else:            buckets["50+ trains"]    += 1

    for k in ["0 trains", "1-5 trains", "6-20 trains", "21-50 trains", "50+ trains"]:
        if buckets.get(k):
            print(f"  {k:<18s} {buckets[k]:>5}")

    # ---- high-value incomplete (trains_passing >= 5) ----
    high_value = [r for r in incomplete if (r["trains_passing"] or 0) >= 5]
    high_value.sort(key=lambda r: -(r["trains_passing"] or 0))

    print(f"\n=== High-value incomplete (trains_passing >= 5): {len(high_value)} ===")
    if high_value:
        print("Top 30:")
        for r in high_value[:30]:
            print(f"  {r['code']:<10s} {r['name'][:35]:<35s} "
                  f"trains={r['trains_passing']:<4} missing={r['missing_pattern']}")

    # ---- save JSON ----
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump({
            "generated_from":    str(MASTER_PATH),
            "total_incomplete":  len(incomplete),
            "pattern_counts":    dict(pattern_count),
            "stations":          incomplete,
        }, f, ensure_ascii=False, indent=2)
    print(f"\nSaved: {OUT_JSON}")

    # ---- save CSV ----
    with open(OUT_CSV, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=[
            "code", "name", "district", "state", "trains_passing",
            "missing_pattern", "current_zone", "current_division",
        ])
        writer.writeheader()
        for r in incomplete:
            writer.writerow({
                "code":             r["code"],
                "name":             r["name"],
                "district":         r["district"],
                "state":            r["state"],
                "trains_passing":   r["trains_passing"],
                "missing_pattern":  r["missing_pattern"],
                "current_zone":     r["current_zone"],
                "current_division": r["current_division"],
            })
    print(f"Saved: {OUT_CSV}")


if __name__ == "__main__":
    main()