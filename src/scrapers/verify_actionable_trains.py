"""Dry-run verification of new, renamed, and endpoint-changed Express/Mail trains.

Fetches the etrain.info schedule for each actionable train and produces JSON/Markdown
review reports. It never writes timetable or category files.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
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

PROJECT_ROOT = Path(str(_PROJECT_ROOT))
PROCESSED_DIR = Path(str(_PROCESSED_DIR))
TIMETABLE_DIR = Path(str(_TIMETABLE_DIR))

CATEGORY_MAP = {
    "Express/Mail": "Express_Mail.json",
    "Passenger/Local": "Passenger_Local.json",
    "Superfast": "Superfast.json",
}


def load_json(path: Path) -> Any:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Actionable timetable verification",
        "",
        f"- Category: {report['category']}",
        f"- Target trains: {report['target_count']}",
        f"- Verified schedules: {report['verified_count']}",
        f"- Failed schedules: {report['failed_count']}",
        f"- Schedule name changes: {report['name_change_count']}",
        f"- Schedule endpoint changes: {report['endpoint_change_count']}",
        f"- Route mismatches with existing data: {report['route_change_count']}",
        "",
        "## Verified schedules",
        "",
        "| Number | Group | Source name | Fetched name | Origin | Destination | Stations | Route differs |",
        "|---|---|---|---|---|---|---:|---|",
    ]

    for item in report["verified"]:
        route_diff = "yes" if item["route_differs"] else "no"
        lines.append("| {train_number} | {groups} | {source_name} | {fetched_name} | {origin} | {destination} | {stations} | {route_diff} |".format(**item, route_diff=route_diff))

    lines.extend(["", "## Failed schedules", ""])
    if report["failed"]:
        for item in report["failed"]:
            lines.append(f"- {item['train_number']} — {item['reason']}")
    else:
        lines.append("No schedule failures.")

    return "\n".join(lines) + "\n"


def run(args: argparse.Namespace) -> int:
    category = args.category
    if category not in CATEGORY_MAP:
        raise ValueError(f"Unsupported category. Available: {', '.join(CATEGORY_MAP)}")

    slug = category.lower().replace("/", "_").replace(" ", "_")
    discovery_path = (Path(args.discovery).resolve() if args.discovery else
                      (PROCESSED_DIR / "Trains" / "Reports" / f"{slug}_discovery_report.json"))
    existing_path = TIMETABLE_DIR / CATEGORY_MAP[category]
    discovery = load_json(discovery_path)
    existing = load_json(existing_path)

    source_by_number = {
        str(record["train_number"]): record
        for record in discovery.get("new", [])
    }

    groups: dict[str, set[str]] = {"new": set(), "renamed": set(), "endpoint_changed": set()}
    groups["new"] = {str(record["train_number"]) for record in discovery.get("new", [])}
    groups["renamed"] = {str(record["train_number"]) for record in discovery.get("renamed", [])}
    groups["endpoint_changed"] = {str(record["train_number"]) for record in discovery.get("changed_endpoints", [])}

    targets = sorted(set().union(*groups.values()))
    scraper = cloudscraper.create_scraper(browser={"browser": "chrome", "platform": "windows", "desktop": True})

    verified: list[dict[str, Any]] = []
    failed: list[dict[str, str]] = []
    name_changes = 0
    endpoint_changes = 0
    route_changes = 0

    for index, number in enumerate(targets, 1):
        group_names = "+".join(name for name, numbers in groups.items() if number in numbers)
        source_record = source_by_number.get(number, {})
        source_name = str(source_record.get("train_name", "")).upper()
        print(f"[{index}/{len(targets)}] {number} {group_names} ...", end=" ", flush=True)

        try:
            response = scraper.get(f"https://etrain.info/train/{number}/schedule", timeout=args.timeout)
            if response.status_code != 200:
                failed.append({"train_number": number, "reason": f"HTTP {response.status_code}"})
                print(f"HTTP {response.status_code}")
            else:
                parsed = parse_schedule(response.text, number, source_name)
                if not parsed:
                    failed.append({"train_number": number, "reason": "route/name missing or invalid"})
                    print("invalid schedule")
                else:
                    old = existing.get(number)
                    old_route = old.get("route", []) if isinstance(old, dict) else []
                    route_differs = bool(old_route) and old_route != parsed["route"]

                    fetched_name = str(parsed["train_name"] or "").upper()
                    old_name = str(old.get("train_name", "") or "").upper() if isinstance(old, dict) else ""
                    name_differs = bool(old_name and fetched_name and old_name != fetched_name)
                    endpoint_differs = bool(old) and (
                        str(old.get("origin", "")).upper() != str(parsed["origin"] or "").upper()
                        or str(old.get("destination", "")).upper() != str(parsed["destination"] or "").upper()
                    )

                    name_changes += int(name_differs)
                    endpoint_changes += int(endpoint_differs)
                    route_changes += int(route_differs)

                    verified.append({
                        "train_number": number,
                        "groups": group_names,
                        "source_name": source_name or old_name,
                        "fetched_name": fetched_name,
                        "origin": parsed["origin"],
                        "destination": parsed["destination"],
                        "stations": parsed["total_stations"],
                        "route_differs": route_differs,
                        "name_differs": name_differs,
                        "endpoint_differs": endpoint_differs,
                    })
                    print(f"verified: {fetched_name} ({parsed['total_stations']} stations)")
        except Exception as exc:
            failed.append({"train_number": number, "reason": str(exc)})
            print(f"error: {exc}")

        if index < len(targets):
            time.sleep(random.uniform(args.delay_min, args.delay_max))

    report = {
        "category": category,
        "target_count": len(targets),
        "verified_count": len(verified),
        "failed_count": len(failed),
        "name_change_count": name_changes,
        "endpoint_change_count": endpoint_changes,
        "route_change_count": route_changes,
        "verified": verified,
        "failed": failed,
    }

    json_path = (Path(args.output).resolve() if args.output else
                 (PROCESSED_DIR / "Trains" / "Reports" / f"{slug}_actionable_verification.json"))
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    md_path = json_path.with_suffix(".md")
    md_path.write_text(render_markdown(report), encoding="utf-8")

    print("\nVerification complete")
    print(f"  Targets: {report['target_count']}")
    print(f"  Verified: {report['verified_count']}")
    print(f"  Failed: {report['failed_count']}")
    print(f"  Name changes: {report['name_change_count']}")
    print(f"  Endpoint changes: {report['endpoint_change_count']}")
    print(f"  Route differs: {report['route_change_count']}")
    print(f"  JSON: {json_path.relative_to(PROJECT_ROOT)}")
    print(f"  Markdown: {md_path.relative_to(PROJECT_ROOT)}")
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--discovery", default=None)
    parser.add_argument("--output", default=None)
    parser.add_argument("--timeout", type=int, default=25)
    parser.add_argument("--delay-min", type=float, default=1.5)
    parser.add_argument("--delay-max", type=float, default=3.0)
    parser.add_argument("--category", choices=CATEGORY_MAP.keys(), default="Express/Mail")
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
        print("Interrupted; no files were modified.", file=sys.stderr)
        raise SystemExit(130)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(1)
