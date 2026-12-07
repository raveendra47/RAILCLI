from datetime import timedelta
from email.utils import parsedate_to_datetime
import time

from rich.box import ROUNDED, Box
from rich.console import group as render_group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from src.services.banner import clear_screen
from src.services.ui import _rich_console, _sanitize

DEST = "\u25c6"
BULLET = "\u2022"
DOT = "\u25cf"
EM = "\u2014"

_INNER_BOX = Box(
    "    \n"
    "  \u2502 \n"
    " \u2500\u253c\u2500\n"
    "  \u2502 \n"
    " \u2500\u253c\u2500\n"
    " \u2500\u253c\u2500\n"
    "  \u2502 \n"
    "    "
)
for _a in (
    "top_left", "top", "top_divider", "top_right",
    "bottom_left", "bottom", "bottom_divider", "bottom_right",
    "head_left", "head_right", "mid_left", "mid_right",
    "foot_left", "foot_right", "row_left", "row_right",
    "head_row_left", "head_row_right",
    "foot_row_left", "foot_row_right",
):
    setattr(_INNER_BOX, _a, " ")


def _add_minutes(hhmm: str, delta: int) -> str:
    if not hhmm or ":" not in hhmm:
        return ""
    try:
        h_s, m_s = hhmm.split(":", 1)
        total = (int(h_s) * 60 + int(m_s[:2]) + int(delta)) % 1440
        return f"{total // 60:02d}:{total % 60:02d}"
    except ValueError:
        return ""


def _fmt_pf(raw) -> str:
    s = str(raw or "").strip().upper().replace("PF-", "PF")
    if not s or s in ("-", "\u2013", "\u2014", "PF"):
        return EM
    if s.startswith("PF") and len(s) > 2 and s[2] != " ":
        return "PF " + s[2:]
    return s


def format_board_row(t: dict, filter_mode: str = "all") -> dict:
    """Normalize a StationLive train entry into Concourse Board display fields."""
    tnum = str(t.get("train_number") or "")
    tname = _sanitize(str(t.get("train_name") or "")).strip().upper()
    arr = str(t.get("scheduled_arrival") or "").strip()
    dep = str(t.get("scheduled_departure") or "").strip()
    act_arr = str(t.get("actual_arrival") or "").strip()
    act_dep = str(t.get("actual_departure") or "").strip()
    del_arr = int(t.get("delay_arrival_min") or 0)
    del_dep = int(t.get("delay_departure_min") or 0)
    status = str(t.get("status") or "").lower()
    live_type = str(t.get("live_type") or "").lower()
    pf = _fmt_pf(t.get("platform"))

    if arr == "SRC":
        ev_type = "DEP"
    elif dep == "DSTN":
        ev_type = "ARR"
    elif filter_mode == "arrivals":
        ev_type = "ARR"
    elif filter_mode == "departures":
        ev_type = "DEP"
    elif "arr" in live_type:
        ev_type = "ARR"
    elif "dep" in live_type:
        ev_type = "DEP"
    else:
        ev_type = "DEP" if dep and dep != "-" else "ARR"

    if ev_type == "DEP":
        sch = dep if dep not in ("", "-", "DSTN") else (arr if arr not in ("", "-", "SRC") else EM)
        exp_raw = act_dep if act_dep not in ("", "-", "DSTN") else ""
        delay = del_dep or del_arr
    else:
        sch = arr if arr not in ("", "-", "SRC") else (dep if dep not in ("", "-", "DSTN") else EM)
        exp_raw = act_arr if act_arr not in ("", "-", "SRC") else ""
        delay = del_arr or del_dep

    if status == "cancelled":
        exp = EM
        pf = EM
        delay_lbl = "CANCELLED"
        status_lbl = "CANCELLED"
        kind = "cancelled"
    else:
        if exp_raw:
            exp = exp_raw
        elif delay > 0 and ":" in sch:
            exp = _add_minutes(sch, delay) or sch
        else:
            exp = sch

        if delay > 0:
            delay_lbl = f"+{delay}m"
            status_lbl = "DELAYED" if ev_type == "DEP" else "RUNNING"
            kind = "delayed"
        elif arr == "SRC":
            delay_lbl = "ON TIME"
            status_lbl = "BOARDING"
            kind = "on_time"
        elif dep == "DSTN":
            delay_lbl = "ON TIME"
            status_lbl = "ARRIVING"
            kind = "on_time"
        else:
            delay_lbl = "ON TIME"
            status_lbl = "ON TIME"
            kind = "on_time"

    return {
        "train_number": tnum,
        "train_name": tname,
        "type": ev_type,
        "sch": sch,
        "exp": exp,
        "delay": delay_lbl,
        "pf": pf,
        "status": status_lbl,
        "kind": kind,
        "delay_min": delay,
    }


def filter_station_trains(trains: list, filter_mode: str = "all") -> list:
    if filter_mode == "arrivals":
        return [t for t in trains if str(t.get("scheduled_arrival") or "") != "SRC"]
    if filter_mode == "departures":
        return [t for t in trains if str(t.get("scheduled_departure") or "") != "DSTN"]
    return list(trains)


def print_station_result(result: dict, filter_mode: str = "all") -> None:
    err = result.get("error")
    if err:
        body = Text(str(err), style="bold red")
        title = Text(f" {DEST} INDIAN RAILWAYS - LIVE STATION BOARD {DEST} ", style="bold red")
        _rich_console.print()
        _rich_console.print(Panel.fit(body, box=ROUNDED, title=title, border_style="red", padding=(0, 2)))
        return

    code = str(result.get("station_code") or "").upper()
    name = _sanitize(str(result.get("station_name") or "")).strip().upper()
    wh = int(result.get("window_hours") or 6)
    all_trains = result.get("trains") or []
    trains = filter_station_trains(all_trains, filter_mode)

    top_strip = Text()
    top_strip.append(f"{DOT} LIVE", style="bold green")
    top_strip.append(f"  {BULLET}  ", style="dim")
    top_strip.append(f"[{code}]", style="bold bright_cyan")
    if name:
        top_strip.append(f" {name}", style="bold yellow")
    top_strip.append(
        f"  {BULLET}  Showing {len(trains)} train" + ("" if len(trains) == 1 else "s") + f" in next {wh}h",
        style="bright_white",
    )

    ft = str(result.get("fetch_time") or "")
    if ft:
        try:
            ist_s = (parsedate_to_datetime(ft) + timedelta(hours=5, minutes=30)).strftime("%H:%M IST")
            top_strip.append(f"  {BULLET}  {ist_s}", style="dim")
        except Exception:
            pass

    if not trains:
        body = Text.assemble(top_strip, "\n\n", (f"  No trains scheduled in the next {wh} hours.", "dim"))
        title = Text(f" {DEST} INDIAN RAILWAYS - LIVE STATION BOARD {DEST} ", style="bold bright_cyan")
        _rich_console.print()
        _rich_console.print(Panel(body, box=ROUNDED, title=title, border_style="cyan", padding=(0, 1)))
        return

    tbl = Table(
        box=_INNER_BOX,
        show_header=True,
        expand=True,
        padding=(0, 1),
        header_style="bold bright_white",
        border_style="dim cyan",
    )
    tbl.add_column("TRAIN", style="bold bright_cyan", justify="center", no_wrap=True)
    tbl.add_column("NAME", style="bold white", no_wrap=True)
    tbl.add_column("TYPE", justify="center", no_wrap=True)
    tbl.add_column("SCH", justify="center", no_wrap=True)
    tbl.add_column("EXP", justify="center", no_wrap=True)
    tbl.add_column("DELAY", justify="center", no_wrap=True)
    tbl.add_column("PF", justify="center", no_wrap=True)
    tbl.add_column("STATUS", justify="center", no_wrap=True)

    for t in trains:
        row = format_board_row(t, filter_mode)
        type_sty = "bold bright_cyan" if row["type"] == "DEP" else "bold yellow"
        if row["kind"] == "cancelled":
            del_sty = st_sty = "bold red"
            pf_sty = "dim"
        elif row["kind"] == "delayed":
            del_sty = st_sty = "bold yellow"
            pf_sty = "bold yellow" if row["pf"] != EM else "dim"
        else:
            del_sty = st_sty = "bold green"
            pf_sty = "bold yellow" if row["pf"] != EM else "dim"

        tname_disp = row["train_name"][:26]
        tbl.add_row(
            row["train_number"],
            tname_disp,
            Text(row["type"], style=type_sty),
            row["sch"],
            Text(row["exp"], style="dim" if row["exp"] == EM else "bright_white"),
            Text(row["delay"], style=del_sty),
            Text(row["pf"], style=pf_sty),
            Text(row["status"], style=st_sty),
        )

    legend = Text("  ")
    legend.append(f"{DOT} ON TIME (Green)   ", style="bold green")
    legend.append(f"{DOT} DELAYED (Amber)   ", style="bold yellow")
    legend.append(f"{DOT} CANCELLED (Red)", style="bold red")

    @render_group()
    def content():
        yield top_strip
        yield Text("")
        yield tbl
        yield Text("")
        yield legend

    title = Text(f" {DEST} INDIAN RAILWAYS - LIVE STATION BOARD {DEST} ", style="bold bright_cyan")
    _rich_console.print()
    _rich_console.print(Panel(content(), box=ROUNDED, title=title, border_style="cyan", padding=(0, 1)))


def live_station_loop(sl, code: str, wh: int = 12) -> None:
    try:
        while True:
            result = sl.get_station_status(code, window_hours=wh)
            clear_screen()
            print_station_result(result)
            _rich_console.print(Text("  refreshing every 60s \u00b7 Ctrl+C to stop", style="dim"))
            time.sleep(60)
    except KeyboardInterrupt:
        print()