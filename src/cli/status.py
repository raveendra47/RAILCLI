import json
import re
from datetime import datetime, date
from src.services.live_status import LiveStatus
from src.services.coach_position import CoachPosition
from src.display.status import print_status_result, live_status_loop, _formation_station
from src.services.validators import validate_train, validate_date

USAGE = "Usage: python main.py status <train> [date] [-w|--live] [--coach CODE]"


def _fetch_coach(tnum, result, cache=None):
    """Coach composition as marshalled from the current station (cached per station)."""
    station = _formation_station(result)
    if cache is not None and station and cache.get("station") == station:
        return cache.get("data")
    try:
        data = CoachPosition().get_coach_position(tnum, station)
    except Exception:
        return None
    if not data or data.get("error"):
        return None
    if cache is not None:
        cache.update(station=station, data=data)
    return data


def cli_status(args):
    live = "-w" in args or "--live" in args
    args = [a for a in args if a not in ("-w", "--live")]

    coach_code = ""
    if "--coach" in args:
        i = args.index("--coach")
        if i + 1 >= len(args):
            print(f"Error: --coach needs a value\n{USAGE}")
            return
        coach_code = args[i + 1].strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{1,5}", coach_code):
            print(f"Error: coach code must be alphanumeric (e.g. B2)\n{USAGE}")
            return
        args = args[:i] + args[i + 2:]

    ls = LiveStatus()
    if len(args) < 1 or not args[0]:
        print(USAGE)
        return

    ok, val = validate_train(args[0])
    if not ok:
        print("Error: " + val + f"\n{USAGE}")
        return
    tnum = val

    if len(args) > 1 and args[1]:
        ok, val = validate_date(args[1])
        if not ok:
            print("Error: " + val)
            return
        parsed = datetime.strptime(val, "%Y-%m-%d").date() if "-" in val else datetime.strptime(val, "%d-%m-%Y").date()
        diff = (date.today() - parsed).days
        if diff < 0 or diff > 2:
            print(f"Error: Date must be today, yesterday, or day before yesterday (got {diff} days ago).")
            return
        sd = diff
    else:
        sd = 0

    if live:
        cache = {}
        live_status_loop(ls, tnum, start_day=int(sd), coach_code=coach_code,
                         coach_fetcher=lambda res: _fetch_coach(tnum, res, cache))
        return

    result = ls.get_status(tnum, start_day=int(sd))
    if not result:
        print(json.dumps({"error": "No response from live status service."}))
        return
    if "error" in result:
        err = result.get("error", "Unknown error")
        print(json.dumps({"error": err}))
        return
    coach_data = _fetch_coach(tnum, result)
    print_status_result(result, coach_data=coach_data, selected_coach=coach_code)
    print()
    if coach_data:
        result = {**result, "coach_position": coach_data}
    print(json.dumps(result, indent=2))
