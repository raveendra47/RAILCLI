"""Pilot: scrape IndiaRailInfo station map pages for 20 stratified stations.

Steps: resolve code -> IRI numeric ID via Wayback CDX index (no IRI contact),
open https://indiarailinfo.com/station/map/<slug>/<id> in a real Chrome
(playwright, channel=chrome) so its JS browser-verification passes, parse
zone/division/platforms/state/district, compare against the audit CSV.
Outputs: reports/iri_pilot_comparison.csv (+ raw HTML in temp/iri_pilot/).
Usage: python src/scrapers/indiarailinfo_pilot.py [--ids-only] [--headed] [--codes BPL,MOD]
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

ROOT = Path(__file__).resolve().parents[2]
AUDIT = ROOT / "reports" / "station_enrichment_audit.csv"
OUT_CSV = ROOT / "reports" / "iri_pilot_comparison.csv"
HTML_DIR = Path(os.environ.get("LOCALAPPDATA", ".")) / "Temp" / "opencode" / "iri_pilot"
CDX = "https://web.archive.org/cdx/search/cdx"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"}

# Stratified sample: gaps / zone+division missing / coords missing / controls
GROUPS = {
    "A_gaps": ["ABV", "AC", "ACT", "ADG", "AJT"],
    "B_zone_division": ["AAK", "AAU", "ACAB", "ADRE", "MOD"],
    "C_coords": ["AAV", "ABM", "ACCI", "ACDA", "ACOI"],
    "D_control": ["BPL", "CSMT", "HWH", "NDLS", "ASN"],
}
# Slugs confirmed via web search, used only as first CDX query (verified by CDX hit)
KNOWN_SLUGS = {
    "MOD": "morampudi-mod", "BPL": "bhopal-junction-bpl", "CSMT": "mumbai-csm-terminus-csmt",
    "ASN": "asansol-junction-asn", "ACT": "asakalattur-act",
}


def slug_variants(name: str, code: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", name.lower())
    if not words:
        return []
    out = []
    def add(ws):
        s = "-".join(ws + [code.lower()])
        if s not in out:
            out.append(s)
    add(words)
    if words[-1] == "jn":
        add(words[:-1] + ["junction"])
    stripped = list(words)
    while stripped and stripped[-1] in ("jn", "junction", "station"):
        stripped.pop()
    if stripped:
        add(stripped)
    if words[-1] == "halt":
        add(words[:-1])
    return out


def cdx_query(prefix: str, code: str, limit: int = 50) -> str | None:
    """Return IRI numeric id for stations whose slug ends with -<code>."""
    url = f"indiarailinfo.com/station/map/{prefix}*"
    for attempt in range(2):
        try:
            r = requests.get(CDX, params={"url": url, "output": "json", "collapse": "urlkey",
                                          "fl": "original,timestamp", "filter": "statuscode:200",
                                          "limit": limit}, headers=UA, timeout=45)
            if r.status_code != 200 or not r.text.strip().startswith("["):
                time.sleep(3)
                continue
            for row in r.json()[1:]:
                original = row[0]
                m = re.search(r"/station/map/[^/\s]+-([^/\s]+)/(\d+)", original)
                if m and m.group(1).upper() == code.upper():
                    return m.group(2)
            return None
        except Exception:
            time.sleep(3)
    return None


def resolve_id(code: str, name: str) -> str | None:
    candidates = []
    if code in KNOWN_SLUGS:
        candidates.append(KNOWN_SLUGS[code])
    candidates += slug_variants(name, code)
    for slug in candidates:
        found = cdx_query(slug, code)
        if found:
            return found
    words = re.findall(r"[a-z0-9]+", name.lower())
    if words:  # fallback: first-token prefix, filter by code suffix
        return cdx_query(words[0], code, limit=2000)
    return None


def parse_fields(text: str) -> dict:
    flat = re.sub(r"\s+", " ", text)
    low = flat.lower()
    f = {}
    m = re.search(r"number of platforms[:\s]*([0-9]+|n/a)", low)
    f["platforms"] = m.group(1) if m else ""
    m = re.search(r"zone:\s*([A-Za-z]{1,6}/[^.]{3,40}?)\s+division:\s*([^.]{2,40})", flat)
    if m:
        f["zone_full"] = m.group(1).strip()
        f["zone_code"] = m.group(1).split("/")[0].strip().upper()
        f["division"] = re.split(r"\s+(?:type|category|elevation|number of|track)\b",
                                 m.group(2), flags=re.I)[0].strip(" .-")
    else:
        f["zone_full"] = f["zone_code"] = f["division"] = ""
    m = re.search(r"state:\s*([A-Za-z][A-Za-z &]{2,30}?)(?=\s+(?:elevation|type|category|zone|pin)\b|\.\s)", flat)
    f["state"] = m.group(1).strip() if m else ""
    m = re.search(r"(?:dist\.?|district:?)\s*([A-Za-z][A-Za-z ]{2,30}?)(?:[.,]|\s+pin|\s+state|\s+elevation)", flat, re.I)
    f["district"] = m.group(1).strip() if m else ""
    m = re.search(r"pin[:\s-]*(\d{6})", low)
    f["pin"] = m.group(1) if m else ""
    i = low.find("zone:")
    f["excerpt"] = flat[max(0, i - 80): i + 260] if i >= 0 else flat[:260]
    return f


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ids-only", action="store_true")
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--codes", default="")
    args = ap.parse_args()

    audit = {r["code"]: r for r in csv.DictReader(open(AUDIT, encoding="utf-8-sig"))}
    wanted = {}
    for g, codes in GROUPS.items():
        for c in codes:
            wanted[c] = g
    if args.codes:
        wanted = {c.strip().upper(): wanted.get(c.strip().upper(), "custom")
                  for c in args.codes.split(",") if c.strip()}

    # 1) Resolve IRI IDs via Wayback CDX
    ids = {}
    for code in wanted:
        t0 = time.time()
        iri_id = resolve_id(code, audit[code]["station_name"])
        ids[code] = iri_id
        print(f"[id] {code:6s} {audit[code]['station_name'][:26]:26s} -> {iri_id or 'NOT FOUND'} ({time.time()-t0:.1f}s)", flush=True)
    if args.ids_only:
        print(json.dumps(ids, indent=1))
        return

    # 2) Browser pass on IRI map pages
    from playwright.sync_api import sync_playwright
    HTML_DIR.mkdir(parents=True, exist_ok=True)
    results = {c: {"code": c, "group": wanted[c], "iri_id": ids[c] or "",
                   "station_name": audit[c]["station_name"]} for c in wanted}
    launch_kw = {"headless": not args.headed,
                 "args": ["--disable-blink-features=AutomationControlled"],
                 "ignore_default_args": ["--enable-automated-testing"]}
    with sync_playwright() as p:
        browser = None
        for channel in ("chrome", "msedge"):
            try:
                browser = p.chromium.launch(channel=channel, **launch_kw)
                print(f"browser: channel={channel} headed={args.headed}")
                break
            except Exception as e:
                print(f"launch channel={channel} failed: {e}")
        if browser is None:
            raise SystemExit("no usable browser channel (chrome/msedge)")
        ctx = browser.new_context(
            user_agent=UA["User-Agent"], viewport={"width": 1366, "height": 850},
            locale="en-IN", timezone_id="Asia/Kolkata")
        page = ctx.new_page()
        for code, row in results.items():
            if not row["iri_id"]:
                row.update(status="no-iri-id")
                continue
            url = f"https://indiarailinfo.com/station/map/{row['iri_id']}"
            t0 = time.time()
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=45_000)
                passed, text = False, ""
                for _ in range(25):
                    page.wait_for_timeout(1000)
                    text = page.inner_text("body")
                    if "number of platforms" in text.lower() or "zone:" in text.lower():
                        passed = True
                        break
                    if "browser verification failed" in text.lower() or "403 forbidden" in text.lower():
                        break
                html = page.content()
                (HTML_DIR / f"{code}.html").write_text(html, encoding="utf-8")
                row["secs"] = round(time.time() - t0, 1)
                row["wall_passed"] = passed
                row["final_url"] = page.url
                row.update(parse_fields(text))
                row["status"] = "ok" if passed else "wall-timeout"
            except Exception as e:
                row.update(status=f"error:{type(e).__name__}", secs=round(time.time() - t0, 1))
            print(f"[iri] {code:6s} id={row['iri_id']} passed={row.get('wall_passed')} "
                  f"zone={row.get('zone_code','')} div={row.get('division','')} "
                  f"pf={row.get('platforms','')} ({row.get('secs','?')}s) {row['status']}", flush=True)
        browser.close()

    # 3) Compare vs audit + write CSV
    def ours(code, field):
        v = audit[code].get(field, "").strip()
        return "" if v in ("", "#N/A") else v
    fields = [("district", "district"), ("state", "state"), ("zone", "zone_code"),
              ("division", "division"), ("platforms", "platforms")]
    out_rows = []
    for code, row in results.items():
        o = {"code": code, "group": row["group"], "station_name": row["station_name"],
             "iri_id": row["iri_id"], "iri_url": row.get("final_url", ""), "status": row["status"],
             "secs": row.get("secs", "")}
        for of, rf in fields:
            ov, iv = ours(code, of), (row.get(rf, "") or "")
            o[f"our_{of}"] = ov
            o[f"iri_{of}"] = iv
            if iv in ("", "n/a"):
                o[f"cmp_{of}"] = "iri_missing"
            elif not ov:
                o[f"cmp_{of}"] = "IRI_FILLS"
            elif ov.lower() == iv.lower():
                o[f"cmp_{of}"] = "match"
            else:
                o[f"cmp_{of}"] = "CONFLICT"
        o["iri_pin"] = row.get("pin", "")
        o["iri_excerpt"] = row.get("excerpt", "")
        out_rows.append(o)
    cols = list(out_rows[0].keys())
    with open(OUT_CSV, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        w.writerows(out_rows)
    print(f"\nwrote {OUT_CSV}")
    for of, _ in fields:
        from collections import Counter
        print(f"  {of:10s} {dict(Counter(r[f'cmp_{of}'] for r in out_rows))}")


if __name__ == "__main__":
    main()
