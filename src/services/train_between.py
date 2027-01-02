import os
import re
import logging
from prompt_toolkit.completion import Completer, Completion
from src.paths import PROJECT_ROOT, TIMETABLE_DIR, PROCESSED_DIR, DATA_MODE
from src.utils import load_json
from src.constants import CATEGORY_TO_FILE as _CATEGORY_TO_FILE
from src.services.seat_availability import SeatAvailability

_TT_DIR = TIMETABLE_DIR
_CAT_FILE = os.path.join(PROCESSED_DIR, "Trains", "categorized_trains.json")

_TIME_RE = re.compile(r"(\d+):(\d+)\s*\(Day\s*(\d+)\)")


def _parse_time_minutes(time_str):
    if not time_str or time_str in ("-", "DSTN", "SRC"):
        return None
    m = _TIME_RE.search(time_str)
    if not m:
        return None
    h, mi, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    return (d - 1) * 1440 + h * 60 + mi


def _duration_str(from_time, to_time):
    if from_time is None or to_time is None:
        return ""
    diff = to_time - from_time
    if diff < 0:
        return ""
    h, m = divmod(diff, 60)
    if h:
        return "{}h {:02d}m".format(h, m)
    return "{}m".format(m)


def _normalize_station(code):
    return code.strip().upper()


from datetime import datetime, timedelta

_RUN_DAY_ORDER = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

METRO_CLUSTERS: tuple[frozenset[str], ...] = (
    frozenset({"SBC", "YPR", "KJM", "SMVB", "BNC", "BAND", "YNK", "WFD"}),
    frozenset({"SC", "HYB", "KCG", "LPI", "CHZ", "BMT", "FM"}),
    frozenset({"MAS", "MS", "TBM", "PER", "AVD", "MSB"}),
    frozenset({"NDLS", "DLI", "NZM", "ANVT", "DEC", "DEE", "GZB"}),
    frozenset({"CSMT", "CSTM", "DR", "LTT", "BDTS", "MMCT", "BCT", "KYN", "TNA", "PNVL", "ADH"}),
    frozenset({"HWH", "SDAH", "KOAA", "SHM", "SRC"}),
    frozenset({"PUNE", "SVJR", "CCH", "LNL"}),
    frozenset({"BZA", "RGM", "GNT", "TEL"}),
)

_METRO_LOOKUP: dict[str, frozenset[str]] = {
    code: cluster for cluster in METRO_CLUSTERS for code in cluster
}


def is_halting_stop(route: list[dict], idx: int) -> bool:
    """Return True if stop is an endpoint or has a distinct arrival/departure (non pass-through)."""
    if not route or idx < 0 or idx >= len(route):
        return False
    if idx == 0 or idx == len(route) - 1:
        return True
    stop = route[idx]
    arr = re.sub(r"\s+", " ", str(stop.get("arrival") or "")).strip()
    dep = re.sub(r"\s+", " ", str(stop.get("departure") or "")).strip()
    if not arr or not dep or arr in ("-", "SRC", "DSTN") or dep in ("-", "SRC", "DSTN"):
        return False
    return arr != dep


def _runs_on_date(run_days, iso_date: str | None, day_offset: int = 0) -> bool:
    """Return True if train runs on iso_date + day_offset (or if run_days is unknown)."""
    if not iso_date or not run_days:
        return True
    try:
        dt = datetime.strptime(str(iso_date).strip()[:10], "%Y-%m-%d").date() + timedelta(days=day_offset)
    except ValueError:
        return True
    wd = dt.weekday()  # Mon=0 .. Sun=6
    day_abbr = _RUN_DAY_ORDER[wd]
    if isinstance(run_days, dict):
        if not any(run_days.values()):
            return True
        return bool(run_days.get(day_abbr.upper()) or run_days.get(day_abbr))
    if isinstance(run_days, str) and len(run_days) == 7 and set(run_days) <= {"0", "1"}:
        return run_days[wd] == "1"
    norm = {str(d).strip()[:3].title() for d in run_days if str(d).strip()}
    if not norm:
        return True
    return day_abbr in norm


def format_run_days(run_days) -> str:
    """['Mon','Wed','Fri'] / {'MON': True} / '1010100' -> 'Mon·Wed·Fri'; all 7 -> 'Daily'."""
    if not run_days:
        return ""
    if isinstance(run_days, dict):
        days = [d for d in _RUN_DAY_ORDER if run_days.get(d.upper())]
    elif isinstance(run_days, str) and len(run_days) == 7 and set(run_days) <= {"0", "1"}:
        days = [_RUN_DAY_ORDER[i] for i, c in enumerate(run_days) if c == "1"]
    else:
        days = [d for d in _RUN_DAY_ORDER if d in run_days]
    if len(days) == 7:
        return "Daily"
    if len(days) <= 3:
        return "·".join(days)
    return f"{len(days)} days/wk"


class StationCompleter(Completer):
    def __init__(self, items):
        self.items = items

    def get_completions(self, document, complete_event):
        text = document.text_before_cursor.strip().upper()
        if not text:
            return
        for item in self.items:
            code = item.split(" - ", 1)[0]
            name = item.split(" - ", 1)[1] if " - " in item else ""
            if code.startswith(text) or (name and text in name.upper()):
                yield Completion(item, start_position=-len(text), display=f"{name} ({code})")


class TrainsBetweenStations:
    def __init__(self) -> None:
        self.tt_dir = _TT_DIR
        self.cat_file = _CAT_FILE
        self._categories = None
        self._cat_lookup = None
        self._tt_cache = {}
        self._station_list = None
        self._station_completer = None

    @property
    def cat_lookup(self) -> dict:
        if self._cat_lookup is None:
            self._cat_lookup = {}
            if DATA_MODE == "db":
                from src.services.db import get_db
                self._categories = get_db().categories()
            elif os.path.exists(self.cat_file):
                self._categories = load_json(self.cat_file)
            if self._categories:
                for cat, trains in (self._categories or {}).get("categories", {}).items():
                    for tn in trains:
                        self._cat_lookup[str(tn)] = cat
        return self._cat_lookup

    @property
    def station_list(self) -> list[str]:
        if self._station_list is None:
            stations: dict[str, str] = {}
            if DATA_MODE == "db":
                from src.services.db import get_db
                lookup = get_db().stations_lookup()
            else:
                master_path = os.path.join(PROCESSED_DIR, "Stations", "stations_master.json")
                lookup = (load_json(master_path) or {}).get("code_lookup") or {} if os.path.exists(master_path) else {}
            if lookup:
                for code, rec in lookup.items():
                    c = str(code or "").strip().upper()
                    if c and c != "-":
                        stations[c] = str((rec or {}).get("name") or "")
            if not stations:
                for cat in _CATEGORY_TO_FILE:
                    for t in self._load_tt(cat).values():
                        for s in t.get("route", []):
                            c = s.get("station_code", "")
                            n = s.get("station_name", "")
                            if c and c != "-" and c not in stations:
                                stations[c] = n
            self._station_list = sorted(f"{c} - {n}" for c, n in stations.items())
        return self._station_list

    _shared_index: dict | None = None

    @classmethod
    def _station_index(cls) -> dict[str, list[tuple[str, str, dict]]]:
        """code -> [(train_number, file_category, train_data)], built once per process."""
        if cls._shared_index is None:
            idx: dict[str, list[tuple[str, str, dict]]] = {}
            for cat, fname in _CATEGORY_TO_FILE.items():
                path = os.path.join(_TT_DIR, fname)
                if not os.path.exists(path):
                    continue
                for tnum, td in (load_json(path) or {}).items():
                    for stop in td.get("route") or []:
                        code = str(stop.get("station_code") or "").strip().upper()
                        if code and code != "-":
                            idx.setdefault(code, []).append((str(tnum), cat, td))
            cls._shared_index = idx
        return cls._shared_index

    @property
    def station_completer(self) -> StationCompleter:
        if self._station_completer is None:
            self._station_completer = StationCompleter(self.station_list)
        return self._station_completer

    def _load_tt(self, category: str) -> dict:
        if category not in self._tt_cache:
            if DATA_MODE == "db":
                from src.services.db import get_db
                self._tt_cache[category] = get_db().load_timetable(category)
                return self._tt_cache[category]
            fname = _CATEGORY_TO_FILE.get(category)
            if not fname:
                self._tt_cache[category] = {}
            else:
                path = os.path.join(self.tt_dir, fname)
                if os.path.exists(path):
                    self._tt_cache[category] = load_json(path)
                else:
                    self._tt_cache[category] = {}
        return self._tt_cache[category]

    def find_trains_live(
        self,
        from_station: str,
        to_station: str,
        date_str: str,
        quota: str = "GN",
        seat_availability: SeatAvailability | None = None,
        force_refresh: bool = False,
    ) -> dict:
        """Fetch trains running on date_str with cached seat availability via ConfirmTkt."""
        sa = seat_availability or SeatAvailability()
        res = sa.search_route(
            from_station,
            to_station,
            date_str,
            quota=quota,
            force_refresh=force_refresh,
        )
        if res.get("error"):
            return res

        cat_map = self.cat_lookup
        for t in res.get("trains") or []:
            tn = str(t.get("train_number") or "")
            if tn and not t.get("category"):
                t["category"] = cat_map.get(tn, "")
        return res

    def find_trains(self, from_station: str, to_station: str, category: str | None = None) -> list[dict]:
        from_stn = _normalize_station(from_station)
        to_stn = _normalize_station(to_station)
        if from_stn == to_stn:
            return []

        results = []
        categories_to_search = [category] if category else list(_CATEGORY_TO_FILE.keys())

        cand_by_cat: dict[str, set[str]] = {}
        for tnum, fcat, _td in self._station_index().get(from_stn, []):
            cand_by_cat.setdefault(fcat, set()).add(tnum)

        for cat in categories_to_search:
            if cat not in self.cat_lookup.values():
                if category is not None:
                    logging.warning("Category '%s' not found in local train data.", cat)
                continue
            wanted = cand_by_cat.get(cat, set())
            if not wanted:
                continue
            tt = {n: d for n, d in self._load_tt(cat).items() if n in wanted}
            for tnum, train_data in tt.items():
                route = train_data.get("route", [])
                from_idx = None
                to_idx = None
                for i, stop in enumerate(route):
                    sc = _normalize_station(stop.get("station_code", ""))
                    if sc == from_stn and from_idx is None:
                        from_idx = i
                    if sc == to_stn:
                        to_idx = i
                if from_idx is None or to_idx is None:
                    continue
                if from_idx >= to_idx:
                    continue
                if not is_halting_stop(route, from_idx) or not is_halting_stop(route, to_idx):
                    continue

                from_stop = route[from_idx]
                to_stop = route[to_idx]
                origin = route[0].get("station_code", "")
                dest = route[-1].get("station_code", "")
                dist = abs(to_stop.get("distance_km", 0) - from_stop.get("distance_km", 0))
                if dist == 0:
                    logging.warning(
                        "Train %s: distance_km missing or zero between %s and %s \u2014 skipping.",
                        tnum, from_stn, to_stn
                    )
                    continue
                from_arr = from_stop.get("arrival", "")
                from_dep = from_stop.get("departure", "")
                to_arr = to_stop.get("arrival", "")
                to_dep = to_stop.get("departure", "")

                from_time = _parse_time_minutes(from_arr) if from_arr and from_arr != "-" else _parse_time_minutes(from_dep)
                to_time = _parse_time_minutes(to_arr) if to_arr and to_arr != "-" else _parse_time_minutes(to_dep)
                duration = _duration_str(from_time, to_time) if from_time and to_time else ""

                actual_category = cat
                lookup_cat = self.cat_lookup.get(tnum)
                if lookup_cat:
                    actual_category = lookup_cat

                results.append({
                    "train_number": tnum,
                    "train_name": train_data.get("train_name", ""),
                    "category": actual_category,
                    "classes": train_data.get("classes", []),
                    "run_days": train_data.get("run_days") or [],
                    "origin": origin,
                    "destination": dest,
                    "from_station": from_stn,
                    "to_station": to_stn,
                    "from_index": from_idx,
                    "to_index": to_idx,
                    "from_arrival": from_arr,
                    "from_departure": from_dep,
                    "to_arrival": to_arr,
                    "to_departure": to_dep,
                    "distance_km": dist,
                    "duration": duration,
                })

        results.sort(key=lambda x: (
            {"Rajdhani": 0, "Duronto": 1, "Shatabdi": 2, "Vande Bharat": 3,
             "Jan Shatabdi": 4, "Garib Rath": 5, "Humsafar": 6, "Superfast": 7,
             "Express/Mail": 8, "Suvidha": 9, "Amrit Bharat": 10,
             "Namo Bharat RRTS": 11, "Passenger/Local": 12}.get(x["category"], 99),
            int(x["train_number"]),
        ))
        return results

    def find_connections(
        self,
        from_station: str,
        to_station: str,
        category: str | None = None,
        min_buffer_mins: int = 25,
        max_layover_mins: int = 720,
        max_results: int = 10,
        date: str | None = None,
        min_metro_buffer_mins: int = 60,
    ) -> list[dict]:
        """One-change itineraries, mirroring the web static-api finder.

        Hubs must be real halts on BOTH legs (except origin/terminus stops).
        Supports same-metro transfers (60m minimum buffer), dynamic 45m buffer
        when leg1 > 800 km, optional run_days validation for `date`, common
        classes intersection, and comfort-score deduplication per train pair.
        """
        from_stn = _normalize_station(from_station)
        to_stn = _normalize_station(to_station)
        if from_stn == to_stn:
            return []

        if category is not None and category not in self.cat_lookup.values():
            logging.warning("Category '%s' not found in local train data.", category)
            return []
        idx = self._station_index()
        trains: list[tuple[str, str, dict]] = []  # (tnum, actual_category, train_data)
        _seen_t: set[str] = set()
        for code in (from_stn, to_stn):
            for tnum, fcat, train_data in idx.get(code, []):
                if tnum in _seen_t:
                    continue
                _seen_t.add(tnum)
                actual = self.cat_lookup.get(tnum, fcat)
                if category and actual != category:
                    continue
                trains.append((tnum, actual, train_data))

        def stop_code(stop: dict) -> str:
            return str(stop.get("station_code") or "").strip().upper()

        series_cache: dict[str, dict] = {}

        def series_for(tnum: str, route: list[dict]) -> dict:
            if tnum in series_cache:
                return series_cache[tnum]

            def mk(fields: tuple[str, ...]) -> list[int | None]:
                out: list[int | None] = []
                prev: int | None = None
                for stop in route:
                    t = None
                    for f in fields:
                        t = _parse_time_minutes(stop.get(f))
                        if t is not None:
                            break
                    if t is not None and prev is not None and t < prev:
                        t += 1440 * (-(-(prev - t) // 1440))
                    out.append(t)
                    if t is not None:
                        prev = t
                return out

            series = {
                "arr": mk(("arrival", "departure")),
                "dep": mk(("departure", "arrival")),
            }
            series_cache[tnum] = series
            return series

        def halt_ok(tnum: str, route: list[dict], idx_i: int) -> bool:
            if not is_halting_stop(route, idx_i):
                return False
            if idx_i == 0 or idx_i == len(route) - 1:
                return True
            ser = series_for(tnum, route)
            arr, dep = ser["arr"][idx_i], ser["dep"][idx_i]
            if arr is None or dep is None:
                return True
            return dep - arr >= 2

        def leg_view(tnum: str, actual_cat: str, train_data: dict, f_idx: int, t_idx: int) -> dict:
            route = train_data.get("route") or []
            ser = series_for(tnum, route)
            dep_abs = ser["dep"][f_idx]
            arr_abs = ser["arr"][t_idx]
            dist = abs(int(route[t_idx].get("distance_km") or 0) - int(route[f_idx].get("distance_km") or 0))
            duration = _duration_str(dep_abs, arr_abs)
            return {
                "train_number": tnum,
                "train_name": train_data.get("train_name", ""),
                "category": actual_cat,
                "classes": train_data.get("classes", []),
                "run_days": train_data.get("run_days") or [],
                "from_station": stop_code(route[f_idx]),
                "to_station": stop_code(route[t_idx]),
                "from_arrival": route[f_idx].get("arrival", ""),
                "from_departure": route[f_idx].get("departure", ""),
                "to_arrival": route[t_idx].get("arrival", ""),
                "to_departure": route[t_idx].get("departure", ""),
                "distance_km": dist,
                "duration": duration,
            }

        def first_index(route: list[dict], code: str) -> int:
            for i, stop in enumerate(route):
                if stop_code(stop) == code:
                    return i
            return -1

        def comfort_score(layover: int, transfer_type: str) -> float:
            # Prefer sweet spot 45-150m; lightly penalize metro transfer and long waits.
            base = 0.0 if 45 <= layover <= 150 else (45 - layover if layover < 45 else (layover - 150) * 0.5)
            return base + (25.0 if transfer_type == "metro" else 0.0)

        from_trains = [
            (n, c, t) for n, c, t in trains
            if first_index(t.get("route") or [], from_stn) >= 0 and _runs_on_date(t.get("run_days"), date, 0)
        ]
        to_trains = [(n, c, t) for n, c, t in trains if first_index(t.get("route") or [], to_stn) >= 0]
        if not from_trains or not to_trains:
            return []

        by_hub: dict[str, list[dict]] = {}
        for tnum, actual_cat, train_data in to_trains:
            route = train_data.get("route") or []
            to_idx = first_index(route, to_stn)
            if to_idx < 0 or not is_halting_stop(route, to_idx):
                continue
            for h in range(to_idx):
                hub = stop_code(route[h])
                if not hub or hub in (from_stn, to_stn):
                    continue
                dep_abs = series_for(tnum, route)["dep"][h]
                if dep_abs is None or not halt_ok(tnum, route, h):
                    continue
                by_hub.setdefault(hub, []).append(
                    {"tnum": tnum, "cat": actual_cat, "data": train_data, "hub_idx": h, "to_idx": to_idx, "dep_abs": dep_abs}
                )
        if not by_hub:
            return []

        results: list[dict] = []
        seen: set[str] = set()
        for tnum, actual_cat, train_data in from_trains:
            route = train_data.get("route") or []
            from_idx = first_index(route, from_stn)
            if from_idx < 0 or not is_halting_stop(route, from_idx):
                continue
            dep_origin_abs = series_for(tnum, route)["dep"][from_idx]
            if dep_origin_abs is None:
                continue
            for h in range(from_idx + 1, len(route)):
                hub = stop_code(route[h])
                if not hub or hub == to_stn:
                    continue
                arr_abs = series_for(tnum, route)["arr"][h]
                if arr_abs is None or not halt_ok(tnum, route, h):
                    continue
                hub_targets = [hub]
                cluster = _METRO_LOOKUP.get(hub)
                if cluster:
                    hub_targets.extend(sorted(c for c in cluster if c != hub and c in by_hub))
                leg1_dist = abs(int(route[h].get("distance_km") or 0) - int(route[from_idx].get("distance_km") or 0))
                day_offset = (arr_abs // 1440) - (dep_origin_abs // 1440)
                for hub_to in hub_targets:
                    leg2s = by_hub.get(hub_to)
                    if not leg2s:
                        continue
                    transfer_type = "same_station" if hub_to == hub else "metro"
                    req_buf = min_metro_buffer_mins if transfer_type == "metro" else (
                        max(min_buffer_mins, 45) if leg1_dist > 800 else min_buffer_mins
                    )
                    for leg2 in leg2s:
                        if leg2["tnum"] == tnum:
                            continue
                        layover = leg2["dep_abs"] - arr_abs
                        if layover < req_buf or layover > max_layover_mins:
                            continue
                        if not _runs_on_date(leg2["data"].get("run_days"), date, day_offset):
                            continue
                        arr_dest_abs = series_for(leg2["tnum"], leg2["data"].get("route") or [])["arr"][leg2["to_idx"]]
                        if arr_dest_abs is None:
                            continue
                        key = f"{tnum}|{hub}|{hub_to}|{leg2['tnum']}"
                        if key in seen:
                            continue
                        seen.add(key)
                        leg1 = leg_view(tnum, actual_cat, train_data, from_idx, h)
                        leg2_view = leg_view(leg2["tnum"], leg2["cat"], leg2["data"], leg2["hub_idx"], leg2["to_idx"])
                        c1 = {str(c).upper() for c in (leg1.get("classes") or [])}
                        c2 = {str(c).upper() for c in (leg2_view.get("classes") or [])}
                        common = [c for c in (leg1.get("classes") or []) if str(c).upper() in c2] if (c1 and c2) else []
                        results.append({
                            "hub": hub,
                            "hub_to": hub_to,
                            "hub_name": route[h].get("station_name") or hub,
                            "transfer_type": transfer_type,
                            "common_classes": common,
                            "leg1": leg1,
                            "leg2": leg2_view,
                            "layover_mins": layover,
                            "duration_mins": arr_dest_abs - dep_origin_abs,
                            "distance_km": leg1["distance_km"] + leg2_view["distance_km"],
                            "dep_abs": dep_origin_abs,
                            "leg2_dep_abs": leg2["dep_abs"],
                            "arr_abs": arr_dest_abs,
                            "_score": comfort_score(layover, transfer_type),
                        })

        by_pair: dict[str, dict] = {}
        for r in results:
            key = f"{r['leg1']['train_number']}|{r['leg2']['train_number']}"
            prev = by_pair.get(key)
            if prev is None or r["_score"] < prev["_score"] or (
                r["_score"] == prev["_score"] and r["duration_mins"] < prev["duration_mins"]
            ):
                by_pair[key] = r
        deduped = []
        for item in sorted(by_pair.values(), key=lambda r: (r["duration_mins"], r["dep_abs"]))[:max_results]:
            item.pop("_score", None)
            deduped.append(item)
        return deduped