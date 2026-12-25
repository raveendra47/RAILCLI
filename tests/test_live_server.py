import gzip
import io
import json
import os
import tempfile
import unittest
from http import HTTPStatus
from unittest.mock import patch

import live_server


class _FakeSocket:
    def makefile(self, mode="rb", buffering=-1):  # noqa: ARG002
        return io.BytesIO()


class _CapturedHandler(live_server.Handler):
    def __init__(self, path: str, headers: dict[str, str] | None = None, method: str = "GET"):
        self._test_headers = headers or {}
        self.requestline = f"{method} {path} HTTP/1.1"
        self.request_version = "HTTP/1.1"
        self.command = method
        self.path = path
        self.client_address = ("127.0.0.1", 0)
        self.server = None
        self.headers = self._build_headers()
        self.rfile = io.BytesIO()
        self.wfile = io.BytesIO()
        self.status_code = None
        self.resp_headers = {}

    def _build_headers(self):
        from email.message import EmailMessage

        msg = EmailMessage()
        for k, v in self._test_headers.items():
            msg[k] = v
        return msg

    def send_response(self, code, message=None):  # noqa: ARG002
        self.status_code = code if isinstance(code, int) else HTTPStatus(code).value

    def send_header(self, keyword, value):
        self.resp_headers[keyword] = value

    def end_headers(self):
        return


def _dispatch(path: str, headers: dict[str, str] | None = None, method: str = "GET"):
    h = _CapturedHandler(path, headers=headers, method=method)
    if method == "OPTIONS":
        h.do_OPTIONS()
    else:
        h.do_GET()
    raw = h.wfile.getvalue()
    if h.resp_headers.get("Content-Encoding") == "gzip":
        raw = gzip.decompress(raw)
    return h.status_code, h.resp_headers, raw


def _dispatch_json(path: str, headers: dict[str, str] | None = None):
    status, hdrs, raw = _dispatch(path, headers=headers)
    return status, hdrs, json.loads(raw.decode("utf-8"))


class TestLiveServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        live_server.DATA_STORE._ensure_loaded()

    def test_static_web_assets_served(self):
        for path, needle in [
            ("/", "RailTools"),
            ("/styles.css", "--navy:"),
            ("/icons.js", "RailIcons"),
            ("/animation.js", "RailAnim"),
            ("/app.js", "API_BASE"),
        ]:
            status, hdrs, raw = _dispatch(path)
            self.assertEqual(status, 200, path)
            self.assertEqual(hdrs.get("Access-Control-Allow-Origin"), "*")
            self.assertIn(needle, raw.decode("utf-8"), path)

        for img_path in ("/rupee-42222.png", "/train-Sq12AvRh1dv7.png", "/database-myjVPPL8CCuk.png"):
            img_status, img_hdrs, img_raw = _dispatch(img_path)
            self.assertEqual(img_status, 200, img_path)
            self.assertEqual(img_hdrs.get("Content-Type"), "image/png", img_path)
            self.assertTrue(img_raw.startswith(b"\x89PNG"), img_path)

    def test_default_web_dir_prefers_pages_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(live_server, "PAGES_BUILD_DIR", tmp):
                self.assertEqual(live_server._default_web_dir(), live_server.WEB_DIR)
                with open(os.path.join(tmp, "index.html"), "w", encoding="utf-8") as fh:
                    fh.write("<html></html>")
                self.assertEqual(live_server._default_web_dir(), tmp)

    def test_static_path_traversal_blocked(self):
        status, _, _ = _dispatch("/../main.py")
        self.assertIn(status, (403, 404))

    def test_options_cors_preflight(self):
        status, hdrs, _ = _dispatch("/api/fare", method="OPTIONS")
        self.assertEqual(status, 204)
        self.assertEqual(hdrs.get("Access-Control-Allow-Origin"), "*")

    def test_ping_and_catalog_gzip(self):
        status, _, ping = _dispatch_json("/ping")
        self.assertEqual(status, 200)
        self.assertTrue(ping["ok"])

        status, hdrs, cat = _dispatch_json("/api/catalog", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(status, 200)
        self.assertEqual(hdrs.get("Content-Encoding"), "gzip")
        self.assertGreater(len(cat["trains"]), 8000)
        self.assertGreater(len(cat["stations"]), 10000)
        self.assertIn("surcharges", cat)
        self.assertIn("tatkal_rules", cat)

    def test_train_and_station_lookup(self):
        status, _, train = _dispatch_json("/api/train?number=12301")
        self.assertEqual(status, 200)
        self.assertEqual(train["train_number"], "12301")
        self.assertGreater(len(train["route"]), 2)

        bad_status, _, _ = _dispatch_json("/api/train?number=123")
        self.assertEqual(bad_status, 400)

        status, _, stn = _dispatch_json("/api/station?code=NDLS")
        self.assertEqual(status, 200)
        self.assertEqual(stn["code"], "NDLS")
        self.assertGreater(len(stn["trains"]), 50)

        status_t, _, tnku = _dispatch_json("/api/station?code=TNKU")
        self.assertEqual(status_t, 200)
        mins = [
            live_server._minutes_offset(
                live_server._extract_hhmm(t.get("arrival") if ":" in (t.get("arrival") or "") else t.get("departure")),
                0,
            )
            for t in tnku["trains"]
        ]
        # Every parseable stop time (0..1439) must be in non-decreasing 00:00..23:59 order
        parsed = [m for m in mins if m is not None]
        self.assertEqual(parsed, sorted(parsed))

    def test_fare_and_trains_between_endpoints(self):
        status, _, fare = _dispatch_json("/api/fare?train=12301&from=HWH&to=NDLS&class=3A&quota=GN")
        self.assertEqual(status, 200)
        self.assertGreater(fare["total"], 1000)
        self.assertEqual(fare["class"], "3A")
        self.assertIn("peak_lean", fare)
        peak_rows = [row for row in fare["peak_lean"]["classes"] if row["has_peak_lean"]]
        self.assertTrue(peak_rows)
        self.assertGreater(peak_rows[0]["peak_fare"], peak_rows[0]["lean_fare"])

        status_upi_cc, _, fare_upi_cc = _dispatch_json(
            "/api/fare?train=12301&from=HWH&to=NDLS&class=3A&pmode=2&payment_method=upi_cc&gateway=phonepe"
        )
        self.assertEqual(status_upi_cc, 200)
        self.assertEqual(fare_upi_cc["convenience_fee"], 20)
        self.assertGreater(fare_upi_cc["payment_gateway_charge"], 0)

        status, _, btw = _dispatch_json("/api/trains?from=HWH&to=NDLS")
        self.assertEqual(status, 200)
        self.assertGreater(btw["count"], 0)
        self.assertTrue(any(t["train_number"] == "12301" for t in btw["trains"]))

    def test_refund_ticket_and_manual_modes(self):
        status, _, ref = _dispatch_json("/api/refund?train=12301&from=HWH&to=NDLS&class=3A&hours=72&status=confirmed")
        self.assertEqual(status, 200)
        self.assertGreater(ref["net_refund_total"], 0)
        self.assertFalse(ref["no_refund"])

        status, _, zero_ref = _dispatch_json("/api/refund?train=12301&from=HWH&to=NDLS&class=3A&hours=2&status=confirmed")
        self.assertEqual(status, 200)
        self.assertEqual(zero_ref["net_refund_total"], 0.0)
        self.assertTrue(zero_ref["no_refund"])

        status, _, man = _dispatch_json("/api/refund?base_fare=1000&class=SL&hours=72&pax=2")
        self.assertEqual(status, 200)
        self.assertEqual(man["mode"], "manual")
        self.assertEqual(man["net_refund_total"], 1760.0)

    def test_live_endpoints_mocked(self):
        with patch("live_server.LiveStatus.get_status") as mock_live:
            mock_live.return_value = {"train_number": "12301", "train_status": "running", "stations": []}
            status, _, data = _dispatch_json("/api/live?train=12301&start_day=1")
            self.assertEqual(status, 200)
            mock_live.assert_called_once_with("12301", start_day=1)
            self.assertEqual(data["train_status"], "running")

            status2, _, _ = _dispatch_json("/live?train=12301")
            self.assertEqual(status2, 200)

        with patch("live_server.StationLive.get_station_status") as mock_stn:
            mock_stn.return_value = {"station_code": "NDLS", "station_name": "NEW DELHI", "window_hours": 8, "trains": []}
            status, _, data = _dispatch_json("/api/station-live?station=NDLS&window=8")
            self.assertEqual(status, 200)
            mock_stn.assert_called_once_with("NDLS", window_hours=8)

        with patch("live_server.SeatAvailability.get_availability") as mock_sa:
            mock_sa.return_value = {
                "train_number": "12301",
                "class": "3A",
                "quota": "GN",
                "dates": [{"date": "15-12-2026", "status": "CNF", "cp_percentage": 96, "total_fare": 2500}],
            }
            status, _, data = _dispatch_json(
                "/api/availability?train=12301&from=HWH&to=NDLS&date=2026-12-15&class=3A&quota=GN"
            )
            self.assertEqual(status, 200)
            mock_sa.assert_called_once_with("12301", "15-12-2026", "HWH", "NDLS", "3A", quota="GN")
            self.assertEqual(data["dates"][0]["cp_percentage"], 96)

        with patch("live_server.SeatAvailability.get_availability") as mock_tq:
            mock_tq.return_value = {"train_number": "12301", "class": "3A", "quota": "TQ", "dates": []}
            status, _, data = _dispatch_json(
                "/api/availability?train=12301&from=HWH&to=NDLS&date=2026-12-15&class=3A&quota=TATKAL"
            )
            self.assertEqual(status, 200)
            mock_tq.assert_called_once_with("12301", "15-12-2026", "HWH", "NDLS", "3A", quota="TQ")
            self.assertEqual(data["quota"], "TQ")

        status, _, rejected = _dispatch_json(
            "/api/availability?train=12301&from=HWH&to=NDLS&date=2026-12-15&class=3A&quota=PREMIUM_TATKAL"
        )
        self.assertEqual(status, 400)
        self.assertIn("Premium Tatkal", rejected["error"])

        with patch("live_server.SeatAvailability.get_all_classes") as mock_all:
            mock_all.return_value = {
                "3A": [{"class": "3A", "quota": "LD", "dates": [{"status": "AVBL 4"}]}],
                "SL": [{"class": "SL", "quota": "LD", "dates": [{"status": "WL 2"}]}],
            }
            status, _, data = _dispatch_json(
                "/api/availability?train=12301&from=HWH&to=NDLS&date=2026-12-15&class=ALL&quota=LD"
            )
            self.assertEqual(status, 200)
            mock_all.assert_called_once()
            self.assertEqual(mock_all.call_args.kwargs["quotas"], ["LD"])
            self.assertEqual(data["classes"]["3A"]["dates"][0]["status"], "AVBL 4")
            self.assertEqual(data["quota"], "LD")

        with patch("live_server.PNRLookup.get_pnr_data") as mock_pnr:
            mock_pnr.return_value = {"pnr": "1234567890", "found": True, "passengers": []}
            status, _, data = _dispatch_json("/api/pnr?pnr=1234567890")
            self.assertEqual(status, 200)
            self.assertTrue(data["found"])

        bad_pnr, _, _ = _dispatch_json("/api/pnr?pnr=12345")
        self.assertEqual(bad_pnr, 400)

    def test_bind_server_fallback_on_permission_error(self):
        class _DummyServer:
            def __init__(self, addr, handler_cls):  # noqa: ARG002
                self.server_address = addr

        calls = []

        def fake_http_server(addr, handler_cls):
            calls.append(addr[1])
            if addr[1] == 8765:
                raise PermissionError(10013, "Port excluded")
            return _DummyServer(addr, handler_cls)

        with patch("live_server.ThreadingHTTPServer", side_effect=fake_http_server):
            srv = live_server._bind_server("127.0.0.1", 8765)
            self.assertEqual(srv.server_address, ("127.0.0.1", 5050))
            self.assertEqual(calls, [8765, 5050])

    def test_station_live_passes_exact_railradar_results(self):
        sample_trains = [
            {
                "train_number": "17644",
                "train_name": "Chengalpattu Circar Express",
                "category": "Mail/Express",
                "origin": "COA",
                "destination": "CGL",
                "platform": "PF1",
                "scheduled_arrival": "16:33",
                "scheduled_departure": "16:35",
                "actual_arrival": "16:33",
                "actual_departure": "16:35",
                "delay_arrival_min": 0,
                "delay_departure_min": 0,
                "status": "on_time",
                "source": "railradar",
            }
        ]
        with patch("live_server.StationLive.get_station_status") as mock_stn:
            mock_stn.return_value = {
                "station_code": "TNKU",
                "station_name": "Tanuku",
                "window_hours": 8,
                "trains": sample_trains,
            }
            status, _, data = _dispatch_json("/api/station-live?station=TNKU&window=8")
            self.assertEqual(status, 200)
            mock_stn.assert_called_once_with("TNKU", window_hours=8)
            self.assertEqual([t["train_number"] for t in data["trains"]], ["17644"])


if __name__ == "__main__":
    unittest.main()
