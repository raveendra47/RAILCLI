"""Stage a scraper batch into ingest staging tables + validation report (Phase 2a).

Usage:
  python scripts/stage_batch.py --source <Routes-dir|Routes-file.json> [--label NAME]

Writes ONLY to ingest_batches/stg_* tables (+ report file). Live tables untouched.
Exit codes: 0 = staged (warnings allowed), 2 = rejected (hard failures).
Hard failures: unparseable times, missing/empty station codes or routes, duplicate
train numbers within batch, unknown category file. Sanity flags (km/time order,
diffs vs live) are warnings in the report, not rejections.
"""
import argparse, collections, datetime, json, pathlib, re, sqlite3, sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
DB_PATH = DATA / "railways.db"
FILE2CAT = {"Amrit_Bharat": "Amrit Bharat", "Duronto": "Duronto", "Express_Mail": "Express/Mail",
            "Garib_Rath": "Garib Rath", "Humsafar": "Humsafar", "Jan_Shatabdi": "Jan Shatabdi",
            "Namo_Bharat": "Namo Bharat RRTS", "Passenger_Local": "Passenger/Local",
            "Rajdhani": "Rajdhani", "Shatabdi": "Shatabdi", "Superfast": "Superfast",
            "Suvidha": "Suvidha", "Vande_Bharat": "Vande Bharat"}
WEEKDAY = {"Mon": 0, "Tue": 1, "Wed": 2, "Thu": 3, "Fri": 4, "Sat": 5, "Sun": 6}
TIME_RE = re.compile(r"^(\d{2}):(\d{2})\s*\(Day (\d+)\)$")
TRAIN_MODELED = {"train_number", "train_name", "origin", "destination", "total_stations",
                 "route", "classes", "run_days", "zone_code", "return_train", "train_status"}


def parse_time(s):
    if not s or s == "-": return None, None, None
    m = TIME_RE.match(str(s).strip())
    if not m: raise ValueError(f"unparseable time {s!r}")
    hh, mm, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
    return f"{hh:02d}:{mm:02d}", day, (day - 1) * 1440 + hh * 60 + mm


def collect_sources(source: pathlib.Path):
    """Return list of (category, path)."""
    if source.is_dir():
        files = sorted(p for p in source.glob("*.json") if ".bak" not in p.name)
        out = []
        for p in files:
            if p.stem not in FILE2CAT:
                raise SystemExit(f"hard fail: unknown category file {p.name}")
            out.append((FILE2CAT[p.stem], p))
        return out
    if source.is_file():
        if source.stem not in FILE2CAT:
            raise SystemExit(f"hard fail: {source.name} is not a Routes category file")
        return [(FILE2CAT[source.stem], source)]
    raise SystemExit(f"source not found: {source}")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--source", required=True, help="Routes dir or single category JSON")
    ap.add_argument("--label", default=None)
    ap.add_argument("--db", default=str(DB_PATH))
    args = ap.parse_args()

    src_path = pathlib.Path(args.source)
    if not src_path.is_absolute():
        src_path = (ROOT / src_path) if (ROOT / src_path).exists() else src_path.resolve()
    sources = collect_sources(src_path)
    label = args.label or src_path.name

    con = sqlite3.connect(args.db)
    con.execute("PRAGMA foreign_keys=ON")
    con.row_factory = sqlite3.Row
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    cur = con.execute("INSERT INTO ingest_batches (source, started_at, status) VALUES (?,?, 'staging')",
                      (label, now))
    batch_id = cur.lastrowid
    con.commit()

    hard = []
    warnings = collections.Counter()
    stg_trains, stg_classes, stg_days, stg_stops = [], [], [], []
    seen_trains = set()
    new_station_codes = set()
    station_codes = {r[0] for r in con.execute("SELECT code FROM stations")}
    try:
        for category, fp in sources:
            data = json.load(open(fp, encoding="utf-8"))
            for num, e in data.items():
                if num in seen_trains:
                    hard.append(f"duplicate train_number in batch: {num}")
                    continue
                seen_trains.add(num)
                route = e.get("route") or []
                if not route:
                    hard.append(f"{num}: empty route")
                    continue
                codes = [r.get("station_code") for r in route]
                if any(not c for c in codes):
                    hard.append(f"{num}: blank station_code in route")
                    continue
                for c in codes:
                    if c not in station_codes: new_station_codes.add(c)
                # km / time monotonicity (warnings)
                km_bad = any(isinstance(route[i-1].get("distance_km"), (int, float)) and
                             isinstance(route[i].get("distance_km"), (int, float)) and
                             route[i]["distance_km"] < route[i-1]["distance_km"]
                             for i in range(1, len(route)))
                if km_bad: warnings["km_decreasing_trains"] += 1
                parsed = []
                for r in route:
                    at, ad, aa = parse_time(r.get("arrival"))
                    dt, dd_, da = parse_time(r.get("departure"))
                    assert (f"{at} (Day {ad})" if at else "-") == (r.get("arrival") or "-")
                    assert (f"{dt} (Day {dd_})" if dt else "-") == (r.get("departure") or "-")
                    parsed.append((at, ad, aa, dt, dd_, da))
                time_bad = any(parsed[i-1][5] is not None and parsed[i][2] is not None and parsed[i][2] < parsed[i-1][5]
                               for i in range(1, len(parsed)))
                if time_bad: warnings["time_order_violation_trains"] += 1
                extra = {k: v for k, v in e.items() if k not in TRAIN_MODELED}
                stg_trains.append((batch_id, num, e.get("train_name"), category,
                                   codes[0], codes[-1], e.get("origin"), e.get("destination"),
                                   e.get("zone_code"), e.get("return_train") or None,
                                   e.get("train_status"),
                                   json.dumps(extra, ensure_ascii=False) if extra else None))
                for ci, c in enumerate(e.get("classes") or []):
                    stg_classes.append((batch_id, num, c, ci))
                for d in e.get("run_days") or []:
                    if d not in WEEKDAY: hard.append(f"{num}: unknown run_day {d!r}")
                    else: stg_days.append((batch_id, num, WEEKDAY[d]))
                for seq, (r, (at, ad, aa, dt, dd_, da)) in enumerate(zip(route, parsed), 1):
                    stg_stops.append((batch_id, num, seq, r.get("station_code"), r.get("station_name"),
                                      at, dt, ad, dd_, aa, da, r.get("distance_km")))
    except (ValueError, AssertionError) as ex:
        hard.append(f"parse failure: {ex}")
    except json.JSONDecodeError as ex:
        hard.append(f"JSON decode failure: {ex}")

    # ---- sanity diff vs live (only if no hard failures) ----
    added, removed, changed, change_examples = [], [], [], []
    if not hard:
        staged = {r[1]: r for r in stg_trains}
        scope_cats = {c for c, _ in sources}
        live_rows = con.execute(
            "SELECT train_number, train_name, category, origin_code, destination_code, origin_name, "
            "destination_name, zone_code, train_status, return_train, return_train_raw FROM trains "
            "WHERE category IN (%s)" % ",".join("?" * len(scope_cats)), tuple(scope_cats)).fetchall()
        live = {r["train_number"]: r for r in live_rows}
        added = sorted(set(staged) - set(live))
        removed = sorted(set(live) - set(staged))
        # stops/classes/days maps from staging
        stg_stops_map = collections.defaultdict(list)
        for r in stg_stops: stg_stops_map[r[1]].append(r)
        stg_cls_map = collections.defaultdict(list)
        for b, n, c, s in sorted(stg_classes, key=lambda x: x[3]): stg_cls_map[n].append(c)
        stg_day_map = collections.defaultdict(set)
        for b, n, w in stg_days: stg_day_map[n].add(w)
        for num in sorted(set(staged) & set(live)):
            s, lv = staged[num], live[num]
            diffs = []
            if s[2] != lv["train_name"]: diffs.append("train_name")
            if s[6] != lv["origin_name"]: diffs.append("origin_name")
            if s[7] != lv["destination_name"]: diffs.append("destination_name")
            if s[8] != lv["zone_code"]: diffs.append("zone_code")
            if s[10] != lv["train_status"]: diffs.append("train_status")
            if (s[9] or None) != (lv["return_train"] or lv["return_train_raw"]): diffs.append("return_train")
            live_cls = [r[0] for r in con.execute(
                "SELECT class_code FROM train_classes WHERE train_number=? ORDER BY seq", (num,))]
            if stg_cls_map.get(num, []) != live_cls: diffs.append("classes")
            live_days = {r[0] for r in con.execute(
                "SELECT weekday FROM train_run_days WHERE train_number=?", (num,))}
            if stg_day_map.get(num, set()) != live_days: diffs.append("run_days")
            live_stops = con.execute(
                "SELECT station_code, station_name, arr_time, dep_time, arr_day, dep_day, distance_km "
                "FROM route_stops WHERE train_number=? ORDER BY seq", (num,)).fetchall()
            ss = [(r[3], r[4], r[5], r[6], r[7], r[8], r[11]) for r in stg_stops_map.get(num, [])]
            ls = [(r[0], r[1], r[2], r[3], r[4], r[5], r[6]) for r in live_stops]
            if ss != ls: diffs.append("route_stops")
            if diffs:
                changed.append(num)
                if len(change_examples) < 10: change_examples.append((num, diffs))
        if len(new_station_codes) > 20:
            warnings["new_station_codes_over_20"] += 1

    status = "rejected" if hard else "staged"
    # persist staging (or rollback on hard fail: keep batch row as audit, delete stg rows)
    if hard:
        con.execute("DELETE FROM stg_trains WHERE batch_id=?", (batch_id,))
        con.execute("DELETE FROM stg_train_classes WHERE batch_id=?", (batch_id,))
        con.execute("DELETE FROM stg_train_run_days WHERE batch_id=?", (batch_id,))
        con.execute("DELETE FROM stg_route_stops WHERE batch_id=?", (batch_id,))
    else:
        con.executemany("INSERT INTO stg_trains VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", stg_trains)
        con.executemany("INSERT INTO stg_train_classes VALUES (?,?,?,?)", stg_classes)
        con.executemany("INSERT INTO stg_train_run_days VALUES (?,?,?)", stg_days)
        con.executemany("INSERT INTO stg_route_stops VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", stg_stops)
    finished = datetime.datetime.now(datetime.timezone.utc).isoformat()
    con.execute("UPDATE ingest_batches SET status=?, finished_at=?, note=? WHERE id=?",
                (status, finished, f"trains={len(stg_trains)} stops={len(stg_stops)} hard={len(hard)}", batch_id))
    con.commit()

    report = [f"STAGE BATCH #{batch_id} - {label}", f"source: {src_path}", f"status: {status}",
              f"trains staged: {len(stg_trains)}  stops staged: {len(stg_stops)}",
              f"new station codes vs stations table: {len(new_station_codes)} {sorted(new_station_codes)[:20]}",
              f"warnings: {dict(warnings)}",
              f"vs live (scoped categories {sorted(c for c,_ in sources)}): added={len(added)} removed={len(removed)} changed={len(changed)}",
              f"change examples: {change_examples}"]
    if hard:
        report.append(f"HARD FAILURES ({len(hard)}):")
        report += [f"  {h}" for h in hard[:25]]
    text = "\n".join(report) + "\n"
    rp = ROOT / "reports" / f"stage_batch_{batch_id}.txt"
    rp.write_text(text, encoding="utf-8")
    print(text)
    print(f"report: {rp}")
    con.close()
    sys.exit(2 if hard else 0)


if __name__ == "__main__":
    main()
