from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.services.pnr_lookup import PNRLookup, norm_kind, norm_status, CNF, RAC, WL, CAN, UNKNOWN
from src.services.pnr_alert import (
    build_notifier,
    check_pnr_once,
    find_transitions,
    format_alert_message,
    format_telegram_html,
    parse_notify_channels,
    send_test_alert,
    status_map,
    watch_pnr,
)
from src.services.validators import validate_pnr


def pax(number, kind, current=None):
    return {"number": number, "kind": kind, "current_status": current or kind}


def data(found=True, passengers=None, statuses=None):
    return {"found": found, "passengers": passengers or [], "statuses": statuses or []}


class TestValidatePnr(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(validate_pnr("1234567890"), (True, "1234567890"))
        self.assertEqual(validate_pnr(" 1234567890 "), (True, "1234567890"))

    def test_invalid(self):
        for bad in ["", "123456789", "12345678901", "12345678a0", "abcdefghij", "12 34567890"]:
            ok, _ = validate_pnr(bad)
            self.assertFalse(ok, bad)


class TestNormKind(unittest.TestCase):
    def test_kinds(self):
        self.assertEqual(norm_kind("CNF"), CNF)
        self.assertEqual(norm_kind("Confirmed"), CNF)
        self.assertEqual(norm_kind("RAC 5"), RAC)
        self.assertEqual(norm_kind("RAC"), RAC)
        self.assertEqual(norm_kind("WL 12"), WL)
        self.assertEqual(norm_kind("GNWL137/WL65"), WL)
        self.assertEqual(norm_kind("CKWL 3"), WL)
        self.assertEqual(norm_kind("PQWL4"), WL)
        self.assertEqual(norm_kind("RLWL2"), WL)
        self.assertEqual(norm_kind("Cancelled"), CAN)
        self.assertEqual(norm_kind("CAN"), CAN)
        self.assertEqual(norm_kind(""), UNKNOWN)
        self.assertEqual(norm_kind("whatever"), UNKNOWN)

    def test_norm_status(self):
        self.assertEqual(norm_status("RAC 5"), "RAC 5")
        self.assertEqual(norm_status("RAC/10"), "RAC 10")
        self.assertEqual(norm_status("RAC"), "RAC")
        self.assertEqual(norm_status("GNWL137/WL65"), "WL 65")
        self.assertEqual(norm_status("WL 12"), "WL 12")
        self.assertEqual(norm_status("CNF"), CNF)
        self.assertEqual(norm_status("Cancelled"), CAN)


class TestStatusMap(unittest.TestCase):
    def test_per_passenger(self):
        d = data(passengers=[pax(1, RAC), pax(2, CNF)])
        self.assertEqual(status_map(d), {"p1": RAC, "p2": CNF})

    def test_fallback_statuses(self):
        d = data(statuses=[RAC, CNF])
        self.assertEqual(status_map(d), {"0": RAC, "1": CNF})

    def test_not_found_empty(self):
        self.assertEqual(status_map(data(found=False, statuses=[CNF])), {})


class TestTransitions(unittest.TestCase):
    def test_rac_to_cnf_default(self):
        prev = {"p1": RAC}
        curr = {"p1": CNF}
        ev = find_transitions(prev, curr, "rac_to_cnf")
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0]["from"], RAC)
        self.assertEqual(ev[0]["to"], CNF)

    def test_stays_cnf_no_refire(self):
        self.assertEqual(find_transitions({"p1": CNF}, {"p1": CNF}, "rac_to_cnf"), [])

    def test_wl_to_cnf_not_default_trigger(self):
        self.assertEqual(find_transitions({"p1": WL}, {"p1": CNF}, "rac_to_cnf"), [])

    def test_to_cnf_trigger(self):
        self.assertEqual(len(find_transitions({"p1": WL}, {"p1": CNF}, "to_cnf")), 1)
        self.assertEqual(len(find_transitions({"p1": RAC}, {"p1": CNF}, "to_cnf")), 1)

    def test_any_change_trigger(self):
        self.assertEqual(len(find_transitions({"p1": WL}, {"p1": RAC}, "any_change")), 1)
        self.assertEqual(find_transitions({"p1": RAC}, {"p1": RAC}, "any_change"), [])

    def test_new_key_ignored(self):
        self.assertEqual(find_transitions({}, {"p1": CNF}, "any_change"), [])

    def test_per_passenger_independent(self):
        prev = {"p1": RAC, "p2": CNF}
        curr = {"p1": CNF, "p2": CNF}
        ev = find_transitions(prev, curr, "rac_to_cnf")
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0]["key"], "p1")


class TestParseResults(unittest.TestCase):
    SAMPLE = """
    <html><body>
    <div>Train No. 12345</div><div>Train Name: TEST EXPRESS</div>
    <div>Journey Date: 01-Dec-2026</div><div>From: ABC</div><div>To: XYZ</div>
    <div>Class: 3A</div><div>Chart Prepared</div>
    <table>
      <tr><th>Passenger</th><th>Booking Status</th><th>Current Status</th><th>Coach</th><th>Berth</th></tr>
      <tr><td>1</td><td>RAC 5</td><td>CNF</td><td>B3</td><td>12</td></tr>
      <tr><td>2</td><td>WL 3</td><td>RAC 2</td><td>B3</td><td>14</td></tr>
    </table>
    </body></html>
    """

    def test_parse_synthetic(self):
        d = PNRLookup()._parse_results(self.SAMPLE)
        self.assertEqual(d["train_number"], "12345")
        self.assertEqual(d["train_name"], "TEST EXPRESS")
        self.assertEqual(d["source_station"], "ABC")
        self.assertEqual(d["destination_station"], "XYZ")
        self.assertEqual(d["travel_class"], "3A")
        self.assertTrue(d["chart_prepared"])
        self.assertEqual(len(d["passengers"]), 2)
        p1, p2 = d["passengers"]
        self.assertEqual(p1["number"], 1)
        self.assertEqual(p1["kind"], CNF)
        self.assertEqual(p1["booking_status"], "RAC 5")
        self.assertEqual(p1["current_status"], CNF)
        self.assertEqual(p1["coach"], "B3")
        self.assertEqual(p1["berth"], "12")
        self.assertEqual(p2["kind"], RAC)
        self.assertEqual(p2["booking_status"], "WL 3")
        self.assertEqual(p2["current_status"], "RAC 2")
        self.assertEqual(p2["coach"], "B3")
        self.assertEqual(p2["berth"], "14")
        self.assertIn(CNF, d["statuses"])
        self.assertIn("RAC 5", d["statuses"])

    def test_chart_not_prepared(self):
        d = PNRLookup()._parse_results("<div>Chart Not Prepared</div>")
        self.assertFalse(d["chart_prepared"])

    def test_next_data_fallback(self):
        html = """
        <html><body>
        <script id="__NEXT_DATA__" type="application/json">
        {"props":{"pageProps":{"pnrData":{"trainNo":"12951","trainName":"MUMBAI RAJDHANI","src":"MMCT","dest":"NDLS","journeyClass":"2A","quota":"GN"}}}}
        </script>
        </body></html>
        """
        d = PNRLookup()._parse_results(html)
        self.assertEqual(d["train_number"], "12951")
        self.assertEqual(d["train_name"], "MUMBAI RAJDHANI")
        self.assertEqual(d["source_station"], "MMCT")
        self.assertEqual(d["destination_station"], "NDLS")
        self.assertEqual(d["travel_class"], "2A")
        self.assertEqual(d["quota"], "GN")

    def test_parse_railyatri_dom(self):
        html = """
        <html><body>
        <div class="pnr-search-result-blk">
          <div class="pnr-search-result-title">
            <p class="chart-status-txt">NOT PREPARED</p>
          </div>
          <div class="pnr-search-result-info">
            <div class="train-info">
              <p class="pnr-normal-font"><span class="nameTitle">TRAIN NAME :</span>
                <a href="/time-table/12776"><span>12776 <span>&#8210; Cocanada SF Express</span></span></a>
              </p>
            </div>
            <div class="train-route">
              <div><p class="pnr-normal-font">FROM</p><p class="pnr-bold-txt">BEGAMPET | BMT</p></div>
              <div><p class="pnr-normal-font">TO</p><p class="pnr-bold-txt">TANUKU | TNKU</p></div>
            </div>
            <div class="boarding-detls">
              <div><p class="pnr-normal-font">DAY OF BOARDING</p><p class="pnr-bold-txt">09-12-2026</p></div>
              <div><p class="pnr-normal-font">CLASS</p><p class="pnr-bold-txt">3E</p></div>
            </div>
          </div>
          <div id="status">
            <ul class="pasListUL">
              <li class="PNRPasList">
                <span class="paxListCount">1.</span>
                <div class="chart-stats PNR_status">
                  <div><p class="pnr-bold-txt statusType">RAC/10</p></div>
                  <div><p class="pnr-bold-txt statusType">RAC/10</p></div>
                  <div><p class="pnr-bold-txt statusType">--</p></div>
                </div>
              </li>
              <li class="PNRPasList">
                <span class="paxListCount">2.</span>
                <div class="chart-stats PNR_status">
                  <div><p class="pnr-bold-txt statusType">WL/5</p></div>
                  <div><p class="pnr-bold-txt statusType">CNF</p></div>
                  <div><p class="pnr-bold-txt statusType">B2/44</p></div>
                </div>
              </li>
            </ul>
          </div>
        </div>
        <div>Footer text mentioning CAN RAC WL</div>
        </body></html>
        """
        d = PNRLookup()._parse_results(html)
        self.assertEqual(d["train_number"], "12776")
        self.assertEqual(d["train_name"], "Cocanada SF Express")
        self.assertEqual(d["source_station"], "BEGAMPET | BMT")
        self.assertEqual(d["destination_station"], "TANUKU | TNKU")
        self.assertEqual(d["journey_date"], "09-12-2026")
        self.assertEqual(d["travel_class"], "3E")
        self.assertFalse(d["chart_prepared"])
        self.assertEqual(len(d["passengers"]), 2)
        self.assertEqual(d["passengers"][0]["current_status"], "RAC 10")
        self.assertEqual(d["passengers"][0]["kind"], RAC)
        self.assertIsNone(d["passengers"][0]["coach"])
        self.assertEqual(d["passengers"][1]["current_status"], CNF)
        self.assertEqual(d["passengers"][1]["coach"], "B2")
        self.assertEqual(d["passengers"][1]["berth"], "44")
        self.assertNotIn(CAN, d["statuses"])


class TestDisplayPnr(unittest.TestCase):
    def test_print_pnr_result_renders(self):
        import io
        from rich.console import Console
        from src.display import pnr as pnr_display

        buf = io.StringIO()
        orig = pnr_display._rich_console
        pnr_display._rich_console = Console(file=buf, force_terminal=False, width=100)
        try:
            parsed = PNRLookup()._parse_results(TestParseResults.SAMPLE)
            parsed.update({"pnr": "1234567890", "found": True})
            pnr_display.print_pnr_result(parsed)
            pnr_display.print_pnr_result({"pnr": "1234567890", "found": False, "error": "Not found"})
        finally:
            pnr_display._rich_console = orig

        out = buf.getvalue()
        self.assertIn("1234567890", out)
        self.assertIn("TEST EXPRESS", out)
        self.assertIn("RAC 2", out)
        self.assertIn("Not found", out)


class TestWatch(unittest.TestCase):
    def _fetch_seq(self, seq):
        it = iter(seq)
        return lambda pnr: next(it)

    def test_rac_to_cnf_fires_once_and_stops(self):
        seq = [
            data(passengers=[pax(1, RAC)]),
            data(passengers=[pax(1, RAC)]),
            data(passengers=[pax(1, CNF)]),
        ]
        events = []
        result = watch_pnr(
            None, "1234567890", interval=0, fetch=self._fetch_seq(seq),
            notify=events.append, sleep=lambda s: None,
        )
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["from"], RAC)
        self.assertEqual(events[0]["to"], CNF)
        self.assertEqual(events[0]["pnr"], "1234567890")
        self.assertTrue(result["found"])

    def test_no_event_when_never_rac(self):
        seq = [data(passengers=[pax(1, WL)]), data(passengers=[pax(1, CNF)])]
        events = []
        watch_pnr(None, "1234567890", interval=0, trigger="rac_to_cnf",
                  fetch=self._fetch_seq(seq), notify=events.append, sleep=lambda s: None)
        self.assertEqual(events, [])

    def test_to_cnf_trigger_fires_on_wl(self):
        seq = [data(passengers=[pax(1, WL)]), data(passengers=[pax(1, CNF)])]
        events = []
        watch_pnr(None, "1234567890", interval=0, trigger="to_cnf",
                  fetch=self._fetch_seq(seq), notify=events.append, sleep=lambda s: None)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["from"], WL)

    def test_not_found_does_not_crash_or_stop(self):
        seq = [data(found=False), data(passengers=[pax(1, CNF)])]
        events = []
        result = watch_pnr(None, "1234567890", interval=0,
                           fetch=self._fetch_seq(seq), notify=events.append, sleep=lambda s: None)
        self.assertTrue(result["found"])

    def test_max_polls(self):
        calls = {"n": 0}

        def fetch(pnr):
            calls["n"] += 1
            return data(passengers=[pax(1, RAC)])

        watch_pnr(None, "1234567890", interval=0, max_polls=3,
                  fetch=fetch, notify=lambda e: None, sleep=lambda s: None)
        self.assertEqual(calls["n"], 3)

    def test_invalid_trigger(self):
        with self.assertRaises(ValueError):
            watch_pnr(None, "1234567890", trigger="nope", fetch=lambda p: data())


class TestAlertsAndOnce(unittest.TestCase):
    def test_parse_notify_channels(self):
        self.assertEqual(parse_notify_channels(None), ["console"])
        self.assertEqual(parse_notify_channels("telegram,email"), ["telegram", "email"])
        self.assertEqual(parse_notify_channels("all"), ["console", "telegram", "email"])
        with self.assertRaises(ValueError):
            parse_notify_channels("sms")

    def test_format_alert_message(self):
        d = {
            "train_number": "12776",
            "train_name": "Cocanada SF Express",
            "source_station": "BMT",
            "destination_station": "TNKU",
            "journey_date": "09-12-2026",
            "travel_class": "3E",
            "chart_prepared": False,
            "passengers": [{"number": 1, "current_status": "RAC 10", "kind": RAC}],
        }
        subj, body = format_alert_message({"pnr": "5005875672", "key": "p1", "from": RAC, "to": CNF, "data": d})
        self.assertIn("5005875672", subj)
        self.assertIn("RAC -> CNF", body)
        self.assertIn("12776 Cocanada SF Express", body)
        self.assertIn("Passenger 1: RAC 10", body)

        subj_t, body_t = format_alert_message({"pnr": "5005875672", "test": True, "data": d})
        self.assertIn("Test Alert", subj_t)
        self.assertIn("[PNR TEST ALERT]", body_t)

    def test_format_telegram_html(self):
        d = {
            "train_number": "12776",
            "train_name": "Cocanada SF & Express",
            "source_station": "BEGAMPET | BMT",
            "destination_station": "TANUKU | TNKU",
            "journey_date": "09-12-2026",
            "travel_class": "3E",
            "chart_prepared": False,
            "passengers": [{"number": 1, "booking_status": "RAC 10", "current_status": "RAC 10", "kind": RAC}],
        }
        msg = format_telegram_html({"pnr": "5005875672", "test": True, "data": d})
        self.assertIn("<b>PNR TEST ALERT</b>", msg)
        self.assertIn("<code>5005875672</code>", msg)
        self.assertIn("Cocanada SF &amp; Express", msg)
        self.assertIn("BEGAMPET (BMT)", msg)
        self.assertIn("RAC 10", msg)

    def test_build_notifier_dispatches_telegram_and_email(self):
        with patch("src.services.pnr_alert.send_telegram") as tg, patch("src.services.pnr_alert.send_email") as em:
            notify = build_notifier(["telegram", "email"], raise_on_error=True)
            notify({"pnr": "5005875672", "key": "p1", "from": RAC, "to": CNF, "data": {}})
            tg.assert_called_once()
            em.assert_called_once()

    def test_check_pnr_once_persists_state_and_alerts_on_transition(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            events = []

            r1 = check_pnr_once(
                None, "5005875672", state_file=state_path, trigger="to_cnf",
                notify=events.append, fetch=lambda p: data(passengers=[pax(1, RAC, "RAC 10")]),
            )
            self.assertTrue(r1["initialized"])
            self.assertEqual(events, [])
            self.assertFalse(r1["done"])

            # Failed fetch should not clobber stored state
            r_err = check_pnr_once(
                None, "5005875672", state_file=state_path, trigger="to_cnf",
                notify=events.append, fetch=lambda p: data(found=False),
            )
            self.assertFalse(r_err["found"])
            self.assertEqual(events, [])

            # Transition RAC -> CNF should fire alert and mark done
            r2 = check_pnr_once(
                None, "5005875672", state_file=state_path, trigger="to_cnf",
                notify=events.append, fetch=lambda p: data(passengers=[pax(1, CNF, "CNF")]),
            )
            self.assertTrue(r2["done"])
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["from"], RAC)
            self.assertEqual(events[0]["to"], CNF)

    def test_send_test_alert(self):
        events = []
        send_test_alert(
            None, "5005875672", notify=events.append,
            fetch=lambda p: data(passengers=[pax(1, RAC, "RAC 10")]),
        )
        self.assertEqual(len(events), 1)
        self.assertTrue(events[0]["test"])

    def test_periodic_and_exact_movement_alerts(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            events = []

            # First check in periodic mode dispatches periodic snapshot even without prior state
            r1 = check_pnr_once(
                None, "5005875672", state_file=state_path, trigger="periodic",
                notify=events.append, fetch=lambda p: data(passengers=[pax(1, RAC, "RAC 10")]),
            )
            self.assertTrue(r1["initialized"])
            self.assertEqual(len(events), 1)
            self.assertTrue(events[0].get("periodic"))

            # Same status RAC 10 -> sends another periodic update
            check_pnr_once(
                None, "5005875672", state_file=state_path, trigger="periodic",
                notify=events.append, fetch=lambda p: data(passengers=[pax(1, RAC, "RAC 10")]),
            )
            self.assertEqual(len(events), 2)
            self.assertTrue(events[1].get("periodic"))

            # Numeric movement RAC 10 -> RAC 8 sends exact movement transition (even in any_change)
            r3 = check_pnr_once(
                None, "5005875672", state_file=state_path, trigger="any_change",
                notify=events.append, fetch=lambda p: data(passengers=[pax(1, RAC, "RAC 8")]),
            )
            self.assertEqual(len(events), 3)
            self.assertEqual(events[2]["from"], "RAC 10")
            self.assertEqual(events[2]["to"], "RAC 8")
            self.assertFalse(events[2].get("periodic", False))
            self.assertEqual(r3["events"][0]["to"], "RAC 8")

            subj_p, body_p = format_alert_message(events[0])
            self.assertIn("Periodic Update", subj_p)
            self.assertIn("[PNR PERIODIC UPDATE]", body_p)
            tg_p = format_telegram_html(events[0])
            self.assertIn("<b>PNR PERIODIC UPDATE</b>", tg_p)

    def test_watch_periodic_emits_on_unchanged_polls(self):
        seq = [
            data(passengers=[pax(1, RAC, "RAC 10")]),
            data(passengers=[pax(1, RAC, "RAC 10")]),
            data(passengers=[pax(1, CNF, "CNF")]),
        ]
        it = iter(seq)
        events = []
        watch_pnr(
            None, "5005875672", interval=0, trigger="periodic",
            fetch=lambda p: next(it), notify=events.append, sleep=lambda s: None,
        )
        self.assertEqual(len(events), 3)
        self.assertTrue(events[0].get("periodic"))
        self.assertTrue(events[1].get("periodic"))
        self.assertEqual(events[2]["from"], RAC)
        self.assertEqual(events[2]["to"], CNF)


if __name__ == "__main__":
    unittest.main()
