import json
import os
import shutil
import sys

from src.display.map import print_map
from src.services.network_map import NetworkMap
from src.services.validators import validate_station, validate_train

USAGE_MAP = "Usage: python main.py map [--zone ZONE] [--state STATE] [--station CODE] [--radius KM] [--train NUMBER] [--width N] [--height N] [--detail|--overview] [--style schematic|ascii|outline|sixel] [--network] [--outline-only] [--live] [--json]  (no --style: sixel on capable terminals, else ascii)"


def _sixel_capable():
    if not sys.stdout.isatty():
        return False
    if os.environ.get("WT_SESSION"):
        return True
    if os.environ.get("TERM_PROGRAM", "") in ("WezTerm", "kitty", "foot", "mlterm", "ghostty"):
        return True
    term = os.environ.get("TERM", "")
    return any(k in term for k in ("kitty", "wezterm", "foot", "sixel", "mlterm", "ghostty"))

_VALUE_FLAGS = {"--zone", "--state", "--station", "--train", "--radius", "--width", "--height", "--style"}


def _parse_args(args):
    opts = {}
    i = 0
    while i < len(args):
        tok = args[i]
        if tok in _VALUE_FLAGS:
            if i + 1 >= len(args):
                return None, f"Flag {tok} needs a value."
            opts[tok] = args[i + 1]
            i += 2
        elif tok in ("--detail", "--overview", "--json", "--network", "--outline-only", "--live"):
            opts[tok] = True
            i += 1
        else:
            return None, f"Unknown argument '{tok}'."
    return opts, None


def cli_map(args):
    opts, err = _parse_args(args)
    if err:
        print(f"Error: {err}\n{USAGE_MAP}")
        return
    if opts.get("--live") and not opts.get("--train"):
        print(f"Error: --live needs --train NUMBER.\n{USAGE_MAP}")
        return

    svc = NetworkMap()

    zone = (opts.get("--zone") or "").strip() or None
    if zone is not None:
        known = {z.upper(): z for z in svc.zones}
        if zone.upper() not in known:
            print(f"Error: Unknown zone '{zone}'. Available: {', '.join(svc.zones)}")
            return
        zone = known[zone.upper()]

    state = (opts.get("--state") or "").strip() or None

    centre = None
    centre_code = None
    if opts.get("--station"):
        ok, val = validate_station(opts["--station"])
        if not ok:
            print(f"Error: {val}")
            return
        centre_code = val
        found = svc.station_coords(centre_code)
        if not found:
            print(f"Error: Station {centre_code} not found or has no coordinates in stations_master.json.")
            return
        centre = (found[0], found[1])

    radius = None
    if opts.get("--radius"):
        try:
            radius = float(opts["--radius"])
            if radius <= 0:
                raise ValueError
        except ValueError:
            print("Error: --radius must be a positive number of km.")
            return
    if centre is not None and radius is None and zone is None and state is None:
        radius = 150.0

    highlight = None
    train_no = None
    if opts.get("--train"):
        ok, val = validate_train(opts["--train"])
        if not ok:
            print(f"Error: {val}")
            return
        train_no = val
        highlight = svc.highlight_route(train_no)
        if not highlight:
            print(f"Error: Train {train_no} not found.")
            return

    width = height = None
    for flag, dest in (("--width", "width"), ("--height", "height")):
        if opts.get(flag):
            try:
                v = int(opts[flag])
                if v < 20:
                    raise ValueError
            except ValueError:
                print(f"Error: {flag} must be an integer >= 20.")
                return
            if dest == "width":
                width = v
            else:
                height = v

    result = svc.filtered(zone=zone, state=state, centre=centre, radius_km=radius, highlight_codes=highlight)
    if not result["nodes"]:
        print("Error: No stations match the given filters.")
        return
    if opts.get("--live"):
        result["live"] = svc.live_position(train_no)

    if opts.get("--json"):
        result["centre"] = {"code": centre_code, "lat": centre[0], "lon": centre[1]} if centre else None
        result["filters"] = {"zone": zone, "state": state, "radius_km": radius, "train": train_no}
        print(json.dumps(result, indent=2))
        return

    style_raw = (opts.get("--style") or "").strip().lower()
    if style_raw not in ("", "schematic", "ascii", "outline", "sixel"):
        print(f"Error: --style must be schematic, ascii, outline or sixel.\n{USAGE_MAP}")
        return
    style = style_raw or ("sixel" if _sixel_capable() else "ascii")
    if style == "sixel":
        if style_raw == "sixel" and not sys.stdout.isatty():
            print("Warning: --style sixel needs a sixel-capable terminal; output contains raw escape codes.", file=sys.stderr)
        if width is None or height is None:
            term_w, term_h = shutil.get_terminal_size((120, 40))
            width = width or min(1600, term_w * 10)
            height = height or min(1000, term_h * 20)

    mode = "detail" if opts.get("--detail") else "overview" if opts.get("--overview") else "auto"
    parts = ["Indian Railways Network"]
    if zone:
        parts.append(f"{zone} Zone")
    if state:
        parts.append(state)
    if centre_code:
        parts.append(f"near {centre_code}")
    if train_no:
        parts.append(f"Train {train_no}")
    outline_only = bool(opts.get("--outline-only"))
    if outline_only and style != "sixel":
        print("Warning: --outline-only only applies to --style sixel; ignoring for other styles.", file=sys.stderr)
    if outline_only and train_no:
        print("Warning: --outline-only draws the plain outline; --train highlighting is ignored.", file=sys.stderr)
    print_map(result, title=" · ".join(parts), width=width, height=height, mode=mode, centre_code=centre_code, style=style, network=bool(opts.get("--network")), outline_only=outline_only)
