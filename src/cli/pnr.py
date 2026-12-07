import json

from src.services.pnr_lookup import PNRLookup
from src.services.pnr_alert import (
    build_notifier,
    check_pnr_once,
    parse_notify_channels,
    send_test_alert,
    watch_pnr,
)
from src.services.validators import validate_pnr

USAGE = (
    "Usage: python main.py pnr <number> [--watch|-w] [--once] [--test-alert] "
    "[--periodic] [--interval N] [--trigger rac_to_cnf|to_cnf|any_change|periodic] [--max-polls N] "
    "[--notify console,telegram,email|all] [--state-file PATH] [--raw]"
)


def cli_pnr(args):
    args = list(args)
    watch = "--watch" in args or "-w" in args
    once = "--once" in args
    periodic = "--periodic" in args
    test_alert = "--test-alert" in args
    raw = "--raw" in args
    args = [a for a in args if a not in ("--watch", "-w", "--once", "--periodic", "--test-alert", "--raw")]

    interval = 300.0
    trigger = "any_change"
    max_polls = None
    notify_raw = "console"
    state_file = "pnr_state.json"

    def _pop(flag, cast, default):
        if flag in args:
            i = args.index(flag)
            if i + 1 < len(args):
                try:
                    val = cast(args[i + 1])
                except (ValueError, TypeError):
                    print(f"Error: invalid value for {flag}: {args[i + 1]}\n{USAGE}")
                    raise SystemExit(1)
                del args[i:i + 2]
                return val
            del args[i]
        return default

    interval = _pop("--interval", float, interval)
    trigger = _pop("--trigger", str, trigger)
    max_polls = _pop("--max-polls", int, max_polls)
    notify_raw = _pop("--notify", str, notify_raw)
    state_file = _pop("--state-file", str, state_file)

    if not args or not args[0]:
        print(USAGE)
        return

    ok, val = validate_pnr(args[0])
    if not ok:
        print("Error: " + val + "\n" + USAGE)
        return
    pnr = val

    try:
        channels = parse_notify_channels(notify_raw)
    except ValueError as e:
        print("Error: " + str(e) + "\n" + USAGE)
        return

    pl = PNRLookup()

    if test_alert:
        notifier = build_notifier(channels, raise_on_error=True)
        try:
            curr = send_test_alert(pl, pnr, notifier)
        except Exception as e:
            print(f"Error: {e}")
            raise SystemExit(1)
        if not raw:
            curr = {k: v for k, v in curr.items() if k != "raw_html"}
        print(json.dumps({"test_alert_sent": channels, "pnr": pnr, "data": curr}, indent=2, default=str))
        return

    if once:
        notifier = build_notifier(channels, raise_on_error=False)
        try:
            summary = check_pnr_once(pl, pnr, state_file=state_file, trigger=trigger, notify=notifier, periodic=periodic)
        except ValueError as e:
            print("Error: " + str(e) + "\n" + USAGE)
            return
        if not raw and isinstance(summary.get("data"), dict):
            summary["data"] = {k: v for k, v in summary["data"].items() if k != "raw_html"}
        print(json.dumps(summary, indent=2, default=str))
        return

    if watch:
        notifier = build_notifier(channels, raise_on_error=False)
        try:
            watch_pnr(pl, pnr, interval=interval, trigger=trigger, max_polls=max_polls, notify=notifier, periodic=periodic)
        except ValueError as e:
            print("Error: " + str(e) + "\n" + USAGE)
        return

    result = pl.get_pnr_data(pnr)
    if not raw:
        result = {k: v for k, v in result.items() if k != "raw_html"}
    print(json.dumps(result, indent=2, default=str))
