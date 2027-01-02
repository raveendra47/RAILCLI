"""Apply adjudicated fixes for the 4 non-identical trains from the
IndianRailInfo PDF audit (reports/iri_pdf_audit_2027-01-02.md).

Decisions (source of truth = IRI PDFs generated 2027-01-02; RailGrid snapshot
2026-11-25 contradictions noted in the apply report):
  17641  CHANGED_HALTS      drop HKR stop (PDF KCG->NRKR has no HKR halt;
                            reverse 17642 identical without HKR)
  22185  CHANGED_ENDPOINT  PDF route ASV(dep20:00,km0)->ND->...->PUNE.
                            DB was corrupted by Jan-2 halt-merge insert:
                            ND first (km48), ASV second (km0), origin_name
                            'AHMEDABAD JN' mismatched to code ND. Move ASV
                            stop to front, origin = ASARVA.
  22186  CHANGED_ENDPOINT  drop ADI stop (PDF ends ...ND->ASV 07:49 km632;
                            DB had ASV 07:49 then ADI 07:35 out of order).
                            Destination = ASARVA.
  11094  CATEGORY_MISMATCH PDF Type: SuperFast, name Mahanagari SF Express.
                            Move Express/Mail -> Superfast (entry unchanged).
                            Held follow-ups: 11093 pair direction (no PDF),
                            zone_code WCR vs PDF CR.

Stages FULL Express_Mail + Superfast category files (modified copies of the
live DB timetables) through stage_batch -> apply_batch (backup + transaction
+ JSON exports + automatic AUDIT_LOG record). Aborts before --apply if the
dry-run preview shows any trains removed/added unexpectedly.
"""
import datetime
import json
import pathlib
import re
import sqlite3
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.services.db import RailDB  # noqa: E402

DB_PATH = ROOT / "data" / "railways.db"
REPORT = []


def log(*a):
    s = " ".join(str(x) for x in a)
    REPORT.append(s)
    print(s, flush=True)


def main():
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    db = RailDB(str(DB_PATH))
    express = db.load_timetable("Express/Mail")
    superfast = db.load_timetable("Superfast")

    # 17641: drop HKR halt stop
    e17641 = express["17641"]
    before = len(e17641["route"])
    e17641["route"] = [s for s in e17641["route"] if s["station_code"] != "HKR"]
    e17641["total_stations"] = len(e17641["route"])
    log(f"17641 CHANGED_HALTS: dropped HKR stop ({before} -> {len(e17641['route'])} stops); "
        f"PDF MRSH 21:30 -> WOC 22:03 direct")

    # 22185: move ASV stop to front, origin ASARVA
    e22185 = superfast["22185"]
    route = e22185["route"]
    asv = [s for s in route if s["station_code"] == "ASV"]
    assert len(asv) == 1, asv
    e22185["route"] = asv + [s for s in route if s["station_code"] != "ASV"]
    e22185["origin"] = "ASARVA"
    log("22185 CHANGED_ENDPOINT: moved ASV stop (dep 20:00, km0) to front; origin ND/'AHMEDABAD JN' -> ASV/ASARVA")

    # 22186: drop ADI stop, destination ASARVA
    e22186 = superfast["22186"]
    before = len(e22186["route"])
    e22186["route"] = [s for s in e22186["route"] if s["station_code"] != "ADI"]
    e22186["total_stations"] = len(e22186["route"])
    e22186["destination"] = "ASARVA"
    log(f"22186 CHANGED_ENDPOINT: dropped ADI stop ({before} -> {len(e22186['route'])} stops); "
        f"destination ADI -> ASV (PDF final ND 06:25 -> ASV arr 07:49 km632)")

    # 11094: move Express/Mail -> Superfast
    assert "11094" in express and "11094" not in superfast
    superfast["11094"] = express.pop("11094")
    log("11094 CATEGORY_MISMATCH: moved Express/Mail -> Superfast (PDF Type: SuperFast); entry unchanged")
    log("HELD follow-ups: 11093 (pair, no PDF in folder) category/zone; 11094 zone_code WCR vs PDF CR")

    out_dir = ROOT / "data" / "processed" / "Trains" / "Reports" / f"staging-iri-audit-fix-{stamp}"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "Express_Mail.json").write_text(json.dumps(express, indent=2), encoding="utf-8")
    (out_dir / "Superfast.json").write_text(json.dumps(superfast, indent=2), encoding="utf-8")
    log(f"staging files: {out_dir}/Express_Mail.json ({len(express)} trains), Superfast.json ({len(superfast)} trains)")

    proc = subprocess.run([sys.executable, str(ROOT / "Scripts" / "stage_batch.py"),
                           "--source", str(out_dir), "--label", f"iri-audit-fix-{stamp}"])
    if proc.returncode != 0:
        log("STAGE REJECTED - not applying")
        (ROOT / "reports" / "iri_audit_fix_apply_2027-01-02.txt").write_text("\n".join(REPORT) + "\n", encoding="utf-8")
        return proc.returncode
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    batch_id = con.execute("SELECT MAX(id) FROM ingest_batches").fetchone()[0]
    con.close()
    log(f"staged batch #{batch_id}")

    proc = subprocess.run([sys.executable, str(ROOT / "Scripts" / "apply_batch.py"), "--batch", str(batch_id)],
                          capture_output=True, text=True)
    print(proc.stdout)
    if proc.returncode != 0:
        print(proc.stderr, file=sys.stderr)
        log("PREVIEW FAILED - not applying")
        (ROOT / "reports" / "iri_audit_fix_apply_2027-01-02.txt").write_text("\n".join(REPORT) + "\n", encoding="utf-8")
        return proc.returncode
    preview = (ROOT / "reports" / f"apply_batch_{batch_id}_preview.txt").read_text(encoding="utf-8")
    log(f"preview: {preview.strip()}")
    m_add = re.search(r"added=(\d+)", preview)
    m_rem = re.search(r"removed=(\d+)", preview)
    if not (m_add and m_rem and int(m_add.group(1)) == 0 and int(m_rem.group(1)) == 0):
        log("ABORT: unexpected added/removed in preview - not applying")
        (ROOT / "reports" / "iri_audit_fix_apply_2027-01-02.txt").write_text("\n".join(REPORT) + "\n", encoding="utf-8")
        return 1

    subprocess.run([sys.executable, str(ROOT / "Scripts" / "apply_batch.py"),
                    "--batch", str(batch_id), "--apply"], check=True)
    log(f"APPLIED batch #{batch_id} (backup + DB transaction + JSON exports + AUDIT_LOG record by apply_batch)")

    report_path = ROOT / "reports" / "iri_audit_fix_apply_2027-01-02.txt"
    report_path.write_text("\n".join(REPORT) + "\n", encoding="utf-8")
    print(f"apply report: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
