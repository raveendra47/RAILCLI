"""Append-only record of every audit / updation operation.

Every audit or updation run MUST call record_operation() so the operation
leaves a durable trail in:
  - reports/AUDIT_LOG.md     (human-readable, chronological sections)
  - reports/audit_log.jsonl  (one JSON object per operation, machine-readable)
  - audit_ledger table in data/railways.db (mirror of the file ledger;
    sync_file_to_db() reconciles any missed rows)

Kinds: "audit" (read-only checks/builds), "updation" (writes to DB/JSON data),
"backfill" (historical entries reconstructed from existing reports/).
"""
import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone

from src.paths import PROJECT_ROOT

REPORTS_DIR = os.path.join(PROJECT_ROOT, "reports")
MD_LOG = os.path.join(REPORTS_DIR, "AUDIT_LOG.md")
JSONL_LOG = os.path.join(REPORTS_DIR, "audit_log.jsonl")
DB_PATH = os.path.join(PROJECT_ROOT, "data", "railways.db")

_LEDGER_DDL = """
CREATE TABLE IF NOT EXISTS audit_ledger (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL, kind TEXT NOT NULL, title TEXT NOT NULL, status TEXT NOT NULL,
  summary TEXT, artifacts TEXT, details TEXT, UNIQUE(ts, title)
)
"""
_LEDGER_INDEX = "CREATE INDEX IF NOT EXISTS idx_audit_ledger_kind_ts ON audit_ledger(kind, ts)"

_IST = timezone(timedelta(hours=5, minutes=30))
_HEADER = """# Audit / Updation Log

Append-only record of every audit and updation operation on this project.
New entries are added by `src.scrapers.audit_log.record_operation()` — audits
append automatically on completion; updations must call it too (the
`stage_batch -> apply_batch` pipeline does, in `Scripts/apply_batch.py`).
Entries for 2027-01-01/02 below were backfilled from the dated reports in
`reports/` that predate this log.

"""


def ist_now() -> datetime:
    return datetime.now(_IST)


def _md_section(rec: dict) -> str:
    lines = [
        f"## {rec['ts']} — {rec['kind']}: {rec['title']}",
        f"- Status: {rec['status']}",
        f"- Summary: {rec['summary']}",
    ]
    if rec.get("artifacts"):
        lines.append("- Artifacts: " + ", ".join(f"`{a}`" for a in rec["artifacts"]))
    for key, val in (rec.get("details") or {}).items():
        text = val if isinstance(val, str) else json.dumps(val, ensure_ascii=False, sort_keys=True)
        lines.append(f"- {key}: {text}")
    return "\n".join(lines) + "\n\n"


def record_operation(kind: str, title: str, summary: str, artifacts=(),
                     details=None, status: str = "ok", when: datetime | None = None) -> dict:
    """Append one operation record to AUDIT_LOG.md + audit_log.jsonl. Returns the record."""
    rec = {
        "ts": (when or ist_now()).isoformat(timespec="seconds"),
        "kind": str(kind).lower(),
        "title": title,
        "status": status,
        "summary": summary,
        "artifacts": list(artifacts),
        "details": details or {},
    }
    os.makedirs(REPORTS_DIR, exist_ok=True)
    if not os.path.exists(MD_LOG):
        with open(MD_LOG, "w", encoding="utf-8") as fh:
            fh.write(_HEADER)
    with open(MD_LOG, "a", encoding="utf-8") as fh:
        fh.write(_md_section(rec))
    with open(JSONL_LOG, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    try:
        _insert_db(rec)
    except Exception as exc:  # ledger DB must never break the operation itself
        print(f"audit_log: DB ledger insert failed ({exc}); file ledger kept", file=sys.stderr)
    return rec


def _insert_db(rec: dict, db_path: str | None = None) -> bool:
    """Insert one record into audit_ledger (INSERT OR IGNORE). Returns True if inserted."""
    parent = os.path.dirname(db_path or DB_PATH)
    if parent:
        os.makedirs(parent, exist_ok=True)
    con = sqlite3.connect(db_path or DB_PATH, timeout=30)
    try:
        con.execute("PRAGMA busy_timeout=30000")
        con.execute(_LEDGER_DDL)
        con.execute(_LEDGER_INDEX)
        cur = con.execute(
            "INSERT OR IGNORE INTO audit_ledger (ts, kind, title, status, summary, artifacts, details) "
            "VALUES (?,?,?,?,?,?,?)",
            (rec["ts"], rec["kind"], rec["title"], rec["status"], rec.get("summary"),
             json.dumps(rec.get("artifacts") or [], ensure_ascii=False),
             json.dumps(rec.get("details") or {}, ensure_ascii=False)))
        con.commit()
        return cur.rowcount == 1
    finally:
        con.close()


def sync_file_to_db(db_path: str | None = None, jsonl_path: str | None = None) -> dict:
    """Mirror every record in audit_log.jsonl into audit_ledger (idempotent)."""
    path = jsonl_path or JSONL_LOG
    records = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    records.append(json.loads(line))
    inserted = sum(1 for rec in records if _insert_db(rec, db_path))
    return {"total": len(records), "inserted": inserted, "skipped": len(records) - inserted}


def _file_records(jsonl_path: str | None = None) -> list:
    path = jsonl_path or JSONL_LOG
    records = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    records.append(json.loads(line))
    return records


def _db_keys(db_path: str | None = None) -> set:
    con = sqlite3.connect(db_path or DB_PATH, timeout=30)
    try:
        con.execute(_LEDGER_DDL)
        return set(con.execute("SELECT ts, title FROM audit_ledger").fetchall())
    finally:
        con.close()


def check_ledgers(db_path: str | None = None, jsonl_path: str | None = None, sync: bool = False) -> dict:
    """Compare file ledger vs DB ledger; optionally sync when the DB is behind.

    DB rows with no file counterpart are reported, never deleted.
    """
    records = _file_records(jsonl_path)
    file_keys = [(r["ts"], r["title"]) for r in records]
    db_keys = _db_keys(db_path)
    missing_in_db = [k for k in file_keys if k not in db_keys]
    if sync and missing_in_db:
        sync_file_to_db(db_path, jsonl_path)
        db_keys = _db_keys(db_path)
        missing_in_db = [k for k in file_keys if k not in db_keys]
    missing_in_file = sorted(db_keys - set(file_keys))
    result = {
        "file_records": len(records),
        "db_records": len(db_keys),
        "missing_in_db": missing_in_db,
        "missing_in_file": missing_in_file,
        "last": ({"ts": records[-1]["ts"], "kind": records[-1]["kind"],
                  "title": records[-1]["title"]} if records else None),
    }
    result["ok"] = not missing_in_db and not missing_in_file
    return result


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Check/sync the audit ledger (file vs DB).")
    ap.add_argument("--check", action="store_true",
                    help="compare file vs DB ledger; auto-sync if DB is behind")
    ap.add_argument("--sync", action="store_true", help="mirror file ledger into DB, then check")
    args = ap.parse_args(argv)
    if not (args.check or args.sync):
        ap.print_help()
        return 2
    result = check_ledgers(sync=args.check or args.sync)
    print(f"file ledger records: {result['file_records']}")
    print(f"db ledger records:   {result['db_records']}")
    if result["missing_in_db"]:
        print(f"MISSING IN DB: {result['missing_in_db']}")
    if result["missing_in_file"]:
        print(f"MISSING IN FILE (never auto-deleted): {result['missing_in_file']}")
    if result["last"]:
        print(f"last entry: {result['last']['ts']} {result['last']['kind']}: {result['last']['title']}")
    print("OK" if result["ok"] else "MISMATCH")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
