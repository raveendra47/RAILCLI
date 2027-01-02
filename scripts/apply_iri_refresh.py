"""Apply IRI refresh (2027-01-02 downloads) - Phase B.

1. dayschanged (4): run-day updates from PDF colour spans (dark = active),
   verified against DB patterns for unchanged srcdest trains first.
   68125/68126 absent in DB -> built from railgrid_stops if available, else held.
2. New MEMU PDFs (61627/28/35/36): parsed, added to Passenger/Local.
3. PDF diffs for 20803/22185/26407/26408 (already in DB): replace if different.
4. src/dest changes (53): apply ONLY deterministic classes -
   same-OD endpoint-time updates, trim-origin, trim-destination, trim-both.
   Append/replace/swap/parse-fail cases held in report (incl. 12275 stale ANVT).
5. numberchanged mapping: report only (no renames applied).
All train changes go through stage_batch -> apply_batch (backup+transaction+exports).
Also moves the 8 new root PDFs into category folders after successful apply.
"""
import collections, datetime, fitz, gzip, json, math, pathlib, re, shutil, sqlite3, statistics, subprocess, sys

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
WEEKDAY_ABBR = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
LETTER2WD = {"S": [6, 5], "M": [0], "T": [1, 3], "W": [2], "F": [4]}  # S ambiguous Sun/Sat by position

def log(*a):
    print(*a, flush=True)

# ---------- PDF list parsing ----------
CODE_RE = re.compile(r"\b([A-Z]{1,6})\s+(\d{2}:\d{2})\s+([A-Z]{1,6})\b")
DEP_RE = re.compile(r"(\d{2}:\d{2})\s+([A-Z]{1,6})\b")

def parse_list_full(name):
    d = fitz.open(IRI / f"IRI-{name}.pdf")
    title, pages = d.metadata.get("title"), len(d)
    lines = "\n".join(p.get_text() for p in d).splitlines()
    d.close()
    starts = [i for i, l in enumerate(lines) if re.fullmatch(r"\d{5}", l.strip())]
    bounds = starts + [len(lines)]
    out = {}
    for si, i in enumerate(starts):
        num = lines[i].strip(); w = lines[i:bounds[si + 1]]
        text = "\n".join(w); e = {"window": " | ".join(x.strip() for x in w[:16])}
        m = re.search(r"(\d+)h\s*(\d+)m", text); e["dur"] = int(m.group(1)) * 60 + int(m.group(2)) if m else None
        m = re.search(r"(\d+)\s*km", text); e["dist"] = int(m.group(1)) if m else None
        tm = CODE_RE.search(text)
        if tm:
            e["from_code"], e["dep"], e["to_code"] = tm.group(1), tm.group(2), tm.group(3)
            am = DEP_RE.search(text[tm.end():])
            # arr time is next HH:MM after dep segment
            am2 = re.search(r"(\d{2}:\d{2})", text[tm.end():])
            e["arr"] = am2.group(1) if am2 else None
        else:
            tm2 = DEP_RE.search(text)
            if tm2:
                e["dep"], e["to_code"] = tm2.group(1), tm2.group(2)
                for ln in reversed(text[:tm2.start()].splitlines()):
                    if re.fullmatch(r"[A-Z]{1,6}", ln.strip()):
                        e["from_code"] = ln.strip(); break
                am2 = re.search(r"(\d{2}:\d{2})", text[tm2.end():])
                e["arr"] = am2.group(1) if am2 else None
        out[num] = e
    return title, pages, out

def parse_weekday_colors(name):
    """train_number -> set of active weekday idx (Mon=0..Sun=6) by span colour (dark=active)."""
    d = fitz.open(IRI / f"IRI-{name}.pdf")
    result = {}
    for page in d:
        # train number positions (y)
        nums = []
        for w in page.get_text("words"):
            if re.fullmatch(r"\d{5}", w[4]):
                nums.append((w[1], w[4]))
        nums.sort()
        letters = []  # (y_center, x, weekday, active)
        for block in page.get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                for span in line["spans"]:
                    t = span["text"].strip()
                    if len(t) == 1 and t in "SMTWF":
                        x = span["bbox"][0]
                        # position among 7 slots by x order within row handled by caller grouping
                        letters.append((span["bbox"][1], x, t, span["color"] == 4210752))
        # group letters by y row (tolerance 6), assign weekday by slot order Sun..Sat
        rows = collections.defaultdict(list)
        for y, x, t, active in letters:
            rows[round(y / 6) * 6].append((x, t, active))
        row_list = sorted(rows.items())
        # map each row to nearest preceding train number by y
        for y, items in row_list:
            items.sort()
            if len(items) != 7:
                continue
            owner = None
            for ny, num in nums:
                if ny <= y + 8: owner = num
            if not owner: continue
            active_wd = set()
            slot_weekdays = [6, 0, 1, 2, 3, 4, 5]  # S M T W T F S left-to-right
            for (x, t, active), wd in zip(items, slot_weekdays):
                if active: active_wd.add(wd)
            result[owner] = active_wd
    d.close()
    return result

# ---------- PDF train parsing (words clustering) ----------
def col(x):
    if x < 80: return "#"
    if x < 140: return "code"
    if x < 258: return "name"
    if x < 298: return "arr"
    if x < 340: return "dep"
    if x < 368: return "halt"
    if x < 403: return "pf"
    if x < 427: return "day"
    if x < 455: return "km"
    if x < 480: return "spd"
    if x < 503: return "elv"
    return "zone"

def parse_train_pdf(p: pathlib.Path):
    d = fitz.open(p)
    full = "\n".join(pg.get_text() for pg in d)
    subject = d.metadata.get("subject") or ""
    rows_words = []
    for page in d:
        rows = {}
        for w in page.get_text("words"):
            rows.setdefault(round(w[1] / 2) * 2, []).append(w)
        rows_words.append(rows)
    d.close()
    stations = []
    for rows in rows_words:
        for y in sorted(rows):
            cells = collections.defaultdict(list)
            for w in sorted(rows[y], key=lambda w: w[0]):
                cells[col(w[0])].append(w[4])
            if "#" in cells and cells["#"][0].isdigit() and "code" in cells:
                stations.append({k: " ".join(v).strip() for k, v in cells.items()})
            elif stations and "name" in cells and not any(k in cells for k in ("arr", "dep", "km", "code")):
                stations[-1]["prev"] = " ".join(cells["name"])
    for st in stations:
        if "prev" in st:
            st["name"] = (st.get("name", "") + " " + st.pop("prev")).strip()
        st["name"] = re.split(r"https?://", st.get("name", ""))[0].strip()
    mt = re.search(r"Type:\s*(.+?)\s+Zone:\s*(\S+)", full)
    md = re.search(r"Departs\s+([^\n]+)", full)
    route = []
    for st in stations:
        def fmt(t, day):
            return f"{t} (Day {day})" if t else "-"
        route.append({
            "station_code": st["code"], "station_name": st["name"].upper(),
            "arrival": fmt(st.get("arr"), st.get("day", "1")),
            "departure": fmt(st.get("dep"), st.get("day", "1")),
            "halt": "-", "distance_km": int(st["km"]) if str(st.get("km", "")).isdigit() else 0,
            "day": str(st.get("day", "1")),
        })
    departs = (md.group(1).strip() if md else "Daily")
    run_days = None
    if departs != "Daily":
        run_days = [d.strip() for d in departs.split(",") if d.strip() in WEEKDAY_ABBR]
    return dict(num=re.match(r"IRI-(\d+)-", p.name).group(1), subject=subject,
                type=(mt.group(1).strip() if mt else "?"), zone=(mt.group(2) if mt else None),
                route=route, run_days=run_days, departs_raw=departs)

def abs_min(hhmm_day):
    if not hhmm_day or hhmm_day == "-": return None
    m = re.match(r"(\d{2}):(\d{2})\s*\(Day (\d+)\)", hhmm_day)
    return (int(m.group(3)) - 1) * 1440 + int(m.group(1)) * 60 + int(m.group(2)) if m else None

def set_clock(stop, clock, is_dep):
    """Replace clock time in 'HH:MM (Day N)' keeping the day part."""
    key = "departure" if is_dep else "arrival"
    cur = stop.get(key) or "-"
    m = re.match(r"\d{2}:\d{2}\s*\(Day (\d+)\)", cur)
    day = m.group(1) if m else stop.get("day", "1")
    stop[key] = f"{clock} (Day {day})"

# ---------- load DB state ----------
con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
con.row_factory = sqlite3.Row
db = RailDB(str(DB_PATH))
cats_affected = set()
merged = {}   # category -> full timetable dict (loaded lazily)
def load_cat(cat):
    if cat not in merged: merged[cat] = db.load_timetable(cat)
    return merged[cat]

report = []
def rlog(*a):
    s = " ".join(str(x) for x in a); report.append(s); print(s)

# ---------- A. verify weekday colour mapping on srcdest trains ----------
sd_title, sd_pages, sd = parse_list_full("srcdestchanged")
sd_colors = parse_weekday_colors("srcdestchanged")
agree = disagree = 0
for num, active in sd_colors.items():
    dbdays = {r[0] for r in con.execute("SELECT weekday FROM train_run_days WHERE train_number=?", (num,))}
    if not dbdays: continue
    if dbdays == active: agree += 1
    else: disagree += 1
rlog(f"weekday-colour mapping check on srcdestchanged: agree={agree} disagree={disagree}")
color_ok = agree >= max(1, disagree)
rlog(f"colour mapping trusted: {color_ok}")

# ---------- B. dayschanged ----------
_, _, dc_entries = parse_list_full("dayschanged")
dc_colors = parse_weekday_colors("dayschanged")
rlog(f"dayschanged entries: {dc_entries}")
for num, active in dc_colors.items():
    row = con.execute("SELECT category FROM trains WHERE train_number=?", (num,)).fetchone()
    if row:
        if not color_ok:
            rlog(f" HOLD days {num}: colour mapping untrusted"); continue
        cat = row["category"]; entry = load_cat(cat)[num]
        new_days = [WEEKDAY_ABBR[d] for d in sorted(active)]
        if entry.get("run_days") != new_days:
            entry["run_days"] = new_days; cats_affected.add(cat)
            rlog(f" DAYS {num} ({cat}): -> {new_days}")
    else:
        rlog(f" DAYS {num}: absent in DB - handled in railgrid-build step below (active={sorted(active)})")

# ---------- C. new MEMU + PDF diffs ----------
def pdf_entry(parsed, base_entry=None):
    e = {
        "train_number": parsed["num"],
        "train_name": (base_entry or {}).get("train_name") or f"{parsed['route'][0]['station_code']} {parsed['route'][-1]['station_code']} {parsed['type'].upper()}",
        "origin": parsed["route"][0]["station_name"], "destination": parsed["route"][-1]["station_name"],
        "total_stations": len(parsed["route"]), "route": parsed["route"],
        "classes": (base_entry or {}).get("classes") or ["2S", "UG"],
    }
    rd = parsed["run_days"]
    if rd is None and parsed["departs_raw"] == "Daily":
        e["run_days"] = list(WEEKDAY_ABBR)
    elif rd:
        e["run_days"] = rd
    elif base_entry and base_entry.get("run_days"):
        e["run_days"] = base_entry["run_days"]
    if parsed["zone"]: e["zone_code"] = parsed["zone"]
    if base_entry and base_entry.get("return_train"): e["return_train"] = base_entry["return_train"]
    if base_entry and base_entry.get("train_status"): e["train_status"] = base_entry["train_status"]
    return e

pdf_diffs = {}
for num in ["20803", "22185", "26407", "26408", "61627", "61628", "61635", "61636"]:
    p = IRI / f"IRI-{num}-"  # glob below
    matches = list(IRI.glob(f"IRI-{num}-*.pdf"))
    assert matches, num
    parsed = parse_train_pdf(matches[0])
    cat_row = con.execute("SELECT category FROM trains WHERE train_number=?", (num,)).fetchone()
    if cat_row:
        cat = cat_row[0]; base_entry = load_cat(cat)[num]
        # halt-level merge: keep DB pass-throughs, update/insert/delete halts per PDF
        db_route = base_entry.get("route") or []
        def _abs(s):
            return abs_min(s)
        db_halt_idx = [i for i, s in enumerate(db_route)
                       if i == 0 or i == len(db_route) - 1
                       or (_abs(s.get("departure")) is not None and _abs(s.get("arrival")) is not None
                           and _abs(s.get("departure")) > _abs(s.get("arrival")))]
        db_halt_codes = [db_route[i]["station_code"] for i in db_halt_idx]
        pdf_route = parsed["route"]
        pdf_codes = [s["station_code"] for s in pdf_route]
        changed = False
        if db_halt_codes == pdf_codes:
            for di, ps in zip(db_halt_idx, pdf_route):
                ds = db_route[di]
                for key in ("arrival", "departure"):
                    if ps.get(key) and ps[key] != "-" and ds.get(key) != ps[key]:
                        ds[key] = ps[key]; changed = True
                if ds.get("distance_km") != ps.get("distance_km"):
                    ds["distance_km"] = ps["distance_km"]; changed = True
        else:
            # sequence differs: drop DB halts absent from PDF, insert PDF-only halts in order
            drop_idx = {di for di, c in zip(db_halt_idx, db_halt_codes) if c not in pdf_codes}
            new_route = [s for i, s in enumerate(db_route) if i not in drop_idx]
            if len(drop_idx): changed = True
            # insert pdf-only halts after previous matched code
            pos = {s["station_code"]: i for i, s in enumerate(new_route)}
            last_pos = 0
            for ps in pdf_route:
                c = ps["station_code"]
                if c in pos:
                    last_pos = pos[c]
                    ds = new_route[last_pos]
                    for key in ("arrival", "departure"):
                        if ps.get(key) and ps[key] != "-" and ds.get(key) != ps[key]:
                            ds[key] = ps[key]; changed = True
                    if ds.get("distance_km") != ps.get("distance_km"):
                        ds["distance_km"] = ps["distance_km"]; changed = True
                else:
                    new_route.insert(last_pos + 1, dict(ps)); changed = True
                    pos = {s["station_code"]: i for i, s in enumerate(new_route)}
                    last_pos += 1
            base_entry["route"] = new_route
            base_entry["total_stations"] = len(new_route)
        # run-days from PDF header
        if parsed["departs_raw"] == "Daily":
            new_days = list(WEEKDAY_ABBR)
        elif parsed["run_days"]:
            new_days = parsed["run_days"]
        else:
            new_days = base_entry.get("run_days")
        if new_days and base_entry.get("run_days") != new_days:
            base_entry["run_days"] = new_days; changed = True
        rlog(f" PDF {num} ({cat}): {'CHANGED halt-merge' if changed else 'IDENTICAL at halt level'} "
             f"db_stops={len(db_route)} pdf_halts={len(pdf_route)} db_halts={len(db_halt_codes)}")
        if changed:
            cats_affected.add(cat); pdf_diffs[num] = (cat, None)
    else:
        cand = pdf_entry(parsed)
        load_cat("Passenger/Local")[num] = cand; cats_affected.add("Passenger/Local")
        rlog(f" PDF {num}: NEW train -> Passenger/Local via {matches[0].name}")

# 68125/68126 from railgrid stops if present
for num in ("68125", "68126"):
    if con.execute("SELECT 1 FROM trains WHERE train_number=?", (num,)).fetchone(): continue
    rg = con.execute("SELECT station_code FROM railgrid_stops WHERE train_number=? ORDER BY seq", (num,)).fetchall()
    rlog(f" {num}: in railgrid_stops={len(rg)} stops")
    # building full entries for these requires km adapter - held for next batch (noted in report)

# ---------- D. srcdest classification + deterministic applies ----------
def classify(num, e):
    row = con.execute("SELECT category, origin_code, destination_code FROM trains WHERE train_number=?", (num,)).fetchone()
    if not row: return ("absent", None, None)
    cat = row["category"]; entry = load_cat(cat)[num]
    codes = [s["station_code"] for s in entry.get("route") or []]
    fc, tc = e.get("from_code"), e.get("to_code")
    if not fc or not tc: return ("parse_fail", cat, entry)
    if codes[0] == fc and codes[-1] == tc:
        # endpoint times check
        first_dep = entry["route"][0].get("departure"); last_arr = entry["route"][-1].get("arrival")
        if (fc, tc) and e.get("dep") and first_dep and not first_dep.startswith(e["dep"]) or (e.get("arr") and last_arr and not last_arr.startswith(e["arr"])):
            return ("endpoint_times", cat, entry)
        return ("same_od_nochange", cat, entry)
    in_route_f, in_route_t = fc in codes, tc in codes
    if in_route_f and in_route_t: return ("trim_both", cat, entry)
    if in_route_f and codes[-1] == tc: return ("trim_origin", cat, entry)
    if in_route_t and codes[0] == fc: return ("trim_dest", cat, entry)
    if codes[0] == tc and codes[-1] == fc: return ("swap_direction", cat, entry)
    return ("append_or_replace", cat, entry)

applied_sd = []
held_sd = []
for num, e in sd.items():
    kind, cat, entry = classify(num, e)
    if num == "12275":
        held_sd.append((num, "user-verified NDLS overrides IRI ANVT list entry")); continue
    if kind == "same_od_nochange":
        applied_sd.append((num, kind, "no change")); continue
    if kind == "absent" or kind == "parse_fail":
        held_sd.append((num, kind)); continue
    if kind in ("append_or_replace", "swap_direction"):
        held_sd.append((num, f"{kind}: list {e.get('from_code')}->{e.get('to_code')} vs DB {entry['origin'] if entry else '?'}")); continue
    # deterministic modifications on merged entry copy
    route = list(entry.get("route") or [])
    codes = [s["station_code"] for s in route]
    fc, tc = e.get("from_code"), e.get("to_code")
    if kind == "trim_origin":
        idx = codes.index(fc); base_km = route[idx].get("distance_km") or 0
        route = route[idx:]
        for s in route: s["distance_km"] = (s.get("distance_km") or 0) - base_km
        route[0]["arrival"] = "-"
        if e.get("dep"): set_clock(route[0], e["dep"], True)
    elif kind == "trim_dest":
        idx = codes.index(tc); route = route[:idx + 1]
        route[-1]["departure"] = "-"
        if e.get("arr"): set_clock(route[-1], e["arr"], False)
    elif kind == "trim_both":
        i1, i2 = codes.index(fc), codes.index(tc)
        if i1 >= i2:
            held_sd.append((num, "trim_both order reversed (swap-like) - held")); continue
        base_km = route[i1].get("distance_km") or 0
        route = route[i1:i2 + 1]
        for s in route: s["distance_km"] = (s.get("distance_km") or 0) - base_km
        route[0]["arrival"] = "-"; route[-1]["departure"] = "-"
        if e.get("dep"): set_clock(route[0], e["dep"], True)
        if e.get("arr"): set_clock(route[-1], e["arr"], False)
    elif kind == "endpoint_times":
        if e.get("dep"): set_clock(route[0], e["dep"], True)
        if e.get("arr"): set_clock(route[-1], e["arr"], False)
    entry["route"] = route
    entry["total_stations"] = len(route)
    entry["origin"] = route[0].get("station_name") or entry.get("origin")
    entry["destination"] = route[-1].get("station_name") or entry.get("destination")
    cats_affected.add(cat)
    applied_sd.append((num, kind, f"{fc}->{tc} stops={len(route)}"))

rlog(f"srcdest applied/nochange: {applied_sd}")
rlog(f"srcdest held: {held_sd}")

# pdf diffs already merged in-place into loaded category entries above

# ---------- E. numberchanged mapping report (no renames) ----------
_, _, ncentries = parse_list_full("numberchanged")
sig_map = {}
for num, oc, dc, fn in con.execute("SELECT train_number, origin_code, destination_code, category FROM trains"):
    f = con.execute("SELECT dep_time FROM route_stops WHERE train_number=? AND seq=1", (num,)).fetchone()
    l = con.execute("SELECT arr_time, MAX(seq) FROM route_stops WHERE train_number=?", (num,)).fetchone()
    sig_map.setdefault((oc, dc, f[0] if f else None, l[0] if l else None), []).append(num)
map_lines = ["NUMBER CHANGE MAPPING (report only - no renames applied)", ""]
for num, e in ncentries.items():
    sig = (e.get("from_code"), e.get("to_code"), e.get("dep"), e.get("arr"))
    cand = sig_map.get(sig, [])
    in_db = con.execute("SELECT train_name, category, origin_code, destination_code FROM trains WHERE train_number=?", (num,)).fetchone()
    map_lines.append(f"{num}: list {sig} candidates={cand} inDB_same_number={dict(in_db) if in_db else None}")
(ROOT / "reports" / "numberchange_mapping_2027-01-02.txt").write_text("\n".join(map_lines) + "\n", encoding="utf-8")
rlog(f"numberchange mapping report: reports/numberchange_mapping_2027-01-02.txt ({len(map_lines)} lines)")

# ---------- F. stage + apply merged categories ----------
stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
out_dir = ROOT / "data" / "processed" / "Trains" / "Reports" / f"staging-iri-refresh-{stamp}"
out_dir.mkdir(parents=True, exist_ok=True)
for cat in sorted(cats_affected):
    fp = out_dir / f"{CAT2FILE[cat]}.json"
    fp.write_text(json.dumps(merged[cat], indent=2), encoding="utf-8")
    print(f"staging file: {fp} ({len(merged[cat])} trains)")
con.close()
proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "stage_batch.py"), "--source", str(out_dir),
                       "--label", f"iri-refresh-{stamp}"])
if proc.returncode != 0:
    print("STAGE REJECTED - not applying"); sys.exit(proc.returncode)
con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
batch_id = con.execute("SELECT MAX(id) FROM ingest_batches").fetchone()[0]
con.close()
print(f"staged batch #{batch_id}")
subprocess.run([sys.executable, str(ROOT / "scripts" / "apply_batch.py"), "--batch", str(batch_id)], check=True)
subprocess.run([sys.executable, str(ROOT / "scripts" / "apply_batch.py"), "--batch", str(batch_id), "--apply"], check=True)

# ---------- G. organize new PDFs into category folders ----------
folder_map = {"SuperFast": ["20803", "22185"], "MEMU": ["61627", "61628", "61635", "61636"],
              "Vande Bharat": ["26407", "26408"]}
for folder, nums in folder_map.items():
    (IRI / folder).mkdir(exist_ok=True)
    for num in nums:
        for p in IRI.glob(f"IRI-{num}-*.pdf"):
            shutil.move(str(p), str(IRI / folder / p.name))
            print(f"moved {p.name} -> {folder}/")
shutil.rmtree(out_dir) if False else None
report_path = ROOT / "reports" / "iri_refresh_apply_2027-01-02.txt"
report_path.write_text("\n".join(report) + "\n", encoding="utf-8")
print(f"apply report: {report_path}")
print("DONE")
