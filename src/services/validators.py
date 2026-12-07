from datetime import datetime
import re

from src.constants import CLS_ATTR

VALID_CLASSES = set(CLS_ATTR)
VALID_QUOTAS = {"GN", "TATKAL", "PREMIUM_TATKAL", "PT"}
# RailYatri seat-availability codes. TATKAL is the fare-calculator alias for TQ.
SEAT_QUOTA_ALIASES = {
    "GN": "GN",
    "TQ": "TQ",
    "TATKAL": "TQ",
    "LD": "LD",
    "SS": "SS",
    "PH": "PH",
    "DP": "DP",
}
VALID_PAYMENT_METHODS = {
    "upi", "upi_cc", "upi_cl", "debit", "credit", "rupay",
    "net_banking", "wallet", "autopay", "international", "irctc_ewallet",
}
VALID_STATUSES = {"confirmed", "rac", "waitlisted"}
VALID_GATEWAYS = {
    "irctc_ipay", "plural", "payu", "phonepe", "paytm",
    "razorpay", "hdfc", "kotak", "ntt_data", "amex",
    "amazon_pay", "mobikwik", "irctc_ewallet",
}
VALID_CATEGORIES = {
    "Vande Bharat", "Amrit Bharat", "Namo Bharat RRTS",
    "Rajdhani", "Duronto", "Shatabdi", "Jan Shatabdi",
    "Humsafar", "Garib Rath", "Suvidha", "Superfast",
    "Express/Mail", "Passenger/Local", "Others/Special",
}


def validate_train(tnum: str):
    tnum = tnum.strip()
    if not tnum:
        return False, "Train number is required."
    if not tnum.isdigit():
        return False, f"Invalid train number '{tnum}': must be numeric."
    if len(tnum) != 5:
        return False, f"Invalid train number '{tnum}': must be exactly 5 digits."
    return True, tnum


def validate_pnr(pnr: str):
    pnr = pnr.strip()
    if not pnr:
        return False, "PNR number is required."
    if not pnr.isdigit():
        return False, f"Invalid PNR '{pnr}': must be numeric."
    if len(pnr) != 10:
        return False, f"Invalid PNR '{pnr}': must be exactly 10 digits."
    return True, pnr


def validate_station(code: str):
    code = code.strip().upper()
    if not code:
        return False, "Station code is required."
    if not re.match(r"^[A-Z]{2,5}$", code):
        return False, f"Invalid station code '{code}': must be 2-5 letters (A-Z)."
    return True, code


def validate_class(cls: str):
    cls = cls.strip().upper()
    if not cls:
        return False, "Class code is required."
    if cls not in VALID_CLASSES:
        return False, f"Invalid class '{cls}'. Valid: {', '.join(sorted(VALID_CLASSES))}"
    return True, cls


def validate_quota(quota: str):
    quota = quota.strip().upper()
    if not quota:
        return False, "Quota is required."
    if quota not in VALID_QUOTAS:
        return False, f"Invalid quota '{quota}'. Valid: {', '.join(sorted(VALID_QUOTAS))}"
    return True, quota


def validate_seat_quota(quota: str):
    """Normalize a seat-availability quota to a RailYatri code.

    Fare quotas stay on GN / TATKAL / PREMIUM_TATKAL. This accepts those only
    where they name a real seat query: GN, and TATKAL as an alias of TQ.
    """
    raw = (quota or "").strip().upper()
    if not raw:
        return False, "Quota is required."
    if raw in ("PREMIUM_TATKAL", "PT"):
        return False, "Premium Tatkal is a fare rule, not a seat-availability quota. Use TQ for Tatkal."
    mapped = SEAT_QUOTA_ALIASES.get(raw)
    if not mapped:
        valid = "GN, TQ, LD, SS, PH, DP"
        return False, f"Invalid seat quota '{quota}'. Valid: {valid} (TATKAL is accepted as TQ)."
    return True, mapped


def validate_date(date_str: str):
    date_str = date_str.strip()
    if not date_str:
        return False, "Date is required."
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d-%b-%Y", "%d-%m-%y"):
        try:
            dt = datetime.strptime(date_str, fmt)
            return True, dt.strftime("%Y-%m-%d")
        except ValueError:
            continue
    return False, f"Invalid date '{date_str}'. Use YYYY-MM-DD or DD-MM-YYYY."


def validate_pmode(pmode: str):
    pmode = pmode.strip()
    if pmode not in ("1", "2"):
        return False, "Payment mode must be 1 (Cards/NB/Wallets) or 2 (BHIM/UPI)."
    return True, int(pmode)


def validate_payment_method(method: str):
    method = method.strip().lower()
    if not method:
        return False, "Payment method is required."
    if method not in VALID_PAYMENT_METHODS:
        return False, f"Invalid payment method '{method}'. Valid: {', '.join(sorted(VALID_PAYMENT_METHODS))}"
    return True, method


def validate_gateway(gw: str):
    gw = gw.strip().lower()
    if not gw:
        return False, "Gateway is required."
    if gw not in VALID_GATEWAYS:
        return False, f"Invalid gateway '{gw}'. Valid: {', '.join(sorted(VALID_GATEWAYS))}"
    return True, gw


def validate_positive_int(val: str, label="Value"):
    val = val.strip()
    if not val:
        return False, f"{label} is required."
    try:
        n = int(val)
        if n < 1:
            return False, f"{label} must be at least 1."
        return True, n
    except ValueError:
        return False, f"{label} must be a positive integer."


def validate_non_negative_int(val: str, label="Value"):
    val = val.strip()
    if not val:
        return False, f"{label} is required."
    try:
        n = int(val)
        if n < 0:
            return False, f"{label} cannot be negative."
        return True, n
    except ValueError:
        return False, f"{label} must be a non-negative integer."


def validate_hours(hrs: str):
    hrs = hrs.strip()
    if not hrs:
        return True, None
    try:
        h = float(hrs)
        if h < 0:
            return False, "Hours cannot be negative."
        return True, h
    except ValueError:
        return False, f"Invalid hours '{hrs}': must be a number."


def validate_status(status: str):
    status = status.strip().lower()
    if not status:
        return False, "Status is required."
    if status not in VALID_STATUSES:
        return False, f"Invalid status '{status}'. Valid: confirmed, rac, waitlisted."
    return True, status


def validate_peak_override(raw: str):
    raw = raw.strip().lower()
    if not raw:
        return True, None
    if raw in ("y", "yes"):
        return True, True
    if raw in ("n", "no"):
        return True, False
    return False, "Invalid. Enter y/yes for Peak, n/no for Lean, or leave blank."
