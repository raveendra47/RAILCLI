from datetime import date
from src.services.alternate_seats import (
    AlternateSeatFinder,
    StationIndex,
    StationMeta,
    classify_status,
)


class _FakeStations(StationIndex):
    def __init__(self) -> None:
        super().__init__(path="")
        self._by_code = {
            "HWH": StationMeta("HWH", "Howrah", "West Bengal", "Howrah", "ER", 300, 22.58, 88.34, "passenger"),
            "BZA": StationMeta("BZA", "Vijayawada", "Andhra Pradesh", "Krishna", "SCR", 260, 16.51, 80.62, "passenger"),
            "OGL": StationMeta("OGL", "Ongole", "Andhra Pradesh", "Prakasam", "SCR", 95, 15.50, 80.05, "passenger"),
            "RU": StationMeta("RU", "Renigunta", "Andhra Pradesh", "Tirupati", "SCR", 140, 13.63, 79.51, "passenger"),
            "KJM": StationMeta("KJM", "Krishnarajapuram", "Karnataka", "Bangalore", "SWR", 130, 13.00, 77.68, "passenger"),
            "SBC": StationMeta("SBC", "KSR Bengaluru", "Karnataka", "Bangalore", "SWR", 240, 12.97, 77.57, "passenger"),
        }


class _FakeFare:
    def find_train(self, train_number: str):
        if train_number != "12863":
            return None, None
        return {
            "train_name": "HWH SMVB EXP",
            "route": [
                {"station_code": "HWH", "distance_km": 0, "arrival": "SRC", "departure": "20:35 (Day 1)"},
                {"station_code": "BZA", "distance_km": 1220, "arrival": "22:50 (Day 2)", "departure": "23:05 (Day 2)"},
                {"station_code": "OGL", "distance_km": 1358, "arrival": "01:10 (Day 3)", "departure": "01:12 (Day 3)"},
                {"station_code": "RU", "distance_km": 1610, "arrival": "05:15 (Day 3)", "departure": "05:25 (Day 3)"},
                {"station_code": "KJM", "distance_km": 1915, "arrival": "09:40 (Day 3)", "departure": "09:42 (Day 3)"},
                {"station_code": "SBC", "distance_km": 1930, "arrival": "10:30 (Day 3)", "departure": "DSTN"},
            ],
        }, "Superfast"

    def calculate_fare(self, train_number, from_station, to_station, class_code, quota="GN", journey_date=None):
        fares = {
            ("OGL", "SBC"): 980,
            ("BZA", "SBC"): 1180,
            ("HWH", "SBC"): 1950,
            ("OGL", "KJM"): 960,
            ("OGL", "RU"): 560,
            ("RU", "SBC"): 610,
        }
        return {"total": fares.get((from_station, to_station), 1000)}


class _FakeSA:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, date, str]] = []

    def search_route(self, frm: str, to: str, dt: date, quota: str = "GN", force_refresh: bool = False):
        self.calls.append((frm, to, dt, quota))
        # BZA departs Day 2 (23:05) while OGL departs Day 3 (01:12) -> D-1 rollover!
        if (frm, to, dt) == ("BZA", "SBC", date(2026, 12, 26)):
            return {
                "error": None,
                "trains": [{"train_number": "12863", "train_name": "HWH SMVB EXP", "classes": ["3A"], "availability": {"3A": {"status": "AVBL 19", "raw_status": "AVAILABLE-0019", "total_fare": 1180}}}],
                "by_train": {"12863": {"train_number": "12863", "train_name": "HWH SMVB EXP", "classes": ["3A"], "availability": {"3A": {"status": "AVBL 19", "raw_status": "AVAILABLE-0019", "total_fare": 1180}}}},
            }
        if (frm, to, dt) == ("OGL", "KJM", date(2026, 12, 27)):
            return {
                "error": None,
                "trains": [{"train_number": "12863", "train_name": "HWH SMVB EXP", "classes": ["3A"], "availability": {"3A": {"status": "RAC 4", "raw_status": "RAC4/RAC4", "total_fare": 960}}}],
                "by_train": {"12863": {"train_number": "12863", "train_name": "HWH SMVB EXP", "classes": ["3A"], "availability": {"3A": {"status": "RAC 4", "raw_status": "RAC4/RAC4", "total_fare": 960}}}},
            }
        return {"error": None, "trains": [], "by_train": {}}


def test_upstream_midnight_rollover_and_nearby_hub():
    sa = _FakeSA()
    finder = AlternateSeatFinder(
        seat_availability=sa,
        fare_calc=_FakeFare(),
        station_index=_FakeStations(),
        probe_delay=0.0,
    )
    direct = {
        "error": None,
        "trains": [{
            "train_number": "12863",
            "train_name": "HWH SMVB EXP",
            "classes": ["3A"],
            "availability": {"3A": {"status": "WL 18", "raw_status": "PQWL24/WL18", "total_fare": 980}},
        }],
    }
    res = finder.scan("OGL", "SBC", "2026-12-27", quota="GN", cls_code="3A", direct_result=direct)
    assert res.error is None
    # Verify D-1 rollover was probed for BZA -> SBC
    assert ("BZA", "SBC", date(2026, 12, 26), "GN") in sa.calls
    # Best option should be Confirmed AVBL 19 from BZA -> SBC with +200 delta
    assert res.alternates[0].strategy == "upstream"
    assert res.alternates[0].book_from == "BZA"
    assert res.alternates[0].fare_delta == 200
    assert res.alternates[0].boarding_eligible is True
    # Nearby Karnataka hub KJM should also be surfaced
    assert any(o.strategy == "nearby_dest" and o.book_to == "KJM" for o in res.alternates)


def test_status_ranking_order():
    assert classify_status("AVBL 25", "AVAILABLE-0025") < classify_status("RAC 6", "RAC6/RAC6")
    assert classify_status("RAC 6", "RAC6/RAC6") < classify_status("WL 10", "GNWL12/WL10")
    assert classify_status("WL 10", "GNWL12/WL10") < classify_status("WL 4", "RLWL5/WL4")
    assert classify_status("WL 4", "RLWL5/WL4") < classify_status("WL 2", "PQWL3/WL2")