"""Build data/railways.db (SQLite) from current JSON masters. Phase 0: no app changes.

Sources (post-reorganization):
  data/processed/Stations/stations_master.json      -> stations (+ stubs for route-only codes)
  data/reference/station_enrichment.json            -> station_names, platforms cross-check
  data/processed/Routes/*.json (13 files)           -> trains, train_classes, train_run_days, route_stops
Asserts: counts reconciliation, per-row time round-trip, FK check clean.
Backups/exports are NOT written here (Phase 2). Idempotent: rebuilds DB from scratch.
"""
import json, pathlib, re, sqlite3, collections, datetime, sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
try:
    from src.scrapers.audit_log import record_operation, sync_file_to_db
except Exception:  # logging must never break a rebuild
    def record_operation(*a, **k):
        return None
    def sync_file_to_db(*a, **k):
        return {}
DATA = ROOT / "data"
DB_PATH = DATA / "railways.db"
SCHEMA = pathlib.Path(__file__).with_name("schema.sql")

FILE2CAT = {"Amrit_Bharat": "Amrit Bharat", "Duronto": "Duronto", "Express_Mail": "Express/Mail",
            "Garib_Rath": "Garib Rath", "Humsafar": "Humsafar", "Jan_Shatabdi": "Jan Shatabdi",
            "Namo_Bharat": "Namo Bharat RRTS", "Passenger_Local": "Passenger/Local",
            "Rajdhani": "Rajdhani", "Shatabdi": "Shatabdi", "Superfast": "Superfast",
            "Suvidha": "Suvidha", "Vande_Bharat": "Vande Bharat"}
WEEKDAY = {"Mon": 0, "Tue": 1, "Wed": 2, "Thu": 3, "Fri": 4, "Sat": 5, "Sun": 6}
ALIASES = {  # dup_code -> (canonical_text, [candidate codes])
    "AJT": ("AJI", ["AJI"]), "AMAN": ("AMH / ANLG", ["AMH", "ANLG"]), "AMNA": ("AMH / ANLG", ["AMH", "ANLG"]),
    "BDWH": ("BNDW", ["BNDW"]), "BHDY": ("BDHY", ["BDHY"]), "BKFO": ("BKSC", ["BKSC"]),
    "BSBA": ("BSB", ["BSB"]), "CAL": ("HWH", ["HWH"]), "CHTX": ("CHTS", ["CHTS"]),
    "CLAT": ("LTT", ["LTT"]), "DHZM": ("DHMZ", ["DHMZ"]), "DRJ": ("DR", ["DR"]),
    "EGW": ("MGW", ["MGW"]), "ERSS": ("ERS", ["ERS"]), "FBGA": ("FBG", ["FBG"]),
    "GADG": ("GADJ", ["GADJ"]), "HHZ": ("RKB", ["RKB"]), "HNZM": ("NZM", ["NZM"]),
    "HSC": ("HAS", ["HAS"]), "IND": ("INDB", ["INDB"]), "KDCR": ("SVM", ["SVM"]),
    "KSVL": ("CSM", ["CSM"]), "KTCY": ("KOTA", ["KOTA"]), "MHE": ("MAHE", ["MAHE"]),
    "MLDA": ("MLDT", ["MLDT"]), "MTUJ": ("MTJ", ["MTJ"]), "NBUJ": ("BHUJ", ["BHUJ"]),
    "NBVJ": ("BHUJ", ["BHUJ"]), "NYNA": ("NYN", ["NYN"]), "OSHI": ("RMAR", ["RMAR"]),
    "PCMN": ("CD", ["CD"]), "PXX": ("PR", ["PR"]), "REW": ("REWA", ["REWA"]),
    "ROHE": ("ROHA", ["ROHA"]), "RSY": ("RSD", ["RSD"]), "SUNC": ("SUNR", ["SUNR"]),
    "SUNN": ("SUNR", ["SUNR"]), "SURM": ("SUR", ["SUR"]), "TPGY": ("TPJ", ["TPJ"]),
    "UHM": ("MCTM / UHP", ["MCTM", "UHP"]), "ULR": ("BNXR / UDA", ["BNXR", "UDA"]),
    "VJBA": ("BJBA", ["BJBA"]), "VZT": ("VSKP", ["VSKP"]), "WAT": ("VSKP", ["VSKP"]),
    "WD": ("WADI", ["WADI"]),
}
STATION_MODELED = {"code", "name", "station_type", "operational_category", "zone", "division",
                   "district", "state", "coordinates", "coordinates_source", "zone_source",
                   "division_source", "state_source", "platforms"}
TRAIN_MODELED = {"train_number", "train_name", "origin", "destination", "total_stations",
                 "route", "classes", "run_days", "zone_code", "return_train", "train_status"}
TIME_RE = re.compile(r"^(\d{2}):(\d{2})\s*\(Day (\d+)\)$")

def parse_time(s):
    """'HH:MM (Day N)' -> (text, day, abs) ; '-' -> (None,None,None). Round-trip asserted by caller."""
    if not s or s == "-": return None, None, None
    m = TIME_RE.match(str(s).strip())
    assert m, f"unparseable time {s!r}"
    hh, mm, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
    return f"{hh:02d}:{mm:02d}", day, (day - 1) * 1440 + hh * 60 + mm

def main():
    for suffix in ("", "-wal", "-shm"):
        p = pathlib.Path(str(DB_PATH) + suffix)
        if p.exists(): p.unlink()
    master = json.load(open(DATA / "processed" / "Stations" / "stations_master.json", encoding="utf-8"))
    cl = master["code_lookup"]
    enrichment = json.load(open(DATA / "reference" / "station_enrichment.json", encoding="utf-8"))
    route_files = {}
    for fp in sorted((DATA / "processed" / "Routes").glob("*.json")):
        route_files[fp.stem] = json.load(open(fp, encoding="utf-8"))

    # ---- stubs for route-only codes ----
    first_seen_name = {}
    for dd in route_files.values():
        for e in dd.values():
            for r in e.get("route") or []:
                first_seen_name.setdefault(r.get("station_code"), r.get("station_name"))
    stub_codes = sorted(c for c in first_seen_name if c not in cl)

    con = sqlite3.connect(DB_PATH)
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA journal_mode=WAL")
    try:
        con.executescript(SCHEMA.read_text(encoding="utf-8"))
    except sqlite3.OperationalError as ex:
        print(f"trigram FTS unavailable ({ex}); falling back to unicode61", file=sys.stderr)
        schema = SCHEMA.read_text(encoding="utf-8").replace("tokenize='trigram'", "tokenize='unicode61'")
        con.executescript(schema)

    integrity = []
    # ---- stations ----
    station_rows = []
    for code, v in cl.items():
        coords = v.get("coordinates") or {}
        extra = {k: val for k, val in v.items() if k not in STATION_MODELED}
        station_rows.append((code, v.get("name"), v.get("station_type"), v.get("operational_category"),
                             v.get("zone"), v.get("division"), v.get("district"), v.get("state"),
                             coords.get("lat"), coords.get("lon"), v.get("platforms"),
                             v.get("coordinates_source"), v.get("zone_source"), v.get("division_source"),
                             v.get("state_source"), "master", json.dumps(extra, ensure_ascii=False) if extra else None))
    for code in stub_codes:
        station_rows.append((code, first_seen_name.get(code), "invalid", "invalid_unmatched",
                             None, None, None, None, None, None, None, None, None, None, None,
                             "route-stub", None))
        integrity.append(("route_stub", code, f"referenced by routes, absent from stations_master; name={first_seen_name.get(code)}"))
    con.executemany("INSERT INTO stations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", station_rows)

    # ---- station_names from enrichment ----
    name_rows = []
    enr_orphans = 0
    for code, v in enrichment.items():
        if code not in cl: enr_orphans += 1; continue
        for lang, nm in ((v or {}).get("names") or {}).items():
            name_rows.append((code, lang, nm))
    con.executemany("INSERT INTO station_names VALUES (?,?,?)", name_rows)

    # ---- aliases ----
    alias_rows = []
    for dup, (text, candidates) in ALIASES.items():
        canon = candidates[0] if len(candidates) == 1 and candidates[0] in cl else None
        alias_rows.append((dup, canon, text, "canonical duplicate (user-filled list)"))
    con.executemany("INSERT INTO station_aliases VALUES (?,?,?,?)", alias_rows)

    # ---- trains (pass 1: return_train NULL) ----
    train_rows, class_rows, day_rows, stop_rows = [], [], [], []
    dangling = []
    origin_name_mismatch = 0
    for stem, dd in route_files.items():
        category = FILE2CAT[stem]
        for num, e in dd.items():
            route = e.get("route") or []
            codes = [r.get("station_code") for r in route]
            if route and e.get("origin") and e["origin"] != route[0].get("station_name"):
                origin_name_mismatch += 1
            ret_raw = e.get("return_train") or None
            extra = {k: val for k, val in e.items() if k not in TRAIN_MODELED}
            train_rows.append((num, e.get("train_name"), category,
                               codes[0] if codes else None, codes[-1] if codes else None,
                               e.get("origin"), e.get("destination"),
                               e.get("zone_code"), None, ret_raw, e.get("train_status"),
                               json.dumps(extra, ensure_ascii=False) if extra else None))
            for ci, c in enumerate(e.get("classes") or []):
                class_rows.append((num, c, ci))
            for d in e.get("run_days") or []:
                if d in WEEKDAY: day_rows.append((num, WEEKDAY[d]))
            for seq, r in enumerate(route, 1):
                arr_t, arr_d, arr_abs = parse_time(r.get("arrival"))
                dep_t, dep_d, dep_abs = parse_time(r.get("departure"))
                # round-trip assert
                assert (f"{arr_t} (Day {arr_d})" if arr_t else "-") == (r.get("arrival") or "-"), (num, r)
                assert (f"{dep_t} (Day {dep_d})" if dep_t else "-") == (r.get("departure") or "-"), (num, r)
                stop_rows.append((num, seq, r.get("station_code"), arr_t, dep_t, arr_d, dep_d,
                                  arr_abs, dep_abs, r.get("distance_km"), r.get("station_name")))
    con.executemany("INSERT INTO trains VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", train_rows)
    train_set = {r[0] for r in train_rows}
    for row in train_rows:
        ret_raw = row[9]
        if ret_raw:
            if ret_raw in train_set:
                con.execute("UPDATE trains SET return_train=? WHERE train_number=?", (ret_raw, row[0]))
            else:
                dangling.append((row[0], ret_raw))
                integrity.append(("dangling_return", row[0], f"return_train_raw={ret_raw} absent from trains"))
    con.executemany("INSERT INTO train_classes VALUES (?,?,?)", class_rows)
    con.executemany("INSERT INTO train_run_days VALUES (?,?)", day_rows)
    con.executemany("INSERT INTO route_stops VALUES (?,?,?,?,?,?,?,?,?,?,?)", stop_rows)
    con.executemany("INSERT INTO integrity_log (kind, subject, detail) VALUES (?,?,?)", integrity)

    # ---- FTS rebuild + meta ----
    con.execute("INSERT INTO stations_fts(stations_fts) VALUES('rebuild')")
    con.execute("INSERT INTO trains_fts(trains_fts) VALUES('rebuild')")
    built_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
    con.executemany("INSERT INTO meta VALUES (?,?)", [
        ("schema_version", "1.3"), ("built_at", built_at),
        ("source_stations_master_count", str(len(cl))),
        ("source_trains_total", str(len(train_rows))),
        ("source_route_rows", str(len(stop_rows))),
        ("stub_stations", str(len(stub_codes))),
        ("dangling_returns", str(len(dangling))),
    ])
    con.commit()

    # ---- verification ----
    fk = con.execute("PRAGMA foreign_key_check").fetchall()
    assert not fk, f"FK violations: {fk[:5]}"
    counts = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
              for t in ["stations", "station_names", "station_aliases", "trains", "train_classes", "train_run_days", "route_stops"]}
    assert counts["stations"] == len(cl) + len(stub_codes), counts
    assert counts["trains"] == len(train_rows), counts
    assert counts["route_stops"] == len(stop_rows), counts
    # round-trip spot check: reconstruct 11069 from DB vs source JSON
    src = route_files["Jan_Shatabdi"]["11069"]
    row = con.execute("SELECT train_name, category, origin_code, destination_code, return_train FROM trains WHERE train_number='11069'").fetchone()
    stops = con.execute("SELECT station_code, arr_time, arr_day, dep_time, dep_day, distance_km FROM route_stops WHERE train_number='11069' ORDER BY seq").fetchall()
    assert row[0] == src["train_name"] and row[2] == src["route"][0]["station_code"] and row[3] == src["route"][-1]["station_code"]
    assert len(stops) == len(src["route"])
    con.close()
    print(f"built {DB_PATH} ({DB_PATH.stat().st_size/1e6:.1f} MB)")
    print(f"counts: {counts}")
    print(f"stubs={len(stub_codes)} dangling_returns={len(dangling)} enrichment_orphans={enr_orphans} origin_name_mismatches={origin_name_mismatch}")
    print(f"FK check clean; 11069 round-trip OK ({row})")
    # Ledger: this rebuild replaced the DB file, so restore historical
    # audit_ledger rows from the file ledger, then record this rebuild.
    try:
        restored = sync_file_to_db()
    except Exception as exc:
        restored = {"error": str(exc)}
        print(f"audit_log sync after rebuild failed: {exc}", file=sys.stderr)
    record_operation(
        kind="updation",
        title="build_database: railways.db rebuilt from JSON masters",
        summary=f"Rebuilt railways.db from JSON masters: {counts}; "
                f"ledger rows restored from file ledger: {restored}.",
        artifacts=["data/railways.db"],
        details={"counts": counts, "stubs": len(stub_codes),
                 "dangling_returns": len(dangling), "ledger_restored": restored},
    )
    print("DONE")

if __name__ == "__main__":
    main()
