from __future__ import annotations

import re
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

    def _parse_confirmtkt_node(self, node: dict[str, Any]) -> dict[str, Any]:
        train_number = _clean_str(_ci_get(node, "trainNumber", "TrainNo", "trainNo", "train_number"))
        train_name = _clean_str(_ci_get(node, "trainName", "TrainName", "train_name"))
        journey_date = _clean_str(
            _ci_get(node, "doj", "journeyDate", "JourneyDate", "dateOfJourney", "boardingDate")
        )

        src_code = _ci_get(node, "fromStnCode", "SourceDoj", "sourceStationCode", "from")
        src_name = _ci_get(node, "fromStnName", "sourceStationName", "boardingPoint")
        dst_code = _ci_get(node, "toStnCode", "DestinationDoj", "destinationStationCode", "to")
        dst_name = _ci_get(node, "toStnName", "destinationStationName")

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

                coach = _clean_str(_ci_get(item, "coach", "Coach", "coachId"))
                berth = _clean_str(_ci_get(item, "berth", "Berth", "berthNo", "seatNo"))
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
                    "prediction": pred_text,
                    "prediction_percentage": pred_pct,
                    "confirm_status": confirm_status,
                    "raw": f"{booking_raw} -> {current_raw}".strip(" ->"),
                })

        return {
            "train_number": train_number,
            "train_name": train_name,
            "journey_date": journey_date,
            "source_station": source_station,
            "destination_station": destination_station,
            "travel_class": travel_class,
            "quota": quota,
            "chart_prepared": chart_prepared,
            "passengers": passengers,
            "statuses": statuses,
        }