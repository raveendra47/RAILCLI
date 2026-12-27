import io
import sys
import re
import ctypes
import calendar as _calendar
from datetime import datetime as _dt
# Enable UTF-8 console output for ₹ and other Unicode
try:
    ctypes.windll.kernel32.SetConsoleOutputCP(65001)
except:
    pass
try:
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if callable(reconfigure):
        reconfigure(encoding="utf-8")
except (AttributeError, OSError):
    pass
from prompt_toolkit import Application
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.layout.containers import VSplit, HSplit, Window, Float, FloatContainer
from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl
from prompt_toolkit.layout.layout import Layout
from prompt_toolkit.layout.menus import CompletionsMenu
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.mouse_events import MouseEventType
from prompt_toolkit.cursor_shapes import CursorShape
from prompt_toolkit.application.current import get_app as _get_app
from prompt_toolkit.output.defaults import create_output
from prompt_toolkit.output.vt100 import Vt100_Output
from prompt_toolkit.data_structures import Size
from colorama import Fore, Style, init

init(autoreset=True, convert=True)

from rich.console import Console
from rich.text import Text


class _ConsoleProxy:
    """Builds a rich Console against the current sys.stdout at print time.

    An import-time singleton bound to sys.__stdout__ breaks under pytest
    capture (invalid handle on Windows / cp1252 encoding), because stdout
    redirection happens after import. Creating the console per access stays
    correct under capture, piping, and real terminals.
    """

    def __getattr__(self, name):
        out = sys.stdout
        if self.__dict__.get("_key") != id(out):
            buf = getattr(out, "buffer", None)
            enc = (getattr(out, "encoding", "") or "").lower()
            if buf is not None and "utf" not in enc:
                out = io.TextIOWrapper(buf, encoding="utf-8", write_through=True)
            self.__dict__["_wrapped"] = out
            self.__dict__["_console"] = Console(file=out, force_terminal=True, legacy_windows=False)
            self.__dict__["_key"] = id(out)
        return getattr(self.__dict__["_console"], name)


_rich_console = _ConsoleProxy()

H = "="
h = "-"

TRAIN_CATEGORIES = [
    "Rajdhani", "Duronto", "Shatabdi", "Vande Bharat", "Jan Shatabdi",
    "Garib Rath", "Humsafar", "Superfast", "Express/Mail", "Suvidha",
    "Amrit Bharat", "Namo Bharat RRTS", "Passenger/Local",
]

PMT_OPTIONS = [
    ("upi", "UPI"), ("debit", "Debit Card"), ("credit", "Credit Card"), ("rupay", "RuPay Debit"),
    ("net_banking", "Net Banking"), ("wallet", "Wallet"), ("autopay", "Autopay"),
    ("international", "International Card"), ("irctc_ewallet", "IRCTC eWallet"),
]
PMT_CHARGE_KEY = {
    "upi": "upi", "debit": "domestic_debit_up_to_2000", "credit": "domestic_credit",
    "rupay": "rupay_debit", "net_banking": "net_banking", "wallet": "wallets",
    "autopay": "autopay", "international": "international_cards", "irctc_ewallet": "irctc_ewallet",
}
MODE_GATEWAYS = {
    1: ["irctc_ipay", "plural", "payu", "phonepe", "paytm", "razorpay", "hdfc", "kotak", "ntt_data", "amex", "amazon_pay", "mobikwik", "irctc_ewallet"],
    2: ["irctc_ipay", "razorpay", "payu", "phonepe", "paytm"],
}
GW_LABELS = {
    "irctc_ipay": "IRCTC iPay", "plural": "Plural", "payu": "PayU", "phonepe": "PhonePe",
    "paytm": "Paytm", "razorpay": "Razorpay", "hdfc": "HDFC Bank", "kotak": "Kotak Bank",
    "ntt_data": "NTT Data", "amex": "American Express", "amazon_pay": "Amazon Pay",
    "mobikwik": "MobiKwik", "irctc_ewallet": "IRCTC eWallet",
}

_BOX_U = {
    "tl": "\u250c", "tr": "\u2510", "bl": "\u2514", "br": "\u2518",
    "h": "\u2500", "v": "\u2502", "t": "\u252c", "b": "\u2534", "l": "\u251c", "r": "\u2524", "c": "\u253c",
}
_BOX_A = {
    "tl": "+", "tr": "+", "bl": "+", "br": "+",
    "h": "-", "v": "|", "t": "+", "b": "+", "l": "+", "r": "+", "c": "+",
}
_BOX = _BOX_U
_COL_W = [7, 24, 26, 6, 7, 7, 9]
_V = _BOX["v"]

_RE_ANSI = re.compile(r'\x1b\[[0-9;]*m')


def _fmt(val, w=10):
    if isinstance(val, float):
        return "{:>10,.2f}".format(val)
    return "{:>10,}".format(val)


def _safe_print(text):
    try:
        print(text, flush=True)
    except UnicodeEncodeError:
        safe = text
        for u, a in [
            ("\u250c", "+"), ("\u2510", "+"), ("\u2514", "+"), ("\u2518", "+"),
            ("\u2500", "-"), ("\u2502", "|"), ("\u252c", "+"), ("\u2534", "+"),
            ("\u251c", "+"), ("\u2524", "+"), ("\u253c", "+"),
        ]:
            safe = safe.replace(u, a)
        sys.stdout.buffer.write((safe + "\n").encode("ascii", errors="replace"))


def _sanitize(text):
    result = []
    for c in text:
        if ord(c) < 128:
            result.append(c)
        else:
            result.append(" ")
    return "".join(result)


def _box_line(left, mid, right):
    parts = [left]
    for i, w in enumerate(_COL_W):
        parts.append(_BOX["h"] * w)
        if i < len(_COL_W) - 1:
            parts.append(mid)
    parts.append(right)
    return "".join(parts)


def _color_status(text):
    if not text:
        return text
    stripped = text.strip()
    if stripped.startswith("AVBL") or stripped.startswith("AVAILABLE"):
        return Fore.GREEN + text + Style.RESET_ALL
    if stripped.startswith("WL") or stripped.startswith("RAC"):
        return Fore.YELLOW + text + Style.RESET_ALL
    if stripped in ("REGRET", "CANCELLED", "ERR"):
        return Fore.RED + text + Style.RESET_ALL
    if stripped in ("CURR AVBL", "CURR_AVBL"):
        return Fore.CYAN + text + Style.RESET_ALL
    if stripped == "\u2014" or stripped == "-":
        return Style.DIM + text + Style.RESET_ALL
    if stripped == "ARP":
        return Fore.MAGENTA + text + Style.RESET_ALL
    return text


def _make_output():
    try:
        return create_output()
    except Exception:
        return Vt100_Output(sys.stdout, lambda: Size(80, 24))


def _prompt_payment(fc):
    mode_items = [
        ("Cards/NB/Wallets  (Rs.30+5.40)", "1"),
        ("BHIM/UPI          (Rs.20+3.60)", "2"),
    ]
    mode_choice = multi_column_select("PAYMENT MODE", mode_items)
    if mode_choice is None:
        return None, None, None
    payment_mode = int(mode_choice)

    shown = [p for p in PMT_OPTIONS if p[0] != "irctc_ewallet"] if payment_mode == 2 else PMT_OPTIONS
    type_items = [(label, code) for code, label in shown]
    type_choice = multi_column_select("PAYMENT TYPE", type_items, items_per_column=5)
    if type_choice is None:
        return None, None, None
    payment_method = type_choice

    if payment_method == "irctc_ewallet":
        return payment_mode, payment_method, "irctc_ewallet"

    charge_key = PMT_CHARGE_KEY.get(payment_method, "upi")
    gateways_data = fc.surcharges.get("payment_gateway_charges", {}).get("_gateways", {})
    avail_gws = [g for g in MODE_GATEWAYS[payment_mode] if charge_key in gateways_data.get(g, {})]
    if not avail_gws:
        avail_gws = ["irctc_ipay"]

    gw_items = [(GW_LABELS.get(g, g), g) for g in avail_gws]
    gw_choice = multi_column_select("SELECT GATEWAY", gw_items, items_per_column=4)
    if gw_choice is None:
        return None, None, None
    return payment_mode, payment_method, gw_choice


def prompt_peak_season(table_name, class_code, journey_date=None, section_char="-"):
    from src.services.fare import _is_peak_season

    peak_tables = {"Mail_Express_AC", "Rajdhani", "Tejas_Rajdhani", "Duronto"}
    peak_classes = {"2A", "1A"}
    if table_name not in peak_tables or class_code not in peak_classes:
        return None
    if journey_date:
        auto_val = _is_peak_season(journey_date)
        jd_label = "{} ({})".format("Peak" if auto_val else "Lean", journey_date)
    else:
        jd_label = "Peak (default)"
    print("\n{} Peak Season {}".format(section_char * 5, section_char * 24))
    print("  Auto-detected: {} (IRCTC quotes Peak year-round for {}; Lean is off-peak)".format(jd_label, class_code))
    ps_raw = input("  Override [blank=no, y=peak, n=lean]: ").strip().lower() or ""
    ps_override = {"y": True, "n": False, "yes": True, "no": False}.get(ps_raw, None)
    if ps_override is not None:
        return ps_override
    if journey_date:
        return _is_peak_season(journey_date)
    return None


def _date_picker(title="SELECT DATE"):
    now = _dt.now()
    state = {"year": now.year, "month": now.month, "cursor_day": now.day, "selected_day": now.day}

    B = "bold fg:ansiblue"
    inner = 40

    def nav_positions():
        month_str = "{} {}".format(_calendar.month_name[state["month"]], state["year"])
        month_fmt = "  " + month_str + "  "
        left_nav = max(9, (inner - 2 - len(month_fmt) - 2) // 2)
        p_left = 2 + left_nav
        p_right = p_left + 1 + len(month_fmt)
        return p_left, p_right

    def get_text():
        frags = []

        def add(style, text, handler=None):
            if handler is not None:
                frags.append((style, text, handler))
            else:
                frags.append((style, text))

        def emit_line(parts):
            total = sum(len(p[1]) for p in parts)
            pad = max(0, inner - 2 - total)
            add(B, "\u2502 ")
            for p in parts:
                if len(p) == 2:
                    add(p[0], p[1])
                else:
                    add(p[0], p[1], p[2])
            if pad > 0:
                add("", " " * pad)
            add(B, " \u2502\n")

        title_text = " " + title + " "
        tl = (inner - len(title_text)) // 2
        tr = inner - len(title_text) - tl
        add(B, "\u256d" + "\u2500" * tl + title_text + "\u2500" * tr + "\u256e\n")
        add(B, "\u2502" + " " * inner + "\u2502\n")

        month_str = "{} {}".format(_calendar.month_name[state["month"]], state["year"])
        month_fmt = "  " + month_str + "  "
        left_nav = max(9, (inner - 2 - len(month_fmt) - 2) // 2)
        right_nav = inner - 2 - left_nav - len(month_fmt) - 2
        emit_line([
            ("", " " * left_nav, on_click),
            ("class:month-nav", "\u25c0", on_click),
            ("", month_fmt, on_click),
            ("class:month-nav", "\u25b6", on_click),
            ("", " " * right_nav, on_click),
        ])

        emit_line([("class:day-header", "  " + "".join("{}  ".format(d) for d in ["Mo","Tu","We","Th","Fr","Sa","Su"]), on_click)])

        cal = _calendar.monthcalendar(state["year"], state["month"])
        for week in cal:
            day_parts = [("", "  ", on_click)]
            for day in week:
                if day == 0:
                    day_parts.append(("", "    ", on_click))
                elif day == state["selected_day"] and day == state["cursor_day"]:
                    day_parts.append(("", "{}{:<3d} ".format("\u25cf", day), on_click))
                elif day == state["selected_day"]:
                    day_parts.append(("class:selected", "{}{:<3d} ".format("\u25cb", day), on_click))
                elif day == state["cursor_day"]:
                    day_parts.append(("class:cursor", "{:<3d} ".format(day), on_click))
                else:
                    day_parts.append(("", "{:<3d} ".format(day), on_click))
            emit_line(day_parts)

        for _ in range(6 - len(cal)):
            emit_line([("", "  " + "    " * 7, on_click)])

        emit_line([
            ("", "  ", on_click),
            ("class:button", "[ OK ]", on_click),
            ("", "     ", on_click),
            ("class:button", "[Today]", on_click),
            ("", "     ", on_click),
            ("class:button", "[  X  ]", on_click),
            ("", "  ", on_click),
        ])

        add(B, "\u2502" + " " * inner + "\u2502\n")
        add(B, "\u2570" + "\u2500" * inner + "\u256f")
        return FormattedText(frags)

    def on_click(mouse_event):
        if mouse_event.event_type != MouseEventType.MOUSE_DOWN:
            return None
        r, c = mouse_event.position.y, mouse_event.position.x
        app = _get_app()
        if r == 2:
            p_left, p_right = nav_positions()
            if p_left <= c <= p_left + 1:
                state["month"] -= 1
                if state["month"] < 1:
                    state["month"] = 12
                    state["year"] -= 1
            elif p_right <= c <= p_right + 1:
                state["month"] += 1
                if state["month"] > 12:
                    state["month"] = 1
                    state["year"] += 1
            dpm = _calendar.monthrange(state["year"], state["month"])[1]
            state["cursor_day"] = min(state["cursor_day"], dpm)
            state["selected_day"] = min(state["selected_day"], dpm)
            app.invalidate()
        elif 4 <= r <= 9:
            wi = r - 4
            cal = _calendar.monthcalendar(state["year"], state["month"])
            if wi < len(cal):
                dc = (c - 4) // 4
                if 0 <= dc <= 6:
                    day = cal[wi][dc]
                    if day != 0:
                        state["cursor_day"] = day
                        state["selected_day"] = day
                        app.invalidate()
        elif r == 10:
            if 4 <= c <= 9:
                app.exit(result="{:02d}-{:02d}-{}".format(state["selected_day"], state["month"], state["year"]))
            elif 16 <= c <= 23:
                n = _dt.now()
                state["year"], state["month"], state["cursor_day"], state["selected_day"] = n.year, n.month, n.day, n.day
                app.invalidate()
            elif 28 <= c <= 34:
                app.exit(result=None)
        return None

    ctrl = FormattedTextControl(get_text, show_cursor=False)
    root = Window(ctrl, dont_extend_height=True)
    layout = Layout(root)

    kb = KeyBindings()
    @kb.add("up")
    def _(e):
        cal = _calendar.monthcalendar(state["year"], state["month"])
        for w in cal:
            if state["cursor_day"] in w:
                nd = state["cursor_day"] - 7
                if nd >= 1:
                    state["cursor_day"] = nd
                else:
                    state["month"] -= 1
                    if state["month"] < 1:
                        state["month"] = 12
                        state["year"] -= 1
                    state["cursor_day"] = _calendar.monthrange(state["year"], state["month"])[1] + nd
                break
        state["selected_day"] = state["cursor_day"]
        e.app.invalidate()
    @kb.add("down")
    def _(e):
        cal = _calendar.monthcalendar(state["year"], state["month"])
        for w in cal:
            if state["cursor_day"] in w:
                nd = state["cursor_day"] + 7
                dpm = _calendar.monthrange(state["year"], state["month"])[1]
                if nd <= dpm:
                    state["cursor_day"] = nd
                else:
                    state["month"] += 1
                    if state["month"] > 12:
                        state["month"] = 1
                        state["year"] += 1
                    state["cursor_day"] = nd - dpm
                break
        state["selected_day"] = state["cursor_day"]
        e.app.invalidate()
    @kb.add("left")
    def _(e):
        state["cursor_day"] -= 1
        if state["cursor_day"] < 1:
            state["month"] -= 1
            if state["month"] < 1:
                state["month"] = 12
                state["year"] -= 1
            state["cursor_day"] = _calendar.monthrange(state["year"], state["month"])[1]
        state["selected_day"] = state["cursor_day"]
        e.app.invalidate()
    @kb.add("right")
    def _(e):
        dpm = _calendar.monthrange(state["year"], state["month"])[1]
        state["cursor_day"] += 1
        if state["cursor_day"] > dpm:
            state["month"] += 1
            if state["month"] > 12:
                state["month"] = 1
                state["year"] += 1
            state["cursor_day"] = 1
        state["selected_day"] = state["cursor_day"]
        e.app.invalidate()
    @kb.add("c-left")
    def _(e):
        state["month"] -= 1
        if state["month"] < 1:
            state["month"] = 12
            state["year"] -= 1
        dpm = _calendar.monthrange(state["year"], state["month"])[1]
        state["cursor_day"] = min(state["cursor_day"], dpm)
        state["selected_day"] = state["cursor_day"]
        e.app.invalidate()
    @kb.add("c-right")
    def _(e):
        state["month"] += 1
        if state["month"] > 12:
            state["month"] = 1
            state["year"] += 1
        dpm = _calendar.monthrange(state["year"], state["month"])[1]
        state["cursor_day"] = min(state["cursor_day"], dpm)
        state["selected_day"] = state["cursor_day"]
        e.app.invalidate()
    @kb.add("enter")
    def _(e):
        e.app.exit(result="{:02d}-{:02d}-{}".format(state["selected_day"], state["month"], state["year"]))
    @kb.add("escape")
    def _(e):
        e.app.exit(result=None)

    app = Application(layout=Layout(root), key_bindings=kb, full_screen=False)
    try:
        r = app.run()
    except (KeyboardInterrupt, EOFError):
        return None
    return r


def _quota_dropdown():
    items = [
        ("GN - General", "GN"), ("TQ - Tatkal", "TQ"),
        ("LD - Ladies", "LD"), ("SS - Lower Berth / Sr. Citizen", "SS"),
        ("PH - Physically Handicapped", "PH"), ("DP - Duty Pass", "DP"),
    ]
    result = multi_column_select("SELECT QUOTA", items, items_per_column=3)
    return result if result else "GN"


def rounded_menu(title, choices, separator_after=None, output=None):
    selected = [0]

    name_w = max((len(c[0]) for c in choices), default=10)

    def item_line(i, label, desc, is_selected):
        prefix = " \u25b8 " if is_selected else "   "
        hint = ("  " + desc) if desc else ""
        return "  " + prefix + str(i + 1) + ") " + label.ljust(name_w) + hint

    max_line = max(
        (len(item_line(i, c[0], c[1], True)) for i, c in enumerate(choices)),
        default=10,
    )
    content_w = max(max_line, len(title))
    inner = max(content_w + 2, 40)
    width = inner + 2

    tl_dashes = (width - len(title) - 2) // 2
    tr_dashes = width - 2 - tl_dashes - len(title)

    B = "bold fg:ansiblue"

    def get_text():
        frags = []

        def add(style, text):
            frags.append((style, text))

        add(B, "\u256d" + "\u2500" * tl_dashes + title + "\u2500" * tr_dashes + "\u256e\n")

        for i, (label, desc, val) in enumerate(choices):
            is_selected = i == selected[0]
            line = item_line(i, label, desc, is_selected)
            name_end = line.find(label) + len(label)
            name_text = line[:name_end]
            hint_text = line[name_end:]
            pad_n = max(0, inner - len(line))

            if is_selected:
                name_style = "bold fg:ansigreen"
            elif i == len(choices) - 1:
                name_style = "fg:ansibrightblack"
            else:
                name_style = ""

            add(B, "\u2502")
            add(name_style, name_text)
            add("fg:ansibrightblack", hint_text + " " * pad_n)
            add(B, "\u2502\n")

            if separator_after is not None and i == separator_after:
                sep = "\u2500" * max(0, inner - 4)
                add(B, "\u2502  " + sep + "  \u2502\n")

        add(B, "\u2570" + "\u2500" * (width - 2) + "\u256f\n")

        return FormattedText(frags)

    kb = KeyBindings()

    @kb.add("up")
    def _(e):
        selected[0] = (selected[0] - 1) % len(choices)
        e.app.invalidate()

    @kb.add("down")
    def _(e):
        selected[0] = (selected[0] + 1) % len(choices)
        e.app.invalidate()

    @kb.add("enter")
    def _(e):
        e.app.exit(result=choices[selected[0]][2])

    for i in range(1, min(len(choices) + 1, 10)):
        @kb.add(str(i))
        def _(e, num=i):
            idx = num - 1
            selected[0] = idx
            e.app.exit(result=choices[idx][2])

    @kb.add("escape")
    def _(e):
        e.app.exit(result=None)

    ctrl = FormattedTextControl(get_text, show_cursor=False)
    root = Window(ctrl, dont_extend_height=True)
    layout = Layout(root)

    if output is None:
        try:
            output = create_output()
        except Exception:
            output = Vt100_Output(sys.stdout, lambda: Size(80, 24))
    app = Application(layout=layout, key_bindings=kb, full_screen=False, output=output)
    try:
        result = app.run()
    except (KeyboardInterrupt, EOFError):
        return None
    return result


def multi_column_select(title, items, items_per_column=6, output=None):
    """Multi-column grid selector. items = [(label, value), ...]"""
    nitems = len(items)
    if nitems == 0:
        return None
    if nitems == 1:
        return items[0][1]

    ncols = (nitems + items_per_column - 1) // items_per_column
    max_label = max(len(item[0]) for item in items)
    cell_w = max_label + 3
    sep_w = 3
    content_w = ncols * cell_w + (ncols - 1) * sep_w
    inner = max(content_w + 6, len(title) + 6)
    left_right = inner - content_w
    lmargin = left_right // 2
    rmargin = left_right - lmargin
    width = inner + 2
    tl_dashes = (width - len(title) - 2) // 2
    tr_dashes = width - 2 - tl_dashes - len(title)

    B = "bold fg:ansiblue"
    selected = [0]

    def num_rows(col):
        return min(items_per_column, nitems - col * items_per_column)

    def get_idx(row, col):
        idx = col * items_per_column + row
        return idx if idx < nitems else None

    def get_text():
        frags = []

        def add(style, text):
            frags.append((style, text))

        add(B, "\u256d" + "\u2500" * tl_dashes + title + "\u2500" * tr_dashes + "\u256e\n")
        add(B, "\u2502" + " " * inner + "\u2502\n")

        for row in range(items_per_column):
            add(B, "\u2502")
            add("", " " * lmargin)
            for col in range(ncols):
                idx = get_idx(row, col)
                if idx is not None:
                    label, val = items[idx]
                    is_sel = idx == selected[0]
                    prefix = "\u25b8 " if is_sel else "  "
                    pad = cell_w - len(prefix) - len(label)
                    sty = "bold fg:ansigreen" if is_sel else ""
                    add(sty, prefix + label + " " * pad)
                else:
                    add("", " " * cell_w)
                if col < ncols - 1:
                    add("", " " * sep_w)
            add("", " " * rmargin)
            add(B, "\u2502\n")

        add(B, "\u2502" + " " * inner + "\u2502\n")
        if inner >= 42:
            footer = "  \u2191\u2193 Row | \u2190\u2192 Col | Enter OK | Esc Cancel  "
        elif inner >= 24:
            footer = "  \u2191\u2193 \u2190\u2192 Enter Esc  "
        else:
            footer = ""
        add(B, "\u2502")
        add("fg:ansiyellow", footer + " " * max(0, inner - len(footer)))
        add(B, "\u2502\n")
        add(B, "\u2502" + " " * inner + "\u2502\n")
        add(B, "\u2570" + "\u2500" * (width - 2) + "\u256f\n")
        return FormattedText(frags)

    def cur_rc():
        return selected[0] // items_per_column, selected[0] % items_per_column

    kb = KeyBindings()

    @kb.add("up")
    def _(e):
        col, row = cur_rc()
        n = num_rows(col)
        row = (row - 1) % n
        selected[0] = col * items_per_column + row
        e.app.invalidate()

    @kb.add("down")
    def _(e):
        col, row = cur_rc()
        n = num_rows(col)
        row = (row + 1) % n
        selected[0] = col * items_per_column + row
        e.app.invalidate()

    @kb.add("left")
    def _(e):
        col, row = cur_rc()
        col = (col - 1) % ncols
        n = num_rows(col)
        row = min(row, n - 1)
        selected[0] = col * items_per_column + row
        e.app.invalidate()

    @kb.add("right")
    def _(e):
        col, row = cur_rc()
        col = (col + 1) % ncols
        n = num_rows(col)
        row = min(row, n - 1)
        selected[0] = col * items_per_column + row
        e.app.invalidate()

    for i in range(1, min(nitems + 1, 10)):
        @kb.add(str(i))
        def _(e, num=i):
            idx = num - 1
            if idx < nitems:
                selected[0] = idx
                e.app.exit(result=items[idx][1])

    @kb.add("enter")
    def _(e):
        e.app.exit(result=items[selected[0]][1])

    @kb.add("escape")
    def _(e):
        e.app.exit(result=None)

    ctrl = FormattedTextControl(get_text, show_cursor=False)
    root = Window(ctrl, dont_extend_height=True)
    layout = Layout(root)
    if output is None:
        output = _make_output()
    app = Application(layout=layout, key_bindings=kb, full_screen=False, output=output)
    try:
        result = app.run()
    except (KeyboardInterrupt, EOFError):
        return None
    return result


def tool_header(title):
    from rich.align import Align
    from rich.panel import Panel
    from rich.text import Text

    inner = len(title) + 6
    heading = Text(title, style="bold white", justify="center")
    panel = Panel(
        Align.center(heading),
        border_style="cyan",
        padding=(0, 2),
        width=min(max(inner + 8, 42), 72),
    )
    _rich_console.print()
    _rich_console.print(panel)


def pause_prompt(output=None):
    """Wait under a finished result. Returns 'menu', 'again', or 'quit'."""
    from src.services.tui_kit import configure_app, get_theme

    th = get_theme()
    B = th["border"]
    G = th["accent"]
    content = " Enter/Esc menu  \u00b7  R run again  \u00b7  Q quit "
    text = FormattedText([
        (B, "\u256d" + "\u2500" * len(content) + "\u256e\n"),
        (B, "\u2502"),
        (G, content),
        (B, "\u2502\n"),
        (B, "\u2570" + "\u2500" * len(content) + "\u256f"),
    ])
    root_ctrl = FormattedTextControl(text, show_cursor=False)
    root = Window(root_ctrl, height=3, dont_extend_height=True)

    if output is None:
        output = _make_output()

    kb = KeyBindings()
    result = ["menu"]

    @kb.add("enter")
    @kb.add("escape", eager=True)
    def _(event):
        result[0] = "menu"
        event.app.exit()

    @kb.add("r")
    @kb.add("R")
    def _(event):
        result[0] = "again"
        event.app.exit()

    @kb.add("q")
    @kb.add("Q")
    def _(event):
        result[0] = "quit"
        event.app.exit()

    app = configure_app(Application(layout=Layout(root), key_bindings=kb, full_screen=False, output=output))
    try:
        app.run()
    except (KeyboardInterrupt, EOFError):
        return "menu"
    return result[0]


def _station_pair_prompt(tb=None, route_stops=None):
    app_ref: list = [None]
    inner = 56
    BORDER = "class:border"

    if route_stops is not None:
        from src.services.train_between import StationCompleter
        items = [f"{s['station_code']} - {s['station_name']}" for s in route_stops]
        completer = StationCompleter(items)
    elif tb is not None:
        completer = tb.station_completer
    else:
        raise ValueError("Either tb or route_stops must be provided")

    def from_accepted(buf):
        if app_ref[0]:
            app_ref[0].layout.focus(to_window)
        return True

    def to_accepted(buf):
        c1 = from_buffer.text.split(" - ", 1)[0].strip().upper()
        c2 = to_buffer.text.split(" - ", 1)[0].strip().upper()
        if app_ref[0]:
            app_ref[0].exit(result=(c1, c2))
        return True

    from_buffer = Buffer(completer=completer, complete_while_typing=True, multiline=False, accept_handler=from_accepted)
    to_buffer = Buffer(completer=completer, complete_while_typing=True, multiline=False, accept_handler=to_accepted)
    buf_w = max(15, (inner - 14) // 2)
    from_window = Window(BufferControl(buffer=from_buffer), height=1, width=buf_w, dont_extend_width=True)
    to_window = Window(BufferControl(buffer=to_buffer), height=1, width=buf_w, dont_extend_width=True)

    title_text = " SELECT STATIONS "
    tl = (inner - len(title_text)) // 2
    tr = inner - len(title_text) - tl
    top_str = "\u256d" + "\u2500" * tl + title_text + "\u2500" * tr + "\u256e"
    blank_str = "\u2502" + " " * inner + "\u2502"
    footer_text = "  Tab: switch  \u00b7  Enter: confirm  \u00b7  Esc: cancel"
    fp = max(0, inner - len(footer_text))
    footer_str = "\u2502" + " " * (fp // 2) + footer_text + " " * (fp - fp // 2) + "\u2502"
    bottom_str = "\u2570" + "\u2500" * inner + "\u256f"

    body = HSplit([
        Window(FormattedTextControl([(BORDER, top_str)]), height=1, dont_extend_width=True),
        Window(FormattedTextControl([(BORDER, blank_str)]), height=1, dont_extend_width=True),
        VSplit([
            Window(FormattedTextControl([(BORDER, "\u2502  From:")]), width=8, height=1, dont_extend_width=True),
            from_window,
            Window(FormattedTextControl([("bold", "  To:")]), width=5, height=1, dont_extend_width=True),
            to_window,
            Window(FormattedTextControl([("", "  "), (BORDER, "\u2502")]), width=3, height=1, dont_extend_width=True),
        ]),
        Window(FormattedTextControl([(BORDER, blank_str)]), height=1, dont_extend_width=True),
        Window(FormattedTextControl([(BORDER, footer_str)]), height=1, dont_extend_width=True),
        Window(FormattedTextControl([(BORDER, bottom_str)]), height=1, dont_extend_width=True),
    ])

    root = FloatContainer(
        content=body,
        floats=[Float(xcursor=True, ycursor=True, content=CompletionsMenu(max_height=8))],
    )

    kb = KeyBindings()
    @kb.add("tab")
    def _(e):
        e.app.layout.focus(to_window if e.app.current_buffer == from_buffer else from_window)
    @kb.add("escape")
    def _(e):
        e.app.exit(result=None)
    @kb.add("enter")
    def _(e):
        buf = e.app.current_buffer
        if buf.complete_state and buf.complete_state.current_completion:
            buf.apply_completion(buf.complete_state.current_completion)
        buf.validate_and_handle()

    app = Application(layout=Layout(root, focused_element=from_window), key_bindings=kb, full_screen=False, cursor=CursorShape.BLINKING_BEAM)
    app_ref[0] = app
    try:
        r = app.run()
    except (KeyboardInterrupt, EOFError):
        return "", ""
    return (r[0].strip().upper(), r[1].strip().upper()) if r else ("", "")
