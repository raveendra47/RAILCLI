from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
import re
import threading
import time
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import requests

try:
    _IST = ZoneInfo("Asia/Kolkata")
except ZoneInfoNotFoundError:
    _IST = timezone(timedelta(hours=5, minutes=30))


def _ist_today() -> date:
    return datetime.now(_IST).date()


_SEARCH_URL = "https://cttrainsapi.confirmtkt.com/api/v1/trains/search"
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://www.confirmtkt.com",
    "Referer": "https://www.confirmtkt.com/",
}

QUOTA_LABELS = {
    "GN": "General",
    "LD": "Ladies",
    "SS": "Lower Berth / Sr. Citizen",
    "PH": "Physically Handicapped",
    "DP": "Duty Pass",
    "TQ": "Tatkal",
}

STATUS_SHORT = {
    "NOT AVAILABLE": "REGRET",
    "TRAIN CANCELLED": "CANCELLED",
    "TRAIN DEPARTED": "DEPARTED",
    "CURR_AVBL": "CURR AVBL",
    "CHART PREPARED": "CHARTED",
}

_WL_PREFIX = r"(?:GNWL|CKWL|PQWL|RLWL|RLGN|GNRS|RSWL|RQWL|TQWL|DPWL|PANEL)"
_DATE_FORMATS = ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d", "%d-%b-%Y")


def _parse_date(val: str | date | datetime | None) -> date | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    text = str(val).strip()
    if not text:
        return None
    if "T" in text:
        text = text.split("T", 1)[0]
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _parse_int(val: Any, default: int = 0) -> int:
    if val is None or val == "":
        return default
    try:
        return int(float(str(val).replace(",", "").strip()))
    except (TypeError, ValueError):
        return default


def _format_duration(raw: Any) -> str:
    if raw is None or raw == "":
        return ""
    if isinstance(raw, (int, float)):
        mins = int(raw)
        if mins <= 0:
            return ""
        h, m = divmod(mins, 60)
        return f"{h}h {m:02d}m" if h else f"{m}m"
    text = str(raw).strip()
    if text.isdigit():
        return _format_duration(int(text))
    m = re.match(r"^(\d{1,2}):(\d{2})$", text)
    if m:
        h, mi = int(m.group(1)), int(m.group(2))
        return f"{h}h {mi:02d}m" if h else f"{mi}m"
    return text


def _shortform(raw_status: Any) -> str:
    if not raw_status:
        return "\u2014"
    raw = re.sub(r"\s+", " ", str(raw_status)).strip()
    upper = raw.upper()
    if upper in STATUS_SHORT:
        return STATUS_SHORT[upper]
    if "REGRET" in upper or "NOT AVAILABLE" in upper:
        return "REGRET"
    if "CANCEL" in upper:
        return "CANCELLED"
    if "DEPART" in upper:
        return "DEPARTED"
    if "CHART" in upper:
        return "CHARTED"
    if "NOT RUN" in upper:
        return "\u2014"

    m = re.search(r"CURR(?:ENT)?[_\s-]*AVB?L[-\s]*(\d+)", upper)
    if m:
        return f"CURR {int(m.group(1))}"
    if "CURR" in upper and "AV" in upper:
        return "CURR AVBL"

    m = re.match(r"(?:AVAILABLE|AVBL|AVL)[-\s]*(\d+)", upper)
    if m:
        return f"AVBL {int(m.group(1))}"

    m = re.match(r"RAC\s*/?\s*\d+\s*/\s*RAC\s*/?\s*(\d+)", upper)
    if m:
        return f"RAC {int(m.group(1))}"
    m = re.match(r"RAC\s*/?\s*(\d+)", upper)
    if m:
        return f"RAC {int(m.group(1))}"

    m = re.match(rf"{_WL_PREFIX}\s*/?\s*\d+\s*/\s*WL\s*/?\s*(\d+)", upper)
    if m:
        return f"WL {int(m.group(1))}"
    m = re.match(r"WL\s*/?\s*(\d+)", upper)
    if m:
        return f"WL {int(m.group(1))}"
    m = re.match(rf"{_WL_PREFIX}\s*/?\s*(\d+)", upper)
    if m:
        return f"WL {int(m.group(1))}"

    return raw[:10]


def _normalize_cache_pool(raw_pool: Any) -> dict[str, dict]:
    out: dict[str, dict] = {}
    if isinstance(raw_pool, dict):
        for cls_k, entry in raw_pool.items():
            if isinstance(entry, dict):
                out[str(cls_k).strip().upper()] = entry
    elif isinstance(raw_pool, list):
        for entry in raw_pool:
            if not isinstance(entry, dict):
                continue
            cls_k = str(entry.get("travelClass") or entry.get("class") or "").strip().upper()
            if cls_k:
                out[cls_k] = entry
    return out


def _extract_class_cache(train_raw: dict, quota: str) -> dict[str, dict]:
    """Return {cls_code: entry} matching the requested quota from ConfirmTkt train payload."""
    q = quota.upper()
    gn_pool = _normalize_cache_pool(train_raw.get("availabilityCache"))
    tq_pool = _normalize_cache_pool(train_raw.get("availabilityCacheTatkal"))
    q_pool = _normalize_cache_pool(train_raw.get("availabilityCacheForQuota"))

    if q == "TQ":
        pools = (tq_pool, q_pool, gn_pool)
    elif q == "GN":
        pools = (gn_pool, q_pool)
    else:
        pools = (q_pool, gn_pool)

    merged: dict[str, dict] = {}
    for pool in pools:
        for cls_c, entry in pool.items():
            if cls_c in merged:
                continue
            entry_q = str(entry.get("quota") or "").strip().upper()
            if q == "TQ" and pool is tq_pool and entry_q in ("", "TQ", "TATKAL", "CK"):
                pass
            elif entry_q and entry_q != q:
                continue
            merged[cls_c] = entry
    return merged


def _parse_avail_entry(entry: dict, target_dt: date) -> dict:
    raw_status = str(entry.get("availability") or entry.get("availabilityDisplayName") or "").strip()
    display_status = str(entry.get("availabilityDisplayName") or raw_status).strip()
    short = _shortform(display_status or raw_status)
    fare = _parse_int(entry.get("fare"), 0)
    pred_pct = entry.get("predictionPercentage")
    pred_disp = entry.get("predictionDisplayName") or entry.get("prediction") or ""
    seat_count = None
    m = re.search(r"(\d+)", short)
    if short.startswith(("AVBL", "CURR")) and m:
        seat_count = int(m.group(1))

    return {
        "date": f"{target_dt.day}-{target_dt.month}-{target_dt.year}",
        "date_label": target_dt.strftime("%d %b"),
        "status": short,
        "raw_status": raw_status or display_status,
        "seat_count": seat_count,
        "cp_percentage": pred_pct,
        "cp_perc": f"{pred_pct}%" if pred_pct is not None else "",
        "cp_prob": str(pred_disp),
        "confirm_status": str(entry.get("confirmTktStatus") or ""),
        "cache_time": str(entry.get("cacheTime") or ""),
        "ticket_fare": fare,
        "catering_charge": 0,
        "total_fare": fare,
    }


def _running_days_dict(raw_days: Any) -> dict[str, bool]:
    days = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")
    s = str(raw_days or "").strip()
    if len(s) == 7:
        return {d: s[i] == "1" for i, d in enumerate(days)}
    return {}


def _normalize_train_item(train_raw: dict, target_dt: date, quota: str) -> dict:
    tnum = str(train_raw.get("trainNumber") or "").strip()
    tname = str(train_raw.get("trainName") or "").strip()
    classes = [
        str(c).strip().upper()
        for c in (train_raw.get("avlClasses") or [])
        if str(c).strip()
    ]
    allowed_quotas = [
        str(q).strip().upper()
        for q in (train_raw.get("allowedQuotas") or [])
        if str(q).strip()
    ]
    cls_entries = _extract_class_cache(train_raw, quota)
    if not classes and cls_entries:
        classes = list(cls_entries.keys())

    avail_by_class: dict[str, dict] = {}
    ist_today = _ist_today()
    for cls_c in classes:
        entry = cls_entries.get(cls_c)
        if entry is not None:
            avail_by_class[cls_c] = _parse_avail_entry(entry, target_dt)
        elif quota.upper() == "TQ" and (target_dt - ist_today).days > 1:
            avail_by_class[cls_c] = {
                "date": f"{target_dt.day}-{target_dt.month}-{target_dt.year}",
                "date_label": target_dt.strftime("%d %b"),
                "status": "ARP",
                "raw_status": "OUTSIDE TATKAL ARP",
                "seat_count": None,
                "cp_percentage": None,
                "cp_perc": "",
                "cp_prob": "",
                "confirm_status": "",
                "cache_time": "",
                "ticket_fare": 0,
                "catering_charge": 0,
                "total_fare": 0,
            }
        elif allowed_quotas and quota.upper() not in allowed_quotas:
            avail_by_class[cls_c] = {
                "date": f"{target_dt.day}-{target_dt.month}-{target_dt.year}",
                "date_label": target_dt.strftime("%d %b"),
                "status": "\u2014",
                "raw_status": "QUOTA NOT OFFERED",
                "seat_count": None,
                "cp_percentage": None,
                "cp_perc": "",
                "cp_prob": "",
                "confirm_status": "",
                "cache_time": "",
                "ticket_fare": 0,
                "catering_charge": 0,
                "total_fare": 0,
            }
        else:
            avail_by_class[cls_c] = {
                "date": f"{target_dt.day}-{target_dt.month}-{target_dt.year}",
                "date_label": target_dt.strftime("%d %b"),
                "status": "\u2014",
                "raw_status": "",
                "seat_count": None,
                "cp_percentage": None,
                "cp_perc": "",
                "cp_prob": "",
                "confirm_status": "",
                "cache_time": "",
                "ticket_fare": 0,
                "catering_charge": 0,
                "total_fare": 0,
            }

    dep = str(train_raw.get("departureTime") or "-")
    arr = str(train_raw.get("arrivalTime") or "-")
    from_code = str(train_raw.get("fromStnCode") or "").strip().upper()
    to_code = str(train_raw.get("toStnCode") or "").strip().upper()

    return {
        "train_number": tnum,
        "train_name": tname,
        "category": "",
        "classes": classes,
        "allowed_quotas": allowed_quotas,
        "origin": str(train_raw.get("trainOriginStationCode") or "").strip().upper(),
        "destination": str(train_raw.get("trainDestinationStationCode") or "").strip().upper(),
        "from_station": from_code,
        "to_station": to_code,
        "from_stn_name": str(train_raw.get("fromStnName") or "").strip(),
        "to_stn_name": str(train_raw.get("toStnName") or "").strip(),
        "from_arrival": "-",
        "from_departure": dep,
        "to_arrival": arr,
        "to_departure": "-",
        "distance_km": _parse_int(train_raw.get("distance"), 0),
        "duration": _format_duration(train_raw.get("duration")),
        "running_days": str(train_raw.get("runningDays") or ""),
        "run_days": _running_days_dict(train_raw.get("runningDays")),
        "has_pantry": bool(train_raw.get("hasPantry")),
        "train_rating": train_raw.get("trainRating"),
        "has_departed": bool(train_raw.get("hasDeparted")),
        "availability": avail_by_class,
    }


class SeatAvailability:
    def __init__(self, cache_ttl: float = 120.0) -> None:
        self._local = threading.local()
        self._cache_ttl = cache_ttl
        self._cache_lock = threading.Lock()
        self._cache: dict[tuple[str, str, str, str], tuple[float, dict]] = {}
        self._inflight: dict[tuple[str, str, str, str], tuple[threading.Event, list[dict]]] = {}

    @property
    def session(self) -> requests.Session:
        sess = getattr(self._local, "session", None)
        if sess is None:
            sess = requests.Session()
            sess.headers.update(_HEADERS)
            self._local.session = sess
        return sess

    def clear_cache(self, from_stn: str | None = None, to_stn: str | None = None) -> None:
        frm = from_stn.strip().upper() if from_stn else None
        to = to_stn.strip().upper() if to_stn else None
        with self._cache_lock:
            if frm is None and to is None:
                self._cache.clear()
                return
            for key in list(self._cache.keys()):
                if (frm is None or key[0] == frm) and (to is None or key[1] == to):
                    self._cache.pop(key, None)

    def _fetch_search_route(self, frm: str, to: str, target_dt: date, quota: str) -> dict:
        params = {
            "sourceStationCode": frm,
            "destinationStationCode": to,
            "dateOfJourney": target_dt.strftime("%d-%m-%Y"),
            "addAvailabilityCache": "true",
            "excludeMultiTicketAlternates": "true",
            "excludeBoostAlternates": "true",
            "sortBy": "DEFAULT",
            "enableNearby": "false",
            "quota": quota,
        }

        last_err = ""
        payload: dict | None = None
        for attempt in range(2):
            try:
                r = self.session.get(_SEARCH_URL, params=params, timeout=20)
                if r.status_code == 200:
                    parsed = r.json()
                    if isinstance(parsed, dict):
                        payload = parsed
                        break
                    last_err = "Unexpected ConfirmTkt JSON format"
                else:
                    last_err = f"ConfirmTkt HTTP {r.status_code}"
                    if r.status_code not in (429, 500, 502, 503, 504):
                        break
            except (requests.RequestException, ValueError) as exc:
                last_err = f"Request failed: {exc}"
            if attempt == 0:
                time.sleep(0.8)

        if payload is None:
            return {"error": last_err or "ConfirmTkt request failed", "trains": [], "by_train": {}}

        data_node = payload.get("data") if isinstance(payload.get("data"), dict) else payload
        if not isinstance(data_node, dict):
            return {"error": "Invalid ConfirmTkt response", "trains": [], "by_train": {}}

        raw_list = data_node.get("trainList")
        if not isinstance(raw_list, list):
            err_msg = str(
                data_node.get("errorMessage")
                or payload.get("errorMessage")
                or payload.get("message")
                or ""
            ).strip()
            if err_msg:
                return {"error": err_msg, "trains": [], "by_train": {}}
            raw_list = []

        trains: list[dict] = []
        by_train: dict[str, dict] = {}
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            norm = _normalize_train_item(item, target_dt, quota)
            if not norm["train_number"]:
                continue
            trains.append(norm)
            by_train[norm["train_number"]] = norm

        return {
            "error": None,
            "date": f"{target_dt.day}-{target_dt.month}-{target_dt.year}",
            "date_api": target_dt.strftime("%d-%m-%Y"),
            "quota": quota,
            "trains": trains,
            "by_train": by_train,
            "error_message": str(data_node.get("errorMessage") or "").strip(),
        }

    def search_route(
        self,
        from_stn: str,
        to_stn: str,
        date_str: str | date,
        quota: str = "GN",
        force_refresh: bool = False,
    ) -> dict:
        frm = str(from_stn).strip().upper()
        to = str(to_stn).strip().upper()
        q = str(quota or "GN").strip().upper()
        dt = _parse_date(date_str)
        if dt is None:
            return {"error": f"Invalid date: {date_str}", "trains": [], "by_train": {}}

        key = (frm, to, dt.strftime("%d-%m-%Y"), q)

        with self._cache_lock:
            if not force_refresh:
                cached = self._cache.get(key)
                if cached and (time.monotonic() - cached[0]) < self._cache_ttl:
                    return cached[1]
            inflight = self._inflight.get(key)
            if inflight is None:
                ev = threading.Event()
                box: list[dict] = []
                self._inflight[key] = (ev, box)
                is_leader = True
            else:
                ev, box = inflight
                is_leader = False

        if not is_leader:
            ev.wait(timeout=30.0)
            if box:
                return box[0]
            return {"error": "Timed out waiting for ConfirmTkt response", "trains": [], "by_train": {}}

        result: dict = {"error": "Unknown error", "trains": [], "by_train": {}}
        try:
            result = self._fetch_search_route(frm, to, dt, q)
            if not result.get("error"):
                with self._cache_lock:
                    self._cache[key] = (time.monotonic(), result)
            return result
        finally:
            box.append(result)
            with self._cache_lock:
                self._inflight.pop(key, None)
            ev.set()

    def get_availability(
        self,
        train_no: str,
        date_str: str,
        from_stn: str,
        to_stn: str,
        cls_code: str,
        quota: str = "GN",
        days: int = 6,
    ) -> dict:
        tnum = str(train_no).strip()
        cls_u = str(cls_code).strip().upper()
        q = str(quota or "GN").strip().upper()
        start_dt = _parse_date(date_str)
        if start_dt is None:
            return {"error": f"Invalid date: {date_str}", "class": cls_u, "quota": q}

        day_list = [start_dt + timedelta(days=i) for i in range(max(1, days))]
        day_results: dict[date, dict] = {}

        if len(day_list) == 1:
            day_results[day_list[0]] = self.search_route(from_stn, to_stn, day_list[0], q)
        else:
            with ThreadPoolExecutor(max_workers=min(6, len(day_list))) as pool:
                futs = {
                    pool.submit(self.search_route, from_stn, to_stn, d, q): d
                    for d in day_list
                }
                for fut in as_completed(futs):
                    d = futs[fut]
                    try:
                        day_results[d] = fut.result()
                    except Exception as exc:
                        day_results[d] = {"error": str(exc), "trains": [], "by_train": {}}

        first_err = None
        any_ok = False
        train_meta: dict | None = None
        dates: list[dict] = []

        for d in day_list:
            res = day_results.get(d) or {}
            if res.get("error"):
                if first_err is None:
                    first_err = res["error"]
                dates.append({
                    "date": f"{d.day}-{d.month}-{d.year}",
                    "date_label": d.strftime("%d %b"),
                    "status": "ERR",
                    "raw_status": str(res["error"]),
                    "seat_count": None,
                    "cp_percentage": None,
                    "cp_perc": "",
                    "cp_prob": "",
                    "ticket_fare": 0,
                    "catering_charge": 0,
                    "total_fare": 0,
                })
                continue

            any_ok = True
            t_obj = (res.get("by_train") or {}).get(tnum)
            if t_obj is not None:
                if train_meta is None:
                    train_meta = t_obj
                entry = (t_obj.get("availability") or {}).get(cls_u)
                if entry is not None:
                    dates.append(dict(entry))
                else:
                    dates.append({
                        "date": f"{d.day}-{d.month}-{d.year}",
                        "date_label": d.strftime("%d %b"),
                        "status": "\u2014",
                        "raw_status": "CLASS NOT OFFERED",
                        "seat_count": None,
                        "cp_percentage": None,
                        "cp_perc": "",
                        "cp_prob": "",
                        "ticket_fare": 0,
                        "catering_charge": 0,
                        "total_fare": 0,
                    })
            else:
                dates.append({
                    "date": f"{d.day}-{d.month}-{d.year}",
                    "date_label": d.strftime("%d %b"),
                    "status": "\u2014",
                    "raw_status": "TRAIN NOT RUNNING",
                    "seat_count": None,
                    "cp_percentage": None,
                    "cp_perc": "",
                    "cp_prob": "",
                    "ticket_fare": 0,
                    "catering_charge": 0,
                    "total_fare": 0,
                })

        if not any_ok and first_err:
            return {"error": first_err, "class": cls_u, "quota": q}

        return {
            "train_number": tnum,
            "train_name": (train_meta or {}).get("train_name", ""),
            "from_stn_name": (train_meta or {}).get("from_stn_name", ""),
            "to_stn_name": (train_meta or {}).get("to_stn_name", ""),
            "class": cls_u,
            "quota": q,
            "run_days": (train_meta or {}).get("run_days", {}),
            "dates": dates,
        }

    def get_multi_quota(
        self,
        train_no: str,
        date_str: str,
        from_stn: str,
        to_stn: str,
        cls_code: str,
        quotas: list[str] | None = None,
    ) -> list[dict]:
        if quotas is None:
            quotas = ["GN", "TQ"]
        return [
            self.get_availability(train_no, date_str, from_stn, to_stn, cls_code, q)
            for q in quotas
        ]

    def get_all_classes(
        self,
        train_no: str,
        date_str: str,
        from_stn: str,
        to_stn: str,
        classes: list[str],
        quotas: list[str] | None = None,
    ) -> dict[str, list[dict]]:
        if quotas is None:
            quotas = ["GN", "TQ"]
        return {
            cls_code: self.get_multi_quota(train_no, date_str, from_stn, to_stn, cls_code, quotas)
            for cls_code in classes
        }