import calendar
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime as _dt

from prompt_toolkit import Application
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.filters import Condition
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout.containers import Float, FloatContainer, HSplit, VSplit, Window
from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl
from prompt_toolkit.layout.layout import Layout
from prompt_toolkit.layout.menus import CompletionsMenu
from prompt_toolkit.styles import Style
from rich.box import ROUNDED, Box
from rich.console import group as render_group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from src.services.seat_availability import SeatAvailability
from src.services.train_between import TrainsBetweenStations
from src.services.ui import _make_output, _rich_console
from src.services.validators import validate_station

DEST = "\u25c6"
BULLET = "\u2022"
DOT = "\u25cf"
PTR = "\u25b8"
CHECK = "\u2713"
EM = "\u2014"
RS = "\u20b9"
H = "\u2500"
V = "\u2502"
TL = "\u256d"
TR = "\u256e"
BL = "\u2570"
BR = "\u256f"
CROSS = "\u253c"
L_ARR = "\u25c0"
R_ARR = "\u25b6"

_QUOTAS = [
    ("GN", "General"),
    ("TQ", "Tatkal"),
    ("LD", "Ladies"),
    ("SS", "Senior Citizen"),
    ("PH", "Physically Handicapped"),
    ("DP", "Duty Pass"),
]

_CLASS_ORDER = {
    "1A": 0, "EA": 1, "EC": 2, "EV": 3, "2A": 4, "FC": 5,
    "3A": 6, "3E": 7, "CC": 8, "SL": 9, "2S": 10, "GS": 11,
}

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


def _trunc(s, n):
    s = str(s or "")
    if n <= 0:
        return ""
    return s if len(s) <= n else (s[:n - 1] + "\u2026" if n > 1 else s[:1])


def _line_len(frags):
    return sum(len(t) for _, t in frags)


def _fit(frags, width):
    out = []
    used = 0
    for style, text in frags:
        if used >= width:
            break
        rem = width - used
        if len(text) <= rem:
            out.append((style, text))
            used += len(text)
        else:
            out.append((style, text[:rem]))
            used = width
    if used < width:
        out.append(("", " " * (width - used)))
    return out


def _box_lines(title, body_rows, width, height, focused=False, border_style="fg:ansicyan"):
    iw = max(4, width - 2)
    b_sty = "bold fg:ansiyellow" if focused else border_style
    t_sty = "bold fg:ansiyellow" if focused else "bold fg:ansibrightcyan"

    if title:
        t_clean = _trunc(title, max(1, iw - 4))
        t_lbl = f" {t_clean} "
        dashes = max(0, iw - len(t_lbl))
        ld = dashes // 2
        rd = dashes - ld
        top = [(b_sty, TL + H * ld), (t_sty, t_lbl), (b_sty, H * rd + TR)]
    else:
        top = [(b_sty, TL + H * iw + TR)]

    inner_h = max(0, height - 2)
    rows = [top]
    for r in range(inner_h):
        content = body_rows[r] if r < len(body_rows) else []
        rows.append([(b_sty, V)] + _fit(content, iw) + [(b_sty, V)])
    rows.append([(b_sty, BL + H * iw + BR)])
    return rows


def _lines_to_ft(rows):
    frags = []
    for idx, line in enumerate(rows):
        frags.extend(line)
        if idx < len(rows) - 1:
            frags.append(("", "\n"))
    return FormattedText(frags)


def _status_pt_style(text):
    s = str(text or "").strip().upper()
    if s.startswith("AVBL") or s.startswith("AVAILABLE"):
        return "bold fg:ansigreen"
    if s.startswith("CURR"):
        return "bold fg:ansibrightcyan"
    if s.startswith("WL") or s.startswith("RAC"):
        return "bold fg:ansiyellow"
    if s in ("ERR", "REGRET", "CANCELLED"):
        return "bold fg:ansired"
    if s == "ARP":
        return "bold fg:ansimagenta"
    if s in (EM, "-", "..."):
        return "fg:ansibrightblack"
    return "fg:ansiwhite"


def _status_rich_style(text):
    s = str(text or "").strip().upper()
    if s.startswith("AVBL") or s.startswith("AVAILABLE"):
        return "bold green"
    if s.startswith("CURR"):
        return "bold bright_cyan"
    if s.startswith("WL") or s.startswith("RAC"):
        return "bold yellow"
    if s in ("ERR", "REGRET", "CANCELLED"):
        return "bold red"
    if s == "ARP":
        return "bold magenta"
    if s in (EM, "-", "..."):
        return "dim"
    return "white"


def _extract_time(primary, fallback):
    raw = primary if primary not in ("-", "", None) else fallback
    if not raw or raw == "-":
        return "?"
    m = re.search(r"(\d+:\d+)", str(raw))
    return m.group(1) if m else "?"


def _extract_code(buf_text):
    return str(buf_text or "").split(" - ", 1)[0].strip().upper()


def _fmt_elapsed(secs):
    s = max(0, int(secs))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}"


def _print_final_matrix(state, stn_names):
    results = state["trains"]
    all_classes = state["all_classes"]
    avails = state["avails"]
    frm = state["last_from"]
    to = state["last_to"]
    date_label = state["last_date_label"]
    quota = state["last_quota"]
    if not results:
        return

    frm_name = stn_names.get(frm, "")
    to_name = stn_names.get(to, "")

    top_strip = Text()
    top_strip.append(f"[{frm}]", style="bold bright_cyan")
    if frm_name:
        top_strip.append(f" {frm_name.upper()}", style="bold yellow")
    top_strip.append(" -> ", style="white")
    top_strip.append(f"[{to}]", style="bold bright_cyan")
    if to_name:
        top_strip.append(f" {to_name.upper()}", style="bold yellow")
    top_strip.append(
        f"    [ {date_label} ]  [ QUOTA: {quota} ]  [ {len(results)} TRAINS ]",
        style="bright_white",
    )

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
    for cls_c in all_classes:
        tbl.add_column(cls_c, justify="center", no_wrap=True)
    tbl.add_column("DEP", justify="center", no_wrap=True)
    tbl.add_column("ARR", justify="center", no_wrap=True)
    tbl.add_column("DIST", justify="right", no_wrap=True)
    tbl.add_column("DUR", justify="right", no_wrap=True)

    for t in results:
        tn = str(t["train_number"])
        tname = _trunc(str(t["train_name"]).upper(), 24)
        dep_s = _extract_time(t.get("from_departure"), t.get("from_arrival"))
        arr_s = _extract_time(t.get("to_arrival"), t.get("to_departure"))
        dist_s = "{} km".format(t.get("distance_km", 0))
        dur_s = str(t.get("duration") or EM)

        row_cells = [tn, tname]
        t_classes = set(t.get("classes") or [])
        for cls_c in all_classes:
            if cls_c not in t_classes:
                row_cells.append(Text(EM, style="dim"))
            else:
                st = str(avails.get(tn, {}).get(cls_c, EM) or EM)
                row_cells.append(Text(st, style=_status_rich_style(st)))
        row_cells.extend([dep_s, arr_s, dist_s, dur_s])
        tbl.add_row(*row_cells)

    legend = Text("  ")
    legend.append(f"{DOT} AVBL (Green)   ", style="bold green")
    legend.append(f"{DOT} WL / RAC (Amber)   ", style="bold yellow")
    legend.append(f"{DOT} ERR / REGRET (Red)   ", style="bold red")
    legend.append(f"{DOT} {EM} Not Offered (Dim)", style="dim")

    @render_group()
    def content():
        yield top_strip
        yield Text("")
        yield tbl
        yield Text("")
        yield legend

    title = Text(f" {DEST} INDIAN RAILWAYS - TRAINS & SEAT AVAILABILITY {DEST} ", style="bold bright_cyan")
    _rich_console.print()
    _rich_console.print(Panel(content(), box=ROUNDED, title=title, border_style="cyan", padding=(0, 1)))


def interactive_trains():
    tb = TrainsBetweenStations()
    sa = SeatAvailability()
    output = _make_output()

    # Build quick code -> station name lookup from the local station index
    stn_names = {}
    for entry in tb.station_list:
        if " - " in entry:
            code, name = entry.split(" - ", 1)
            stn_names[code.strip().upper()] = name.strip()

    now = _dt.now()
    lock = threading.Lock()
    state = {
        "year": now.year,
        "month": now.month,
        "day": now.day,
        "quota_idx": 0,
        "trains": [],
        "all_classes": [],
        "avails": {},           # {train_no: {cls: status_str}}
        "sel_train_idx": 0,
        "scroll_offset": 0,
        "view": "matrix",       # "matrix" or "detail"
        "detail_train": None,
        "detail_quotas": ["GN"],
        "detail_data": {},      # {cls: [qr_per_quota]}
        "detail_loading": False,
        "detail_error": "",
        "status_mode": "idle",  # "idle" | "fetching" | "done" | "empty" | "error"
        "status_msg": "Enter From and To stations, then press [Enter] to search",
        "done_tasks": 0,
        "total_tasks": 0,
        "current_task": "",
        "start_ts": 0.0,
        "elapsed": 0.0,
        "search_id": 0,
        "last_from": "",
        "last_to": "",
        "last_date_label": now.strftime("%d-%m-%Y"),
        "last_quota": "GN",
    }

    size = output.get_size()
    term_w = max(92, size.columns or 124)
    term_h = max(25, size.rows or 30)

    frame_w = min(term_w, 146)
    inner_w = frame_w - 4  # "│ " on left + " │" on right
    top_h = 10
    matrix_h = max(10, min(18, term_h - 15))

    avail_top = inner_w - 2  # two 1-char gaps between 3 boxes
    w_date = 24
    w_stn = max(28, int((avail_top - w_date) * 0.45))
    w_quota = avail_top - w_date - w_stn
    buf_w = max(14, w_stn - 12)  # "│ From: [" (9) + buf_w + "] │" (3)

    app_ref: list[Application | None] = [None]

    def _invalidate():
        app = app_ref[0]
        if app is not None:
            app.invalidate()

    def _date_tuple():
        dpm = calendar.monthrange(state["year"], state["month"])[1]
        d = max(1, min(state["day"], dpm))
        state["day"] = d
        return state["year"], state["month"], d

    def _start_search():
        c1_raw = _extract_code(from_buffer.text)
        c2_raw = _extract_code(to_buffer.text)
        ok1, v1 = validate_station(c1_raw)
        ok2, v2 = validate_station(c2_raw)
        if not ok1 or not ok2:
            with lock:
                state["status_mode"] = "error"
                state["status_msg"] = v1 if not ok1 else v2
            _invalidate()
            return
        if v1 == v2:
            with lock:
                state["status_mode"] = "error"
                state["status_msg"] = "From and To stations must be different."
            _invalidate()
            return

        y, m, d = _date_tuple()
        api_date = f"{y:04d}-{m:02d}-{d:02d}"
        queried_dmy = f"{d}-{m}-{y}"
        date_label = f"{d:02d}-{m:02d}-{y:04d}"
        quota = _QUOTAS[state["quota_idx"]][0]

        with lock:
            state["search_id"] += 1
            my_id = state["search_id"]
            state["view"] = "matrix"
            state["last_from"] = v1
            state["last_to"] = v2
            state["last_date_label"] = date_label
            state["last_quota"] = quota
            state["trains"] = []
            state["all_classes"] = []
            state["avails"] = {}
            state["sel_train_idx"] = 0
            state["scroll_offset"] = 0
            state["status_mode"] = "fetching"
            state["status_msg"] = f"Searching trains {v1} -> {v2}..."
            state["done_tasks"] = 0
            state["total_tasks"] = 0
            state["current_task"] = ""
            state["start_ts"] = time.monotonic()
            state["elapsed"] = 0.0
        _invalidate()

        def worker():
            results = tb.find_trains(v1, v2)
            with lock:
                if state["search_id"] != my_id:
                    return
                if not results:
                    state["status_mode"] = "empty"
                    state["status_msg"] = f"No trains found from {v1} to {v2} on {date_label}"
                    state["elapsed"] = time.monotonic() - state["start_ts"]
                    _invalidate()
                    return

                cls_set = set()
                for t in results:
                    for c in t.get("classes", []):
                        if c not in ("GS", "2S"):
                            cls_set.add(c)
                all_classes = sorted(cls_set, key=lambda c: (_CLASS_ORDER.get(c, 99), c))

                avails = {}
                jobs = []
                for t in results:
                    tn = str(t["train_number"])
                    avails[tn] = {}
                    for c in t.get("classes", []):
                        if c in cls_set:
                            avails[tn][c] = "..."
                            jobs.append((tn, c))

                state["trains"] = results
                state["all_classes"] = all_classes
                state["avails"] = avails
                state["total_tasks"] = len(jobs)
                state["done_tasks"] = 0
                if not jobs:
                    state["status_mode"] = "done"
                    state["status_msg"] = f"Found {len(results)} trains (no reserved classes)"
                    state["elapsed"] = time.monotonic() - state["start_ts"]
                    _invalidate()
                    return
                state["status_msg"] = (
                    f"Fetching availability for {len(results)} trains ({len(all_classes)} classes) "
                    f"{BULLET} Quota: {quota}"
                )
            _invalidate()

            with ThreadPoolExecutor(max_workers=5) as pool:
                fut_map = {
                    pool.submit(sa.get_availability, tn, api_date, v1, v2, c, quota): (tn, c)
                    for tn, c in jobs
                }
                for fut in as_completed(fut_map):
                    tn, c = fut_map[fut]
                    try:
                        r = fut.result()
                        if r.get("error"):
                            status_val = "ARP" if quota == "TQ" and "ARP" in str(r["error"]) else "ERR"
                        else:
                            dates_list = r.get("dates") or []
                            sd = next((item for item in dates_list if item.get("date") == queried_dmy), None)
                            if sd is None:
                                sd = dates_list[0] if dates_list else None
                            status_val = str(sd.get("status", "ERR")) if sd else "ERR"
                    except Exception:
                        status_val = "ERR"

                    with lock:
                        if state["search_id"] != my_id:
                            return
                        state["avails"].setdefault(tn, {})[c] = status_val
                        state["done_tasks"] += 1
                        state["current_task"] = f"{tn} {BULLET} {c}"
                        state["elapsed"] = time.monotonic() - state["start_ts"]
                    _invalidate()

            with lock:
                if state["search_id"] != my_id:
                    return
                state["status_mode"] = "done"
                state["elapsed"] = time.monotonic() - state["start_ts"]
                state["status_msg"] = (
                    f"Fetching availability for {len(results)} trains ({len(all_classes)} classes) "
                    f"{BULLET} Quota: {quota}"
                )
            _invalidate()

        threading.Thread(target=worker, daemon=True).start()

    def _start_detail_fetch(train_obj, quotas_list):
        tnum = str(train_obj["train_number"])
        avail_classes = sorted(
            [c for c in (train_obj.get("classes") or []) if c not in ("GS", "2S")],
            key=lambda c: (_CLASS_ORDER.get(c, 99), c),
        )
        y, m, d = _date_tuple()
        api_date = f"{y:04d}-{m:02d}-{d:02d}"
        frm = state["last_from"]
        to = state["last_to"]

        with lock:
            state["search_id"] += 1
            my_id = state["search_id"]
            state["view"] = "detail"
            state["detail_train"] = train_obj
            state["detail_quotas"] = list(quotas_list)
            state["detail_data"] = {}
            state["detail_loading"] = True
            state["detail_error"] = ""
            state["status_mode"] = "fetching"
            state["done_tasks"] = 0
            state["total_tasks"] = len(avail_classes) * len(quotas_list)
            state["start_ts"] = time.monotonic()
            state["elapsed"] = 0.0
            state["status_msg"] = (
                f"Fetching 6-day chart for [{tnum}] ({len(avail_classes)} classes) "
                f"{BULLET} Quotas: {' '.join(quotas_list)}"
            )
        _invalidate()

        if not avail_classes:
            with lock:
                state["detail_loading"] = False
                state["detail_error"] = "No reserved classes available for this train."
                state["status_mode"] = "done"
            _invalidate()
            return

        def worker():
            results_map = {c: [None] * len(quotas_list) for c in avail_classes}
            jobs = [(c, qi, q) for c in avail_classes for qi, q in enumerate(quotas_list)]
            with ThreadPoolExecutor(max_workers=5) as pool:
                fut_map = {
                    pool.submit(sa.get_availability, tnum, api_date, frm, to, c, q): (c, qi, q)
                    for c, qi, q in jobs
                }
                for fut in as_completed(fut_map):
                    c, qi, q = fut_map[fut]
                    try:
                        res = fut.result()
                    except Exception as exc:
                        res = {"error": str(exc), "class": c, "quota": q}
                    with lock:
                        if state["search_id"] != my_id:
                            return
                        results_map[c][qi] = res
                        state["detail_data"] = {k: list(v) for k, v in results_map.items()}
                        state["done_tasks"] += 1
                        state["current_task"] = f"{tnum} {BULLET} {c}/{q}"
                        state["elapsed"] = time.monotonic() - state["start_ts"]
                    _invalidate()

            with lock:
                if state["search_id"] != my_id:
                    return
                state["detail_loading"] = False
                state["status_mode"] = "done"
                state["elapsed"] = time.monotonic() - state["start_ts"]
            _invalidate()

        threading.Thread(target=worker, daemon=True).start()

    # ── Buffers & Focusable Windows ──
    def _from_accept(buf):
        app = app_ref[0]
        if app is None:
            return True
        if _extract_code(to_buffer.text):
            _start_search()
            app.layout.focus(matrix_win)
        else:
            app.layout.focus(to_win)
        return True

    def _to_accept(buf):
        app = app_ref[0]
        if app is None:
            return True
        _start_search()
        app.layout.focus(matrix_win)
        return True

    from_buffer = Buffer(
        completer=tb.station_completer,
        complete_while_typing=True,
        multiline=False,
        accept_handler=_from_accept,
    )
    to_buffer = Buffer(
        completer=tb.station_completer,
        complete_while_typing=True,
        multiline=False,
        accept_handler=_to_accept,
    )

    from_win = Window(
        BufferControl(buffer=from_buffer),
        width=buf_w,
        height=1,
        style="class:from-input",
        dont_extend_width=True,
        dont_extend_height=True,
    )
    to_win = Window(
        BufferControl(buffer=to_buffer),
        width=buf_w,
        height=1,
        style="class:to-input",
        dont_extend_width=True,
        dont_extend_height=True,
    )

    def _focused_win():
        app = app_ref[0]
        return app.layout.current_window if app is not None else from_win

    # ── Renderers ──
    def _outer_top():
        t_lbl = f" {DEST} INDIAN RAILWAYS - TRAINS & SEAT AVAILABILITY {DEST} "
        dashes = max(0, frame_w - 2 - len(t_lbl))
        ld = dashes // 2
        rd = dashes - ld
        return FormattedText([
            ("fg:ansicyan", TL + H * ld),
            ("bold fg:ansibrightcyan", t_lbl),
            ("fg:ansicyan", H * rd + TR),
        ])

    def _outer_bottom():
        with lock:
            in_detail = state["view"] == "detail"
        if in_detail:
            b_lbl = " [1-6] Toggle Quotas | [R] Refresh | [Esc/Bksp] Back to Matrix | [Tab] Switch Panel "
        else:
            b_lbl = " [Tab] Switch Panel | [Arrows] Navigate | [Ctrl+S] Swap | [Ctrl+R] Refresh | [Enter] Search/Details | [Esc] Exit "
        b_clean = _trunc(b_lbl, frame_w - 6)
        dashes = max(0, frame_w - 2 - len(b_clean))
        ld = dashes // 2
        rd = dashes - ld
        return FormattedText([
            ("fg:ansicyan", BL + H * ld),
            ("fg:ansiwhite", b_clean),
            ("fg:ansicyan", H * rd + BR),
        ])

    def _summary_bar():
        c1 = _extract_code(from_buffer.text) or "---"
        c2 = _extract_code(to_buffer.text) or "---"
        n1 = stn_names.get(c1, "")
        n2 = stn_names.get(c2, "")
        with lock:
            y, m, d = _date_tuple()
            date_s = f"{d:02d}-{m:02d}-{y:04d}"
            quota_s = _QUOTAS[state["quota_idx"]][0]
            cnt = len(state["trains"])

        left = [
            ("bold fg:ansibrightcyan", f"[{c1}]"),
            ("bold fg:ansiyellow", f" {_trunc(n1.upper(), 16)}" if n1 else ""),
            ("fg:ansiwhite", " -> "),
            ("bold fg:ansibrightcyan", f"[{c2}]"),
            ("bold fg:ansiyellow", f" {_trunc(n2.upper(), 16)}" if n2 else ""),
        ]
        right = [
            ("fg:ansibrightblack", "[ "),
            ("bold fg:ansiyellow", date_s),
            ("fg:ansibrightblack", " ]  [ "),
            ("fg:ansiwhite", "QUOTA: "),
            ("bold fg:ansibrightcyan", quota_s),
            ("fg:ansibrightblack", " ]  [ "),
            ("bold fg:ansiyellow", f"{cnt} TRAIN" + ("" if cnt == 1 else "S") + " FOUND"),
            ("fg:ansibrightblack", " ]"),
        ]
        gap = max(1, inner_w - _line_len(left) - _line_len(right))
        row = [("fg:ansicyan", V + " ")] + _fit(left + [("", " " * gap)] + right, inner_w) + [("fg:ansicyan", " " + V)]
        return FormattedText(row)

    def _stn_border_style():
        return "bold fg:ansiyellow" if _focused_win() in (from_win, to_win) else "fg:ansicyan"

    def _stn_top():
        b_sty = _stn_border_style()
        t_sty = "bold fg:ansiyellow" if _focused_win() in (from_win, to_win) else "bold fg:ansibrightcyan"
        t_lbl = " SELECT STATIONS "
        dashes = max(0, w_stn - 2 - len(t_lbl))
        ld = dashes // 2
        rd = dashes - ld
        return FormattedText([(b_sty, TL + H * ld), (t_sty, t_lbl), (b_sty, H * rd + TR)])

    def _stn_blank():
        b_sty = _stn_border_style()
        return FormattedText([(b_sty, V), ("", " " * (w_stn - 2)), (b_sty, V)])

    def _stn_from_left():
        b_sty = _stn_border_style()
        active = _focused_win() == from_win
        lbl_sty = "bold fg:ansiyellow" if active else "fg:ansiwhite"
        brk_sty = "bold fg:ansiyellow" if active else "fg:ansibrightblack"
        return FormattedText([(b_sty, V + " "), (lbl_sty, "From: "), (brk_sty, "[")])

    def _stn_from_right():
        b_sty = _stn_border_style()
        active = _focused_win() == from_win
        brk_sty = "bold fg:ansiyellow" if active else "fg:ansibrightblack"
        return FormattedText([(brk_sty, "]"), ("", " "), (b_sty, V)])

    def _stn_to_left():
        b_sty = _stn_border_style()
        active = _focused_win() == to_win
        lbl_sty = "bold fg:ansibrightcyan" if active else "fg:ansiwhite"
        brk_sty = "bold fg:ansibrightcyan" if active else "fg:ansibrightblack"
        return FormattedText([(b_sty, V + " "), (lbl_sty, "To:   "), (brk_sty, "[")])

    def _stn_to_right():
        b_sty = _stn_border_style()
        active = _focused_win() == to_win
        brk_sty = "bold fg:ansibrightcyan" if active else "fg:ansibrightblack"
        return FormattedText([(brk_sty, "]"), ("", " "), (b_sty, V)])

    def _stn_div():
        b_sty = _stn_border_style()
        return FormattedText([(b_sty, V + " "), ("fg:ansibrightblack", H * (w_stn - 4)), (b_sty, " " + V)])

    def _stn_swap():
        b_sty = _stn_border_style()
        txt = "[Ctrl+S] Swap Stations"
        iw = w_stn - 2
        pad_l = max(0, (iw - len(txt)) // 2)
        pad_r = max(0, iw - len(txt) - pad_l)
        return FormattedText([(b_sty, V), ("fg:ansibrightblack", " " * pad_l + txt + " " * pad_r), (b_sty, V)])

    def _stn_hint():
        b_sty = _stn_border_style()
        txt = "Type code/name, Enter to search"
        iw = w_stn - 2
        clean = _trunc(txt, iw)
        pad_l = max(0, (iw - len(clean)) // 2)
        pad_r = max(0, iw - len(clean) - pad_l)
        return FormattedText([(b_sty, V), ("fg:ansibrightblack", " " * pad_l + clean + " " * pad_r), (b_sty, V)])

    def _stn_bottom():
        b_sty = _stn_border_style()
        return FormattedText([(b_sty, BL + H * (w_stn - 2) + BR)])

    def _render_date_box():
        with lock:
            y, m, day = _date_tuple()
        focused = _focused_win() == date_win
        iw = w_date - 2
        month_abbr = calendar.month_abbr[m]
        header = f"{L_ARR} {month_abbr} {y} {R_ARR}"
        h_pad = max(0, (iw - len(header)) // 2)
        cal_pad = max(0, (iw - 20) // 2)

        rows = [
            [("", " " * h_pad), ("bold fg:ansiwhite", header)],
            [("", " " * cal_pad), ("bold fg:ansicyan", "Mo Tu We Th Fr Sa Su")],
        ]
        for wk in calendar.monthcalendar(y, m):
            line = [("", " " * cal_pad)]
            for col_i, d_num in enumerate(wk):
                if col_i > 0:
                    line.append(("", " "))
                if d_num == 0:
                    line.append(("", "  "))
                elif d_num == day:
                    line.append(("bold bg:ansiyellow fg:ansiblack", f"{d_num:>2d}"))
                elif col_i == 6:
                    line.append(("fg:ansibrightblack", f"{d_num:>2d}"))
                else:
                    line.append(("fg:ansiwhite", f"{d_num:>2d}"))
            rows.append(line)
        return _lines_to_ft(_box_lines("SELECT DATE", rows, w_date, top_h, focused=focused))

    def _render_quota_box():
        with lock:
            q_idx = state["quota_idx"]
        focused = _focused_win() == quota_win
        iw = w_quota - 2
        left_w = max(16, int(iw * 0.43))
        right_w = iw - left_w

        rows = [[]]
        for r in range(3):
            line = []
            # Left column: 0, 1, 2
            l_code, l_name = _QUOTAS[r]
            l_sel = r == q_idx
            l_sty = "bold fg:ansiyellow" if l_sel else "fg:ansiwhite"
            l_pref = f" {PTR} " if l_sel else "   "
            line.append((l_sty, _trunc(f"{l_pref}{l_code} - {l_name}", left_w).ljust(left_w)))

            # Right column: 3, 4, 5
            ri = r + 3
            r_code, r_name = _QUOTAS[ri]
            r_sel = ri == q_idx
            r_sty = "bold fg:ansiyellow" if r_sel else "fg:ansiwhite"
            r_pref = f"{PTR} " if r_sel else "  "
            line.append((r_sty, _trunc(f"{r_pref}{r_code} - {r_name}", right_w).ljust(right_w)))

            rows.append(line)
            if r < 2:
                rows.append([])

        rows.append([])
        rows.append([("fg:ansibrightblack", _trunc("   [Arrows] Pick quota | [Enter] Search", iw))])
        return _lines_to_ft(_box_lines("SELECT QUOTA", rows, w_quota, top_h, focused=focused))

    def _render_telemetry_bar():
        with lock:
            mode = state["status_mode"]
            msg = state["status_msg"]
            done = state["done_tasks"]
            total = state["total_tasks"]
            cur = state["current_task"]
            elapsed = (time.monotonic() - state["start_ts"]) if mode == "fetching" and state["start_ts"] else state["elapsed"]

        if mode == "done":
            left = [("bold fg:ansigreen", f"{CHECK} Done"), ("fg:ansibrightblack", f" {BULLET} "), ("fg:ansiwhite", msg)]
        elif mode == "fetching":
            cur_txt = f" ({cur})" if cur else ""
            left = [("bold fg:ansiyellow", f"{DOT} Live{cur_txt}"), ("fg:ansibrightblack", f" {BULLET} "), ("fg:ansiwhite", msg)]
        elif mode == "error":
            left = [("bold fg:ansired", f"! {msg}")]
        elif mode == "empty":
            left = [("bold fg:ansiyellow", f"{DOT} {msg}")]
        else:
            left = [("fg:ansibrightcyan", f"{DOT} "), ("fg:ansibrightblack", msg)]

        if total > 0:
            bar_w = 18
            filled = round(bar_w * min(done, total) / total)
            bar_sty = "bold fg:ansibrightcyan" if mode == "done" else "bold fg:ansiyellow"
            right = [
                ("fg:ansibrightblack", "["),
                (bar_sty, "\u2588" * filled),
                ("fg:ansibrightblack", "\u2591" * (bar_w - filled) + "] "),
                ("fg:ansiwhite", f"({done}/{total}) {_fmt_elapsed(elapsed)}"),
            ]
        else:
            right = []

        max_left = max(10, inner_w - _line_len(right) - (2 if right else 0))
        left_fit = _fit(left, min(_line_len(left), max_left))
        gap = max(1, inner_w - _line_len(left_fit) - _line_len(right))
        row = [("fg:ansicyan", V + " ")] + _fit(left_fit + [("", " " * gap)] + right, inner_w) + [("fg:ansicyan", " " + V)]
        return FormattedText(row)

    def _render_matrix_box():
        with lock:
            view = state["view"]
            trains = list(state["trains"])
            all_classes = list(state["all_classes"])
            avails = {k: dict(v) for k, v in state["avails"].items()}
            sel_idx = state["sel_train_idx"]
            scroll = state["scroll_offset"]
            detail_train = state["detail_train"]
            detail_quotas = list(state["detail_quotas"])
            detail_data = {k: list(v) for k, v in state["detail_data"].items()}
            detail_loading = state["detail_loading"]
            detail_err = state["detail_error"]
            y, m, d = _date_tuple()
            queried_dmy = f"{d}-{m}-{y}"

        focused = _focused_win() == matrix_win
        iw = inner_w - 2
        inner_h = matrix_h - 2

        if view == "detail" and detail_train is not None:
            return _render_detail_box(
                detail_train, detail_quotas, detail_data, detail_loading, detail_err,
                queried_dmy, inner_w, matrix_h, focused,
            )

        if not trains:
            rows = [
                [],
                [("fg:ansibrightblack", "  No trains loaded yet. Enter From & To station codes above and press [Enter].")],
                [],
                [("fg:ansibrightblack", "  Tips:  Tab switches panels  |  Arrows navigate calendar & quota  |  Ctrl+S swaps stations")],
            ]
            while len(rows) < inner_h - 1:
                rows.append([])
            rows.append([
                ("bold fg:ansigreen", f"  {DOT} AVBL (Green)   "),
                ("bold fg:ansiyellow", f"{DOT} WL / RAC (Amber)   "),
                ("bold fg:ansired", f"{DOT} ERR / REGRET (Red)   "),
                ("fg:ansibrightblack", f"{DOT} {EM} Not Offered (Dim)"),
            ])
            return _lines_to_ft(_box_lines("AVAILABLE TRAINS & SEAT MATRIX", rows, inner_w, matrix_h, focused=focused))

        # Dynamic column widths spanning exact `iw`
        n_cls = len(all_classes)
        w_trn = 8
        w_dep = 7
        w_arr = 7
        w_dist = 8
        w_dur = 9
        n_divs = 2 + n_cls + 4 - 1
        fixed_no_name = w_trn + w_dep + w_arr + w_dist + w_dur + n_divs

        cls_w = 8
        if iw - fixed_no_name - n_cls * cls_w < 16:
            cls_w = 7
        if iw - fixed_no_name - n_cls * cls_w < 14:
            cls_w = 6
        w_name = max(12, iw - fixed_no_name - n_cls * cls_w)

        col_ws = [w_trn, w_name] + [cls_w] * n_cls + [w_dep, w_arr, w_dist, w_dur]
        div_sty = "fg:ansicyan"

        def _row_line(cells, styles):
            out = []
            for idx, (txt, sty) in enumerate(zip(cells, styles)):
                if idx > 0:
                    out.append((div_sty, V))
                cw = col_ws[idx]
                s_clean = _trunc(txt, max(1, cw - 2))
                if idx == 1:
                    formatted = " " + s_clean.ljust(cw - 2) + " "
                else:
                    formatted = s_clean.center(cw)
                out.append((sty, formatted))
            return out

        def _rule():
            out = []
            for idx, cw in enumerate(col_ws):
                if idx > 0:
                    out.append((div_sty, CROSS))
                out.append((div_sty, H * cw))
            return out

        hdr_cells = ["TRAIN", "NAME"] + all_classes + ["DEP", "ARR", "DIST", "DUR"]
        hdr_styles = ["bold fg:ansiwhite"] * len(hdr_cells)
        rows = [_row_line(hdr_cells, hdr_styles), _rule()]

        # Reserve 2 rows at bottom for rule + legend
        max_data_rows = max(1, inner_h - 4)
        sel_idx = max(0, min(sel_idx, len(trains) - 1))
        if sel_idx < scroll:
            scroll = sel_idx
        elif sel_idx >= scroll + max_data_rows:
            scroll = sel_idx - max_data_rows + 1
        with lock:
            state["sel_train_idx"] = sel_idx
            state["scroll_offset"] = scroll

        visible_trains = trains[scroll:scroll + max_data_rows]
        for offset, t in enumerate(visible_trains):
            real_idx = scroll + offset
            is_sel = focused and (real_idx == sel_idx)
            tn = str(t["train_number"])
            tname = str(t["train_name"]).upper()
            dep_s = _extract_time(t.get("from_departure"), t.get("from_arrival"))
            arr_s = _extract_time(t.get("to_arrival"), t.get("to_departure"))
            dist_s = "{} km".format(t.get("distance_km", 0))
            dur_s = str(t.get("duration") or EM)

            trn_cell = f"{PTR}{tn}" if is_sel else tn
            cells = [trn_cell, tname]
            styles = [
                "bold fg:ansiyellow" if is_sel else "bold fg:ansibrightcyan",
                "bold fg:ansiyellow" if is_sel else "bold fg:ansiwhite",
            ]
            t_classes = set(t.get("classes") or [])
            for c in all_classes:
                if c not in t_classes:
                    cells.append(EM)
                    styles.append("fg:ansibrightblack")
                else:
                    val = str(avails.get(tn, {}).get(c, EM) or EM)
                    cells.append(val)
                    styles.append(_status_pt_style(val))
            cells.extend([dep_s, arr_s, dist_s, dur_s])
            styles.extend(["fg:ansiwhite"] * 4)
            rows.append(_row_line(cells, styles))

        while len(rows) < inner_h - 2:
            rows.append([])

        rows.append([(div_sty, H * iw)])
        scroll_hint = f"  [{scroll + 1}-{min(len(trains), scroll + max_data_rows)}/{len(trains)}]" if len(trains) > max_data_rows else ""
        rows.append([
            ("bold fg:ansigreen", f"  {DOT} AVBL (Green)   "),
            ("bold fg:ansiyellow", f"{DOT} WL / RAC (Amber)   "),
            ("bold fg:ansired", f"{DOT} ERR / REGRET (Red)   "),
            ("fg:ansibrightblack", f"{DOT} {EM} Not Offered   "),
            ("fg:ansibrightcyan", "[Enter] 6-Day Chart" + scroll_hint),
        ])

        title = f"AVAILABLE TRAINS & SEAT MATRIX ({len(trains)})"
        return _lines_to_ft(_box_lines(title, rows, inner_w, matrix_h, focused=focused))

    def _render_detail_box(train_obj, quotas_list, detail_data, loading, err_msg, queried_dmy, width, height, focused):
        iw = width - 2
        inner_h = height - 2
        div_sty = "fg:ansicyan"
        tnum = str(train_obj["train_number"])
        tname = str(train_obj["train_name"]).upper()
        title = f"6-DAY AVAILABILITY: [{tnum}] {tname}"

        if err_msg:
            rows = [[], [("bold fg:ansired", f"  {err_msg}")]]
            return _lines_to_ft(_box_lines(title, rows, width, height, focused=focused))

        # Discover canonical date headers from first non-empty response
        canon = []
        for cq in detail_data.values():
            for qr in cq:
                if qr and qr.get("dates"):
                    all_d = qr["dates"]
                    idx = next((i for i, item in enumerate(all_d) if item.get("date") == queried_dmy), 0)
                    canon = all_d[idx:idx + 6]
                    break
            if canon:
                break

        hdrs = [str(d.get("date_label") or d.get("date") or "")[:6] for d in canon]
        if not hdrs:
            hdrs = [f"Day {i + 1}" for i in range(6)]
        n_days = len(hdrs)

        w_cls = 7
        w_qta = 7
        w_fare = 9
        n_divs = 2 + n_days + 1 - 1
        w_day = max(8, (iw - w_cls - w_qta - w_fare - n_divs) // n_days)
        col_ws = [w_cls, w_qta] + [w_day] * n_days + [w_fare]
        # Absorb remainder into fare column
        rem = iw - sum(col_ws) - n_divs
        if rem > 0:
            col_ws[-1] += rem

        def _row_line(cells, styles):
            out = []
            for idx, (txt, sty) in enumerate(zip(cells, styles)):
                if idx > 0:
                    out.append((div_sty, V))
                cw = col_ws[idx]
                out.append((sty, _trunc(txt, max(1, cw - 2)).center(cw)))
            return out

        def _rule():
            out = []
            for idx, cw in enumerate(col_ws):
                if idx > 0:
                    out.append((div_sty, CROSS))
                out.append((div_sty, H * cw))
            return out

        rows = [
            _row_line(["CLASS", "QUOTA"] + hdrs + ["FARE"], ["bold fg:ansiwhite"] * (n_days + 3)),
            _rule(),
        ]

        sorted_cls = sorted(detail_data.keys(), key=lambda c: (_CLASS_ORDER.get(c, 99), c))
        max_rows = max(1, inner_h - 4)
        for cls_c in sorted_cls:
            cq = detail_data[cls_c]
            for qi, q_code in enumerate(quotas_list):
                if len(rows) - 2 >= max_rows:
                    break
                qr = cq[qi] if qi < len(cq) else None
                cls_lbl = cls_c if qi == 0 else ""
                if qr is None:
                    cells = [cls_lbl, q_code] + ["..."] * n_days + [EM]
                    styles = ["bold fg:ansibrightcyan", "fg:ansiyellow"] + ["fg:ansibrightblack"] * (n_days + 1)
                elif qr.get("error"):
                    err_s = "ARP" if q_code == "TQ" and "ARP" in str(qr["error"]) else "ERR"
                    cells = [cls_lbl, q_code] + [err_s] * n_days + [EM]
                    styles = ["bold fg:ansibrightcyan", "fg:ansiyellow"] + [_status_pt_style(err_s)] * n_days + ["fg:ansibrightblack"]
                else:
                    dmap = {str(d.get("date", "")): str(d.get("status", EM)) for d in (qr.get("dates") or [])}
                    c_dates = [str(d.get("date", "")) for d in canon]
                    day_vals = [dmap.get(cd, EM) for cd in c_dates] if c_dates else [EM] * n_days
                    while len(day_vals) < n_days:
                        day_vals.append(EM)
                    first_fare = (qr.get("dates") or [{}])[0].get("total_fare", 0)
                    fare_s = f"{RS}{int(first_fare):,}" if first_fare else EM
                    cells = [cls_lbl, q_code] + day_vals[:n_days] + [fare_s]
                    styles = (
                        ["bold fg:ansibrightcyan", "fg:ansiyellow"]
                        + [_status_pt_style(v) for v in day_vals[:n_days]]
                        + ["bold fg:ansiwhite"]
                    )
                rows.append(_row_line(cells, styles))

        if loading and not sorted_cls:
            rows.append([("bold fg:ansiyellow", "  Loading 6-day availability...")])

        while len(rows) < inner_h - 2:
            rows.append([])

        rows.append([(div_sty, H * iw)])
        q_toggle = []
        q_toggle.append(("fg:ansibrightblack", "  Quotas: "))
        for idx, (qc, _) in enumerate(_QUOTAS):
            active = qc in quotas_list
            q_toggle.append(("bold fg:ansiyellow" if active else "fg:ansibrightblack", f"[{idx + 1}:{qc}] "))
        q_toggle.append(("fg:ansibrightcyan", "  [Esc/Bksp] Back"))
        rows.append(q_toggle)
        return _lines_to_ft(_box_lines(title, rows, width, height, focused=focused))

    date_win = Window(
        FormattedTextControl(_render_date_box, focusable=True, show_cursor=False),
        width=w_date,
        height=top_h,
        dont_extend_width=True,
        dont_extend_height=True,
    )
    quota_win = Window(
        FormattedTextControl(_render_quota_box, focusable=True, show_cursor=False),
        width=w_quota,
        height=top_h,
        dont_extend_width=True,
        dont_extend_height=True,
    )
    matrix_win = Window(
        FormattedTextControl(_render_matrix_box, focusable=True, show_cursor=False),
        width=inner_w,
        height=matrix_h,
        dont_extend_width=True,
        dont_extend_height=True,
    )

    stations_box = HSplit([
        Window(FormattedTextControl(_stn_top, show_cursor=False), width=w_stn, height=1, dont_extend_width=True, dont_extend_height=True),
        Window(FormattedTextControl(_stn_blank, show_cursor=False), width=w_stn, height=1, dont_extend_width=True, dont_extend_height=True),
        VSplit([
            Window(FormattedTextControl(_stn_from_left, show_cursor=False), width=9, height=1, dont_extend_width=True, dont_extend_height=True),
            from_win,
            Window(FormattedTextControl(_stn_from_right, show_cursor=False), width=3, height=1, dont_extend_width=True, dont_extend_height=True),
        ]),
        Window(FormattedTextControl(_stn_blank, show_cursor=False), width=w_stn, height=1, dont_extend_width=True, dont_extend_height=True),
        VSplit([
            Window(FormattedTextControl(_stn_to_left, show_cursor=False), width=9, height=1, dont_extend_width=True, dont_extend_height=True),
            to_win,
            Window(FormattedTextControl(_stn_to_right, show_cursor=False), width=3, height=1, dont_extend_width=True, dont_extend_height=True),
        ]),
        Window(FormattedTextControl(_stn_blank, show_cursor=False), width=w_stn, height=1, dont_extend_width=True, dont_extend_height=True),
        Window(FormattedTextControl(_stn_div, show_cursor=False), width=w_stn, height=1, dont_extend_width=True, dont_extend_height=True),
        Window(FormattedTextControl(_stn_swap, show_cursor=False), width=w_stn, height=1, dont_extend_width=True, dont_extend_height=True),
        Window(FormattedTextControl(_stn_hint, show_cursor=False), width=w_stn, height=1, dont_extend_width=True, dont_extend_height=True),
        Window(FormattedTextControl(_stn_bottom, show_cursor=False), width=w_stn, height=1, dont_extend_width=True, dont_extend_height=True),
    ])

    def _side_rail(text, h_lines):
        ft = FormattedText([("fg:ansicyan", text + "\n")] * (h_lines - 1) + [("fg:ansicyan", text)])
        return Window(FormattedTextControl(ft, show_cursor=False), width=2, height=h_lines, dont_extend_width=True, dont_extend_height=True)

    def _gap_col(h_lines):
        ft = FormattedText([("", " \n")] * (h_lines - 1) + [("", " ")])
        return Window(FormattedTextControl(ft, show_cursor=False), width=1, height=h_lines, dont_extend_width=True, dont_extend_height=True)

    body = HSplit([
        Window(FormattedTextControl(_outer_top, show_cursor=False), width=frame_w, height=1, dont_extend_width=True, dont_extend_height=True),
        Window(FormattedTextControl(_summary_bar, show_cursor=False), width=frame_w, height=1, dont_extend_width=True, dont_extend_height=True),
        VSplit([
            _side_rail(V + " ", top_h),
            stations_box,
            _gap_col(top_h),
            date_win,
            _gap_col(top_h),
            quota_win,
            _side_rail(" " + V, top_h),
        ]),
        Window(FormattedTextControl(_render_telemetry_bar, show_cursor=False), width=frame_w, height=1, dont_extend_width=True, dont_extend_height=True),
        VSplit([
            _side_rail(V + " ", matrix_h),
            matrix_win,
            _side_rail(" " + V, matrix_h),
        ]),
        Window(FormattedTextControl(_outer_bottom, show_cursor=False), width=frame_w, height=1, dont_extend_width=True, dont_extend_height=True),
    ])

    root = FloatContainer(
        content=body,
        floats=[Float(xcursor=True, ycursor=True, content=CompletionsMenu(max_height=7))],
    )

    focus_ring = [from_win, to_win, date_win, quota_win, matrix_win]

    @Condition
    def not_in_text():
        return _focused_win() not in (from_win, to_win)

    @Condition
    def in_text():
        return _focused_win() in (from_win, to_win)

    @Condition
    def in_date():
        return _focused_win() == date_win

    @Condition
    def in_quota():
        return _focused_win() == quota_win

    @Condition
    def in_matrix():
        return _focused_win() == matrix_win

    def _shift_date(days):
        with lock:
            y, m, d = _date_tuple()
            nd = _dt.fromordinal(max(1, _dt(y, m, d).toordinal() + days))
            state["year"], state["month"], state["day"] = nd.year, nd.month, nd.day

    def _shift_month(delta):
        with lock:
            m = state["month"] + delta
            y = state["year"]
            while m < 1:
                m += 12
                y -= 1
            while m > 12:
                m -= 12
                y += 1
            dpm = calendar.monthrange(y, m)[1]
            state["year"], state["month"], state["day"] = y, m, min(state["day"], dpm)

    def _do_swap():
        from_buffer.text, to_buffer.text = to_buffer.text, from_buffer.text
        from_buffer.cursor_position = len(from_buffer.text)
        to_buffer.cursor_position = len(to_buffer.text)
        if _extract_code(from_buffer.text) and _extract_code(to_buffer.text):
            _start_search()

    kb = KeyBindings()

    @kb.add("tab")
    def _(e):
        cur = e.app.layout.current_window
        if cur in (from_win, to_win):
            buf = e.app.current_buffer
            if buf.complete_state:
                if buf.complete_state.current_completion:
                    buf.apply_completion(buf.complete_state.current_completion)
                else:
                    buf.cancel_completion()
        idx = focus_ring.index(cur) if cur in focus_ring else 0
        e.app.layout.focus(focus_ring[(idx + 1) % len(focus_ring)])

    @kb.add("s-tab")
    def _(e):
        cur = e.app.layout.current_window
        idx = focus_ring.index(cur) if cur in focus_ring else 0
        e.app.layout.focus(focus_ring[(idx - 1) % len(focus_ring)])

    @kb.add("enter", filter=in_text)
    def _(e):
        buf = e.app.current_buffer
        if buf.complete_state and buf.complete_state.current_completion:
            buf.apply_completion(buf.complete_state.current_completion)
        elif buf.complete_state:
            buf.cancel_completion()
        buf.validate_and_handle()

    @kb.add("enter", filter=in_date)
    @kb.add("enter", filter=in_quota)
    def _(e):
        _start_search()
        e.app.layout.focus(matrix_win)

    @kb.add("enter", filter=in_matrix)
    def _(e):
        with lock:
            if state["view"] == "detail":
                return
            trains = state["trains"]
            idx = state["sel_train_idx"]
            quota = _QUOTAS[state["quota_idx"]][0]
        if trains and 0 <= idx < len(trains):
            _start_detail_fetch(trains[idx], [quota])
        else:
            _start_search()

    # Date navigation
    @kb.add("left", filter=in_date)
    def _(e):
        _shift_date(-1)
        e.app.invalidate()

    @kb.add("right", filter=in_date)
    def _(e):
        _shift_date(1)
        e.app.invalidate()

    @kb.add("up", filter=in_date)
    def _(e):
        _shift_date(-7)
        e.app.invalidate()

    @kb.add("down", filter=in_date)
    def _(e):
        _shift_date(7)
        e.app.invalidate()

    @kb.add("[", filter=in_date)
    @kb.add("pageup", filter=in_date)
    @kb.add("c-left", filter=in_date)
    def _(e):
        _shift_month(-1)
        e.app.invalidate()

    @kb.add("]", filter=in_date)
    @kb.add("pagedown", filter=in_date)
    @kb.add("c-right", filter=in_date)
    def _(e):
        _shift_month(1)
        e.app.invalidate()

    @kb.add("t", filter=in_date)
    @kb.add("T", filter=in_date)
    def _(e):
        n = _dt.now()
        with lock:
            state["year"], state["month"], state["day"] = n.year, n.month, n.day
        e.app.invalidate()

    # Quota 2-column grid navigation (0..2 left col, 3..5 right col)
    @kb.add("up", filter=in_quota)
    def _(e):
        with lock:
            col, row = divmod(state["quota_idx"], 3)
            state["quota_idx"] = col * 3 + (row - 1) % 3
        e.app.invalidate()

    @kb.add("down", filter=in_quota)
    def _(e):
        with lock:
            col, row = divmod(state["quota_idx"], 3)
            state["quota_idx"] = col * 3 + (row + 1) % 3
        e.app.invalidate()

    @kb.add("left", filter=in_quota)
    @kb.add("right", filter=in_quota)
    def _(e):
        with lock:
            col, row = divmod(state["quota_idx"], 3)
            state["quota_idx"] = (1 - col) * 3 + row
        e.app.invalidate()

    # Matrix row selection
    @kb.add("up", filter=in_matrix)
    def _(e):
        with lock:
            if state["view"] == "matrix" and state["trains"]:
                state["sel_train_idx"] = (state["sel_train_idx"] - 1) % len(state["trains"])
        e.app.invalidate()

    @kb.add("down", filter=in_matrix)
    def _(e):
        with lock:
            if state["view"] == "matrix" and state["trains"]:
                state["sel_train_idx"] = (state["sel_train_idx"] + 1) % len(state["trains"])
        e.app.invalidate()

    # Detail view quota toggles (keys 1-6)
    for _qi in range(len(_QUOTAS)):
        @kb.add(str(_qi + 1), filter=not_in_text)
        def _(e, qi=_qi):
            with lock:
                if state["view"] != "detail" or state["detail_train"] is None:
                    return
                q_code = _QUOTAS[qi][0]
                cur_q = list(state["detail_quotas"])
                if q_code in cur_q and len(cur_q) > 1:
                    cur_q.remove(q_code)
                elif q_code not in cur_q:
                    cur_q.append(q_code)
                train_obj = state["detail_train"]
            _start_detail_fetch(train_obj, cur_q)

    # Swap & Refresh
    @kb.add("c-s")
    def _(e):
        _do_swap()
        e.app.invalidate()

    @kb.add("s", filter=not_in_text)
    @kb.add("S", filter=not_in_text)
    def _(e):
        _do_swap()
        e.app.invalidate()

    @kb.add("c-r")
    def _(e):
        with lock:
            in_detail = state["view"] == "detail" and state["detail_train"] is not None
            dt_obj = state["detail_train"]
            dq = list(state["detail_quotas"])
        if in_detail and dt_obj is not None:
            _start_detail_fetch(dt_obj, dq)
        else:
            _start_search()

    @kb.add("r", filter=not_in_text)
    @kb.add("R", filter=not_in_text)
    def _(e):
        with lock:
            in_detail = state["view"] == "detail" and state["detail_train"] is not None
            dt_obj = state["detail_train"]
            dq = list(state["detail_quotas"])
        if in_detail and dt_obj is not None:
            _start_detail_fetch(dt_obj, dq)
        else:
            _start_search()

    @kb.add("backspace", filter=not_in_text)
    def _(e):
        with lock:
            if state["view"] == "detail":
                state["view"] = "matrix"
        e.app.invalidate()

    @kb.add("escape")
    def _(e):
        cur = e.app.layout.current_window
        if cur in (from_win, to_win):
            buf = e.app.current_buffer
            if buf.complete_state:
                buf.cancel_completion()
                return
        with lock:
            if state["view"] == "detail":
                state["view"] = "matrix"
                e.app.invalidate()
                return
            state["search_id"] += 1
        e.app.exit()

    @kb.add("q", filter=not_in_text)
    @kb.add("Q", filter=not_in_text)
    @kb.add("c-c")
    def _(e):
        with lock:
            state["search_id"] += 1
        e.app.exit()

    style = Style.from_dict({
        "from-input": "bold fg:ansiyellow",
        "to-input": "bold fg:ansibrightcyan",
        "completion-menu": "bg:ansiblack fg:ansiwhite",
        "completion-menu.completion": "bg:ansiblack fg:ansiwhite",
        "completion-menu.completion.current": "bg:ansicyan fg:ansiblack bold",
        "scrollbar.background": "bg:ansibrightblack",
        "scrollbar.button": "bg:ansicyan",
    })

    app = Application(
        layout=Layout(root, focused_element=from_win),
        key_bindings=kb,
        style=style,
        full_screen=True,
        output=output,
    )
    app_ref[0] = app

    try:
        app.run()
    except (KeyboardInterrupt, EOFError):
        with lock:
            state["search_id"] += 1

    if state["trains"]:
        _print_final_matrix(state, stn_names)