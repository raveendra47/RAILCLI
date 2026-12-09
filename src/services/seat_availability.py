import requests
import re
from typing import Any

_BASE_URL = "https://sa.railyatri.in/api/v3/seat/availability/{train}/{date}/{frm}/{to}/{cls}/{quota}.json"
_PARAMS = (
    "device_type_id=6&utm_source=dweb_sa&user_id=-2345434"
    "&authentication_token=&train_search=true"
    "&train_source={frm}&train_destination={to}"
)
_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "*/*",
    "Origin": "https://www.railyatri.in",
    "Referer": "https://www.railyatri.in/",
}

QUOTA_LABELS = {
    "GN": "General",
    "LD": "Ladies",
    "SS": "Senior Citizen",
    "PH": "Physically Handicapped",
    "DP": "Duty Pass",
    "TQ": "Tatkal",
}

STATUS_SHORT = {
    "NOT AVAILABLE": "REGRET",
    "TRAIN CANCELLED": "CANCELLED",
    "CURR_AVBL": "CURR AVBL",
}


def _shortform(raw_status):
    if not raw_status:
        return "\u2014"
    raw = raw_status.strip()
    if raw in STATUS_SHORT:
        return STATUS_SHORT[raw]
    m = re.match(r"AVAILABLE[-\s]*(\d+)", raw, re.IGNORECASE)
    if m:
        return "AVBL " + m.group(1)
    m = re.match(r"RAC\s*/?\s*(\d+)", raw, re.IGNORECASE)
    if m:
        return "RAC " + m.group(1)
    m = re.match(r"(?:GNWL|CKWL|PQWL|RLWL|RLGN|GNRS|RSWL|PANEL)\s*/?\s*(\d+)\s*/\s*WL\s*/?\s*(\d+)", raw, re.IGNORECASE)
    if m:
        return "WL " + m.group(2)
    m = re.match(r"WL\s*/?\s*(\d+)", raw, re.IGNORECASE)
    if m:
        return "WL " + m.group(1)
    m = re.match(r"(GNWL|CKWL|PQWL|RLWL|RLGN|GNRS|RSWL|PANEL)\s*/?\s*(\d+)", raw, re.IGNORECASE)
    if m:
        return "WL " + m.group(2)
    return raw[:10]


class SeatAvailability:
    def __init__(self) -> None:
        self._session = None

    @property
    def session(self) -> requests.Session:
        if self._session is None:
            self._session = requests.Session()
            self._session.headers.update(_HEADERS)
        return self._session

    def _query(self, train_no, date_str, from_stn, to_stn, cls_code, quota):
        url = _BASE_URL.format(
            train=train_no, date=date_str,
            frm=from_stn, to=to_stn,
            cls=cls_code, quota=quota
        )
        params_str = _PARAMS.format(frm=from_stn, to=to_stn)
        full_url = url + "?" + params_str
        try:
            r = self.session.get(full_url, timeout=15)
        except requests.RequestException as exc:
            return {"error": f"Request failed: {exc}"}
        if r.status_code != 200:
            return {"error": "HTTP {}".format(r.status_code)}
        try:
            payload = r.json()
        except ValueError:
            return {"error": "Invalid JSON response"}
        return payload if isinstance(payload, dict) else {"error": "Unexpected response format"}

    def get_availability(self, train_no: str, date_str: str, from_stn: str, to_stn: str, cls_code: str, quota: str = "GN") -> dict:
        data = self._query(train_no, date_str, from_stn, to_stn, cls_code, quota)
        if not isinstance(data, dict):
            return {"error": "Invalid response", "class": cls_code, "quota": quota}
        err = data.get("error")
        if err:
            return {"error": err, "class": cls_code, "quota": quota}
        avail_raw: Any = data.get("seat_availibility") or []
        if not isinstance(avail_raw, list):
            avail_raw = []

        dates = []
        for entry in avail_raw:
            if not isinstance(entry, dict):
                continue

            raw_status = entry.get("availablity_status", "") or ""
            if not isinstance(raw_status, str):
                raw_status = str(raw_status)

            date_fmt: Any = entry.get("date_format") or {}
            if not isinstance(date_fmt, dict):
                date_fmt = {}

            dates.append({
                "date": entry.get("Date (DD-MM-YYYY)", ""),
                "date_label": date_fmt.get("change_date", ""),
                "status": _shortform(raw_status),
                "raw_status": raw_status,
                "seat_count": entry.get("seat_avl"),
                "cp_percentage": entry.get("cp_percentage"),
                "cp_perc": entry.get("cp_perc"),
                "cp_prob": entry.get("cp_prob"),
                "ticket_fare": entry.get("ticket_fare", 0),
                "catering_charge": entry.get("catering_charge", 0),
                "total_fare": entry.get("total_fare", 0),
            })
        return {
            "train_number": train_no,
            "train_name": data.get("train_name", ""),
            "from_stn_name": data.get("from_stn_name", ""),
            "to_stn_name": data.get("to_stn_name", ""),
            "class": cls_code,
            "quota": quota,
            "run_days": data.get("run_days", {}),
            "dates": dates,
        }

    def get_multi_quota(self, train_no: str, date_str: str, from_stn: str, to_stn: str, cls_code: str, quotas: list[str] | None = None) -> list[dict]:
        if quotas is None:
            quotas = ["GN", "TQ"]
        results = []
        for q in quotas:
            r = self.get_availability(train_no, date_str, from_stn, to_stn, cls_code, q)
            results.append(r)
        return results

    def get_all_classes(self, train_no: str, date_str: str, from_stn: str, to_stn: str, classes: list[str], quotas: list[str] | None = None) -> dict[str, list[dict]]:
        if quotas is None:
            quotas = ["GN", "TQ"]
        all_results = {}
        for cls_code in classes:
            cls_results = self.get_multi_quota(train_no, date_str, from_stn, to_stn, cls_code, quotas)
            all_results[cls_code] = cls_results
        return all_results
