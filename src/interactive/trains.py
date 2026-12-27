import calendar
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime as _dt, timedelta
from typing import Any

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

from src.display.alternate_seats import print_alternate_results
from src.services.alternate_seats import (
    AlternateOption,
    AlternateScanResult,
    AlternateSeatFinder,
    classify_status,
    format_pool_status,
)
from src.services.seat_availability import SeatAvailability
from src.services.train_between import TrainsBetweenStations, _duration_str, format_run_days
from src.services.tui_kit import safe_invalidate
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
    ("SS", "Lower Berth / Sr. Citizen"),
    ("PH", "Physically Handicapped"),
    ("DP", "Duty Pass"),
]

_CLASS_ORDER = {
    "1A": 0, "EA": 1, "EC": 2, "EV": 3, "2A": 4, "FC": 5,
    "3A": 6, "3E": 7, "CC": 8, "SL": 9, "2S": 10, "GS": 11,
}

_WL_PREFIXES = ("WL", "GNWL", "RLWL", "PQWL", "TQWL", "RSWL", "CKWL", "RQWL", "DPWL", "RLGN", "GNRS")
_MAX_CONN_WL = 10  # Keep connections only when both legs are AVBL, RAC, or WL < 10 (1..9)

_ALT_FILTERS = ("all", "upstream", "mid_split", "extended_dest", "nearby_dest")
_ALT_STRATEGY_META = {
    "upstream": ("UPSTREAM", "bold fg:ansibrightcyan"),
    "mid_split": ("MID-SPLIT", "bold fg:ansimagenta"),
    "extended_dest": ("EXT-DEST", "bold fg:ansiblue"),
    "nearby_dest": ("NEAR-HUB", "bold fg:ansigreen"),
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


def _strip_cls_prefix(s: str) -> str:
    """Extract status portion from '3A:AVBL 14' -> 'AVBL 14'."""
    if ":" in s:
        return s.split(":", 1)[1].strip()
    return s.strip()


def _single_pt_style(s: str) -> str:
    st = _strip_cls_prefix(s)
    if st in ("ERR", "REGRET", "CANCELLED", "DEPARTED", "NOT RUN"):
        return "bold fg:ansired"
    if st in ("ARP", "CHARTED"):
        return "bold fg:ansimagenta"
    if st in (EM, "-", "...", "NO DIRECT"):
        return "fg:ansibrightblack"
    if st.startswith("RAC") or st.startswith(_WL_PREFIXES):
        return "bold fg:ansiyellow"
    if st.startswith("CURR"):
        return "bold fg:ansibrightcyan"
    if st.startswith(("AVBL", "AVAILABLE")):
        return "bold fg:ansigreen"
    return "fg:ansiwhite"


def _status_pt_style(text):
    s = str(text or "").strip().upper()
    if "+" in s:
        styles = [_single_pt_style(p.strip()) for p in s.split("+")]
        for prio in ("bold fg:ansired", "bold fg:ansiyellow", "bold fg:ansibrightcyan", "bold fg:ansigreen"):
            if prio in styles:
                return prio
        return "fg:ansiwhite"
    return _single_pt_style(s)


def _single_rich_style(s: str) -> str:
    st = _strip_cls_prefix(s)
    if st in ("ERR", "REGRET", "CANCELLED", "DEPARTED", "NOT RUN"):
        return "bold red"
    if st in ("ARP", "CHARTED"):
        return "bold magenta"
    if st in (EM, "-", "...", "NO DIRECT"):
        return "dim"
    if st.startswith("RAC") or st.startswith(_WL_PREFIXES):
        return "bold yellow"
    if st.startswith("CURR"):
        return "bold bright_cyan"
    if st.startswith(("AVBL", "AVAILABLE")):
        return "bold green"
    return "white"


def _status_rich_style(text):
    s = str(text or "").strip().upper()
    if "+" in s:
        styles = [_single_rich_style(p.strip()) for p in s.split("+")]
        for prio in ("bold red", "bold yellow", "bold bright_cyan", "bold green"):
            if prio in styles:
                return prio
        return "white"
    return _single_rich_style(s)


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


def _fmt_layover(mins: int) -> str:
    m_tot = max(0, int(mins))
    h, m = divmod(m_tot, 60)
    return f"{h}h {m:02d}m" if h else f"{m}m"


def _conn_key(conn: dict) -> str:
    return f"{conn['leg1']['train_number']}|{conn['hub']}|{conn['leg2']['train_number']}"


def _conn_leg2_date(conn: dict, journey_dt: date) -> date:
    dep_abs = int(conn.get("dep_abs") or 0)
    l2_dep_abs = int(conn.get("leg2_dep_abs") or dep_abs)
    day_offset = max(0, (l2_dep_abs // 1440) - (dep_abs // 1440))
    return journey_dt + timedelta(days=day_offset)


def _has_direct_avbl(trains: list[dict]) -> bool:
    """True if at least one direct train has confirmed AVBL / CURR AVBL seats."""
    for t in trains or []:
        avail_map = t.get("availability") or {}
        for cls_c, entry in avail_map.items():
            if cls_c == "GS" or not isinstance(entry, dict):
                continue
            tier, _, _ = classify_status(
                str(entry.get("status") or ""),
                str(entry.get("raw_status") or ""),
            )
            if tier == 0:
                return True
    return False


def _is_viable_conn_rank(rank: tuple[int, int, str]) -> bool:
    """Allow only Confirmed (AVBL/CURR), RAC, or WL strictly below 10."""
    tier, num, _pool = rank
    if tier in (0, 1):
        return True
    if tier in (2, 3, 4):
        return 0 < num < _MAX_CONN_WL
    return False


def _summarize_leg_live(leg_info: dict | None, cls_filter: str | None) -> tuple[str, tuple[int, int, str]]:
    """Pick the best display string & rank tuple for one connection leg."""
    if leg_info is None:
        return "...", (6, 99999, "LOADING")
    if leg_info.get("error"):
        return "ERR", (5, 99999, "ERR")
    if leg_info.get("ran") is False:
        return "NOT RUN", (5, 99999, "NOT RUN")
    avail: dict[str, dict] = leg_info.get("avail") or {}
    if not avail:
        return EM, (5, 99999, "NONE")

    if cls_filter:
        entry = avail.get(cls_filter)
        if not entry:
            return EM, (5, 99999, "NONE")
        return str(entry["status"]), entry["rank"]

    best_cls = None
    best_entry = None
    for cls_c in sorted(avail.keys(), key=lambda c: (_CLASS_ORDER.get(c, 99), c)):
        entry = avail[cls_c]
        if best_entry is None or entry["rank"] < best_entry["rank"]:
            best_cls = cls_c
            best_entry = entry
    if best_entry is None or best_cls is None:
        return EM, (5, 99999, "NONE")
    return f"{best_cls}:{best_entry['status']}", best_entry["rank"]


def _viable_connections(
    conns: list[dict],
    conn_live: dict[str, dict],
    cls_filter: str | None = None,
) -> list[dict]:
    """Return only connections where BOTH legs run and have AVBL / RAC / WL < 10."""
    out: list[dict] = []
    for c in conns:
        entry = conn_live.get(_conn_key(c))
        if not entry:
            continue
        l1, l2 = entry.get("leg1"), entry.get("leg2")
        if not l1 or not l2:
            continue
        if not (l1.get("ran") and l2.get("ran")):
            continue
        _, r1 = _summarize_leg_live(l1, cls_filter)
        _, r2 = _summarize_leg_live(l2, cls_filter)
        if _is_viable_conn_rank(r1) and _is_viable_conn_rank(r2):
            out.append(c)
    return out


def _viable_conn_classes(conns: list[dict], conn_live: dict[str, dict]) -> list[str]:
    """Classes where at least one connection is viable on BOTH legs."""
    classes: set[str] = set()
    for c in conns:
        entry = conn_live.get(_conn_key(c))
        if not entry:
            continue
        l1, l2 = entry.get("leg1"), entry.get("leg2")
        if not l1 or not l2 or not (l1.get("ran") and l2.get("ran")):
            continue
        a1 = l1.get("avail") or {}
        a2 = l2.get("avail") or {}
        for cls_c in set(a1.keys()) & set(a2.keys()):
            if _is_viable_conn_rank(a1[cls_c]["rank"]) and _is_viable_conn_rank(a2[cls_c]["rank"]):
                classes.add(cls_c)
    return sorted(classes, key=lambda x: (_CLASS_ORDER.get(x, 99), x))


def _format_leg_classes_line(leg_info: dict | None) -> list[tuple[str, str]]:
    """Show only viable (AVBL / RAC / WL < 10) classes in the inspector."""
    if leg_info is None:
        return [("fg:ansibrightblack", "loading live seats...")]
    if leg_info.get("error"):
        return [("bold fg:ansired", f"probe error: {leg_info['error']}")]
    if leg_info.get("ran") is False:
        return [("bold fg:ansired", "does not run on this date")]
    avail: dict[str, dict] = leg_info.get("avail") or {}
    parts: list[tuple[str, str]] = []
    for cls_c in sorted(avail.keys(), key=lambda c: (_CLASS_ORDER.get(c, 99), c)):
        entry = avail[cls_c]
        if not _is_viable_conn_rank(entry["rank"]):
            continue
        st = str(entry["status"])
        fare = int(entry.get("fare") or 0)
        fare_s = f" {RS}{fare:,}" if fare else ""
        parts.append(("bold fg:ansibrightcyan", f"{cls_c}:"))
        parts.append((_status_pt_style(st), f"{st}"))
        if fare_s:
            parts.append(("fg:ansibrightblack", fare_s))
        parts.append(("", "  "))
    return parts or [("fg:ansibrightblack", "no AVBL / RAC / WL<10 classes")]


def _print_final_matrix(state, stn_names):
    results = state["trains"]
    direct_has_avbl = bool(state.get("direct_has_avbl"))
    conn_forced = bool(state.get("conn_forced"))
    conn_live = state.get("conn_live") or {}
    show_conns = (not direct_has_avbl) or conn_forced
    viable_conns = _viable_connections(state.get("connections") or [], conn_live) if show_conns else []
    all_classes = state["all_classes"]
    avails = state["avails"]
    frm = state["last_from"]
    to = state["last_to"]
    date_label = state["last_date_label"]
    quota = state["last_quota"]
    if not results and not viable_conns:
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
    count_tag = (
        f"[ {len(results)} DIRECT | {len(viable_conns)} VIABLE 1-HOP ]"
        if viable_conns
        else f"[ {len(results)} DIRECT TRAINS ]"
    )
    top_strip.append(
        f"    [ {date_label} ]  [ QUOTA: {quota} ]  {count_tag}",
        style="bright_white",
    )

    tbl = None
    if results:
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
        tbl.add_column("RUNS", justify="center", no_wrap=True)

        for t in results:
            tn = str(t["train_number"])
            tname = _trunc(str(t["train_name"]).upper(), 24)
            dep_s = _extract_time(t.get("from_departure"), t.get("from_arrival"))
            arr_s = _extract_time(t.get("to_arrival"), t.get("to_departure"))
            dist_s = "{} km".format(t.get("distance_km", 0))
            dur_s = str(t.get("duration") or EM)

            row_cells: list[str | Text] = [tn, tname]
            t_classes = set(t.get("classes") or [])
            for cls_c in all_classes:
                if cls_c not in t_classes:
                    row_cells.append(Text(EM, style="dim"))
                else:
                    st = str(avails.get(tn, {}).get(cls_c, EM) or EM)
                    row_cells.append(Text(st, style=_status_rich_style(st)))
            runs_s = format_run_days(t.get("run_days")) or EM
            row_cells.extend([dep_s, arr_s, dist_s, dur_s, Text(runs_s, style="dim" if runs_s == EM else "bright_white")])
            tbl.add_row(*row_cells)

    legend = Text("  ")
    legend.append(f"{DOT} AVBL (Green)   ", style="bold green")
    legend.append(f"{DOT} WL / RAC (Amber)   ", style="bold yellow")
    legend.append(f"{DOT} ERR / REGRET (Red)   ", style="bold red")
    legend.append(f"{DOT} {EM} Not Offered (Dim)", style="dim")

    conn_panel = None
    if viable_conns:
        ctbl = Table(
            box=_INNER_BOX, show_header=True, expand=True, padding=(0, 1),
            header_style="bold bright_white", border_style="dim cyan",
        )
        ctbl.add_column("LEG 1", style="bold bright_cyan", no_wrap=True)
        ctbl.add_column("L1 SEAT", justify="center", no_wrap=True)
        ctbl.add_column("CHANGE AT", style="bold white", no_wrap=True)
        ctbl.add_column("LEG 2", style="bold bright_cyan", no_wrap=True)
        ctbl.add_column("L2 SEAT", justify="center", no_wrap=True)
        ctbl.add_column("LAYOVER", justify="right", no_wrap=True)
        ctbl.add_column("TOTAL", justify="right", no_wrap=True)
        for c in viable_conns:
            l1, l2 = c["leg1"], c["leg2"]
            live_entry = conn_live.get(_conn_key(c)) or {}
            s1, _ = _summarize_leg_live(live_entry.get("leg1"), None)
            s2, _ = _summarize_leg_live(live_entry.get("leg2"), None)
            ctbl.add_row(
                f"{l1['train_number']} {str(l1['train_name']).upper()[:16]}",
                Text(s1, style=_status_rich_style(s1)),
                f"{c['hub_name'][:14]} ({c['hub']})",
                f"{l2['train_number']} {str(l2['train_name']).upper()[:16]}",
                Text(s2, style=_status_rich_style(s2)),
                _fmt_layover(c["layover_mins"]),
                _duration_str(c["dep_abs"], c["arr_abs"]) or EM,
            )
        conn_panel = Panel(
            ctbl, box=ROUNDED,
            title=Text(
                f" {DEST} 1-CONNECTION OPTIONS — AVBL / RAC / WL<{_MAX_CONN_WL} ({len(viable_conns)}) {DEST} ",
                style="bold bright_cyan",
            ),
            border_style="cyan", padding=(0, 1),
        )

    @render_group()
    def content():
        yield top_strip
        if tbl is not None:
            yield Text("")
            yield tbl
            yield Text("")
            yield legend
        if conn_panel is not None:
            yield Text("")
            yield conn_panel

    title = Text(f" {DEST} INDIAN RAILWAYS - TRAINS & SEAT AVAILABILITY {DEST} ", style="bold bright_cyan")
    _rich_console.print()
    _rich_console.print(Panel(content(), box=ROUNDED, title=title, border_style="cyan", padding=(0, 1)))


def interactive_trains():
    tb = TrainsBetweenStations()
    _ = tb.cat_lookup  # Warm lookup once before background threads access tb
    sa = SeatAvailability()
    alt_finder = AlternateSeatFinder(seat_availability=sa, trains_between=tb)
    output = _make_output()

    # Build quick code -> station name lookup from the local station index
    stn_names = {}
    for entry in tb.station_list:
        if " - " in entry:
            code, name = entry.split(" - ", 1)
            stn_names[code.strip().upper()] = name.strip()

    now = _dt.now()
    lock = threading.Lock()
    tb_lock = threading.Lock()
    state: dict[str, Any] = {
        "year": now.year,
        "month": now.month,
        "day": now.day,
        "quota_idx": 0,
        "trains": [],
        "direct_has_avbl": False,
        "all_classes": [],
        "avails": {},           # {train_no: {cls: status_str}}
        "sel_train_idx": 0,
        "scroll_offset": 0,
        "view": "matrix",       # "matrix" | "detail" | "alternates" | "connections"
        "detail_train": None,
        "detail_quotas": ["GN"],
        "detail_data": {},      # {cls: [qr_per_quota]}
        "detail_loading": False,
        "detail_error": "",
        "alt_scan": None,       # AlternateScanResult | None
        "alt_loading": False,
        "alt_scope": "",        # train_number or "" for all WL trains
        "alt_filter_idx": 0,
        "alt_sel_idx": 0,
        "alt_scroll": 0,
        "connections": [],      # raw candidate connections from tb.find_connections()
        "conn_loading_offline": False,
        "conn_live": {},        # {conn_key: {"leg1": {...}, "leg2": {...}, "leg1_date": date, "leg2_date": date}}
        "conn_live_loading": False,
        "conn_live_done": False,
        "conn_forced": False,   # True only if user manually overrides Direct-AVBL gate via [C] -> [R]
        "conn_probes_done": 0,
        "conn_probes_total": 0,
        "conn_sel_idx": 0,
        "conn_scroll": 0,
        "conn_cls_idx": 0,      # 0 = ALL, 1.. = viable classes across both legs
        "conn_classes": [],
        "status_mode": "idle",  # "idle" | "fetching" | "done" | "empty" | "error"
        "status_msg": "Enter From and To stations, then press [Enter] to search",
        "done_tasks": 0,
        "total_tasks": 0,
        "current_task": "",
        "start_ts": 0.0,
        "elapsed": 0.0,
        "route_id": 0,          # increments on new From/To/Date/Quota search
        "search_id": 0,         # increments on direct/detail/alternates fetches
        "conn_req_id": 0,       # independent counter so background 1-hop probes never clash with detail/alt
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
        safe_invalidate(app_ref[0])

    def _date_tuple():
        dpm = calendar.monthrange(state["year"], state["month"])[1]
        d = max(1, min(state["day"], dpm))
        state["day"] = d
        return state["year"], state["month"], d

    def _filtered_alternates(scan: AlternateScanResult | None, filter_idx: int) -> list[AlternateOption]:
        if scan is None:
            return []
        f_key = _ALT_FILTERS[filter_idx % len(_ALT_FILTERS)]
        if f_key == "all":
            return list(scan.alternates)
        return [o for o in scan.alternates if o.strategy == f_key]

    def _start_conn_live_fetch(
        conns_override: list[dict] | None = None,
        switch_view: bool = False,
        force_refresh: bool = False,
    ):
        with lock:
            frm = state["last_from"]
            to = state["last_to"]
            quota = state["last_quota"]
            conns = list(conns_override) if conns_override is not None else list(state["connections"])
            my_route_id = state["route_id"]
            y, m, d = _date_tuple()

        if not frm or not to:
            return

        journey_dt = date(y, m, d)
        if not conns:
            with lock:
                if state["route_id"] != my_route_id:
                    return
                state["conn_live_loading"] = False
                state["conn_live_done"] = True
                if switch_view:
                    state["view"] = "connections"
            _invalidate()
            return

        # Deduplicate station-pair probes across all connections (cap at 6 unique hubs)
        probe_pairs: list[tuple[str, str, date]] = []
        seen_pairs: set[tuple[str, str, date]] = set()
        for c in conns:
            hub = c["hub"]
            l2_dt = _conn_leg2_date(c, journey_dt)
            for pair in ((frm, hub, journey_dt), (hub, to, l2_dt)):
                if pair not in seen_pairs:
                    seen_pairs.add(pair)
                    probe_pairs.append(pair)
        probe_pairs = probe_pairs[:12]

        with lock:
            state["conn_req_id"] += 1
            my_conn_id = state["conn_req_id"]
            if switch_view:
                state["view"] = "connections"
            state["conn_live_loading"] = True
            state["conn_live_done"] = False
            state["conn_probes_done"] = 0
            state["conn_probes_total"] = len(probe_pairs)
            if force_refresh:
                state["conn_live"] = {}
                state["conn_classes"] = []
                state["conn_cls_idx"] = 0
            if state["view"] == "connections":
                state["status_mode"] = "fetching"
                state["status_msg"] = (
                    f"Checking 1-hop hubs for AVBL / RAC / WL<{_MAX_CONN_WL} ({len(probe_pairs)} probes)..."
                )
                state["done_tasks"] = 0
                state["total_tasks"] = max(1, len(probe_pairs))
                state["current_task"] = "hub seats"
                state["start_ts"] = time.monotonic()
                state["elapsed"] = 0.0
        _invalidate()

        def _extract_leg_info(res: dict | None, tnum: str) -> dict:
            if res is None:
                return {"ran": False, "avail": {}, "error": None}
            if res.get("error"):
                return {"ran": None, "avail": {}, "error": str(res["error"])}
            t_hit = (res.get("by_train") or {}).get(tnum)
            if not t_hit:
                return {"ran": False, "avail": {}, "error": None}
            avail_map: dict[str, dict] = {}
            for cls_c, entry in (t_hit.get("availability") or {}).items():
                if cls_c == "GS":
                    continue
                raw_st = str(entry.get("raw_status") or "")
                short_st = str(entry.get("status") or EM)
                avail_map[cls_c] = {
                    "status": format_pool_status(short_st, raw_st),
                    "raw": raw_st,
                    "rank": classify_status(short_st, raw_st),
                    "fare": int(entry.get("total_fare") or 0),
                }
            return {"ran": True, "avail": avail_map, "error": None}

        def worker():
            if force_refresh:
                for src, dst, _dt_p in probe_pairs:
                    sa.clear_cache(src, dst)

            pair_results: dict[tuple[str, str, date], dict] = {}
            done = 0
            if probe_pairs:
                with ThreadPoolExecutor(max_workers=min(3, len(probe_pairs))) as pool:
                    fut_map = {
                        pool.submit(sa.search_route, src, dst, p_dt, quota): (src, dst, p_dt)
                        for (src, dst, p_dt) in probe_pairs
                    }
                    for fut in as_completed(fut_map):
                        pair = fut_map[fut]
                        src, dst, p_dt = pair
                        try:
                            res = fut.result()
                        except Exception as exc:
                            res = {"error": str(exc), "trains": [], "by_train": {}}
                        pair_results[pair] = res
                        done += 1

                        live_map: dict[str, dict] = {}
                        for c in conns:
                            hub = c["hub"]
                            l2_dt = _conn_leg2_date(c, journey_dt)
                            p1 = (frm, hub, journey_dt)
                            p2 = (hub, to, l2_dt)
                            l1_info = _extract_leg_info(pair_results[p1], str(c["leg1"]["train_number"])) if p1 in pair_results else None
                            l2_info = _extract_leg_info(pair_results[p2], str(c["leg2"]["train_number"])) if p2 in pair_results else None
                            live_map[_conn_key(c)] = {
                                "leg1": l1_info,
                                "leg2": l2_info,
                                "leg1_date": journey_dt,
                                "leg2_date": l2_dt,
                            }

                        with lock:
                            if state["conn_req_id"] != my_conn_id or state["route_id"] != my_route_id:
                                return
                            state["conn_live"] = live_map
                            state["conn_classes"] = _viable_conn_classes(conns, live_map)
                            state["conn_probes_done"] = done
                            if state["view"] == "connections":
                                state["done_tasks"] = done
                                state["total_tasks"] = max(1, len(probe_pairs))
                                state["current_task"] = f"{src}->{dst}"
                                state["elapsed"] = time.monotonic() - state["start_ts"]
                        _invalidate()

            # Sort connections by best combined seat tier (AVBL -> RAC -> WL<10), then total duration
            with lock:
                if state["conn_req_id"] != my_conn_id or state["route_id"] != my_route_id:
                    return
                live_map = state["conn_live"]

                def _conn_sort_key(c: dict):
                    entry = live_map.get(_conn_key(c)) or {}
                    l1_i, l2_i = entry.get("leg1"), entry.get("leg2")
                    _, r1 = _summarize_leg_live(l1_i, None)
                    _, r2 = _summarize_leg_live(l2_i, None)
                    viable = bool(
                        l1_i and l2_i and l1_i.get("ran") and l2_i.get("ran")
                        and _is_viable_conn_rank(r1) and _is_viable_conn_rank(r2)
                    )
                    worst_tier = max(r1[0], r2[0])
                    return (0 if viable else 1, worst_tier, r1[1] + r2[1], int(c.get("duration_mins") or 99999))

                state["connections"].sort(key=_conn_sort_key)
                state["conn_classes"] = _viable_conn_classes(state["connections"], live_map)
                state["conn_live_loading"] = False
                state["conn_live_done"] = True
                viable_cnt = len(_viable_connections(state["connections"], live_map))
                if state["view"] == "connections":
                    state["elapsed"] = time.monotonic() - state["start_ts"]
                    state["done_tasks"] = max(1, len(probe_pairs))
                    state["total_tasks"] = max(1, len(probe_pairs))
                    state["status_mode"] = "done"
                    state["status_msg"] = (
                        f"1-Hop Live: {viable_cnt} viable option(s) (AVBL / RAC / WL<{_MAX_CONN_WL}) "
                        f"{BULLET} Quota: {quota} {BULLET} [F] Class | [Esc] Matrix"
                    )
            _invalidate()

        threading.Thread(target=worker, daemon=True).start()

    def _start_conn_discovery(switch_view: bool = False, force_refresh: bool = False):
        """Find offline 1-hop candidates, then probe them live for AVBL / RAC / WL < 10."""
        with lock:
            v1 = state["last_from"]
            v2 = state["last_to"]
            my_route_id = state["route_id"]
            state["conn_loading_offline"] = True
            if switch_view:
                state["view"] = "connections"
        _invalidate()

        def offline_worker():
            try:
                with tb_lock:
                    conns = tb.find_connections(v1, v2)
            except Exception:
                conns = []
            with lock:
                if state["route_id"] != my_route_id:
                    return
                state["connections"] = conns
                state["conn_loading_offline"] = False
            _invalidate()
            _start_conn_live_fetch(
                conns_override=conns,
                switch_view=switch_view,
                force_refresh=force_refresh,
            )

        threading.Thread(target=offline_worker, daemon=True).start()

    def _start_search(force_refresh: bool = False):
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
        date_label = f"{d:02d}-{m:02d}-{y:04d}"
        quota = _QUOTAS[state["quota_idx"]][0]

        with lock:
            state["route_id"] += 1
            my_route_id = state["route_id"]
            state["search_id"] += 1
            my_id = state["search_id"]
            state["conn_req_id"] += 1
            state["view"] = "matrix"
            state["alt_scan"] = None
            state["alt_loading"] = False
            state["direct_has_avbl"] = False
            state["connections"] = []
            state["conn_loading_offline"] = False
            state["conn_live"] = {}
            state["conn_live_loading"] = False
            state["conn_live_done"] = False
            state["conn_forced"] = False
            state["conn_probes_done"] = 0
            state["conn_probes_total"] = 0
            state["conn_sel_idx"] = 0
            state["conn_scroll"] = 0
            state["conn_cls_idx"] = 0
            state["conn_classes"] = []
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
            state["status_msg"] = f"Fetching ConfirmTkt trains {v1} -> {v2} ({date_label}) {BULLET} Quota: {quota}"
            state["done_tasks"] = 0
            state["total_tasks"] = 1
            state["current_task"] = f"{v1}->{v2}"
            state["start_ts"] = time.monotonic()
            state["elapsed"] = 0.0
        _invalidate()

        def worker():
            res = tb.find_trains_live(
                v1,
                v2,
                api_date,
                quota=quota,
                seat_availability=sa,
                force_refresh=force_refresh,
            )
            trigger_conns = False
            auto_open_conns = False

            with lock:
                if state["search_id"] != my_id or state["route_id"] != my_route_id:
                    return
                state["elapsed"] = time.monotonic() - state["start_ts"]

                if res.get("error"):
                    state["status_mode"] = "error"
                    state["status_msg"] = f"ConfirmTkt error: {res['error']}"
                    state["done_tasks"] = 1
                    _invalidate()
                    return

                results = res.get("trains") or []
                has_avbl = _has_direct_avbl(results)
                state["direct_has_avbl"] = has_avbl

                if not results:
                    extra = f" ({res['error_message']})" if res.get("error_message") else ""
                    state["status_mode"] = "empty"
                    state["status_msg"] = (
                        f"No direct trains {v1}->{v2} on {date_label}{extra} — checking viable 1-hop options..."
                    )
                    state["done_tasks"] = 1
                    trigger_conns = True
                    auto_open_conns = True
                else:
                    first_t = results[0]
                    if first_t.get("from_stn_name") and v1 not in stn_names:
                        stn_names[v1] = first_t["from_stn_name"]
                    if first_t.get("to_stn_name") and v2 not in stn_names:
                        stn_names[v2] = first_t["to_stn_name"]

                    cls_set = set()
                    for t in results:
                        for c in t.get("classes", []):
                            if c != "GS":
                                cls_set.add(c)
                    all_classes = sorted(cls_set, key=lambda c: (_CLASS_ORDER.get(c, 99), c))

                    avails = {}
                    for t in results:
                        tn = str(t["train_number"])
                        t_avail = t.get("availability") or {}
                        avails[tn] = {}
                        for c in t.get("classes", []):
                            if c in cls_set:
                                entry = t_avail.get(c) or {}
                                avails[tn][c] = str(entry.get("status") or EM)

                    state["trains"] = results
                    state["all_classes"] = all_classes
                    state["avails"] = avails
                    state["done_tasks"] = 1
                    state["total_tasks"] = 1
                    state["status_mode"] = "done"

                    if has_avbl:
                        state["status_msg"] = (
                            f"Loaded {len(results)} trains ({len(all_classes)} classes) "
                            f"{BULLET} Direct AVBL seats found (1-hop skipped)"
                        )
                    else:
                        state["status_msg"] = (
                            f"Loaded {len(results)} trains (no direct AVBL) "
                            f"{BULLET} Checking 1-hop AVBL/RAC/WL<{_MAX_CONN_WL} in background..."
                        )
                        trigger_conns = True

            _invalidate()
            # Only discover & live-probe 1-hop connections when NO direct AVBL seat exists
            if trigger_conns:
                _start_conn_discovery(switch_view=auto_open_conns, force_refresh=force_refresh)

        threading.Thread(target=worker, daemon=True).start()

    def _start_detail_fetch(train_obj, quotas_list, force_refresh: bool = False):
        tnum = str(train_obj["train_number"])
        avail_classes = sorted(
            [c for c in (train_obj.get("classes") or []) if c != "GS"],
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
            if force_refresh:
                sa.clear_cache(frm, to)
            results_map: dict[str, list[dict | None]] = {c: [None] * len(quotas_list) for c in avail_classes}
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

    def _start_alternates_scan(train_no: str | None = None, force_refresh: bool = False):
        with lock:
            frm = state["last_from"]
            to = state["last_to"]
            quota = state["last_quota"]
            trains_copy = list(state["trains"])
            y, m, d = _date_tuple()

        if not frm or not to or not trains_copy:
            return

        api_date = f"{y:04d}-{m:02d}-{d:02d}"
        scope_lbl = f"train [{train_no}]" if train_no else "all WL trains + nearby hubs"

        with lock:
            state["search_id"] += 1
            my_id = state["search_id"]
            state["view"] = "alternates"
            state["alt_scan"] = None
            state["alt_loading"] = True
            state["alt_scope"] = str(train_no or "")
            state["alt_filter_idx"] = 0
            state["alt_sel_idx"] = 0
            state["alt_scroll"] = 0
            state["status_mode"] = "fetching"
            state["status_msg"] = f"Probing quota alternates for {scope_lbl} ({quota})..."
            state["done_tasks"] = 0
            state["total_tasks"] = 1
            state["current_task"] = "preparing hubs"
            state["start_ts"] = time.monotonic()
            state["elapsed"] = 0.0
        _invalidate()

        def _progress(done: int, total: int, label: str):
            with lock:
                if state["search_id"] != my_id:
                    return
                state["done_tasks"] = done
                state["total_tasks"] = max(1, total)
                state["current_task"] = label
                state["elapsed"] = time.monotonic() - state["start_ts"]
            _invalidate()

        def worker():
            if force_refresh:
                sa.clear_cache()
            direct_payload = {"error": None, "trains": trains_copy}
            scan = alt_finder.scan(
                frm,
                to,
                api_date,
                quota=quota,
                train_filter=train_no,
                max_probes=10,
                direct_result=direct_payload,
                progress_cb=_progress,
            )
            with lock:
                if state["search_id"] != my_id:
                    return
                state["alt_scan"] = scan
                state["alt_loading"] = False
                state["elapsed"] = time.monotonic() - state["start_ts"]
                if scan.error:
                    state["status_mode"] = "error"
                    state["status_msg"] = f"Alternate scan error: {scan.error}"
                else:
                    state["done_tasks"] = max(1, scan.probes_run)
                    state["total_tasks"] = max(1, scan.probes_run)
                    state["status_mode"] = "done"
                    state["status_msg"] = (
                        f"Alternates: {len(scan.alternates)} option(s) across {scan.probes_run} probes "
                        f"{BULLET} [F] Filter | [Esc] Matrix"
                    )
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
            view = state["view"]
            has_avbl = state["direct_has_avbl"]
            forced = state["conn_forced"]
        if view == "detail":
            b_lbl = " [1-6] Toggle Quotas | [a] Alternates | [R] Refresh | [Esc/Bksp] Back to Matrix "
        elif view == "alternates":
            b_lbl = " [Up/Down] Inspect Rule | [F] Filter Type | [A] Scan All WL | [R] Refresh | [Esc] Matrix "
        elif view == "connections":
            if has_avbl and not forced:
                b_lbl = " [R] Force-Check 1-Hop Anyway | [Esc/Bksp] Back to Direct Matrix "
            else:
                b_lbl = " [Up/Down] Inspect Legs | [F] Class Filter | [R] Refresh Live Seats | [Esc/Bksp] Back to Matrix "
        else:
            c_part = " | [C] 1-Hop Live" if (not has_avbl or forced) else ""
            b_lbl = f" [Tab] Switch | [Enter] 6-Day | [a]/[A] Alternates{c_part} | [Ctrl+S] Swap | [R] Refresh | [Esc] Exit "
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
            has_avbl = state["direct_has_avbl"]
            forced = state["conn_forced"]
            loading_c = state["conn_loading_offline"] or state["conn_live_loading"]
            viable_cnt = len(_viable_connections(state["connections"], state["conn_live"])) if (not has_avbl or forced) else 0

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
            ("bold fg:ansiyellow", f"{cnt} DIRECT"),
        ]
        if (not has_avbl or forced) and (loading_c or viable_cnt > 0):
            c_txt = "1-HOP ..." if loading_c else f"{viable_cnt} VIABLE 1-HOP"
            right.extend([
                ("fg:ansibrightblack", " | "),
                ("bold fg:ansigreen" if viable_cnt > 0 and not loading_c else "bold fg:ansibrightcyan", c_txt),
            ])
        right.append(("fg:ansibrightblack", " ]"))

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
            l_code, l_name = _QUOTAS[r]
            l_sel = r == q_idx
            l_sty = "bold fg:ansiyellow" if l_sel else "fg:ansiwhite"
            l_pref = f" {PTR} " if l_sel else "   "
            line.append((l_sty, _trunc(f"{l_pref}{l_code} - {l_name}", left_w).ljust(left_w)))

            ri = r + 3
            r_code, r_name = _QUOTAS[ri]
            r_sel = ri == q_idx
            r_sty = "bold fg:ansiyellow" if r_sel else "fg:ansiwhite"
            r_pref = f" {PTR} " if r_sel else "  "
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

    def _render_connections_box(
        direct_has_avbl: bool,
        conn_forced: bool,
        conns: list[dict],
        loading_offline: bool,
        conn_live: dict[str, dict],
        live_loading: bool,
        probes_done: int,
        probes_total: int,
        conn_classes: list[str],
        cls_idx: int,
        sel_idx: int,
        scroll: int,
        journey_dt: date,
        width: int,
        height: int,
        focused: bool,
    ):
        iw = width - 2
        inner_h = height - 2
        div_sty = "fg:ansicyan"
        cls_choices = ["ALL"] + list(conn_classes)
        active_cls_lbl = cls_choices[cls_idx % len(cls_choices)]
        cls_filter = None if active_cls_lbl == "ALL" else active_cls_lbl

        # Rule 1: Direct AVBL seats exist -> skip 1-hop unless user manually overrides with [R]
        if direct_has_avbl and not conn_forced:
            title = "1-CONNECTION OPTIONS (SKIPPED — DIRECT SEATS AVAILABLE)"
            rows = [
                [],
                [("bold fg:ansigreen", f"  {CHECK} Confirmed direct seats (AVBL) are already available on this route.")],
                [("fg:ansiwhite", "    1-hop connections are skipped to avoid duplication and extra probes.")],
                [],
                [("fg:ansibrightblack", "    Need a specific sold-out class? Press [R] to force-check 1-hop hubs anyway.")],
            ]
            while len(rows) < inner_h - 1:
                rows.append([])
            rows.append([("fg:ansibrightcyan", "  [R] Force-Check 1-Hop  |  [Esc/Bksp] Back to Direct Matrix")])
            return _lines_to_ft(_box_lines(title, rows, width, height, focused=focused))

        viable = _viable_connections(conns, conn_live, cls_filter=cls_filter)
        live_tag = (
            f"PROBING {probes_done}/{probes_total}..."
            if live_loading
            else f"AVBL/RAC/WL<{_MAX_CONN_WL} | CLASS: {active_cls_lbl}"
        )
        title = f"1-CONNECTION OPTIONS ({len(viable)} VIABLE | {live_tag})"

        if loading_offline:
            rows = [
                [],
                [("bold fg:ansiyellow", f"  {DOT} Scanning timetable graph for 1-hop connecting trains...")],
            ]
            while len(rows) < inner_h - 1:
                rows.append([])
            rows.append([("fg:ansibrightcyan", "  [Esc/Bksp] Back to Matrix")])
            return _lines_to_ft(_box_lines(title, rows, width, height, focused=focused))

        if live_loading and not viable:
            rows = [
                [],
                [("bold fg:ansiyellow", f"  {DOT} Probing transfer hubs ({probes_done}/{probes_total}) for AVBL / RAC / WL<{_MAX_CONN_WL}...")],
                [],
                [("fg:ansibrightblack", "  Only connections where BOTH legs run and have AVBL / RAC / WL<10 will appear.")],
            ]
            while len(rows) < inner_h - 1:
                rows.append([])
            rows.append([("fg:ansibrightcyan", "  [Esc/Bksp] Back to Matrix")])
            return _lines_to_ft(_box_lines(title, rows, width, height, focused=focused))

        if not viable:
            msg = (
                f"  No 1-hop options with BOTH legs AVBL / RAC / WL<{_MAX_CONN_WL} in class {active_cls_lbl}."
                if cls_filter
                else f"  No 1-hop options found where BOTH legs run with AVBL / RAC / WL<{_MAX_CONN_WL}."
            )
            rows = [
                [],
                [("bold fg:ansiyellow", msg)],
                [],
                [("fg:ansibrightblack", "  Try [a]/[A] Quota Alternates (upstream boarding / nearby hubs) or another date.")],
            ]
            while len(rows) < inner_h - 1:
                rows.append([])
            rows.append([("fg:ansibrightcyan", "  [F] Class Filter  |  [A] Quota Alternates  |  [R] Refresh  |  [Esc] Matrix")])
            return _lines_to_ft(_box_lines(title, rows, width, height, focused=focused))

        w_s1 = 13
        w_s2 = 13
        w_wait = 8
        w_tot = 9
        w_hub = 14 if iw >= 110 else 8
        n_divs = 6
        rem_legs = max(24, iw - w_s1 - w_s2 - w_wait - w_tot - w_hub - n_divs)
        w_l1 = rem_legs // 2
        w_l2 = rem_legs - w_l1
        col_ws = [w_l1, w_s1, w_hub, w_l2, w_s2, w_wait, w_tot]
        hdrs = ["LEG 1", "L1 SEAT", "VIA HUB", "LEG 2", "L2 SEAT", "WAIT", "TOTAL"]

        def _row_line(cells, styles):
            out = []
            for idx, (txt, sty) in enumerate(zip(cells, styles)):
                if idx > 0:
                    out.append((div_sty, V))
                cw = col_ws[idx]
                s_clean = _trunc(txt, max(1, cw - 2))
                if idx in (0, 3):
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

        rows = [_row_line(hdrs, ["bold fg:ansiwhite"] * len(hdrs)), _rule()]

        max_data_rows = max(1, inner_h - 6)  # hdr + rule + rule + L1 inspector + L2 inspector + footer
        sel_idx = max(0, min(sel_idx, len(viable) - 1))
        if sel_idx < scroll:
            scroll = sel_idx
        elif sel_idx >= scroll + max_data_rows:
            scroll = sel_idx - max_data_rows + 1
        with lock:
            state["conn_sel_idx"] = sel_idx
            state["conn_scroll"] = scroll

        for offset, c in enumerate(viable[scroll:scroll + max_data_rows]):
            real_idx = scroll + offset
            is_sel = focused and (real_idx == sel_idx)
            l1, l2 = c["leg1"], c["leg2"]
            live_entry = conn_live.get(_conn_key(c)) or {}
            s1, _ = _summarize_leg_live(live_entry.get("leg1"), cls_filter)
            s2, _ = _summarize_leg_live(live_entry.get("leg2"), cls_filter)

            pref = PTR if is_sel else ""
            l1_txt = f"{pref}{l1['train_number']} {str(l1['train_name']).upper()}"
            l2_txt = f"{l2['train_number']} {str(l2['train_name']).upper()}"
            hub_txt = f"{c['hub']} {str(c['hub_name'])[:7]}" if w_hub >= 14 else c["hub"]
            wait_txt = _fmt_layover(c["layover_mins"])
            tot_txt = _duration_str(c["dep_abs"], c["arr_abs"]) or EM

            cells = [l1_txt, s1, hub_txt, l2_txt, s2, wait_txt, tot_txt]
            styles = [
                "bold fg:ansiyellow" if is_sel else "bold fg:ansibrightcyan",
                _status_pt_style(s1),
                "bold fg:ansiyellow" if is_sel else "bold fg:ansiwhite",
                "bold fg:ansiyellow" if is_sel else "bold fg:ansibrightcyan",
                _status_pt_style(s2),
                "fg:ansiwhite",
                "fg:ansiwhite",
            ]
            rows.append(_row_line(cells, styles))

        while len(rows) < inner_h - 4:
            rows.append([])

        sel_c = viable[sel_idx]
        sel_l1, sel_l2 = sel_c["leg1"], sel_c["leg2"]
        sel_live = conn_live.get(_conn_key(sel_c)) or {}
        l1_dep = _extract_time(sel_l1.get("from_departure"), sel_l1.get("from_arrival"))
        l1_arr = _extract_time(sel_l1.get("to_arrival"), sel_l1.get("to_departure"))
        l2_dep = _extract_time(sel_l2.get("from_departure"), sel_l2.get("from_arrival"))
        l2_arr = _extract_time(sel_l2.get("to_arrival"), sel_l2.get("to_departure"))
        l2_dt = _conn_leg2_date(sel_c, journey_dt)

        rows.append([(div_sty, H * iw)])
        rows.append([
            ("bold fg:ansiyellow", f"  {PTR} L1 [{sel_l1['train_number']}] "),
            ("fg:ansiwhite", f"{sel_l1['from_station']} {l1_dep}->{sel_c['hub']} {l1_arr} ({journey_dt.strftime('%d %b')})  "),
        ] + _format_leg_classes_line(sel_live.get("leg1")))
        rows.append([
            ("bold fg:ansibrightcyan", f"    L2 [{sel_l2['train_number']}] "),
            ("fg:ansiwhite", f"{sel_c['hub']} {l2_dep}->{sel_l2['to_station']} {l2_arr} ({l2_dt.strftime('%d %b')})  "),
        ] + _format_leg_classes_line(sel_live.get("leg2")))

        scroll_hint = f" [{scroll + 1}-{min(len(viable), scroll + max_data_rows)}/{len(viable)}]" if len(viable) > max_data_rows else ""
        rows.append([
            ("fg:ansibrightblack", f"  Change at {sel_c['hub_name']} ({sel_c['hub']}) {BULLET} 2 PNRs  |  "),
            ("fg:ansibrightcyan", "[F] Class  [R] Refresh  [Esc] Matrix" + scroll_hint),
        ])
        return _lines_to_ft(_box_lines(title, rows, width, height, focused=focused))

    def _render_alternates_box(
        scan: AlternateScanResult | None,
        loading: bool,
        scope: str,
        filter_idx: int,
        sel_idx: int,
        scroll: int,
        width: int,
        height: int,
        focused: bool,
    ):
        iw = width - 2
        inner_h = height - 2
        div_sty = "fg:ansicyan"
        f_key = _ALT_FILTERS[filter_idx % len(_ALT_FILTERS)]
        f_lbl = f_key.upper().replace("_", "-")
        scope_txt = f"TRAIN {scope}" if scope else "ALL WL TRAINS"
        title = f"QUOTA & ALTERNATE SEATS ({scope_txt} | FILTER: {f_lbl})"

        if loading:
            rows = [
                [],
                [("bold fg:ansiyellow", f"  {DOT} Probing upstream hubs, mid-route splits, extended & nearby state stations...")],
                [],
                [("fg:ansibrightblack", "  Deduplicated station-pair probes are running in parallel (3 workers).")],
            ]
            while len(rows) < inner_h - 1:
                rows.append([])
            rows.append([("fg:ansibrightcyan", "  [Esc/Bksp] Return to Matrix")])
            return _lines_to_ft(_box_lines(title, rows, width, height, focused=focused))

        if scan is None or scan.error:
            err_msg = scan.error if scan and scan.error else "No alternate scan results available."
            rows = [[], [("bold fg:ansired", f"  {err_msg}")]]
            while len(rows) < inner_h - 1:
                rows.append([])
            rows.append([("fg:ansibrightcyan", "  [R] Retry  |  [Esc/Bksp] Back to Matrix")])
            return _lines_to_ft(_box_lines(title, rows, width, height, focused=focused))

        opts = _filtered_alternates(scan, filter_idx)
        if not opts:
            msg = (
                f"  No {f_lbl} alternates found. Press [F] to switch filter or [A] to scan all WL trains."
                if scan.alternates
                else "  No meaningful better-quota alternates found (all probed hubs are in the same WL pool)."
            )
            rows = [[], [("bold fg:ansiyellow", msg)]]
            while len(rows) < inner_h - 1:
                rows.append([])
            rows.append([("fg:ansibrightcyan", "  [F] Cycle Filter  |  [A] Scan All WL  |  [Esc/Bksp] Back")])
            return _lines_to_ft(_box_lines(title, rows, width, height, focused=focused))

        w_trn = 8
        w_cls = 5
        w_type = 10
        w_book = 13
        w_dt = 8
        w_dir = 10
        w_alt = 13
        w_fare = 16
        base_fixed = w_trn + w_cls + w_type + w_book + w_dt + w_dir + w_alt + w_fare + 7
        show_note_col = (iw - base_fixed - 1) >= 14
        if show_note_col:
            w_note = iw - base_fixed - 1
            col_ws = [w_trn, w_cls, w_type, w_book, w_dt, w_dir, w_alt, w_fare, w_note]
            hdrs = ["TRAIN", "CLS", "TYPE", "BOOK AS", "DATE", "DIRECT", "ALT", "FARE / DELTA", "RULE / NOTE"]
        else:
            extra = max(0, iw - base_fixed)
            w_book += extra // 2
            w_alt += extra - (extra // 2)
            col_ws = [w_trn, w_cls, w_type, w_book, w_dt, w_dir, w_alt, w_fare]
            hdrs = ["TRAIN", "CLS", "TYPE", "BOOK AS", "DATE", "DIRECT", "ALT", "FARE / DELTA"]

        def _row_line(cells, styles):
            out = []
            for idx, (txt, sty) in enumerate(zip(cells, styles)):
                if idx > 0:
                    out.append((div_sty, V))
                cw = col_ws[idx]
                s_clean = _trunc(txt, max(1, cw - 2))
                if idx == 8:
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

        rows = [_row_line(hdrs, ["bold fg:ansiwhite"] * len(hdrs)), _rule()]

        max_data_rows = max(1, inner_h - 5)
        sel_idx = max(0, min(sel_idx, len(opts) - 1))
        if sel_idx < scroll:
            scroll = sel_idx
        elif sel_idx >= scroll + max_data_rows:
            scroll = sel_idx - max_data_rows + 1
        with lock:
            state["alt_sel_idx"] = sel_idx
            state["alt_scroll"] = scroll

        for offset, o in enumerate(opts[scroll:scroll + max_data_rows]):
            real_idx = scroll + offset
            is_sel = focused and (real_idx == sel_idx)
            s_lbl, s_sty = _ALT_STRATEGY_META.get(o.strategy, (o.strategy.upper(), "fg:ansiwhite"))
            book_col = (
                f"{o.book_from}>{o.split_hub}>{o.book_to}"
                if o.strategy == "mid_split"
                else f"{o.book_from}->{o.book_to}"
            )
            if o.alt_fare and o.base_fare:
                sign = "+" if o.fare_delta >= 0 else ""
                fare_col = f"{RS}{o.alt_fare:,}({sign}{o.fare_delta})"
            elif o.alt_fare:
                fare_col = f"{RS}{o.alt_fare:,}"
            else:
                fare_col = EM

            trn_cell = f"{PTR}{o.train_number}" if is_sel else o.train_number
            cells = [trn_cell, o.cls_code, s_lbl, book_col, o.probe_date.strftime("%d %b"), o.base_status, o.status, fare_col]
            styles = [
                "bold fg:ansiyellow" if is_sel else "bold fg:ansibrightcyan",
                "bold fg:ansiwhite",
                s_sty,
                "bold fg:ansiyellow" if is_sel else "bold fg:ansiwhite",
                "fg:ansiwhite",
                _status_pt_style(o.base_status),
                _status_pt_style(o.status),
                "bold fg:ansiwhite",
            ]
            if show_note_col:
                cells.append(o.note)
                styles.append("fg:ansibrightblack")
            rows.append(_row_line(cells, styles))

        while len(rows) < inner_h - 3:
            rows.append([])

        sel_opt = opts[sel_idx]
        rows.append([(div_sty, H * iw)])
        rows.append([
            ("bold fg:ansiyellow", f"  {PTR} [{sel_opt.train_number} {sel_opt.cls_code}] "),
            ("fg:ansiwhite", _trunc(sel_opt.note, max(10, iw - 18))),
        ])
        scroll_hint = f" [{scroll + 1}-{min(len(opts), scroll + max_data_rows)}/{len(opts)}]" if len(opts) > max_data_rows else ""
        rows.append([
            ("fg:ansibrightblack", f"  Probes: {scan.probes_run}  |  "),
            ("fg:ansibrightcyan", "[F] Filter  [A] All WL  [R] Refresh  [Esc] Back" + scroll_hint),
        ])
        return _lines_to_ft(_box_lines(title, rows, width, height, focused=focused))

    def _render_matrix_box():
        with lock:
            view = state["view"]
            trains = list(state["trains"])
            direct_has_avbl = state["direct_has_avbl"]
            conn_forced = state["conn_forced"]
            all_classes = list(state["all_classes"])
            avails = {k: dict(v) for k, v in state["avails"].items()}
            sel_idx = state["sel_train_idx"]
            scroll = state["scroll_offset"]
            detail_train = state["detail_train"]
            detail_quotas = list(state["detail_quotas"])
            detail_data = {k: list(v) for k, v in state["detail_data"].items()}
            detail_loading = state["detail_loading"]
            detail_err = state["detail_error"]
            alt_scan = state["alt_scan"]
            alt_loading = state["alt_loading"]
            alt_scope = state["alt_scope"]
            alt_filter_idx = state["alt_filter_idx"]
            alt_sel_idx = state["alt_sel_idx"]
            alt_scroll = state["alt_scroll"]
            conns = list(state["connections"])
            conn_loading_offline = state["conn_loading_offline"]
            conn_live = dict(state["conn_live"])
            conn_live_loading = state["conn_live_loading"]
            probes_done = state["conn_probes_done"]
            probes_total = state["conn_probes_total"]
            conn_classes = list(state["conn_classes"])
            conn_cls_idx = state["conn_cls_idx"]
            conn_sel_idx = state["conn_sel_idx"]
            conn_scroll = state["conn_scroll"]
            y, m, d = _date_tuple()
            queried_dmy = f"{d}-{m}-{y}"
            journey_dt = date(y, m, d)

        focused = _focused_win() == matrix_win
        iw = inner_w - 2
        inner_h = matrix_h - 2

        if view == "connections":
            return _render_connections_box(
                direct_has_avbl, conn_forced, conns, conn_loading_offline,
                conn_live, conn_live_loading, probes_done, probes_total,
                conn_classes, conn_cls_idx, conn_sel_idx, conn_scroll,
                journey_dt, inner_w, matrix_h, focused,
            )

        if view == "alternates":
            return _render_alternates_box(
                alt_scan, alt_loading, alt_scope, alt_filter_idx, alt_sel_idx, alt_scroll,
                inner_w, matrix_h, focused,
            )

        if view == "detail" and detail_train is not None:
            return _render_detail_box(
                detail_train, detail_quotas, detail_data, detail_loading, detail_err,
                queried_dmy, inner_w, matrix_h, focused,
            )

        if not trains:
            rows = [
                [],
                [("fg:ansibrightblack", "  No direct trains loaded yet. Enter From & To station codes above and press [Enter].")],
                [],
                [("fg:ansibrightblack", "  Tips:  Tab switches panels  |  Arrows navigate calendar & quota  |  Ctrl+S swaps stations")],
            ]
            while len(rows) < inner_h - 1:
                rows.append([])
            viable_cnt = len(_viable_connections(conns, conn_live))
            conn_hint = f"   [C] 1-Hop ({viable_cnt} viable)" if viable_cnt else ""
            rows.append([
                ("bold fg:ansigreen", f"  {DOT} AVBL (Green)   "),
                ("bold fg:ansiyellow", f"{DOT} WL / RAC (Amber)   "),
                ("bold fg:ansired", f"{DOT} ERR / REGRET (Red)"),
                ("bold fg:ansibrightcyan", conn_hint),
            ])
            return _lines_to_ft(_box_lines("AVAILABLE TRAINS & SEAT MATRIX", rows, inner_w, matrix_h, focused=focused))

        n_cls = len(all_classes)
        w_trn = 8
        w_dep = 7
        w_arr = 7
        w_dist = 8
        w_dur = 9
        w_runs = 13
        n_divs = 2 + n_cls + 5 - 1
        fixed_no_name = w_trn + w_dep + w_arr + w_dist + w_dur + w_runs + n_divs

        cls_w = 8
        if iw - fixed_no_name - n_cls * cls_w < 16:
            cls_w = 7
        if iw - fixed_no_name - n_cls * cls_w < 14:
            cls_w = 6
        w_name = max(12, iw - fixed_no_name - n_cls * cls_w)

        col_ws = [w_trn, w_name] + [cls_w] * n_cls + [w_dep, w_arr, w_dist, w_dur, w_runs]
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

        hdr_cells = ["TRAIN", "NAME"] + all_classes + ["DEP", "ARR", "DIST", "DUR", "RUNS"]
        hdr_styles = ["bold fg:ansiwhite"] * len(hdr_cells)
        rows = [_row_line(hdr_cells, hdr_styles), _rule()]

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
            runs_s = format_run_days(t.get("run_days")) or EM
            cells.extend([dep_s, arr_s, dist_s, dur_s, runs_s])
            styles.extend(["fg:ansiwhite"] * 4 + ["fg:ansibrightblack" if runs_s == EM else "fg:ansiwhite"])
            rows.append(_row_line(cells, styles))

        while len(rows) < inner_h - 2:
            rows.append([])

        rows.append([(div_sty, H * iw)])
        scroll_hint = f" [{scroll + 1}-{min(len(trains), scroll + max_data_rows)}/{len(trains)}]" if len(trains) > max_data_rows else ""
        conn_tag = ""
        if not direct_has_avbl or conn_forced:
            if conn_loading_offline or conn_live_loading:
                conn_tag = "  [C] 1-Hop(...)"
            else:
                viable_cnt = len(_viable_connections(conns, conn_live))
                if viable_cnt > 0:
                    conn_tag = f"  [C] 1-Hop({viable_cnt} viable)"
        rows.append([
            ("bold fg:ansigreen", f"  {DOT} AVBL  "),
            ("bold fg:ansiyellow", f"{DOT} WL/RAC  "),
            ("bold fg:ansired", f"{DOT} REGRET  "),
            ("fg:ansibrightcyan", "[Enter] 6-Day  [a]/[A] Alt" + conn_tag + scroll_hint),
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
                    dlist = qr.get("dates") or []
                    dmap = {str(d.get("date", "")): str(d.get("status", EM)) for d in dlist}
                    c_dates = [str(d.get("date", "")) for d in canon]
                    day_vals = [dmap.get(cd, EM) for cd in c_dates] if c_dates else [EM] * n_days
                    while len(day_vals) < n_days:
                        day_vals.append(EM)
                    first_fare = next((d.get("total_fare", 0) for d in dlist if d.get("total_fare")), 0)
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
        q_toggle.append(("fg:ansibrightcyan", "  [a] Alt  [Esc] Back"))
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
            if state["view"] in ("detail", "alternates", "connections"):
                return
            trains = state["trains"]
            idx = state["sel_train_idx"]
            quota = _QUOTAS[state["quota_idx"]][0]
        if trains and 0 <= idx < len(trains):
            _start_detail_fetch(trains[idx], [quota])
        else:
            _start_search()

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

    @kb.add("up", filter=in_matrix)
    def _(e):
        with lock:
            if state["view"] == "matrix" and state["trains"]:
                state["sel_train_idx"] = (state["sel_train_idx"] - 1) % len(state["trains"])
            elif state["view"] == "alternates":
                opts = _filtered_alternates(state["alt_scan"], state["alt_filter_idx"])
                if opts:
                    state["alt_sel_idx"] = (state["alt_sel_idx"] - 1) % len(opts)
            elif state["view"] == "connections":
                cls_choices = ["ALL"] + list(state["conn_classes"])
                active_cls = cls_choices[state["conn_cls_idx"] % len(cls_choices)]
                viable = _viable_connections(
                    state["connections"],
                    state["conn_live"],
                    cls_filter=None if active_cls == "ALL" else active_cls,
                )
                if viable:
                    state["conn_sel_idx"] = (state["conn_sel_idx"] - 1) % len(viable)
        e.app.invalidate()

    @kb.add("down", filter=in_matrix)
    def _(e):
        with lock:
            if state["view"] == "matrix" and state["trains"]:
                state["sel_train_idx"] = (state["sel_train_idx"] + 1) % len(state["trains"])
            elif state["view"] == "alternates":
                opts = _filtered_alternates(state["alt_scan"], state["alt_filter_idx"])
                if opts:
                    state["alt_sel_idx"] = (state["alt_sel_idx"] + 1) % len(opts)
            elif state["view"] == "connections":
                cls_choices = ["ALL"] + list(state["conn_classes"])
                active_cls = cls_choices[state["conn_cls_idx"] % len(cls_choices)]
                viable = _viable_connections(
                    state["connections"],
                    state["conn_live"],
                    cls_filter=None if active_cls == "ALL" else active_cls,
                )
                if viable:
                    state["conn_sel_idx"] = (state["conn_sel_idx"] + 1) % len(viable)
        e.app.invalidate()

    @kb.add("c", filter=not_in_text)
    @kb.add("C", filter=not_in_text)
    def _(e):
        with lock:
            if not state["last_from"] or not state["last_to"]:
                return
            if state["view"] == "connections":
                state["view"] = "matrix"
                e.app.invalidate()
                return
            state["view"] = "connections"
            should_start = (
                (not state["direct_has_avbl"] or state["conn_forced"])
                and not state["conn_loading_offline"]
                and not state["conn_live_loading"]
                and not state["conn_live_done"]
            )
            has_offline = bool(state["connections"])
        e.app.layout.focus(matrix_win)
        e.app.invalidate()
        if should_start:
            if has_offline:
                _start_conn_live_fetch(switch_view=True)
            else:
                _start_conn_discovery(switch_view=True)

    @kb.add("a", filter=not_in_text)
    def _(e):
        with lock:
            trains = state["trains"]
            if not trains:
                return
            if state["view"] == "detail" and state["detail_train"] is not None:
                tnum = str(state["detail_train"]["train_number"])
            else:
                idx = max(0, min(state["sel_train_idx"], len(trains) - 1))
                tnum = str(trains[idx]["train_number"])
        e.app.layout.focus(matrix_win)
        _start_alternates_scan(train_no=tnum)

    @kb.add("A", filter=not_in_text)
    def _(e):
        with lock:
            if not state["trains"]:
                return
        e.app.layout.focus(matrix_win)
        _start_alternates_scan(train_no=None)

    @kb.add("f", filter=not_in_text)
    @kb.add("F", filter=not_in_text)
    def _(e):
        with lock:
            if state["view"] == "alternates":
                state["alt_filter_idx"] = (state["alt_filter_idx"] + 1) % len(_ALT_FILTERS)
                state["alt_sel_idx"] = 0
                state["alt_scroll"] = 0
            elif state["view"] == "connections":
                n_choices = 1 + len(state["conn_classes"])
                state["conn_cls_idx"] = (state["conn_cls_idx"] + 1) % max(1, n_choices)
                state["conn_sel_idx"] = 0
                state["conn_scroll"] = 0
            else:
                return
        e.app.invalidate()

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

    @kb.add("c-s")
    def _(e):
        _do_swap()
        e.app.invalidate()

    @kb.add("s", filter=not_in_text)
    @kb.add("S", filter=not_in_text)
    def _(e):
        _do_swap()
        e.app.invalidate()

    def _trigger_refresh():
        with lock:
            view = state["view"]
            dt_obj = state["detail_train"]
            dq = list(state["detail_quotas"])
            alt_scope = state["alt_scope"] or None
            has_offline_conns = bool(state["connections"])
            if view == "connections":
                state["conn_forced"] = True
        if view == "detail" and dt_obj is not None:
            _start_detail_fetch(dt_obj, dq, force_refresh=True)
        elif view == "alternates":
            _start_alternates_scan(train_no=alt_scope, force_refresh=True)
        elif view == "connections":
            if has_offline_conns:
                _start_conn_live_fetch(switch_view=True, force_refresh=True)
            else:
                _start_conn_discovery(switch_view=True, force_refresh=True)
        else:
            _start_search(force_refresh=True)

    @kb.add("c-r")
    def _(e):
        _trigger_refresh()

    @kb.add("r", filter=not_in_text)
    @kb.add("R", filter=not_in_text)
    def _(e):
        _trigger_refresh()

    @kb.add("backspace", filter=not_in_text)
    def _(e):
        with lock:
            if state["view"] in ("detail", "alternates", "connections"):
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
            if state["view"] in ("detail", "alternates", "connections"):
                state["view"] = "matrix"
                e.app.invalidate()
                return
            state["search_id"] += 1
            state["conn_req_id"] += 1
        e.app.exit()

    @kb.add("q", filter=not_in_text)
    @kb.add("Q", filter=not_in_text)
    @kb.add("c-c")
    def _(e):
        with lock:
            state["search_id"] += 1
            state["conn_req_id"] += 1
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
            state["conn_req_id"] += 1

    if state["trains"] or (
        (not state["direct_has_avbl"] or state["conn_forced"])
        and _viable_connections(state["connections"], state["conn_live"])
    ):
        _print_final_matrix(state, stn_names)
    if state["alt_scan"] is not None:
        print_alternate_results(state["alt_scan"])