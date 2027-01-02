"""Refresh RAILCLI's static timetables from etrain.info.

Run from the repository root:
    python -m src.scrapers.update_train_data --category "Vande Bharat" --dry-run
    python -m src.scrapers.update_train_data --category "Vande Bharat" --apply

Dry-run is the default. Schedules are only staged when the route and train name
can be validated. Failed requests never remove or overwrite existing records.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import subprocess
import tempfile
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

try:
    import cloudscraper
    from bs4 import BeautifulSoup
except ImportError as exc:
    raise SystemExit("Install dependencies with: pip install cloudscraper beautifulsoup4") from exc

try:
    from src.paths import PROJECT_ROOT, PROCESSED_DIR, TIMETABLE_DIR
except ImportError:
    PROJECT_ROOT = Path(__file__).resolve().parents[2]
    PROCESSED_DIR = PROJECT_ROOT / "data" / "processed"
    TIMETABLE_DIR = PROJECT_ROOT / "data" / "processed" / "Routes"
PROJECT_ROOT = Path(PROJECT_ROOT)
PROCESSED_DIR = Path(PROCESSED_DIR)
TIMETABLE_DIR = Path(TIMETABLE_DIR)

try:
    from src.scrapers.audit_log import record_operation
except Exception:  # logging must never break an apply
    def record_operation(*a, **k):
        return None

CATEGORIZED_FILE = PROCESSED_DIR / "Trains" / "categorized_trains.json"
DEFAULT_LIST_CANDIDATES = (PROJECT_ROOT / "etrain_all_trains_list.json", PROCESSED_DIR / "Trains" / "etrain_all_trains_list.json")
MIN_STATIONS = 2


def clean_train_number(value: Any) -> str:
    text = str(value or "").strip()
    return text if text.isdigit() else ""


def category_filename(category: str) -> str:
    name = category.strip().replace("/", "_")
    name = re.sub(r"[^A-Za-z0-9_-]+", "_", name)
    return f"{re.sub(r'_+', '_', name).strip('_')}.json"


def load_categories(path: Path) -> dict[str, list[str]]:
    with path.open(encoding="utf-8") as handle:
        raw = json.load(handle)
    categories = raw.get("categories") if isinstance(raw, dict) else None
    if not isinstance(categories, dict):
        raise ValueError(f"Expected a 'categories' object in {path}")
    result = {}
    for category, values in categories.items():
        if isinstance(values, list):
            numbers = list(dict.fromkeys(filter(None, (clean_train_number(v) for v in values))))
            if numbers:
                result[str(category).strip()] = numbers
    if not result:
        raise ValueError(f"No train numbers found in {path}")
    return result


def load_train_list(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8") as handle:
        raw = json.load(handle)
    if isinstance(raw, dict):
        raw = next((raw[k] for k in ("trains", "data", "results") if isinstance(raw.get(k), list)), raw)
    if not isinstance(raw, list):
        raise ValueError(f"Expected a JSON array in {path}")
    result, seen = [], set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        number = clean_train_number(item.get("train_number") or item.get("number"))
        if number and number not in seen:
            seen.add(number)
            result.append({
                "train_number": number,
                "train_name": str(item.get("train_name") or item.get("name") or "").strip(),
                "category": str(item.get("category") or item.get("train_type") or "").strip(),
            })
    if not result:
        raise ValueError(f"No train records found in {path}")
    return result


def build_targets(categories: dict[str, list[str]], source: list[dict[str, str]] | None,
                  selected: str | None) -> tuple[dict[str, list[dict[str, str]]], list[str]]:
    by_number = {number: category for category, numbers in categories.items() for number in numbers}
    if source is None:
        source = [{"train_number": n, "train_name": "", "category": c}
                  for c, numbers in categories.items() for n in numbers]
    known_categories = {c.casefold(): c for c in categories}
    targets: dict[str, list[dict[str, str]]] = defaultdict(list)
    unknown, seen = [], set()
    for item in source:
        number = clean_train_number(item.get("train_number"))
        if not number or number in seen:
            continue
        seen.add(number)
        category = known_categories.get(item.get("category", "").casefold()) or by_number.get(number)
        if not category:
            unknown.append(number)
            continue
        if selected and category.casefold() != selected.casefold():
            continue
        targets[category].append({"train_number": number, "train_name": item.get("train_name", "").strip()})
    return dict(targets), unknown


def clean_train_name(text: str, train_number: str) -> str:
    """Convert an ETRAIN heading/title into a short train name."""
    text = re.sub(r"\s+", " ", text or "").strip()
    number_re = re.compile(rf"(?<!\d){re.escape(train_number)}(?!\d)")
    if not number_re.search(text):
        return ""

    # ETRAIN SEO titles commonly look like:
    # "11031 OF APDJ AMRITBHARAT WITH AVAILABILITY, FARE CALCULATOR,... : ETRAIN.INFO"
    text = re.split(
        r"\s*(?:WITH\b|:\s*ETRAIN\.INFO|\|\s*ETRAIN\.INFO)",
        text,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]

    text = number_re.sub(" ", text, count=1)
    text = re.sub(
        r"^\s*(?:TRAIN\s+SCHEDULE\s+OF|SCHEDULE\s+OF|OF|TRAIN(?:\s+NO\.?)?)\s*",
        "",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"\([^)]*\)", " ", text)
    text = re.sub(r"\b(?:SCHEDULE|TIMETABLE|TIME\s*TABLE)\b", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+", " ", text).strip(" -:|–—")

    alpha_count = len(re.sub(r"[^A-Za-z]", "", text))
    if alpha_count < 4 or re.fullmatch(r"[\d\W]+", text):
        return ""
    return text.upper()


def extract_train_name(soup: BeautifulSoup, train_number: str) -> str:
    """Prefer real headings; normalize title/meta fallbacks without SEO boilerplate."""
    candidates = []
    for tag in soup.select("h1, h2, [class*=train-name], [id*=train-name], [class*=train_name]"):
        text = tag.get_text(" ", strip=True)
        name = clean_train_name(text, train_number)
        if name:
            candidates.append(name)

    if soup.title:
        candidates.append(clean_train_name(soup.title.get_text(" ", strip=True), train_number))
    for selector in ('meta[property="og:title"]', 'meta[name="title"]'):
        tag = soup.select_one(selector)
        if tag and tag.get("content"):
            candidates.append(
                clean_train_name(str(tag["content"]), train_number)
            )

    for name in candidates:
        if name:
            return name
    return ""


def parse_schedule(html: str, train_number: str, train_name: str) -> dict[str, Any] | None:
    soup = BeautifulSoup(html, "html.parser")
    if soup.title:
        title = soup.title.get_text(" ", strip=True)
        number_re = re.compile(rf"(?<!\d){re.escape(train_number)}(?!\d)")
        title = re.sub(
            r"^\s*(?:Train\s+Schedule\s+of|Train\s+Schedule|Schedule\s+of)\s*",
            "",
            title,
            flags=re.I,
        )
        title = number_re.sub(" ", title)
        title = re.split(r"\s*(?:WITH\b|:\s*ETRAIN\.INFO|\|\s*ETRAIN\.INFO)",
                        title, maxsplit=1, flags=re.I)[0]
        title = re.sub(r"\([^)]*\)", " ", title)
        title = re.sub(r"\s+", " ", title).strip(" -:|–—")
        if len(re.sub(r"[^A-Za-z]", "", title)) >= 4:
            train_name = title.upper()
    train_name = train_name.strip() or extract_train_name(soup, train_number)
    table = None
    for candidate in soup.find_all("table"):
        rows = candidate.find_all("tr")
        if "bx3_brl" in (candidate.get("class") or []) and len(rows) > 1 and len(rows[1].find_all("td")) >= 5:
            table = candidate
            break
    if table is None:
        return None

    route = []
    for row in table.find_all("tr")[1:]:
        cells = row.find_all("td")
        if len(cells) < 5:
            continue
        code_tag = cells[0].find("small")
        name_tag = cells[2].find("div", class_="fixwelps")
        dist_tag = cells[2].find("div", class_="fixw70")
        station_name = name_tag.get_text(" ", strip=True) if name_tag else ""
        if not station_name:
            continue
        dist_text = re.sub(r"[^0-9]", "", dist_tag.get_text(strip=True)) if dist_tag else "0"
        timings = cells[4].find_all("div", class_="nowrap")
        arr_raw = timings[0].get_text(" ", strip=True) if timings else "-"
        dep_raw = timings[1].get_text(" ", strip=True) if len(timings) > 1 else "-"
        day = re.search(r"\(Day\s*(\d+)\)", f"{arr_raw} {dep_raw}", re.I)
        route.append({
            "station_code": code_tag.get_text(strip=True) if code_tag else "",
            "station_name": station_name,
            "arrival": "-" if "source" in arr_raw.casefold() else arr_raw,
            "departure": "-" if "destination" in dep_raw.casefold() else dep_raw,
            "halt": "-",
            "distance_km": int(dist_text) if dist_text else 0,
            "day": day.group(1) if day else "1",
        })
    if len(route) < MIN_STATIONS or not train_name:
        return None
    return {"train_number": train_number, "train_name": train_name,
            "origin": route[0]["station_name"], "destination": route[-1]["station_name"],
            "total_stations": len(route), "route": route}


def load_existing(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError(f"Expected object keyed by train number in {path}")
    return data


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


def run(args: argparse.Namespace) -> int:
    categories_path = Path(args.categories).resolve()
    categories = load_categories(categories_path)
    list_path = Path(args.train_list).resolve() if args.train_list else next(
        (p for p in DEFAULT_LIST_CANDIDATES if p.is_file()), None)
    source = load_train_list(list_path) if list_path else None
    print(f"Using train list: {list_path}" if list_path else f"Using category numbers: {categories_path}")
    targets, unknown = build_targets(categories, source, args.category)
    total = sum(map(len, targets.values()))
    if not total:
        print("No trains matched. Check the category name or input list.", file=sys.stderr)
        return 2
    if unknown:
        print(f"Skipping {len(unknown)} trains without a known category (first 20): {', '.join(unknown[:20])}")

    scraper = cloudscraper.create_scraper(browser={"browser": "chrome", "platform": "windows", "desktop": True})
    staged: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    failures, visited, success_count = [], 0, 0
    for category, records in targets.items():
        path = Path(TIMETABLE_DIR) / category_filename(category)
        current = load_existing(path)
        print(f"\n{category}: checking {len(records)} trains ({len(current)} existing records)")
        for record in records:
            number = record["train_number"]
            old = current.get(number)
            train_name = record["train_name"] or (str(old.get("train_name", "")).strip() if isinstance(old, dict) else "")
            visited += 1
            print(f"[{visited}/{total}] {number} {train_name}".rstrip(), end=" ... ", flush=True)
            try:
                response = scraper.get(f"https://etrain.info/train/{number}/schedule", timeout=args.timeout)
                if response.status_code != 200:
                    failures.append(number)
                    print(f"HTTP {response.status_code}; keeping existing data")
                    continue
                parsed = parse_schedule(response.text, number, train_name)
                if not parsed:
                    failures.append(number)
                    print("route/name missing or invalid; keeping existing data")
                    continue
                if isinstance(old, dict):
                    for key, value in old.items():
                        if key not in parsed:
                            parsed[key] = value
                staged[category][number] = parsed
                success_count += 1
                print(f"{'unchanged' if old == parsed else 'updated'}: {parsed['train_name']} ({parsed['total_stations']} stations)")
            except Exception as exc:
                failures.append(number)
                print(f"error: {exc}; keeping existing data")
            finally:
                if visited < total:
                    time.sleep(random.uniform(args.delay_min, args.delay_max))

    print(f"\nSummary\n  Checked: {visited}\n  Valid schedules: {success_count}\n  Failed/invalid: {len(failures)}")
    if failures:
        print(f"  Failed train numbers (first 50): {', '.join(failures[:50])}")
    if not args.apply:
        print("\nDRY RUN: no files changed. Use --apply to write successful results.")
        return 0
    if not success_count:
        print("No valid schedules; refusing to write.", file=sys.stderr)
        return 1
    if args.target == "staging":
        stamp = time.strftime("%Y%m%d-%H%M%S")
        out_dir = PROCESSED_DIR / "Trains" / "Reports" / f"staging-{stamp}"
        out_dir.mkdir(parents=True, exist_ok=True)
        for category, records in staged.items():
            path = Path(TIMETABLE_DIR) / category_filename(category)
            data = load_existing(path)
            data.update(records)
            atomic_write_json(out_dir / category_filename(category), data)
            print(f"Staged {len(records)} records to {(out_dir / category_filename(category)).relative_to(PROJECT_ROOT)}")
        proc = subprocess.run([sys.executable, str(PROJECT_ROOT / "scripts" / "stage_batch.py"),
                               "--source", str(out_dir), "--label", f"update_train_data-{stamp}"])
        print("Staging done. Review the stage report, then run scripts/apply_batch.py --batch <id> --apply to promote.")
        return proc.returncode
    written = []
    for category, records in staged.items():
        path = Path(TIMETABLE_DIR) / category_filename(category)
        data = load_existing(path)
        data.update(records)
        atomic_write_json(path, data)
        written.append(str(path.relative_to(PROJECT_ROOT)))
        print(f"Wrote {len(records)} records to {path.relative_to(PROJECT_ROOT)}")
    record_operation(
        kind="updation",
        title="update_train_data: Routes JSON written",
        summary=f"Wrote {success_count} schedules to Routes JSON "
                f"(categories: {', '.join(sorted(staged))}; failed {len(failures)}).",
        artifacts=written,
        details={"valid_schedules": success_count, "failed": len(failures),
                 "categories": sorted(staged)},
    )
    print("Done. Existing records were retained for failed requests; no trains were removed.")
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="write valid schedules; otherwise preview only")
    mode.add_argument("--dry-run", action="store_true", help="preview without writing (default)")
    parser.add_argument("--category", help="process one category, e.g. 'Vande Bharat'")
    parser.add_argument("--train-list", help="optional train-list JSON containing numbers/names/categories")
    parser.add_argument("--categories", default=str(CATEGORIZED_FILE), help="categorized_trains.json path")
    parser.add_argument("--timeout", type=int, default=25, help="per-request timeout in seconds")
    parser.add_argument("--target", choices=["json", "staging"], default="json",
                        help="json: write Routes files directly (legacy); staging: write merged files to a staging dir and run stage_batch.py")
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
        print("\nInterrupted; no staged changes were written.", file=sys.stderr)
        raise SystemExit(130)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(1)
