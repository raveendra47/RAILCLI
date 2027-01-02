"""Apply a staged ingest batch to live tables (Phase 2b) - transactional, backed-up.

Usage:
  python scripts/apply_batch.py --batch N            # dry-run diff preview (default)
  python scripts/apply_batch.py --batch N --apply    # backup + transaction + exports
  python scripts/apply_batch.py --rollback --batch N # restore pre-batch backup + exports

Flow: backup DB -> diff preview (staged vs live, scoped to batch categories)
-> [apply] single transaction promotes staging to live, writes integrity rows,
marks batch applied, regenerates JSON exports. Rollback restores the backup
and regenerates exports, marking the batch rolled_back.
"""
import argparse, collections, datetime, json, pathlib, shutil, sqlite3, subprocess, sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
DB_PATH = ROOT / "data" / "railways.db"
BACKUP_DIR = ROOT / "data" / "processed" / "Backups" / "database"
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from export_json import export_routes, export_categorized  # noqa: E402
from src.services.db import RailDB  # noqa: E402
try:
    from src.scrapers.audit_log import record_operation  # noqa: E402
except Exception:  # log must never break an apply
    def record_operation(*a, **k):
        return None


def connect():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA busy_timeout=5000")
    return con


def load_staged(con, batch_id):
    trains = con.execute("SELECT * FROM stg_trains WHERE batch_id=? ORDER BY train_number", (batch_id,)).fetchall()
    classes = collections.defaultdict(list)
    for r in con.execute("SELECT train_number, class_code FROM stg_train_classes WHERE batch_id=? ORDER BY train_number, seq", (batch_id,)):
        classes[r[0]].append(r[1])
    days = collections.defaultdict(set)
    for r in con.execute("SELECT train_number, weekday FROM stg_train_run_days WHERE batch_id=?", (batch_id,)):
        days[r[0]].add(r[1])
    stops = collections.defaultdict(list)
    for r in con.execute(
            "SELECT train_number, station_code, station_name, arr_time, dep_time, arr_day, dep_day, arr_abs, dep_abs, distance_km "
            "FROM stg_route_stops WHERE batch_id=? ORDER BY train_number, seq", (batch_id,)):
        stops[r[0]].append(tuple(r[1:]))
    return trains, classes, days, stops


def diff_preview(con, batch_id, staged_trains, classes, days, stops_map):
    cats = sorted({r["category"] for r in staged_trains})
    staged = {r["train_number"]: r for r in staged_trains}
    live = {r["train_number"]: r for r in con.execute(
        "SELECT * FROM trains WHERE category IN (%s)" % ",".join("?" * len(cats)), tuple(cats))}
    added = sorted(set(staged) - set(live))
    removed = sorted(set(live) - set(staged))
    changed, examples = [], []
    for num in sorted(set(staged) & set(live)):
        s, lv = staged[num], live[num]
        diffs = []
        if s["train_name"] != lv["train_name"]: diffs.append("train_name")
        if s["origin_name"] != lv["origin_name"]: diffs.append("origin_name")
        if s["destination_name"] != lv["destination_name"]: diffs.append("destination_name")
        if s["zone_code"] != lv["zone_code"]: diffs.append("zone_code")
        if s["train_status"] != lv["train_status"]: diffs.append("train_status")
        if (s["return_train_raw"] or None) != (lv["return_train"] or lv["return_train_raw"]): diffs.append("return_train")
        live_cls = [r[0] for r in con.execute("SELECT class_code FROM train_classes WHERE train_number=? ORDER BY seq", (num,))]
        if classes.get(num, []) != live_cls: diffs.append("classes")
        live_days = {r[0] for r in con.execute("SELECT weekday FROM train_run_days WHERE train_number=?", (num,))}
        if days.get(num, set()) != live_days: diffs.append("run_days")
        live_stops = [tuple(r) for r in con.execute(
            "SELECT station_code, station_name, arr_time, dep_time, arr_day, dep_day, arr_abs, dep_abs, distance_km "
            "FROM route_stops WHERE train_number=? ORDER BY seq", (num,))]
        if stops_map.get(num, []) != live_stops: diffs.append("route_stops")
        if diffs:
            changed.append(num)
            if len(examples) < 10: examples.append((num, diffs))
    new_codes = sorted({r[0] for stops in stops_map.values() for r in stops} -
                       {r[0] for r in con.execute("SELECT code FROM stations")})
    return cats, added, removed, changed, examples, new_codes


def make_backup(con, batch_id, keep=5):
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    dst = BACKUP_DIR / f"railways-pre-batch-{batch_id}.db"
    if dst.exists():
        raise SystemExit(f"backup already exists: {dst}")
    shutil.copy2(DB_PATH, dst)
    # Retention: never prune the just-created backup; sort by mtime
    # (lexicographic name sort puts batch-10 before batch-2).
    backups = sorted((p for p in BACKUP_DIR.glob("railways-pre-batch-*.db") if p != dst),
                     key=lambda p: p.stat().st_mtime)
    for old in backups[:-keep] if keep else []:
        old.unlink(); print(f"pruned old backup {old.name}")
    print(f"backup: {dst} ({dst.stat().st_size/1e6:.1f} MB)")
    return dst


def run_exports(db_path):
    db = RailDB(str(db_path))
    routes_dir = ROOT / "data" / "processed" / "Routes"
    counts = export_routes(db, routes_dir)
    export_categorized(db, ROOT / "data" / "processed" / "Trains" / "categorized_trains.json")
    print(f"exports regenerated: routes={sum(counts.values())} trains across {len(counts)} files")


def do_apply(batch_id):
    con = connect()
    batch = con.execute("SELECT * FROM ingest_batches WHERE id=?", (batch_id,)).fetchone()
    assert batch, f"batch {batch_id} not found"
    assert batch["status"] == "staged", f"batch status is {batch['status']}, expected staged"
    staged_trains, classes, days, stops_map = load_staged(con, batch_id)
    cats, added, removed, changed, examples, new_codes = diff_preview(con, batch_id, staged_trains, classes, days, stops_map)
    print("=== DIFF PREVIEW (scoped categories: %s) ===" % ", ".join(cats))
    print(f"added={len(added)} removed={len(removed)} changed={len(changed)} new_station_codes={len(new_codes)}")
    print(f"examples: {examples}")
    if new_codes:
        print(f"new station codes: {new_codes}")
    prev = pathlib.Path(f"reports/apply_batch_{batch_id}_preview.txt")
    (ROOT / "reports").mkdir(exist_ok=True)
    (ROOT / prev).write_text(
        f"batch={batch_id} cats={cats}\nadded={len(added)} {added[:20]}\nremoved={len(removed)} {removed[:20]}\n"
        f"changed={len(changed)} {examples}\nnew_codes={new_codes}\n", encoding="utf-8")
    print(f"preview saved: {prev} (dry-run: no backup created)")
    print("dry-run only - pass --apply to promote this batch")
    con.close()
    return cats, added, removed, changed, new_codes, None


def promote(batch_id, cats, added, removed, changed, new_codes):
    con = connect()
    make_backup(con, batch_id)
    staged_trains, classes, days, stops_map = load_staged(con, batch_id)
    staged = {r["train_number"]: r for r in staged_trains}
    try:
        con.execute("BEGIN IMMEDIATE")
        # stubs for new station codes
        for code in new_codes:
            nm = next((r[1] for stops in stops_map.values() for r in stops if r[0] == code), code)
            con.execute("INSERT INTO stations (code, name, station_type, operational_category, source) "
                        "VALUES (?,?, 'invalid', 'invalid_unmatched', 'route-stub')", (code, nm))
            con.execute("INSERT INTO integrity_log (kind, subject, detail) VALUES ('route_stub', ?, ?)",
                        (code, f"created from batch {batch_id}; name={nm}"))
        # removed trains: clear referencing returns first
        for num in removed:
            con.execute("UPDATE trains SET return_train=NULL WHERE return_train=?", (num,))
            con.execute("DELETE FROM route_stops WHERE train_number=?", (num,))
            con.execute("DELETE FROM train_classes WHERE train_number=?", (num,))
            con.execute("DELETE FROM train_run_days WHERE train_number=?", (num,))
            con.execute("DELETE FROM trains WHERE train_number=?", (num,))
        # upsert changed+added (and identical ones harmlessly rewritten)
        for num, s in staged.items():
            con.execute("DELETE FROM route_stops WHERE train_number=?", (num,))
            con.execute("DELETE FROM train_classes WHERE train_number=?", (num,))
            con.execute("DELETE FROM train_run_days WHERE train_number=?", (num,))
            con.execute(
                "INSERT INTO trains (train_number, train_name, category, origin_code, destination_code, "
                "origin_name, destination_name, zone_code, return_train, return_train_raw, train_status, raw_extra) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(train_number) DO UPDATE SET train_name=excluded.train_name, category=excluded.category, "
                "origin_code=excluded.origin_code, destination_code=excluded.destination_code, "
                "origin_name=excluded.origin_name, destination_name=excluded.destination_name, "
                "zone_code=excluded.zone_code, return_train=NULL, return_train_raw=excluded.return_train_raw, "
                "train_status=excluded.train_status, raw_extra=excluded.raw_extra",
                (num, s["train_name"], s["category"], s["origin_code"], s["destination_code"],
                 s["origin_name"], s["destination_name"], s["zone_code"], None, s["return_train_raw"],
                 s["train_status"], s["raw_extra"]))
            for ci, c in enumerate(classes.get(num, [])):
                con.execute("INSERT INTO train_classes VALUES (?,?,?)", (num, c, ci))
            for wd in sorted(days.get(num, set())):
                con.execute("INSERT INTO train_run_days VALUES (?,?)", (num, wd))
            for seq, r in enumerate(stops_map.get(num, []), 1):
                con.execute("INSERT INTO route_stops VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                            (num, seq, r[0], r[2], r[3], r[4], r[5], r[6], r[7], r[8], r[1]))
        # second pass: resolve return FKs
        final_set = {r[0] for r in con.execute("SELECT train_number FROM trains")}
        for num, s in staged.items():
            raw = s["return_train_raw"]
            if raw and raw in final_set:
                con.execute("UPDATE trains SET return_train=? WHERE train_number=?", (raw, num))
            elif raw:
                con.execute("INSERT INTO integrity_log (kind, subject, detail) VALUES ('dangling_return', ?, ?)",
                            (num, f"batch {batch_id}: return_train_raw={raw} absent"))
        con.execute("UPDATE ingest_batches SET status='applied', finished_at=? WHERE id=?",
                    (datetime.datetime.now(datetime.timezone.utc).isoformat(), batch_id))
        fk = con.execute("PRAGMA foreign_key_check").fetchall()
        assert not fk, f"FK violations after promote: {fk[:5]}"
        con.commit()
        print(f"APPLIED batch {batch_id}: added={len(added)} removed={len(removed)} changed={len(changed)} new_codes={len(new_codes)}")
    except Exception:
        con.rollback()
        print("APPLY FAILED - transaction rolled back", file=sys.stderr)
        record_operation(kind="updation", title=f"apply_batch batch {batch_id} FAILED (rolled back)",
                         summary=f"Batch {batch_id} apply failed and was rolled back; no data changed.",
                         artifacts=[f"reports/apply_batch_{batch_id}_preview.txt"],
                         details={"batch": batch_id, "categories": cats}, status="error")
        raise
    finally:
        con.close()
    run_exports(DB_PATH)
    record_operation(kind="updation", title=f"apply_batch batch {batch_id} applied",
                     summary=f"Batch {batch_id} promoted to live DB + JSON exports: "
                             f"added={len(added)} removed={len(removed)} changed={len(changed)} new_codes={len(new_codes)}.",
                     artifacts=[f"reports/apply_batch_{batch_id}_preview.txt"],
                     details={"batch": batch_id, "categories": cats, "added": len(added),
                              "removed": len(removed), "changed": len(changed), "new_station_codes": new_codes})


def do_rollback(batch_id):
    backup = BACKUP_DIR / f"railways-pre-batch-{batch_id}.db"
    assert backup.exists(), f"no backup for batch {batch_id}: {backup}"
    con = connect(); con.execute("PRAGMA wal_checkpoint(TRUNCATE)"); con.close()
    for suf in ("-wal", "-shm"):
        p = pathlib.Path(str(DB_PATH) + suf)
        if p.exists(): p.unlink()
    shutil.copy2(backup, DB_PATH)
    con = connect()
    con.execute("UPDATE ingest_batches SET status='rolled_back' WHERE id=?", (batch_id,))
    con.commit(); con.close()
    print(f"rolled back batch {batch_id} from {backup.name}; exports regenerating...")
    run_exports(DB_PATH)
    record_operation(kind="updation", title=f"apply_batch batch {batch_id} rolled back",
                     summary=f"Batch {batch_id} rolled back to {backup.name}; DB + JSON exports regenerated.",
                     artifacts=[f"reports/apply_batch_{batch_id}_preview.txt"],
                     details={"batch": batch_id, "backup": backup.name})


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--batch", type=int, required=True)
    ap.add_argument("--apply", action="store_true", help="actually promote (default is dry-run preview)")
    ap.add_argument("--rollback", action="store_true", help="restore pre-batch backup instead")
    args = ap.parse_args()
    if args.rollback:
        do_rollback(args.batch)
        return
    cats, added, removed, changed, new_codes, backup = do_apply(args.batch)
    if args.apply:
        promote(args.batch, cats, added, removed, changed, new_codes)


if __name__ == "__main__":
    main()
