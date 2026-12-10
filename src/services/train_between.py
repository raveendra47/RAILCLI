import os
import re
import logging
from prompt_toolkit.completion import Completer, Completion
from src.paths import PROJECT_ROOT, TIMETABLE_DIR, PROCESSED_DIR
from src.utils import load_json
from src.constants import CATEGORY_TO_FILE as _CATEGORY_TO_FILE
from src.services.seat_availability import SeatAvailability

_TT_DIR = TIMETABLE_DIR
_CAT_FILE = os.path.join(PROCESSED_DIR, "categorized_trains.json")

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
            if os.path.exists(self.cat_file):
                self._categories = load_json(self.cat_file)
                for cat, trains in (self._categories or {}).get("categories", {}).items():
                    for tn in trains:
                        self._cat_lookup[str(tn)] = cat
        return self._cat_lookup

    @property
    def station_list(self) -> list[str]:
        if self._station_list is None:
            stations = {}
            for cat in _CATEGORY_TO_FILE:
                for t in self._load_tt(cat).values():
                    for s in t.get("route", []):
                        c = s.get("station_code", "")
                        n = s.get("station_name", "")
                        if c and c != "-" and c not in stations:
                            stations[c] = n
            self._station_list = sorted(f"{c} - {n}" for c, n in stations.items())
        return self._station_list

    @property
    def station_completer(self) -> StationCompleter:
        if self._station_completer is None:
            self._station_completer = StationCompleter(self.station_list)
        return self._station_completer

    def _load_tt(self, category: str) -> dict:
        if category not in self._tt_cache:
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

        for cat in categories_to_search:
            if cat not in self.cat_lookup.values():
                if category is not None:
                    logging.warning("Category '%s' not found in local train data.", cat)
                continue
            tt = self._load_tt(cat)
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