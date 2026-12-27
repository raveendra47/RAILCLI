import json
import math
from typing import Any
from src.services.fare import FareCalculator
from src.services.validators import (
    validate_train, validate_station, validate_class, validate_quota,
    validate_date, validate_pmode, validate_payment_method, validate_gateway,
    validate_positive_int, validate_non_negative_int,
)

USAGE_FARE = "Usage: python main.py fare <train> <from> <to> <class> [quota] [payment] [gateway] [peak] [date] [pmode] [adults] [children] [--allow-static-estimate]"


def cli_fare(args):
    allow_static = "--allow-static-estimate" in args
    args = [a for a in args if a != "--allow-static-estimate"]
    fc = FareCalculator()
    if len(args) < 4:
        print(USAGE_FARE); return

    ok, val = validate_train(args[0])
    if not ok: print("Error: " + val + "\n" + USAGE_FARE); return
    tnum = val

    ok, val = validate_station(args[1])
    if not ok: print("Error: " + val + "\n" + USAGE_FARE); return
    frm = val

    ok, val = validate_station(args[2])
    if not ok: print("Error: " + val + "\n" + USAGE_FARE); return
    to = val

    ok, val = validate_class(args[3])
    if not ok: print("Error: " + val + "\n" + USAGE_FARE); return
    cls = val

    if len(args) > 4:
        ok, val = validate_quota(args[4])
        if not ok: print("Error: " + val); return
        quota = val
    else: quota = "GN"

    if len(args) > 5:
        ok, val = validate_payment_method(args[5])
        if not ok: print("Error: " + val); return
        pm = val
    else: pm = "upi"

    if len(args) > 6 and args[6]:
        ok, val = validate_gateway(args[6])
        if not ok: print("Error: " + val); return
        gw = val
    else: gw = None

    if len(args) > 7 and args[7]:
        ps_raw = args[7].lower()
        peak_season = {"true": True, "false": False, "1": True, "0": False}.get(ps_raw)
        if peak_season is None:
            print("Error: peak must be true/false/1/0 or leave blank."); return
    else: peak_season = None

    if len(args) > 8 and args[8]:
        ok, val = validate_date(args[8])
        if not ok: print("Error: " + val); return
        jd = val
    else: jd = None

    if len(args) > 9 and args[9]:
        ok, val = validate_pmode(args[9])
        if not ok: print(f"Error: {val}"); return
        payment_mode = val
    else: payment_mode = None

    if len(args) > 10 and args[10]:
        ok, val = validate_positive_int(args[10], "Adults")
        if not ok: print(f"Error: {val}"); return
        num_adults = int(val)
    else: num_adults = 1

    if len(args) > 11 and args[11]:
        ok, val = validate_non_negative_int(args[11], "Children")
        if not ok: print(f"Error: {val}"); return
        num_children = int(val)
    else: num_children = 0

    result = fc.calculate_fare(
        tnum, frm, to, cls, quota, pm, gw,
        peak_season=peak_season, journey_date=jd, payment_mode=payment_mode,
        num_adults=num_adults, num_children=num_children,
        allow_static_estimate=allow_static,
    )
    err = result.get("error")
    if err:
        payload = {"error": err}
        if result.get("error_code"):
            payload["error_code"] = result["error_code"]
        print(json.dumps(payload))
        return

    print(json.dumps(result, indent=2))
