import json
from datetime import datetime, date
from src.services.live_status import LiveStatus
from src.display.status import print_status_result, live_status_loop
from src.services.validators import validate_train, validate_date


def cli_status(args):
    live = "-w" in args or "--live" in args
    args = [a for a in args if a not in ("-w", "--live")]

    ls = LiveStatus()
    if len(args) < 1 or not args[0]:
        print("Usage: python main.py status <train> [date] [-w|--live]")
        return

    ok, val = validate_train(args[0])
    if not ok:
        print("Error: " + val + "\nUsage: python main.py status <train> [date] [-w|--live]")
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
        live_status_loop(ls, tnum, start_day=int(sd))
        return

    result = ls.get_status(tnum, start_day=int(sd))
    if not result:
        print(json.dumps({"error": "No response from live status service."}))
        return
    if "error" in result:
        err = result.get("error", "Unknown error")
        print(json.dumps({"error": err}))
        return
    print_status_result(result)
    print()
    print(json.dumps(result, indent=2))
