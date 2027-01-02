"""Discover trains listed by category on etrain.info and compare them with RAILCLI data.

Example:
    python -m src.scrapers.discover_category_trains --category "Express/Mail" --pages 1 --dry-run
    python -m src.scrapers.discover_category_trains --category "Express/Mail"

The script only discovers and reports differences by default. It does not change
existing timetable JSON or categorized_trains.json.
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
import time
from pathlib import Path
from typing import Any

import cloudscraper
from bs4 import BeautifulSoup

try:
    from src.paths import PROJECT_ROOT as _PROJECT_ROOT
    from src.paths import PROCESSED_DIR as _PROCESSED_DIR
    from src.paths import TIMETABLE_DIR as _TIMETABLE_DIR
except ImportError:
    _PROJECT_ROOT = Path(__file__).resolve().parents[2]
    _PROCESSED_DIR = _PROJECT_ROOT / "data" / "processed"
    _TIMETABLE_DIR = _PROJECT_ROOT / "data" / "processed" / "Routes"

PROJECT_ROOT = Path(str(_PROJECT_ROOT))
PROCESSED_DIR = Path(str(_PROCESSED_DIR))
TIMETABLE_DIR = Path(str(_TIMETABLE_DIR))

CATEGORY_MAP = {
    "Express/Mail": ("EXP-TRAINS", "Express_Mail.json"),
    "Superfast": ("SF-TRAINS", "Superfast.json"),
    "Passenger/Local": ("PASS-TRAINS", "Passenger_Local.json"),
}


def clean_train_number(value: Any) -> str:
    text = str(value or "").strip()
    return text if text.isdigit() else ""


def parse_list_page(html: str, category: str) -> tuple[list[dict[str, str]], int | None]:
    soup = BeautifulSoup(html, "html.parser")
    records: list[dict[str, str]] = []

    table = soup.find("table")
    if table:
        for row in table.find_all("tr"):
            cells = row.find_all("td")
            if len(cells) < 4:
                continue

            number_tag = cells[0].find("a") or cells[0]
            name_tag = cells[1].find("a") or cells[1]
            number_text = number_tag.get_text(" ", strip=True)
            number_match = re.search(r"\d{5}", number_text)
            number = number_match.group(0) if number_match else ""
            if not number:
                continue

            records.append({
                "train_number": number,
                "train_name": name_tag.get_text(" ", strip=True).upper(),
                "category": category,
                "starting_station": cells[2].get_text(" ", strip=True).upper(),
                "terminating_station": cells[3].get_text(" ", strip=True).upper(),
            })

    total_pages = None
    title_match = re.search(r"\bPage\s+\d+\s+(?:of|/)\s+(\d+)\b", soup.title.get_text(" ", strip=True) if soup.title else "", re.I)
    if title_match:
        total_pages = int(title_match.group(1))

    if total_pages is None:
        page_numbers = []
        for link in soup.find_all("a", href=re.compile(r"[?&]page=\d+")):
            match = re.search(r"[?&]page=(\d+)", str(link.get("href", "")))
            if match:
                page_numbers.append(int(match.group(1)))
        if page_numbers:
            total_pages = max(page_numbers)

    unique = {r["train_number"]: r for r in records}
    return list(unique.values()), total_pages


def load_existing(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError(f"Expected an object keyed by train number in {path}")
    return data


def compare(source: list[dict[str, str]], existing: dict[str, Any], category: str) -> dict[str, Any]:
    source_by_number = {record["train_number"]: record for record in source}
    source_numbers = set(source_by_number)
    existing_numbers = {clean_train_number(number) for number in existing if clean_train_number(number)}

    new_numbers = sorted(source_numbers - existing_numbers)
    removed_numbers = sorted(existing_numbers - source_numbers)

    renamed = []
    changed_endpoints = []
    for number in sorted(source_numbers & existing_numbers):
        record = existing[number]
        source_record = source_by_number[number]
        old_name = str(record.get("train_name", "")).strip().upper()
        new_name = source_record["train_name"].strip().upper()
        if old_name and new_name and old_name != new_name:
            renamed.append({"train_number": number, "old": old_name, "new": new_name})

        old_origin = str(record.get("origin", "")).strip().upper()
        old_destination = str(record.get("destination", "")).strip().upper()
        new_origin = source_record["starting_station"]
        new_destination = source_record["terminating_station"]
        if old_origin and old_destination and new_origin and new_destination:
            if (old_origin != new_origin) or (old_destination != new_destination):
                changed_endpoints.append({
                    "train_number": number,
                    "old": [old_origin, old_destination],
                    "new": [new_origin, new_destination],
                })

    return {
        "category": category,
        "source_count": len(source_numbers),
        "existing_count": len(existing_numbers),
        "new": [source_by_number[number] for number in new_numbers],
        "removed": sorted(removed_numbers),
        "renamed": renamed,
        "changed_endpoints": changed_endpoints,
        "new_count": len(new_numbers),
        "removed_count": len(removed_numbers),
        "renamed_count": len(renamed),
        "changed_endpoints_count": len(changed_endpoints),
    }


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        f"# Train discovery report: {report['category']}",
        "",
        f"- Source trains: {report['source_count']}",
        f"- Existing trains: {report['existing_count']}",
        f"- New trains: {report['new_count']}",
        f"- Removed trains ignored for this review: {report['removed_count']}",
        f"- Renamed trains: {report['renamed_count']}",
        f"- Endpoint changes: {report['changed_endpoints_count']}",
        "",
        "## New trains",
        "",
    ]
    if report["new"]:
        lines.append("| Number | Name | Starting | Terminating |")
        lines.append("|---|---|---|---|")
        for record in report["new"]:
            lines.append("| {train_number} | {train_name} | {starting_station} | {terminating_station} |".format(**record))
    else:
        lines.append("No new trains found.")

    lines.extend(["", "## Renamed trains", ""])
    if report["renamed"]:
        lines.append("| Number | Old | New |")
        lines.append("|---|---|---|")
        for record in report["renamed"]:
            lines.append(f"| {record['train_number']} | {record['old']} | {record['new']} |")
    else:
        lines.append("No renamed trains found.")

    lines.extend(["", "## Endpoint changes", ""])
    if report["changed_endpoints"]:
        lines.append("| Number | Old route | New route |")
        lines.append("|---|---|---|")
        for record in report["changed_endpoints"]:
            lines.append(f"| {record['train_number']} | {' -> '.join(record['old'])} | {' -> '.join(record['new'])} |")
    else:
        lines.append("No endpoint changes found.")

    return "\n".join(lines) + "\n"


def run(args: argparse.Namespace) -> int:
    if args.category not in CATEGORY_MAP:
        raise ValueError(f"Unsupported category. Available: {', '.join(CATEGORY_MAP)}")

    source_code, existing_filename = CATEGORY_MAP[args.category]
    existing_path = TIMETABLE_DIR / existing_filename
    existing = load_existing(existing_path)

    scraper = cloudscraper.create_scraper(browser={"browser": "chrome", "platform": "windows", "desktop": True})
    source: dict[str, dict[str, str]] = {}
    failures: list[int] = []
    total_pages = args.pages

    if total_pages:
        page_numbers = range(1, total_pages + 1)
    else:
        page_numbers = range(1, 96)

    for page in page_numbers:
        detected_pages = None
        url = f"https://etrain.info/list/{source_code}?page={page}"
        print(f"[{page}] Fetching {url} ...", end=" ", flush=True)
        try:
            response = scraper.get(url, timeout=args.timeout)
            if response.status_code != 200:
                failures.append(page)
                print(f"HTTP {response.status_code}")
                continue

            records, detected_pages = parse_list_page(response.text, args.category)
            if detected_pages and total_pages is None:
                total_pages = detected_pages
            if not records:
                failures.append(page)
                print("no records parsed")
                continue

            for record in records:
                source.setdefault(record["train_number"], record)
            print(f"{len(records)} trains")
        except Exception as exc:
            failures.append(page)
            print(f"error: {exc}")

        if args.pages is None and detected_pages is not None and page >= detected_pages:
            break
        if args.pages is not None:
            should_sleep = page < args.pages
        else:
            should_sleep = page < (total_pages or 95)
        if should_sleep:
            time.sleep(random.uniform(args.delay_min, args.delay_max))

    report = compare(list(source.values()), existing, args.category)
    report["failed_pages"] = sorted(failures)
    report["failed_page_count"] = len(failures)

    slug = category_slug(args.category)
    output_path = (Path(args.output).resolve() if args.output else
                   (PROCESSED_DIR / "Trains" / "Reports" / f"discovered_{slug}.json"))
    report_path = (Path(args.report).resolve() if args.report else
                   (PROCESSED_DIR / "Trains" / "Reports" / f"{slug}_discovery_report.json"))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.parent.mkdir(parents=True, exist_ok=True)

    output_path.write_text(json.dumps(list(source.values()), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    markdown_path = report_path.with_suffix(".md")
    markdown_path.write_text(render_markdown(report), encoding="utf-8")

    print("\nDiscovery complete")
    print(f"  Source trains: {report['source_count']}")
    print(f"  Existing trains: {report['existing_count']}")
    print(f"  New trains: {report['new_count']}")
    print(f"  Removed trains: {report['removed_count']}")
    print(f"  Renamed trains: {report['renamed_count']}")
    print(f"  Endpoint changes: {report['changed_endpoints_count']}")
    print(f"  Failed pages: {report['failed_page_count']}")
    print(f"  Train list: {output_path.relative_to(PROJECT_ROOT)}")
    print(f"  JSON report: {report_path.relative_to(PROJECT_ROOT)}")
    print(f"  Markdown report: {markdown_path.relative_to(PROJECT_ROOT)}")

    if failures:
        print(f"  Failed page numbers: {', '.join(map(str, failures[:50]))}", file=sys.stderr)
    return 0


def category_slug(category: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", category).strip("_").lower()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--category", default="Express/Mail", help="Category from the CATEGORY_MAP")
    parser.add_argument("--pages", type=int, help="Scrape only this many pages (1..N)")
    parser.add_argument("--output", default=None, help="Discovered train-list JSON")
    parser.add_argument("--report", default=None, help="JSON comparison report")
    parser.add_argument("--timeout", type=int, default=25)
    parser.add_argument("--delay-min", type=float, default=1.5)
    parser.add_argument("--delay-max", type=float, default=3.0)
    parser.add_argument("--dry-run", action="store_true", help="Deprecated; discovery never edits timetable JSON")
    args = parser.parse_args()
    if args.pages is not None and args.pages < 1:
        parser.error("--pages must be at least 1")
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    if args.delay_min < 0 or args.delay_max < args.delay_min:
        parser.error("delay values must satisfy 0 <= --delay-min <= --delay-max")
    return args


if __name__ == "__main__":
    try:
        raise SystemExit(run(parse_args()))
    except KeyboardInterrupt:
        raise SystemExit(130)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(1)
