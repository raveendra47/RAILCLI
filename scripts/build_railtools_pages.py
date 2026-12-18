#!/usr/bin/env python3
"""Assemble the static data files needed by the RailTools GitHub Pages app."""
from __future__ import annotations

import argparse
import heapq
import json
import re
import shutil
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TRAIN_DATA = ROOT / "data" / "Trains"
REFERENCE_DATA = ROOT / "data" / "reference"
PROCESSED_DATA = ROOT / "data" / "processed"
STATION_DATA = PROCESSED_DATA / "stations_letter-wise_data"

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

STATION_EXTRA_KEYS = (
    "zone", "division", "category", "station_type", "platforms", "name_hi",
    "elevation", "elevation_m", "lat", "latitude", "lng", "lon", "longitude",
    "address", "taluk", "pin", "pincode", "lines", "gauge", "tracks",
    "electrified", "contacts", "amenities", "nearby", "tips",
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

TIME_RE = re.compile(
    r"^\s*(\d{1,2}):(\d{2})(?::\d{2})?(?:\s*\(\s*Day\s*(\d+)\s*\))?\s*$",
    re.IGNORECASE,
)
JN_RE = re.compile(r"\b(JN|JUNCTION)\b", re.IGNORECASE)


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )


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

            # Filter out tiny rounded hops or implausible speed spikes for leaderboard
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

        # Pair / return train detection (reversed endpoints + train number diff 1 or 2)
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

        # Alternative trains on the exact same origin-destination corridor
        alts = []
        if src and dst:
            same_od = [
                cand for cand in by_od.get((src, dst), [])
                if cand != number
            ]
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
) -> None:
    """Write station-index.json, stations/<shard>.json, and station-info/<shard>.json."""
    meta: dict[str, dict] = {}
    for path in sorted(STATION_DATA.glob("stations_*.json")):
        for row in read_json(path):
            meta[str(row.get("code", "")).strip().upper()] = row

    # Supplement the station master with the existing zone/division dataset.
    # The latter is keyed by railway zone code and also contains ABE → NCR/Jhansi.
    zone_data_path = PROCESSED_DATA / "stations_with_zone.json"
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

    for code, hindi_name in HINDI_NAME_OVERRIDES.items():
        meta.setdefault(code, {})["name_hi"] = hindi_name

    def st_name(code: str) -> str:
        return meta.get(code, {}).get("name") or route_names.get(code, code)

    index: list[list] = []
    shards: dict[str, dict[str, list]] = {}
    info_shards: dict[str, dict[str, dict]] = {}

    # Keep the full station master searchable, including stations with no
    # timetable records in the local dataset (for example, small halt stations).
    for code in sorted(set(stops) | set(meta)):
        info = meta.get(code, {})
        name = st_name(code)
        entries = list(stops.get(code, {}).values())
        index.append([
            code,
            name,
            info.get("district", ""),
            info.get("state", ""),
            len(entries),
        ])
        shard = code[:2] if len(code) >= 2 else code
        shards.setdefault(shard, {})[code] = entries

        # Derived station analytics
        originating = 0
        terminating = 0
        through = 0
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

        # Adjacent scheduled stops sorted by shortest non-zero distance first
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

        dep_times.sort()
        station_info: dict = {
            "total": total,
            "weekly_unique_long_distance": weekly_unique_long_distance,
            "grade": grade,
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
        extra = pick_extra(info, STATION_EXTRA_KEYS)
        if extra:
            station_info["extra"] = extra

        info_shards.setdefault(shard, {})[code] = station_info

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

    write_json(output_dir / "data" / "station-index.json", {"stations": index})
    for shard, stations in shards.items():
        write_json(output_dir / "data" / "stations" / f"{shard}.json", stations)
    for shard, infos in info_shards.items():
        write_json(output_dir / "data" / "station-info" / f"{shard}.json", infos)


def build(output_dir: Path) -> None:
    shutil.copytree(ROOT / "railtools-web", output_dir, dirs_exist_ok=True)

    categorized = read_json(PROCESSED_DATA / "categorized_trains.json")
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
                "route": route,
            }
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
    build_stations(output_dir, stops, route_names, train_meta, adj_map)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    build(args.output_dir.resolve())


if __name__ == "__main__":
    main()