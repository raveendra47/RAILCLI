"""Pilot: enrich incomplete stations from IndianRailInfo Wayback snapshots.

Harvests every archived IRI station URL (mobile + desktop hosts) from the
Wayback CDX index in bulk, maps station code -> IRI numeric id, then fetches
the latest snapshot for a stratified sample of incomplete stations and
parses zone/division/state/district/pin/platforms/elevation/category/type
(+ coordinates if present in the raw HTML). Compares against
stations_master.json; conflicts are reported, never overwritten.

Usage:
    python src/scrapers/indiarailinfo_station_pilot.py [--sample-per-group 6]
Outputs: reports/iri_station_pilot.csv (+ raw HTML cache in temp/iri_station_pilot/)
"""

import argparse
import csv
import json
import os
import re
import sys
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[2]

MASTER = ROOT / "data" / "processed" / "Stations" / "stations_master.json"
INCOMPLETE = ROOT / "data" / "processed" / "Stations" / "incomplete_stations.json"
CLASSIFIED_DIR = ROOT / "data" / "processed" / "Stations" / "incomplete_classified"
OUT_CSV = ROOT / "reports" / "iri_station_pilot.csv"
HTML_DIR = Path(os.environ.get("LOCALAPPDATA", ".")) / "Temp" / "opencode" / "iri_station_pilot"
CDX = "https://web.archive.org/cdx/search/cdx"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0 Safari/537.36"}
URL_RE = re.compile(r"/station/map/(?:([^/\s]+)/)?(\d+)")
COORD_RES = [
    re.compile(r"!3d(-?\d{1,3}\.\d+)!4d(-?\d{1,3}\.\d+)"),
    re.compile(r"@(-?\d{1,3}\.\d+),(-?\d{1,3}\.\d+)"),
    re.compile(r"(?:lat(?:itude)?['\"\s:=]+)(-?\d{1,3}\.\d{4,})"),
    re.compile(r"data-lat=['\"](-?\d{1,3}\.\d+)['\"][^>]*data-lng=['\"](-?\d{1,3}\.\d+)['\"]"),
]


def cdx_harvest(prefix: str) -> list[list[str]]:
    rows: list[list[str]] = []
    for attempt in range(3):
        try:
            r = requests.get(
                CDX,
                params={"url": f"{prefix}*", "output": "json", "collapse": "urlkey",
                        "fl": "original,timestamp", "limit": 100000},
                headers=UA, timeout=120,
            )
            if r.status_code == 200 and r.text.strip().startswith("["):
                rows = r.json()[1:]
                break
        except Exception:
            pass
        time.sleep(3)
    return rows


def harvest_id_map() -> dict[str, dict]:
    """code -> {id, url, ts, candidates[(ts,url)...desc]} across hosts."""
    best: dict[str, dict] = {}
    for prefix in ("m.indiarailinfo.com/station/map", "indiarailinfo.com/station/map"):
        rows = cdx_harvest(prefix)
        print(f"[cdx] {prefix}: {len(rows)} urls", flush=True)
        for original, ts in rows:
            m = URL_RE.search(original)
            if not m:
                continue
            slug, iri_id = m.group(1) or "", m.group(2)
            if not slug or "-" not in slug:
                continue
            code = slug.rsplit("-", 1)[-1].upper()
            if not code.isalnum() or len(code) > 6:
                continue
            entry = best.setdefault(code, {"id": iri_id, "url": original, "ts": ts, "candidates": []})
            entry["candidates"].append((ts, original))
    for entry in best.values():
        entry["candidates"].sort(reverse=True)
        entry["ts"], entry["url"] = entry["candidates"][0]
    return best


def fetch_snapshot(entry: dict, code: str) -> str:
    HTML_DIR.mkdir(parents=True, exist_ok=True)
    cache = HTML_DIR / f"{code}.html"
    if cache.exists():
        return cache.read_text(encoding="utf-8", errors="ignore")
    candidates = entry.get("candidates") or [(entry["ts"], entry["url"])]
    last_exc: Exception | None = None
    html = ""
    for ts, orig_url in candidates[:3]:
        if html:
            break
        url = f"https://web.archive.org/web/{ts}id_/{orig_url}"
        for attempt in range(3):
            try:
                r = requests.get(url, headers=UA, timeout=60)
                r.raise_for_status()
                html = r.text
                break
            except Exception as e:  # archive.org intermittently 429/503s
                last_exc = e
                time.sleep(2 * (attempt + 1) * (attempt + 1))
    if not html:
        raise last_exc  # type: ignore[misc]
    cache.write_text(html, encoding="utf-8", errors="ignore")
    return html


def parse_snapshot(html: str) -> dict:
    """Parse the details block: each field is a label line in element text.

    Flattened text runs: '... State: Gujarat Elevation: 18 m above sea level
    Type: Regular Category: NSG-5 Zone: WR/Western Division: Mumbai ...'
    so label-anchored regexes with explicit terminators are used throughout
    (the pilot's parse_fields assumed Playwright innerText spacing).
    """
    soup = BeautifulSoup(html, "lxml")
    text = re.sub(r"\s+", " ", soup.get_text(" "))
    f: dict = {"zone_code": "", "zone_full": "", "division": "", "state": "",
               "district": "", "pin": "", "platforms": "", "elevation": "",
               "category": "", "type": "", "coords": ""}

    m = re.search(r"Zone:\s*([A-Z]{1,6})/([A-Za-z ]+?)\s+Division:", text)
    if m:
        f["zone_code"] = m.group(1)
        f["zone_full"] = m.group(2).strip()
    m = re.search(r"Division:\s*([A-Za-z][A-Za-z' ]{1,40}?)(?=\s+(?:No Recent News|Nearby|Station|Rating|Follows|Travel)|\s*\d|\s*$)", text)
    if m:
        f["division"] = m.group(1).strip(" .")
    m = re.search(r"State:\s*([A-Za-z][A-Za-z ]{1,40}?)\s+Elevation:", text)
    if m:
        f["state"] = m.group(1).strip()
    m = re.search(r"Elevation:\s*([\d,]+|n/a)", text)
    if m and m.group(1) != "n/a":
        f["elevation"] = m.group(1).replace(",", "")
    m = re.search(r"Type:\s*([A-Za-z][A-Za-z ]{1,25}?)\s+Category:", text)
    if m:
        f["type"] = m.group(1).strip().title()
    m = re.search(r"Category:\s*([A-Za-z0-9-]+)\s+Zone:", text)
    if m:
        f["category"] = m.group(1).upper()
    m = re.search(r"Number of Platforms:\s*(\d+|n/a)", text)
    if m:
        f["platforms"] = m.group(1) if m.group(1) != "n/a" else ""
    m = re.search(r"Station Address:.*?(\d{6})\b", text)
    if m:
        f["pin"] = m.group(1)
    for rx in COORD_RES:
        m = rx.search(html)
        if m:
            f["coords"] = f"{m.group(1)},{m.group(2)}" if m.lastindex and m.lastindex >= 2 else m.group(1)
            break
    return f


def load_classified(name: str) -> set[str]:
    path = CLASSIFIED_DIR / f"{name}.json"
    if not path.exists():
        return set()
    data = json.loads(path.read_text(encoding="utf-8"))
    recs = data if isinstance(data, list) else data.get("stations", [])
    return {str(r.get("code") or "").upper() for r in recs if isinstance(r, dict)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample-per-group", type=int, default=6)
    args = ap.parse_args()

    master = json.loads(MASTER.read_text(encoding="utf-8"))
    lookup = master.get("code_lookup") or {}
    incomplete = json.loads(INCOMPLETE.read_text(encoding="utf-8"))["stations"]
    inc_by_code = {s["code"]: s for s in incomplete}
    likely = load_classified("likely_operational")
    technical = load_classified("technical_infrastructure")
    orphan = load_classified("orphan_or_invalid")

    print("[cdx] harvesting station urls ...", flush=True)
    id_map = harvest_id_map()
    inc_codes = set(inc_by_code)
    print(f"[cdx] codes mapped: {len(id_map)} | incomplete covered: "
          f"{len(inc_codes & set(id_map))}/{len(inc_codes)} | "
          f"likely_operational covered: {len(likely & set(id_map))}/{len(likely & inc_codes)}", flush=True)

    def pick(pool: list[str], n: int) -> list[str]:
        ordered = sorted(pool)
        if len(ordered) <= n:
            return ordered
        idx = sorted({round(i * (len(ordered) - 1) / (n - 1)) for i in range(n)})
        return [ordered[i] for i in idx]

    sample: list[tuple[str, str]] = [("NDLS", "control"), ("BPL", "control")]
    by_pattern: dict[str, list[str]] = {}
    for s in incomplete:
        by_pattern.setdefault(s["missing_pattern"], []).append(s["code"])
    sample += [(c, "likely_" + p) for p in ("zone+division+coordinates", "division")
               for c in pick([c for c in by_pattern.get(p, []) if c in likely], args.sample_per_group)]
    sample += [(c, "technical") for c in pick(sorted(technical & inc_codes), 4)]
    sample += [(c, "orphan") for c in pick(sorted(orphan & inc_codes), 4)]
    sample += [(c, "coordinates_only") for c in pick(by_pattern.get("coordinates", []), 3)]
    sample += [(c, "no_snapshot") for c in pick(sorted(inc_codes - set(id_map)), 4)]
    seen: set[str] = set()
    sample = [(c, g) for c, g in sample if not (c in seen or seen.add(c))]

    rows = []
    for code, group in sample:
        our = lookup.get(code) or {}
        row = {
            "code": code, "group": group,
            "name": our.get("name") or inc_by_code.get(code, {}).get("name", ""),
            "our_zone": our.get("zone") or "", "our_division": our.get("division") or "",
            "our_state": our.get("state") or "", "our_district": our.get("district") or "",
            "status": "", "iri_id": "", "snapshot_ts": "",
        }
        entry = id_map.get(code)
        if not entry:
            row["status"] = "no_snapshot"
            rows.append(row)
            print(f"[iri] {code:6s} {group:32s} no_snapshot", flush=True)
            continue
        row["iri_id"] = entry["id"]
        row["snapshot_ts"] = entry["ts"]
        try:
            html = fetch_snapshot(entry, code)
            f = parse_snapshot(html)
        except Exception as e:
            row["status"] = f"fetch_error:{type(e).__name__}"
            rows.append(row)
            print(f"[iri] {code:6s} id={entry['id']} ts={entry['ts']} {row['status']}", flush=True)
            continue
        row.update({
            "status": "ok",
            "zone": f.get("zone_code", ""), "division": f.get("division", ""),
            "state": f.get("state", ""), "district": f.get("district", ""),
            "pin": f.get("pin", ""), "platforms": f.get("platforms", ""),
            "elevation": f.get("elevation", ""), "category": f.get("category", ""),
            "type": f.get("type", ""), "coords": f.get("coords", ""),
        })
        print(f"[iri] {code:6s} id={entry['id']} ts={entry['ts']} "
              f"zone={row['zone']} div={row['division'][:22]} pf={row['platforms']} "
              f"state={row['state'][:18]} coords={row['coords'] or '-'}", flush=True)
        time.sleep(0.5)
        rows.append(row)

    OUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    cols = sorted({k for r in rows for k in r})
    with open(OUT_CSV, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)
    print(f"\nwrote {OUT_CSV} ({len(rows)} rows)")
    for field in ("zone", "division", "state", "platforms", "coords", "pin", "elevation", "category"):
        n = sum(1 for r in rows if r.get(field))
        print(f"  {field:10s} extracted {n}/{len(rows)}")
    ok = sum(1 for r in rows if r["status"] == "ok")
    print(f"  snapshot_ok      {ok}/{len(rows)}")


if __name__ == "__main__":
    main()
