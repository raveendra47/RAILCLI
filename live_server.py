"""Local web server and API bridge for the RailTools interactive web UI.

Serves the current RailTools frontend from ``.pages-build/`` when a Pages
build exists (``python scripts/build_railtools_pages.py``), otherwise the
legacy ``web/`` frontend, on http://127.0.0.1:8765, and exposes JSON
endpoints backed by the local railway datasets and ``src.services.*``:

    GET /                  -> <web dir>/index.html
    GET /ping              -> health check
    GET /api/catalog       -> compressed station, train, rule, and fare-config catalog
    GET /api/train         -> full train metadata & timetable (?number=12301)
    GET /api/station       -> full station details & passing trains (?code=NDLS)
    GET /api/fare          -> fare breakdown (?train=...&from=...&to=...&class=...)
    GET /api/refund        -> cancellation & refund calculator
    GET /api/trains        -> trains between stations (?from=...&to=...&category=...)
    GET /api/availability  -> live seat availability & fare
    GET /api/live | /live  -> live train running status
    GET /api/station-live  -> live station board (?station=NDLS&window=12)
    GET /api/pnr           -> live PNR status (?pnr=1234567890)

Run from project root:
    python live_server.py [--host 127.0.0.1] [--port 8765] [--no-browser]
"""
from __future__ import annotations

import argparse
import gzip
import mimetypes
import os
import re
import sys
import threading
import webbrowser
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from urllib.parse import parse_qs, urlparse

from src.constants import CATEGORY_TO_FILE, CLASS_LABELS, QUOTA_OPTIONS
from src.paths import DATA_DIR, PROCESSED_DIR, PROJECT_ROOT, REFERENCE_DIR, TIMETABLE_DIR, DATA_MODE
from src.services.fare import FareCalculator
from src.services.live_status import LiveStatus
from src.services.pnr_lookup import PNRLookup
from src.services.refund import CancellationCalculator
from src.services.seat_availability import SeatAvailability
from src.services.station_live import StationLive
from src.services.train_between import TrainsBetweenStations
from src.services.validators import (
    VALID_CATEGORIES,
    validate_class,
    validate_date,
    validate_gateway,
    validate_payment_method,
    validate_pmode,
    validate_pnr,
    validate_positive_int,
    validate_quota,
    validate_seat_quota,
    validate_station,
    validate_status,
    validate_train,
)
from src.utils import load_json

WEB_DIR = os.path.join(PROJECT_ROOT, "web")
PAGES_BUILD_DIR = os.path.join(PROJECT_ROOT, ".pages-build")


def _default_web_dir() -> str:
    """Prefer a built RailTools Pages output (current UI); fall back to legacy web/."""
    if os.path.isfile(os.path.join(PAGES_BUILD_DIR, "index.html")):
        return PAGES_BUILD_DIR
    return WEB_DIR

_MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}


class LocalDataStore:
    """Thread-safe lazy cache for static timetables, stations, and service singletons."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._loaded = False
        self._trains_by_no: dict[str, dict] = {}
        self._train_classes: dict[str, list[str]] = {}
        self._stations_by_code: dict[str, dict] = {}
        self._station_trains: dict[str, list[dict]] = {}
        self._railradar_schedule_cache: dict[str, list[dict]] = {}
        self._train_freq_cache: dict[str, tuple[list[str], str]] = {}
        self._catalog_json: bytes | None = None
        self._catalog_gzip: bytes | None = None
        self._fare_calc: FareCalculator | None = None
        self._cancel_calc: CancellationCalculator | None = None
        self._tbs: TrainsBetweenStations | None = None

    @property
    def fare_calc(self) -> FareCalculator:
        if self._fare_calc is None:
            with self._lock:
                if self._fare_calc is None:
                    self._fare_calc = FareCalculator()
        return self._fare_calc

    @property
    def cancel_calc(self) -> CancellationCalculator:
        if self._cancel_calc is None:
            with self._lock:
                if self._cancel_calc is None:
                    self._cancel_calc = CancellationCalculator()
        return self._cancel_calc

    @property
    def tbs(self) -> TrainsBetweenStations:
        if self._tbs is None:
            with self._lock:
                if self._tbs is None:
                    self._tbs = TrainsBetweenStations()
        return self._tbs

    def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        with self._lock:
            if self._loaded:
                return

            stations: dict[str, dict] = {}

            if DATA_MODE == "db":
                from src.services.db import get_db
                for code, row in get_db().stations_lookup().items():
                    stations[code] = {
                        "code": code,
                        "name": row.get("name", "") or "",
                        "district": row.get("district") or "",
                        "state": row.get("state") or "",
                        "zone": row.get("zone") or "",
                        "division": row.get("division") or "",
                        "passing": int(row.get("trains_passing") or 0),
                    }

            master_path = os.path.join(PROCESSED_DIR, "Stations", "stations_master.json")
            if DATA_MODE != "db" and os.path.exists(master_path):
                master = load_json(master_path)
                for row in master.get("all_stations_list", []):
                    code = str(row.get("code", "")).strip().upper()
                    if not code:
                        continue
                    stations[code] = {
                        "code": code,
                        "name": row.get("name", "") or "",
                        "district": row.get("district") or "",
                        "state": row.get("state") or "",
                        "zone": "",
                        "division": "",
                        "passing": int(row.get("trains_passing") or 0),
                    }

            zoned_path = os.path.join(PROCESSED_DIR, "Stations", "stations_with_zone.json")
            if DATA_MODE != "db" and os.path.exists(zoned_path):
                zoned = load_json(zoned_path)
                for zone, rows in zoned.items():
                    if not isinstance(rows, list):
                        continue
                    for row in rows:
                        code = str(row.get("code", "")).strip().upper()
                        if not code:
                            continue
                        entry = stations.setdefault(
                            code,
                            {
                                "code": code,
                                "name": row.get("name", "") or "",
                                "district": "",
                                "state": row.get("state") or "",
                                "zone": zone,
                                "division": row.get("division") or "",
                                "passing": 0,
                            },
                        )
                        if not entry["zone"]:
                            entry["zone"] = zone
                        if not entry["division"] and row.get("division"):
                            entry["division"] = row.get("division")
                        if not entry["state"] and row.get("state"):
                            entry["state"] = row.get("state")
                        if not entry["name"] and row.get("name"):
                            entry["name"] = row.get("name")

            cat_lookup: dict[str, str] = {}
            cat_counts: dict[str, int] = {}
            if DATA_MODE == "db":
                from src.services.db import get_db
                _cats = get_db().categories()
                cat_counts = {c: len(v) for c, v in _cats.get("categories", {}).items()}
                for cat, tlist in _cats.get("categories", {}).items():
                    for tn in tlist:
                        cat_lookup[str(tn)] = cat
            cat_file = os.path.join(PROCESSED_DIR, "Trains", "categorized_trains.json")
            if DATA_MODE != "db" and os.path.exists(cat_file):
                cat_data = load_json(cat_file)
                cat_counts = cat_data.get("metadata", {}).get("category_counts", {})
                for cat, tlist in cat_data.get("categories", {}).items():
                    for tn in tlist:
                        cat_lookup[str(tn)] = cat

            # Pre-load timetables and index all trains + stations once
            trains_summary: list[dict] = []
            trains_by_no: dict[str, dict] = {}
            station_trains: dict[str, list[dict]] = {}

            loaded_files: set[str] = set()
            for cat, fname in CATEGORY_TO_FILE.items():
                if fname in loaded_files:
                    continue
                loaded_files.add(fname)
                if DATA_MODE == "db":
                    from src.services.db import get_db
                    raw_trains = get_db().load_timetable(cat)
                else:
                    path = os.path.join(TIMETABLE_DIR, fname)
                    if not os.path.exists(path):
                        continue
                    raw_trains = load_json(path)
                for tnum, tdata in raw_trains.items():
                    tnum_str = str(tnum).strip()
                    route = tdata.get("route") or []
                    t_cat = cat_lookup.get(tnum_str, cat)
                    t_classes = list(tdata.get("classes") or [])
                    self._train_classes[tnum_str] = t_classes

                    total_dist = 0
                    if route:
                        try:
                            total_dist = int(float(route[-1].get("distance_km") or 0))
                        except (TypeError, ValueError):
                            total_dist = 0

                    full_record = {
                        "train_number": tnum_str,
                        "train_name": tdata.get("train_name", ""),
                        "category": t_cat,
                        "origin": tdata.get("origin", ""),
                        "destination": tdata.get("destination", ""),
                        "total_stations": tdata.get("total_stations", len(route)),
                        "distance_km": total_dist,
                        "classes": self._train_classes.get(tnum_str, []),
                        "route": route,
                    }
                    trains_by_no[tnum_str] = full_record

                    orig_code = route[0].get("station_code", "") if route else ""
                    dest_code = route[-1].get("station_code", "") if route else ""
                    trains_summary.append({
                        "n": tnum_str,
                        "name": tdata.get("train_name", ""),
                        "cat": t_cat,
                        "orig": tdata.get("origin", ""),
                        "orig_code": orig_code,
                        "dest": tdata.get("destination", ""),
                        "dest_code": dest_code,
                        "stops": int(tdata.get("total_stations") or len(route)),
                        "dist": total_dist,
                        "classes": self._train_classes.get(tnum_str, []),
                    })

                    for idx, stop in enumerate(route):
                        scode = str(stop.get("station_code", "")).strip().upper()
                        sname = stop.get("station_name", "") or ""
                        if not scode or scode == "-":
                            continue
                        if scode not in stations:
                            stations[scode] = {
                                "code": scode,
                                "name": sname,
                                "district": "",
                                "state": "",
                                "zone": "",
                                "division": "",
                                "passing": 0,
                            }
                        elif not stations[scode]["name"] and sname:
                            stations[scode]["name"] = sname

                        station_trains.setdefault(scode, []).append({
                            "train_number": tnum_str,
                            "train_name": tdata.get("train_name", ""),
                            "category": t_cat,
                            "origin": tdata.get("origin", ""),
                            "destination": tdata.get("destination", ""),
                            "arrival": stop.get("arrival", "-"),
                            "departure": stop.get("departure", "-"),
                            "halt": stop.get("halt", "-"),
                            "distance_km": stop.get("distance_km", 0),
                            "day": stop.get("day", "1"),
                            "stop_index": idx + 1,
                            "total_stops": len(route),
                            "classes": self._train_classes.get(tnum_str, []),
                        })

            def _stop_sort_key(row: dict) -> tuple[int, str]:
                arr = str(row.get("arrival") or "").strip()
                dep = str(row.get("departure") or "").strip()
                m = _HHMM_RE.search(arr) or _HHMM_RE.search(dep)
                if not m:
                    return (9999, str(row.get("train_number") or ""))
                return (int(m.group(1)) * 60 + int(m.group(2)), str(row.get("train_number") or ""))

            for scode, tlist in station_trains.items():
                tlist.sort(key=_stop_sort_key)
                if scode in stations:
                    stations[scode]["passing"] = max(stations[scode]["passing"], len(tlist))

            trains_summary.sort(key=lambda x: x["n"])
            stations_list = sorted(stations.values(), key=lambda x: x["code"])

            surcharges_path = os.path.join(REFERENCE_DIR, "surcharges.json")
            tatkal_path = os.path.join(REFERENCE_DIR, "tatkal_rules.json")
            surcharges_doc = load_json(surcharges_path) if os.path.exists(surcharges_path) else {}
            tatkal_doc = load_json(tatkal_path) if os.path.exists(tatkal_path) else {}

            catalog_payload = {
                "meta": {
                    "total_trains": len(trains_summary),
                    "total_stations": len(stations_list),
                    "category_counts": cat_counts,
                },
                "trains": trains_summary,
                "stations": stations_list,
                "categories": sorted(VALID_CATEGORIES),
                "class_labels": CLASS_LABELS,
                "quota_options": QUOTA_OPTIONS,
                "surcharges": surcharges_doc,
                "tatkal_rules": tatkal_doc,
            }

            raw_bytes = json.dumps(
                catalog_payload, ensure_ascii=False, separators=(",", ":")
            ).encode("utf-8")

            self._trains_by_no = trains_by_no
            self._stations_by_code = stations
            self._station_trains = station_trains
            self._catalog_json = raw_bytes
            self._catalog_gzip = gzip.compress(raw_bytes, compresslevel=6)
            self._loaded = True

    def get_catalog_bytes(self, accept_gzip: bool) -> tuple[bytes, bool]:
        self._ensure_loaded()
        if accept_gzip and self._catalog_gzip is not None:
            return self._catalog_gzip, True
        assert self._catalog_json is not None
        return self._catalog_json, False

    def get_train(self, train_number: str) -> dict | None:
        self._ensure_loaded()
        rec = self._trains_by_no.get(train_number)
        if not rec:
            return None
        fc = self.fare_calc
        classes = rec.get("classes") or []
        rep_cls = classes[0] if classes else "SL"
        fare_table = fc.get_fare_table(rec["category"], rec["train_name"], rep_cls)
        return {
            **rec,
            "fare_table": fare_table,
            "has_peak_lean": fc.has_peak_lean(train_number, rep_cls),
        }

    def cache_railradar_schedule(self, code: str, daily_schedule: list[dict]) -> list[dict]:
        """Store and enrich RailRadar daily_schedule with local classes/total_stops."""
        self._ensure_loaded()
        enriched: list[dict] = []
        for row in daily_schedule or []:
            tn = str(row.get("train_number") or "").strip()
            local_rec = self._trains_by_no.get(tn)
            classes = self._train_classes.get(tn) or (local_rec or {}).get("classes") or []
            total_stops = (local_rec or {}).get("total_stations") or row.get("total_stops") or ""
            run_days = list(row.get("run_days") or [])
            freq = str(row.get("frequency") or "")
            if run_days or freq:
                self._train_freq_cache[tn] = (run_days, freq)
            enriched.append({
                **row,
                "total_stops": total_stops,
                "classes": classes,
            })

        def _arr_sort_key(r: dict) -> tuple[int, str]:
            arr = str(r.get("arrival") or "").strip()
            dep = str(r.get("departure") or "").strip()
            m = _HHMM_RE.search(arr) or _HHMM_RE.search(dep)
            if not m:
                return (9999, str(r.get("train_number") or ""))
            return (int(m.group(1)) * 60 + int(m.group(2)), str(r.get("train_number") or ""))

        enriched.sort(key=_arr_sort_key)
        with self._lock:
            self._railradar_schedule_cache[code] = enriched
        return enriched

    def get_station(self, code: str, prefer_railradar: bool = False) -> dict | None:
        self._ensure_loaded()
        info = self._stations_by_code.get(code)
        rr_trains = self._railradar_schedule_cache.get(code)
        if rr_trains is None and prefer_railradar:
            try:
                live_res = StationLive().get_station_status(code, window_hours=8)
                if live_res.get("daily_schedule"):
                    rr_trains = self.cache_railradar_schedule(code, live_res["daily_schedule"])
            except Exception:
                rr_trains = None

        if rr_trains:
            return {
                **(info or {"code": code, "name": "", "district": "", "state": "", "zone": "", "division": "", "passing": len(rr_trains)}),
                "passing": len(rr_trains),
                "schedule_source": "railradar",
                "trains": rr_trains,
            }

        trains = self._station_trains.get(code, [])
        if not info and not trains:
            return None
        enriched_local = []
        for row in trains:
            tn = str(row.get("train_number") or "")
            cached_freq = self._train_freq_cache.get(tn)
            if cached_freq:
                enriched_local.append({**row, "run_days": cached_freq[0], "frequency": cached_freq[1]})
            else:
                enriched_local.append(row)
        return {
            **(info or {"code": code, "name": "", "district": "", "state": "", "zone": "", "division": "", "passing": len(trains)}),
            "schedule_source": "local",
            "trains": enriched_local,
        }


DATA_STORE = LocalDataStore()


def _parse_bool_flag(raw: str | None) -> tuple[bool, bool | None]:
    if raw is None or raw.strip() == "":
        return True, None
    val = raw.strip().lower()
    if val in ("true", "1", "yes", "peak"):
        return True, True
    if val in ("false", "0", "no", "lean"):
        return True, False
    return False, None


def _parse_start_day(params: dict[str, str]) -> tuple[bool, int | str]:
    sd_raw = params.get("start_day", "").strip()
    date_raw = params.get("date", "").strip()
    if sd_raw != "":
        try:
            sd = int(sd_raw)
        except ValueError:
            return False, f"Invalid start_day '{sd_raw}': must be 0, 1, or 2."
        if sd not in (0, 1, 2):
            return False, f"Invalid start_day '{sd}': must be 0 (Today), 1 (Yesterday), or 2 (2 days ago)."
        return True, sd
    if date_raw:
        ok, norm = validate_date(date_raw)
        if not ok:
            return False, norm
        target = datetime.strptime(norm, "%Y-%m-%d").date()
        delta = (date.today() - target).days
        if delta < 0 or delta > 2:
            return False, f"Live status only supports journeys started Today, Yesterday, or 2 days ago (got {norm})."
        return True, delta
    return True, 0


def _to_dd_mm_yyyy(date_str: str) -> tuple[bool, str]:
    ok, norm = validate_date(date_str)
    if not ok:
        return False, norm
    dt = datetime.strptime(norm, "%Y-%m-%d")
    return True, dt.strftime("%d-%m-%Y")


def _compute_refund_response(params: dict[str, str]) -> tuple[dict, int]:
    fc = DATA_STORE.fare_calc
    cc = DATA_STORE.cancel_calc

    hrs_raw = params.get("hours", "").strip()
    hrs: float | None = None
    if hrs_raw != "":
        try:
            hrs = float(hrs_raw)
            if hrs < 0:
                return {"error": "Hours before departure cannot be negative."}, 400
        except ValueError:
            return {"error": f"Invalid hours value '{hrs_raw}'."}, 400

    ok, val = validate_quota(params.get("quota") or "GN")
    if not ok:
        return {"error": val}, 400
    quota = val

    ok, val = validate_status(params.get("status") or "confirmed")
    if not ok:
        return {"error": val}, 400
    status = val

    ok, val = validate_positive_int(params.get("pax") or "1", "Passengers")
    if not ok:
        return {"error": val}, 400
    pax = int(val)

    # Manual base-fare shortcut (compatible with CLI `cancel` mode)
    base_fare_raw = params.get("base_fare", "").strip()
    if base_fare_raw and not params.get("train", "").strip():
        try:
            base_fare = float(base_fare_raw)
            if base_fare < 0:
                return {"error": "Base fare cannot be negative."}, 400
        except ValueError:
            return {"error": f"Invalid base_fare '{base_fare_raw}'."}, 400

        ok, cls = validate_class(params.get("class", ""))
        if not ok:
            return {"error": cls}, 400

        cancel = cc.calc_cancellation(base_fare, cls, hrs, quota=quota, status=status) if hrs is not None else None
        if cancel and cancel.get("no_refund"):
            cancel_charge = round(float(base_fare), 2)
            cancel_gst = 0
            net_per_pax = 0.0
        else:
            cancel_charge = cancel["charge"] if cancel else 0
            cancel_gst = cancel.get("gst", 0) if cancel else 0
            net_per_pax = round(max(0.0, base_fare - cancel_charge - cancel_gst), 2)
        return {
            "mode": "manual",
            "class": cls,
            "quota": quota,
            "status": status,
            "num_passengers": pax,
            "cancellation_hours": hrs,
            "base_fare": base_fare,
            "total_paid_per_pax": round(base_fare, 2),
            "total_paid": round(base_fare * pax, 2),
            "forfeited_components": None,
            "cancellation_charge_per_pax": cancel_charge,
            "cancellation_gst_per_pax": cancel_gst,
            "cancellation_note": cancel.get("note", "No cancellation") if cancel else "No cancellation",
            "net_refund_per_pax": net_per_pax,
            "net_refund_total": round(net_per_pax * pax, 2),
        }, 200

    ok, tnum = validate_train(params.get("train", ""))
    if not ok:
        return {"error": tnum}, 400
    ok, frm = validate_station(params.get("from", ""))
    if not ok:
        return {"error": frm}, 400
    ok, to = validate_station(params.get("to", ""))
    if not ok:
        return {"error": to}, 400
    ok, cls = validate_class(params.get("class", ""))
    if not ok:
        return {"error": cls}, 400
    ok, pm = validate_payment_method(params.get("payment_method") or "upi")
    if not ok:
        return {"error": pm}, 400

    gw = None
    if params.get("gateway", "").strip():
        ok, gw = validate_gateway(params["gateway"])
        if not ok:
            return {"error": gw}, 400

    ok, peak_season = _parse_bool_flag(params.get("peak_season"))
    if not ok:
        return {"error": "Invalid peak_season value: use true/false or leave empty."}, 400

    jd = None
    if params.get("date", "").strip():
        ok, jd = validate_date(params["date"])
        if not ok:
            return {"error": jd}, 400

    payment_mode: int | None = None
    if params.get("pmode", "").strip():
        ok, pmode_val = validate_pmode(params["pmode"])
        if not ok:
            return {"error": pmode_val}, 400
        payment_mode = int(pmode_val)

    allow_static_estimate = str(params.get("allow_static_estimate", "")).strip().lower() in ("1", "true", "yes")

    fare = fc.calculate_fare(
        tnum,
        frm,
        to,
        cls,
        quota=quota,
        payment_method=pm,
        gateway=gw,
        peak_season=peak_season,
        journey_date=jd,
        payment_mode=payment_mode,
        num_adults=pax,
        allow_static_estimate=allow_static_estimate,
    )
    if fare.get("error"):
        payload = {"error": fare["error"]}
        if fare.get("error_code"):
            payload["error_code"] = fare["error_code"]
        return payload, 400

    cancel = cc.calc_cancellation(fare["base_fare"], cls, hrs, quota=quota, status=status, service_profile=fare.get("service_profile") or "") if hrs is not None else None

    forfeited = {}
    if quota == "TATKAL" and status == "confirmed":
        forfeited["Tatkal Charge"] = fare.get("tatkal_charge", 0)
    elif quota in ("PREMIUM_TATKAL", "PT"):
        forfeited["Premium Tatkal Charge"] = fare.get("tatkal_charge", 0)

    total_paid = round(float(fare["total"]), 2)
    total_paid_per_pax = round(total_paid / pax, 2)
    non_refundable = (
        float(fare.get("convenience_fee", 0) or 0)
        + float(fare.get("convenience_fee_gst", 0) or 0)
        + float(fare.get("payment_gateway_charge", 0) or 0)
        + float(fare.get("payment_gateway_gst", 0) or 0)
    )
    refundable_per_pax = round((total_paid - non_refundable) / pax, 2)
    forfeited_total = sum(forfeited.values())

    if cancel and cancel.get("no_refund"):
        cancel_charge_per_pax = round(max(0.0, refundable_per_pax - forfeited_total), 2)
        cancel_gst_per_pax = 0
        net_refund_per_pax = 0.0
    else:
        cancel_charge_per_pax = cancel["charge"] if cancel else 0
        cancel_gst_per_pax = cancel.get("gst", 0) if cancel else 0
        net_refund_per_pax = round(
            max(0.0, refundable_per_pax - cancel_charge_per_pax - cancel_gst_per_pax - forfeited_total),
            2,
        )
    net_refund_total = round(net_refund_per_pax * pax, 2)

    return {
        "mode": "ticket",
        "train_number": tnum,
        "train_name": fare.get("train_name", ""),
        "category": fare.get("category", ""),
        "from_station": frm,
        "to_station": to,
        "distance_km": fare.get("distance_km"),
        "class": cls,
        "quota": quota,
        "status": status,
        "num_passengers": pax,
        "cancellation_hours": hrs,
        "breakdown": {
            k: fare[k]
            for k in (
                "base_fare",
                "tatkal_charge",
                "superfast_surcharge",
                "reservation_fee",
                "convenience_fee",
                "convenience_fee_gst",
                "payment_gateway_charge",
                "payment_gateway_gst",
                "gst_on_fare",
                "rounding_adjustment",
            )
        },
        "non_refundable_fees": round(non_refundable, 2),
        "total_paid_per_pax": total_paid_per_pax,
        "total_paid": total_paid,
        "forfeited_components": forfeited if forfeited else None,
        "cancellation_charge_per_pax": cancel_charge_per_pax,
        "cancellation_gst_per_pax": cancel_gst_per_pax,
        "cancellation_note": cancel.get("note", "No cancellation") if cancel else "No cancellation",
        "no_refund": bool(cancel and cancel.get("no_refund")),
        "net_refund_per_pax": net_refund_per_pax,
        "net_refund_total": net_refund_total,
    }, 200


_HHMM_RE = re.compile(r"\b(\d{1,2}):(\d{2})\b")


def _extract_hhmm(raw: str | None) -> str:
    if not raw:
        return ""
    s = str(raw).strip()
    if s in ("-", "SRC", "DSTN"):
        return s
    m = _HHMM_RE.search(s)
    if not m:
        return s
    return f"{int(m.group(1)):02d}:{int(m.group(2)):02d}"


def _minutes_offset(hhmm: str, now_min: int) -> int | None:
    m = _HHMM_RE.search(hhmm or "")
    if not m:
        return None
    tm = int(m.group(1)) * 60 + int(m.group(2))
    diff = tm - now_min
    if diff < -30:
        diff += 1440
    return diff


def _merge_station_timetable(result: dict, scode: str, window_hours: int, now_ist: datetime | None = None) -> dict:
    """Merge live StationLive rows with upcoming scheduled trains from local timetables."""
    live_trains = list(result.get("trains") or [])
    now = now_ist or (datetime.now(timezone.utc) + timedelta(hours=5, minutes=30))
    now_min = now.hour * 60 + now.minute
    max_min = window_hours * 60

    seen_nos: set[str] = set()
    annotated: list[tuple[int, dict]] = []
    for item in live_trains:
        tn = str(item.get("train_number") or "").strip()
        if tn:
            seen_nos.add(tn)
        arr = item.get("scheduled_arrival", "")
        dep = item.get("scheduled_departure", "")
        ref = dep if arr == "SRC" else (arr if dep == "DSTN" else (arr or dep))
        off = _minutes_offset(ref, now_min)
        row = {**item, "source": item.get("source") or "live"}
        annotated.append((off if off is not None else max_min + 1, row))

    stn_rec = DATA_STORE.get_station(scode)
    if stn_rec:
        if not result.get("station_name") and stn_rec.get("name"):
            result["station_name"] = stn_rec["name"]
        for lt in stn_rec.get("trains") or []:
            tn = str(lt.get("train_number") or "").strip()
            if not tn or tn in seen_nos:
                continue
            raw_arr = lt.get("arrival", "-")
            raw_dep = lt.get("departure", "-")
            arr = "SRC" if raw_arr == "-" and int(lt.get("stop_index") or 0) == 1 else _extract_hhmm(raw_arr)
            dep = "DSTN" if raw_dep == "-" and int(lt.get("stop_index") or 0) == int(lt.get("total_stops") or 0) else _extract_hhmm(raw_dep)
            ref = dep if arr in ("SRC", "-", "") else arr
            off = _minutes_offset(ref, now_min)
            if off is None or off > max_min:
                continue
            day_num = 1
            try:
                day_num = max(1, int(lt.get("day") or 1))
            except (TypeError, ValueError):
                day_num = 1
            seen_nos.add(tn)
            annotated.append((
                off,
                {
                    "train_number": tn,
                    "train_name": lt.get("train_name", ""),
                    "category": lt.get("category", ""),
                    "origin": lt.get("origin", ""),
                    "destination": lt.get("destination", ""),
                    "platform": "",
                    "scheduled_arrival": arr or "-",
                    "scheduled_departure": dep or "-",
                    "delay_arrival_min": 0,
                    "delay_departure_min": 0,
                    "status": "scheduled",
                    "source": "timetable",
                    "day": day_num,
                    "suggested_start_day": min(2, day_num - 1),
                },
            ))

    annotated.sort(key=lambda pair: (pair[0], pair[1].get("train_number", "")))
    merged = [pair[1] for pair in annotated]
    result["trains"] = merged
    result["live_count"] = sum(1 for t in merged if t.get("source") != "timetable")
    result["scheduled_count"] = sum(1 for t in merged if t.get("source") == "timetable")
    return result


class Handler(BaseHTTPRequestHandler):
    server_version = "RailToolsBridge/2.0"

    def log_message(self, format: str, *args) -> None:  # noqa: A002 (name must match base class)
        sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(), format % args))

    def _send_json(self, payload: dict | list, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_raw(body, "application/json; charset=utf-8", status=status)

    def _send_raw(
        self,
        body: bytes,
        content_type: str,
        status: int = 200,
        gzipped: bool = False,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Cache-Control", "no-store")
        if gzipped:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _serve_static(self, rel_path: str) -> None:
        clean = rel_path.lstrip("/") or "index.html"
        web_root = os.path.realpath(WEB_DIR)
        target = os.path.realpath(os.path.join(web_root, clean))
        if not (target == web_root or target.startswith(web_root + os.sep)):
            self._send_json({"error": "Forbidden"}, status=403)
            return
        if not os.path.isfile(target):
            self._send_json({"error": f"Not found: {rel_path}"}, status=404)
            return
        ext = os.path.splitext(target)[1].lower()
        ctype = _MIME_TYPES.get(ext) or mimetypes.guess_type(target)[0] or "application/octet-stream"
        with open(target, "rb") as fh:
            data = fh.read()
        self._send_raw(data, ctype, status=200)

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        raw_path = parsed.path or "/"
        path = raw_path.rstrip("/") or "/"
        params = {k: v[0] for k, v in parse_qs(parsed.query).items()}

        if path == "/" or not path.startswith(("/api/", "/ping", "/live")):
            self._serve_static("index.html" if path == "/" else path)
            return

        if path == "/ping":
            self._send_json({"ok": True, "version": "2.0", "local_web": True})
            return

        try:
            if path == "/api/catalog":
                accept_enc = self.headers.get("Accept-Encoding", "")
                raw_bytes, is_gz = DATA_STORE.get_catalog_bytes("gzip" in accept_enc.lower())
                self._send_raw(raw_bytes, "application/json; charset=utf-8", status=200, gzipped=is_gz)
                return

            if path == "/api/train":
                ok, tnum = validate_train(params.get("number") or params.get("train") or "")
                if not ok:
                    self._send_json({"error": tnum}, status=400)
                    return
                rec = DATA_STORE.get_train(tnum)
                if not rec:
                    self._send_json({"error": f"Train {tnum} not found in local timetable database."}, status=404)
                    return
                self._send_json(rec)
                return

            if path == "/api/station":
                ok, scode = validate_station(params.get("code") or params.get("station") or "")
                if not ok:
                    self._send_json({"error": scode}, status=400)
                    return
                prefer_rr = params.get("live_schedule", "").strip() in ("1", "true", "yes")
                rec = DATA_STORE.get_station(scode, prefer_railradar=prefer_rr)
                if not rec:
                    self._send_json({"error": f"Station {scode} not found in local station database."}, status=404)
                    return
                self._send_json(rec)
                return

            if path == "/api/fare":
                ok, tnum = validate_train(params.get("train", ""))
                if not ok:
                    self._send_json({"error": tnum}, status=400)
                    return
                ok, frm = validate_station(params.get("from", ""))
                if not ok:
                    self._send_json({"error": frm}, status=400)
                    return
                ok, to = validate_station(params.get("to", ""))
                if not ok:
                    self._send_json({"error": to}, status=400)
                    return
                ok, cls = validate_class(params.get("class", ""))
                if not ok:
                    self._send_json({"error": cls}, status=400)
                    return
                ok, quota = validate_quota(params.get("quota") or "GN")
                if not ok:
                    self._send_json({"error": quota}, status=400)
                    return
                ok, pm = validate_payment_method(params.get("payment_method") or "upi")
                if not ok:
                    self._send_json({"error": pm}, status=400)
                    return

                gw = None
                if params.get("gateway", "").strip():
                    ok, gw = validate_gateway(params["gateway"])
                    if not ok:
                        self._send_json({"error": gw}, status=400)
                        return

                ok, peak_season = _parse_bool_flag(params.get("peak_season"))
                if not ok:
                    self._send_json({"error": "Invalid peak_season value: use true/false or leave empty."}, status=400)
                    return

                jd = None
                if params.get("date", "").strip():
                    ok, jd = validate_date(params["date"])
                    if not ok:
                        self._send_json({"error": jd}, status=400)
                        return

                payment_mode: int | None = None
                if params.get("pmode", "").strip():
                    ok, pmode_val = validate_pmode(params["pmode"])
                    if not ok:
                        self._send_json({"error": pmode_val}, status=400)
                        return
                    payment_mode = int(pmode_val)

                ok, adults_val = validate_positive_int(params.get("adults") or "1", "Adults")
                if not ok:
                    self._send_json({"error": adults_val}, status=400)
                    return
                adults = int(adults_val)

                children = 0
                if params.get("children", "").strip():
                    try:
                        children = int(params["children"])
                        if children < 0:
                            self._send_json({"error": "Children count cannot be negative."}, status=400)
                            return
                    except ValueError:
                        self._send_json({"error": f"Invalid children count '{params['children']}'."}, status=400)
                        return

                allow_static_estimate = str(params.get("allow_static_estimate", "")).strip().lower() in ("1", "true", "yes")

                fc = DATA_STORE.fare_calc
                result = fc.calculate_fare(
                    tnum,
                    frm,
                    to,
                    cls,
                    quota=quota,
                    payment_method=pm,
                    gateway=gw,
                    peak_season=peak_season,
                    journey_date=jd,
                    payment_mode=payment_mode,
                    num_adults=adults,
                    num_children=children,
                    allow_static_estimate=allow_static_estimate,
                )
                if result.get("error"):
                    self._send_json(result, status=400)
                    return
                result["fare_table"] = fc.get_fare_table(result.get("category", ""), result.get("train_name", ""), cls, service_profile=result.get("service_profile"))
                train_rec = DATA_STORE.get_train(tnum)
                if train_rec:
                    result["available_classes"] = train_rec.get("classes", [])
                peak = fc.peak_lean_summary(tnum)
                if peak and any(row.get("has_peak_lean") for row in peak.get("classes") or []):
                    result["peak_lean"] = peak
                self._send_json(result)
                return

            if path == "/api/refund":
                payload, status = _compute_refund_response(params)
                self._send_json(payload, status=status)
                return

            if path == "/api/trains":
                ok, frm = validate_station(params.get("from", ""))
                if not ok:
                    self._send_json({"error": frm}, status=400)
                    return
                ok, to = validate_station(params.get("to", ""))
                if not ok:
                    self._send_json({"error": to}, status=400)
                    return
                cat = params.get("category", "").strip() or None
                if cat and cat not in VALID_CATEGORIES:
                    self._send_json({"error": f"Invalid category '{cat}'."}, status=400)
                    return
                results = DATA_STORE.tbs.find_trains(frm, to, category=cat)
                self._send_json({"from": frm, "to": to, "category": cat, "count": len(results), "trains": results})
                return

            if path == "/api/availability":
                ok, tnum = validate_train(params.get("train", ""))
                if not ok:
                    self._send_json({"error": tnum}, status=400)
                    return
                ok, frm = validate_station(params.get("from", ""))
                if not ok:
                    self._send_json({"error": frm}, status=400)
                    return
                ok, to = validate_station(params.get("to", ""))
                if not ok:
                    self._send_json({"error": to}, status=400)
                    return
                ok, ddmmyyyy = _to_dd_mm_yyyy(params.get("date", ""))
                if not ok:
                    self._send_json({"error": ddmmyyyy}, status=400)
                    return
                ok, seat_quota = validate_seat_quota(params.get("quota") or "GN")
                if not ok:
                    self._send_json({"error": seat_quota}, status=400)
                    return

                cls_raw = (params.get("class") or "").strip().upper()
                sa = SeatAvailability()
                if cls_raw == "ALL":
                    train_rec = DATA_STORE.get_train(tnum)
                    cls_list = (train_rec or {}).get("classes") or ["1A", "2A", "3A", "SL"]
                    multi = sa.get_all_classes(tnum, ddmmyyyy, frm, to, cls_list, quotas=[seat_quota])
                    classes = {}
                    for cls_code, rows in (multi or {}).items():
                        if isinstance(rows, list) and len(rows) == 1:
                            classes[cls_code] = rows[0]
                        else:
                            classes[cls_code] = rows
                    self._send_json({
                        "train_number": tnum,
                        "date": ddmmyyyy,
                        "from": frm,
                        "to": to,
                        "quota": seat_quota,
                        "classes": classes,
                    })
                    return

                ok, cls = validate_class(cls_raw)
                if not ok:
                    self._send_json({"error": cls}, status=400)
                    return
                res = sa.get_availability(tnum, ddmmyyyy, frm, to, cls, quota=seat_quota)
                self._send_json(res)
                return

            if path in ("/live", "/api/live"):
                ok, tnum = validate_train(params.get("train", ""))
                if not ok:
                    self._send_json({"error": tnum}, status=400)
                    return
                ok, sd_or_err = _parse_start_day(params)
                if not ok:
                    self._send_json({"error": str(sd_or_err)}, status=400)
                    return
                result = LiveStatus().get_status(tnum, start_day=int(sd_or_err))
                if result.get("error"):
                    self._send_json(result, status=502 if "Network" in result["error"] else 404)
                    return
                self._send_json(result)
                return

            if path == "/api/station-live":
                ok, scode = validate_station(params.get("station") or params.get("code") or "")
                if not ok:
                    self._send_json({"error": scode}, status=400)
                    return
                win_raw = (params.get("window") or "8").strip()
                try:
                    window_hours = int(win_raw)
                    if window_hours < 2 or window_hours > 24:
                        self._send_json({"error": "Window hours must be between 2 and 24."}, status=400)
                        return
                except ValueError:
                    self._send_json({"error": f"Invalid window value '{win_raw}'."}, status=400)
                    return
                result = StationLive().get_station_status(scode, window_hours=window_hours)
                if result.get("daily_schedule"):
                    result["daily_schedule"] = DATA_STORE.cache_railradar_schedule(
                        scode, result["daily_schedule"]
                    )
                self._send_json(result)
                return

            if path == "/api/pnr":
                ok, pnr = validate_pnr(params.get("pnr", ""))
                if not ok:
                    self._send_json({"error": pnr}, status=400)
                    return
                result = PNRLookup().get_pnr_data(pnr)
                self._send_json(result)
                return

        except Exception as exc:  # noqa: BLE001
            self._send_json({"error": f"Server error: {exc}"}, status=500)
            return

        self._send_json({"error": f"Unknown path {path}"}, status=404)


_FALLBACK_PORTS = (8765, 5050, 5173, 5500, 8000, 8088, 3000, 0)


def _bind_server(host: str, preferred_port: int) -> ThreadingHTTPServer:
    """Bind ThreadingHTTPServer, falling back if a Windows port is excluded/busy."""
    candidates = [preferred_port] + [p for p in _FALLBACK_PORTS if p != preferred_port]
    last_exc: OSError | None = None
    for idx, cand in enumerate(candidates):
        try:
            server = ThreadingHTTPServer((host, cand), Handler)
            if idx > 0:
                actual = server.server_address[1]
                print(
                    f"Notice: port {preferred_port} could not be bound ({last_exc}); "
                    f"switched to http://{host}:{actual}/"
                )
            return server
        except OSError as exc:
            last_exc = exc
            continue
    raise PermissionError(
        f"Unable to bind any local port on {host} (last error: {last_exc}). "
        "On Windows, if even ephemeral port 0 raises WinError 10013, run from a normal "
        "PowerShell/Command Prompt outside any restricted sandbox or check antivirus/firewall rules."
    ) from last_exc


def run_server(host: str = "127.0.0.1", port: int = 8765, open_browser: bool = False) -> None:
    DATA_STORE._ensure_loaded()
    server = _bind_server(host, port)
    actual_port = server.server_address[1]
    url = f"http://{host}:{actual_port}/"
    print(f"RailTools local web server listening at {url}")
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down RailTools web server.")
        server.server_close()


def main() -> None:
    global WEB_DIR
    parser = argparse.ArgumentParser(description="Local RailTools web server & live bridge")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Port to listen on (default 8765)")
    parser.add_argument("--open", action="store_true", help="Open the UI in the default browser")
    parser.add_argument("--web", default=None, help="Folder to serve as the web page (default: ./.pages-build if built, else ./web)")
    args = parser.parse_args()
    if args.web:
        WEB_DIR = os.path.abspath(args.web)
        if not os.path.isfile(os.path.join(WEB_DIR, "index.html")):
            parser.error(f"--web folder has no index.html: {WEB_DIR}")
    else:
        WEB_DIR = _default_web_dir()
    print(f"Serving web UI from {WEB_DIR}")
    run_server(host=args.host, port=args.port, open_browser=args.open)


if __name__ == "__main__":
    main()