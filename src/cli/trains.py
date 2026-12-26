from datetime import date
import json

from src.display.alternate_seats import print_alternate_results
from src.services.alternate_seats import AlternateScanResult, AlternateSeatFinder
from src.services.seat_availability import SeatAvailability
from src.services.train_between import TrainsBetweenStations
from src.services.ui import TRAIN_CATEGORIES
from src.services.validators import (
    validate_class,
    validate_date,
    validate_seat_quota,
    validate_station,
    validate_train,
)


USAGE_TRAINS = (
    "Usage: python main.py trains <from> <to> [category] [--connections]\n"
    "       python main.py trains <from> <to> --alternates "
    "[--date YYYY-MM-DD|DD-MM-YYYY] [--quota GN|TQ|LD|SS|PH|DP] "
    "[--class 3A] [--train 12863] [--max-probes 10] [--radius 100] [--json]"
)


def _pop_flag_value(tokens: list[str], names: tuple[str, ...]) -> tuple[str | None, list[str]]:
    """Extract `--flag value` or `--flag=value` from a raw CLI arg list."""
    val: str | None = None
    rest: list[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        matched = False
        for name in names:
            if tok == name:
                if i + 1 < len(tokens):
                    val = tokens[i + 1]
                    i += 2
                else:
                    val = ""
                    i += 1
                matched = True
                break
            if tok.startswith(name + "="):
                val = tok.split("=", 1)[1]
                i += 1
                matched = True
                break
        if not matched:
            rest.append(tok)
            i += 1
    return val, rest


def _scan_to_dict(scan: AlternateScanResult) -> dict:
    return {
        "from_station": scan.from_station,
        "to_station": scan.to_station,
        "journey_date": scan.journey_date.strftime("%Y-%m-%d"),
        "quota": scan.quota,
        "class_filter": scan.cls_filter,
        "error": scan.error,
        "probes_run": scan.probes_run,
        "probes_failed": scan.probes_failed,
        "direct_count": len(scan.direct_trains),
        "alternate_count": len(scan.alternates),
        "alternates": [
            {
                "train_number": o.train_number,
                "train_name": o.train_name,
                "class": o.cls_code,
                "quota": o.quota,
                "strategy": o.strategy,
                "book_from": o.book_from,
                "book_to": o.book_to,
                "probe_date": o.probe_date.strftime("%Y-%m-%d"),
                "status": o.status,
                "raw_status": o.raw_status,
                "pool": o.pool_tag,
                "base_status": o.base_status,
                "base_fare": o.base_fare,
                "alt_fare": o.alt_fare,
                "fare_delta": o.fare_delta,
                "extra_km": o.extra_km,
                "boarding_eligible": o.boarding_eligible,
                "split_hub": o.split_hub or None,
                "leg1_status": o.leg1_status or None,
                "leg2_status": o.leg2_status or None,
                "leg2_date": o.leg2_date.strftime("%Y-%m-%d") if o.leg2_date else None,
                "dist_from_dest_km": o.dist_from_dest_km,
                "note": o.note,
            }
            for o in scan.alternates
        ],
        "probe_log": scan.probe_log,
    }


def cli_trains(args: list[str]) -> None:
    tokens = list(args or [])

    with_connections = any(a in ("--connections", "--with-connections") for a in tokens)
    with_alternates = any(a in ("--alternates", "-a") for a in tokens)
    as_json = "--json" in tokens
    tokens = [
        a for a in tokens
        if a not in ("--connections", "--with-connections", "--alternates", "-a", "--json")
    ]

    date_raw, tokens = _pop_flag_value(tokens, ("--date", "-d"))
    quota_raw, tokens = _pop_flag_value(tokens, ("--quota", "-q"))
    cls_raw, tokens = _pop_flag_value(tokens, ("--class", "-c"))
    train_raw, tokens = _pop_flag_value(tokens, ("--train", "-t"))
    probes_raw, tokens = _pop_flag_value(tokens, ("--max-probes",))
    radius_raw, tokens = _pop_flag_value(tokens, ("--radius",))

    if len(tokens) < 2:
        print(USAGE_TRAINS)
        return

    ok, val = validate_station(tokens[0])
    if not ok:
        print("Error: " + val + "\n" + USAGE_TRAINS)
        return
    from_stn = val

    ok, val = validate_station(tokens[1])
    if not ok:
        print("Error: " + val + "\n" + USAGE_TRAINS)
        return
    to_stn = val

    tb = TrainsBetweenStations()

    if with_alternates:
        if date_raw is not None:
            ok, api_date = validate_date(date_raw)
            if not ok:
                print("Error: " + api_date)
                return
        else:
            api_date = date.today().strftime("%Y-%m-%d")

        if quota_raw is not None:
            ok, quota = validate_seat_quota(quota_raw)
            if not ok:
                print("Error: " + quota)
                return
        else:
            quota = "GN"

        cls_code: str | None = None
        if cls_raw is not None:
            ok, cls_val = validate_class(cls_raw)
            if not ok:
                print("Error: " + cls_val)
                return
            cls_code = cls_val

        train_filter: str | None = None
        if train_raw is not None:
            ok, trn_val = validate_train(train_raw)
            if not ok:
                print("Error: " + trn_val)
                return
            train_filter = trn_val

        max_probes = 10
        if probes_raw is not None:
            try:
                max_probes = max(1, min(30, int(probes_raw)))
            except ValueError:
                print(f"Error: Invalid --max-probes '{probes_raw}': must be an integer.")
                return

        radius_km = 100.0
        if radius_raw is not None:
            try:
                radius_km = max(10.0, float(radius_raw))
            except ValueError:
                print(f"Error: Invalid --radius '{radius_raw}': must be a number.")
                return

        sa = SeatAvailability()
        finder = AlternateSeatFinder(seat_availability=sa, trains_between=tb)
        scan = finder.scan(
            from_stn,
            to_stn,
            api_date,
            quota=quota,
            cls_code=cls_code,
            train_filter=train_filter,
            max_probes=max_probes,
            nearby_radius_km=radius_km,
        )
        if as_json:
            print(json.dumps(_scan_to_dict(scan), indent=2))
        else:
            print_alternate_results(scan)
        return

    cat = None
    if len(tokens) > 2 and tokens[2]:
        cat_raw = tokens[2].strip()
        matched = [c for c in TRAIN_CATEGORIES if c.lower() == cat_raw.lower()]
        cat = matched[0] if matched else cat_raw

    results = tb.find_trains(from_stn, to_stn, category=cat)
    payload = {
        "from_station": from_stn.upper(),
        "to_station": to_stn.upper(),
        "category": cat,
        "count": len(results),
        "trains": results,
    }
    if with_connections:
        connections = tb.find_connections(from_stn, to_stn, category=cat)
        payload["connections"] = connections
        payload["connection_count"] = len(connections)
    print(json.dumps(payload, indent=2))