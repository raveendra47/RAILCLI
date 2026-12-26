from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

import requests

_WL_TOKENS = (
    "WL", "GNWL", "CKWL", "PQWL", "RLWL", "RSWL", "RLGN", "GNRS", "RQWL", "TQWL", "DPWL", "PANEL",
)
_STATUS_RE = re.compile(
    r"(CNF|CONFIRMED|RAC(?:\s*/\s*|\s*)\d*|CANCELLED|CAN|REGRET|"
    r"(?:GNWL|CKWL|PQWL|RLWL|RSWL|RLGN|GNRS|RQWL|TQWL|DPWL|PANEL)(?:\s*/\s*|\s*)\d*(?:\s*/\s*WL\s*\d+)?|"
    r"WL(?:\s*/\s*|\s*)\d*)",
    re.IGNORECASE,
)
_NOT_FOUND_RE = re.compile(
    r"FLUSHED PNR|PNR NOT YET GENERATED|PNR NOT FOUND|INVALID PNR|NO PNR|NOT GENERATED",
    re.IGNORECASE,
)
_PNR_RE = re.compile(r"^\d{10}$")

CNF = "CNF"
RAC = "RAC"
WL = "WL"
CAN = "CAN"
UNKNOWN = "UNKNOWN"

_CT_HOST = "https://cttrainsapi.confirmtkt.com"
_CT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Content-Type": "application/json",
    "Origin": "https://www.confirmtkt.com",
    "Referer": "https://www.confirmtkt.com/",
}


def norm_kind(text: Any) -> str:
    if not text:
        return UNKNOWN
    t = str(text).upper().strip()
    if "CNF" in t or "CONFIRMED" in t:
        return CNF
    if re.search(r"\bRAC\b", t) or t.startswith("RAC"):
        return RAC
    if "CANCEL" in t or re.search(r"\bCAN\b", t) or "REGRET" in t:
        return CAN
    if (
        re.search(r"\bWL\b", t)
        or any(tok in t for tok in _WL_TOKENS)
        or "WAITLIST" in t
        or "WAIT LIST" in t
    ):
        return WL
    return UNKNOWN


def norm_status(text: Any) -> str:
    raw = re.sub(r"\s+", " ", str(text or "").strip())
    if not raw:
        return ""
    kind = norm_kind(raw)
    m = re.search(r"\d+", raw)
    if kind == CNF:
        return CNF
    if kind == RAC:
        return "RAC " + m.group(0) if m else "RAC"
    if kind == WL:
        slash = re.search(r"/\s*WL\s*/?\s*(\d+)", raw, re.IGNORECASE)
        wl = re.search(r"\bWL\s*/?\s*(\d+)", raw, re.IGNORECASE)
        if slash:
            num = slash.group(1)
        elif wl:
            num = wl.group(1)
        else:
            num = m.group(0) if m else None
        return "WL " + num if num else "WL"
    if kind == CAN:
        return CAN
    return raw


def _clean_str(val: Any) -> str | None:
    if val is None:
        return None
    s = re.sub(r"\s+", " ", str(val)).strip()
    if not s or s.upper() in {"NULL", "NONE", "N/A", "NA", "-"}:
        return None
    return s


def _ci_get(mapping: dict[str, Any], *keys: str) -> Any:
    if not isinstance(mapping, dict):
        return None
    for k in keys:
        if k in mapping and mapping[k] is not None:
            return mapping[k]
    lower_map = {str(k).lower(): v for k, v in mapping.items()}
    for k in keys:
        val = lower_map.get(k.lower())
        if val is not None:
            return val
    return None


def _fmt_station_pair(code: Any, name: Any) -> str | None:
    c = _clean_str(code)
    n = _clean_str(name)
    if c and n:
        return f"{c.upper()} | {n}"
    return c.upper() if c else n


def _to_iso_date(raw: Any) -> str:
    """Normalize common PNR date formats to ISO YYYY-MM-DD ('' when unparseable)."""
    txt = re.sub(r"\s+", " ", str(raw or "")).strip()
    if not txt:
        return ""
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d-%b-%Y", "%d-%B-%Y", "%d %b %Y", "%d %B %Y"):
        try:
            return datetime.strptime(txt, fmt).date().isoformat()
        except ValueError:
            continue
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", txt)
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else ""


def format_date_label(raw: Any) -> str:
    """'15-01-2027' / '2027-01-15' -> '15 Jan 2027' ('' stays '')."""
    iso = _to_iso_date(raw)
    if not iso:
        return str(raw or "").strip()
    dt = date.fromisoformat(iso)
    return f"{dt.day} {dt.strftime('%b')} {dt.year}"


def format_inr(amount: Any) -> str:
    """Indian digit grouping: 2125 -> '₹2,125', 100000 -> '₹1,00,000'."""
    try:
        num = int(float(str(amount).replace(",", "").strip()))
    except (TypeError, ValueError):
        return f"₹{amount}"
    sign = "-" if num < 0 else ""
    digits = str(abs(num))
    if len(digits) <= 3:
        return f"{sign}₹{digits}"
    head, tail = digits[:-3], digits[-3:]
    groups = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return f"{sign}₹{','.join(groups + [tail])}"


def overall_status(passengers: list[dict]) -> dict:
    """Aggregate badge mirroring the web ticket: CNF / PARTIAL CNF / WL / RAC / CAN."""
    items = passengers or []
    kinds = [norm_kind(p.get("current_status") or p.get("booking_status")) if not p.get("kind") else str(p["kind"]).upper() for p in items]
    counts = {CNF: 0, RAC: 0, WL: 0, CAN: 0, UNKNOWN: 0}
    for k in kinds:
        counts[k] = counts.get(k, 0) + 1
    if counts.get(CAN):
        return {"kind": CAN, "label": "CANCELLED"}
    if items and counts.get(CNF) == len(items):
        return {"kind": CNF, "label": "CNF • CONFIRMED"}
    if counts.get(CNF):
        parts = " / ".join(
            f"{counts[k]} {k}" for k in (CNF, RAC, WL) if counts.get(k)
        )
        return {"kind": "MIXED", "label": f"PARTIAL CNF • {parts}"}
    if counts.get(WL):
        first = next((p for p, k in zip(items, kinds) if k == WL), {})
        return {"kind": WL, "label": f"{first.get('current_status') or 'WL'} • WAITLISTED"}
    if counts.get(RAC):
        first = next((p for p, k in zip(items, kinds) if k == RAC), {})
        return {"kind": RAC, "label": f"{first.get('current_status') or 'RAC'} • PARTIALLY CONFIRMED"}
    return {"kind": UNKNOWN, "label": "STATUS UNKNOWN"}


def chart_sub_text(data: dict) -> str:
    """Chart-preparation subtext: expected-by time (departure −4h IST) when known."""
    if data.get("chart_prepared"):
        return "Coach and berth are allotted as shown above."
    if data.get("chart_prepared") is not False:
        return ""
    dep_iso = _to_iso_date(data.get("source_date") or data.get("journey_date"))
    dep_clock = str(data.get("departure_time") or "")
    m = re.match(r"^(\d{1,2}):(\d{2})$", dep_clock)
    if not dep_iso or not m:
        return "Typically prepared 4 hours before departure."
    dep = date.fromisoformat(dep_iso)
    chart_dt = datetime(dep.year, dep.month, dep.day, int(m.group(1)), int(m.group(2))) - timedelta(hours=4)
    today_ist = datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
    hhmm = chart_dt.strftime("%H:%M")
    if chart_dt.date() == today_ist:
        return f"Expected by {hhmm} IST today."
    return f"Expected by {format_date_label(chart_dt.date().isoformat())} {hhmm} IST."


def _split_coach_berth(text: str) -> tuple[str | None, str | None]:
    cleaned = re.sub(r"\s+", " ", str(text or "")).strip()
    if not cleaned or cleaned in {"--", "-", "N/A", "NA"}:
        return None, None
    parts = [p.strip() for p in re.split(r"[/,|]+", cleaned) if p.strip()]
    if len(parts) >= 2:
        return parts[0], parts[1]
    tokens = cleaned.split()
    if len(tokens) >= 2:
        return tokens[0], " ".join(tokens[1:])
    return cleaned, None


class PNRLookup:
    BASE = _CT_HOST

    def __init__(self) -> None:
        self._session: requests.Session | None = None

    @property
    def session(self) -> requests.Session:
        if self._session is None:
            s = requests.Session()
            s.headers.update(_CT_HEADERS)
            self._session = s
        return self._session

    def _fetch_confirmtkt_payload(self, pnr: str) -> tuple[dict[str, Any] | None, str | None]:
        endpoints = [
            (
                "POST",
                f"{_CT_HOST}/api/v2/ctpro/mweb/{pnr}",
                {"querysource": "ct-mweb", "locale": "en", "getHighChanceText": "true", "livePnr": "true"},
                {"proPlanName": "CP7", "emailId": "", "tempToken": ""},
            ),
            (
                "GET",
                f"{_CT_HOST}/api/v1/pnr/{pnr}",
                {"locale": "en"},
                None,
            ),
        ]

        last_err = "ConfirmTkt PNR request failed."
        for method, url, params, body in endpoints:
            try:
                if method == "POST":
                    resp = self.session.post(url, params=params, json=body, timeout=20)
                else:
                    resp = self.session.get(url, params=params, timeout=20)

                if resp.status_code != 200:
                    last_err = f"ConfirmTkt returned HTTP {resp.status_code}"
                    continue

                payload = resp.json()
                if not isinstance(payload, dict):
                    last_err = "Unexpected ConfirmTkt PNR response format."
                    continue

                err_val = _ci_get(payload, "error", "errorMessage", "message")
                if isinstance(err_val, dict):
                    err_txt = _clean_str(_ci_get(err_val, "message", "error", "msg"))
                else:
                    err_txt = _clean_str(err_val)

                node = self._extract_pnr_node(payload)
                if node is None:
                    if err_txt:
                        last_err = err_txt
                    continue

                pax_raw = _ci_get(node, "passengerStatus", "PassengerStatus", "passengers")
                has_train = bool(_clean_str(_ci_get(node, "trainNumber", "TrainNo", "trainNo")))
                if not pax_raw and not has_train:
                    if err_txt:
                        last_err = err_txt
                    continue

                return payload, None
            except (requests.RequestException, ValueError) as exc:
                last_err = f"Request failed: {exc}"

        return None, last_err

    @staticmethod
    def _extract_pnr_node(payload: dict[str, Any]) -> dict[str, Any] | None:
        data_obj = _ci_get(payload, "data")
        if isinstance(data_obj, dict):
            inner = _ci_get(data_obj, "pnrResponse", "pnrData", "pnrStatus")
            if isinstance(inner, dict):
                return inner
            if _ci_get(data_obj, "passengerStatus", "PassengerStatus", "trainNumber", "TrainNo"):
                return data_obj

        direct = _ci_get(payload, "pnrResponse", "pnrData", "pnrStatus")
        if isinstance(direct, dict):
            return direct

        if _ci_get(payload, "passengerStatus", "PassengerStatus", "trainNumber", "TrainNo"):
            return payload

        return None

    def get_pnr_data(self, pnr: str) -> dict[str, Any]:
        pnr = str(pnr).strip()
        if not _PNR_RE.match(pnr):
            return {"pnr": pnr, "found": False, "error": "Invalid PNR: must be exactly 10 digits."}

        payload, err = self._fetch_confirmtkt_payload(pnr)
        if payload is None:
            return {"pnr": pnr, "found": False, "error": err or "PNR lookup failed."}

        node = self._extract_pnr_node(payload) or {}
        err_msg = _clean_str(_ci_get(node, "errorMessage", "error", "message"))
        if err_msg and _NOT_FOUND_RE.search(err_msg):
            return {
                "pnr": pnr,
                "found": False,
                "error": err_msg,
                "raw_json": payload,
            }

        parsed = self._parse_confirmtkt_node(node)
        self._enrich_route_times(parsed)
        if not parsed["passengers"] and not parsed["train_number"] and err_msg:
            return {
                "pnr": pnr,
                "found": False,
                "error": err_msg,
                "raw_json": payload,
            }

        parsed["pnr"] = pnr
        parsed["found"] = True
        parsed["source"] = "confirmtkt"
        parsed["raw_json"] = payload
        return parsed

    def _enrich_route_times(self, parsed: dict[str, Any]) -> None:
        """Fill missing dep/arr times and arrival date from the static timetable.

        Payload values always win; this mirrors the web ticket's fallback so
        CLI displays can show both-end times even when ConfirmTKT omits them.
        """
        if parsed.get("departure_time") and parsed.get("arrival_time") and parsed.get("arrival_date"):
            return
        try:
            from src.services.fare import get_fare_calculator

            train_data, _cat = get_fare_calculator().find_train(str(parsed.get("train_number") or ""))
            if not train_data:
                return
            route = train_data.get("route") or []

            def code_of(station_str: Any) -> str:
                txt = str(station_str or "")
                return txt.split("|")[0].strip().upper() if "|" in txt else txt.strip().upper()

            stops = {str(s.get("station_code") or "").upper(): s for s in route}
            src_stop = stops.get(code_of(parsed.get("source_station")))
            dst_stop = stops.get(code_of(parsed.get("destination_station")))
            if not src_stop or not dst_stop:
                return

            def clock_of(value: Any) -> str:
                m = re.search(r"\b(\d{1,2}):(\d{2})\b", str(value or ""))
                return f"{int(m.group(1)):02d}:{m.group(2)}" if m else ""

            if not parsed.get("departure_time"):
                parsed["departure_time"] = clock_of(src_stop.get("departure")) or None
            if not parsed.get("arrival_time"):
                parsed["arrival_time"] = clock_of(dst_stop.get("arrival") or dst_stop.get("departure")) or None
            dep_iso = _to_iso_date(parsed.get("source_date") or parsed.get("journey_date"))
            if not parsed.get("source_date") and dep_iso:
                parsed["source_date"] = dep_iso
            if not parsed.get("arrival_date") and dep_iso:
                def day_of(stop: dict, raw: Any) -> int | None:
                    m = re.search(r"Day\s*(\d+)", str(raw or ""), re.I)
                    if m:
                        return int(m.group(1))
                    day = stop.get("day")
                    return int(day) if str(day).isdigit() else None

                src_day = day_of(src_stop, src_stop.get("departure"))
                dst_day = day_of(dst_stop, dst_stop.get("arrival") or dst_stop.get("departure"))
                if src_day is not None and dst_day is not None:
                    parsed["arrival_date"] = (date.fromisoformat(dep_iso) + timedelta(days=dst_day - src_day)).isoformat()
        except Exception:
            return

    def _parse_confirmtkt_node(self, node: dict[str, Any]) -> dict[str, Any]:
        train_number = _clean_str(_ci_get(node, "trainNumber", "TrainNo", "trainNo", "train_number"))
        train_name = _clean_str(_ci_get(node, "trainName", "TrainName", "train_name"))
        journey_date = _clean_str(
            _ci_get(node, "doj", "journeyDate", "JourneyDate", "dateOfJourney", "boardingDate")
        )

        src_code = _ci_get(node, "fromStnCode", "SourceDoj", "sourceStationCode", "from")
        src_name = _ci_get(node, "fromStnName", "sourceStationName", "boardingStationName", "sourceName", "boardingPoint")
        dst_code = _ci_get(node, "toStnCode", "DestinationDoj", "destinationStationCode", "to")
        dst_name = _ci_get(node, "toStnName", "destinationStationName", "reservationUptoName")

        source_station = _fmt_station_pair(src_code, src_name) or _clean_str(_ci_get(node, "source_station"))
        destination_station = _fmt_station_pair(dst_code, dst_name) or _clean_str(_ci_get(node, "destination_station"))

        travel_class = _clean_str(_ci_get(node, "class", "Class", "travelClass", "journeyClass"))
        quota = _clean_str(_ci_get(node, "quota", "Quota"))

        chart_raw = _ci_get(node, "chartPrepared", "ChartPrepared", "isChartPrepared", "chart_prepared")
        chart_prepared: bool | None
        if isinstance(chart_raw, bool):
            chart_prepared = chart_raw
        elif chart_raw is not None:
            s_ch = str(chart_raw).strip().lower()
            if s_ch in {"true", "1", "yes", "prepared", "chart prepared"}:
                chart_prepared = True
            elif s_ch in {"false", "0", "no", "not prepared", "chart not prepared"}:
                chart_prepared = False
            else:
                chart_prepared = None
        else:
            chart_prepared = None

        raw_pax = _ci_get(node, "passengerStatus", "PassengerStatus", "passengers") or []
        passengers: list[dict[str, Any]] = []
        statuses: list[str] = []

        if isinstance(raw_pax, list):
            for idx, item in enumerate(raw_pax, 1):
                if not isinstance(item, dict):
                    continue
                num_raw = _ci_get(item, "passengerSerialNumber", "number", "paxNo", "srNo")
                try:
                    number = int(num_raw) if num_raw is not None else idx
                except (TypeError, ValueError):
                    number = idx

                booking_raw = _clean_str(
                    _ci_get(item, "bookingStatus", "BookingStatus", "bookingStatusNew", "booking_status")
                ) or ""
                current_raw = _clean_str(
                    _ci_get(item, "currentStatus", "CurrentStatus", "currentStatusNew", "status", "current_status")
                ) or booking_raw

                booking = norm_status(booking_raw) if booking_raw else None
                current = norm_status(current_raw) if current_raw else None
                kind = norm_kind(current_raw or booking_raw)

                coach = _clean_str(_ci_get(item, "coach", "Coach", "coachId", "currentCoachId", "bookingCoachId"))
                berth = _clean_str(_ci_get(item, "berth", "Berth", "berthNo", "seatNo", "currentBerthNo", "bookingBerthNo"))
                berth_type = _clean_str(_ci_get(item, "currentBerthCode", "bookingBerthCode", "berthCode", "berthType"))
                if not coach and not berth:
                    cb_raw = _clean_str(_ci_get(item, "coachBerth", "coachPosition"))
                    if cb_raw:
                        coach, berth = _split_coach_berth(cb_raw)

                # ConfirmTkt populates `berth` with the WL/RAC number when unconfirmed
                if kind == WL:
                    coach = None
                    berth = None
                elif kind == RAC:
                    berth = None

                pred_text = _clean_str(
                    _ci_get(item, "prediction", "predictionDisplayName", "confirmTktPrediction")
                )
                pred_pct_raw = _ci_get(item, "predictionPercentage", "confirmProbability", "chancePercentage")
                try:
                    pred_pct = (
                        int(float(str(pred_pct_raw).replace("%", "").strip()))
                        if pred_pct_raw is not None and str(pred_pct_raw).strip() != ""
                        else None
                    )
                except (TypeError, ValueError):
                    pred_pct = None

                confirm_status = _clean_str(_ci_get(item, "confirmTktStatus", "predictionStatus"))
                if kind not in (WL, RAC):
                    pred_text = None
                    pred_pct = None
                    confirm_status = None

                if booking:
                    statuses.append(booking)
                if current:
                    statuses.append(current)

                passengers.append({
                    "number": number,
                    "booking_status": booking,
                    "current_status": current,
                    "kind": kind,
                    "coach": coach,
                    "berth": berth,
                    "berth_type": berth_type,
                    "prediction": pred_text,
                    "prediction_percentage": pred_pct,
                    "confirm_status": confirm_status,
                    "raw": f"{booking_raw} -> {current_raw}".strip(" ->"),
                })

        return {
            "train_number": train_number,
            "train_name": train_name,
            "journey_date": journey_date,
            "source_date": _clean_str(_ci_get(node, "sourceDoj", "boardingDate", "doj", "journeyDate")),
            "arrival_date": _clean_str(_ci_get(node, "destinationDoj", "destDoj", "arrivalDate")),
            "departure_time": _clean_str(_ci_get(node, "departureTime", "depTime", "scheduledDeparture", "departure")),
            "arrival_time": _clean_str(_ci_get(node, "arrivalTime", "arrTime", "scheduledArrival", "arrival")),
            "platform": _clean_str(_ci_get(node, "expectedPlatformNo", "platform", "platformNo", "platformNumber")),
            "fare": _clean_str(_ci_get(node, "ticketFare", "bookingFare", "fare", "totalFare", "fareAmount")),
            "convenience_fee": _clean_str(_ci_get(node, "convenienceFee", "convenience_fee")),
            "source_station": source_station,
            "destination_station": destination_station,
            "travel_class": travel_class,
            "quota": quota,
            "chart_prepared": chart_prepared,
            "passengers": passengers,
            "statuses": statuses,
        }