"""Validate km adapter methods for RailGrid promotion (step 4, read-only).

Methods compared on overlapping trains (master route_stops = ground truth):
  M1  section lengths (median delta from full-route category files only)
  M2  section lengths (p10 delta from ALL files - direct adjacencies dominate)
  each in raw and total-anchored (rescaled to RailGrid total_distance_km) variants,
  unknown sections fall back to haversine segment x train scale factor.
Baseline: scaled haversine (previous validation).
Report: reports/railgrid_km_adapter_v2_validation_2027-01-02.txt
"""
import collections, gzip, json, math, pathlib, sqlite3, statistics

ROOT = pathlib.Path(__file__).resolve().parents[1]
con = sqlite3.connect(f"file:{ROOT}/data/railways.db?mode=ro", uri=True)
con.row_factory = sqlite3.Row

def hav(a, b):
    la1, lo1, la2, lo2 = map(math.radians, [a[0], a[1], b[0], b[1]])
    return 2 * 6371 * math.asin(math.sqrt(math.sin((la2-la1)/2)**2 + math.cos(la1)*math.cos(la2)*math.sin((lo2-lo1)/2)**2))

coords = {r[0]: (r[1], r[2]) for r in con.execute("SELECT code, lat, lon FROM stations WHERE lat IS NOT NULL")}
rg_total = {r[0]: r[1] for r in con.execute("SELECT train_number, total_distance_km FROM railgrid_trains")}
master_trains = {r[0] for r in con.execute("SELECT train_number FROM trains")}

FULL_CATS = ("Express/Mail", "Superfast", "Rajdhani", "Duronto", "Garib Rath", "Humsafar", "Amrit Bharat")
rows = con.execute(
    "SELECT t.category AS cat, a.station_code AS x, b.station_code AS y, (b.distance_km - a.distance_km) AS delta "
    "FROM route_stops a JOIN route_stops b ON b.train_number=a.train_number AND b.seq=a.seq+1 "
    "JOIN trains t ON t.train_number=a.train_number "
    "WHERE b.station_code IS NOT NULL").fetchall()
pairs_all = collections.defaultdict(list)
pairs_full = collections.defaultdict(list)
skipped_delta = 0
for cat, x, y, delta in rows:
    if delta is None or delta <= 0 or delta > 200:
        skipped_delta += 1
        continue
    key = (x, y) if x < y else (y, x)
    pairs_all[key].append(delta)
    if cat in FULL_CATS:
        pairs_full[key].append(delta)

def pct(vals, q):
    s = sorted(vals)
    return s[min(len(s) - 1, max(0, int(len(s) * q)))]

sec_m1 = {k: statistics.median(v) for k, v in pairs_full.items()}
sec_m2 = {k: pct(v, 0.10) for k, v in pairs_all.items()}
print(f"section pairs: full-route median table={len(sec_m1)} | all-files p10 table={len(sec_m2)} | skipped deltas={skipped_delta}")

rg = json.load(gzip.open(ROOT / "data" / "railgrid-india" / "routes.json.gz", "rt", encoding="utf-8"))
common = sorted(set(rg) & master_trains)

def adapter_km(stops, sections, anchor):
    """Cumulative km per stop. Returns (cum list, covered_fraction_of_segments)."""
    pts = [coords.get(s.get("code")) for s in stops]
    if any(p is None for p in pts): return None, 0.0
    havsegs = [hav(a, b) for a, b in zip(pts, pts[1:])]
    hav_total = sum(havsegs)
    tgt = None
    cum = [0.0]
    covered = 0
    for i, s in enumerate(stops[:-1]):
        a, b = s.get("code"), stops[i + 1].get("code")
        key = (a, b) if a < b else (b, a)
        L = sections.get(key)
        if L is None:
            L = havsegs[i]
        else:
            covered += 1
        cum.append(cum[-1] + L)
    frac = covered / max(1, len(stops) - 1)
    return cum, frac

def anchored(cum, tgt):
    if not tgt or not cum or cum[-1] <= 0: return cum
    f = tgt / cum[-1]
    return [c * f for c in cum]

methods = ["hav_scaled", "m1_raw", "m1_anchored", "m2_raw", "m2_anchored"]
errs = {m: [] for m in methods}
slab_mm = {m: 0 for m in methods}
matched = 0
worst = {m: [] for m in methods}
coverage = {"m1": [], "m2": []}

for num in common:
    stops = rg[num]
    mrows = con.execute(
        "SELECT seq, station_code, arr_abs, dep_abs, distance_km FROM route_stops WHERE train_number=? ORDER BY seq", (num,)).fetchall()
    if not mrows: continue
    halts = {}
    for seq, code, aa, da, km in mrows:
        if seq == 1 or seq == len(mrows) or (aa is not None and da is not None and da > aa):
            halts.setdefault(code, []).append(km)
    pts = [coords.get(s.get("code")) for s in stops]
    if any(p is None for p in pts): continue
    hav_cum = [0.0]
    for a, b in zip(pts, pts[1:]): hav_cum.append(hav_cum[-1] + hav(a, b))
    tgt = rg_total.get(num) or 0
    scale = (tgt / hav_cum[-1]) if hav_cum[-1] > 0 and tgt else 1.0
    cums = {
        "hav_scaled": [c * scale for c in hav_cum],
    }
    m1, f1 = adapter_km(stops, sec_m1, tgt)
    m2, f2 = adapter_km(stops, sec_m2, tgt)
    if m1 is None or m2 is None: continue
    coverage["m1"].append(f1); coverage["m2"].append(f2)
    cums["m1_raw"] = m1; cums["m1_anchored"] = anchored(m1, tgt)
    cums["m2_raw"] = m2; cums["m2_anchored"] = anchored(m2, tgt)
    used = collections.defaultdict(int)
    for s, idx in zip(stops, range(len(stops))):
        code = s.get("code")
        oi = used[code]; used[code] += 1
        lst = halts.get(code)
        if not lst or oi >= len(lst): continue
        mkm = lst[oi]
        if mkm is None: continue
        matched += 1
        def bucket(x): return int(x // 50) if x >= 500 else int(x // 100) if x >= 100 else int(x // 10)
        for m in methods:
            e = cums[m][idx] - mkm
            errs[m].append(e)
            if bucket(cums[m][idx]) != bucket(mkm): slab_mm[m] += 1
            if abs(e) > 30 and len(worst[m]) < 50: worst[m].append((round(abs(e), 1), num, code, round(cums[m][idx], 1), mkm))

lines = [f"common trains={len(common)} matched stops={matched}"]
for m in methods:
    ae = sorted(abs(e) for e in errs[m])
    if not ae: continue
    line = (f"{m:14} median_abs={statistics.median(ae):.1f}km " +
            " ".join(f"<={t}km:{sum(1 for x in ae if x<=t)/len(ae)*100:.1f}%" for t in (1, 5, 10, 25)) +
            f" slab_mm={slab_mm[m]/matched*100:.1f}% max={ae[-1]:.0f}km")
    lines.append(line)
    print(line)
lines.append(f"segment coverage: m1 mean={statistics.mean(coverage['m1'])*100:.1f}% fully-covered trains={sum(1 for x in coverage['m1'] if x==1.0)} | m2 mean={statistics.mean(coverage['m2'])*100:.1f}% fully={sum(1 for x in coverage['m2'] if x==1.0)}")
print(lines[-1])
lines.append("worst m1_anchored: " + str(sorted(worst["m1_anchored"], reverse=True)[:8]))
print(lines[-1])
rp = ROOT / "reports" / "railgrid_km_adapter_v2_validation_2027-01-02.txt"
rp.write_text("\n".join(lines) + "\n", encoding="utf-8")
print("report:", rp)
