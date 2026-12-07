import json
from src.services.train_between import TrainsBetweenStations
from src.services.ui import TRAIN_CATEGORIES
from src.services.validators import validate_station


def cli_trains(args):
    tb = TrainsBetweenStations()
    if len(args) < 2:
        print("Usage: python main.py trains <from> <to> [category]")
        return

    ok, val = validate_station(args[0])
    if not ok:
        print("Error: " + val + "\nUsage: python main.py trains <from> <to> [category]")
        return
    from_stn = val

    ok, val = validate_station(args[1])
    if not ok:
        print("Error: " + val + "\nUsage: python main.py trains <from> <to> [category]")
        return
    to_stn = val

    cat = None
    if len(args) > 2 and args[2]:
        cat_raw = args[2].strip()
        matched = [c for c in TRAIN_CATEGORIES if c.lower() == cat_raw.lower()]
        cat = matched[0] if matched else cat_raw

    results = tb.find_trains(from_stn, to_stn, category=cat)
    print(json.dumps({
        "from_station": from_stn.upper(), "to_station": to_stn.upper(),
        "category": cat, "count": len(results), "trains": results,
    }, indent=2))
