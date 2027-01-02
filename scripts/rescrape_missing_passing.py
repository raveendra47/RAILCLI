"""Targeted re-scrape of RailYatri timetables for stations missing from local routes.

Finds stations that are in the RailYatri station master with trains passing
(trains_passing > 0) but appear in NO route in data/Trains/*.json. For each
such station, reads its RailYatri station page (/stations/{slug}-{code}) to
collect passing train numbers, then re-fetches those trains' full timetables
from the live-train-status SSR payload (timeTableData includes pass-through
stops with distance_from_source/day/lat/lng) and merges the complete route
into the local Trains record (preserving the record's other fields).

Dry-run is the default. Use --apply to write; timestamped .bak files are
created next to every touched Trains/*.json first. Fetches are cached under
%TEMP%/railtools-rescrape-cache so interrupted runs resume cheaply.

Run from project root:
    python scripts/rescrape_missing_passing.py --dry-run
    python scripts/rescrape_missing_passing.py --apply --limit-stations 5
    python scripts/rescrape_missing_passing.py --apply
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import tempfile
import time
from datetime import datetime
from pathlib import Path

import cloudscraper

ROOT = Path(__file__).resolve().parent.parent
TRAINS_DIR = ROOT / "data" / "processed" / "Routes"
MASTER_DIR = ROOT / "data" / "processed" / "Stations" / "stations_letter-wise_data"
CATEGORIZED = ROOT / "data" / "processed" / "Trains" / "categorized_trains.json"
REPORT = ROOT / "data" / "processed" / "rescrape_report.json"
CACHE_DIR = Path(tempfile.gettempdir()) / "railtools-rescrape-cache"
CATEGORY_FILES = {
    "Vande Bharat": "Vande_Bharat.json", "Amrit Bharat": "Amrit_Bharat.json",
    "Namo Bharat RRTS": "Namo_Bharat.json", "Rajdhani": "Rajdhani.json",
    "Duronto": "Duronto.json", "Shatabdi": "Shatabdi.json",
    "Jan Shatabdi": "Jan_Shatabdi.json", "Humsafar": "Humsafar.json",
    "Garib Rath": "Garib_Rath.json", "Suvidha": "Suvidha.json",
    "Superfast": "Superfast.json", "Express/Mail": "Express_Mail.json",
    "Passenger/Local": "Passenger_Local.json", "Others/Special": "Express_Mail.json",
}
CATEGORY_TO_FILE = CATEGORY_FILES


def slugify(name: str, code: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-")
    return f"{slug}-{code.lower()}"


def load_master() -> dict[str, dict]:
    master: dict[str, dict] = {}
    for path in sorted(MASTER_DIR.glob("stations_*.json")):
        for row in json.loads(path.read_text(encoding="utf-8")):
            master[str(row.get("code", "")).strip().upper()] = row
    return master


def load_trains() -> tuple[dict[str, dict], dict[str, str]]:
    """train_number -> (category_file, record); also returns route station set."""
    trains: dict[str, dict] = {}
    file_of: dict[str, str] = {}
    categorized = json.loads(CATEGORIZED.read_text(encoding="utf-8"))
    cat_lookup: dict[str, str] = {}
    for cat, numbers in (categorized.get("categories") or {}).items():
        for n in numbers:
            cat_lookup[str(n).strip()] = cat
    for path in sorted(TRAINS_DIR.glob("*.json")):
        if ".bak" in path.name:
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        for number, record in data.items():
            trains[str(number)] = record
            file_of[str(number)] = path.name  # actual file the record lives in
    return trains, file_of


def route_station_set(trains: dict[str, dict]) -> set[str]:
    codes: set[str] = set()
    for record in trains.values():
        for stop in record.get("route", []):
            code = str(stop.get("station_code", "")).strip().upper()
            if code:
                codes.add(code)
    return codes


class Fetcher:
    def __init__(self) -> None:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        self.scraper = cloudscraper.create_scraper(browser={"browser": "chrome", "platform": "windows", "desktop": True})

    def _cached(self, key: str, url: str) -> str:
        path = CACHE_DIR / f"{key}.html"
        if path.exists() and path.stat().st_size > 1000:
            return path.read_text(encoding="utf-8", errors="replace")
        resp = self.scraper.get(url, timeout=30)
        text = resp.text
        if resp.status_code == 200 and len(text) > 1000:
            path.write_text(text, encoding="utf-8")
        time.sleep(0.6)
        return text

    def station_trains(self, code: str, name: str) -> list[str]:
        text = self._cached(f"station-{code}", f"https://www.railyatri.in/stations/{slugify(name, code)}")
        found = set()
        for chunk in re.findall(r'class="tain_route_list"[^>]*>([^<]+)</a>', text):
            m = re.search(r"\((\d{5})\)\s*$", chunk.strip())
            if m:
                found.add(m.group(1))
        if not found:  # fallback: plain-text "Name (12345)" occurrences
            found = set(re.findall(r"\((\d{5})\)</a>", text))
        return sorted(found)

    def train_route(self, number: str) -> list[dict]:
        text = self._cached(f"train-{number}", f"https://www.railyatri.in/live-train-status/{number}")
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', text, re.S)
        if not m:
            raise RuntimeError("no __NEXT_DATA__ in live-train-status page")
        payload = json.loads(m.group(1))
        tt_list = payload.get("props", {}).get("pageProps", {}).get("timeTableData") or []
        if not tt_list:
            raise RuntimeError("no timeTableData")
        return tt_list[0].get("route") or []


def fmt_time(minutes, day) -> str:
    if minutes is None:
        return "-"
    minutes = int(minutes)
    return f"{(minutes // 60) % 24:02d}:{minutes % 60:02d} (Day {day})"


def _scraped_dist(entry: dict):
    v = entry.get("distance_from_source")
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _code_of(entry: dict) -> str:
    return str(entry.get("station_code", "")).strip().upper()


def merged_route(raw_route: list[dict], old_route: list[dict]) -> list[dict]:
    """RailYatri full route -> local record format.

    Existing stops keep their local distance_km/day (proven monotonic and
    fare-consistent). New pass-through stops get distances interpolated
    between neighbouring existing anchors (by sequence), falling back to
    scraped distance offsets from the nearest anchor. A final cumulative-max
    pass guarantees non-decreasing distances.
    """
    old_by_code: dict[str, dict] = {}
    for s in old_route:
        code = _code_of(s)
        if code and code not in old_by_code:
            old_by_code[code] = s
    anchor_idx = [i for i, s in enumerate(raw_route) if _code_of(s) in old_by_code]

    out: list[dict] = []
    last = len(raw_route) - 1
    for i, s in enumerate(raw_route):
        code = _code_of(s)
        if not code:
            continue
        old = old_by_code.get(code)
        if old:
            dist = old.get("distance_km", 0)
            day = old.get("day") or s.get("day") or 1
        else:
            prev_i = max((j for j in anchor_idx if j < i), default=None)
            next_i = min((j for j in anchor_idx if j > i), default=None)
            sd = _scraped_dist(s)
            if prev_i is not None and next_i is not None:
                pd = float(old_by_code[_code_of(raw_route[prev_i])].get("distance_km", 0))
                nd = float(old_by_code[_code_of(raw_route[next_i])].get("distance_km", 0))
                dist = round(pd + (nd - pd) * (i - prev_i) / (next_i - prev_i))
                day = s.get("day") or old_by_code[_code_of(raw_route[prev_i])].get("day") or 1
            elif prev_i is not None:
                pd = float(old_by_code[_code_of(raw_route[prev_i])].get("distance_km", 0))
                psd = _scraped_dist(raw_route[prev_i])
                dist = round(pd + max(0.0, (sd or psd or 0) - (psd or 0))) if sd is not None and psd is not None else pd
                day = s.get("day") or old_by_code[_code_of(raw_route[prev_i])].get("day") or 1
            elif next_i is not None:
                nd = float(old_by_code[_code_of(raw_route[next_i])].get("distance_km", 0))
                nsd = _scraped_dist(raw_route[next_i])
                dist = round(nd - max(0.0, (nsd or 0) - (sd or 0))) if sd is not None and nsd is not None else nd
                day = s.get("day") or old_by_code[_code_of(raw_route[next_i])].get("day") or 1
            else:
                dist = int(sd) if sd is not None else 0
                day = s.get("day") or 1
        out.append({
            "station_code": code,
            "station_name": str(s.get("station_name") or (old or {}).get("station_name") or code).strip().upper(),
            "arrival": "-" if i == 0 else fmt_time(s.get("sta_min"), day),
            "departure": "-" if i == last else fmt_time(s.get("std_min"), day),
            "halt": "-",
            "distance_km": int(float(dist)) if str(dist).strip() != "" else 0,
            "day": str(day),
        })
    running = 0
    for entry in out:
        running = max(running, entry["distance_km"])
        entry["distance_km"] = running
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write merged routes (default: dry-run)")
    parser.add_argument("--limit-stations", type=int, default=0, help="only process N candidate stations")
    parser.add_argument("--repair-stamp", default="", help="re-merge updated routes preferring distances from .bak-rescrape-<stamp> backups (uses fetch cache)")
    args = parser.parse_args()

    master = load_master()
    trains, file_of = load_trains()

    if args.repair_stamp:
        old_trains: dict[str, dict] = {}
        for bak in sorted(TRAINS_DIR.glob(f"*.bak-rescrape-{args.repair_stamp}")):
            for num, rec in json.loads(bak.read_text(encoding="utf-8")).items():
                old_trains[str(num)] = rec
        fetcher = Fetcher()
        repair_updates: dict[str, list[dict]] = {}
        for number, record in trains.items():
            old_rec = old_trains.get(number)
            if not old_rec or old_rec.get("route") == record.get("route"):
                continue
            try:
                raw = fetcher.train_route(number)
            except Exception as exc:  # noqa: BLE001
                print(f"  {number}: CACHE/FETCH FAILED {exc}")
                continue
            if raw:
                repair_updates[number] = merged_route(raw, old_rec.get("route", []))
        print(f"repairing {len(repair_updates)} routes (existing-distance preference)")
        stamp_now = datetime.now().strftime("%Y%m%d-%H%M%S")
        by_file: dict[str, dict[str, list[dict]]] = {}
        for number, route in repair_updates.items():
            by_file.setdefault(file_of[number], {})[number] = route
        for fname, fupdates in by_file.items():
            path = TRAINS_DIR / fname
            shutil.copyfile(path, path.with_name(f"{path.name}.bak-prerepair-{stamp_now}"))
            data = json.loads(path.read_text(encoding="utf-8"))
            for number, route in fupdates.items():
                if number in data:
                    data[number]["route"] = route
            path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            print(f"  {fname}: repaired {len(fupdates)} routes")
        return
    in_routes = route_station_set(trains)
    candidates = sorted(
        code for code, row in master.items()
        if code not in in_routes and int(row.get("trains_passing") or 0) > 0
    )
    if args.limit_stations:
        candidates = candidates[:args.limit_stations]
    print(f"candidate stations (in master with trains, absent from routes): {len(candidates)}")

    fetcher = Fetcher()
    station_trains: dict[str, list[str]] = {}
    wanted_trains: set[str] = set()
    for code in candidates:
        nums = fetcher.station_trains(code, master[code].get("name", "station"))
        station_trains[code] = [n for n in nums if n in trains]
        wanted_trains.update(station_trains[code])
        print(f"  {code}: {len(station_trains[code])} local trains {station_trains[code][:6]}")
    print(f"union of local trains to rescrape: {len(wanted_trains)}")

    updates: dict[str, list[dict]] = {}
    skipped: list[str] = []
    for number in sorted(wanted_trains):
        try:
            raw_route = fetcher.train_route(number)
        except Exception as exc:  # noqa: BLE001
            print(f"  {number}: FETCH FAILED {exc}")
            skipped.append(number)
            continue
        if not raw_route:
            skipped.append(number)
            continue
        updates[number] = merged_route(raw_route, trains[number].get("route", []))
    print(f"rescraped routes ok: {len(updates)}, skipped: {skipped}")

    gained = sorted({
        code for code in candidates
        if any(s["station_code"] == code for r in updates.values() for s in r)
    })
    print(f"candidate stations gained: {len(gained)}/{len(candidates)}")

    if not args.apply:
        print("DRY RUN: no files written. Re-run with --apply to merge.")
        return

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    by_file: dict[str, dict[str, list[dict]]] = {}
    for number, route in updates.items():
        fname = file_of.get(number, "")
        if not fname:
            skipped.append(number)
            continue
        by_file.setdefault(fname, {})[number] = route

    for fname, file_updates in by_file.items():
        path = TRAINS_DIR / fname
        if not path.exists():
            print(f"  !! category file missing: {fname}")
            continue
        shutil.copyfile(path, path.with_name(f"{path.name}.bak-rescrape-{stamp}"))
        data = json.loads(path.read_text(encoding="utf-8"))
        changed = 0
        for number, route in file_updates.items():
            if number in data:
                data[number]["route"] = route
                changed += 1
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"  {fname}: updated {changed} routes (backup .bak-rescrape-{stamp})")

    REPORT.write_text(json.dumps({
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "candidates": candidates,
        "station_trains": station_trains,
        "trains_updated": sorted(updates),
        "stations_gained": gained,
        "skipped_trains": skipped,
    }, indent=2), encoding="utf-8")
    print(f"report -> {REPORT}")


if __name__ == "__main__":
    main()
