"""Promote RailGrid-only ACTIVE trains into live DB via staging pipeline (Phase 2d-iv).

Scope --scope suburban (default): railgrid service_type=LOCAL_SUBURBAN, archived=0,
not in master, deduped by (origin,dest,dep,arr) within candidates and vs master.
Adapter: M1 section-median km (full-route categories) + haversine fallback,
anchored to railgrid total_distance_km. Merged full Passenger_Local file is
staged via stage_batch.py then applied via apply_batch.py (backup+transaction+exports).
"""
import argparse, collections, csv, gzip, json, math, pathlib, re, sqlite3, statistics, subprocess, sys, time

ROOT = pathlib.Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "data" / "railways.db"
FULL_CATS = ("Express/Mail", "Superfast", "Rajdhani", "Duronto", "Garib Rath", "Humsafar", "Amrit Bharat")
DAY_ABBR = {"Monday": "Mon", "Tuesday": "Tue", "Wednesday": "Wed", "Thursday": "Thu",
            "Friday": "Fri", "Saturday": "Sat", "Sunday": "Sun"}


def hav(a, b):
    la1, lo1, la2, lo2 = map(math.radians, [a[0], a[1], b[0], b[1]])
    return 2 * 6371 * math.asin(math.sqrt(math.sin((la2-la1)/2)**2 + math.cos(la1)*math.cos(la2)*math.sin((lo2-lo1)/2)**2))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--scope", choices=["suburban", "all-active"], default="suburban")
    ap.add_argument("--dry-run", action="store_true", help="stage + preview only, do not apply")
    args = ap.parse_args()

    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    # --- section lengths (M1) ---
    pairs = collections.defaultdict(list)
    for cat, x, y, delta in con.execute(
            "SELECT t.category, a.station_code, b.station_code, (b.distance_km - a.distance_km) "
            "FROM route_stops a JOIN route_stops b ON b.train_number=a.train_number AND b.seq=a.seq+1 "
            "JOIN trains t ON t.train_number=a.train_number"):
        if delta is None or delta <= 0 or delta > 200 or cat not in FULL_CATS:
            continue
        pairs[(x, y) if x < y else (y, x)].append(delta)
    sections = {k: statistics.median(v) for k, v in pairs.items()}
    coords = {r[0]: (r[1], r[2]) for r in con.execute("SELECT code, lat, lon FROM stations WHERE lat IS NOT NULL")}
    for r in csv.DictReader(open(ROOT / "data" / "railgrid-india" / "stations" / "stations.csv", encoding="utf-8-sig")):
        c = r["station_code"]
        if c not in coords and r["latitude"].strip():
            try: coords[c] = (float(r["latitude"]), float(r["longitude"]))
            except Exception: pass

    # --- master signatures for dedupe ---
    master_sig = set()
    for num, oc, dc in con.execute("SELECT train_number, origin_code, destination_code FROM trains"):
        first = con.execute("SELECT dep_time FROM route_stops WHERE train_number=? AND seq=1", (num,)).fetchone()
        last = con.execute("SELECT arr_time, MAX(seq) FROM route_stops WHERE train_number=?", (num,)).fetchone()
        master_sig.add((oc, dc, first[0] if first else None, last[0] if last else None))
    master_nums = {r[0] for r in con.execute("SELECT train_number FROM trains")}

    # --- candidates ---
    q = ("SELECT * FROM railgrid_trains WHERE archived=0"
         + (" AND service_type='LOCAL_SUBURBAN'" if args.scope == "suburban" else ""))
    cand_rows = con.execute(q).fetchall()
    def category_for(t):
        name = (t["train_name"] or "").upper(); typ = (t["train_type"] or "")
        if "VANDE BHARAT" in typ.upper() or "VANDE BHARAT" in name: return "Vande Bharat"
        if "AMRIT BHARAT" in typ.upper() or "AMRIT BHARAT" in name: return "Amrit Bharat"
        if "RAJDHANI" in name: return "Rajdhani"
        if "DURONTO" in name: return "Duronto"
        if "JAN SHATABDI" in name or "JANS HATABDI" in name: return "Jan Shatabdi"
        if "SHATABDI" in name: return "Shatabdi"
        if "HUMSAFAR" in name: return "Humsafar"
        if "GARIB RATH" in name: return "Garib Rath"
        if "SUVIDHA" in name: return "Suvidha"
        if typ == "Superfast": return "Superfast"
        if typ in ("Suburban", "MEMU", "DEMU", "Passenger") or t["service_type"] == "LOCAL_SUBURBAN":
            return "Passenger/Local"
        return "Express/Mail"

    candidates, seen_sig, dup_rg, dup_master, skipped_cargo = [], set(), 0, 0, 0
    cand_cat = {}
    for t in sorted(cand_rows, key=lambda r: r["train_number"]):
        num = t["train_number"]
        if num in master_nums: continue
        raw0 = json.loads(t["raw_json"]) if t["raw_json"] else {}
        nm = (t["train_name"] or "").upper(); sc = (raw0.get("source_classification") or "").upper()
        if "CARGO" in nm or "PARCEL" in nm or "CARGO" in sc or "PARCEL" in sc:
            skipped_cargo += 1; continue
        sig = (t["origin_code"], t["destination_code"], t["departure_time"], t["arrival_time"])
        if sig in master_sig: dup_master += 1; continue
        if sig in seen_sig: dup_rg += 1; continue
        seen_sig.add(sig); candidates.append(t); cand_cat[num] = category_for(t)
    print(f"scope={args.scope} railgrid-active={len(cand_rows)} candidates={len(candidates)} "
          f"dup_vs_master={dup_master} dup_within={dup_rg} skipped_cargo={skipped_cargo} "
          f"already_in_master={len(cand_rows)-len(candidates)-dup_rg-dup_master-skipped_cargo}")
    print("candidates by category:", dict(collections.Counter(cand_cat.values())))

    # --- build entries ---
    sys.path.insert(0, str(ROOT))
    from src.services.db import RailDB
    db = RailDB(str(DB_PATH))
    merged_by_cat = {}
    for cat in sorted(set(cand_cat.values())):
        merged_by_cat[cat] = db.load_timetable(cat)
    base_counts = {c: len(m) for c, m in merged_by_cat.items()}
    skipped_nocoords = 0
    for t in candidates:
        num = t["train_number"]
        stops = con.execute(
            "SELECT station_code, station_name, arr, dep, day, dep_day FROM railgrid_stops "
            "WHERE train_number=? ORDER BY seq", (num,)).fetchall()
        codes = [s[0] for s in stops]
        pts = [coords.get(c) for c in codes]
        if any(p is None for p in pts):
            skipped_nocoords += 1; continue
        havsegs = [hav(a, b) for a, b in zip(pts, pts[1:])]
        hav_total = sum(havsegs)
        tgt = t["total_distance_km"] or 0
        scale = (tgt / hav_total) if hav_total > 0 and tgt else 1.0
        cum = [0.0]
        for i in range(len(stops) - 1):
            a, b = codes[i], codes[i + 1]
            L = sections.get((a, b) if a < b else (b, a))
            if L is None: L = havsegs[i] * scale
            cum.append(cum[-1] + L)
        if tgt and cum[-1] > 0:
            f = tgt / cum[-1]; cum = [c * f for c in cum]
        kms = []
        run = 0
        for c in cum:
            run = max(run, int(round(c))); kms.append(run)
        route = []
        for s, km in zip(stops, kms):
            _, sname, arr, dep, day, dep_day = s
            route.append({
                "station_code": s[0], "station_name": sname,
                "arrival": f"{arr} (Day {day + 1})" if arr else "-",
                "departure": f"{dep} (Day {dep_day + 1})" if dep else "-",
                "halt": "-", "distance_km": km,
                "day": str((day + 1) if arr else (dep_day + 1)),
            })
        raw = json.loads(t["raw_json"]) if t["raw_json"] else {}
        if args.scope == "suburban":
            classes = ["2S", "UG"]
        else:
            classes = [("GS" if c == "GN" else c) for c in (raw.get("classes") or [])]
            if not classes:
                classes = ["2S", "UG"] if cand_cat[num] == "Passenger/Local" else ["SL", "GS"]
        days = [DAY_ABBR[d] for d in (raw.get("operating_days") or []) if d in DAY_ABBR]
        zone = None
        zr = con.execute("SELECT zone FROM stations WHERE code=?", (codes[0],)).fetchone()
        if zr and zr[0]: zone = zr[0]
        entry = {
            "train_number": num, "train_name": t["train_name"],
            "origin": route[0]["station_name"], "destination": route[-1]["station_name"],
            "total_stations": len(route), "route": route, "classes": classes,
        }
        if days: entry["run_days"] = days
        if zone: entry["zone_code"] = zone
        merged_by_cat[cand_cat[num]][num] = entry
    print(f"built new entries: {sum(len(m) - base_counts[c] for c, m in merged_by_cat.items())} "
          f"(skipped no-coords: {skipped_nocoords}); merged totals: " +
          str({c: len(m) for c, m in merged_by_cat.items()}))
    con.close()

    stamp = time.strftime("%Y%m%d-%H%M%S")
    out_dir = ROOT / "data" / "processed" / "Trains" / "Reports" / f"staging-railgrid-{args.scope}-{stamp}"
    out_dir.mkdir(parents=True, exist_ok=True)
    FILE2CAT = {"Amrit_Bharat": "Amrit Bharat", "Duronto": "Duronto", "Express_Mail": "Express/Mail",
                "Garib_Rath": "Garib Rath", "Humsafar": "Humsafar", "Jan_Shatabdi": "Jan Shatabdi",
                "Namo_Bharat": "Namo Bharat RRTS", "Passenger_Local": "Passenger/Local",
                "Rajdhani": "Rajdhani", "Shatabdi": "Shatabdi", "Superfast": "Superfast",
                "Suvidha": "Suvidha", "Vande_Bharat": "Vande Bharat"}
    CAT2FILE = {v: k for k, v in FILE2CAT.items()}
    for cat, merged in merged_by_cat.items():
        fp = out_dir / f"{CAT2FILE[cat]}.json"
        fp.write_text(json.dumps(merged, indent=2), encoding="utf-8")
        print(f"staging file: {fp}")
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "stage_batch.py"),
                           "--source", str(out_dir), "--label", f"railgrid-{args.scope}-{stamp}"])
    if proc.returncode != 0:
        print(f"stage_batch rejected (exit {proc.returncode}) - not applying"); return proc.returncode
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    batch_id = con.execute("SELECT MAX(id) FROM ingest_batches").fetchone()[0]
    con.close()
    print(f"staged batch #{batch_id}")
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "apply_batch.py"), "--batch", str(batch_id)])
    if proc.returncode != 0: return proc.returncode
    if args.dry_run:
        print("dry-run stop (promotion preview only)"); return 0
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "apply_batch.py"), "--batch", str(batch_id), "--apply"])
    report = ROOT / "reports" / f"railgrid_promotion_{args.scope}_{stamp}.txt"
    report.write_text(
        f"scope={args.scope} candidates={len(candidates)} dup_master={dup_master} dup_within={dup_rg} "
        f"skipped_nocoords={skipped_nocoords} batch={batch_id} stamp={stamp}\n", encoding="utf-8")
    print(f"promotion report: {report}")
    return proc.returncode


if __name__ == "__main__":
    sys.exit(main())
