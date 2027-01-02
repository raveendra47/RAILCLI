"""Tier-2b renumbers: resolve remaining numberchanged entries by OD+dep-time
unique match (arr within 30 min tolerated), name-token disambiguation for
multi-candidates. Occupied numbers and unresolved cases are held/reported.
Applies via staging pipeline (stage_batch -> apply_batch).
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
STOP_TOKENS = {"EXPRESS", "EXP", "SUPERFAST", "PASSENGER", "MEMU", "JUNCTION", "JANATA", "SF"}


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
        tm = re.search(r"([A-Z]{1,6})\s+(\d{2}:\d{2})\s+([A-Z]{1,6})\b", text)
        if tm:
            e["from_code"], e["dep"], e["to_code"] = tm.groups()
            am = re.search(r"(\d{2}:\d{2})", text[tm.end():]); e["arr"] = am.group(1) if am else None
        else:
            tm2 = re.search(r"(\d{2}:\d{2})\s+([A-Z]{1,6})\b", text)
            if tm2:
                e["dep"], e["to_code"] = tm2.groups()
                for ln in reversed(text[:tm2.start()].splitlines()):
                    if re.fullmatch(r"[A-Z]{1,6}", ln.strip()): e["from_code"] = ln.strip(); break
                am = re.search(r"(\d{2}:\d{2})", text[tm2.end():]); e["arr"] = am.group(1) if am else None
        out[num] = e
    return out


def to_min(hhmm):
    if not hhmm: return None
    h, m = hhmm.split(":"); return int(h) * 60 + int(m)


def name_tokens(s):
    return {t for t in re.findall(r"[A-Z]{3,}", (s or "").upper()) if t not in STOP_TOKENS}


con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
con.row_factory = sqlite3.Row
db_trains = {r["train_number"]: dict(r) for r in con.execute(
    "SELECT train_number, train_name, category, origin_code, destination_code FROM trains")}
dep_index = collections.defaultdict(list)
arr_of = {}
for num, t in db_trains.items():
    f = con.execute("SELECT dep_time FROM route_stops WHERE train_number=? AND seq=1", (num,)).fetchone()
    l = con.execute("SELECT arr_time FROM route_stops WHERE train_number=? ORDER BY seq DESC LIMIT 1", (num,)).fetchone()
    dep_index[(t["origin_code"], t["destination_code"], f[0] if f else None)].append(num)
    arr_of[num] = l[0] if l else None

entries = parse_numberchanged()
resolved, held = {}, []
for new_num, e in entries.items():
    cur = db_trains.get(new_num)
    if cur:
        if (cur["origin_code"], cur["destination_code"]) == (e.get("from_code"), e.get("to_code")):
            continue  # already correct number
        held.append((new_num, f"occupied by {cur['train_name']}"))
        continue
    cands = dep_index.get((e.get("from_code"), e.get("to_code"), e.get("dep")), [])
    arr_ok = [c for c in cands if e.get("arr") and arr_of.get(c) and abs(to_min(arr_of[c]) - to_min(e["arr"])) <= 30]
    pool = arr_ok or cands
    if len(pool) == 1:
        resolved[pool[0]] = new_num
    elif len(pool) > 1:
        wtoks = name_tokens(e["window"])
        scored = sorted(((len(wtoks & name_tokens(db_trains[c]["train_name"])), c) for c in pool), reverse=True)
        if scored[0][0] > scored[1][0] and scored[0][0] > 0:
            resolved[scored[0][1]] = new_num
            print(f"name-disambiguated {new_num}: {scored} window={e['window'][:80]}")
        else:
            held.append((new_num, f"multi-candidates {pool}"))
    else:
        held.append((new_num, f"no dep-match for {e.get('from_code')}->{e.get('to_code')} dep={e.get('dep')}"))

# drop chains / duplicate targets
seen_targets = {}
for old, new in list(resolved.items()):
    if new in resolved or new in seen_targets:
        held.append((new, f"chain/duplicate target from {old} - held"))
        resolved.pop(old)
    seen_targets[new] = old
print(f"resolved renames: {len(resolved)}")
for o, n in sorted(resolved.items(), key=lambda kv: kv[1]):
    print(f"  {o} -> {n}  {db_trains[o]['train_name']} [{db_trains[o]['category']}] {db_trains[o]['origin_code']}->{db_trains[o]['destination_code']}")
print(f"held: {len(held)}")
for h in held: print("  HELD", h)
if not resolved:
    print("nothing to apply"); sys.exit(0)

# ---- stage + apply ----
db = RailDB(str(DB_PATH))
affected = set()
for old in resolved:
    affected.add(db_trains[old]["category"])
referrers = []
for old in resolved:
    for num, cat in con.execute("SELECT train_number, category FROM trains WHERE return_train=?", (old,)):
        referrers.append((num, cat, old)); affected.add(cat)
con.close()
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

stamp = time.strftime("%Y%m%d-%H%M%S")
out_dir = ROOT / "data" / "processed" / "Trains" / "Reports" / f"staging-renumber-tier2b-{stamp}"
out_dir.mkdir(parents=True, exist_ok=True)
for cat, data in sorted(merged.items()):
    fp = out_dir / f"{CAT2FILE[cat]}.json"
    fp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(f"staging file: {fp} ({len(data)} trains)")
proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "stage_batch.py"), "--source", str(out_dir),
                       "--label", f"renumber-tier2b-{stamp}"])
if proc.returncode != 0:
    print("STAGE REJECTED - not applying"); sys.exit(proc.returncode)
con2 = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
batch_id = con2.execute("SELECT MAX(id) FROM ingest_batches").fetchone()[0]
con2.close()
print(f"staged batch #{batch_id}")
subprocess.run([sys.executable, str(ROOT / "scripts" / "apply_batch.py"), "--batch", str(batch_id)], check=True)
subprocess.run([sys.executable, str(ROOT / "scripts" / "apply_batch.py"), "--batch", str(batch_id), "--apply"], check=True)
rep = ["TIER-2B RENUMBER APPLY REPORT", f"applied batch #{batch_id}", f"renames={len(resolved)}"]
rep += [f"{o} -> {n}" for o, n in sorted(resolved.items(), key=lambda kv: kv[1])]
rep.append(f"held={len(held)}")
rep += [f"HELD {h}" for h in held]
(ROOT / "reports" / "renumber_tier2b_apply_2027-01-02.txt").write_text("\n".join(rep) + "\n", encoding="utf-8")
print(f"DONE batch #{batch_id} (rollback: apply_batch.py --rollback --batch {batch_id})")
