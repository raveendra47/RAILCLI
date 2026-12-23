import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from rich.console import Console

from src.cli.coach import cli_coach
from src.cli.status import cli_status
from src.display import coach as coach_display
from src.display import status as status_display
from src.services import platform_layout
from src.services.coach_position import CoachPosition, kind_for, normalize_railradar


def _rake(*entries):
    return [{"code": code, "category": cat, "classType": ct, "className": name, "totalBerths": berths}
            for code, cat, ct, name, berths in entries]


STANDARD_RAKE = _rake(
    ("ENG", "loco", "LOCO", "Locomotive Engine", 0),
    ("EOG", "slrd", "EOG", "Power Generator Car (EOG)", 0),
    ("GS", "gen", "GEN", "General Unreserved (GS)", 90),
    ("S1", "sl", "SL", "Sleeper Class (SL)", 80),
    ("B1", "3a", "3A", "AC 3 Tier (3A)", 72),
    ("B2", "3a", "3A", "AC 3 Tier (3A)", 72),
    ("A1", "2a", "2A", "AC 2 Tier (2A)", 48),
    ("SLR", "slrd", "SLRD", "Luggage and Brake Van", 0),
)


class TestNormalizeRailRadar(unittest.TestCase):
    def test_standard_rake_front_loco_and_positions(self):
        payload = {"data": {"trainNumber": "12951", "trainName": "Mumbai Rajdhani",
                            "rake": STANDARD_RAKE}}
        res = normalize_railradar(payload, "12951")
        self.assertEqual([c["code"] for c in res["coaches"]],
                         ["EOG", "GS", "S1", "B1", "B2", "A1", "SLR"])
        self.assertEqual([c["position"] for c in res["coaches"]], [1, 2, 3, 4, 5, 6, 7])
        self.assertTrue(res["front_loco"])
        self.assertFalse(res["rear_loco"])
        self.assertEqual(res["rake_profile"], "standard")
        self.assertEqual(res["coaches"][3]["kind"], "ac3")
        self.assertEqual(res["coaches"][0]["chip"], "Generator")

    def test_station_variation_formation_and_platform(self):
        flipped = list(reversed(STANDARD_RAKE))
        payload = {"data": {"trainNumber": "12951", "trainName": "Mumbai Rajdhani",
                            "rake": STANDARD_RAKE,
                            "stationVariations": {"stops": {
                                "NDLS": {"platform": "3", "coaches": flipped}}}}}
        res = normalize_railradar(payload, "12951", "NDLS")
        self.assertEqual(res["coaches"][0]["code"], "SLR")
        self.assertEqual(res["platform"], "3")
        self.assertEqual(res["formation_station"], "NDLS")
        self.assertFalse(res["front_loco"])  # engine now at rear of reversed formation
        self.assertTrue(res["rear_loco"])

    def test_vande_bharat_aero_ends(self):
        rake = _rake(("C1", "cc", "CC", "AC Chair Car", 52), ("C2", "cc", "CC", "AC Chair Car", 52),
                     ("E1", "ec", "EC", "Executive Chair Car", 40))
        payload = {"data": {"trainNumber": "22209", "trainName": "Vande Bharat Express", "rake": rake}}
        res = normalize_railradar(payload, "22209")
        self.assertEqual(res["rake_profile"], "vande-bharat")
        self.assertTrue(res["aero_ends"])
        self.assertFalse(res["front_loco"])
        self.assertFalse(res["rear_loco"])

    def test_push_pull_dual_loco(self):
        rake = [STANDARD_RAKE[0]] + STANDARD_RAKE[1:] + [dict(STANDARD_RAKE[0])]
        payload = {"data": {"trainNumber": "11111", "trainName": "Some Express", "rake": rake}}
        res = normalize_railradar(payload, "11111")
        self.assertEqual(res["rake_profile"], "push-pull")
        self.assertTrue(res["front_loco"] and res["rear_loco"])

    def test_coach_position_string_fallback_and_empty(self):
        res = normalize_railradar(
            {"data": {"trainNumber": "99999", "coachPosition": "ENG-S1-B1-SLRD"}}, "99999")
        self.assertEqual([c["code"] for c in res["coaches"]], ["S1", "B1", "SLRD"])
        self.assertEqual(res["coaches"][0]["kind"], "sleeper")
        with self.assertRaises(ValueError):
            normalize_railradar({"data": {"trainNumber": "99999", "rake": []}}, "99999")

    def test_kind_for_fallbacks(self):
        self.assertEqual(kind_for({"code": "ENG"}), "loco")
        self.assertEqual(kind_for({"code": "H1"}), "ac1")
        self.assertEqual(kind_for({"code": "B2"}), "ac3")
        self.assertEqual(kind_for({"code": "PC"}), "pantry")
        self.assertEqual(kind_for({"code": "SLRD"}), "luggage")

    def test_invalid_train_number_no_fetch(self):
        res = CoachPosition().get_coach_position("123")
        self.assertIn("error", res)


class _StubFC:
    def __init__(self, codes):
        self._codes = codes

    def find_train(self, _num):
        return {"route": [{"station_code": c} for c in self._codes]}, "Express/Mail"


class TestEngineDirection(unittest.TestCase):
    def setUp(self):
        self._old_fc, self._old_coords = coach_display._FC, coach_display._COORDS
        coach_display._COORDS = {"AAA": (77.0, 28.0), "BBB": (79.0, 28.0), "CCC": (81.0, 28.0), "NEAR": (77.02, 28.0)}

    def tearDown(self):
        coach_display._FC, coach_display._COORDS = self._old_fc, self._old_coords

    def test_eastbound_including_terminus(self):
        coach_display._FC = _StubFC(["AAA", "BBB", "CCC"])
        self.assertEqual(coach_display.engine_direction("11111", "AAA"), "EAST")
        self.assertEqual(coach_display.engine_direction("11111", "BBB"), "EAST")
        # Terminus: travel direction is away from previous station (regression)
        self.assertEqual(coach_display.engine_direction("11111", "CCC"), "EAST")

    def test_direction_scans_past_nearby_stops(self):
        # Immediate neighbour only 0.02deg east: scan ahead to a clear change
        coach_display._FC = _StubFC(["AAA", "NEAR", "CCC"])
        self.assertEqual(coach_display.engine_direction("11111", "AAA"), "EAST")

    def test_westbound_including_terminus(self):
        coach_display._FC = _StubFC(["CCC", "BBB", "AAA"])
        self.assertEqual(coach_display.engine_direction("11111", "AAA"), "WEST")
        self.assertEqual(coach_display.engine_direction("11111", "CCC"), "WEST")


class TestZoneSpans(unittest.TestCase):
    def test_front_middle_rear(self):
        kinds = ["general", "sleeper", "sleeper", "pantry", "ac3", "ac3", "ac2", "ac1", "luggage"]
        self.assertEqual(coach_display._zone_spans(kinds), [
            (0, 3, "Front Zone (Gen/Sleeper)"),
            (3, 6, "Middle (Pantry/AC)"),
            (6, 9, "Rear Zone (2A/1A/SLR)"),
        ])

    def test_all_general_single_front_zone(self):
        self.assertEqual(coach_display._zone_spans(["general", "general"]),
                         [(0, 2, "Front Zone (Gen/Sleeper)")])
        self.assertEqual(coach_display._zone_spans([]), [])


class TestPlatformLayout(unittest.TestCase):
    def _write(self, payload):
        tmp = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        json.dump(payload, tmp)
        tmp.close()
        self.addCleanup(lambda: Path(tmp.name).unlink(missing_ok=True))
        return Path(tmp.name)

    def test_verified_layout_validated(self):
        path = self._write({"stations": {"NDLS": {"platforms": {"3": {
            "verified": True, "marker_count": 22,
            "fob_stairs": {"name": "Main FOB Stairs", "marker": 10},
            "coach_wait_points": {"B2": {"marker": 15, "distance_m": 45, "direction": "EAST"},
                                   "XX": {"marker": 99, "distance_m": -1, "direction": "UP"}}}}}}})
        with mock.patch.object(platform_layout, "_LAYOUT_FILE", path):
            layout = platform_layout.get_platform_layout("NDLS", "3")
        self.assertEqual(layout["marker_count"], 22)
        self.assertEqual(layout["fob_stairs"]["marker"], 10)
        self.assertEqual(layout["coach_wait_points"]["B2"]["distance_m"], 45.0)
        self.assertNotIn("XX", layout["coach_wait_points"])  # out-of-range marker dropped

    def test_unverified_or_missing_returns_none(self):
        path = self._write({"stations": {"NDLS": {"platforms": {"3": {"verified": False, "marker_count": 22}}}}})
        with mock.patch.object(platform_layout, "_LAYOUT_FILE", path):
            self.assertIsNone(platform_layout.get_platform_layout("NDLS", "3"))
            self.assertIsNone(platform_layout.get_platform_layout("BPL", "1"))


class TestDisplayAndCli(unittest.TestCase):
    def _data(self):
        payload = {"data": {"trainNumber": "12626", "trainName": "Kerala Express",
                            "rake": STANDARD_RAKE,
                            "stationVariations": {"stops": {"NDLS": {"platform": "3"}}}}}
        return normalize_railradar(payload, "12626", "NDLS")

    def test_coach_lines_highlight_and_summary(self):
        lines = coach_display.coach_lines(self._data(), "B2")
        text = "\n".join(lines)
        self.assertIn("YOU ARE HERE", text)
        self.assertIn("B2", text)
        self.assertIn("Platform: 3", text)
        self.assertIn("from Engine", text)
        self.assertIn("Coach-order reference only", text)  # no verified layout on disk path
        self.assertIn("[★ B2 ★]", text)
        self.assertIn("┌─", text)
        self.assertIn("[▲ Main FOB Stairs: Not mapped]", text)

    def test_verified_layout_wait_point_rendered(self):
        layout = {"marker_count": 22,
                  "fob_stairs": {"name": "Main FOB Stairs", "marker": 10},
                  "coach_wait_points": {"B2": {"marker": 15, "distance_m": 45.0, "direction": "EAST"}}}
        with mock.patch.object(coach_display, "get_platform_layout", return_value=layout):
            text = "\n".join(coach_display.coach_lines(self._data(), "B2"))
        self.assertIn("Marker #10", text)
        self.assertIn("Marker #15 for Coach B2", text)
        self.assertIn("45m East", text)

    def test_cli_json_and_rake(self):
        stub_data = self._data()
        with mock.patch("src.cli.coach.CoachPosition") as MockCP:
            MockCP.return_value.get_coach_position.return_value = stub_data
            buf = io.StringIO()
            with redirect_stdout(buf):
                cli_coach(["12626", "--station", "NDLS"])
            out = json.loads(buf.getvalue())
            self.assertEqual(out["train_number"], "12626")
            self.assertEqual(out["platform"], "3")

            buf = io.StringIO()
            fake_console = Console(file=buf, width=120, force_terminal=False)
            with mock.patch.object(coach_display, "_rich_console", fake_console):
                with redirect_stdout(buf):
                    cli_coach(["12626", "--station", "NDLS", "--coach", "B2", "--rake"])
            self.assertIn("YOU ARE HERE", buf.getvalue())


class TestRakeLinesAndStatus(unittest.TestCase):
    def _coach_data(self):
        payload = {"data": {"trainNumber": "12626", "trainName": "Kerala Express",
                            "rake": STANDARD_RAKE,
                            "stationVariations": {"stops": {"NDLS": {"platform": "3"}}}}}
        return normalize_railradar(payload, "12626", "NDLS")

    def test_rake_lines_selected_and_unselected(self):
        data = self._coach_data()
        selected = "\n".join(line.plain for line in coach_display.rake_lines(data, "B2"))
        self.assertIn("[★ B2 ★]", selected)
        self.assertIn("YOU ARE HERE", selected)
        plain = "\n".join(line.plain for line in coach_display.rake_lines(data, ""))
        self.assertNotIn("★", plain)
        self.assertIn("[B2]", plain)

    def test_rake_tokens_packing_and_selection(self):
        rows = coach_display.rake_tokens(self._coach_data(), "B2", max_width=40)
        flat = [t for row in rows for t in row]
        sel = [t for t in flat if t.get("selected")]
        self.assertEqual([t["code"] for t in sel], ["B2"])
        self.assertTrue(any(t["label"] == "[★ B2 ★]" for t in flat))
        for row in rows:
            joined = "=".join(t["label"] for t in row)
            self.assertTrue(len(joined) <= 40 or len(row) == 1)

    def test_rake_tokens_unselected(self):
        rows = coach_display.rake_tokens(self._coach_data(), "", max_width=120)
        self.assertFalse(any(t.get("selected") for row in rows for t in row))

    def _status_result(self):
        def stn(code, name, km, arr, dep):
            return {"station_code": code, "station_name": name, "distance_km": km,
                    "scheduled_arrival": arr, "scheduled_departure": dep,
                    "actual_arrival": "", "actual_departure": "",
                    "delay_arrival": 0, "delay_departure": 0, "day": 1, "platform": "3"}
        return {"train_number": "12626", "train_name": "KERALA EXPRESS", "date": "24-12-2026",
                "train_status": "running", "current_station_code": "NDLS",
                "stations": [stn("NDLS", "NEW DELHI", 0, "-", "20:10"),
                             stn("AGC", "AGRA CANTT", 195, "22:05", "22:07"),
                             stn("BPL", "BHOPAL JN", 701, "01:05", "01:10")]}

    def test_status_panel_includes_rake_when_coach_given(self):
        buf = io.StringIO()
        with mock.patch.object(status_display, "_rich_console",
                               Console(file=buf, width=120, force_terminal=False)):
            status_display.print_status_result(self._status_result(),
                                               coach_data=self._coach_data(), selected_coach="B2")
        text = buf.getvalue()
        self.assertIn("Coach rake (from NDLS)", text)
        self.assertIn("[★ B2 ★]", text)
        self.assertIn("YOU ARE HERE", text)

    def test_status_panel_without_coach_unchanged(self):
        buf = io.StringIO()
        with mock.patch.object(status_display, "_rich_console",
                               Console(file=buf, width=120, force_terminal=False)):
            status_display.print_status_result(self._status_result())
        self.assertNotIn("YOU ARE HERE", buf.getvalue())

    def test_cli_status_json_includes_coach_position(self):
        richbuf, outbuf = io.StringIO(), io.StringIO()
        with mock.patch("src.cli.status.LiveStatus") as ML, \
             mock.patch("src.cli.status.CoachPosition") as MC, \
             mock.patch.object(status_display, "_rich_console",
                               Console(file=richbuf, width=120, force_terminal=False)):
            ML.return_value.get_status.return_value = self._status_result()
            MC.return_value.get_coach_position.return_value = self._coach_data()
            with redirect_stdout(outbuf):
                cli_status(["12626", "--coach", "B2"])
        out = json.loads(outbuf.getvalue())
        self.assertIn("B2", [c["code"] for c in out["coach_position"]["coaches"]])
        self.assertIn("[★ B2 ★]", richbuf.getvalue())

    def test_cli_status_coach_failure_degrades(self):
        richbuf, outbuf = io.StringIO(), io.StringIO()
        with mock.patch("src.cli.status.LiveStatus") as ML, \
             mock.patch("src.cli.status.CoachPosition") as MC, \
             mock.patch.object(status_display, "_rich_console",
                               Console(file=richbuf, width=120, force_terminal=False)):
            ML.return_value.get_status.return_value = self._status_result()
            MC.return_value.get_coach_position.return_value = {"error": "boom"}
            with redirect_stdout(outbuf):
                cli_status(["12626", "--coach", "B2"])
        out = json.loads(outbuf.getvalue())
        self.assertNotIn("coach_position", out)
        self.assertNotIn("YOU ARE HERE", richbuf.getvalue())


if __name__ == "__main__":
    unittest.main()
