"""Audit IndianRailInfo train PDFs against railways.db (report-only).

Parses every IRI-<number>-*.pdf under the category subfolders of the
IndianRailInfo download folder, compares halts/times/km/run-days/endpoints
against the SQLite DB (read-only), and classifies each train into exactly one
bucket: PARSE_FAIL, NEW_TRAIN, CHANGED_ENDPOINT, CHANGED_HALTS, CHANGED_TIMES,
CATEGORY_MISMATCH, IDENTICAL. Writes reports/iri_pdf_audit_<date>.md + .csv
and appends a record to reports/AUDIT_LOG.md + audit_log.jsonl via
audit_log.record_operation(). Never writes to the DB or JSON data.

Parser adapted from Scripts\apply_iri_refresh.py (parse_train_pdf) so the
comparison uses the same halt-level semantics as the Jan-2 apply.

Usage:
  python -m src.scrapers.audit_iri_pdfs [--iri-dir PATH] [--db PATH] [--date YYYY-MM-DD]
"""
import argparse
import collections
import csv
import pathlib
import re
import sqlite3
import sys

import fitz  # PyMuPDF

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))

from src.paths import PROJECT_ROOT  # noqa: E402
from src.scrapers.audit_log import record_operation  # noqa: E402
from src.services.db import RailDB  # noqa: E402

DEFAULT_IRI_DIR = pathlib.Path(r"D:\Downloads\Documents\IndianRailInfo")
WEEKDAY_ABBR = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

FOLDER2CATEGORY = {
    "DEMU": "Passenger/Local", "EMU-Kolkata": "Passenger/Local",
    "EMU-Mumbai": "Passenger/Local", "MEMU": "Passenger/Local",
    "Passenger": "Passenger/Local", "Jan Shatabdi": "Jan Shatabdi",
    "Mail-Express": "Express/Mail", "Rajdhani": "Rajdhani",
    "SuperFast": "Superfast", "Vande Bharat": "Vande Bharat",
}


def _col(x):
    if x < 80: return "#"
    if x < 140: return "code"
    if x < 258: return "name"
    if x < 298: return "arr"
    if x < 340: return "dep"
    if x < 368: return "halt"
    if x < 403: return "pf"
    if x < 427: return "day"
    if x < 455: return "km"
    if x < 480: return "spd"
    if x < 503: return "elv"
    return "zone"


def parse_train_pdf(p: pathlib.Path):
    """Same words-clustering parser as Scripts/apply_iri_refresh.py."""
    d = fitz.open(p)
    full = "\n".join(pg.get_text() for pg in d)
    subject = d.metadata.get("subject") or ""
    rows_words = []
    for page in d:
        rows = {}
        for w in page.get_text("words"):
            rows.setdefault(round(w[1] / 2) * 2, []).append(w)
        rows_words.append(rows)
    d.close()
    stations = []
    for rows in rows_words:
        for y in sorted(rows):
            cells = collections.defaultdict(list)
            for w in sorted(rows[y], key=lambda w: w[0]):
                cells[_col(w[0])].append(w[4])
            if "#" in cells and cells["#"][0].isdigit() and "code" in cells:
                stations.append({k: " ".join(v).strip() for k, v in cells.items()})
            elif stations and "name" in cells and not any(k in cells for k in ("arr", "dep", "km", "code")):
                stations[-1]["prev"] = " ".join(cells["name"])
    for st in stations:
        if "prev" in st:
            st["name"] = (st.get("name", "") + " " + st.pop("prev")).strip()
        st["name"] = re.split(r"https?://", st.get("name", ""))[0].strip()
    mt = re.search(r"Type:\s*(.+?)\s+Zone:\s*(\S+)", full)
    md = re.search(r"Departs\s+([^\n]+)", full)
    route = []
    for st in stations:
        def fmt(t, day):
            return f"{t} (Day {day})" if t else "-"
        route.append({
            "station_code": st["code"], "station_name": st["name"].upper(),
            "arrival": fmt(st.get("arr"), st.get("day", "1")),
            "departure": fmt(st.get("dep"), st.get("day", "1")),
            "halt": "-", "distance_km": int(st["km"]) if str(st.get("km", "")).isdigit() else 0,
            "day": str(st.get("day", "1")),
        })
    departs = (md.group(1).strip() if md else "Daily")
    run_days = None
    if departs != "Daily":
        run_days = [x.strip() for x in departs.split(",") if x.strip() in WEEKDAY_ABBR]
    return dict(num=re.match(r"IRI-(\d+)-", p.name).group(1), subject=subject,
                type=(mt.group(1).strip() if mt else "?"), zone=(mt.group(2) if mt else None),
                route=route, run_days=run_days, departs_raw=departs)


def abs_min(hhmm_day):
    if not hhmm_day or hhmm_day == "-":
        return None
    m = re.match(r"(\d{2}):(\d{2})\s*\(Day (\d+)\)", hhmm_day)
    return (int(m.group(3)) - 1) * 1440 + int(m.group(1)) * 60 + int(m.group(2)) if m else None


def db_halt_stops(route):
    """Halt stops of a DB timetable entry (same rule as apply_iri_refresh)."""
    out = []
    for i, s in enumerate(route):
        dep, arr = abs_min(s.get("departure")), abs_min(s.get("arrival"))
        if i == 0 or i == len(route) - 1 or (dep is not None and arr is not None and dep > arr):
            out.append(s)
    return out


def classify(pdf_path, parsed, db_trains, timetable_for):
    num = parsed["num"]
    folder = pdf_path.parent.name
    expected_cat = FOLDER2CATEGORY.get(folder, "?")
    row = {
        "train_number": num, "file": pdf_path.name, "folder": folder,
        "pdf_expected_category": expected_cat, "db_category": "", "bucket": "",
        "pdf_halts": len(parsed["route"]), "db_stops": "", "db_halts": "", "detail": "",
    }
    meta = db_trains.get(num)
    if meta is None:
        row["bucket"] = "NEW_TRAIN"
        row["detail"] = "train number not in DB trains table"
        return row
    row["db_category"] = meta["category"]
    entry = timetable_for(meta["category"]).get(num)
    if entry is None:
        row["bucket"] = "PARSE_FAIL"
        row["detail"] = "in DB index but missing from reconstructed timetable"
        return row
    db_route = entry.get("route") or []
    halts = db_halt_stops(db_route)
    row["db_stops"], row["db_halts"] = len(db_route), len(halts)

    diffs = []  # (bucket_rank, text) — lowest rank wins as primary bucket
    pdf_codes = [s["station_code"] for s in parsed["route"]]
    if pdf_codes and (pdf_codes[0] != meta["origin_code"] or pdf_codes[-1] != meta["destination_code"]):
        diffs.append((1, f"CHANGED_ENDPOINT: pdf {pdf_codes[0]}->{pdf_codes[-1]} "
                          f"vs db {meta['origin_code']}->{meta['destination_code']}"))
    db_halt_codes = [s["station_code"] for s in halts]
    if db_halt_codes != pdf_codes:
        diffs.append((2, f"CHANGED_HALTS: db_halts={len(db_halt_codes)} pdf_halts={len(pdf_codes)} "
                          f"db_only={sorted(set(db_halt_codes) - set(pdf_codes))} "
                          f"pdf_only={sorted(set(pdf_codes) - set(db_halt_codes))}"))

    by_code = {}
    for h in halts:
        by_code.setdefault(h["station_code"], h)
    time_diffs = []
    for ps in parsed["route"]:
        ds = by_code.get(ps["station_code"])
        if ds is None:
            continue
        for key in ("arrival", "departure"):
            if ps.get(key) and ps[key] != "-" and ds.get(key) != ps[key]:
                time_diffs.append(f"{ps['station_code']}.{key}: pdf={ps[key]} db={ds.get(key)}")
        if ps.get("distance_km") and ds.get("distance_km") is not None \
                and int(ps["distance_km"]) != int(ds["distance_km"]):
            time_diffs.append(f"{ps['station_code']}.km: pdf={ps['distance_km']} db={ds['distance_km']}")
    pdf_days = list(WEEKDAY_ABBR) if parsed["departs_raw"] == "Daily" else parsed["run_days"]
    db_days = entry.get("run_days")
    if pdf_days is not None and db_days is not None and set(pdf_days) != set(db_days):
        time_diffs.append(f"run_days: pdf={sorted(set(pdf_days))} db={sorted(set(db_days))}")
    if time_diffs:
        diffs.append((3, "CHANGED_TIMES: " + "; ".join(time_diffs[:12])
                      + (f" (+{len(time_diffs) - 12} more)" if len(time_diffs) > 12 else "")))
    if meta["category"] != expected_cat:
        diffs.append((4, f"CATEGORY_MISMATCH: folder={folder}({expected_cat}) db={meta['category']}"))

    if not diffs:
        row["bucket"] = "IDENTICAL"
    else:
        diffs.sort(key=lambda d: d[0])
        row["bucket"] = diffs[0][1].split(":", 1)[0]
        row["detail"] = " | ".join(t for _, t in diffs)
    return row


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--iri-dir", type=pathlib.Path, default=DEFAULT_IRI_DIR)
    ap.add_argument("--db", type=pathlib.Path, default=pathlib.Path(PROJECT_ROOT) / "data" / "railways.db")
    ap.add_argument("--out-dir", type=pathlib.Path, default=pathlib.Path(PROJECT_ROOT) / "reports")
    ap.add_argument("--date", default=None, help="YYYY-MM-DD stamp for output files (default: today)")
    args = ap.parse_args(argv)
    date = args.date or __import__("datetime").date.today().isoformat()

    pdfs = sorted(p for d in sorted(args.iri_dir.iterdir()) if d.is_dir()
                  for p in d.glob("IRI-*.pdf") if re.match(r"IRI-(\d+)-", p.name))
    con = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    db_trains = {r["train_number"]: dict(r) for r in con.execute(
        "SELECT train_number, category, origin_code, destination_code FROM trains")}
    con.close()
    db = RailDB(str(args.db))
    tt_cache = {}

    def timetable_for(cat):
        if cat not in tt_cache:
            tt_cache[cat] = db.load_timetable(cat)
        return tt_cache[cat]

    rows = []
    for p in pdfs:
        base = {"train_number": (re.match(r"IRI-(\d+)-", p.name).group(1) if re.match(r"IRI-(\d+)-", p.name) else "?"),
                "file": p.name, "folder": p.parent.name, "pdf_expected_category": FOLDER2CATEGORY.get(p.parent.name, "?"),
                "db_category": "", "bucket": "PARSE_FAIL", "pdf_halts": "", "db_stops": "", "db_halts": "", "detail": ""}
        try:
            parsed = parse_train_pdf(p)
            if len(parsed["route"]) < 2:
                base["detail"] = f"parsed route has {len(parsed['route'])} stops (<2)"
                rows.append(base)
                continue
            rows.append(classify(p, parsed, db_trains, timetable_for))
        except Exception as exc:  # per-train failure must not abort the audit
            base["detail"] = f"{type(exc).__name__}: {exc}"
            rows.append(base)

    counts = collections.Counter(r["bucket"] for r in rows)
    dupes = sorted(n for n, c in collections.Counter(r["train_number"] for r in rows).items() if c > 1)
    assert sum(counts.values()) == len(pdfs) == len(rows), (counts, len(pdfs), len(rows))

    args.out_dir.mkdir(parents=True, exist_ok=True)
    md_path = args.out_dir / f"iri_pdf_audit_{date}.md"
    csv_path = args.out_dir / f"iri_pdf_audit_{date}.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()) if rows else [])
        w.writeheader()
        w.writerows(rows)

    lines = [
        f"# IndianRailInfo PDF audit — {date}",
        "",
        f"- Source folder: `{args.iri_dir}`",
        f"- Reference DB (read-only): `{args.db}`",
        f"- Train PDFs audited: {len(rows)}" + (f"; duplicate numbers: {dupes}" if dupes else ""),
        "",
        "## Summary by bucket",
        "",
    ]
    for bucket in ["IDENTICAL", "CHANGED_TIMES", "CHANGED_HALTS", "CHANGED_ENDPOINT",
                   "CATEGORY_MISMATCH", "NEW_TRAIN", "PARSE_FAIL"]:
        lines.append(f"- {bucket}: {counts.get(bucket, 0)}")
    lines += ["", "## Per-train results", "",
              "| Train | Folder | Bucket | PDF halts | DB stops | DB halts | Detail |",
              "|---|---|---|---:|---:|---:|---|"]
    for r in rows:
        detail = r["detail"].replace("|", "/")
        lines.append(f"| {r['train_number']} | {r['folder']} | {r['bucket']} | {r['pdf_halts']} "
                     f"| {r['db_stops']} | {r['db_halts']} | {detail} |")
    lines.append("")
    md_path.write_text("\n".join(lines), encoding="utf-8")

    summary = (f"Audited {len(rows)} train PDFs vs railways.db (read-only): "
               + ", ".join(f"{b}={counts.get(b, 0)}" for b in
                           ["IDENTICAL", "CHANGED_TIMES", "CHANGED_HALTS", "CHANGED_ENDPOINT",
                            "CATEGORY_MISMATCH", "NEW_TRAIN", "PARSE_FAIL"])
               + (f"; duplicate numbers: {dupes}" if dupes else ""))
    print(summary)
    print(f"report: {md_path}\ncsv:    {csv_path}")
    record_operation(
        kind="audit",
        title=f"IndianRailInfo PDF audit ({len(rows)} train PDFs)",
        summary=summary,
        artifacts=[str(md_path.relative_to(pathlib.Path(PROJECT_ROOT))).replace("\\", "/"),
                   str(csv_path.relative_to(pathlib.Path(PROJECT_ROOT))).replace("\\", "/")],
        details={"source": str(args.iri_dir), "counts": dict(counts), "report_only": True},
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
