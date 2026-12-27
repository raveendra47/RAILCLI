import json
from src.services.fare import FareCalculator
from src.services.refund import CancellationCalculator
from src.services.validators import (
    validate_train, validate_station, validate_class, validate_quota,
    validate_date, validate_pmode, validate_payment_method, validate_gateway,
    validate_positive_int, validate_status,
)

USAGE_REFUND = "Usage: python main.py refund <train> <from> <to> <class> [quota] [payment] [gateway] [peak] [date] [hours] [status] [pax] [pmode] [--allow-static-estimate]"


def cli_cancel(args):
    cc = CancellationCalculator()
    if len(args) < 3:
        print("Usage: python main.py cancel <base_fare> <class> <hours> [quota] [status]")
        return

    try:
        base = float(args[0])
        if base < 0:
            print("Error: base_fare cannot be negative.")
            return
    except ValueError:
        print("Error: base_fare must be a number, got '{}'.".format(args[0]))
        return

    ok, val = validate_class(args[1])
    if not ok: print("Error: " + val); return
    cls = val

    try:
        hrs = float(args[2])
        if hrs < 0:
            print("Error: hours cannot be negative.")
            return
    except ValueError:
        print("Error: hours must be a number, got '{}'.".format(args[2]))
        return

    if len(args) > 3:
        ok, val = validate_quota(args[3])
        if not ok: print("Error: " + val); return
        quota = val
    else: quota = "GN"

    if len(args) > 4:
        ok, val = validate_status(args[4])
        if not ok: print("Error: " + val); return
        status = val
    else: status = "confirmed"

    r = cc.calc_cancellation(base, cls, hrs, quota=quota, status=status)
    print(json.dumps(r, indent=2))


def cli_refund(args):
    allow_static = "--allow-static-estimate" in args
    args = [a for a in args if a != "--allow-static-estimate"]
    fc = FareCalculator()
    cc = CancellationCalculator()
    if len(args) < 4:
        print(USAGE_REFUND); return

    ok, val = validate_train(args[0])
    if not ok: print("Error: " + val + "\n" + USAGE_REFUND); return
    tnum = val

    ok, val = validate_station(args[1])
    if not ok: print("Error: " + val + "\n" + USAGE_REFUND); return
    frm = val

    ok, val = validate_station(args[2])
    if not ok: print("Error: " + val + "\n" + USAGE_REFUND); return
    to = val

    ok, val = validate_class(args[3])
    if not ok: print("Error: " + val + "\n" + USAGE_REFUND); return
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
        try:
            hrs_v = float(args[9])
            if hrs_v < 0:
                print("Error: hours cannot be negative."); return
            hrs = hrs_v
        except ValueError:
            print("Error: hours must be a number, got '{}'.".format(args[9])); return
    else: hrs = None

    if len(args) > 10:
        ok, val = validate_status(args[10])
        if not ok: print("Error: " + val); return
        status = val
    else: status = "confirmed"

    if len(args) > 11:
        ok, val = validate_positive_int(args[11], "Passengers")
        if not ok: print(f"Error: {val}"); return
        pax = int(val)
    else: pax = 1

    if len(args) > 12 and args[12]:
        ok, val = validate_pmode(args[12])
        if not ok: print(f"Error: {val}"); return
        payment_mode = val
    else: payment_mode = None

    fare = fc.calculate_fare(tnum, frm, to, cls, quota=quota, payment_method=pm, gateway=gw,
                             peak_season=peak_season, journey_date=jd, payment_mode=payment_mode,
                             num_adults=pax, allow_static_estimate=allow_static)
    err = fare.get("error")
    if err:
        payload = {"error": err}
        if fare.get("error_code"):
            payload["error_code"] = fare["error_code"]
        print(json.dumps(payload))
        return

    cancel = cc.calc_cancellation(
        fare["base_fare"], cls, hrs, quota=quota, status=status,
        train_category=fare.get("category", ""), train_name=fare.get("train_name", ""),
        service_profile=fare.get("service_profile") or "",
    ) if hrs is not None else None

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
        net_refund_per_pax = round(max(0.0, refundable_per_pax - cancel_charge_per_pax - cancel_gst_per_pax - forfeited_total), 2)
    net_refund_total = round(net_refund_per_pax * pax, 2)

    result = {
        "train_number": tnum, "train_name": fare.get("train_name", ""), "category": fare.get("category", ""),
        "from_station": frm, "to_station": to, "distance_km": fare.get("distance_km"),
        "class": cls, "quota": quota, "status": status, "num_passengers": pax,
        "cancellation_hours": hrs,
        "breakdown": {k: fare[k] for k in ("base_fare", "tatkal_charge", "superfast_surcharge", "reservation_fee", "convenience_fee", "convenience_fee_gst", "payment_gateway_charge", "payment_gateway_gst", "gst_on_fare")},
        "total_paid_per_pax": total_paid_per_pax, "total_paid": total_paid,
        "forfeited_components": forfeited if forfeited else None,
        "cancellation_charge_per_pax": cancel_charge_per_pax, "cancellation_gst_per_pax": cancel_gst_per_pax,
        "cancellation_note": cancel.get("note", "No cancellation") if cancel else "No cancellation",
        "net_refund_per_pax": net_refund_per_pax, "net_refund_total": net_refund_total,
    }
    print(json.dumps(result, indent=2))
