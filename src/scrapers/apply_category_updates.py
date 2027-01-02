"""Safely apply reviewed actionable timetable updates for RAILCLI categories.

Dry-run is the default. --apply updates only new, renamed, and endpoint/route-changed
trains. Removed trains remain in the existing timetable JSON.
"""
from __future__ import annotations

import argparse
import json
import random
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import cloudscraper

try:
    from src.paths import PROJECT_ROOT as _PROJECT_ROOT
    from src.paths import PROCESSED_DIR as _PROCESSED_DIR
    from src.paths import TIMETABLE_DIR as _TIMETABLE_DIR
except ImportError:
    _PROJECT_ROOT = Path(__file__).resolve().parents[2]
    _PROCESSED_DIR = _PROJECT_ROOT / "data" / "processed"
    _TIMETABLE_DIR = _PROJECT_ROOT / "data" / "processed" / "Routes"

from src.scrapers.update_train_data import parse_schedule

try:
    from src.scrapers.audit_log import record_operation
except Exception:  # logging must never break an apply
    def record_operation(*a, **k):
        return None

PROJECT_ROOT = Path(str(_PROJECT_ROOT))
PROCESSED_DIR = Path(str(_PROCESSED_DIR))
TIMETABLE_DIR = Path(str(_TIMETABLE_DIR))
CATEGORY_PATH = PROCESSED_DIR / "Trains" / "categorized_trains.json"

CATEGORY_MAP = {
    "Express/Mail": "Express_Mail.json",
    "Passenger/Local": "Passenger_Local.json",
    "Superfast": "Superfast.json",
}


def load_json(path: Path) -> Any:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def atomic_write(path: Path, data: Any) -> None:
    temp_path = path.with_name(path.name + ".tmp")
    with temp_path.open("w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
        handle.flush()
    temp_path.replace(path)


def backup(path: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = path.with_name(f"{path.name}.bak-{stamp}")
    shutil.copy2(path, target)
    return target


def category_slug(category: str) -> str:
    import re
    return re.sub(r"[^A-Za-z0-9]+", "_", category).strip("_").lower()


def run(args: argparse.Namespace) -> int:
    category = args.category
    timetable_path = TIMETABLE_DIR / CATEGORY_MAP[category]
    slug = category_slug(category)

    discovery_path = (Path(args.discovery).resolve() if args.discovery else
                      (PROCESSED_DIR / "Trains" / "Reports" / f"{slug}_discovery_report.json"))
    discovery = load_json(discovery_path)

    groups = {
        "new": {str(record["train_number"]) for record in discovery.get("new", [])},
        "renamed": {str(record["train_number"]) for record in discovery.get("renamed", [])},
        "endpoint_changed": {str(record["train_number"]) for record in discovery.get("changed_endpoints", [])},
    }
    targets = sorted(set().union(*groups.values()))
    if not targets:
        print(f"No actionable trains found for {category}.", file=sys.stderr)
        return 2

    existing = load_json(timetable_path)
    categories = load_json(CATEGORY_PATH)
    category_numbers = categories["categories"].get(category, [])

    print(f"{'APPLY' if args.apply else 'DRY RUN'}: {category} — {len(targets)} actionable trains")
    scraper = cloudscraper.create_scraper(browser={"browser": "chrome", "platform": "windows", "desktop": True})
    staged: dict[str, dict[str, Any]] = {}
    failures: list[dict[str, str]] = []

    for index, number in enumerate(targets, 1):
        group_names = "+".join(name for name, numbers in groups.items() if number in numbers)
        old = existing.get(number)
        old_name = str(old.get("train_name", "") or "") if isinstance(old, dict) else ""
        print(f"[{index}/{len(targets)}] {number} {group_names} ...", end=" ", flush=True)

        try:
            response = scraper.get(f"https://etrain.info/train/{number}/schedule", timeout=args.timeout)
            if response.status_code != 200:
                failures.append({"train_number": number, "reason": f"HTTP {response.status_code}"})
                print(f"HTTP {response.status_code}; keeping existing data")
                continue

            parsed = parse_schedule(response.text, number, old_name)
            if not parsed:
                failures.append({"train_number": number, "reason": "route/name missing or invalid"})
                print("invalid schedule; keeping existing data")
                continue

            if isinstance(old, dict):
                for key, value in old.items():
                    if key not in parsed:
                        parsed[key] = value

            staged[number] = parsed
            print(f"{'unchanged' if old == parsed else 'updated'}: {parsed['train_name']} ({parsed['total_stations']} stations)")
        except Exception as exc:
            failures.append({"train_number": number, "reason": str(exc)})
            print(f"error: {exc}; keeping existing data")

        if index < len(targets):
            time.sleep(random.uniform(args.delay_min, args.delay_max))

    print(f"\nSummary\n  Targeted: {len(targets)}\n  Valid schedules: {len(staged)}\n  Failed/invalid: {len(failures)}")

    if not args.apply:
        print("DRY RUN complete. No timetable or category files changed.")
        return 0

    if not staged:
        print("No valid schedules; refusing to write.", file=sys.stderr)
        return 1

    timetable_backup = backup(timetable_path)
    category_backup = backup(CATEGORY_PATH)

    updated = dict(existing)
    updated.update(staged)

    new_category_numbers = {str(value) for value in category_numbers}
    new_category_numbers.update(staged.keys())
    category_sorted = sorted(new_category_numbers)
    categories["categories"][category] = category_sorted

    metadata = categories.setdefault("metadata", {})
    metadata.setdefault("category_counts", {})[category] = len(category_sorted)
    metadata["total_categorized"] = sum(len(values) for values in categories["categories"].values())

    atomic_write(timetable_path, updated)
    atomic_write(CATEGORY_PATH, categories)

    report = {
        "category": category,
        "targeted": len(targets),
        "valid_schedules": len(staged),
        "failed_count": len(failures),
        "updated_numbers": sorted(staged),
        "failed": failures,
        "removed_trains_retained": True,
        "timetable_backup": str(timetable_backup.relative_to(PROJECT_ROOT)),
        "category_backup": str(category_backup.relative_to(PROJECT_ROOT)),
        "category_count": len(category_sorted),
    }
    report_path = PROCESSED_DIR / "Trains" / "Reports" / f"{slug}_apply_report.json"
    atomic_write(report_path, report)

    record_operation(
        kind="updation",
        title=f"apply_category_updates: {category} applied",
        summary=f"{category}: updated {len(staged)} trains (targeted {len(targets)}, failed {len(failures)}); "
                f"category count {len(category_sorted)}.",
        artifacts=[str(report_path.relative_to(PROJECT_ROOT)),
                   report["timetable_backup"], report["category_backup"]],
        details={"category": category, "targeted": len(targets),
                 "valid_schedules": len(staged), "failed_count": len(failures)},
    )

    print("\nApplied successfully")
    print(f"  Updated records: {len(staged)}")
    print(f"  Category count: {len(category_sorted)}")
    print(f"  Removed trains retained: yes")
    print(f"  Timetable backup: {timetable_backup.relative_to(PROJECT_ROOT)}")
    print(f"  Category backup: {category_backup.relative_to(PROJECT_ROOT)}")
    print(f"  Apply report: {report_path.relative_to(PROJECT_ROOT)}")
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="write valid actionable updates")
    mode.add_argument("--dry-run", action="store_true", help="preview without writing (default)")
    parser.add_argument("--category", choices=CATEGORY_MAP.keys(), required=True)
    parser.add_argument("--discovery", default=None)
    parser.add_argument("--timeout", type=int, default=25)
    parser.add_argument("--delay-min", type=float, default=1.5)
    parser.add_argument("--delay-max", type=float, default=3.0)
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    if args.delay_min < 0 or args.delay_max < args.delay_min:
        parser.error("delay values must satisfy 0 <= --delay-min <= --delay-max")
    return args


if __name__ == "__main__":
    try:
        raise SystemExit(run(parse_args()))
    except KeyboardInterrupt:
        print("Interrupted; no apply mode changes were written.", file=sys.stderr)
        raise SystemExit(130)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(1)
