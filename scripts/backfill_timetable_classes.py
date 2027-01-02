"""Backfill missing `classes` in data/Trains/*.json from category consensus.

Some timetable files (e.g. Vande_Bharat.json) were scraped without a classes
field, leaving shard/UI class lists empty (web Trains tab then invented
generic 1A/2A/3A/SL chips). Rule: per category (FILE_CATEGORIES), compute the
mode classes tuple among entries that have classes; fill missing entries
only when that mode covers >=95% of present entries (homogeneous category).
Passenger/Local additionally requires a passenger-like train name.
Heterogeneous categories (Express_Mail, Superfast) are left untouched —
the web All-Classes flow discovers real classes from the availability API.
Backups go to %TEMP%/opencode/backups/. Report: reports/classes_backfill_report.csv.

Run from project root:  python scripts/backfill_timetable_classes.py [--dry-run]
"""

import argparse
import csv
import json
import re
import shutil
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))
import build_railtools_pages as brp  # noqa: E402

BACKUP_DIR = Path.home() / "AppData" / "Local" / "Temp" / "opencode" / "backups"
REPORT = ROOT / "reports" / "classes_backfill_report.csv"
PURITY = 0.95
PASSENGER_NAME_RE = re.compile(r"PASSENGER|MEMU|DEMU|LOCAL", re.I)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    # Pass 1: per-category consensus from entries that carry classes.
    per_cat = {}
    files = {}
    for path in sorted((ROOT / "data" / "processed" / "Routes").glob("*.json")):
        category = brp.FILE_CATEGORIES.get(path.name)
        if not category:
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        items = data.items() if isinstance(data, dict) else [(None, t) for t in data]
        entries = [(str(num), t) for num, t in items if isinstance(t, dict)]
        files[path] = (category, data, entries)
        bucket = per_cat.setdefault(category, Counter())
        for _num, t in entries:
            if t.get("classes"):
                bucket[tuple(t["classes"])] += 1

    defaults = {}
    for category, counter in per_cat.items():
        total = sum(counter.values())
        if not total:
            continue
        mode, mode_n = counter.most_common(1)[0]
        purity = mode_n / total
        if purity >= PURITY:
            defaults[category] = list(mode)
            print(f"{category}: mode {mode} purity {purity:.1%} ({mode_n}/{total}) -> fill rule ON")
        else:
            print(f"{category}: mode {mode} purity {purity:.1%} -> heterogeneous, SKIP")

    # Pass 2: fill missing entries in eligible categories.
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    report_rows = []
    for path, (category, data, entries) in files.items():
        default = defaults.get(category)
        filled = 0
        for num, t in entries:
            if t.get("classes"):
                continue
            action = "skip_heterogeneous_category"
            if default:
                if category == "Passenger/Local" and not PASSENGER_NAME_RE.search(t.get("train_name") or ""):
                    action = "skip_passenger_name_guard"
                else:
                    action = "filled_category_mode"
                    t["classes"] = list(default)
                    filled += 1
            report_rows.append({"train": num, "train_name": t.get("train_name") or "",
                                "file": path.name, "category": category,
                                "classes": "|".join(t.get("classes") or []), "action": action})
        if filled and not args.dry_run:
            shutil.copyfile(path, BACKUP_DIR / (path.name + ".bak-classesfill"))
            text = path.read_text(encoding="utf-8")
            indent = 2 if '\n  "' in text[:2000] else 1
            path.write_text(json.dumps(data, indent=indent, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"{path.name}: filled={filled} (dry_run={args.dry_run})")

    if not args.dry_run:
        REPORT.parent.mkdir(parents=True, exist_ok=True)
        with open(REPORT, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=["train", "train_name", "file", "category", "classes", "action"])
            w.writeheader()
            w.writerows(report_rows)
        print(f"wrote {REPORT} ({len(report_rows)} missing-class entries reviewed)")
    else:
        from collections import Counter as C
        print("dry-run actions:", dict(C(r["action"] for r in report_rows)))


if __name__ == "__main__":
    main()
