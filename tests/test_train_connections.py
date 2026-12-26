import unittest
from unittest.mock import patch

from src.services.train_between import TrainsBetweenStations, format_run_days


def _stop(code, arr, dep, km):
    return {
        "station_code": code,
        "station_name": code.title(),
        "arrival": arr,
        "departure": dep,
        "distance_km": km,
        "day": "1",
    }


FIXTURE = {
    # SRC -> HUB (10m halt) -> DST direct
    "11111": {
        "train_number": "11111", "train_name": "ALPHA EXP", "classes": ["SL"],
        "route": [
            _stop("SRC", "-", "08:00 (Day 1)", 0),
            _stop("HUB", "10:00 (Day 1)", "10:10 (Day 1)", 100),
            _stop("DST", "12:00 (Day 1)", "-", 250),
        ],
    },
    # HUB -> DST departing 30m after 11111 arrives at HUB
    "22222": {
        "train_number": "22222", "train_name": "BETA EXP", "classes": ["SL"],
        "route": [
            _stop("HUB", "-", "10:30 (Day 1)", 0),
            _stop("DST", "12:30 (Day 1)", "-", 150),
        ],
    },
    # Pass-through at HUB (0m halt): must not be usable as a change point
    "33333": {
        "train_number": "33333", "train_name": "GAMMA EXP", "classes": ["SL"],
        "route": [
            _stop("SRC", "-", "08:05 (Day 1)", 0),
            _stop("HUB", "10:00 (Day 1)", "10:00 (Day 1)", 100),
            _stop("DST", "12:05 (Day 1)", "-", 250),
        ],
    },
    # Departs HUB only 10m after 11111 arrives: inside the 25m buffer
    "44444": {
        "train_number": "44444", "train_name": "DELTA EXP", "classes": ["SL"],
        "route": [
            _stop("HUB", "-", "10:10 (Day 1)", 0),
            _stop("DST", "12:10 (Day 1)", "-", 150),
        ],
    },
}


class TestFormatRunDays(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(format_run_days(["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]), "Daily")
        self.assertEqual(format_run_days(["Mon", "Wed", "Fri"]), "Mon·Wed·Fri")
        self.assertEqual(format_run_days({"MON": True, "TUE": True}), "Mon·Tue")
        self.assertEqual(format_run_days("1000100"), "Mon·Fri")
        self.assertEqual(format_run_days([]), "")


def _fixture_index() -> dict:
    idx: dict[str, list] = {}
    for tnum, td in FIXTURE.items():
        for stop in td["route"]:
            idx.setdefault(stop["station_code"], []).append((tnum, "Express/Mail", td))
    return idx


class TestFindConnections(unittest.TestCase):
    def test_finds_buffered_halt_connection_only(self):
        with patch.object(TrainsBetweenStations, "_station_index", return_value=_fixture_index()):
            tb = TrainsBetweenStations()
            tb._cat_lookup = {}
            conns = tb.find_connections("SRC", "DST")
        pairs = {(c["leg1"]["train_number"], c["leg2"]["train_number"]) for c in conns}
        self.assertEqual(pairs, {("11111", "22222")})
        self.assertEqual(conns[0]["hub"], "HUB")
        self.assertEqual(conns[0]["layover_mins"], 30)
        self.assertEqual(conns[0]["distance_km"], 250)
        self.assertEqual(conns[0]["leg1"]["duration"], "2h 00m")

    def test_same_station_returns_empty(self):
        tb = TrainsBetweenStations()
        tb._cat_lookup = {}
        self.assertEqual(tb.find_connections("SRC", "SRC"), [])


if __name__ == "__main__":
    unittest.main()
