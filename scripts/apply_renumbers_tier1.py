"""Tier-1 renumbers from IRI numberchanged mapping (2027-01-02 refresh).

Unambiguous 1:1 renames only (unique OD+time signature, new number free).
Merges full category files with renamed keys + updated return_train references,
stages via stage_batch.py, applies via apply_batch.py (backup+transaction+exports).
Rollback: scripts/apply_batch.py --rollback --batch <id>
"""
import collections, json, pathlib, re, sqlite3, subprocess, sys, time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.services.db import RailDB  # noqa: E402

RENAMES = {  # old -> new
    "21125": "11051", "21126": "11052", "22157": "11063", "22158": "11064", "22130": "11066",
    "12126": "11436", "22151": "11437", "12365": "13265", "22387": "13387", "22388": "13388",
    "12225": "14025", "12226": "14026", "12207": "14695", "12208": "14696", "12209": "14697",
    "12210": "14698", "12535": "15319", "12536": "15320", "22551": "15541", "12545": "15545",
    "12558": "15578", "12068": "15678", "12502": "15680", "20623": "16123", "16630": "16229",
    "16629": "16230", "16604": "16234", "16606": "16238", "16621": "16242", "16324": "16243",
    "16323": "16244", "16611": "16246", "16650": "16250", "20675": "16276", "22643": "16359",
    "22644": "16360", "12202": "16372", "12075": "16375", "12076": "16376", "12081": "16379",
    "12082": "16380", "12257": "16537", "22617": "16627", "22731": "17081", "22732": "17082",
}
FILE2CAT = {"Amrit_Bharat": "Amrit Bharat", "Duronto": "Duronto", "Express_Mail": "Express/Mail",
            "Garib_Rath": "Garib Rath", "Humsafar": "Humsafar", "Jan_Shatabdi": "Jan Shatabdi",
            "Namo_Bharat": "Namo Bharat RRTS", "Passenger_Local": "Passenger/Local",
            "Rajdhani": "Rajdhani", "Shatabdi": "Shatabdi", "Superfast": "Superfast",
            "Suvidha": "Suvidha", "Vande_Bharat": "Vande Bharat"}
CAT2FILE = {v: k for k, v in FILE2CAT.items()}

assert len(RENAMES) == 45, len(RENAMES)
assert not (set(RENAMES) & set(RENAMES.values())), "old/new overlap!"
db = RailDB()
con = sqlite3.connect("file:%s?mode=ro" % (ROOT / "data" / "railways.db"), uri=True)
for old, new in RENAMES.items():
    assert con.execute("SELECT 1 FROM trains WHERE train_number=?", (old,)).fetchone(), f"old {old} missing"
    assert not con.execute("SELECT 1 FROM trains WHERE train_number=?", (new,)).fetchone(), f"new {new} occupied"
print(f"asserts OK: {len(RENAMES)} renames, all olds present, all news free")

# categories touched: rename sources + any referrers (return_train -> old)
affected = set()
for old in RENAMES:
    affected.add(con.execute("SELECT category FROM trains WHERE train_number=?", (old,)).fetchone()[0])
referrers = []
for old in RENAMES:
    for num, cat in con.execute("SELECT train_number, category FROM trains WHERE return_train=?", (old,)):
        referrers.append((num, cat, old)); affected.add(cat)
con.close()
print(f"affected categories: {sorted(affected)}; referrer updates: {len(referrers)}")

merged = {cat: db.load_timetable(cat) for cat in sorted(affected)}
for old, new in RENAMES.items():
    cat = next(c for c in affected if old in merged[c])
    entry = merged[cat].pop(old)
    entry["train_number"] = new
    if entry.get("return_train") in RENAMES:
        entry["return_train"] = RENAMES[entry["return_train"]]
    merged[cat][new] = entry
for num, cat, old in referrers:
    if num in RENAMES: continue  # renamed trains already handled above
    e = merged[cat][num]
    if e.get("return_train") == old:
        e["return_train"] = RENAMES[old]
for cat in merged:
    merged[cat] = {k: merged[cat][k] for k in sorted(merged[cat])}

stamp = time.strftime("%Y%m%d-%H%M%S")
out_dir = ROOT / "data" / "processed" / "Trains" / "Reports" / f"staging-renumber-tier1-{stamp}"
out_dir.mkdir(parents=True, exist_ok=True)
for cat, data in sorted(merged.items()):
    fp = out_dir / f"{CAT2FILE[cat]}.json"
    fp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(f"staging file: {fp} ({len(data)} trains)")
proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "stage_batch.py"),
                       "--source", str(out_dir), "--label", f"renumber-tier1-{stamp}"])
if proc.returncode != 0:
    print("STAGE REJECTED - not applying"); sys.exit(proc.returncode)
con = sqlite3.connect("file:%s?mode=ro" % (ROOT / "data" / "railways.db"), uri=True)
batch_id = con.execute("SELECT MAX(id) FROM ingest_batches").fetchone()[0]
con.close()
print(f"staged batch #{batch_id}")
subprocess.run([sys.executable, str(ROOT / "scripts" / "apply_batch.py"), "--batch", str(batch_id)], check=True)
subprocess.run([sys.executable, str(ROOT / "scripts" / "apply_batch.py"), "--batch", str(batch_id), "--apply"], check=True)
print(f"DONE Tier-1 renames applied in batch #{batch_id} (rollback: apply_batch.py --rollback --batch {batch_id})")
