import io
import json
import re
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from src.cli.fare import cli_fare
from src.cli.refund import cli_refund
from src.display.fare import print_fare_result
from src.services.fare import FareCalculator


class TestFareRatesDataIntegrity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fr = json.loads(Path("data/reference/fare_rates.json").read_text(encoding="utf-8"))
        cls.fc = FareCalculator()

    def test_expected_tables_and_cc24_spot_fixes(self):
        self.assertIn("Yuva", self.fr)
        self.assertEqual(len(self.fr["Yuva"]), 49)
        self.assertEqual(self.fr["Mail_Express_NonAC"]["2376-2400"]["2S"], 569)
        self.assertEqual(self.fr["Mail_Express_AC"]["491-500"]["3A"], 728)
        self.assertEqual(self.fr["Mail_Express_AC"]["491-500"]["2A_Peak"], 1036)
        self.assertEqual(self.fr["Shatabdi_Vande"]["811-820"]["EC4"], 3113)
        self.assertEqual(self.fr["Shatabdi_Vande"]["901-910"]["EC4"], 3301)
        self.assertEqual(self.fr["Shatabdi_Vande"]["921-930"]["EC4"], 3364)
        self.assertEqual(self.fr["Mahamana"]["2001-2025"]["1A"], 5488)
        self.assertIn("2501-2550", self.fr["Antyodaya"])
        self.assertIn("2551-2600", self.fr["Antyodaya"])
        self.assertNotIn("2501-2525", self.fr["Antyodaya"])
        self.assertNotIn("2526-2600", self.fr["Antyodaya"])
        self.assertEqual(self.fr["Namo_Bharat_RRTS"]["1-1"]["CC"], 28.1)
        self.assertEqual(self.fr["Namo_Bharat_RRTS"]["500-500"]["CC"], 610)

    def test_all_tables_contiguous_and_monotonic(self):
        for name, tbl in self.fr.items():
            slabs = sorted(
                ((int(k.split("-")[0]), int(k.split("-")[1]), k, v) for k, v in tbl.items()),
                key=lambda x: (x[0], x[1]),
            )
            prev_end = 0
            for a, b, dk, _ in slabs:
                if prev_end:
                    self.assertEqual(a, prev_end + 1, f"{name} slab gap/overlap before {dk}")
                prev_end = b
            for col in slabs[0][3].keys():
                prev_val = None
                for _, _, dk, vals in slabs:
                    val = vals.get(col)
                    if val is not None:
                        if prev_val is not None:
                            self.assertGreaterEqual(val, prev_val, f"{name}.{col} dropped at {dk}: {prev_val} -> {val}")
                        prev_val = val


class TestFareCalculatorRules(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fc = FareCalculator()

    def test_routing_special_trains(self):
        self.assertEqual(self.fc.get_fare_table("Amrit Bharat", "APDJ AMRITBHARAT", "SL"), "Amrit_Bharat")
        self.assertEqual(self.fc.get_fare_table("Express/Mail", "AMRIT BHARAT EXP", "2S"), "Amrit_Bharat")
        self.assertEqual(self.fc.get_fare_table("Superfast", "BDTS NZM YUVA EX", "CC"), "Yuva")
        self.assertEqual(self.fc.get_fare_table("Superfast", "BDTS NZM YUVA EX", "3E"), "Mail_Express_AC")
        self.assertEqual(self.fc.get_fare_table("Superfast", "MAHAMANA EXPRESS", "SL"), "Mahamana")
        self.assertEqual(self.fc.get_fare_table("Superfast", "TBM SRC ANTYODAYA", "GS"), "Antyodaya")
        self.assertEqual(self.fc.get_fare_table("Namo Bharat RRTS", "NAMO BHARAT RAPID RAIL", "CC"), "Namo_Bharat_RRTS")
        self.assertEqual(self.fc.get_fare_table("Shatabdi", "GATIMAAN EXP", "CC"), "Shatabdi_Vande")
        self.assertEqual(self.fc.get_fare_table("Shatabdi", "GATIMAAN EXP", "EA"), "Executive")
        self.assertEqual(self.fc.get_fare_table("Shatabdi", "GATIMAAN EXP", "EV"), "AC_Vistadome")
        self.assertEqual(self.fc.get_fare_table("Superfast", "DECCAN QUEEN", "EV"), "AC_Vistadome")
        self.assertEqual(self.fc.get_fare_table("Jan Shatabdi", "JAN SHATABDI", "EV"), "AC_Vistadome")
        self.assertEqual(self.fc.get_fare_table("Rajdhani", "BBS TEJAS RAJDHANI", "3A"), "Tejas_Rajdhani")

    def test_effective_class_for_shatabdi_family(self):
        self.assertEqual(self.fc._effective_fare_class("Executive", "Shatabdi", "SHATABDI EXP", "EA"), "EC")
        self.assertEqual(self.fc._effective_fare_class("Garib_Rath", "Garib Rath", "GARIB RATH", "3E"), "3A")
        self.assertEqual(self.fc._effective_fare_class("Mahamana", "Superfast", "MAHAMANA EXP", "GS"), "2S")
        self.assertEqual(self.fc._effective_fare_class("Shatabdi_Vande", "Shatabdi", "BHOPAL SHTBDI", "CC"), "CC")
        self.assertEqual(self.fc._effective_fare_class("Shatabdi_Vande", "Shatabdi", "TEJAS EXPRESS", "EC"), "EC2")
        self.assertEqual(self.fc._effective_fare_class("Shatabdi_Vande", "Vande Bharat", "VANDE BHARAT", "CC"), "CC3")
        self.assertEqual(self.fc._effective_fare_class("Shatabdi_Vande", "Shatabdi", "GATIMAAN EXP", "EC"), "EC4")

    def test_minimum_chargeable_distance_and_beyond_5000(self):
        # SL < 200 km floors at 200 km base fare per CC 24/2025 & CC 57/2026
        self.assertEqual(self.fc.get_base_fare("Mail_Express_NonAC", "SL", 200), 130)
        self.assertEqual(self.fc.get_base_fare("Ordinary_NonSuburban", "SL", 200), 81)
        self.assertEqual(self.fc.get_base_fare("Amrit_Bharat", "SL", 200), 149)
        self.assertEqual(self.fc._effective_distance("Mail_Express_NonAC", "SL", 120), 200)
        self.assertEqual(self.fc._effective_distance("Amrit_Bharat", "SL", 50), 200)
        self.assertEqual(self.fc._effective_distance("Amrit_Bharat", "2S", 30), 30)

        # > 5000 km increments per CC 24/2025 T14
        base_5000 = self.fc.get_base_fare("Mail_Express_NonAC", "SL", 5000)
        self.assertEqual(self.fc.get_base_fare("Mail_Express_NonAC", "SL", 5075), base_5000 + 2 * 14)
        ac_5000 = self.fc.get_base_fare("Mail_Express_AC", "3A", 5000)
        self.assertEqual(self.fc.get_base_fare("Mail_Express_AC", "3A", 5001), ac_5000 + 34)

    def test_superfast_categories_and_ceil5_rounding_match_prs(self):
        # Verify superfast surcharge and ₹5 ceiling on ticket subtotal against verified PRS fares
        cases = [
            ("10103", "CSMT", "PNVL", "SL", 150),   # 69km -> 200km min distance SL
            ("10103", "CSMT", "MAO", "SL", 430),    # 427 -> 430
            ("12627", "SBC", "NDLS", "SL", 930),    # 929 -> 930
            ("12627", "SBC", "NDLS", "3A", 2325),   # exact 2325
            ("12051", "CSMT", "MAO", "2S", 310),    # Jan Shatabdi SF + ceil5
            ("12051", "CSMT", "MAO", "CC", 1020),   # Jan Shatabdi SF + ceil5
            ("12049", "VGLJ", "NZM", "CC", 965),    # Gatimaan SF + ceil5
            ("12049", "VGLJ", "NZM", "EC", 2050),   # Gatimaan SF + ceil5
            ("12909", "BDTS", "NZM", "3A", 1150),   # Garib Rath SF + ceil5
            ("12235", "MDP", "ANVT", "3A", 1790),   # Humsafar SF + ceil5
            ("12247", "BDTS", "NZM", "CC", 1000),   # Yuva SF + ceil5
            ("13433", "SMVB", "MLDT", "SL", 995),   # Amrit Bharat (no SF) + ceil5
            ("12123", "CSMT", "PUNE", "EV", 1000),  # Deccan Queen EV (AC Vistadome)
            ("12051", "CSMT", "MAO", "EV", 2530),   # Jan Shatabdi EV (AC Vistadome)
        ]
        for tnum, frm, to, cls, expected_prs in cases:
            res = self.fc.calculate_fare(tnum, frm, to, cls, quota="GN")
            self.assertNotIn("error", res, f"{tnum} error: {res}")
            prs = (
                res["base_fare"]
                + res["superfast_surcharge"]
                + res["reservation_fee"]
                + res["gst_on_fare"]
                + res["rounding_adjustment"]
            )
            self.assertEqual(prs, expected_prs, f"{tnum} {frm}->{to} {cls}: got {prs}, res={res}")

    def test_tatkal_min_distance_and_ineligibility(self):
        # 10103 CSMT->RN (431km < 500km on 765km train) charges 500km base + TQ SL
        short_tq = self.fc.calculate_fare("10103", "CSMT", "RN", "SL", quota="TATKAL")
        self.assertEqual(short_tq["chargeable_distance_km"], 500)
        self.assertEqual(short_tq["base_fare"], 286)
        self.assertEqual(short_tq["tatkal_charge"], 100)
        prs_short = short_tq["base_fare"] + short_tq["tatkal_charge"] + short_tq["reservation_fee"] + short_tq["rounding_adjustment"]
        self.assertEqual(prs_short, 410)

        # 12123 CSMT->PUNE CC (total route 192km < 250km) uses total route 192km
        full_short_cc = self.fc.calculate_fare("12123", "CSMT", "PUNE", "CC", quota="TATKAL")
        self.assertEqual(full_short_cc["chargeable_distance_km"], 192)
        prs_cc = full_short_cc["base_fare"] + full_short_cc["tatkal_charge"] + full_short_cc["superfast_surcharge"] + full_short_cc["reservation_fee"] + full_short_cc["gst_on_fare"] + full_short_cc["rounding_adjustment"]
        self.assertEqual(prs_cc, 525)

        # 1A / EV not eligible for Tatkal
        self.assertIn("error", self.fc.calculate_fare("10103", "CSMT", "MAO", "1A", quota="TATKAL"))
        self.assertIn("error", self.fc.calculate_fare("12123", "CSMT", "PUNE", "EV", quota="TATKAL"))

    def test_debit_pg_slab_by_transaction_amount(self):
        def pg_base_of(res):
            return (res["base_total"] + res["tatkal_total"] + res["superfast_total"]
                    + res["reservation_total"] + res["rounding_adjustment"] + res["convenience_fee"])

        # Under Rs 2000: 0.4% slab
        under = self.fc.calculate_fare("10103", "CSMT", "PNVL", "SL", quota="GN", payment_method="debit")
        self.assertNotIn("error", under)
        self.assertLessEqual(pg_base_of(under), 2000)
        self.assertEqual(under["payment_gateway_charge"], round(pg_base_of(under) * 0.4 / 100))

        # Over Rs 2000: 0.9% slab
        over = self.fc.calculate_fare("12627", "SBC", "NDLS", "3A", quota="GN", payment_method="debit")
        self.assertNotIn("error", over)
        self.assertGreater(pg_base_of(over), 2000)
        self.assertEqual(over["payment_gateway_charge"], round(pg_base_of(over) * 0.9 / 100))

        # UPI untouched (nil on iPay)
        upi = self.fc.calculate_fare("12627", "SBC", "NDLS", "3A", quota="GN", payment_method="upi")
        self.assertEqual(upi["payment_gateway_charge"], 0)

        # Helper slab boundaries incl. default-gateway fallback (amex has no debit keys)
        self.assertEqual(self.fc._debit_pg_rate("irctc_ipay", 2000), 0.4)
        self.assertEqual(self.fc._debit_pg_rate("irctc_ipay", 2001), 0.9)
        self.assertEqual(self.fc._debit_pg_rate("amex", 5000), 0.9)

    def test_refund_no_refund_cases_return_zero(self):
        # Confirmed Tatkal, Premium Tatkal, and <8h confirmed must yield 0 net refund
        for quota, hrs, status in [("TATKAL", 24, "confirmed"), ("PREMIUM_TATKAL", 80, "confirmed"), ("GN", 4, "confirmed")]:
            buf = io.StringIO()
            with redirect_stdout(buf):
                cli_refund(["12627", "SBC", "NDLS", "3A", quota, "upi", "", "", "", str(hrs), status, "2", "2"])
            out = json.loads(buf.getvalue())
            self.assertEqual(out["net_refund_per_pax"], 0.0, f"failed for {quota}/{hrs}/{status}: {out}")
            self.assertEqual(out["net_refund_total"], 0.0)

        # Waitlisted Tatkal gets clerkage refund
        wl_buf = io.StringIO()
        with redirect_stdout(wl_buf):
            cli_refund(["12627", "SBC", "NDLS", "3A", "TATKAL", "upi", "", "", "", "12", "waitlisted", "1", "2"])
        wl_out = json.loads(wl_buf.getvalue())
        self.assertGreater(wl_out["net_refund_total"], 2000)
        self.assertEqual(wl_out["cancellation_charge_per_pax"], 60)
        self.assertEqual(wl_out["cancellation_gst_per_pax"], 3)

    def test_non_ac_cli_and_multipax_refund_no_double_fees(self):
        # Find any Mail/Express or Superfast train in local DB with SL & 3A and >= 2 stations
        fc = self.fc
        target_train = None
        for tnum, cat in fc.cat_lookup.items():
            if cat in ("Superfast", "Express/Mail"):
                td, _ = fc.find_train(tnum)
                if td and len(td.get("route", [])) >= 2 and "SL" in td.get("classes", []):
                    target_train = (tnum, td["route"][0]["station_code"], td["route"][-1]["station_code"])
                    break
        self.assertIsNotNone(target_train)
        tnum, frm, to = target_train

        buf = io.StringIO()
        with redirect_stdout(buf):
            cli_fare([tnum, frm, to, "SL", "GN", "upi", "", "", "", "2", "2", "1"])
        data = json.loads(buf.getvalue())
        self.assertEqual(data["gst_on_fare"], 0)
        self.assertEqual(data["gst_on_fare_total"], 0)

        # Render display panel for non-AC to confirm it runs cleanly
        disp_buf = io.StringIO()
        with redirect_stdout(disp_buf):
            print_fare_result(data, "upi", "irctc_ipay", 2, num_adults=2, num_children=1)

        # Multi-pax refund must not multiply convenience/PG fees by pax count
        r1 = io.StringIO()
        with redirect_stdout(r1):
            cli_refund([tnum, frm, to, "SL", "GN", "credit", "irctc_ipay", "", "", "80", "confirmed", "1", "1"])
        d1 = json.loads(r1.getvalue())

        r3 = io.StringIO()
        with redirect_stdout(r3):
            cli_refund([tnum, frm, to, "SL", "GN", "credit", "irctc_ipay", "", "", "80", "confirmed", "3", "1"])
        d3 = json.loads(r3.getvalue())

        # Convenience fee paid once on 3-pax ticket, not 3x
        cf_one_time = d1["breakdown"]["convenience_fee"] + d1["breakdown"]["convenience_fee_gst"]
        self.assertLess(d3["total_paid"], d1["total_paid"] * 3 - cf_one_time)


if __name__ == "__main__":
    unittest.main()
