import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import backfill_run_days as brd  # noqa: E402


class _FakeResp:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class _FakeSession:
    def __init__(self, payload=None, status_code=200):
        self._payload = payload
        self._status = status_code

    def get(self, url, headers=None, timeout=None):
        return _FakeResp(self._status, self._payload)


class TestNormalizeRunDays(unittest.TestCase):
    def test_normalizes_and_orders(self):
        self.assertEqual(
            brd.normalize_run_days(["fri", "MON", "wednesday", "bogus", "Fri"]),
            ["Mon", "Wed", "Fri"],
        )

    def test_empty(self):
        self.assertEqual(brd.normalize_run_days(None), [])
        self.assertEqual(brd.normalize_run_days(["x"]), [])


class TestFetchRunDays(unittest.TestCase):
    def test_parses_railradar_payload(self):
        sess = _FakeSession({"data": {"train": {"runDays": ["tue", "wed", "fri", "sat"]}}})
        self.assertEqual(brd.fetch_run_days("12472", sess), ["Tue", "Wed", "Fri", "Sat"])

    def test_404_is_unknown(self):
        sess = _FakeSession({}, status_code=404)
        self.assertIsNone(brd.fetch_run_days("99999", sess))


class TestProcessFile(unittest.TestCase):
    def test_dry_run_does_not_write_then_apply_fills(self):
        import tempfile
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "TestCat.json"
            data = {
                "11111": {"train_number": "11111", "train_name": "A", "route": []},
                "22222": {"train_number": "22222", "train_name": "B", "route": [], "run_days": ["Mon"]},
            }
            path.write_text(json.dumps(data), encoding="utf-8")
            with patch.object(brd, "fetch_run_days", return_value=["Mon", "Wed"]):
                rows = []
                stats = brd.process_file(path, apply=False, limit=None, workers=1, report_rows=rows)
                self.assertEqual(stats["filled"], 1)
                self.assertNotIn("run_days", json.loads(path.read_text(encoding="utf-8"))["11111"])

                stats = brd.process_file(path, apply=True, limit=None, workers=1, report_rows=rows)
                self.assertEqual(stats["filled"], 1)
            written = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(written["11111"]["run_days"], ["Mon", "Wed"])
            self.assertEqual(written["22222"]["run_days"], ["Mon"])


if __name__ == "__main__":
    unittest.main()
