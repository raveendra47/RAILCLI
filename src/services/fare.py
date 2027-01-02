import json
import os
import math
import bisect
from datetime import datetime
from typing import Any

from src.paths import PROJECT_ROOT, TIMETABLE_DIR, DATA_MODE
from src.utils import load_json
from src.constants import AC_CLASSES, CLASS_ALIASES, CATEGORY_TO_FILE


_SL_MIN_200_TABLES = frozenset({"Mail_Express_NonAC", "Ordinary_NonSuburban", "Amrit_Bharat"})

_SUPERFAST_CATEGORIES = frozenset({
    "Superfast", "Vande Bharat", "Shatabdi", "Jan Shatabdi",
    "Rajdhani", "Duronto", "Humsafar", "Garib Rath",
})

_BEYOND_5000_PER_50KM = {
    "Ordinary_NonSuburban": {"2S": 6, "SL": 9, "FC": 41},
    "Mail_Express_NonAC": {"2S": 10, "SL": 14, "FC": 46},
    "Mail_Express_AC": {"CC": 29, "3E": 33, "3A": 34, "FC": 46, "2A": 49, "1A": 82},
}


def _parse_slab(key):
    parts = key.split("-")
    return int(parts[0]), int(parts[1])


def _class_alias(cls_code):
    base = cls_code.replace("_Peak", "").replace("_Lean", "")
    return CLASS_ALIASES.get(base, base)


def _is_peak_season(journey_date):
    if not journey_date:
        return None
    try:
        dt = datetime.strptime(str(journey_date), "%Y-%m-%d")
    except ValueError:
        try:
            dt = datetime.strptime(str(journey_date), "%d-%m-%Y")
        except ValueError:
            try:
                dt = datetime.strptime(str(journey_date), "%d-%b-%Y")
            except ValueError:
                return None
    mmdd = (dt.month, dt.day)
    if (4, 1) <= mmdd <= (7, 31):
        return True
    if mmdd >= (9, 1) or mmdd <= (1, 31):
        return True
    return False


class FareCalculator:
    def __init__(self, scrape_dir: str | None = None) -> None:
        self.scrape_dir = scrape_dir or PROJECT_ROOT
        self.tt_dir = TIMETABLE_DIR
        self._categories = None
        self._cat_lookup = None
        self._fare_rates = None
        self._surcharges = None
        self._tatkal_rules = None
        self._tt_cache = {}
        self._slab_cache = {}

    @property
    def categories(self) -> dict:
        if self._categories is None:
            if DATA_MODE == "db":
                from src.services.db import get_db
                self._categories = get_db().categories()
            else:
                self._categories = load_json(os.path.join(self.scrape_dir, "data", "processed", "Trains", "categorized_trains.json"))
            self._cat_lookup = {}
            for cat, trains in self._categories["categories"].items():
                for tnum in trains:
                    self._cat_lookup[tnum] = cat
        return self._categories

    @property
    def cat_lookup(self) -> dict:
        if self._cat_lookup is None:
            self.categories
        return self._cat_lookup or {}

    @property
    def fare_rates(self) -> dict:
        if self._fare_rates is None:
            self._fare_rates = load_json(os.path.join(self.scrape_dir, "data", "reference", "fare_rates.json"))
        return self._fare_rates

    @property
    def surcharges(self) -> dict:
        if self._surcharges is None:
            self._surcharges = load_json(os.path.join(self.scrape_dir, "data", "reference", "surcharges.json"))
        return self._surcharges

    @property
    def tatkal_rules(self) -> dict:
        if self._tatkal_rules is None:
            self._tatkal_rules = load_json(os.path.join(self.scrape_dir, "data", "reference", "tatkal_rules.json"))
        return self._tatkal_rules

    def _load_tt(self, category: str) -> dict:
        if category not in self._tt_cache:
            if DATA_MODE == "db":
                from src.services.db import get_db
                self._tt_cache[category] = get_db().load_timetable(category)
                return self._tt_cache[category]
            fname = CATEGORY_TO_FILE.get(category)
            if not fname:
                return {}
            path = os.path.join(self.tt_dir, fname)
            if os.path.exists(path):
                self._tt_cache[category] = load_json(path)
            else:
                self._tt_cache[category] = {}
        return self._tt_cache[category]

    def _load_tt_for_train(self, train_number: str) -> tuple[dict | None, str | None]:
        train_number = str(train_number)
        category = self.cat_lookup.get(train_number)
        if not category:
            return None, None
        tt = self._load_tt(category)
        train_data = tt.get(train_number)
        if not train_data and category != "Others/Special":
            for cat, fname in CATEGORY_TO_FILE.items():
                if cat == category:
                    continue
                fallback = self._load_tt(cat)
                if train_number in fallback:
                    return fallback[train_number], cat
        return train_data, category

    def _prepare_slabs(self, table_name: str) -> tuple[list, list]:
        if table_name in self._slab_cache:
            return self._slab_cache[table_name]
        table = self.fare_rates.get(table_name, {})
        parsed = []
        for key, fares in table.items():
            start, end = _parse_slab(key)
            parsed.append((start, end, key, fares))
        parsed.sort(key=lambda x: (x[0], x[1] - x[0]))
        starts = [p[0] for p in parsed]
        self._slab_cache[table_name] = (parsed, starts)
        return parsed, starts

    def find_train(self, train_number: str) -> tuple[dict | None, str | None]:
        train_data, category = self._load_tt_for_train(train_number)
        return train_data, category

    def get_distance(self, train_number: str, from_station: str, to_station: str) -> int | None:
        train_data, _ = self.find_train(train_number)
        if not train_data:
            return None
        route = train_data.get("route", [])
        d1 = d2 = None
        for stop in route:
            sc = stop.get("station_code", "")
            if sc == from_station:
                d1 = stop.get("distance_km", 0)
            if sc == to_station:
                d2 = stop.get("distance_km", 0)
        if d1 is None or d2 is None:
            return None
        return abs(d2 - d1)

    def get_fare_table(self, category: str, train_name: str, class_code: str, service_profile: str | None = None) -> str | None:
        train_name_upper = (train_name or "").upper()
        cls = _class_alias(class_code)
        is_ac = cls in AC_CLASSES

        if class_code == "EV":
            return "AC_Vistadome"
        if class_code == "EA":
            return "Executive"
        if category == "Amrit Bharat" or "AMRIT BHARAT" in train_name_upper or "AMRITBHARAT" in train_name_upper:
            return "Mail_Express_AC" if is_ac else "Amrit_Bharat"
        if category == "Namo Bharat RRTS" or "NAMO BHARAT" in train_name_upper:
            return "Namo_Bharat_RRTS"
        if category == "Rajdhani":
            return "Tejas_Rajdhani" if "TEJAS" in train_name_upper else "Rajdhani"
        if ("TEJAS" in train_name_upper or "GATIMAAN" in train_name_upper) and cls in ("CC", "EC"):
            return "Shatabdi_Vande"
        if "YUVA" in train_name_upper and cls == "CC":
            return "Yuva"
        if "MAHAMANA" in train_name_upper:
            return "Mahamana"
        if "ANTYODAYA" in train_name_upper and cls in ("2S", "GS"):
            return "Antyodaya"
        # Primary: explicit service_profile on the train record. Name heuristic is a
        # fallback for unprofiled imports only (audit flags those trains).
        if service_profile == "vande_bharat_sleeper" or (
            "VANDE BHARAT" in train_name_upper and ("SLEEPER" in train_name_upper or train_name_upper.rstrip().endswith(" SL"))
        ):
            return "Vande_Bharat_Sleeper"
        if category == "Vande Bharat":
            return "Shatabdi_Vande"
        if category == "Duronto":
            return "Duronto"
        if category == "Shatabdi":
            return "Shatabdi_Vande"
        if category == "Jan Shatabdi":
            return "Jan_Shatabdi"
        if category == "Humsafar":
            return "Humsafar"
        if category == "Garib Rath":
            return "Garib_Rath"
        if category == "Passenger/Local":
            return "Ordinary_NonSuburban"
        if is_ac:
            return "Mail_Express_AC"
        return "Mail_Express_NonAC"

    def _effective_fare_class(self, table_name: str, category: str, train_name: str, class_code: str) -> str:
        train_name_upper = (train_name or "").upper()
        if table_name == "Executive" and class_code == "EA":
            return "EC"
        if table_name == "Garib_Rath" and class_code == "3E":
            return "3A"
        if table_name == "Shatabdi_Vande":
            if "TEJAS" in train_name_upper:
                return {"CC": "CC2", "EC": "EC2"}.get(class_code, class_code)
            if category == "Vande Bharat" or "VANDE BHARAT" in train_name_upper:
                return {"CC": "CC3", "EC": "EC3"}.get(class_code, class_code)
            if "GATIMAAN" in train_name_upper:
                return {"CC": "CC4", "EC": "EC4"}.get(class_code, class_code)
        if table_name == "Namo_Bharat_RRTS" and class_code in ("GS", "UG"):
            return "CC"
        if table_name in ("Antyodaya", "Ordinary_NonSuburban", "Mail_Express_NonAC", "Amrit_Bharat", "Mahamana") and class_code in ("GS", "UG"):
            return "2S"
        return class_code

    def _effective_distance(self, table_name: str | None, class_code: str, distance_km: int) -> int:
        if table_name == "Vande_Bharat_Sleeper":
            return max(400, distance_km)
        if table_name in _SL_MIN_200_TABLES and _class_alias(class_code) == "SL" and distance_km < 200:
            return 200
        return distance_km

    def peak_lean_summary(self, train_number: str) -> dict | None:
        """Per-class peak/lean sample at the mid-route distance. None if the train is unknown."""
        train_data, category = self.find_train(train_number)
        if not train_data:
            return None
        train_name = train_data.get("train_name", "")
        classes = train_data.get("classes") or []
        route = train_data.get("route") or []
        mid_km = route[len(route) // 2].get("distance_km", 0) if route else 0
        rows = []
        for cls in sorted(classes):
            table_name = self.get_fare_table(category, train_name, cls, service_profile=train_data.get("service_profile"))
            has_pl = self.has_peak_lean(train_number, cls)
            info = {
                "class": cls,
                "fare_table": table_name,
                "has_peak_lean": has_pl,
            }
            if has_pl and mid_km:
                info["peak_fare"] = self.get_base_fare(table_name, cls, mid_km, peak_season=True)
                info["lean_fare"] = self.get_base_fare(table_name, cls, mid_km, peak_season=False)
            rows.append(info)
        return {
            "train_number": train_number,
            "train_name": train_name,
            "category": category,
            "sample_distance_km": mid_km,
            "classes": rows,
        }

    def has_peak_lean(self, train_number: str, class_code: str) -> bool:
        cls = _class_alias(class_code)
        if cls not in ("1A", "2A"):
            return False
        train_data, category = self.find_train(train_number)
        if not train_data:
            return False
        if category == "Suvidha":
            return False
        table_name = self.get_fare_table(category, train_data.get("train_name", ""), class_code, service_profile=train_data.get("service_profile"))
        if table_name not in ("Mail_Express_AC", "Rajdhani", "Tejas_Rajdhani", "Duronto"):
            return False
        return True

    def get_base_fare(self, table_name: str, class_code: str, distance_km: int, peak_season: bool | None = None) -> int | float | None:
        slabs, starts = self._prepare_slabs(table_name)
        if not slabs:
            return None
        cls = _class_alias(class_code)

        if table_name == "Vande_Bharat_Sleeper" and distance_km > 3500:
            _rates = {"1A": 38, "2A": 31, "3A": 24}  # tenths of Rs per km (CC 06/2026)
            if cls in _rates:
                return round(_rates[cls] * distance_km / 10, 1)

        slab_fares = None
        i = bisect.bisect_right(starts, distance_km) - 1
        if i >= 0:
            start, end, key, fares = slabs[i]
            if start <= distance_km <= end:
                slab_fares = fares
            elif distance_km > end:
                slab_fares = fares
        if slab_fares is None and i + 1 < len(slabs):
            start, end, key, fares = slabs[i + 1]
            slab_fares = fares
        if slab_fares is None:
            return None

        base = None
        if class_code in slab_fares:
            base = slab_fares[class_code]
        elif peak_season is True and f"{cls}_Peak" in slab_fares:
            base = slab_fares[f"{cls}_Peak"]
        elif peak_season is False and f"{cls}_Lean" in slab_fares:
            base = slab_fares[f"{cls}_Lean"]
        elif peak_season is None and f"{cls}_Peak" in slab_fares:
            base = slab_fares[f"{cls}_Peak"]
        elif peak_season is None and f"{cls}_Lean" in slab_fares:
            base = slab_fares[f"{cls}_Lean"]
        elif cls in slab_fares:
            base = slab_fares[cls]
        elif cls != class_code and class_code in slab_fares:
            base = slab_fares[class_code]

        if base is not None and distance_km > 5000 and table_name in _BEYOND_5000_PER_50KM:
            extra_rate = _BEYOND_5000_PER_50KM[table_name].get(cls, 0)
            if extra_rate:
                extra_slabs = math.ceil((distance_km - 5000) / 50)
                base += extra_slabs * extra_rate
        return base

    def calc_tatkal(self, base_fare: int, class_code: str, distance_km: int, quota: str) -> int:
        if quota not in ("TATKAL", "PREMIUM_TATKAL", "PT"):
            return 0
        cls = _class_alias(class_code)
        rules = self.tatkal_rules["regular_tatkal"]
        if cls not in rules.get("minimum_distance_km", {}):
            return 0
        pct = rules["charge_percentage"]
        rate = pct.get(cls, pct.get("default", 30)) / 100.0
        raw = round(base_fare * rate)
        mm = rules["min_max_charges"]
        if cls in mm:
            raw = max(mm[cls]["min"], min(raw, mm[cls]["max"]))
        if quota in ("PREMIUM_TATKAL", "PT"):
            pt_rules = self.tatkal_rules["premium_tatkal"]
            mult = pt_rules["base_multiplier"]
            cap = pt_rules["maximum_cap_multiplier"]
            raw = round(raw * mult)
            max_allowed = round(base_fare * (cap - 1))
            raw = min(raw, max_allowed)
        return raw

    def _pg_charge_for_method(self, gateway_charges, method_key):
        if method_key not in gateway_charges:
            return None
        val = gateway_charges[method_key]
        if isinstance(val, dict) and val.get("type") == "flat":
            return val["amount"], False
        return val, True

    def _debit_pg_rate(self, gateway, pg_base):
        """Domestic debit-card PG rate (%) by transaction slab: <=2000 -> 0.4, above -> 0.9."""
        pg = self.surcharges["payment_gateway_charges"]
        gateways = pg.get("_gateways", {})
        key = "domestic_debit_above_2000" if (pg_base or 0) > 2000 else "domestic_debit_up_to_2000"
        for gw in (gateway or pg.get("_default_gateway", "irctc_ipay"), pg.get("_default_gateway", "irctc_ipay")):
            res = self._pg_charge_for_method(gateways.get(gw, {}), key)
            if res is not None:
                return res[0]
        return 0.4

    def calc_surcharges(self, class_code: str, category: str, payment_method: str = "upi", gateway: str | None = None, payment_mode: int | None = None) -> dict:
        sur = self.surcharges
        cls = _class_alias(class_code)
        ac = cls in AC_CLASSES

        rf_rules = sur["reservation_fee"]["rules"]
        reservation_fee = rf_rules.get(cls, rf_rules.get("default", 40))

        cf = sur["convenience_fee"]["e_ticket"]
        if payment_mode == 2:
            cf_section = cf.get("upi_bhim", cf["upi_bhim"])
        elif payment_mode == 1:
            cf_section = cf.get("regular", cf["regular"])
        else:
            is_upi = payment_method and payment_method.lower() in ("upi", "bhim", "rupay")
            cf_section = cf.get("upi_bhim") if is_upi else cf.get("regular", cf["regular"])
        convenience_fee = cf_section.get("ac" if ac else "non_ac", 0)
        convenience_fee_gst = round(convenience_fee * 0.18, 2)

        sf_rules = sur["superfast_surcharge"]
        superfast_surcharge = 0
        if category in _SUPERFAST_CATEGORIES:
            superfast_surcharge = sf_rules.get(cls, sf_rules.get("default", 0))

        pg = sur["payment_gateway_charges"]
        gateway = gateway or pg.get("_default_gateway", "irctc_ipay")
        gateways = pg.get("_gateways", {})
        gateway_charges = gateways.get(gateway, {})

        method_key = (payment_method or "upi").lower()
        pg_method_map = {
            "upi": "upi",
            "bhim": "upi",
            "rupay": "rupay_debit",
            "rupay_debit": "rupay_debit",
            "debit": "domestic_debit_up_to_2000",
            "domestic_debit_up_to_2000": "domestic_debit_up_to_2000",
            "domestic_debit_above_2000": "domestic_debit_above_2000",
            "credit": "domestic_credit",
            "domestic_credit": "domestic_credit",
            "net_banking": "net_banking",
            "netbanking": "net_banking",
            "international": "international_cards",
            "international_cards": "international_cards",
            "wallet": "wallets",
            "wallets": "wallets",
            "autopay": "autopay",
            "upi_cc": "upi_cc",
            "upi_cl": "upi_cl",
            "irctc_ewallet": "irctc_ewallet",
            "ewallet": "irctc_ewallet",
        }
        mk = pg_method_map.get(method_key, "upi")
        pg_result = self._pg_charge_for_method(gateway_charges, mk)

        if pg_result is None and gateway != pg.get("_default_gateway"):
            default_charges = gateways.get(pg["_default_gateway"], {})
            pg_result = self._pg_charge_for_method(default_charges, mk)

        if pg_result is not None:
            pg_charge, pg_is_percent = pg_result
        else:
            pg_charge, pg_is_percent = 0.0, True
        if not isinstance(pg_charge, (int, float)):
            pg_charge = 0.0

        pg_gst = round(pg_charge * 0.18, 2) if pg_charge > 0 else 0.0

        return {
            "reservation_fee": reservation_fee,
            "convenience_fee": convenience_fee,
            "convenience_fee_gst": convenience_fee_gst,
            "superfast_surcharge": superfast_surcharge,
            "pg_charge": pg_charge,
            "pg_gst": pg_gst,
            "pg_is_percent": pg_is_percent,
        }

    def calc_gst(self, base_fare: int, tatkal_charge: int, superfast_surcharge: int, reservation_fee: int, class_code: str) -> int:
        cls = _class_alias(class_code)
        if cls in AC_CLASSES:
            gst_base = base_fare + tatkal_charge + superfast_surcharge + reservation_fee
            return math.ceil(gst_base * 0.05)
        return 0

    def calculate_fare(self, train_number: str, from_station: str, to_station: str, class_code: str, quota: str = "GN", payment_method: str = "upi", gateway: str | None = None, peak_season: bool | None = None, journey_date: str | None = None, payment_mode: int | None = None, num_adults: int = 1, num_children: int = 0, allow_static_estimate: bool = False) -> dict:
        train_data, category = self.find_train(train_number)
        if not train_data:
            return {"error": f"Train {train_number} not found"}

        if category == "Suvidha" and not allow_static_estimate:
            return {
                "error": "Suvidha trains use dynamic pricing; no static fare is available. Pass allow_static_estimate (CLI --allow-static-estimate) for a static-table estimate.",
                "error_code": "unsupported_dynamic_tariff",
                "train_number": str(train_number),
                "train_name": train_data.get("train_name", ""),
                "category": category,
                "pricing_type": "dynamic_unsupported",
            }

        if category == "Suvidha" and peak_season is None and _class_alias(class_code) in ("1A", "2A"):
            peak_season = False
        if peak_season is None and journey_date is not None:
            peak_season = _is_peak_season(journey_date)

        train_name = train_data.get("train_name", "")
        route = train_data.get("route", [])
        d1 = d2 = None
        for stop in route:
            sc = stop.get("station_code", "")
            if sc == from_station:
                d1 = stop.get("distance_km", 0)
            if sc == to_station:
                d2 = stop.get("distance_km", 0)
        if d1 is None or d2 is None:
            return {"error": f"Could not find distance between {from_station} and {to_station} for train {train_number}"}
        if d2 < d1:
            orig = route[0].get("station_code", "?") if route else "?"
            dest = route[-1].get("station_code", "?") if route else "?"
            return {"error": f"Invalid direction: {from_station} ({d1}km) comes after {to_station} ({d2}km) on this route. Train {train_number} runs from {orig} to {dest}."}
        distance = d2 - d1

        table_name = self.get_fare_table(category, train_name, class_code, service_profile=train_data.get("service_profile"))
        eff_class = self._effective_fare_class(table_name, category, train_name, class_code)
        eff_distance = self._effective_distance(table_name, class_code, distance)
        if quota in ("TATKAL", "PREMIUM_TATKAL", "PT"):
            if table_name == "Vande_Bharat_Sleeper":
                return {"error": "Tatkal / Premium Tatkal quota is not available on Vande Bharat Sleeper (confirmed tickets only)"}
            min_dists = self.tatkal_rules["regular_tatkal"].get("minimum_distance_km", {})
            cls_alias = _class_alias(class_code)
            if cls_alias not in min_dists:
                return {"error": f"Tatkal / Premium Tatkal quota is not available for class {class_code}"}
            cls_min_dist = min_dists[cls_alias]
            if cls_min_dist > 0 and eff_distance < cls_min_dist:
                total_route = route[-1].get("distance_km", 0) if route else 0
                eff_distance = total_route if 0 < total_route < cls_min_dist else cls_min_dist

        base_fare = self.get_base_fare(table_name, eff_class, eff_distance, peak_season=peak_season)
        if base_fare is None:
            return {"error": f"No base fare found for class {class_code} in table {table_name} at distance {distance}km"}

        hp_lean = self.has_peak_lean(train_number, class_code)
        lean_base = None
        if hp_lean and peak_season is None:
            lean_base = self.get_base_fare(table_name, eff_class, eff_distance, peak_season=False)

        tatkal_charge = self.calc_tatkal(base_fare, class_code, eff_distance, quota)
        surcharges = self.calc_surcharges(class_code, category, payment_method, gateway, payment_mode=payment_mode)
        if table_name == "Vande_Bharat_Sleeper":
            # CC 06/2026: basic fare + GST only (no reservation/superfast; verified vs 27575 ticket_fare)
            surcharges["reservation_fee"] = 0
            surcharges["superfast_surcharge"] = 0

        total_pax = max(1, num_adults) + max(0, num_children)
        child_factor = 1.0 if quota in ("TATKAL", "PREMIUM_TATKAL", "PT") else 0.5
        child_base = round(base_fare * child_factor)

        sf_per = surcharges["superfast_surcharge"]
        res_per = surcharges["reservation_fee"]
        base_total = round(num_adults * base_fare + num_children * child_base, 2)
        tatkal_total = total_pax * tatkal_charge
        superfast_total = total_pax * sf_per
        reservation_total = total_pax * res_per

        gst = self.calc_gst(base_fare, tatkal_charge, sf_per, res_per, class_code)
        gst_child = self.calc_gst(child_base, tatkal_charge, sf_per, res_per, class_code)
        gst_total = num_adults * gst + num_children * gst_child

        raw_ticket_subtotal = base_total + tatkal_total + superfast_total + reservation_total + gst_total
        if table_name != "Namo_Bharat_RRTS":
            rounded_subtotal = math.ceil(raw_ticket_subtotal / 5) * 5
            rounding_adj = round(rounded_subtotal - raw_ticket_subtotal, 2)
        else:
            rounded_subtotal = round(raw_ticket_subtotal, 2)
            rounding_adj = 0.0

        pg_percent = surcharges.pop("pg_is_percent", False)
        pg_charge = surcharges["pg_charge"]
        if pg_percent:
            pg_base = base_total + tatkal_total + superfast_total + reservation_total + rounding_adj + surcharges["convenience_fee"]
            if (payment_method or "").lower() == "debit":
                pg_charge = self._debit_pg_rate(gateway, pg_base)
            pg_charge = round(pg_base * pg_charge / 100)
        surcharges["pg_charge"] = pg_charge
        pg_gst = round(pg_charge * 0.18, 2) if pg_charge > 0 else 0.0
        surcharges["pg_gst"] = pg_gst

        total = round(
            rounded_subtotal
            + surcharges["convenience_fee"] + surcharges["convenience_fee_gst"]
            + pg_charge + pg_gst,
            2,
        )

        return {
            "train_number": train_number,
            "train_name": train_name,
            "category": category,
            "service_profile": train_data.get("service_profile"),
            "from_station": from_station,
            "to_station": to_station,
            "class": class_code,
            "quota": quota,
            "gateway": gateway or "irctc_ipay",
            "payment_mode": payment_mode,
            "peak_season": peak_season,
            "has_peak_lean": hp_lean,
            "lean_base_fare": lean_base,
            "distance_km": distance,
            "chargeable_distance_km": eff_distance,
            "num_adults": num_adults,
            "num_children": num_children,
            "child_factor": child_factor,
            "base_fare": base_fare,
            "tatkal_charge": tatkal_charge,
            "tatkal_pricing_type": "dynamic_starting_estimate" if quota in ("PREMIUM_TATKAL", "PT") else None,
            "superfast_surcharge": sf_per,
            "reservation_fee": res_per,
            "convenience_fee": surcharges["convenience_fee"],
            "convenience_fee_gst": surcharges["convenience_fee_gst"],
            "payment_gateway_charge": pg_charge,
            "payment_gateway_gst": pg_gst,
            "gst_on_fare": gst,
            "rounding_adjustment": rounding_adj,
            "base_total": base_total,
            "tatkal_total": tatkal_total,
            "superfast_total": superfast_total,
            "reservation_total": reservation_total,
            "gst_on_fare_total": gst_total,
            "total": total,
        }


_FARE_CALC_SINGLETON: "FareCalculator | None" = None


def get_fare_calculator() -> "FareCalculator":
    """Process-wide shared calculator (timetable/fare-rate loads are cached)."""
    global _FARE_CALC_SINGLETON
    if _FARE_CALC_SINGLETON is None:
        _FARE_CALC_SINGLETON = FareCalculator()
    return _FARE_CALC_SINGLETON
