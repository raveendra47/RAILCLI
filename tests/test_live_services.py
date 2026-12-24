import json
import unittest
from datetime import date
from unittest.mock import MagicMock, PropertyMock, patch
import requests

from src.services.live_status import LiveStatus
from src.services.station_live import StationLive
from src.services.seat_availability import SeatAvailability, _normalize_train_item, _shortform


class TestLiveStatus(unittest.TestCase):
    def _wrap_next_data(self, page_props: dict) -> str:
        payload = {"props": {"pageProps": page_props}}
        return f'<html><body><script id="__NEXT_DATA__" type="application/json">{json.dumps(payload)}</script></body></html>'

    def test_parse_live_response(self):
        html = self._wrap_next_data({
            "ltsData": {
                "train_number": "12776",
                "train_name": "Cocanada SF Express",
                "train_start_date": "2026-12-01",
                "source": "LPI",
                "destination": "CCT",
                "source_stn_name": None,
                "dest_stn_name": "KAKINADA TOWN (CCT)",
                "current_station_code": "BMT",
                "current_station_name": "BEGAMPET",
                "cur_stn_sta": "19:18",
                "cur_stn_std": "19:19",
                "eta": "19:22",
                "etd": "19:24",
                "delay": 5,
                "platform_number": "1",
                "distance_from_source": 18,
                "a_day": 1,
                "at_src": False,
                "at_dstn": False,
                "status": "R",
                "previous_stations": [
                    {
                        "station_code": "LPI",
                        "station_name": "LINGAMPALLI",
                        "sta": "",
                        "std": "18:55",
                        "eta": "SRC",
                        "etd": "18:55",
                        "arrival_delay": 0,
                        "departure_delay": 0,
                        "platform_number": "2",
                        "distance_from_source": 0,
                        "a_day": 1,
                    }
                ],
                "upcoming_stations": [
                    {
                        "station_code": "CCT",
                        "station_name": "KAKINADA TOWN",
                        "sta": "05:45",
                        "std": "",
                        "eta": "05:45",
                        "etd": "DSTN",
                        "arrival_delay": 0,
                        "departure_delay": 0,
                        "platform_number": "3",
                        "distance_from_source": 530,
                        "a_day": 2,
                    }
                ],
            },
            "timeTableData": [
                {
                    "train_name": "Cocanada SF Express",
                    "route": [
                        {"station_code": "LPI", "station_name": "LINGAMPALLI", "sta": 0, "std_min": 1135, "distance_from_source": 0, "day": 1, "stop": True},
                        {"station_code": "BMT", "station_name": "BEGAMPET", "sta": 1158, "std_min": 1159, "distance_from_source": 18, "day": 1, "stop": True},
                        {"station_code": "CCT", "station_name": "KAKINADA TOWN", "sta": 345, "std_min": 0, "distance_from_source": 530, "day": 2, "stop": True},
                    ],
                }
            ],
        })
        res = LiveStatus()._parse_response(html)
        self.assertEqual(res["train_number"], "12776")
        self.assertEqual(res["train_status"], "running")
        self.assertEqual(res["current_station_code"], "BMT")
        self.assertEqual(res["route"], "LPI - KAKINADA TOWN")
        self.assertEqual(len(res["stations"]), 3)
        self.assertEqual(res["stations"][1]["platform"], "PF 1")

    def test_at_src_schedule_fallback(self):
        html = self._wrap_next_data({
            "ltsData": {
                "train_number": "12776",
                "train_name": "Cocanada SF Express",
                "train_start_date": "2026-12-01",
                "source": "LPI",
                "destination": "CCT",
                "source_stn_name": "LINGAMPALLI",
                "dest_stn_name": "KAKINADA TOWN",
                "current_station_code": "LPI",
                "at_src": True,
                "at_dstn": False,
                "previous_stations": [],
                "upcoming_stations": [],
            },
            "timeTableData": [
                {
                    "route": [
                        {"station_code": "LPI", "station_name": "LINGAMPALLI", "sta": 0, "std_min": 1135, "distance_from_source": 0, "day": 1, "stop": True},
                        {"station_code": "PASS", "station_name": "SKIP", "sta": 0, "std_min": 0, "distance_from_source": 5, "day": 1, "stop": False},
                        {"station_code": "CCT", "station_name": "KAKINADA TOWN", "sta": 345, "std_min": 0, "distance_from_source": 530, "day": 2, "stop": True},
                    ],
                }
            ],
        })
        res = LiveStatus()._parse_response(html)
        self.assertEqual(res["train_status"], "yet_to_start")
        self.assertEqual([s["station_code"] for s in res["stations"]], ["LPI", "CCT"])

    def test_network_error_returns_error_dict(self):
        ls = LiveStatus()
        mock_scraper = MagicMock()
        mock_scraper.get.side_effect = requests.ConnectionError("dns failed")
        ls._scraper = mock_scraper
        res = ls.get_status("12776")
        self.assertIn("error", res)
        self.assertIn("Live status request failed", res["error"])


class TestStationLive(unittest.TestCase):
    NEW_HTML = """
    <html><body>
    <div id="divPageContent">
      <div class="sl-head"><div class="ts-head"><span class="ts-no">SC</span><span class="ts-name">Secunderabad Jn</span></div></div>
      <div class="sl-list">
        <a class="sl-row sl-dep" href="/train-running-status/12220">
          <div class="sl-time"><b>23:05</b></div>
          <div class="sl-main">
            <div class="sl-name RAJDHANI"><span class="sl-no">12220</span>LTT DURONTO</div>
            <div class="sl-route">Secunderabad Jn → Lokmanyatilak</div>
            <div class="sl-meta"><span class="sl-st sl-st-ok">On time</span><span>Starts here</span></div>
          </div>
          <div class="sl-pf"><span>PF</span><b>4</b></div>
        </a>
        <a class="sl-row sl-dep sl-arr sl-late" href="/train-running-status/07092">
          <div class="sl-time"><b>00:20</b><s>10:35</s></div>
          <div class="sl-main">
            <div class="sl-name MAIL_EXPRESS"><span class="sl-no">07092</span>DNR HYB SPL</div>
            <div class="sl-route">Danapur → Hyderabad Decan</div>
            <div class="sl-meta"><span class="sl-st sl-st-late">+13h 45m late</span><span>Arr 00:19 · Dep 00:20</span></div>
          </div>
          <div class="sl-pf sl-pf-none"><span>PF</span><b>–</b></div>
        </a>
        <a class="sl-row sl-arr" href="/train-running-status/20708">
          <div class="sl-time"><b>23:25</b></div>
          <div class="sl-main">
            <div class="sl-name SHATABDI"><span class="sl-no">20708</span>VANDE BHARAT EXP</div>
            <div class="sl-route">Visakhapatnam → Secunderabad Jn</div>
            <div class="sl-meta"><span class="sl-st sl-st-ok">On time</span><span>Ends here</span></div>
          </div>
          <div class="sl-pf"><span>PF</span><b>1</b></div>
        </a>
        <a class="sl-row sl-dep sl-arr sl-can" href="/train-running-status/07066">
          <div class="sl-time"><b>04:20</b></div>
          <div class="sl-main">
            <div class="sl-name SUPERFAST"><span class="sl-no">07066</span>SMVB CHZ SPL</div>
            <div class="sl-route">Smvt Bengaluru → Charlapalli</div>
            <div class="sl-meta"><span class="sl-st">Cancelled</span><span>Arr 04:15 · Dep 04:20</span></div>
          </div>
          <div class="sl-pf"><span>PF</span><b>–</b></div>
        </a>
      </div>
    </div>
    </body></html>
    """

    def test_parse_new_card_layout(self):
        res = StationLive()._parse_response(self.NEW_HTML, "SC")
        self.assertEqual(res["station_code"], "SC")
        self.assertEqual(res["station_name"], "Secunderabad Jn")
        self.assertEqual(len(res["trains"]), 4)

        t0, t1, t2, t3 = res["trains"]
        self.assertEqual(t0["train_number"], "12220")
        self.assertEqual(t0["category"], "RAJDHANI")
        self.assertEqual(t0["platform"], "PF4")
        self.assertEqual(t0["scheduled_arrival"], "SRC")
        self.assertEqual(t0["scheduled_departure"], "23:05")
        self.assertEqual(t0["status"], "departed")

        self.assertEqual(t1["delay_arrival_min"], 825)
        self.assertEqual(t1["scheduled_arrival"], "00:19")
        self.assertEqual(t1["scheduled_departure"], "00:20")
        self.assertEqual(t1["platform"], "")
        self.assertEqual(t1["status"], "late")

        self.assertEqual(t2["scheduled_arrival"], "23:25")
        self.assertEqual(t2["scheduled_departure"], "DSTN")
        self.assertEqual(t2["status"], "arrived")

        self.assertEqual(t3["status"], "cancelled")

    def test_parse_delay(self):
        self.assertEqual(StationLive._parse_delay("+13h 45m late"), 825)
        self.assertEqual(StationLive._parse_delay("25m"), 25)
        self.assertEqual(StationLive._parse_delay("On time"), 0)

    def test_network_error_returns_error_dict(self):
        sl = StationLive()
        mock_sess = MagicMock()
        mock_sess.get.side_effect = requests.Timeout("timed out")
        sl._session = mock_sess
        with patch("src.services.station_live.time.sleep"):
            res = sl.get_station_status("SC")
        self.assertIn("error", res)
        self.assertIn("Station live request failed", res["error"])

    def test_parse_railradar_response(self):
        payload = {
            "station": {"code": "TNKU", "name": "Tanuku"},
            "window": {"from": "10:45", "to": "18:45", "hoursBack": 2, "hoursAhead": 6},
            "trains": [
                {
                    "train": {"number": "17644", "name": "Chengalpattu Circar Express", "type": "Mail/Express", "source": "COA", "destination": "CGL"},
                    "stop": {"arrival": "16:33", "departure": "16:35", "platform": "1"},
                    "live": {"type": "upcoming", "expectedArrivalTime": "2026-12-02T16:48:00+05:30", "expectedDepartureTime": "2026-12-02T16:50:00+05:30", "delayMinutes": 15},
                },
                {
                    "train": {"number": "67283", "name": "Bhimavaram - Nidadavolu MEMU", "type": "MEMU", "source": "BVRM", "destination": "TNKU"},
                    "stop": {"arrival": "16:44", "departure": "16:45", "platform": "3"},
                    "live": {"type": "at-station", "expectedArrivalTime": "2026-12-02T16:44:00+05:30", "expectedDepartureTime": "2026-12-02T16:45:00+05:30", "delayMinutes": 0},
                },
            ],
        }
        full_board = {
            "station": {"code": "TNKU", "name": "Tanuku"},
            "trains": [
                {
                    "train": {"number": "17644", "name": "Circar Express", "type": "Mail/Express", "source": "COA", "destination": "CGL", "runDays": ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]},
                    "stop": {"sequence": 21, "arrival": "16:33", "departure": "16:35", "arrivalDay": 1, "distance": 103.9, "stopType": "halt"},
                },
                {
                    "train": {"number": "07426", "name": "Secunderabad Special", "type": "Special", "source": "CCT", "destination": "SC", "runDays": ["mon"]},
                    "stop": {"sequence": 4, "arrival": "01:28", "departure": "01:30", "arrivalDay": 2, "distance": 98.0, "stopType": "halt"},
                },
            ],
        }
        flight = json.dumps("x:" + json.dumps({"liveData": payload, "fullBoardData": full_board}))
        html = f"<html><body><script>self.__next_f.push([1,{flight}])</script></body></html>"
        res = StationLive()._parse_railradar_response(html, "TNKU")
        self.assertEqual(res["station_code"], "TNKU")
        self.assertEqual(res["station_name"], "Tanuku")
        self.assertEqual(len(res["trains"]), 2)
        t0, t1 = res["trains"]
        self.assertEqual(t0["status"], "late")
        self.assertEqual(t0["delay_arrival_min"], 15)
        self.assertEqual(t0["actual_arrival"], "16:48")
        self.assertEqual(t0["platform"], "PF1")
        self.assertEqual(t0["source"], "railradar")
        self.assertEqual(t1["scheduled_departure"], "DSTN")
        self.assertEqual(t1["live_type"], "at-station")
        # daily_schedule sorted ascending by arrival (01:28 before 16:33) with frequency labels
        sched = res["daily_schedule"]
        self.assertEqual([r["train_number"] for r in sched], ["07426", "17644"])
        self.assertEqual(sched[0]["frequency"], "Weekly")
        self.assertEqual(sched[0]["run_days"], ["Mon"])
        self.assertEqual(sched[1]["frequency"], "Daily")


class TestSeatAvailability(unittest.TestCase):
    def test_shortform(self):
        self.assertEqual(_shortform("AVAILABLE-42"), "AVBL 42")
        self.assertEqual(_shortform("RAC/10"), "RAC 10")
        self.assertEqual(_shortform("GNWL 5/WL 4"), "WL 4")
        self.assertEqual(_shortform("PQWL/12"), "WL 12")
        self.assertEqual(_shortform("NOT AVAILABLE"), "REGRET")
        self.assertEqual(_shortform("CURR_AVBL"), "CURR AVBL")

    def test_get_availability_parses_dates_and_handles_null_date_format(self):
        sa = SeatAvailability()
        raw = {
            "trainNumber": "12776",
            "trainName": "Cocanada SF Express",
            "fromStnCode": "BMT",
            "toStnCode": "TNKU",
            "fromStnName": "BEGAMPET",
            "toStnName": "TANUKU",
            "runningDays": "1000000",
            "avlClasses": ["3E"],
            "availabilityCache": {
                "3E": {
                    "availability": "GNWL 5/WL 4",
                    "availabilityDisplayName": "GNWL 5/WL 4",
                    "fare": 785,
                    "quota": "GN",
                }
            },
        }
        norm = _normalize_train_item(raw, date(2026, 12, 9), "GN")
        route_result = {"error": None, "trains": [norm], "by_train": {"12776": norm}}
        with patch.object(sa, "search_route", return_value=route_result):
            res = sa.get_availability("12776", "2026-12-09", "BMT", "TNKU", "3E", "GN")
        self.assertEqual(res["train_name"], "Cocanada SF Express")
        self.assertEqual(res["dates"][0]["status"], "WL 4")
        self.assertEqual(res["dates"][0]["date_label"], "09 Dec")
        self.assertEqual(res["dates"][0]["total_fare"], 785)
        self.assertTrue(res["run_days"]["MON"])
        self.assertFalse(res["run_days"]["TUE"])

    def test_network_and_json_errors(self):
        sa = SeatAvailability()
        mock_sess = MagicMock()
        mock_sess.get.side_effect = requests.ConnectionError("offline")
        with patch.object(SeatAvailability, "session", new_callable=PropertyMock, return_value=mock_sess):
            res = sa.get_availability("12776", "2026-12-09", "BMT", "TNKU", "3E", "GN")
        self.assertIn("error", res)
        self.assertIn("offline", res["error"])

        bad_resp = MagicMock(status_code=200)
        bad_resp.json.side_effect = ValueError("not json")
        mock_sess.get.side_effect = None
        mock_sess.get.return_value = bad_resp
        with patch.object(SeatAvailability, "session", new_callable=PropertyMock, return_value=mock_sess):
            res2 = sa.get_availability("12776", "2026-12-09", "BMT", "TNKU", "3E", "GN")
        self.assertIn("error", res2)
        self.assertIn("not json", res2["error"])


if __name__ == "__main__":
    unittest.main()
