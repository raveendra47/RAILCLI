"""Coach composition via RailRadar's keyless coaches backend.

Port of railtools-web/coach-position.js normalization: structured rake plus
per-station formations (flips after reversal stations), so the formation as
marshalled from a given station onward is returned when available.
"""

import re

import requests

RAILRADAR_BASE = "https://railradar.in/app/v1/trains"

KIND_LABELS = {
    "ac1": "1st AC", "ac2": "2nd AC", "ac3": "3rd AC", "chair": "Chair Car",
    "sleeper": "Sleeper", "general": "General", "pantry": "Pantry", "luggage": "Luggage",
}
CATEGORY_KIND = {
    "loco": "loco", "slrd": "luggage", "eog": "luggage", "lpr": "luggage", "vp": "luggage", "vph": "luggage",
    "gen": "general", "gs": "general", "ug": "general",
    "1a": "ac1", "2a": "ac2", "3a": "ac3", "3e": "ac3",
    "sl": "sleeper", "pc": "pantry", "cc": "chair", "ec": "chair", "fc": "chair", "2s": "chair", "ea": "chair", "ev": "chair",
}


def kind_for(coach: dict) -> str:
    category = str(coach.get("category") or "").strip().lower()
    if category in CATEGORY_KIND:
        return CATEGORY_KIND[category]
    c = str(coach.get("code") or "").upper()
    t = str(coach.get("className") or coach.get("type") or "").lower()
    if c == "ENG" or re.search(r"loco|engine", t):
        return "loco"
    if re.match(r"^(H|HA)", c) or re.search(r"1st|first ac", t):
        return "ac1"
    if re.match(r"^A", c) or re.search(r"2nd|second ac", t):
        return "ac2"
    if re.match(r"^[BM]", c) or re.search(r"3rd|third ac|economy", t):
        return "ac3"
    if re.match(r"^[CE]", c) or re.search(r"chair|executive", t):
        return "chair"
    if re.match(r"^S\d", c) or "sleeper" in t:
        return "sleeper"
    if re.match(r"^(PC|PANTRY)", c) or "pantry" in t:
        return "pantry"
    if re.search(r"LPR|EOG|SLR|VP|GUARD|BRAKE", c) or re.search(r"luggage|generator|guard|brake", t):
        return "luggage"
    return "general"


def detect_rake_profile(meta: dict, has_front_loco: bool = False, has_rear_loco: bool = False) -> str:
    text = " ".join(str(meta.get(k) or "") for k in
                    ("trainName", "train_name", "trainType", "train_type", "category", "rakeType"))
    norm_type = re.sub(r"[\s-]+", "_", str(meta.get("trainType") or meta.get("train_type") or meta.get("category") or "").strip().upper())
    if re.search(r"\b(?:vande[\s_-]*bharat|namo[\s_-]*bharat|vande[\s_-]*metro|vb\s+exp)\b", text, re.I) \
            or norm_type in ("VB", "VANDE_BHARAT", "NAMO_BHARAT", "VANDE_METRO"):
        return "vande-bharat"
    if re.search(r"\bamrit[h]?[\s_-]*bhar(?:at|a|t)\b", text, re.I) \
            or norm_type in ("AB", "AMRIT_BHARAT") or (has_front_loco and has_rear_loco):
        return "push-pull"
    return "standard"


def select_formation(data: dict, station_code: str = "") -> list:
    code = str(station_code or "").strip().upper()
    stops = (data.get("stationVariations") or {}).get("stops") or {}
    if code and (stops.get(code) or {}).get("coaches"):
        return stops[code]["coaches"]
    legs = data.get("legs") or []
    if legs and (legs[0] or {}).get("coaches"):
        return legs[0]["coaches"]
    if data.get("rake"):
        return data["rake"]
    if data.get("coachPosition"):
        return [{"code": c} for c in str(data["coachPosition"]).split("-") if c]
    return []


def normalize_railradar(payload, number, station_code: str = "", meta: dict | None = None) -> dict:
    meta = meta or {}
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    formation = select_formation(data, station_code)
    coaches = []
    has_front_loco = has_rear_loco = False
    for entry in formation:
        code = str(entry.get("code") or "").strip().upper()
        if not code:
            continue
        kind = kind_for(entry)
        if kind == "loco" or code == "ENG":
            if not coaches:
                has_front_loco = True
            else:
                has_rear_loco = True
            continue
        label = str(entry.get("className") or KIND_LABELS.get(kind) or "")
        berths = entry.get("totalBerths") or 0
        chip = ("Generator" if re.match(r"^(LPR|EOG|VP|VPH)", code) else "Luggage") if kind == "luggage" \
            else (KIND_LABELS.get(kind) or label)
        coaches.append({
            "code": code,
            "label": label or KIND_LABELS.get(kind, ""),
            "chip": chip,
            "kind": kind,
            "class_type": str(entry.get("classType") or "").strip().upper(),
            "position": len(coaches) + 1,
            "detail": f"{berths} berths" if berths else "",
        })
    if not coaches:
        raise ValueError("Coach sequence was not present in the RailRadar response.")

    train_name = str(data.get("trainName") or meta.get("trainName") or meta.get("train_name") or "")
    train_type = str(data.get("trainType") or data.get("type") or data.get("category")
                     or meta.get("trainType") or meta.get("train_type") or "")
    rake_profile = detect_rake_profile(
        {"trainName": train_name, "trainType": train_type, "rakeType": data.get("rakeType")},
        has_front_loco, has_rear_loco)
    aero_ends = rake_profile == "vande-bharat" and len(coaches) >= 2
    front_loco = False if aero_ends else (True if rake_profile == "push-pull" else has_front_loco)
    rear_loco = False if aero_ends else (True if rake_profile == "push-pull" else has_rear_loco)
    classes = sorted({c["class_type"] for c in coaches
                      if c["class_type"] and c["class_type"] not in ("LOCO", "EOG", "SLRD", "VP")})
    code_upper = str(station_code or "").strip().upper()
    stops = (data.get("stationVariations") or {}).get("stops") or {}
    platform = (stops.get(code_upper) or {}).get("platform") if code_upper else None
    return {
        "train_number": str(data.get("trainNumber") or number or ""),
        "train_name": train_name,
        "train_type": train_type,
        "rake_profile": rake_profile,
        "coaches": coaches,
        "coach_count": len(coaches),
        "classes": classes,
        "front_loco": front_loco,
        "rear_loco": rear_loco,
        "aero_ends": aero_ends,
        "locomotive": {"model": "", "number": "", "push_pull": bool(front_loco and rear_loco)}
        if (front_loco or rear_loco) else None,
        "platform": str(platform) if platform is not None else None,
        "formation_station": code_upper,
        "source": "RailRadar",
        "source_url": f"https://railradar.in/train-status/{data.get('trainNumber') or number}#screen=coach",
    }


class CoachPosition:
    def _fetch_payload(self, number: str) -> dict:
        try:
            res = requests.get(
                f"{RAILRADAR_BASE}/{number}/coaches",
                headers={"Accept": "application/json",
                         "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36"},
                timeout=30,
            )
        except requests.RequestException:
            raise RuntimeError("Could not reach the RailRadar coach service. Check your internet and try again.")
        if res.status_code == 404:
            raise RuntimeError(f"RailRadar has no coach composition for train {number}.")
        if not res.ok:
            raise RuntimeError(f"Coach service returned HTTP {res.status_code}.")
        try:
            payload = res.json()
        except ValueError:
            raise RuntimeError(f"Coach service returned HTTP {res.status_code}.")
        if payload.get("success") is False:
            msg = ((payload.get("error") or {}).get("message")) or "Coach composition unavailable from RailRadar."
            raise RuntimeError(str(msg))
        return payload

    def get_coach_position(self, train_number, station_code: str = "") -> dict:
        number = re.sub(r"\D", "", str(train_number or ""))
        if not re.fullmatch(r"\d{5}", number):
            return {"error": "Enter a valid 5-digit train number.", "train_number": str(train_number or "")}
        try:
            payload = self._fetch_payload(number)
            return normalize_railradar(payload, number, station_code)
        except (RuntimeError, ValueError) as exc:
            return {"error": str(exc), "train_number": number}
