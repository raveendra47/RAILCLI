"""Refresh RAILCLI's static train timetable JSON from etrain.info.

Usage from the repository root:
    python -m src.scrapers.update_train_data --dry-run
    python -m src.scrapers.update_train_data --apply
    python -m src.scrapers.update_train_data --category "Vande Bharat" --apply

The updater only replaces a record after a valid schedule was fetched. It never
removes trains based on request failures or absence from a possibly partial
source list. Use --train-list to supply a fresh etrain_all_trains_list.json;
without it, the committed categorized_trains.json defines the trains to check.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

try:
    import cloudscraper
    from bs4 import BeautifulSoup
except ImportError as exc:  # pragma: no cover - helpful CLI error
    raise SystemExit(
        "Missing scraper dependencies. Install them with: "
        "pip install cloudscraper beautifulsoup4"
    ) from exc

# Support both `python -m src.scrapers.update_train_data` and direct execution.
try:
    from src.paths import PROJECT_ROOT, PROCESSED_DIR, TIMETABLE_DIR
except ImportError:  # pragma: no cover - direct invocation fallback
    PROJECT_ROOT = Path(__file__).resolve().parents[2]
    PROCESSED_DIR = PROJECT_ROOT / "data" / "processed"
    TIMETABLE_DIR = PROJECT_ROOT / "data" / "Trains"
else:
    PROJECT_ROOT = Path(PROJECT_ROOT)
    PROCESSED_DIR = Path(PROCESSED_DIR)
    TIMETABLE_DIR = Path(TIMETABLE_DIR)

CATEGORIZED_FILE = PROCESSED_DIR / "categorized_trains.json"
DEFAULT_LIST_CANDIDATES = (
    PROJECT_ROOT / "etrain_all_trains_list.json",
    PROCESSED_DIR / "etrain_all_trains_list.json",
)
MIN_STATIONS = 2


def clean_train_number(value: Any) -> str:
    """Normalize train numbers while preserving leading zeroes in strings."""
    text = str(value or "").strip()
    return text if text.isdigit() else ""


def category_filename(category: str) -> str:
    """Match the repository's existing category JSON naming convention."""
    name = category.strip().replace("/", "_")
    name = re.sub(r"[^A-Za-z0-9_-]+", "_", name)
    name = re.sub(r"_+", "_", name).strip("_")
    return f"{name}.json"


def load_categories(path: Path = CATEGORIZED_FILE) -> dict[str, list[str]]:
    if not path.is_file():
        raise FileNotFoundError(f"Train category file not found: {path}")
    with path.open("r", encoding="utf-8") as handle:
        raw = json.load(handle)
    categories = raw.get("categories") if isinstance(raw, dict) else None
    if not isinstance(categories, dict):
        raise ValueError(f"Expected a 'categories' object in {path}")

    result: dict[str, list[str]] = {}
    for category, values in categories.items():
        if not isinstance(values, list):
            continue
        numbers = list(dict.fromkeys(filter(None, (clean_train_number(v) for v in values))))
        if numbers:
            result[str(category).strip()] = numbers
    if not result:
        raise ValueError(f"No train numbers found in {path}")
    return result


def load_train_list(path: Path) -> list[dict[str, Any]]:
    """Read an etrain train-list JSON array or common wrapper object."""
    with path.open("r", encoding="utf-8") as handle:
        raw = json.load(handle)
    if isinstance(raw, dict):
        for key in ("trains", "data", "results"):
            if isinstance(raw.get(key), list):
                raw = raw[key]
                break
    if not isinstance(raw, list):
        raise ValueError(f"Expected a JSON array of trains in {path}")

    trains: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        number = clean_train_number(item.get("train_number") or item.get("number"))
        if not number or number in seen:
            continue
        seen.add(number)
        trains.append({
            "train_number": number,
            "train_name": str(item.get("train_name") or item.get("name") or "").strip(),
            "category": str(item.get("category") or item.get("train_type") or "").strip(),
        })
    if not trains:
        raise ValueError(f"No usable train records found in {path}")
    return trains


def build_targets(
    categories: dict[str, list[str]],
    train_list: list[dict[str, Any]] | None,
    selected_category: str | None,
) -> tuple[dict[str, list[dict[str, str]]], list[str]]:
    """Match source train entries to known category files; don't guess types."""
    category_by_number: dict[str, str] = {}
    for category, numbers in categories.items():
        for number in numbers:
            category_by_number[number] = category

    if train_list is None:
        source = [
            {"train_number": n, "train_name": "", "category": category}
            for category, numbers in categories.items()
            for n in numbers
        ]
    else:
        source = train_list

    known_by_lower = {category.casefold(): category for category in categories}
    targets: dict[str, list[dict[str, str]]] = defaultdict(list)
    unknown: list[str] = []
    seen: set[str] = set()

    for item in source:
        number = clean_train_number(item.get("train_number"))
        if not number or number in seen:
            continue
        seen.add(number)
        source_category = str(item.get("category") or "").strip()
        category = known_by_lower.get(source_category.casefold()) if source_category else None
        category = category or category_by_number.get(number)
        if not category:
            unknown.append(number)
            continue
        if selected_category and category.casefold() != selected_category.casefold():
            continue
        targets[category].append({
            "train_number": number,
            "train_name": str(item.get("train_name") or "").strip(),
        })

    return dict(targets), unknown


def parse_schedule(html: str, train_number: str, train_name: str) -> dict[str, Any] | None:
    soup = BeautifulSoup(html, "html.parser")
    table = None
    for candidate in soup.find_all("table"):
        classes = candidate.get("class") or []
        rows = candidate.find_all("tr")
        if "bx3_brl" in classes and len(rows) > 1:
            first_data_cells = rows[1].find_all("td")
            if len(first_data_cells) >= 5:
                table = candidate
                break
    if table is None:
        return None

    route: list[dict[str, Any]] = []
    for row in table.find_all("tr")[1:]:
        cells = row.find_all("td")
        if len(cells) < 5:
            continue

        code_tag = cells[0].find("small")
        name_tag = cells[2].find("div", class_="fixwelps")
        distance_tag = cells[2].find("div", class_="fixw70")
        station_code = code_tag.get_text(strip=True) if code_tag else ""
        station_name = name_tag.get_text(" ", strip=True) if name_tag else ""
        if not station_name:
            continue

        distance_text = re.sub(r"[^0-9]", "", distance_tag.get_text(strip=True)) if distance_tag else "0"
        distance = int(distance_text) if distance_text else 0

        timing_divs = cells[4].find_all("div", class_="nowrap")
        arrival_raw = timing_divs[0].get_text(" ", strip=True) if timing_divs else "-"
        departure_raw = timing_divs[1].get_text(" ", strip=True) if len(timing_divs) > 1 else "-"
        arrival = "-" if "source" in arrival_raw.casefold() else arrival_raw
        departure = "-" if "destination" in departure_raw.casefold() else departure_raw
        day_match = re.search(r"\(Day\s*(\d+)\)", f"{arrival_raw} {departure_raw}", re.I)

        route.append({
            "station_code": station_code,
            "station_name": station_name,
            "arrival": arrival,
            "departure": departure,
            "halt": "-",
            "distance_km": distance,
            "day": day_match.group(1) if day_match else "1",
        })

    if len(route) < MIN_STATIONS:
        return None

    return {
        "train_number": train_number,
        "train_name": train_name,
        "origin": route[0]["station_name"],
        "destination": route[-1]["station_name"],
        "total_stations": len(route),
        "route": route,
    }


def atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def load_existing(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError(f"Expected object keyed by train number in {path}")
    return data


def run(args: argparse.Namespace) -> int:
    categories = load_categories(Path(args.categories).resolve())
    list_path = Path(args.train_list).resolve() if args.train_list else next(
        (candidate for candidate in DEFAULT_LIST_CANDIDATES if candidate.is_file()), None
    )
    source_list = load_train_list(list_path) if list_path else None
    if source_list is None:
        print(f"Using committed category list: {CATEGORIZED_FILE}")
    else:
        print(f"Using latest train list: {list_path}")

    targets, unknown = build_targets(categories, source_list, args.category)
    total = sum(len(records) for records in targets.values())
    if not total:
        print("No trains matched. Check the category name or input list.", file=sys.stderr)
        return 2
    if unknown:
        print(f"Skipping {len(unknown)} trains without a known category (first 20): {', '.join(unknown[:20])}")

    scraper = cloudscraper.create_scraper(
        browser={"browser": "chrome", "platform": "windows", "desktop": True}
    )
    updates: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    failures: list[str] = []
    success_count = 0
    visited = 0

    for category, records in targets.items():
        category_path = TIMETABLE_DIR / category_filename(category)
        current = load_existing(category_path)
        print(f"\n{category}: checking {len(records)} trains ({len(current)} existing records)")

        for record in records:
            number = record["train_number"]
            train_name = record["train_name"] or str(
                current.get(number, {}).get("train_name", "")
            ).strip()
            url = f"https://etrain.info/train/{number}/schedule"
            visited += 1
            print(f"[{visited}/{total}] {number} {train_name}".rstrip(), end=" ... ", flush=True)
            try:
                response = scraper.get(url, timeout=args.timeout)
                if response.status_code != 200:
                    failures.append(number)
                    print(f"HTTP {response.status_code}; keeping existing data")
                    continue
                parsed = parse_schedule(response.text, number, train_name)
                if not parsed:
                    failures.append(number)
                    print("schedule missing/invalid; keeping existing data")
                    continue

                # Retain useful app-specific metadata absent from the source page.
                old = current.get(number)
                if isinstance(old, dict):
                    for key, value in old.items():
                        if key not in parsed:
                            parsed[key] = value
                updates[category][number] = parsed
                success_count += 1
                changed = not isinstance(old, dict) or old != parsed
                print(f"{'updated' if changed else 'unchanged'} ({parsed['total_stations']} stations)")
            except Exception as exc:
                failures.append(number)
                print(f"error: {exc}; keeping existing data")
            finally:
                if visited < total:
                    time.sleep(random.uniform(args.delay_min, args.delay_max))

    print("\nSummary")
    print(f"  Checked: {visited}")
    print(f"  Valid schedules: {success_count}")
    print(f"  Failed/invalid (existing records preserved): {len(failures)}")
    if failures:
        print(f"  Failed train numbers (first 50): {', '.join(failures[:50])}")

    if not args.apply:
        print("\nDRY RUN: no files changed. Re-run with --apply to write valid results.")
        return 0
    if not success_count:
        print("\nNo valid schedules were fetched; refusing to write files.", file=sys.stderr)
        return 1

    for category, fresh_records in updates.items():
        path = TIMETABLE_DIR / category_filename(category)
        data = load_existing(path)
        data.update(fresh_records)
        atomic_write_json(path, data)
        print(f"Wrote {len(fresh_records)} refreshed records to {path.relative_to(PROJECT_ROOT)}")

    print("\nDone. No records were removed; failed scrapes did not overwrite existing data.")
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write valid scraped records; default is dry-run")
    parser.add_argument("--category", help="only process one category, e.g. 'Vande Bharat'")
    parser.add_argument("--train-list", help="path to latest etrain train-list JSON (optional)")
    parser.add_argument("--categories", default=str(CATEGORIZED_FILE), help="categorized_trains.json path")
    parser.add_argument("--timeout", type=int, default=25, help="per-request timeout in seconds")
    parser.add_argument("--delay-min", type=float, default=2.0, help="minimum delay between requests")
    parser.add_argument("--delay-max", type=float, default=4.0, help="maximum delay between requests")
    args = parser.parse_args()
    if args.delay_min < 0 or args.delay_max < args.delay_min:
        parser.error("delay values must satisfy 0 <= --delay-min <= --delay-max")
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    return args


if __name__ == "__main__":
    try:
        raise SystemExit(run(parse_args()))
    except KeyboardInterrupt:
        print("\nInterrupted. No partial staged data was written.", file=sys.stderr)
        raise SystemExit(130)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(1)
