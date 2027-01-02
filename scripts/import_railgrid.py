"""Import RailGrid snapshot (data/railgrid-india/) into railgrid_* tables + overlap audit.

Phase 2d steps 1-2: snapshot import (verbatim) + stop-level overlap audit vs master.
Idempotent: clears railgrid_trains/railgrid_stops and reimports.
Sources: trains.json.gz (18,160), routes.json.gz (339,472 stops).
Audit: for trains in both systems, compares halt sequences and arr/dep times
(railgrid day is 0-based -> +1). Report: reports/railgrid_overlap_audit_2027-01-02.txt
"""
import collections, datetime, gzip, json, pathlib, sqlite3, sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "data" / "railways.db"
RG_DIR = ROOT / "data" / "railgrid-india"

DDL = """
CREATE TABLE IF NOT EXISTS railgrid_trains (
  train_number TEXT PRIMARY KEY, train_name TEXT, train_type TEXT, service_type TEXT,
  train_status TEXT, origin_code TEXT, destination_code TEXT, zone_code TEXT,
  departure_time TEXT, arrival_time TEXT, total_distance_km INTEGER,
  archived INTEGER NOT NULL DEFAULT 0, raw_json TEXT);
CREATE INDEX IF NOT EXISTS idx_rg_trains_status ON railgrid_trains(train_status);
CREATE INDEX IF NOT EXISTS idx_rg_trains_od ON railgrid_trains(origin_code, destination_code);
CREATE TABLE IF NOT EXISTS railgrid_stops (
  train_number TEXT NOT NULL, seq INTEGER NOT NULL, corridor_seq INTEGER,
  station_code TEXT, station_name TEXT, arr TEXT, dep TEXT, day INTEGER, dep_day INTEGER,
  halt INTEGER, stop_type TEXT, day_status TEXT, PRIMARY KEY(train_number, seq));
CREATE INDEX IF NOT EXISTS idx_rg_stops_station ON railgrid_stops(station_code, train_number);
"""


def main():
    trains_path = RG_DIR / "trains.json.gz"
    routes_path = RG_DIR / "routes.json.gz"
    assert trains_path.exists() and routes_path.exists(), "railgrid-india downloads missing"
    trains = json.load(gzip.open(trains_path, "rt", encoding="utf-8"))
    routes = json.load(gzip.open(routes_path, "rt", encoding="utf-8"))
    con = sqlite3.connect(DB_PATH)
    con.execute("PRAGMA foreign_keys=ON")
    con.executescript(DDL)
    con.execute("BEGIN")
    con.execute("DELETE FROM railgrid_stops")
    con.execute("DELETE FROM railgrid_trains")
    trows = []
    for t in trains:
        trows.append((t["train_number"], t.get("train_name") or t.get("raw_train_name"), t.get("train_type"),
                      t.get("service_type"), t.get("train_status"), t.get("origin_code"),
                      t.get("destination_code"), t.get("zone_code"), t.get("departure_time"),
                      t.get("arrival_time"), t.get("total_distance_km"),
                      1 if t.get("train_status") == "HISTORICAL" else 0,
                      json.dumps(t, ensure_ascii=False)))
    con.executemany("INSERT INTO railgrid_trains VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", trows)
    srows = []
    for num, stops in routes.items():
        for s in stops:
            srows.append((num, s.get("seq"), s.get("corridor_seq"), s.get("code"), s.get("name"),
                          s.get("arr"), s.get("dep"), s.get("day"), s.get("dep_day"), s.get("halt"),
                          s.get("type"), s.get("day_status")))
    con.executemany("INSERT INTO railgrid_stops VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", srows)
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    con.executemany("INSERT INTO meta VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    [("railgrid_trains", str(len(trows))), ("railgrid_stops", str(len(srows))), ("railgrid_imported_at", now)])
    con.commit()
    print(f"imported railgrid_trains={len(trows)} railgrid_stops={len(srows)}")

    # ---- overlap audit ----
    master = {r[0] for r in con.execute("SELECT train_number FROM trains")}
    common = sorted(set(routes) & master)
    stats = collections.Counter()
    diff_minutes = []
    examples = []
    for num in common:
        rg = routes[num]
        mrows = con.execute(
            "SELECT seq, station_code, arr_time, dep_time, arr_day, dep_day, arr_abs, dep_abs "
            "FROM route_stops WHERE train_number=? ORDER BY seq", (num,)).fetchall()
        if not mrows:
            stats["no_master_stops"] += 1; continue
        halts = []
        for seq, code, at, dt, ad, dd, aa, da in mrows:
            is_end = seq == 1 or seq == len(mrows)
            if is_end or (aa is not None and da is not None and da > aa):
                halts.append((code, at, ad, dt, dd, aa, da))
        rg_codes = [s.get("code") for s in rg]
        m_codes = [h[0] for h in halts]
        if rg_codes == m_codes:
            stats["codes_exact"] += 1
            # time comparison on matched sequence
            tdiffs = []
            for s, h in zip(rg, halts):
                rg_arr = (s.get("arr"), (s.get("day") + 1) if s.get("day") is not None else None)
                rg_dep = (s.get("dep"), (s.get("dep_day") + 1) if s.get("dep_day") is not None else None)
                if (rg_arr[0] or None) != (h[1] or None) or rg_arr[1] != h[2] or (rg_dep[0] or None) != (h[3] or None) or rg_dep[1] != h[4]:
                    tdiffs.append(s.get("code"))
                # minute diffs where both present
                def to_min(t, d):
                    if not t or d is None: return None
                    hh, mm = t.split(":"); return (d - 1) * 1440 + int(hh) * 60 + int(mm)
                ra, ma = to_min(s.get("arr"), (s.get("day") + 1) if s.get("day") is not None else None), h[5]
                rd_, md = to_min(s.get("dep"), (s.get("dep_day") + 1) if s.get("dep_day") is not None else None), h[6]
                for a, b in ((ra, ma), (rd_, md)):
                    if a is not None and b is not None: diff_minutes.append(a - b)
            if tdiffs:
                stats["codes_exact_times_diff"] += 1
                if len(examples) < 8: examples.append((num, tdiffs[:4], len(m_codes)))
            else:
                stats["exact_codes_and_times"] += 1
        else:
            stats["codes_differ"] += 1
            common_codes = len(set(rg_codes) & set(m_codes))
            if len(examples) < 8: examples.append((num, f"rg={len(rg_codes)} master_halts={len(m_codes)} common={common_codes}"))
    total_common = len(common)
    if diff_minutes:
        import statistics
        med = statistics.median(diff_minutes)
        within5 = sum(1 for d in diff_minutes if abs(d) <= 5) / len(diff_minutes) * 100
    else:
        med, within5 = None, None
    report = [
        "RAILGRID OVERLAP AUDIT vs MASTER (2027-01-02)",
        f"common trains: {total_common}",
        f"codes_exact: {stats['codes_exact']}  exact_codes_and_times: {stats['exact_codes_and_times']}  codes_exact_times_diff: {stats['codes_exact_times_diff']}  codes_differ: {stats['codes_differ']}  no_master_stops: {stats['no_master_stops']}",
        f"time diffs (min, rg-master): n={len(diff_minutes)} median={med} within±5min={within5}%" if diff_minutes else "no comparable times",
        f"examples: {examples}",
    ]
    text = "\n".join(str(x) for x in report) + "\n"
    rp = ROOT / "reports" / "railgrid_overlap_audit_2027-01-02.txt"
    rp.parent.mkdir(exist_ok=True)
    rp.write_text(text, encoding="utf-8")
    print(text)
    print(f"report: {rp}")
    con.close()


if __name__ == "__main__":
    main()
