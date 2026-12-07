import json
from src.services.fare import FareCalculator
from src.services.validators import validate_train


def cli_peak(args):
    if len(args) < 1 or not args[0]:
        print("Usage: python main.py peak <train>")
        return

    ok, val = validate_train(args[0])
    if not ok:
        print("Error: " + val + "\nUsage: python main.py peak <train>")
        return
    tnum = val

    summary = FareCalculator().peak_lean_summary(tnum)
    if not summary:
        print(json.dumps({"error": f"Train {tnum} not found"}))
        return

    print(json.dumps(summary, indent=2))
