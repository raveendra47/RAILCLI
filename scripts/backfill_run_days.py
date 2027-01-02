"""Backfill `run_days` into data/Trains/*.json from the RailRadar train API.

The static timetable JSONs carry routes/classes but no running days, which
leaves the CLI `trains` output and the web's static fallback without the
"runs on" indicator. RailRadar's keyless train endpoint returns runDays
(e.g. ["tue","wed","fri","sat"]) matching ConfirmTKT's runningDays.

Dry-run is the default. --apply writes records that gained run_days and
stores a timestamped backup per file under %TEMP%/opencode/backups/.
Trains already carrying run_days are skipped, so re-runs resume where a
previous run stopped. Report: reports/run_days_backfill_report.csv.

Run from project root:
    python scripts/backfill_run_days.py [--category Rajdhani] [--limit N]
    python scripts/backfill_run_days.py --apply [--workers 8]
"""

import argparse
import csv
import json
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))
import build_railtools_pages as brp  # noqa: E402

API_TMPL = "https://railradar.in/app/v1/trains/{number}"
BACKUP_DIR = Path.home() / "AppData" / "Local" / "Temp" / "opencode" / "backups"
REPORT = ROOT / "reports" / "run_days_backfill_report.csv"
DAY_ORDER = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
_DAY_LOOKUP = {d.lower(): d for d in DAY_ORDER}
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0",
    "Accept": "application/json",
}


def normalize_run_days(raw) -> list[str]:
    """['tue', 'SAT', 'monday'] -> ['Tue', 'Sat'] in Mon..Sun order ([] if unusable)."""
    seen = set()
    for item in raw or []:
        key = str(item).strip().lower()[:3]
        if key in _DAY_LOOKUP:
            seen.add(_DAY_LOOKUP[key])
    return [d for d in DAY_ORDER if d in seen]


def fetch_run_days(number: str, session: requests.Session | None = None) -> list[str] | None:
    """Return normalized run days, [] for a known train with no days, None when unknown."""
    own_session = session is None
    sess = session or requests.Session()
    try:
        for attempt in range(3):
            try:
                resp = sess.get(API_TMPL.format(number=number), headers=HEADERS, timeout=20)
            except requests.RequestException:
                if attempt < 2:
                    time.sleep(0.5 * (attempt + 1))
                    continue
                return None
            if resp.status_code == 404:
                return None
            if resp.status_code == 200:
                try:
                    train = ((resp.json() or {}).get("data") or {}).get("train") or {}
                except ValueError:
                    return None
                if not train:
                    return None
                return normalize_run_days(train.get("runDays"))
            if resp.status_code == 429 or resp.status_code >= 500:
                if attempt < 2:
                    time.sleep(1.0 * (attempt + 1))
                    continue
                return None
            return None
        return None
    finally:
        if own_session:
            sess.close()


def process_file(path: Path, apply: bool, limit: int | None, workers: int, report_rows: list[dict]) -> dict:
    category = brp.FILE_CATEGORIES.get(path.name, path.stem)
    raw_text = path.read_text(encoding="utf-8")
    data = json.loads(raw_text)
    entries = [(str(num), t) for num, t in data.items() if isinstance(t, dict)]
    todo = [(num, t) for num, t in entries if not t.get("run_days")]
    if limit:
        todo = todo[:limit]

    def fetch_one(item):
        num, _t = item
        return num, fetch_run_days(num)

    results: dict[str, list[str] | None] = {}
    if todo:
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            for num, days in pool.map(fetch_one, todo):
                results[num] = days

    filled = 0
    for num, t in todo:
        days = results.get(num)
        if days:
            t["run_days"] = days
            filled += 1
            status = "filled"
        elif days is None:
            status = "unknown_train"
        else:
            status = "no_run_days"
        report_rows.append({
            "train_number": num,
            "category": category,
            "file": path.name,
            "run_days": "|".join(days or []),
            "status": status,
        })

    if apply and filled:
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        shutil.copyfile(path, BACKUP_DIR / f"{path.stem}.bak-rundays-{stamp}.json")
        out = json.dumps(data, ensure_ascii=False, indent=2)
        if raw_text.endswith("\n"):
            out += "\n"
        path.write_text(out, encoding="utf-8")

    return {
        "file": path.name,
        "category": category,
        "total": len(entries),
        "todo": len(todo),
        "filled": filled,
        "already": len(entries) - len(todo),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="write changes (default is dry-run)")
    ap.add_argument("--category", action="append", default=[],
                    help="category name or file stem (repeatable; default: all files)")
    ap.add_argument("--limit", type=int, default=None, help="max todo trains per file")
    ap.add_argument("--workers", type=int, default=6)
    args = ap.parse_args()

    wanted = set()
    for value in args.category:
        wanted.add(value)
        wanted.add(brp.FILE_CATEGORIES.get(value + ".json", value))

    files = []
    for path in sorted((ROOT / "data" / "processed" / "Routes").glob("*.json")):
        category = brp.FILE_CATEGORIES.get(path.name)
        if not category:
            continue
        if args.category and path.stem not in wanted and category not in wanted:
            continue
        files.append(path)

    report_rows: list[dict] = []
    for path in files:
        stats = process_file(path, args.apply, args.limit, args.workers, report_rows)
        verb = "applied" if args.apply else "dry-run"
        print(f"{stats['file']} [{stats['category']}]: todo={stats['todo']} "
              f"already={stats['already']} filled={stats['filled']} ({verb})", flush=True)

    REPORT.parent.mkdir(parents=True, exist_ok=True)
    with open(REPORT, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=["train_number", "category", "file", "run_days", "status"])
        writer.writeheader()
        writer.writerows(report_rows)
    print(f"report: {REPORT} ({len(report_rows)} rows, apply={args.apply})")


if __name__ == "__main__":
    main()
