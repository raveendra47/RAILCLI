import json
from src.services.station_live import StationLive
from src.display.station import print_station_result, live_station_loop
from src.services.validators import validate_station


def cli_station(args):
    live = "-w" in args or "--live" in args
    args = [a for a in args if a not in ("-w", "--live")]

    sl = StationLive()
    if len(args) < 1 or not args[0]:
        print("Usage: python main.py station <code> [hours] [-w|--live]")
        return

    ok, val = validate_station(args[0])
    if not ok:
        print("Error: " + val + "\nUsage: python main.py station <code> [hours] [-w|--live]")
        return
    code = val

    wh = 12
    if len(args) > 1 and args[1]:
        try:
            wh = int(args[1])
            if wh not in (2, 4, 6, 12):
                print("Error: hours must be 2, 4, 6, or 12"); return
        except ValueError:
            print("Error: hours must be a number (2, 4, 6, 12)"); return

    if live:
        live_station_loop(sl, code, wh=wh)
        return

    result = sl.get_station_status(code, window_hours=wh)
    if not result:
        print(json.dumps({"error": "No response from station status service."}))
        return
    print_station_result(result)
