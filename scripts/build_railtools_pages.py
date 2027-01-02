#!/usr/bin/env python3
"""Assemble the static data files needed by the RailTools GitHub Pages app."""
from __future__ import annotations

import argparse
import heapq
import json
import math
import re
from typing import Any
import shutil
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TRAIN_DATA = ROOT / "data" / "processed" / "Routes"
REFERENCE_DATA = ROOT / "data" / "reference"
PROCESSED_DATA = ROOT / "data" / "processed"
STATIONS_DATA = PROCESSED_DATA / "Stations"
STATION_DATA = STATIONS_DATA / "stations_letter-wise_data"
ENRICHMENT_CACHE = REFERENCE_DATA / "station_enrichment.json"
OVERRIDES_FILE = REFERENCE_DATA / "station_overrides.json"

DATAMEET_URL = "https://raw.githubusercontent.com/datameet/railways/master/stations.json"
WIKIDATA_SPARQL = "https://query.wikidata.org/sparql"

FILE_CATEGORIES = {
    "Amrit_Bharat.json": "Amrit Bharat",
    "Duronto.json": "Duronto",
    "Express_Mail.json": "Express/Mail",
    "Garib_Rath.json": "Garib Rath",
    "Humsafar.json": "Humsafar",
    "Jan_Shatabdi.json": "Jan Shatabdi",
    "Namo_Bharat.json": "Namo Bharat RRTS",
    "Passenger_Local.json": "Passenger/Local",
    "Rajdhani.json": "Rajdhani",
    "Shatabdi.json": "Shatabdi",
    "Superfast.json": "Superfast",
    "Suvidha.json": "Suvidha",
    "Vande_Bharat.json": "Vande Bharat",
}

LOCAL_CATEGORIES = {"Passenger/Local", "Namo Bharat RRTS"}
LOCAL_TRAIN_RE = re.compile(
    r"\b(MEMU|DEMU|EMU|MMTS|LOCAL|SUBURBAN|PASSENGER|RRTS)\b",
    re.IGNORECASE,
)

STATION_EXTRA_KEYS = (
    "zone", "division", "category", "station_type", "platforms", "name_hi",
    "elevation", "elevation_m", "lat", "latitude", "lng", "lon", "longitude",
    "address", "taluk", "pin", "pincode", "lines", "gauge", "tracks",
    "electrified", "contacts", "amenities", "nearby", "tips",
    "name_hi", "name_local", "local_name", "names", "local_lang",
)

ZONE_NAMES = {
    "CR": "Central Railway",
    "ECOR": "East Coast Railway",
    "ECR": "East Central Railway",
    "ER": "Eastern Railway",
    "KR": "Konkan Railway",
    "NCR": "North Central Railway",
    "NER": "North Eastern Railway",
    "NFR": "Northeast Frontier Railway",
    "NR": "Northern Railway",
    "NWR": "North Western Railway",
    "SCR": "South Central Railway",
    "SECR": "South East Central Railway",
    "SER": "South Eastern Railway",
    "SR": "Southern Railway",
    "SWR": "South Western Railway",
    "WCR": "West Central Railway",
    "WR": "Western Railway",
}

ZONE_BY_NAME = {name: code for code, name in ZONE_NAMES.items()}

# Renamed-station aliases: canonical code -> [old/alias codes]. Verified via
# identical enrichment coordinates, RailYatri station pages, and route-name
# evidence. Distinct neighbouring stations are deliberately NOT listed
# (e.g. LJN vs LKO Lucknow Jn/Charbagh, JHSA Jhansi A Cabin vs VGLJ Jhansi Jn).
STATION_ALIASES: dict[str, list[str]] = {
    "PRYJ": ["ALD"],          # Allahabad Jn -> Prayagraj Jn
    "MMCT": ["BCT"],          # Bombay Central -> Mumbai Central
    "CSMT": ["CSTM", "BB"],   # Bombay VT / CSTM -> CSMT
    "VGLJ": ["JHS"],          # Jhansi Jn -> Virangana Lakshmibai Jhansi Jn
    "AYC": ["FD"],            # Faizabad Jn -> Ayodhya Cantt
    "RKMP": ["HBJ"],          # Habibganj -> Rani Kamalapati
    "SHRN": ["BIH"],          # Bairagarh -> Sant Hirdaram Nagar
    "BSBS": ["MUV"],          # Manduadih -> Banaras
    "DAS": ["DASF"], "DGTB": ["DKGN"], "DNW": ["DNWF"], "DHWN": ["DNWN"],
    "HBSH": ["HSB"], "PJPI": ["PJPT"], "SFM": ["SFMU"], "UJJN": ["UJN"],
    "SUCH": ["HUCH"], "JIGT": ["JRGT"], "JPDR": ["JPRD"], "PBH": ["MBDP"],
    "NKE": ["NRKG"], "NO": ["NOLI"], "PIRN": ["PPRN"], "SPRU": ["SRPU"],
    "UMN": ["UMNF"], "DHO": ["DHOA"], "JBP": ["JBPN"], "JDN": ["JDNM"],
    "KYSB": ["KYSD"], "KQU": ["KQLS"], "LMG": ["LMGF"], "MDJN": ["MD"],
    "MYG": ["MYGL"], "RGB": ["RGBD"], "SGUJ": ["SGUD"], "SRNK": ["SRN"],
}
ALIAS_TO_CANONICAL: dict[str, str] = {
    alias: canon for canon, aliases in STATION_ALIASES.items() for alias in aliases
}

# The source station master does not carry Hindi names. Keep only verified
# nameboard text supplied with the station reference; do not transliterate guesses.
HINDI_NAME_OVERRIDES = {
    "ABE": "अम्बिकेश्वर",
}

GRADE_NEARBY_RADII = {
    "A+": 300,
    "A": 250,
    "B": 200,
    "C": 150,
    "D": 100,
    "E": 50,
}
GRADE_NEARBY_LIMIT = 5

def is_long_distance_train(name: object, category: object) -> bool:
    """Exclude commuter/local services from the station-grade train count."""
    label = f"{name or ''} {category or ''}"
    return not re.search(
        r"\b(PASSENGER|MEMU|DEMU|EMU|SUBURBAN|LOCAL|RRTS|METRO|SHUTTLE)\b",
        label,
        re.IGNORECASE,
    )


def station_grade(unique_long_distance: int) -> str:
    """RAILCLI estimate using the published weekly unique-train grade bands."""
    if unique_long_distance > 200:
        return "A+"
    if unique_long_distance >= 100:
        return "A"
    if unique_long_distance >= 50:
        return "B"
    if unique_long_distance >= 20:
        return "C"
    if unique_long_distance >= 2:
        return "D"
    if unique_long_distance >= 1:
        return "E"
    return "O"

TRAIN_EXTRA_KEYS = (
    "zone", "division", "run_days", "days", "days_of_run", "rake_type",
    "traction", "pantry", "ecatering", "rsa", "return_train", "pair_train",
    "coaches", "coach_composition", "amenities", "loco_reversals",
    "typical_platforms", "halt_notes", "effective_from", "tips",
)

GRADE_RADII_KM = (
    ("A+", 300.0),
    ("A", 250.0),
    ("B", 200.0),
    ("C", 150.0),
    ("D", 100.0),
    ("E", 50.0),
)
GRADE_RANK = {"A+": 6, "A": 5, "B": 4, "C": 3, "D": 2, "E": 1, "O": 0}

STATE_LANG = {
    "andhra pradesh": "te",
    "arunachal pradesh": "en",
    "assam": "as",
    "bihar": "hi",
    "chhattisgarh": "hi",
    "goa": "gom",
    "gujarat": "gu",
    "haryana": "hi",
    "himachal pradesh": "hi",
    "jharkhand": "hi",
    "karnataka": "kn",
    "kerala": "ml",
    "madhya pradesh": "hi",
    "maharashtra": "mr",
    "manipur": "mni",
    "meghalaya": "en",
    "mizoram": "lus",
    "nagaland": "en",
    "odisha": "or",
    "orissa": "or",
    "punjab": "pa",
    "rajasthan": "hi",
    "sikkim": "ne",
    "tamil nadu": "ta",
    "telangana": "te",
    "tripura": "bn",
    "uttar pradesh": "hi",
    "uttarakhand": "hi",
    "west bengal": "bn",
    "andaman and nicobar islands": "hi",
    "chandigarh": "en",
    "dadra and nagar haveli and daman and diu": "gu",
    "delhi": "hi",
    "nct of delhi": "hi",
    "new delhi": "hi",
    "jammu and kashmir": "ur",
    "ladakh": "hi",
    "lakshadweep": "ml",
    "puducherry": "ta",
    "pondicherry": "ta",
}

TIME_RE = re.compile(
    r"^\s*(\d{1,2}):(\d{2})(?::\d{2})?(?:\s*\(\s*Day\s*(\d+)\s*\))?\s*$",
    re.IGNORECASE,
)
JN_RE = re.compile(r"\b(JN|JUNCTION)\b", re.IGNORECASE)
WIKI_SUFFIX_RE = re.compile(
    r"\s*(रेलवे स्टेशन|रेल्वे स्थानक|రైల్వే స్టేషన్|தொடர்வண்டி நிலையம்|"
    r"ரயில் நிலையம்|ರೈಲು ನಿಲ್ದಾಣ|റെയിൽവേ സ്റ്റേഷൻ|রেলওয়ে স্টেশন|"
    r"রেল স্টেশন|રેલવે સ્ટેશન|ରେଳ ଷ୍ଟେସନ|ਰੇਲਵੇ ਸਟੇਸ਼ਨ|ریلوے اسٹیشن)$"
)

SPARQL_QUERY = """
SELECT ?code ?coord ?platforms ?lang ?label WHERE {
  ?item wdt:P5696 ?code .
  OPTIONAL { ?item wdt:P625 ?coord . }
  OPTIONAL { ?item wdt:P1103 ?platforms . }
  OPTIONAL {
    ?item rdfs:label ?label .
    BIND(LANG(?label) AS ?lang)
    FILTER(?lang IN ("hi","te","ta","kn","ml","bn","as","or","gu","mr","pa","ur","ne","gom"))
  }
}
"""


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )


def norm_key(raw: object) -> str:
    text = str(raw or "").replace("&", "and")
    return re.sub(r"\s+", " ", re.sub(r"[.,()-]", " ", text)).strip().lower()


def resolve_state_lang(state: str, district: str = "") -> str:
    s_key = norm_key(state)
    d_key = norm_key(district)
    if s_key in ("puducherry", "pondicherry"):
        if "yanam" in d_key:
            return "te"
        if "mahe" in d_key or "mahé" in d_key:
            return "ml"
        return "ta"
    return STATE_LANG.get(s_key, "hi")


def grade_from_weekly(count: int) -> str:
    if count > 200:
        return "A+"
    if count >= 100:
        return "A"
    if count >= 50:
        return "B"
    if count >= 20:
        return "C"
    if count >= 2:
        return "D"
    if count >= 1:
        return "E"
    return "O"


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * r * math.asin(math.sqrt(a))


def parse_opt_float(raw: object) -> float | None:
    if raw in (None, ""):
        return None
    try:
        val = float(str(raw).replace(",", "").strip())
        return val if math.isfinite(val) else None
    except (TypeError, ValueError):
        return None


def parse_opt_int(raw: object) -> int | None:
    if raw in (None, ""):
        return None
    try:
        return int(float(str(raw).strip()))
    except (TypeError, ValueError):
        return None


def extract_lat_lng(primary: dict, fallback: dict) -> tuple[float | None, float | None]:
    lat = parse_opt_float(primary.get("lat") if primary.get("lat") is not None else primary.get("latitude"))
    lng = parse_opt_float(
        primary.get("lng")
        if primary.get("lng") is not None
        else primary.get("lon")
        if primary.get("lon") is not None
        else primary.get("longitude")
    )
    if lat is None:
        lat = parse_opt_float(fallback.get("lat"))
    if lng is None:
        lng = parse_opt_float(fallback.get("lng"))
    if lat is not None and lng is not None and (-90 <= lat <= 90) and (-180 <= lng <= 180):
        return lat, lng
    return None, None


def fetch_external_enrichment(cache_path: Path) -> dict[str, dict]:
    """Download open DataMeet + Wikidata metadata once into reference cache."""
    existing: dict[str, dict] = {}
    if cache_path.exists():
        raw = read_json(cache_path)
        if isinstance(raw, dict):
            existing = raw

    enriched: dict[str, dict] = defaultdict(lambda: {"names": {}})
    for code, rec in existing.items():
        enriched[code] = {**rec, "names": dict(rec.get("names") or {})}

    # 1. DataMeet GeoJSON: zone, state, coordinates
    print("Fetching DataMeet stations.json...")
    req = urllib.request.Request(DATAMEET_URL, headers={"User-Agent": "railtools-builder/1.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        dm = json.loads(resp.read().decode("utf-8"))
    for feat in dm.get("features", []):
        props = feat.get("properties") or {}
        code = str(props.get("code") or "").strip().upper()
        if not code:
            continue
        rec = enriched[code]
        if props.get("zone"):
            rec["zone"] = str(props["zone"]).strip()
        if props.get("state") and not rec.get("state"):
            rec["state"] = str(props["state"]).strip()
        coords = (feat.get("geometry") or {}).get("coordinates")
        if isinstance(coords, list) and len(coords) == 2:
            lng, lat = parse_opt_float(coords[0]), parse_opt_float(coords[1])
            if lat is not None and lng is not None:
                rec["lat"], rec["lng"] = lat, lng

    # 2. Wikidata SPARQL: native station names, platform counts, missing coordinates
    print("Fetching Wikidata station labels & platforms...")
    url = f"{WIKIDATA_SPARQL}?format=json&query={urllib.parse.quote(SPARQL_QUERY)}"
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/sparql-results+json",
            "User-Agent": "railtools-builder/1.0",
        },
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        wd = json.loads(resp.read().decode("utf-8"))
    for row in wd.get("results", {}).get("bindings", []):
        code = row.get("code", {}).get("value", "").strip().upper()
        if not code:
            continue
        rec = enriched[code]
        if "platforms" in row and rec.get("platforms") is None:
            pf = parse_opt_int(row["platforms"].get("value"))
            if pf is not None and pf > 0:
                rec["platforms"] = pf
        if "coord" in row and rec.get("lat") is None:
            m = re.match(r"Point\(([-\d.]+)\s+([-\d.]+)\)", row["coord"].get("value", ""))
            if m:
                rec["lng"], rec["lat"] = float(m.group(1)), float(m.group(2))
        lang = row.get("lang", {}).get("value")
        label = WIKI_SUFFIX_RE.sub("", row.get("label", {}).get("value", "").strip()).strip()
        if lang and label:
            rec["names"][lang] = label

    out = {k: v for k, v in sorted(enriched.items())}
    write_json(cache_path, out)
    print(f"Saved {len(out)} enriched stations to {cache_path}")
    return out


def fill_missing_transliterations(
    stations_list: list[tuple[str, str, str, str]],
    enrichment: dict[str, dict],
    cache_path: Path,
) -> dict[str, dict]:
    """Optionally fill missing Hindi/state-language names using ai4bharat-transliteration."""
    try:
        from ai4bharat.transliteration import XlitEngine  # type: ignore
    except ImportError:
        print(
            "Skipping --transliterate: install with `pip install ai4bharat-transliteration` "
            "to auto-generate missing native station names."
        )
        return enrichment

    # Map ISO codes to XlitEngine language codes
    xlit_supported = {"hi", "te", "ta", "kn", "ml", "bn", "as", "or", "gu", "mr", "pa", "ur", "ne", "gom", "mni"}
    missing_by_lang: dict[str, list[tuple[str, str]]] = defaultdict(list)

    def clean_english(name: str) -> str:
        text = re.sub(r"\bJn\.?\b", "Junction", name, flags=re.IGNORECASE)
        text = re.sub(r"\bRd\.?\b", "Road", text, flags=re.IGNORECASE)
        text = re.sub(r"\bCantt\.?\b", "Cantonment", text, flags=re.IGNORECASE)
        return re.sub(r"\s+", " ", text).strip()

    for code, name, district, state in stations_list:
        rec = enrichment.setdefault(code, {"names": {}})
        names = rec.setdefault("names", {})
        if not names.get("hi"):
            missing_by_lang["hi"].append((code, clean_english(name)))
        lang = resolve_state_lang(state, district)
        if lang not in ("hi", "en") and lang in xlit_supported and not names.get(lang):
            missing_by_lang[lang].append((code, clean_english(name)))

    changed = 0
    for lang, items in missing_by_lang.items():
        if not items:
            continue
        print(f"Transliterating {len(items)} missing '{lang}' station names...")
        engine = XlitEngine(lang, beam_width=4, rescore=True)
        for code, eng in items:
            try:
                res = engine.translit_sentence(eng)
                text = res.get(lang) if isinstance(res, dict) else str(res)
                if text and text.strip():
                    enrichment[code]["names"][lang] = text.strip()
                    changed += 1
            except Exception:
                continue

    if changed:
        write_json(cache_path, {k: v for k, v in sorted(enrichment.items())})
        print(f"Added {changed} transliterated names to {cache_path}")
    return enrichment


def parse_time(raw: object) -> tuple[int, int | None] | None:
    """Return (minutes_since_midnight, explicit_day_or_None)."""
    if raw is None:
        return None
    m = TIME_RE.fullmatch(str(raw))
    if not m:
        return None
    hh, mm = int(m.group(1)), int(m.group(2))
    day = int(m.group(3)) if m.group(3) else None
    if 0 <= hh <= 23 and 0 <= mm <= 59 and (day is None or day >= 1):
        return hh * 60 + mm, day
    return None


def parse_hhmm(raw: object) -> int | None:
    parsed = parse_time(raw)
    return parsed[0] if parsed else None


def clean_clock(raw: object) -> str:
    parsed = parse_time(raw)
    if not parsed:
        return str(raw or "").strip()
    mins = parsed[0]
    return f"{mins // 60:02d}:{mins % 60:02d}"


def resolve_abs(
    parsed: tuple[int, int | None] | None,
    day_base: int,
    ref_abs: int | None,
) -> tuple[int | None, int]:
    if parsed is None:
        return None, day_base
    clock, explicit_day = parsed
    if explicit_day is not None:
        base = (explicit_day - 1) * 1440
        return base + clock, max(day_base, base)
    cand = day_base + clock
    if ref_abs is not None:
        while cand < ref_abs - 5:
            day_base += 1440
            cand += 1440
        cand = max(cand, ref_abs)
    return cand, day_base


def to_float(raw: object) -> float:
    try:
        return float(str(raw).replace(",", "").strip())
    except (TypeError, ValueError):
        return 0.0


def to_int_number(number: str) -> int | None:
    return int(number) if number.isdigit() else None


def compute_halt(arrival: object, departure: object) -> int | None:
    arr = parse_time(arrival)
    dep = parse_time(departure)
    if arr is None or dep is None:
        return None
    if arr[1] is not None and dep[1] is not None:
        diff = (dep[1] - arr[1]) * 1440 + (dep[0] - arr[0])
        return diff if 0 <= diff <= 720 else None
    diff = (dep[0] - arr[0]) % 1440
    return diff if diff <= 720 else None


def pick_extra(record: dict, keys: tuple[str, ...]) -> dict:
    out: dict = {}
    for key in keys:
        val = record.get(key)
        if val not in (None, "", [], {}):
            out[key] = val
    return out


def analyze_route(route: list[dict]) -> dict:
    """Compute day offsets, leg distance/speed, halts, and summary KPIs."""
    if not route:
        return {
            "summary": {
                "stops": 0, "halts": 0, "total_km": 0.0,
                "dur_min": None, "run_min": None, "halt_min": 0,
                "avg_kmh": None, "day_span": 1, "day_stops": 0, "night_stops": 0,
            },
            "days": [],
            "halts": [],
            "legs": [],
            "fastest_leg": None,
            "slowest_leg": None,
            "longest_halts": [],
        }

    days: list[int] = []
    halts: list[int | None] = []
    legs: list[list] = []
    halt_records: list[dict] = []
    leg_candidates: list[dict] = []

    day_base = 0
    prev_abs: int | None = None
    prev_dep_abs: int | None = None
    prev_km = to_float(route[0].get("distance_km"))
    first_km = prev_km
    start_abs: int | None = None
    end_abs: int | None = None
    day_stops = 0
    night_stops = 0
    total_halt_min = 0

    for idx, stop in enumerate(route):
        am_parsed = parse_time(stop.get("arrival"))
        dm_parsed = parse_time(stop.get("departure"))
        cur_km = to_float(stop.get("distance_km"))

        if idx == 0:
            arr_abs, day_base = resolve_abs(am_parsed, day_base, None)
            dep_abs, day_base = resolve_abs(dm_parsed, day_base, arr_abs)
            start_abs = dep_abs if dep_abs is not None else arr_abs
            ref_day_abs = start_abs
            halts.append(None)
        else:
            arr_abs, day_base = resolve_abs(am_parsed, day_base, prev_abs)
            ref_for_dep = arr_abs if arr_abs is not None else prev_abs
            dep_abs, day_base = resolve_abs(dm_parsed, day_base, ref_for_dep)

            leg_km = round(cur_km - prev_km, 1) if cur_km >= prev_km else 0.0
            arr_for_leg = arr_abs if arr_abs is not None else dep_abs
            leg_min = (
                (arr_for_leg - prev_dep_abs)
                if (arr_for_leg is not None and prev_dep_abs is not None and arr_for_leg > prev_dep_abs)
                else None
            )
            leg_kmh = (
                round(leg_km / (leg_min / 60.0), 1)
                if (leg_min and leg_km > 0)
                else None
            )
            legs.append([leg_km, leg_min, leg_kmh])

            if (
                leg_km >= 3.0
                and leg_min is not None
                and leg_min >= 3
                and leg_kmh is not None
                and 5.0 <= leg_kmh <= 180.0
            ):
                prev_stop = route[idx - 1]
                leg_candidates.append({
                    "from": str(prev_stop.get("station_code", "")).strip().upper(),
                    "to": str(stop.get("station_code", "")).strip().upper(),
                    "km": leg_km,
                    "min": leg_min,
                    "kmh": leg_kmh,
                })

            stop_halt: int | None = None
            if idx < len(route) - 1 and arr_abs is not None and dep_abs is not None:
                h = dep_abs - arr_abs
                if 0 <= h <= 720:
                    stop_halt = h
                    total_halt_min += h
                    if h > 0:
                        halt_records.append({
                            "code": str(stop.get("station_code", "")).strip().upper(),
                            "name": stop.get("station_name", ""),
                            "min": h,
                            "arr": clean_clock(stop.get("arrival", "")),
                            "dep": clean_clock(stop.get("departure", "")),
                        })
            halts.append(stop_halt)
            ref_day_abs = arr_abs if arr_abs is not None else dep_abs

        if ref_day_abs is not None:
            days.append((ref_day_abs // 1440) + 1)
            clock = ref_day_abs % 1440
            if 360 <= clock < 1320:
                day_stops += 1
            else:
                night_stops += 1
        else:
            days.append(days[-1] if days else 1)

        if idx == len(route) - 1:
            end_abs = arr_abs if arr_abs is not None else dep_abs

        step_abs = dep_abs if dep_abs is not None else arr_abs
        if step_abs is not None:
            prev_abs = step_abs
            prev_dep_abs = step_abs
        if cur_km >= prev_km:
            prev_km = cur_km

    total_km = round(max(0.0, prev_km - first_km), 1)
    dur_min = (
        (end_abs - start_abs)
        if (start_abs is not None and end_abs is not None and end_abs > start_abs)
        else None
    )
    run_min = (dur_min - total_halt_min) if (dur_min is not None and dur_min >= total_halt_min) else None
    avg_kmh = round(total_km / (dur_min / 60.0), 1) if (dur_min and total_km > 0) else None

    fastest_leg = max(leg_candidates, key=lambda x: x["kmh"]) if leg_candidates else None
    slowest_leg = min(leg_candidates, key=lambda x: x["kmh"]) if leg_candidates else None
    longest_halts = sorted(halt_records, key=lambda x: (-x["min"], x["code"]))[:5]

    return {
        "summary": {
            "stops": len(route),
            "halts": max(0, len(route) - 2),
            "total_km": total_km,
            "dur_min": dur_min,
            "run_min": run_min,
            "halt_min": total_halt_min,
            "avg_kmh": avg_kmh,
            "day_span": max(days) if days else 1,
            "day_stops": day_stops,
            "night_stops": night_stops,
        },
        "days": days,
        "halts": halts,
        "legs": legs,
        "fastest_leg": fastest_leg,
        "slowest_leg": slowest_leg,
        "longest_halts": longest_halts,
    }


def build_train_info(output_dir: Path, summaries: dict[str, dict]) -> None:
    """Write data/train-info/<first 2 digits>.json with derived telemetry & pairs."""
    by_od: dict[tuple[str, str], list[str]] = defaultdict(list)
    for number, item in summaries.items():
        if item["first"] and item["last"]:
            by_od[(item["first"], item["last"])].append(number)

    shards: dict[str, dict[str, dict]] = {}
    for number, item in summaries.items():
        src, dst = item["first"], item["last"]
        n_val = to_int_number(number)

        pair_number: str | None = None
        if src and dst and src != dst and n_val is not None:
            candidates = []
            for cand in by_od.get((dst, src), []):
                if cand == number:
                    continue
                c_val = to_int_number(cand)
                if c_val is None:
                    continue
                diff = abs(n_val - c_val)
                same_cat = summaries[cand]["category"] == item["category"]
                if diff == 1:
                    candidates.append((0 if same_cat else 1, diff, cand))
                elif diff == 2 and same_cat:
                    candidates.append((2, diff, cand))
            if candidates:
                candidates.sort()
                pair_number = candidates[0][2]

        alts = []
        if src and dst:
            same_od = [cand for cand in by_od.get((src, dst), []) if cand != number]
            same_od.sort(key=lambda c: (
                summaries[c]["analysis"]["summary"]["dur_min"] or 999999,
                c,
            ))
            for cand in same_od[:8]:
                s = summaries[cand]
                alts.append([
                    cand,
                    s["name"],
                    s["category"],
                    s["dep"],
                    s["arr"],
                    s["analysis"]["summary"]["dur_min"],
                ])

        payload: dict = {
            **item["analysis"],
            "first": src,
            "last": dst,
            "dep": item["dep"],
            "arr": item["arr"],
            "pair": pair_number,
            "alts": alts,
        }
        if item["extra"]:
            payload["extra"] = item["extra"]

        shard = number[:2] if len(number) >= 2 else number
        shards.setdefault(shard, {})[number] = payload

    for shard, trains in shards.items():
        write_json(output_dir / "data" / "train-info" / f"{shard}.json", trains)


def build_stations(
    output_dir: Path,
    stops: dict[str, dict[str, list]],
    route_names: dict[str, str],
    train_meta: dict[str, tuple[str, str]],
    adj_map: dict[str, dict[str, list]],
    enrichment: dict[str, dict],
    overrides: dict[str, dict],
    do_transliterate: bool = False,
) -> None:
    """Write station-index.json, stations/<shard>.json, and station-info/<shard>.json."""
    meta: dict[str, dict] = {}
    for path in sorted(STATION_DATA.glob("stations_*.json")):
        for row in read_json(path):
            meta[str(row.get("code", "")).strip().upper()] = row

    # Supplement the station master with the existing zone/division dataset.
    # The latter is keyed by railway zone code and also contains ABE → NCR/Jhansi.
    zone_data_path = STATIONS_DATA / "stations_with_zone.json"
    if zone_data_path.exists():
        zone_data = read_json(zone_data_path)
        for zone_code, rows in zone_data.items():
            zone_name = ZONE_NAMES.get(zone_code)
            if not zone_name:
                continue
            for row in rows:
                code = str(row.get("code", "")).strip().upper()
                if not code:
                    continue
                record = meta.setdefault(code, {})
                record.setdefault("name", row.get("name", ""))
                record.setdefault("state", row.get("state", ""))
                record["zone"] = zone_name
                if row.get("division"):
                    record["division"] = row["division"]

    # Supplement from the enriched station master (zone/division/state),
    # fill-only: letter-wise shards predate several enrichment passes.
    master_path = STATIONS_DATA / "stations_master.json"
    if master_path.exists():
        master_lookup = read_json(master_path).get("code_lookup") or {}
        for code, rec in master_lookup.items():
            record = meta.setdefault(code, {})
            if not record.get("zone") and rec.get("zone"):
                record["zone"] = ZONE_NAMES.get(str(rec["zone"]).strip(), rec["zone"])
            if not record.get("division") and rec.get("division"):
                record["division"] = rec["division"]
            if not record.get("state") and rec.get("state"):
                record["state"] = rec["state"]
            if not record.get("district") and rec.get("district"):
                record["district"] = rec["district"]
            if not record.get("station_type") and rec.get("station_type"):
                record["station_type"] = rec["station_type"]

    for code, hindi_name in HINDI_NAME_OVERRIDES.items():
        meta.setdefault(code, {})["name_hi"] = hindi_name

    # Merge renamed-station aliases into canonical codes: timetable entries
    # move to the canonical station (deduped by train number) and alias
    # master fields fill gaps on the canonical record.
    for alias, canon in ALIAS_TO_CANONICAL.items():
        if alias in stops:
            alias_stops = stops.pop(alias)
            target_stops = stops.setdefault(canon, {})
            for _num, _entry in alias_stops.items():
                target_stops.setdefault(_num, _entry)
        if alias in meta:
            target_meta = meta.setdefault(canon, {})
            for _k, _v in meta[alias].items():
                target_meta.setdefault(_k, _v)

    # Infer zone from state for stations missing one: the majority zone among
    # known stations in the same state (covers the "Unknown" bucket in
    # stations_with_zone.json and missing Konkan Railway rows).
    state_zone_infer: dict[str, str] = {}
    _state_zone_counts: dict[str, Counter] = defaultdict(Counter)
    for _rec in meta.values():
        _state = norm_key(_rec.get("state") or "")
        _zone = str(_rec.get("zone") or "").strip()
        if _state and _zone:
            _state_zone_counts[_state][_zone] += 1
    for _state, _counts in _state_zone_counts.items():
        _zone, _n = _counts.most_common(1)[0]
        if _n >= 3 and _n / sum(_counts.values()) >= 0.8:
            state_zone_infer[_state] = _zone

    # District -> majority zone (districts sit inside one zone far more often
    # than states do); used when the state-level inference abstains.
    district_zone_infer: dict[str, str] = {}
    _district_zone_counts: dict[str, Counter] = defaultdict(Counter)
    for _rec in meta.values():
        _district = norm_key(_rec.get("district") or "")
        _zone = str(_rec.get("zone") or "").strip()
        if _district and _zone:
            _district_zone_counts[_district][_zone] += 1
    for _district, _counts in _district_zone_counts.items():
        _zone, _n = _counts.most_common(1)[0]
        if _n >= 3 and _n / sum(_counts.values()) >= 0.8:
            district_zone_infer[_district] = _zone

    def st_name(code: str) -> str:
        return meta.get(code, {}).get("name") or route_names.get(code, code)

    codes = sorted((set(stops) | set(meta)) - set(ALIAS_TO_CANONICAL))

    if do_transliterate:
        st_tuples = [
            (
                code,
                st_name(code),
                str(meta.get(code, {}).get("district", "") or "").strip(),
                str(
                    meta.get(code, {}).get("state", "")
                    or enrichment.get(code, {}).get("state", "")
                    or ""
                ).strip(),
            )
            for code in codes
        ]
        enrichment = fill_missing_transliterations(st_tuples, enrichment, ENRICHMENT_CACHE)

    index: list[list] = []
    shards: dict[str, dict[str, list]] = {}
    info_by_code: dict[str, dict] = {}
    geo_records: dict[str, dict] = {}
    by_grade: dict[str, list[dict]] = defaultdict(list)
    by_district: dict[tuple[str, str], list[dict]] = defaultdict(list)

    # Keep the full station master searchable, including stations with no
    # timetable records in the local dataset (for example, small halt stations),
    # while resolving name/district/state/zone/platforms/geo from the
    # enrichment + overrides layers.
    for code in codes:
        info = meta.get(code, {})
        ext = enrichment.get(code, {})
        ovr = overrides.get(code, {})
        name = str(ovr.get("name") or st_name(code)).strip()
        district = str(ovr.get("district") or info.get("district") or "").strip()
        state = str(ovr.get("state") or info.get("state") or ext.get("state") or "").strip()
        zone = str(
            ovr.get("zone") or info.get("zone") or ext.get("zone")
            or district_zone_infer.get(norm_key(district), "")
            or state_zone_infer.get(norm_key(state), "")
        ).strip()
        platforms = parse_opt_int(
            ovr.get("platforms")
            if ovr.get("platforms") is not None
            else info.get("platforms")
            if info.get("platforms") is not None
            else ext.get("platforms")
        )
        lat, lng = extract_lat_lng({**info, **ovr}, ext)

        entries = list(stops.get(code, {}).values())
        index.append([
            code, name, district, state, len(entries),
            round(lat, 4) if lat is not None else None,
            round(lng, 4) if lng is not None else None,
            str(info.get("station_type") or "").strip(),
        ])
        shard = code[:2] if len(code) >= 2 else code
        shards.setdefault(shard, {})[code] = entries

        originating = 0
        terminating = 0
        through = 0
        weekly_ld_trains = 0
        arr_h = [0] * 24
        dep_h = [0] * 24
        day_trains = 0
        night_trains = 0
        long_distance_numbers: set[str] = set()
        cat_counts: Counter[str] = Counter()
        from_counts: Counter[str] = Counter()
        to_counts: Counter[str] = Counter()
        halts: list[tuple[int, str, str, str, str]] = []
        dep_times: list[tuple[int, str, str]] = []

        for number, arrival, departure, first_code, last_code in entries:
            t_name, t_cat = train_meta.get(number, ("", "Other"))
            cat_counts[t_cat] += 1
            if is_long_distance_train(t_name, t_cat):
                long_distance_numbers.add(str(number))

            if t_cat not in LOCAL_CATEGORIES and not LOCAL_TRAIN_RE.search(t_name):
                weekly_ld_trains += 1

            is_orig = first_code == code
            is_term = last_code == code
            if is_orig:
                originating += 1
            if is_term:
                terminating += 1
            if not is_orig and not is_term:
                through += 1

            if first_code and first_code != code:
                from_counts[first_code] += 1
            if last_code and last_code != code:
                to_counts[last_code] += 1

            am = parse_hhmm(arrival)
            dm = parse_hhmm(departure)
            if am is not None:
                arr_h[am // 60] += 1
            if dm is not None:
                dep_h[dm // 60] += 1
                dep_times.append((dm, number, clean_clock(departure)))

            ref = dm if dm is not None else am
            if ref is not None:
                if 360 <= ref < 1320:
                    day_trains += 1
                else:
                    night_trains += 1

            if not is_orig and not is_term:
                h = compute_halt(arrival, departure)
                if h is not None:
                    halts.append((h, number, t_name, clean_clock(arrival), clean_clock(departure)))

        total = len(entries)
        weekly_unique_long_distance = len(long_distance_numbers)
        grade = station_grade(weekly_unique_long_distance)
        if total == 0:
            inferred_type = "No timetable records"
        elif (originating == total and total > 0) or (terminating == total and total > 0):
            inferred_type = "Terminal"
        elif JN_RE.search(name):
            inferred_type = "Junction"
        else:
            inferred_type = "Regular"

        combined_h = [arr_h[i] + dep_h[i] for i in range(24)]
        busiest_hour = max(range(24), key=lambda i: combined_h[i]) if max(combined_h) > 0 else None

        halt_mins = [h[0] for h in halts]
        longest_halts = [
            {"n": n, "name": tn, "min": hm, "arr": arr, "dep": dep}
            for hm, n, tn, arr, dep in sorted(halts, key=lambda x: (-x[0], x[1]))[:5]
        ]

        adj_rows = []
        for nbr, (cnt, min_km) in adj_map.get(code, {}).items():
            adj_rows.append((min_km if min_km is not None else 999999.0, -cnt, nbr, min_km, cnt))
        adj_rows.sort()
        adj = [
            {"code": nbr, "name": st_name(nbr), "km": min_km, "trains": cnt}
            for _, _, nbr, min_km, cnt in adj_rows[:12]
        ]

        top_from = [
            {"code": c, "name": st_name(c), "trains": cnt}
            for c, cnt in from_counts.most_common(6)
        ]
        top_to = [
            {"code": c, "name": st_name(c), "trains": cnt}
            for c, cnt in to_counts.most_common(6)
        ]

        # Resolve native board names with strict Hindi deduplication
        local_lang = str(ovr.get("local_lang") or resolve_state_lang(state, district)).strip().lower()
        names_bag: dict[str, str] = {}
        for src_bag in (ext.get("names"), info.get("names"), ovr.get("names")):
            if isinstance(src_bag, dict):
                for k, v in src_bag.items():
                    if v and str(v).strip():
                        names_bag[str(k).strip().lower()] = str(v).strip()

        name_hi = str(
            ovr.get("name_hi")
            or info.get("name_hi")
            or names_bag.get("hi")
            or ""
        ).strip()

        name_local = ""
        if local_lang not in ("hi", "en"):
            cand_local = str(
                ovr.get("name_local")
                or info.get("name_local")
                or info.get("local_name")
                or names_bag.get(local_lang)
                or (names_bag.get("kok") if local_lang == "gom" else "")
                or ""
            ).strip()
            if cand_local and norm_key(cand_local) != norm_key(name_hi) and norm_key(cand_local) != norm_key(name):
                name_local = cand_local

        grade = str(ovr.get("grade") or grade).strip().upper()

        dep_times.sort()
        station_info: dict = {
            "code": code,
            "name": name,
            "district": district,
            "state": state,
            "zone": zone,
            "grade": grade,
            "weekly_unique_trains": weekly_ld_trains,
            "local_lang": local_lang,
            "total": total,
            "weekly_unique_long_distance": weekly_unique_long_distance,
            "grade_basis": "Unique long-distance train numbers in the local timetable dataset; each train is counted once.",
            "originating": originating,
            "terminating": terminating,
            "through": through,
            "type": inferred_type,
            "cat": dict(cat_counts.most_common()),
            "arr_h": arr_h,
            "dep_h": dep_h,
            "busiest_hour": busiest_hour,
            "day": day_trains,
            "night": night_trains,
            "first_dep": [dep_times[0][1], dep_times[0][2]] if dep_times else None,
            "last_dep": [dep_times[-1][1], dep_times[-1][2]] if dep_times else None,
            "halts": {
                "count": len(halt_mins),
                "avg_min": round(sum(halt_mins) / len(halt_mins), 1) if halt_mins else None,
                "min_min": min(halt_mins) if halt_mins else None,
                "max_min": max(halt_mins) if halt_mins else None,
                "longest": longest_halts,
            },
            "adj": adj,
            "top_from": top_from,
            "top_to": top_to,
        }
        if platforms is not None:
            station_info["platforms"] = platforms
        division = str(info.get("division") or "").strip()
        if division:
            station_info["division"] = division
        if name_hi:
            station_info["name_hi"] = name_hi
        if name_local:
            station_info["name_local"] = name_local
        if names_bag:
            station_info["names"] = names_bag

        extra = pick_extra(info, STATION_EXTRA_KEYS)
        if extra:
            station_info["extra"] = extra

        info_by_code[code] = station_info
        geo_rec = {
            "code": code,
            "name": name,
            "district": district,
            "state": state,
            "grade": grade,
            "weekly": weekly_ld_trains,
            "total": total,
            "lat": lat,
            "lng": lng,
        }
        geo_records[code] = geo_rec
        if lat is not None and lng is not None:
            by_grade[grade].append(geo_rec)
        if district:
            by_district[(norm_key(state), norm_key(district))].append(geo_rec)

    # Pass 2: compute nearest_by_grade (Haversine) + district_top and write 2-char shards
    info_shards: dict[str, dict[str, dict]] = {}
    for code in codes:
        st = geo_records[code]
        payload = info_by_code[code]
        lat1, lng1 = st["lat"], st["lng"]

        if lat1 is not None and lng1 is not None:
            nearest: dict[str, list] = {}
            for g, max_km in GRADE_RADII_KM:
                deg_box = max_km / 100.0
                cands: list[tuple[float, dict]] = []
                for other in by_grade.get(g, ()):
                    if other["code"] == code:
                        continue
                    if abs(other["lat"] - lat1) > deg_box or abs(other["lng"] - lng1) > deg_box:
                        continue
                    d = haversine_km(lat1, lng1, other["lat"], other["lng"])
                    if d <= max_km:
                        cands.append((d, other))
                if cands:
                    cands.sort(key=lambda x: x[0])
                    nearest[g] = [
                        [o["code"], o["name"], o["district"], o["state"], round(d)]
                        for d, o in cands[:5]
                    ]
            if nearest:
                payload["nearest_by_grade"] = nearest

        if st["district"]:
            peers = by_district.get((norm_key(st["state"]), norm_key(st["district"])), [])
            peers_sorted = sorted(
                peers,
                key=lambda o: (-GRADE_RANK.get(o["grade"], 0), -o["weekly"], -o["total"], o["code"]),
            )[:10]
            district_top = []
            for o in peers_sorted:
                if o["code"] == code:
                    dist_val = 0
                elif lat1 is not None and lng1 is not None and o["lat"] is not None and o["lng"] is not None:
                    dist_val = round(haversine_km(lat1, lng1, o["lat"], o["lng"]))
                else:
                    dist_val = None
                district_top.append([o["code"], o["name"], o["grade"], dist_val])
            if district_top:
                payload["district_top"] = district_top

        shard = code[:2] if len(code) >= 2 else code
        info_shards.setdefault(shard, {})[code] = payload

    # Build nearest stations by grade using shortest distances over the local
    # timetable's adjacent-stop graph. These are rail-network estimates, not
    # straight-line or road distances.
    grade_by_code: dict[str, str] = {}
    for shard, infos in info_shards.items():
        for code, info in infos.items():
            grade_by_code[code] = str(info.get("grade", "O"))

    station_lookup: dict[str, dict] = {}
    for code in sorted(set(stops) | set(meta)):
        info = meta.get(code, {})
        station_lookup[code] = {
            "code": code,
            "name": st_name(code),
            "district": info.get("district", ""),
            "state": info.get("state", ""),
        }

    for origin in sorted(station_lookup):
        origin_shard = origin[:2] if len(origin) >= 2 else origin
        origin_info = info_shards.get(origin_shard, {}).get(origin)
        if origin_info is None:
            continue

        nearest = {grade: [] for grade in GRADE_NEARBY_RADII}
        best_distance = {origin: 0.0}
        queue: list[tuple[float, str]] = [(0.0, origin)]

        while queue:
            distance, current = heapq.heappop(queue)
            if distance != best_distance.get(current):
                continue
            if distance > max(GRADE_NEARBY_RADII.values()):
                break

            if current != origin:
                grade = grade_by_code.get(current, "O")
                radius = GRADE_NEARBY_RADII.get(grade)
                if radius is not None and distance <= radius and len(nearest[grade]) < GRADE_NEARBY_LIMIT:
                    details = station_lookup.get(current, {})
                    nearest[grade].append({
                        "code": current,
                        "name": details.get("name") or current,
                        "district": details.get("district", ""),
                        "state": details.get("state", ""),
                        "km": round(distance, 1),
                        "grade": grade,
                        "weekly_unique_long_distance": int(
                            info_shards.get(current[:2] if len(current) >= 2 else current, {})
                            .get(current, {})
                            .get("weekly_unique_long_distance", 0)
                        ),
                    })

            for neighbor, edge in adj_map.get(current, {}).items():
                km = edge[1] if len(edge) > 1 else None
                if km is None or km <= 0:
                    continue
                next_distance = distance + float(km)
                if next_distance > max(GRADE_NEARBY_RADII.values()):
                    continue
                if next_distance < best_distance.get(neighbor, float("inf")):
                    best_distance[neighbor] = next_distance
                    heapq.heappush(queue, (next_distance, neighbor))

        origin_info["nearby_by_grade"] = nearest

    # Emit the merged profile under alias codes too, so searching either the
    # old or the new code opens the complete station profile.
    for alias, canon in ALIAS_TO_CANONICAL.items():
        profile = info_by_code.get(canon)
        if not profile:
            continue
        alias_profile = dict(profile)
        alias_profile["code"] = alias
        alias_shard = alias[:2] if len(alias) >= 2 else alias
        info_shards.setdefault(alias_shard, {})[alias] = alias_profile
        canon_shard = canon[:2] if len(canon) >= 2 else canon
        shards.setdefault(alias_shard, {})[alias] = shards.get(canon_shard, {}).get(canon, [])
        index.append([alias, profile.get("name", canon), profile.get("district", ""), profile.get("state", ""), profile.get("total", 0)])

    write_json(output_dir / "data" / "station-index.json", {"stations": index})
    for shard, stations in shards.items():
        write_json(output_dir / "data" / "stations" / f"{shard}.json", stations)
    for shard, infos in info_shards.items():
        write_json(output_dir / "data" / "station-info" / f"{shard}.json", infos)


def build_map_data(
    output_dir: Path,
    stops: dict[str, dict[str, list]],
    route_names: dict[str, str],
    enrichment: dict[str, dict],
    map_edges: set[tuple[str, str]],
    train_meta: dict[str, tuple[str, str]] | None = None,
) -> None:
    """Write map-nodes.json / map-edges.json for the schematic network map.

    Nodes are stations appearing in any timetable route that have coordinates
    in the enrichment cache; edges are unique consecutive station pairs from
    every train's ordered route. Zones come from stations_with_zone.json,
    falling back to the enrichment zone name, else "Unknown".
    """
    zone_by_station: dict[str, str] = {}
    zone_path = STATIONS_DATA / "stations_with_zone.json"
    if zone_path.exists():
        for zone_code, rows in read_json(zone_path).items():
            if zone_code == "Unknown":
                continue
            for row in rows or []:
                code = str(row.get("code", "")).strip().upper()
                if code:
                    zone_by_station[code] = zone_code

    # State -> majority-zone inference for stations with no known zone.
    _state_counts: dict[str, Counter] = defaultdict(Counter)
    for _code, _zone_code in zone_by_station.items():
        _st = norm_key((enrichment.get(_code) or {}).get("state") or "")
        if _st:
            _state_counts[_st][_zone_code] += 1
    state_zone_code: dict[str, str] = {}
    for _st, _counts in _state_counts.items():
        _zc, _n = _counts.most_common(1)[0]
        if _n >= 3 and _n / sum(_counts.values()) >= 0.8:
            state_zone_code[_st] = _zc

    # District -> majority zone code (district from station master files).
    master_district: dict[str, str] = {}
    for _path in sorted(STATION_DATA.glob("stations_*.json")):
        for _row in read_json(_path):
            _c = str(_row.get("code", "")).strip().upper()
            if _c:
                master_district[_c] = norm_key(_row.get("district") or "")
    _district_counts: dict[str, Counter] = defaultdict(Counter)
    for _code, _zone_code in zone_by_station.items():
        _d = master_district.get(_code, "")
        if _d:
            _district_counts[_d][_zone_code] += 1
    district_zone_code: dict[str, str] = {}
    for _d, _counts in _district_counts.items():
        _zc, _n = _counts.most_common(1)[0]
        if _n >= 3 and _n / sum(_counts.values()) >= 0.8:
            district_zone_code[_d] = _zc

    master_lookup: dict[str, dict] = {}
    master_path = STATIONS_DATA / "stations_master.json"
    if master_path.exists():
        raw_master = read_json(master_path)
        if isinstance(raw_master, dict) and isinstance(raw_master.get("code_lookup"), dict):
            master_lookup = {
                str(k).strip().upper(): v
                for k, v in raw_master["code_lookup"].items()
                if isinstance(v, dict)
            }

    railgrid_new_codes: set[str] = set()
    railgrid_path = REFERENCE_DATA / "railgrid_geo_coords.json"
    if railgrid_path.exists():
        raw_rg = read_json(railgrid_path)
        if isinstance(raw_rg, dict):
            railgrid_new_codes = {str(k).strip().upper() for k in raw_rg}

    nodes: list[list] = []
    index_of: dict[str, int] = {}
    for code in sorted(stops):
        if code in ALIAS_TO_CANONICAL:
            continue  # canonical node carries the merged station
        rec = enrichment.get(code) or {}
        if rec.get("lat") is None and code in STATION_ALIASES:
            for _alias in STATION_ALIASES[code]:
                if (enrichment.get(_alias) or {}).get("lat") is not None:
                    rec = enrichment[_alias]
                    break
        lat = parse_opt_float(rec.get("lat"))
        lng = parse_opt_float(rec.get("lng"))
        if lat is None or lng is None:
            continue
        mrec = master_lookup.get(code) or {}
        if not mrec and code in STATION_ALIASES:
            for _alias in STATION_ALIASES[code]:
                if master_lookup.get(_alias):
                    mrec = master_lookup[_alias]
                    break
        zone = (
            zone_by_station.get(code)
            or ZONE_BY_NAME.get(str(rec.get("zone") or "").strip())
            or district_zone_code.get(
                master_district.get(code) or next((master_district.get(a, "") for a in STATION_ALIASES.get(code, [])), ""),
                "",
            )
            or state_zone_code.get(norm_key(rec.get("state") or ""), "")
            or str(mrec.get("zone") or "").strip().upper()
            or "Unknown"
        )
        grade = "O"
        if train_meta:
            ld_numbers = {
                str(number)
                for number, *_rest in stops.get(code, {}).values()
                if is_long_distance_train(*train_meta.get(number, ("", "Other")))
            }
            grade = station_grade(len(ld_numbers))
        op_cat = str(mrec.get("operational_category") or "passenger").strip() or "passenger"
        division = str(mrec.get("division") or rec.get("division") or "").strip()
        state = str(mrec.get("state") or rec.get("state") or "").strip()
        district = str(mrec.get("district") or rec.get("district") or "").strip()
        is_new = 1 if (
            code in railgrid_new_codes
            or any(a in railgrid_new_codes for a in STATION_ALIASES.get(code, []))
        ) else 0
        index_of[code] = len(nodes)
        nodes.append([
            code,
            route_names.get(code, code),
            round(lat, 4),
            round(lng, 4),
            zone,
            grade,
            op_cat,
            division,
            state,
            district,
            is_new,
        ])

    edges: set[tuple[int, int]] = set()
    for a, b in map_edges:
        ia = index_of.get(ALIAS_TO_CANONICAL.get(a, a))
        ib = index_of.get(ALIAS_TO_CANONICAL.get(b, b))
        if ia is None or ib is None or ia == ib:
            continue
        edges.add((min(ia, ib), max(ia, ib)))

    write_json(output_dir / "data" / "map-nodes.json", {"stations": nodes})
    edge_list = [list(e) for e in sorted(edges)]
    # Real track geometry per edge (HOTOSM-matched offline via
    # scripts/match_hotosm_routes.py); aligned with edge_list, null = straight line.
    edge_geom = [None] * len(edge_list)
    geom_src = REFERENCE_DATA / "map-edge-geom.json"
    if geom_src.exists():
        geoms_by_pair = read_json(geom_src).get("geoms") or {}
        for i, (ia, ib) in enumerate(edge_list):
            edge_geom[i] = geoms_by_pair.get(f"{nodes[ia][0]}|{nodes[ib][0]}")
    # Drop still-unmatched mega-edges (corrupt/sparse timetable jumps):
    # legit consecutive-station gaps are well under 250 km straight-line.
    kept = [(e, g) for e, g in zip(edge_list, edge_geom)
            if g or haversine_km(nodes[e[0]][2], nodes[e[0]][3], nodes[e[1]][2], nodes[e[1]][3]) <= 250]
    dropped = len(edge_list) - len(kept)
    if dropped:
        print(f"map data: dropped {dropped} unmatched edges >250km (bogus/sparse timetable pairs)")
    edge_list = [e for e, _g in kept]
    edge_geom = [g for _e, g in kept]
    write_json(output_dir / "data" / "map-edges.json", {"edges": edge_list, "edgeGeom": edge_geom})

    # State/UT boundaries (Natural Earth, public domain; prepared by
    # scripts/prepare_india_boundaries.py). Optional: map draws without it.
    boundaries_src = REFERENCE_DATA / "india-states-simplified.geojson"
    if boundaries_src.exists():
        shutil.copyfile(boundaries_src, output_dir / "data" / "india-states.json")
    else:
        print("warning: india-states-simplified.geojson missing; state borders skipped")

    print(f"map data: {len(nodes)} nodes, {len(edge_list)} edges, "
          f"{sum(1 for g in edge_geom if g)} with track geometry")


def build(
    output_dir: Path,
    fetch_enrichment: bool = False,
    do_transliterate: bool = False,
) -> None:
    shutil.copytree(ROOT / "railtools-web", output_dir, dirs_exist_ok=True)

    enrichment: dict[str, dict] = {}
    if fetch_enrichment:
        enrichment = fetch_external_enrichment(ENRICHMENT_CACHE)
    elif ENRICHMENT_CACHE.exists():
        raw = read_json(ENRICHMENT_CACHE)
        if isinstance(raw, dict):
            enrichment = raw

    overrides: dict[str, dict] = {}
    if OVERRIDES_FILE.exists():
        raw_ovr = read_json(OVERRIDES_FILE)
        if isinstance(raw_ovr, dict):
            overrides = {str(k).strip().upper(): v for k, v in raw_ovr.items() if isinstance(v, dict)}

    categorized = read_json(PROCESSED_DATA / "Trains" / "categorized_trains.json")
    category_by_number = {
        str(number): category
        for category, numbers in categorized.get("categories", {}).items()
        for number in numbers
    }

    index: list[dict] = []
    train_shards: dict[str, dict[str, dict]] = {}
    train_summaries: dict[str, dict] = {}
    train_meta: dict[str, tuple[str, str]] = {}
    stops: dict[str, dict[str, list]] = {}
    route_names: dict[str, str] = {}
    map_edges: set[tuple[str, str]] = set()
    adj_map: dict[str, dict[str, list]] = defaultdict(dict)

    def record_adj(src: str, dst: str, km: float | None) -> None:
        if not src or not dst or src == dst:
            return
        entry = adj_map[src].get(dst)
        valid_km = km if (km is not None and km > 0) else None
        if entry is None:
            adj_map[src][dst] = [1, valid_km]
        else:
            entry[0] += 1
            if valid_km is not None and (entry[1] is None or valid_km < entry[1]):
                entry[1] = valid_km

    for path in sorted(TRAIN_DATA.glob("*.json")):
        file_category = FILE_CATEGORIES.get(path.name)
        if not file_category:
            continue
        for raw_number, record in read_json(path).items():
            number = str(raw_number).strip()
            category = category_by_number.get(number, file_category)
            route = [
                {
                    "station_code": stop.get("station_code", ""),
                    "station_name": stop.get("station_name", ""),
                    "arrival": stop.get("arrival", ""),
                    "departure": stop.get("departure", ""),
                    "distance_km": stop.get("distance_km", 0),
                }
                for stop in record.get("route", [])
            ]
            train = {
                "train_number": number,
                "train_name": record.get("train_name", ""),
                "category": category,
                "classes": record.get("classes") or [],
                "run_days": record.get("run_days") or [],
                "route": route,
            }
            if record.get("zone_code"):
                train["zone_code"] = record["zone_code"]
            if record.get("service_profile"):
                train["service_profile"] = record["service_profile"]
            if record.get("return_train"):
                train["return_train"] = str(record["return_train"])
            if record.get("train_status"):
                train["train_status"] = record["train_status"]
            train_meta[number] = (train["train_name"], category)
            index.append({
                "n": number,
                "name": train["train_name"],
                "cat": category,
                "classes": train["classes"],
            })
            shard = number[:2] if len(number) >= 2 else number
            train_shards.setdefault(shard, {})[number] = train

            valid_stops: list[tuple[str, str, str, str, float]] = []
            for stop in route:
                code = str(stop["station_code"]).strip().upper()
                if not code or code == "-":
                    continue
                route_names.setdefault(code, stop["station_name"])
                valid_stops.append((
                    code,
                    stop["station_name"],
                    stop["arrival"],
                    stop["departure"],
                    to_float(stop["distance_km"]),
                ))

            first_code = valid_stops[0][0] if valid_stops else ""
            last_code = valid_stops[-1][0] if valid_stops else ""
            dep_str = valid_stops[0][3] or valid_stops[0][2] if valid_stops else ""
            arr_str = valid_stops[-1][2] or valid_stops[-1][3] if valid_stops else ""

            for i, (code, _, arrival, departure, km) in enumerate(valid_stops):
                stops.setdefault(code, {})[number] = [
                    number, arrival, departure, first_code, last_code,
                ]
                if i > 0:
                    prev_code, _, _, _, prev_km = valid_stops[i - 1]
                    leg_km = round(abs(km - prev_km), 1)
                    record_adj(prev_code, code, leg_km)
                    map_edges.add((prev_code, code))
                    record_adj(code, prev_code, leg_km)

            train_summaries[number] = {
                "name": train["train_name"],
                "category": category,
                "first": first_code,
                "last": last_code,
                "dep": dep_str,
                "arr": arr_str,
                "analysis": analyze_route(route),
                "extra": pick_extra(record, TRAIN_EXTRA_KEYS),
            }

    index.sort(key=lambda train: train["n"])
    write_json(output_dir / "data" / "train-index.json", {"trains": index})
    for shard, trains in train_shards.items():
        write_json(output_dir / "data" / "trains" / f"{shard}.json", trains)
    build_train_info(output_dir, train_summaries)

    config = {
        "fare_rates": read_json(REFERENCE_DATA / "fare_rates.json"),
        "surcharges": read_json(REFERENCE_DATA / "surcharges.json"),
        "tatkal_rules": read_json(REFERENCE_DATA / "tatkal_rules.json"),
    }
    write_json(output_dir / "data" / "config.json", config)
    build_stations(
        output_dir,
        stops,
        route_names,
        train_meta,
        adj_map,
        enrichment,
        overrides,
        do_transliterate=do_transliterate,
    )
    build_map_data(output_dir, stops, route_names, enrichment, map_edges, train_meta=train_meta)

    sw_path = output_dir / "sw.js"
    if sw_path.exists():
        import hashlib

        digest = hashlib.sha256()
        for src in sorted((ROOT / "railtools-web").iterdir()):
            if src.is_file() and src.name != "sw.js" and src.suffix in {".html", ".js", ".css", ".webmanifest"}:
                digest.update(src.name.encode("utf-8"))
                digest.update(src.read_bytes())
        cfg_path = output_dir / "data" / "config.json"
        if cfg_path.exists():
            digest.update(cfg_path.read_bytes())
        sw_version = digest.hexdigest()[:12]
        sw_text = sw_path.read_text(encoding="utf-8")
        if "__RAILTOOLS_SW_VERSION__" in sw_text:
            sw_path.write_text(
                sw_text.replace("__RAILTOOLS_SW_VERSION__", sw_version),
                encoding="utf-8",
            )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument(
        "--fetch-enrichment",
        action="store_true",
        help="Download DataMeet zones/coords + Wikidata native labels/platforms into data/reference/station_enrichment.json",
    )
    parser.add_argument(
        "--transliterate",
        action="store_true",
        help="Auto-fill any remaining missing Hindi/regional station names via ai4bharat-transliteration",
    )
    args = parser.parse_args()
    build(
        args.output_dir.resolve(),
        fetch_enrichment=args.fetch_enrichment,
        do_transliterate=args.transliterate,
    )


if __name__ == "__main__":
    main()
