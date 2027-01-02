"""Apply AI batch results (100 stations/batch) into the cumulative station CSV.

Workflow per batch:
  1. User runs an AI model on data/station_batches/batch_NNN.txt -> Batch-N.txt
  2. Manual verification of conflicts; verified fixes go into CORRECTIONS below
     (keyed by station code, applied after generic fill logic).
  3. This script builds reports/batch_NNN_corrected.csv (final values per station:
     existing master value kept unless corrected / AI-filled; blanks never overwrite)
     then merges it into data/processed/Stations/station_data_master.csv (backup first).

Rules baked in from Batch-1 review:
  - Zone: code extracted from "(CODE)"; SCoR normalized to SCR (existing vocabulary).
  - Division: uppercased, "(CODE)" stripped; spelling aliases mapped to master vocabulary.
  - Platforms: only explicit totals accepted. ">=N (PF listed)" minimums, "0 (RailYatri)"
    placeholders and unknown markers become blank. Conflicting parentheticals rejected
    unless a CORRECTIONS override states the verified value.
  - Hindi/regional: first variant before " / "; language label suffix stripped.
    Regional fills skipped for hi stations (audit convention: Hindi doubles as regional).
  - Coordinates are not taken from AI batch output (intentionally excluded).

Usage:
  python src/scrapers/apply_batch_correction.py --batch 1 --ai-file D:\\Documents\\Batch-1.txt
  python src/scrapers/apply_batch_correction.py --batch 1 --ai-file ... --no-merge
"""

import argparse
import csv
import re
import shutil
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
try:
    from src.scrapers.audit_log import record_operation
except Exception:  # logging must never break an apply
    def record_operation(*a, **k):
        return None
AUDIT = ROOT / "reports" / "station_enrichment_audit.csv"
MASTER = ROOT / "data" / "processed" / "Stations" / "station_data_master.csv"
REPORTS = ROOT / "reports"

ZONE_ALIASES = {"SCOR": "SCR"}
DIVISION_ALIASES = {
    "MYSURU": "MYSORE", "BHUSAVAL": "BHUSAWAL", "TIRUCHCHIRAPALLI": "TRICHY",
    "TRICHIRAPALLI": "TRICHY", "BENGALURU": "BANGALORE CITY", "PALAKKAD": "PALGHAT",
}

# Verified corrections from manual web checks (Batch-1, Dec 2026).
# Values here override both master and AI values for that field.
CORRECTIONS = {
    "ACAB": {"zone": "SER", "division": "CHAKRADHARPUR", "district": "Sundargarh",
             "state": "Odisha", "platforms": "", "hindi_name": "", "regional_name": "",
             "notes": "AI row matched wrong station (A Cabin VSPS/Waltair); replaced with Bondamunda SER; division probable"},
    "AAL": {"district": "Anuppur", "platforms": "5",
            "notes": "district: AI right (Anuppur, Wiki/erail/IRI), ours Shahdol outdated; platforms 5 per IRI/Wiki (RailYatri 3 stale)"},
    "ABP": {"district": "Ambedkar Nagar", "notes": "district: AI right (Wiki/IRI address), ours Kanpur Dehat wrong"},
    "ACN": {"district": "Tiruvannamalai", "notes": "district: AI right (erail/Mapcarta), ours Viluppuram pre-split"},
    "ACCI": {"district": "Mandya", "notes": "district: AI Hassan wrong (trainspy copy); Nagamangala taluk is Mandya dist"},
    "AEJ": {"district": "Ahmadabad", "notes": "district: AI Kheda likely wrong; keep Ahmedabad (RailYatri district list)"},
    "AERH": {"district": "Rohtas", "notes": "district: AI Aurangabad wrong; Rohtas confirmed (Wikidata/RailYatri)"},
    "AGB": {"division": "RAYAGADA", "notes": "division: AI right, current Rayagada div (erail); ours WALTAIR pre-bifurcation"},
    "ACT": {"division": "SALEM", "district": "Cuddalore", "state": "Tamil Nadu",
            "notes": "division filled from RedBus/RailJournal (AI blank); district Cuddalore probable (Tittakudi), Mapcarta Kallakurichi conflicts"},
    "AC": {"division": "KHARAGPUR", "district": "Kolkata", "state": "West Bengal",
           "notes": "division from official indianrail.gov.in claims portal (Div-KGP); district Kolkata probable"},
    "ADI": {"platforms": "12", "notes": "platforms: 12 total (Wikipedia/multiple); AI cell self-contradictory 13/12, 3 closed for HSR"},
    "ACOI": {"platforms": "4", "notes": "platforms 4 confirmed (current IRI map page; upgrade to 6 planned); code renamed PCOI"},
    "ABM": {"district": "NTR", "notes": "district: post-2022 NTR (ex-Krishna split); AI right"},
    "AAU": {"district": "Eluru", "notes": "district: post-2022 Eluru (ex-Krishna); AI right"},
    "ABV": {"district": "Hassan", "state": "Karnataka", "notes": "district/state confirmed (Mapcarta OSM, village records)"},
    "ADG": {"district": "Chuadanga", "state": "Bangladesh", "platforms": "2", "division": "PAKSEY",
            "notes": "Bangladesh station; platforms=2 & Paksey div confirmed (IRI map + RedBus); district Chuadanga (Wikidata)"},
}

UNKNOWN_WORDS = {"", "n/a", "unknown", "none"}


def is_unknown(v: str) -> bool:
    import unicodedata
    v = (v or "").strip()
    if v.lower() in UNKNOWN_WORDS:
        return True
    return all(unicodedata.category(ch) == "Pd" or ch.isspace() for ch in v)


def clean_variant(v: str) -> str:
    v = re.sub(r"\s*\([^)]*\)\s*$", "", v or "").strip()
    return v.split(" / ")[0].strip()


def zone_code(v: str) -> str:
    m = re.search(r"\(([^)]+)\)", v or "")
    if not m:
        return ""
    code = m.group(1).split(";")[0].strip().upper()
    return ZONE_ALIASES.get(code, code)


def norm_division(v: str) -> str:
    v = re.sub(r"\s*\([^)]*\)\s*$", "", v or "").strip()
    v = re.split(r"\s+(?:type|category|elevation|number of|track)\b", v, flags=re.I)[0].strip(" .-")
    up = v.upper()
    return DIVISION_ALIASES.get(up, up)


def parse_platforms(raw: str) -> str:
    """Explicit total only; minimums/placeholders/conflicts become blank."""
    s = (raw or "").strip()
    if is_unknown(s) or s.startswith(("≥", ">=")):
        return ""
    if re.match(r"^0\b", s):
        return ""
    m = re.match(r"^(\d+)\b", s)
    if not m:
        return ""
    rest = s[m.end():]
    nums = [int(x) for x in re.findall(r"\d+", rest)]
    if any(n != int(m.group(1)) and n < 100 for n in nums) and re.search(r"railyatri|wiki|:" , rest, re.I):
        return ""  # conflicting claims inside the cell
    return m.group(1)


def missing_fields(r: dict) -> str:
    miss = []
    def blank(f):
        v = (r.get(f, "") or "").strip()
        return v == "" or v == "#N/A"
    if blank("district"): miss.append("district")
    if blank("state"): miss.append("state")
    if blank("hindi_name"): miss.append("hindi_name")
    if blank("regional_name"): miss.append("regional_name")
    if blank("latitude"): miss.append("coordinates")
    if blank("zone"): miss.append("zone")
    if blank("division"): miss.append("division")
    if blank("platforms"): miss.append("platforms")
    return ", ".join(miss)


def load_master() -> list[dict]:
    if MASTER.exists():
        return list(csv.DictReader(open(MASTER, encoding="utf-8-sig")))
    rows = list(csv.DictReader(open(AUDIT, encoding="utf-8-sig")))
    for r in rows:
        r["last_batch"] = ""
        r["notes"] = ""
    return rows


def build_corrected(ai_rows: list[dict], master_by_code: dict) -> list[dict]:
    out = []
    for ai in ai_rows:
        code = ai["Code"].strip()
        cur = master_by_code[code]
        row = {"code": code, "station_name": cur["station_name"]}
        notes = []
        # zone / division
        row["zone"] = cur["zone"] if cur["zone"].strip() and cur["zone"].strip() != "?" else zone_code(ai.get("Zone", ""))
        div = norm_division(ai.get("Division", ""))
        row["division"] = cur["division"] if cur["division"].strip() else div
        if row["division"] != cur["division"].strip() and div:
            notes.append("division: AI fill")
        # district / state (keep master spelling unless missing)
        row["district"] = cur["district"] if cur["district"].strip() not in ("", "#N/A") else (ai.get("District", "") or "").strip()
        row["state"] = cur["state"] if cur["state"].strip() not in ("", "#N/A") else (ai.get("State", "") or "").strip()
        # platforms: master if present else parsed AI total
        row["platforms"] = cur["platforms"].strip() or parse_platforms(ai.get("Platforms", ""))
        # hindi
        row["hindi_name"] = cur["hindi_name"] if cur["hindi_name"].strip() else clean_variant(ai.get("Hindi Name", ""))
        if is_unknown(row["hindi_name"]):
            row["hindi_name"] = ""
        # regional (skip fills for hi stations per audit convention)
        reg = clean_variant(ai.get("Regional / Local Script", ""))
        if is_unknown(reg):
            reg = ""
        row["regional_name"] = cur["regional_name"] if cur["regional_name"].strip() else ("" if cur.get("local_language") == "hi" else reg)
        # verified corrections override everything
        if code in CORRECTIONS:
            for f, v in CORRECTIONS[code].items():
                if f != "notes":
                    row[f] = v
            notes.append(CORRECTIONS[code]["notes"])
        row["notes"] = "; ".join(notes)
        out.append(row)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", type=int, required=True)
    ap.add_argument("--ai-file", required=True)
    ap.add_argument("--no-merge", action="store_true", help="only write corrected batch CSV")
    args = ap.parse_args()

    ai_rows = list(csv.DictReader(open(args.ai_file, encoding="utf-8-sig")))
    master = load_master()
    by_code = {r["code"]: r for r in master}
    before = Counter()
    for r in master:
        for f in ["district", "state", "hindi_name", "regional_name", "latitude", "zone", "division", "platforms"]:
            if not r[f].strip() or r[f].strip() == "#N/A":
                before[f] += 1

    corrected = build_corrected(ai_rows, by_code)
    out_csv = REPORTS / f"batch_{args.batch:03d}_corrected.csv"
    cols = ["code", "station_name", "zone", "division", "district", "state", "platforms",
            "hindi_name", "regional_name", "notes"]
    with open(out_csv, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        w.writerows(corrected)
    print(f"wrote {out_csv} ({len(corrected)} rows)")

    if args.no_merge:
        return

    backup = MASTER.with_suffix(".csv.bak")
    had_master = MASTER.exists()
    if had_master:
        shutil.copyfile(MASTER, backup)
    changed = Counter()
    for row in corrected:
        cur = by_code[row["code"]]
        for f in cols[2:9]:
            if row[f] and row[f] != cur.get(f, ""):
                cur[f] = row[f]
                changed[f] += 1
        cur["last_batch"] = str(args.batch)
        if row["notes"]:
            cur["notes"] = (cur["notes"] + "; " if cur["notes"] else "") + f"Batch-{args.batch}: {row['notes']}"
    for r in master:
        r["missing_fields"] = missing_fields(r)
    mcols = list(master[0].keys())
    with open(MASTER, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=mcols)
        w.writeheader()
        w.writerows(master)
    after = Counter()
    for r in master:
        for f in ["district", "state", "hindi_name", "regional_name", "latitude", "zone", "division", "platforms"]:
            if not r[f].strip() or r[f].strip() == "#N/A":
                after[f] += 1
    print(f"merged into {MASTER} (backup: {backup.name if had_master else 'none - first run from audit'})")
    print(f"field changes this batch: {dict(changed)}")
    for f in ["district", "state", "hindi_name", "regional_name", "latitude", "zone", "division", "platforms"]:
        print(f"  {f:15s} missing {before[f]} -> {after[f]}")

    record_operation(
        kind="updation",
        title=f"apply_batch_correction: station batch {args.batch} merged",
        summary=f"Batch {args.batch}: merged {len(corrected)} corrected rows into station_data_master.csv; "
                f"field changes {dict(changed)}.",
        artifacts=[str(out_csv.relative_to(ROOT)), str(MASTER.relative_to(ROOT))],
        details={"batch": args.batch, "corrected_rows": len(corrected),
                 "field_changes": dict(changed)},
    )


if __name__ == "__main__":
    main()
