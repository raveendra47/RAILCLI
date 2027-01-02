"""SQLite read layer for RailCLI (Phase 1 dual-mode).

Enabled when RAILCLI_DATA=db (src.paths.DATA_MODE). Reconstructs the exact
dict shapes the JSON loaders produce (categorized index, per-category
timetables, stations master) so services need no other changes.
Read-only connection; writes remain with the JSON scrapers (Phase 2 cutover).
"""
import json
import os
import sqlite3

from src.paths import PROJECT_ROOT

WEEKDAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
_db_instance = None


def _db_path() -> str:
    return os.path.join(PROJECT_ROOT, "data", "railways.db")


class RailDB:
    def __init__(self, db_path: str | None = None) -> None:
        self._path = db_path or _db_path()
        self._con = None

    def _connect(self) -> sqlite3.Connection:
        if self._con is None:
            con = sqlite3.connect(f"file:{self._path}?mode=ro", uri=True)
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA foreign_keys=ON")
            con.execute("PRAGMA busy_timeout=5000")
            self._con = con
        return self._con

    def categories(self) -> dict:
        """Same shape as categorized_trains.json (consumers use ['categories'])."""
        cats: dict[str, list[str]] = {}
        for row in self._connect().execute(
                "SELECT train_number, category FROM trains ORDER BY category, train_number"):
            cats.setdefault(row["category"], []).append(row["train_number"])
        total = sum(len(v) for v in cats.values())
        return {"categories": cats,
                "metadata": {"total_categorized": total, "total_trains": total}}

    def load_timetable(self, category: str) -> dict:
        """Reconstruct one Routes/<Category>.json dict from the DB."""
        con = self._connect()
        trains = con.execute(
            "SELECT * FROM trains WHERE category=? ORDER BY train_number", (category,)).fetchall()
        in_cat = "(SELECT train_number FROM trains WHERE category=?)"
        cls_map: dict[str, list] = {}
        for num_, c_ in con.execute(
                f"SELECT train_number, class_code FROM train_classes WHERE train_number IN {in_cat} "
                "ORDER BY train_number, seq", (category,)):
            cls_map.setdefault(num_, []).append(c_)
        days_map: dict[str, list] = {}
        for num_, wd in con.execute(
                f"SELECT train_number, weekday FROM train_run_days WHERE train_number IN {in_cat} "
                "ORDER BY train_number, weekday", (category,)):
            days_map.setdefault(num_, []).append(wd)
        stops_map: dict[str, list] = {}
        for s in con.execute(
                "SELECT train_number, station_code, station_name, arr_time, dep_time, arr_day, dep_day, distance_km "
                f"FROM route_stops WHERE train_number IN {in_cat} ORDER BY train_number, seq", (category,)):
            stops_map.setdefault(s["train_number"], []).append(s)
        out: dict[str, dict] = {}
        for t in trains:
            num = t["train_number"]
            classes = cls_map.get(num, [])
            days = days_map.get(num, [])
            route = []
            for s in stops_map.get(num, []):
                route.append({
                    "station_code": s["station_code"],
                    "station_name": s["station_name"],
                    "arrival": f'{s["arr_time"]} (Day {s["arr_day"]})' if s["arr_time"] else "-",
                    "departure": f'{s["dep_time"]} (Day {s["dep_day"]})' if s["dep_time"] else "-",
                    "halt": "-",
                    "distance_km": s["distance_km"],
                    "day": str(s["arr_day"] if s["arr_time"] else s["dep_day"]),
                })
            entry: dict = {
                "train_number": num,
                "train_name": t["train_name"],
                "origin": t["origin_name"],
                "destination": t["destination_name"],
                "total_stations": len(route),
                "route": route,
                "classes": classes,
            }
            if days:
                entry["run_days"] = [WEEKDAY_NAMES[d] for d in days]
            if t["zone_code"]:
                entry["zone_code"] = t["zone_code"]
            ret = t["return_train"] or t["return_train_raw"]
            if ret:
                entry["return_train"] = ret
            if t["train_status"]:
                entry["train_status"] = t["train_status"]
            if t["raw_extra"]:
                entry.update(json.loads(t["raw_extra"]))
            out[num] = entry
        return out

    def get_train(self, train_number: str) -> dict | None:
        row = self._connect().execute(
            "SELECT category FROM trains WHERE train_number=?", (str(train_number),)).fetchone()
        if not row:
            return None
        return self.load_timetable(row["category"]).get(str(train_number))

    def stations_lookup(self) -> dict:
        """code -> master-shaped station record (subset of stations_master fields)."""
        out: dict[str, dict] = {}
        for r in self._connect().execute("SELECT * FROM stations ORDER BY code"):
            rec: dict = {"code": r["code"], "name": r["name"],
                         "station_type": r["station_type"],
                         "operational_category": r["operational_category"]}
            for f in ("zone", "division", "district", "state"):
                if r[f]:
                    rec[f] = r[f]
            if r["lat"] is not None and r["lon"] is not None:
                rec["coordinates"] = {"lat": r["lat"], "lon": r["lon"]}
            if r["platforms"] is not None:
                rec["platforms"] = r["platforms"]
            for col, key in (("coords_source", "coordinates_source"), ("zone_source", "zone_source"),
                             ("division_source", "division_source"), ("state_source", "state_source")):
                if r[col]:
                    rec[key] = r[col]
            if r["raw_extra"]:
                rec.update(json.loads(r["raw_extra"]))
            out[r["code"]] = rec
        return out

    def load_stations_master(self) -> dict:
        lookup = self.stations_lookup()
        return {"code_lookup": lookup, "all_stations_list": list(lookup.values())}

    def edges(self) -> set[tuple[str, str]]:
        """Unique consecutive-station pairs (route_stops self-join), normalized order."""
        out = set()
        for a, b in self._connect().execute(
                "SELECT a.station_code, b.station_code FROM route_stops a "
                "JOIN route_stops b ON b.train_number = a.train_number AND b.seq = a.seq + 1"):
            if a and b and a != b:
                out.add((a, b) if a < b else (b, a))
        return out

    def weekday_at_stop(self, train_number: str, seq: int) -> list[int] | None:
        """Weekdays (Mon=0..Sun=6) on which the train is at stop `seq`.

        train_run_days stores ORIGIN-departure weekdays; shift by the stop's
        day offset from the origin stop's departure day.
        """
        con = self._connect()
        days = [r[0] for r in con.execute(
            "SELECT weekday FROM train_run_days WHERE train_number=? ORDER BY weekday",
            (str(train_number),))]
        if not days:
            return None
        origin = con.execute(
            "SELECT dep_day, arr_day FROM route_stops WHERE train_number=? AND seq=1",
            (str(train_number),)).fetchone()
        stop = con.execute(
            "SELECT arr_day, dep_day FROM route_stops WHERE train_number=? AND seq=?",
            (str(train_number), seq)).fetchone()
        if not origin or not stop:
            return None
        origin_day = origin[0] or origin[1] or 1
        stop_day = stop[0] or stop[1] or origin_day
        offset = stop_day - origin_day
        return [(d + offset) % 7 for d in days]


def get_db() -> RailDB:
    global _db_instance
    if _db_instance is None:
        _db_instance = RailDB()
    return _db_instance
