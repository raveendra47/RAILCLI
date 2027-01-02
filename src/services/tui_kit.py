import json
import os
import re
from datetime import datetime as _dt

from prompt_toolkit import Application
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout.containers import HSplit, VSplit, Window
from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl
from prompt_toolkit.layout.layout import Layout
from prompt_toolkit.styles import Style

from src.paths import PROJECT_ROOT
from src.services.ui import _make_output

DEST = "\u25c6"
BULLET = "\u2022"
DOT = "\u25cf"
PTR = "\u25b8"
CHECK = "\u2713"
EM = "\u2014"
H = "\u2500"
V = "\u2502"
TL = "\u256d"
TR = "\u256e"
BL = "\u2570"
BR = "\u256f"
CROSS = "\u253c"

THEME = {
    "id": "hotrod",
    "name": "Hotrod",
    "banner": "bold fg:#ff2400",
    "red": "bold fg:#ff2400",
    "border": "fg:#3a86ff",
    "title": "bold fg:#00e5ff",
    "focus": "bold fg:#ffd166",
    "accent": "bold fg:#ffd166",
    "accent_alt": "bold fg:#00e5ff",
    "text": "fg:#fff3dc",
    "dim": "fg:#7f8fa6",
    "ok": "bold fg:#00e5ff",
    "warn": "bold fg:#ffd166",
    "err": "bold fg:#ff2400",
    "sel_bg": "bold bg:#d91424 fg:#fff3dc",
    "alt_bg": "bold bg:#00e5ff fg:#0b0e14",
}

_STATE_PATH = os.path.join(PROJECT_ROOT, "data", "state", "railcli_recents.json")
_PENDING_NAV: dict = {}

NAV_MODULES = [
    ("f1", "fare", "F1", "Fare"),
    ("f2", "refund", "F2", "Refund"),
    ("f3", "status", "F3", "Live Train"),
    ("f4", "station", "F4", "Station"),
    ("f5", "trains", "F5", "Trains"),
    ("f6", "pnr", "F6", "PNR"),
    ("f7", "coach", "F7", "Coach"),
]


# ── App & Thread Helpers ──

def configure_app(app: Application) -> Application:
    """Make Esc fire promptly without breaking VT100 arrow or F1-F6 sequences."""
    app.ttimeoutlen = 0.05
    app.timeoutlen = 0.1
    return app


def safe_invalidate(app: Application | None) -> None:
    """Safely trigger a redraw from any background worker thread."""
    if app is None:
        return
    try:
        if app.loop is not None:
            app.loop.call_soon_threadsafe(app.invalidate)
        else:
            app.invalidate()
    except Exception:
        pass


# ── Local-First Persistence (Recent Lookups) ──

def _default_store() -> dict:
    return {
        "pnrs": [],
        "routes": [],
        "trains": [],
        "channels": ["console"],
    }


def load_store() -> dict:
    data = _default_store()
    try:
        if os.path.exists(_STATE_PATH):
            with open(_STATE_PATH, "r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict):
                data.update(loaded)
    except (OSError, ValueError):
        pass
    return data


def save_store(data: dict) -> None:
    try:
        parent = os.path.dirname(_STATE_PATH)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(_STATE_PATH, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
    except OSError:
        pass


def get_theme() -> dict:
    return THEME


def cycle_theme() -> dict:
    """Single-theme mode: kept as a no-op for backward compatibility."""
    return THEME


def record_recent_train(train_number: str, train_name: str = "", delay_min: int = 0) -> None:
    tnum = str(train_number or "").strip()
    if not tnum:
        return
    store = load_store()
    trains = [t for t in (store.get("trains") or []) if str(t.get("train_number")) != tnum]
    trains.insert(0, {
        "train_number": tnum,
        "train_name": str(train_name or "").strip(),
        "delay": int(delay_min or 0),
        "ts": _dt.now().strftime("%Y-%m-%d %H:%M"),
    })
    store["trains"] = trains[:6]
    save_store(store)


def record_recent_route(from_stn: str, to_stn: str, date_label: str = "", tag: str = "") -> None:
    frm = str(from_stn or "").strip().upper()
    to = str(to_stn or "").strip().upper()
    if not frm or not to:
        return
    store = load_store()
    routes = [
        r for r in (store.get("routes") or [])
        if not (str(r.get("from")) == frm and str(r.get("to")) == to)
    ]
    routes.insert(0, {
        "from": frm,
        "to": to,
        "date": str(date_label or ""),
        "tag": str(tag or ""),
        "ts": _dt.now().strftime("%Y-%m-%d %H:%M"),
    })
    store["routes"] = routes[:6]
    save_store(store)


def record_recent_pnr(pnr: str, train_number: str = "", status: str = "") -> None:
    p = str(pnr or "").strip()
    if not p:
        return
    store = load_store()
    pnrs = [x for x in (store.get("pnrs") or []) if str(x.get("pnr")) != p]
    pnrs.insert(0, {
        "pnr": p,
        "train_number": str(train_number or ""),
        "status": str(status or ""),
        "ts": _dt.now().strftime("%Y-%m-%d %H:%M"),
    })
    store["pnrs"] = pnrs[:4]
    save_store(store)


def set_pending(module: str, payload: dict | None = None) -> None:
    _PENDING_NAV.clear()
    _PENDING_NAV["module"] = module
    _PENDING_NAV["payload"] = dict(payload or {})


def consume_pending(module: str) -> dict:
    if _PENDING_NAV.get("module") == module:
        payload = dict(_PENDING_NAV.get("payload") or {})
        _PENDING_NAV.clear()
        return payload
    return {}


# ── Layout & Box Primitives ──

def trunc(s, n: int) -> str:
    txt = str(s or "")
    if n <= 0:
        return ""
    return txt if len(txt) <= n else (txt[:n - 1] + "\u2026" if n > 1 else txt[:1])


def line_len(frags) -> int:
    return sum(len(t) for _, t in frags)


def fit(frags, width: int) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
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


def box_lines(
    title: str,
    body_rows: list,
    width: int,
    height: int,
    focused: bool = False,
    border_style: str | None = None,
    bottom_text: str | None = None,
    right_title: str | None = None,
) -> list[list[tuple[str, str]]]:
    th = get_theme()
    iw = max(4, width - 2)
    b_sty = th["focus"] if focused else (border_style or th["border"])
    t_sty = th["focus"] if focused else th["title"]

    if title and right_title:
        r_clean = f" {trunc(right_title, max(1, iw // 2))} "
        t_clean = f" {trunc(title, max(1, iw - len(r_clean) - 5))} "
        mid_d = max(1, iw - len(t_clean) - len(r_clean) - 2)
        top = [
            (b_sty, TL + H),
            (t_sty, t_clean),
            (b_sty, H * mid_d),
            (th["accent"], r_clean),
            (b_sty, H + TR),
        ]
    elif title:
        t_lbl = f" {trunc(title, max(1, iw - 4))} "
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
        rows.append([(b_sty, V)] + fit(content, iw) + [(b_sty, V)])

    if bottom_text:
        b_lbl = f" {trunc(bottom_text, max(1, iw - 4))} "
        dashes = max(0, iw - len(b_lbl))
        ld = dashes // 2
        rd = dashes - ld
        bottom = [(b_sty, BL + H * ld), (th["text"], b_lbl), (b_sty, H * rd + BR)]
    else:
        bottom = [(b_sty, BL + H * iw + BR)]
    rows.append(bottom)
    return rows


def hstack(boxes: list, gap: int = 1) -> list:
    h = len(boxes[0])
    spacer = [("", " " * gap)] if gap > 0 else []
    merged = []
    for r in range(h):
        line = []
        for idx, b in enumerate(boxes):
            if idx and spacer:
                line.extend(spacer)
            line.extend(b[r])
        merged.append(line)
    return merged


def lines_to_ft(rows: list) -> FormattedText:
    frags = []
    for idx, line in enumerate(rows):
        frags.extend(line)
        if idx < len(rows) - 1:
            frags.append(("", "\n"))
    return FormattedText(frags)


def render_top_nav_bar(active_module: str | None, width: int) -> FormattedText:
    """Persistent [F1]..[F6] module bar with right-aligned Command Palette hint."""
    th = get_theme()
    left: list[tuple[str, str]] = []
    for _key, mod, fk, label in NAV_MODULES:
        is_act = mod == active_module
        if is_act:
            left.append((th["sel_bg"], f" [{fk}] {label} "))
            left.append(("", " "))
        else:
            left.append((th["accent"], f"[{fk}]"))
            left.append((th["text"], f" {label}  "))

    right = [
        (th["accent"], "[Ctrl+K] "),
        (th["accent_alt"], "Command Palette"),
    ]
    gap = max(1, width - line_len(left) - line_len(right))
    return FormattedText(fit(left + [("", " " * gap)] + right, width))


# ── Command Palette (Ctrl+K) Intent Detection & Modal ──

def parse_palette_input(raw: str, train_name_lookup=None) -> tuple[str, str, list[dict]]:
    """Detect user intent from raw input and return (badge, heading, actions)."""
    s = str(raw or "").strip().upper()
    if not s:
        return (
            "TYPE TO JUMP",
            "QUICK MODULES",
            [
                {"key": "1", "label": "Fare Calculator", "desc": "Base fare, Tatkal, surcharges, GST", "action": {"module": "fare"}},
                {"key": "2", "label": "Refund Calculator", "desc": "Cancellation rules & net refund", "action": {"module": "refund"}},
                {"key": "3", "label": "Live Train Status", "desc": "Interactive serpentine route map", "action": {"module": "status"}},
                {"key": "4", "label": "Live Station Status", "desc": "Arrivals & departures board", "action": {"module": "station"}},
                {"key": "5", "label": "Trains + Seat Avail", "desc": "Search trains & seat matrix", "action": {"module": "trains"}},
                {"key": "6", "label": "PNR Status & Watch", "desc": "Berths, trend & live alerts", "action": {"module": "pnr"}},
            ],
        )

    if re.fullmatch(r"\d{10}", s):
        return (
            "DETECTED: 10-DIGIT PNR",
            f"INSTANT ACTIONS FOR PNR [{s}]",
            [
                {"key": "P", "label": "PNR Status & Watch", "desc": f"Look up PNR {s} and configure alerts", "action": {"module": "pnr", "pnr": s}},
            ],
        )

    if re.fullmatch(r"\d{5}", s):
        tname = ""
        if callable(train_name_lookup):
            try:
                tname = str(train_name_lookup(s) or "").upper()
            except Exception:
                tname = ""
        title_suffix = f" {tname}" if tname else ""
        return (
            "DETECTED: 5-DIGIT TRAIN",
            f"INSTANT ACTIONS FOR [{s}]{title_suffix}",
            [
                {"key": "L", "label": "Live Train Status", "desc": "Track current position, delays & stops", "action": {"module": "status", "train": s}},
                {"key": "F", "label": "Fare Calculator", "desc": f"Open split fare dashboard for {s}", "action": {"module": "fare", "train": s}},
                {"key": "C", "label": "Refund Calculator", "desc": f"Estimate cancellation refund for {s}", "action": {"module": "refund", "train": s}},
            ],
        )

    route_m = re.fullmatch(r"([A-Z]{2,5})\s*(?:->|-|>|\s)\s*([A-Z]{2,5})", s)
    if route_m:
        frm, to = route_m.group(1), route_m.group(2)
        return (
            "DETECTED: ROUTE PAIR",
            f"INSTANT ACTIONS FOR [{frm}] -> [{to}]",
            [
                {"key": "T", "label": "Trains + Seat Avail", "desc": f"Find trains from {frm} to {to}", "action": {"module": "trains", "from": frm, "to": to}},
                {"key": "S", "label": f"Live Station: {frm}", "desc": f"Check concourse board for {frm}", "action": {"module": "station", "station": frm}},
            ],
        )

    if re.fullmatch(r"[A-Z]{2,5}", s):
        return (
            "DETECTED: STATION CODE",
            f"INSTANT ACTIONS FOR STATION [{s}]",
            [
                {"key": "S", "label": "Live Station Board", "desc": f"View arrivals & departures at {s}", "action": {"module": "station", "station": s}},
                {"key": "T", "label": "Trains From Station", "desc": f"Search routes starting at {s}", "action": {"module": "trains", "from": s}},
            ],
        )

    all_mods = [
        {"key": "1", "label": "Fare Calculator", "desc": "Base fare, Tatkal, surcharges, GST", "action": {"module": "fare"}},
        {"key": "2", "label": "Refund Calculator", "desc": "Cancellation rules & net refund", "action": {"module": "refund"}},
        {"key": "3", "label": "Live Train Status", "desc": "Interactive serpentine route map", "action": {"module": "status"}},
        {"key": "4", "label": "Live Station Status", "desc": "Arrivals & departures board", "action": {"module": "station"}},
        {"key": "5", "label": "Trains + Seat Avail", "desc": "Search trains & seat matrix", "action": {"module": "trains"}},
        {"key": "6", "label": "PNR Status & Watch", "desc": "Berths, trend & live alerts", "action": {"module": "pnr"}},
    ]
    matched = [m for m in all_mods if s in m["label"].upper() or s in m["desc"].upper()]
    return (
        "COMMAND FILTER",
        "MATCHING MODULES",
        matched or all_mods,
    )


def open_command_palette(output=None, train_name_lookup=None) -> dict | None:
    """Open the standalone Ctrl+K Command Palette modal and return an action dict or None."""
    out = output or _make_output()
    size = out.get_size()
    term_w = max(76, size.columns or 116)
    modal_w = min(84, term_w - 6)
    iw = modal_w - 2
    sel_idx = [0]

    def _on_accept(_buf):
        _badge, _head, actions = parse_palette_input(cmd_buf.text, train_name_lookup)
        if actions:
            idx = max(0, min(sel_idx[0], len(actions) - 1))
            app.exit(result=actions[idx]["action"])
        return True

    cmd_buf = Buffer(multiline=False, accept_handler=_on_accept)

    def _top_border():
        th = get_theme()
        lbl = f" {DEST} COMMAND PALETTE (Ctrl+K) {DEST} "
        dashes = max(0, iw - len(lbl))
        ld = dashes // 2
        rd = dashes - ld
        return FormattedText([(th["focus"], TL + H * ld + lbl + H * rd + TR)])

    def _badge_right():
        th = get_theme()
        badge, _, _ = parse_palette_input(cmd_buf.text, train_name_lookup)
        txt = f"[ {badge} ] "
        return FormattedText([(th["accent_alt"], txt.rjust(30)), (th["focus"], V)])

    def _input_left():
        th = get_theme()
        return FormattedText([(th["focus"], V + " "), (th["red"], "> ")])

    def _body_render():
        th = get_theme()
        _badge, heading, actions = parse_palette_input(cmd_buf.text, train_name_lookup)
        if actions:
            sel_idx[0] = max(0, min(sel_idx[0], len(actions) - 1))

        rows = []
        h_lbl = f" {trunc(heading, iw - 6)} "
        dashes = max(0, iw - len(h_lbl))
        ld = dashes // 2
        rd = dashes - ld
        rows.append([(th["border"], H * ld), (th["title"], h_lbl), (th["border"], H * rd)])

        for idx, act in enumerate(actions[:6]):
            is_sel = idx == sel_idx[0]
            pref = f" {PTR} " if is_sel else "   "
            left_s = f"{pref}[{act['key']}] {act['label']}"
            left_col = left_s.ljust(28)
            desc_s = trunc(act["desc"], max(4, iw - 30))
            if is_sel:
                rows.append([(th["sel_bg"], (left_col + desc_s).ljust(iw))])
            else:
                rows.append([(th["accent_alt"], f"   [{act['key']}] "), (th["text"], act["label"].ljust(21)), (th["dim"], desc_s)])

        while len(rows) < 7:
            rows.append([])

        ex_lbl = " SMART ROUTING EXAMPLES "
        ed = max(0, iw - len(ex_lbl))
        eld = ed // 2
        erd = ed - eld
        rows.append([(th["border"], H * eld), (th["title"], ex_lbl), (th["border"], H * erd)])
        rows.append([(th["accent_alt"], f" {DEST} "), (th["text"], "Type 5 digits   (12775)       -> "), (th["dim"], "Live Status / Fare / Refund")])
        rows.append([(th["accent_alt"], f" {DEST} "), (th["text"], "Type 10 digits  (5005875672)  -> "), (th["dim"], "PNR Status & Live Watch")])
        rows.append([(th["accent_alt"], f" {DEST} "), (th["text"], "Type route pair (TNKU-BMT)    -> "), (th["dim"], "Trains & Seat Availability")])
        rows.append([(th["border"], H * iw)])
        rows.append([(th["dim"], trunc("  [Up/Down] Select Action  |  [Enter] Jump Immediately  |  [Esc] Close", iw))])

        framed = [[(th["focus"], V)] + fit(r, iw) + [(th["focus"], V)] for r in rows]
        framed.append([(th["focus"], BL + H * iw + BR)])
        return lines_to_ft(framed)

    input_w = max(14, modal_w - 4 - 31)
    cmd_win = Window(BufferControl(buffer=cmd_buf), width=input_w, height=1, style="class:cmd-input", dont_extend_width=True, dont_extend_height=True)

    root = HSplit([
        Window(FormattedTextControl(_top_border, show_cursor=False), width=modal_w, height=1, dont_extend_width=True, dont_extend_height=True),
        VSplit([
            Window(FormattedTextControl(_input_left, show_cursor=False), width=4, height=1, dont_extend_width=True, dont_extend_height=True),
            cmd_win,
            Window(FormattedTextControl(_badge_right, show_cursor=False), width=31, height=1, dont_extend_width=True, dont_extend_height=True),
        ]),
        Window(FormattedTextControl(_body_render, show_cursor=False), width=modal_w, height=14, dont_extend_width=True, dont_extend_height=True),
    ])

    kb = KeyBindings()

    @kb.add("up")
    def _(e):
        _b, _h, acts = parse_palette_input(cmd_buf.text, train_name_lookup)
        if acts:
            sel_idx[0] = (sel_idx[0] - 1) % len(acts)
        e.app.invalidate()

    @kb.add("down")
    def _(e):
        _b, _h, acts = parse_palette_input(cmd_buf.text, train_name_lookup)
        if acts:
            sel_idx[0] = (sel_idx[0] + 1) % len(acts)
        e.app.invalidate()

    @kb.add("escape", eager=True)
    @kb.add("c-k")
    @kb.add("c-c")
    def _(e):
        e.app.exit(result=None)

    style = Style.from_dict({"cmd-input": "bold fg:#ffd166"})
    app = configure_app(Application(
        layout=Layout(root, focused_element=cmd_win),
        key_bindings=kb,
        style=style,
        full_screen=True,
        output=out,
    ))
    try:
        return app.run()
    except (KeyboardInterrupt, EOFError):
        return None