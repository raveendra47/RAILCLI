import json
import re

from src.display.coach import print_coach_result
from src.services.coach_position import CoachPosition
from src.services.validators import validate_station, validate_train

USAGE_COACH = "Usage: python main.py coach <train> [--station CODE] [--coach CODE] [--rake]"


def cli_coach(args):
    if not args:
        print(USAGE_COACH)
        return

    ok, val = validate_train(args[0])
    if not ok:
        print("Error: " + val + "\n" + USAGE_COACH)
        return
    tnum = val

    station = ""
    coach = ""
    rake = False
    i = 1
    while i < len(args):
        flag = args[i].lower()
        if flag == "--rake":
            rake = True
            i += 1
        elif flag in ("--station", "--coach"):
            if i + 1 >= len(args):
                print(f"Error: {flag} needs a value\n" + USAGE_COACH)
                return
            raw = args[i + 1]
            if flag == "--station":
                ok, val = validate_station(raw)
                if not ok:
                    print("Error: " + val)
                    return
                station = val
            else:
                coach = raw.strip().upper()
                if not re.fullmatch(r"[A-Z0-9]{1,5}", coach):
                    print("Error: coach code must be alphanumeric (e.g. B2)")
                    return
            i += 2
        else:
            print(f"Error: unknown argument {args[i]!r}\n" + USAGE_COACH)
            return

    result = CoachPosition().get_coach_position(tnum, station)
    if rake:
        print_coach_result(result, coach)
        return
    print(json.dumps(result, indent=2))
