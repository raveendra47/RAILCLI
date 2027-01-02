"""Tier-2 renumbers: resolve via OD+dep+arr exact match / pair completion / name match,
apply via staging pipeline. Occupants, duplicates and unresolved cases are reported, not applied.
"""
import collections, fitz, json, pathlib, re, sqlite3, subprocess, sys, time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.services.db import RailDB  # noqa: E402

IRI = pathlib.Path(r"D:\Downloads\Documents\IndianRailInfo")
DB_PATH = ROOT / "data" / "railways.db"
FILE2CAT = {"Amrit_Bharat": "Amrit Bharat", "Duronto": "Duronto", "Express_Mail": "Express/Mail",
            "Garib_Rath": "Garib Rath", "Humsafar": "Humsafar", "Jan_Shatabdi": "Jan Shatabdi",
            "Namo_Bharat": "Namo Bharat RRTS", "Passenger_Local": "Passenger/Local",
            "Rajdhani": "Rajdhani", "Shatabdi": "Shatabdi", "Superfast": "Superfast",
            "Suvidha": "Suvidha", "Vande_Bharat": "Vande Bharat"}
CAT2FILE = {v: k for k, v in FILE2CAT.items()}
PAIR_COMPLETIONS = {"22152": "11438", "20624": "16124", "20676": "16275", "22618": "16628", "12501": "15679"}


def parse_numberchanged():
    d = fitz.open(IRI / "IRI-numberchanged.pdf")
    lines = "\n".join(p.get_text() for p in d).splitlines()
    d.close()
    starts = [i for i, l in enumerate(lines) if re.fullmatch(r"\d{5}", l.strip())]
    bounds = starts + [len(lines)]
    out = {}
    for si, i in enumerate(starts):
        num = lines[i].strip(); w = lines[i:bounds[si + 1]]
        text = "\n".join(w)
        e = {"window": " | ".join(x.strip() for x in w[:8])}
        tm = re.search(r"([A-Z]{1,6})\s+(\d{2}:\d{2})\s+([A-Z]{1,6})\b", text) or re.search(r"(\d{2}:\d{2})\s+([A-Z]{1,6})\b", text)
        if tm and len(tm.groups()) == 3:
            e["from_code"], e["dep"], e["to_code"] = tm.groups()
            am = re.search(r"(\d{2}:\d{2})", text[tm.end():]); e["arr"] = am.group(1) if am else None
        elif tm:
            e["dep"], e["to_code"] = tm.groups()
            for ln in reversed(text[:tm.start()].splitlines()):
                if re.fullmatch(r"[A-Z]{1,6}", ln.strip()): e["from_code"] = ln.strip(); break
            am = re.search(r"(\d{2}:\d{2})", text[tm.end():]); e["arr"] = am.group(1) if am else None
        out[num] = e
    return out


con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
con.row_factory = sqlite3.Row
entries = parse_numberchanged()
db_trains = {r["train_number"]: r for r in con.execute(
    "SELECT train_number, train_name, category, origin_code, destination_code FROM trains")}
sig_map = collections.defaultdict(list)
for num, oc, dc in con.execute("SELECT train_number, origin_code, destination_code FROM trains"):
    f = con.execute("SELECT dep_time FROM route_stops WHERE train_number=? AND seq=1", (num,)).fetchone()
    l = con.execute("SELECT arr_time FROM route_stops WHERE train_number=? ORDER BY seq DESC LIMIT 1", (num,)).fetchone()
    sig_map[(oc, dc, f[0] if f else None, l[0] if l else None)].append(num)

resolved, held = {}, []
for new_num, e in entries.items():
    if new_num in db_trains:
        cur = db_trains[new_num]
        if (cur["origin_code"], cur["destination_code"]) == (e.get("from_code"), e.get("to_code")):
            continue  # already correct number
        held.append((new_num, f"occupied by {cur['train_name']} {cur['origin_code']}->{cur['destination_code']}"))
        continue
    sig = (e.get("from_code"), e.get("to_code"), e.get("dep"), e.get("arr"))
    cand = sig_map.get(sig, [])
    if len(cand) == 1:
        resolved[cand[0]] = new_num
    else:
        held.append((new_num, f"signature candidates={cand} list={sig}"))

# pair completions (verify: old exists, new free, OD matches list direction)
for old, new in PAIR_COMPLETIONS.items():
    if old in db_trains and new not in db_trains and new in entries:
        e = entries[new]
        t = db_trains[old]
        if (t["origin_code"], t["destination_code"]) == (e.get("from_code"), e.get("to_code")):
            resolved[old] = new
        else:
            held.append((new, f"pair-completion OD mismatch old={old} db={t['origin_code']}->{t['destination_code']} list={e.get('from_code')}->{e.get('to_code')}"))
    elif new in db_trains:
        held.append((new, f"pair-completion new number occupied (old={old})"))

# Tulsi name match for 11065
if "11065" not in resolved.values():
    tuls = [n for n, t in db_trains.items() if "TULSI" in (t["train_name"] or "").upper()
            and t["origin_code"] == entries["11065"].get("from_code")]
    if len(tuls) == 1 and tuls[0] not in resolved and "11065" not in db_trains:
        resolved[tuls[0]] = "11065"
        print(f"Tulsi name-match: {tuls[0]} -> 11065")

# drop any resolved whose old is also a target (chain) or target duplicated
targets = list(resolved.values())
assert len(targets) == len(set(targets)), "duplicate targets in resolved"
chains = [(o, n) for o, n in resolved.items() if n in resolved]
for o, n in chains:
    held.append((n, f"chain rename {o}->{n} (target is itself renamed) - held"))
    resolved.pop(o, None)
print(f"resolved renames: {len(resolved)}")
for o, n in sorted(resolved.items(), key=lambda kv: kv[1]):
    print(f"  {o} -> {n}  {db_trains[o]['train_name']} [{db_trains[o]['category']}]")
print(f"held: {len(held)}")
for h in held: print("  HELD", h)

# occupant railgrid-by-name probe (report only)
print("\noccupant probe (railgrid by OD):")
for num in ["11053", "11054", "11067", "11068", "11075", "11076", "14019", "14020"]:
    t = db_trains.get(num)
    if not t: continue
    rows = con.execute("SELECT train_number, train_name, departure_time, arrival_time FROM railgrid_trains "
                       "WHERE origin_code=? AND destination_code=?", (t["origin_code"], t["destination_code"])).fetchall()
    print(f" {num} {t['train_name']} {t['origin_code']}->{t['destination_code']}: RG={[(r[0], r[1], r[2], r[3]) for r in rows]}")

# ---- stage + apply resolved ----
db = RailDB(str(DB_PATH))
affected = set()
for old in resolved:
    affected.add(db_trains[old]["category"])
referrers = []
for old in resolved:
    for num, cat in con.execute("SELECT train_number, category FROM trains WHERE return_train=?", (old,)):
        referrers.append((num, cat, old)); affected.add(cat)
merged = {cat: db.load_timetable(cat) for cat in sorted(affected)}
for old, new in resolved.items():
    cat = db_trains[old]["category"]
    entry = merged[cat].pop(old)
    entry["train_number"] = new
    if entry.get("return_train") in resolved:
        entry["return_train"] = resolved[entry["return_train"]]
    merged[cat][new] = entry
for num, cat, old in referrers:
    if num in resolved: continue
    e = merged[cat][num]
    if e.get("return_train") == old:
        e["return_train"] = resolved[old]
for cat in merged:
    merged[cat] = {k: merged[cat][k] for k in sorted(merged[cat])}
con.close()

stamp = time.strftime("%Y%m%d-%H%M%S")
out_dir = ROOT / "data" / "processed" / "Trains" / "Reports" / f"staging-renumber-tier2-{stamp}"
out_dir.mkdir(parents=True, exist_ok=True)
for cat, data in sorted(merged.items()):
    fp = out_dir / f"{CAT2FILE[cat]}.json"
    fp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(f"staging file: {fp} ({len(data)} trains)")
proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "stage_batch.py"), "--source", str(out_dir),
                       "--label", f"renumber-tier2-{stamp}"])
if proc.returncode != 0:
    print("STAGE REJECTED - not applying"); sys.exit(proc.returncode)
con2 = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
batch_id = con2.execute("SELECT MAX(id) FROM ingest_batches").fetchone()[0]
con2.close()
print(f"staged batch #{batch_id}")
subprocess.run([sys.executable, str(ROOT / "scripts" / "apply_batch.py"), "--batch", str(batch_id)], check=True)
subprocess.run([sys.executable, str(ROOT / "scripts" / "apply_batch.py"), "--batch", str(batch_id), "--apply"], check=True)
rep = ["TIER-2 RENUMBER APPLY REPORT", f"applied batch #{batch_id}", f"renames={len(resolved)}"]
rep += [f"{o} -> {n}" for o, n in sorted(resolved.items(), key=lambda kv: kv[1])]
rep.append(f"held={len(held)}")
rep += [f"HELD {h}" for h in held]
(ROOT / "reports" / "renumber_tier2_apply_2027-01-02.txt").write_text("\n".join(rep) + "\n", encoding="utf-8")
print(f"DONE batch #{batch_id} (rollback: apply_batch.py --rollback --batch {batch_id})")
