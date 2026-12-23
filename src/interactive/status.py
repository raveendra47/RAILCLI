import threading
import time

from prompt_toolkit import Application
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.filters import Condition
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout.containers import HSplit, VSplit, Window
from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl
from prompt_toolkit.layout.layout import Layout
from prompt_toolkit.styles import Style

from src.display.status import print_status_result, _formation_station
from src.display.coach import rake_tokens
from src.services.coach_position import CoachPosition
from src.services.live_status import LiveStatus
from src.services.tui_kit import (
    BL, BR, BULLET, DEST, DOT, EM, H, NAV_MODULES, TL, TR, V,
    box_lines, consume_pending, cycle_theme, fit, get_theme,
    line_len, lines_to_ft, open_command_palette, record_recent_train,
    render_top_nav_bar, set_pending, trunc,
)
from src.services.ui import _make_output
from src.services.validators import validate_train

NOW = "\u25c9"          # ◉ current
OPEN = "\u25cb"         # ○ upcoming
WARN = "\u25b2"         # ▲ delay
ARROW_R = "\u25b6"      # ▶
ARROW_L = "\u25c0"      # ◀
ROUTE_ARROW = "\u2192"  # →
REFRESH_ICON = "\u21bb" # ↻

_DAYS = [(0, "Today"), (1, "Yesterday"), (2, "2d ago"), (3, "3d ago")]
_REFRESH_SECS = 60


def _clock(val) -> str:
    s = str(val or "").strip()
    return "" if s in ("", "SRC", "DSTN", "-") else s


def _parse_hhmm(hhmm: str) -> int | None:
    if not hhmm or ":" not in hhmm:
        return None
    try:
        h, m = hhmm.split(":", 1)
        return int(h) * 60 + int(m)
    except ValueError:
        return None


def _add_minutes(hhmm: str, delta: int) -> str:
    mins = _parse_hhmm(hhmm)
    if mins is None:
        return ""
    total = (mins + int(delta)) % 1440
    return f"{total // 60:02d}:{total % 60:02d}"


def _halt_minutes(sta: str, std: str) -> int | None:
    m1 = _parse_hhmm(sta)
    m2 = _parse_hhmm(std)
    if m1 is None or m2 is None:
        return None
    diff = (m2 - m1) % 1440
    return diff if 0 < diff <= 360 else None


def _stn_name_code(s: dict) -> tuple[str, str]:
    code = str(s.get("station_code") or "").strip()
    name = str(s.get("station_name") or "").split("(")[0].strip() or code
    return name, code


def _overall_delay(stations: list) -> int:
    delay = 0
    for s in stations:
        d = int(s.get("delay_arrival") or 0)
        if d > delay and s.get("actual_arrival"):
            delay = d
    return delay


def _calc_progress(stations: list, cur_code: str, train_status: str) -> int:
    if train_status == "reached_destination":
        return 100
    if train_status == "yet_to_start" or not cur_code or not stations:
        return 0
    cur_idx = next((i for i, s in enumerate(stations) if (s.get("station_code") or "") == cur_code), None)
    if cur_idx is None:
        return 0
    total_km = max((int(s.get("distance_km") or 0) for s in stations), default=0)
    cur_km = int(stations[cur_idx].get("distance_km") or 0)
    if total_km > 0 and cur_km > 0:
        return max(0, min(100, round(cur_km * 100 / total_km)))
    if len(stations) <= 1:
        return 100
    return max(0, min(100, round(cur_idx * 100 / (len(stations) - 1))))


def _build_route_items(stations: list, cur_code: str) -> list[tuple[dict, str, str, bool]]:
    valid = []
    for s in stations:
        name, code = _stn_name_code(s)
        if code:
            valid.append((s, name, code))
    if not valid:
        return []
    cur_idx = next((i for i, (_, _, c) in enumerate(valid) if cur_code and c == cur_code), None)
    last_idx = len(valid) - 1
    items = []
    for i, (s, name, _code) in enumerate(valid):
        if cur_idx is None:
            st = "upcoming"
        elif i < cur_idx:
            st = "passed"
        elif i == cur_idx:
            st = "current"
        elif i == cur_idx + 1:
            st = "next"
        else:
            st = "upcoming"
        items.append((s, name, st, i == last_idx))
    return items


def _label_frags(name: str, status: str, is_dest: bool, is_inspected: bool, limit: int, th: dict) -> list[tuple[str, str]]:
    short = name[:limit].upper()
    if status == "passed":
        txt = f"{DOT} {short}"
        sty = th["sel_bg"] if is_inspected else th["dim"]
    elif status == "current":
        suffix = " (Arrived)" if is_dest else " (Current)"
        txt = f"{NOW} {short}{suffix}"
        sty = th["sel_bg"] if is_inspected else th["accent"]
    elif status == "next":
        pfx = f"{DEST} " if is_dest else ""
        txt = f"{pfx}{OPEN} [NEXT] {short}"
        sty = th["sel_bg"] if is_inspected else th["accent_alt"]
    else:
        pfx = f"{DEST} " if is_dest else ""
        txt = f"{pfx}{OPEN} {short}"
        sty = th["sel_bg"] if is_inspected else th["text"]
    return [(sty, f" {txt} " if is_inspected else txt)]


def _choose_grid(items: list, body_target: int, inspect_idx: int, th: dict) -> tuple[int, int]:
    min_arrow = 5
    for limit in (18, 16, 14, 12, 10):
        for cols in (5, 4, 3, 2, 1):
            if cols > len(items):
                continue
            fits = True
            for i in range(0, len(items), cols):
                chunk = items[i:i + cols]
                row_min = sum(
                    line_len(_label_frags(n, st, d, (i + j) == inspect_idx, limit, th))
                    for j, (_s, n, st, d) in enumerate(chunk)
                ) + max(0, len(chunk) - 1) * min_arrow
                if row_min > body_target:
                    fits = False
                    break
            if fits:
                return cols, limit
    return 1, max(6, body_target - 16)


def interactive_status(initial_train: str | None = None, initial_day: int = 0) -> dict | None:
    """Interactive Live Train Status TUI with Station Inspector and live countdown."""
    pending = consume_pending("status")
    start_train = str(initial_train or pending.get("train") or "").strip()
    start_day = int(pending.get("day", initial_day) or 0)

    ls = LiveStatus()
    output = _make_output()
    lock = threading.Lock()

    size = output.get_size()
    term_w = max(92, size.columns or 124)
    term_h = max(25, size.rows or 30)

    frame_w = min(term_w, 146)
    inner_w = frame_w - 4
    inspector_h = 5
    coach_h = 5
    map_h = max(7, min(17, term_h - 17))

    state = {
        "train_no": start_train,
        "day_idx": next((i for i, (d, _) in enumerate(_DAYS) if d == start_day), 0),
        "data": None,
        "mode": "idle",        # "idle" | "loading" | "ready" | "error"
        "msg": "Enter a 5-digit train number and press [Enter]",
        "fetch_id": 0,
        "inspect_idx": 0,
        "grid_cols": 5,
        "auto_refresh": True,
        "countdown": _REFRESH_SECS,
        "stop_threads": False,
        "coach_data": None,
        "coach_cache": {},
        "coach_idx": 0,
        "nav_action": None,
    }

    app_ref: list[Application | None] = [None]

    def _invalidate():
        app = app_ref[0]
        if app is not None:
            app.invalidate()

    def _start_fetch(train_override: str | None = None, auto_focus_map: bool = True):
        raw = str(train_override if train_override is not None else train_buf.text).strip()
        ok, val = validate_train(raw)
        if not ok:
            with lock:
                state["mode"] = "error"
                state["msg"] = val
            _invalidate()
            return

        with lock:
            state["fetch_id"] += 1
            my_id = state["fetch_id"]
            state["train_no"] = val
            day_val = _DAYS[state["day_idx"]][0]
            state["mode"] = "loading"
            state["msg"] = f"Fetching live status for [{val}] ({_DAYS[state['day_idx']][1]})..."
            state["countdown"] = _REFRESH_SECS
        _invalidate()

        def worker():
            res = ls.get_status(val, start_day=day_val)
            with lock:
                if state["fetch_id"] != my_id or state["stop_threads"]:
                    return
                if "error" in res:
                    state["data"] = res
                    state["mode"] = "error"
                    state["msg"] = str(res["error"])
                else:
                    state["data"] = res
                    state["mode"] = "ready"
                    state["msg"] = "Live telemetry updated"
                    stations = res.get("stations") or []
                    cur = str(res.get("current_station_code") or "")
                    items = _build_route_items(stations, cur)
                    # Focus [NEXT] stop if present, else current stop
                    nxt_i = next((i for i, (_, _, st, _) in enumerate(items) if st == "next"), None)
                    cur_i = next((i for i, (_, _, st, _) in enumerate(items) if st == "current"), 0)
                    state["inspect_idx"] = nxt_i if nxt_i is not None else cur_i
                    record_recent_train(
                        str(res.get("train_number") or val),
                        str(res.get("train_name") or ""),
                        _overall_delay(stations),
                    )
            if "error" not in res:
                _station = _formation_station(res)
                _key = (val, _station)
                with lock:
                    _cdata = state["coach_cache"].get(_key, False)
                if _cdata is False:
                    try:
                        _fetched = CoachPosition().get_coach_position(val, _station)
                        _cdata = _fetched if _fetched and not _fetched.get("error") else None
                    except Exception:
                        _cdata = None
                    with lock:
                        if state["fetch_id"] == my_id:
                            state["coach_cache"][_key] = _cdata
                with lock:
                    if state["fetch_id"] == my_id and not state["stop_threads"]:
                        state["coach_data"] = _cdata
                        _n = len((_cdata or {}).get("coaches") or [])
                        if state["coach_idx"] > _n:
                            state["coach_idx"] = 0
            if auto_focus_map and app_ref[0] is not None:
                app_ref[0].layout.focus(map_win)
            _invalidate()

        threading.Thread(target=worker, daemon=True).start()

    # Background auto-refresh countdown ticker
    def _ticker():
        while True:
            time.sleep(1.0)
            do_refresh = False
            with lock:
                if state["stop_threads"]:
                    return
                if state["mode"] == "ready" and state["auto_refresh"] and state["train_no"]:
                    state["countdown"] -= 1
                    if state["countdown"] <= 0:
                        state["countdown"] = _REFRESH_SECS
                        do_refresh = True
            if do_refresh:
                _start_fetch(state["train_no"], auto_focus_map=False)
            else:
                _invalidate()

    threading.Thread(target=_ticker, daemon=True).start()

    def _on_train_accept(buf):
        _start_fetch(buf.text, auto_focus_map=True)
        return True

    train_buf = Buffer(multiline=False, accept_handler=_on_train_accept)
    if start_train:
        train_buf.text = start_train
        train_buf.cursor_position = len(start_train)

    train_win = Window(
        BufferControl(buffer=train_buf),
        width=7,
        height=1,
        style="class:train-input",
        dont_extend_width=True,
        dont_extend_height=True,
    )

    def _focused_win():
        app = app_ref[0]
        return app.layout.current_window if app is not None else train_win

    # ── Renderers ──
    def _top_nav():
        return render_top_nav_bar("status", frame_w)

    def _outer_top():
        th = get_theme()
        lbl = f" {DEST} INDIAN RAILWAYS - LIVE TRAIN STATUS (INTERACTIVE) {DEST} "
        dashes = max(0, frame_w - 2 - len(lbl))
        ld = dashes // 2
        rd = dashes - ld
        return FormattedText([(th["border"], TL + H * ld), (th["title"], lbl), (th["border"], H * rd + TR)])

    def _outer_bottom():
        th = get_theme()
        lbl = " [<-/->] Inspect Stop | [T] Switch Train | [C] Coach | [D] Day | [R] Refresh | [F] Fare | [Ctrl+K] Command | [Esc] Back "
        clean = trunc(lbl, frame_w - 6)
        dashes = max(0, frame_w - 2 - len(clean))
        ld = dashes // 2
        rd = dashes - ld
        return FormattedText([(th["border"], BL + H * ld), (th["text"], clean), (th["border"], H * rd + BR)])

    def _hdr1_left():
        th = get_theme()
        active = _focused_win() == train_win
        brk = th["focus"] if active else th["border"]
        return FormattedText([(th["border"], V + " "), (th["text"], "Train: "), (brk, "[")])

    def _hdr1_right():
        th = get_theme()
        active = _focused_win() == train_win
        brk = th["focus"] if active else th["border"]
        with lock:
            data = state["data"]
            day_lbl = _DAYS[state["day_idx"]][1]
            cd = state["countdown"]
            auto_r = state["auto_refresh"]
            mode = state["mode"]

        rem_w = max(20, frame_w - 17)  # left(10) + input(7)
        if data and "error" not in data:
            tname = str(data.get("train_name") or "").upper()
            for sep in (" - ", " \u2013 ", " \u2014 "):
                tname = tname.replace(sep, f" {ROUTE_ARROW} ")
            dt = str(data.get("date") or day_lbl)
            st = str(data.get("train_status") or "")
            if st == "cancelled":
                st_lbl, st_sty = "CANCELLED", th["err"]
            elif st == "terminated":
                st_lbl, st_sty = "TERMINATED", th["warn"]
            elif st == "yet_to_start":
                st_lbl, st_sty = "YET TO START", th["accent_alt"]
            elif st == "reached_destination":
                st_lbl, st_sty = "ARRIVED", th["ok"]
            else:
                st_lbl, st_sty = "RUNNING", th["ok"]

            left = [(brk, "] "), (th["accent"], trunc(tname, 36))]
            cd_txt = f"{REFRESH_ICON} {cd}s" if auto_r else "PAUSED"
            right = [
                (th["dim"], "[ "), (th["accent"], dt), (th["dim"], " ] [ "),
                (th["text"], "STATUS: "), (st_sty, st_lbl), (th["dim"], " ] [ "),
                (th["accent_alt"] if auto_r else th["dim"], cd_txt), (th["dim"], " ]"),
            ]
        else:
            left = [(brk, "] "), (th["dim"], f"Start: {day_lbl} ([D] change)")]
            right = [(th["warn"] if mode == "loading" else th["dim"], f"[ {mode.upper()} ]")]

        inner_rem = rem_w - 2  # trailing " │"
        gap = max(1, inner_rem - line_len(left) - line_len(right))
        return FormattedText(fit(left + [("", " " * gap)] + right, inner_rem) + [(th["border"], " " + V)])

    def _hdr_telemetry():
        th = get_theme()
        with lock:
            data = state["data"]
            mode = state["mode"]
            msg = state["msg"]

        if not data or "error" in data:
            sty = th["err"] if mode == "error" else (th["warn"] if mode == "loading" else th["dim"])
            row1 = [(th["border"], V + " ")] + fit([(sty, f"  {msg}")], inner_w) + [(th["border"], " " + V)]
            row2 = [(th["border"], V + " ")] + fit([], inner_w) + [(th["border"], " " + V)]
            return lines_to_ft([row1, row2])

        stations = data.get("stations") or []
        cur_code = str(data.get("current_station_code") or "")
        st = str(data.get("train_status") or "")
        if st == "reached_destination" and stations and not cur_code:
            cur_code = str(stations[-1].get("station_code") or "")

        cur_s = next((s for s in stations if (s.get("station_code") or "") == cur_code), None)
        cur_i = next((i for i, s in enumerate(stations) if (s.get("station_code") or "") == cur_code), None)
        nxt_s = stations[cur_i + 1] if (cur_i is not None and cur_i + 1 < len(stations)) else None
        if st == "yet_to_start" and stations:
            cur_s = stations[0]
            nxt_s = stations[1] if len(stations) > 1 else None

        # Line 2: At station
        line2: list[tuple[str, str]] = []
        if cur_s:
            nm, cd = _stn_name_code(cur_s)
            arr = _clock(cur_s.get("actual_arrival")) or _clock(cur_s.get("scheduled_arrival"))
            dep = _clock(cur_s.get("actual_departure")) or _clock(cur_s.get("scheduled_departure"))
            verb = "Departs " if st == "yet_to_start" else ("Arrived " if st == "reached_destination" else "At ")
            bits = [b for b in (f"ARR {arr}" if arr else "", f"DEP {dep}" if dep else "") if b]
            line2 = [
                (th["text"], verb),
                (th["accent"], f"{nm.upper()} ({cd})"),
                (th["text"], ("   " + f" {BULLET} ".join(bits)) if bits else ""),
            ]

        # Line 3: Next stop + delay + progress
        delay = int(nxt_s.get("delay_arrival") or 0) if nxt_s else 0
        if not delay:
            delay = _overall_delay(stations)
        pct = _calc_progress(stations, cur_code, st)

        left3: list[tuple[str, str]] = []
        if nxt_s and st != "reached_destination":
            nm, cd = _stn_name_code(nxt_s)
            sch = _clock(nxt_s.get("scheduled_arrival"))
            left3.append((th["text"], "Next Stop: "))
            left3.append((th["accent"], f"{nm.upper()} ({cd})"))
            if sch:
                left3.append((th["text"], f"  SCH {sch}"))
            left3.append(("", "  "))

        if st not in ("cancelled", "yet_to_start"):
            if delay > 0:
                left3.extend([(th["err"], "[ "), (th["warn"], f"{WARN} "), (th["err"], f"+{delay} min DELAY ]")])
            else:
                left3.extend([(th["ok"], "[ ON TIME ]")])

        bar_w = 16
        filled = round(bar_w * pct / 100)
        right3 = [
            (th["dim"], "Progress: ["),
            (th["text"], "\u2588" * filled),
            (th["dim"], "." * (bar_w - filled) + "] "),
            (th["text"], f"{pct}% Covered"),
        ]
        gap3 = max(1, inner_w - line_len(left3) - line_len(right3))
        row2 = [(th["border"], V + " ")] + fit(line2, inner_w) + [(th["border"], " " + V)]
        row3 = [(th["border"], V + " ")] + fit(left3 + [("", " " * gap3)] + right3, inner_w) + [(th["border"], " " + V)]
        return lines_to_ft([row2, row3])

    def _render_coach():
        th = get_theme()
        with lock:
            cdata = state["coach_data"]
            mode = state["mode"]
            cidx = state["coach_idx"]
            train_no = state["train_no"]

        rows: list[list[tuple[str, str]]] = []
        coaches = (cdata or {}).get("coaches") or []
        if cdata and coaches:
            station = str(cdata.get("formation_station") or "")
            sel_code = str(coaches[cidx - 1].get("code") or "") if 1 <= cidx <= len(coaches) else ""
            rows.append([(th["dim"], f"  Coach rake (from {station}):" if station else "  Coach rake:")])
            for group in rake_tokens(cdata, sel_code, inner_w):
                frags: list[tuple[str, str]] = []
                for j, item in enumerate(group):
                    if j:
                        frags.append((th["dim"], "="))
                    frags.append((th["sel_bg"] if item.get("selected") else th["text"], item["label"]))
                rows.append(frags)
                sel_i = next((i for i, it in enumerate(group) if it.get("selected")), None)
                if sel_i is not None:
                    center = sum(len(it["label"]) + 1 for it in group[:sel_i]) + len(group[sel_i]["label"]) // 2
                    sel_coach = coaches[cidx - 1]
                    helper = f"← YOU ARE HERE · {sel_coach.get('code')} · {sel_coach.get('label') or sel_coach.get('chip') or 'Coach'}"
                    start = min(center, max(0, inner_w - len(helper)))
                    rows.append([("", " " * start), (th["accent"], helper)])
        elif mode == "loading":
            rows = [[(th["dim"], "  Coach rake: loading…")]]
        elif mode == "ready":
            rows = [[(th["dim"], "  Coach composition unavailable for this train")]]
        else:
            rows = [[(th["dim"], "  Coach rake will appear here once a train is loaded.")]]

        while len(rows) < coach_h:
            rows.append([])
        rows = rows[:coach_h]
        framed = [[(th["border"], V + " ")] + fit(r, inner_w) + [(th["border"], " " + V)] for r in rows]
        return lines_to_ft(framed)

    def _render_map():
        th = get_theme()
        with lock:
            data = state["data"]
            inspect_idx = state["inspect_idx"]

        if not data or "error" in data:
            rows = [
                [],
                [(th["dim"], "  Type a 5-digit train number in the top bar and press [Enter].")],
                [(th["dim"], "  Once loaded, use [<-/->] to inspect any station's platform, timings, and halt.")],
            ]
            while len(rows) < map_h:
                rows.append([])
            framed = [[(th["border"], V + " ")] + fit(r, inner_w) + [(th["border"], " " + V)] for r in rows]
            return lines_to_ft(framed)

        stations = data.get("stations") or []
        cur_code = str(data.get("current_station_code") or "")
        st = str(data.get("train_status") or "")
        if st == "yet_to_start":
            cur_code = ""
        elif st == "reached_destination" and stations and not cur_code:
            cur_code = str(stations[-1].get("station_code") or "")

        items = _build_route_items(stations, cur_code)
        if not items:
            rows = [[(th["dim"], "  No station route data available.")]]
            while len(rows) < map_h:
                rows.append([])
            framed = [[(th["border"], V + " ")] + fit(r, inner_w) + [(th["border"], " " + V)] for r in rows]
            return lines_to_ft(framed)

        inspect_idx = max(0, min(inspect_idx, len(items) - 1))
        right_rail = max(44, inner_w - 2)
        body_target = max(30, right_rail - 10)
        cols, name_limit = _choose_grid(items, body_target, inspect_idx, th)

        with lock:
            state["inspect_idx"] = inspect_idx
            state["grid_cols"] = cols

        chunks = [items[i:i + cols] for i in range(0, len(items), cols)]
        last_row = len(chunks) - 1

        def _trk_sty(target_status: str) -> str:
            return th["dim"] if target_status == "passed" else th["accent"]

        def _arr_frag(direction: str, length: int, sty: str) -> tuple[str, str]:
            dashes = max(1, length - 3)
            if direction == "right":
                return (sty, " " + H * dashes + ARROW_R + " ")
            return (sty, " " + ARROW_L + H * dashes + " ")

        map_lines: list[list[tuple[str, str]]] = []
        inspected_line_pos = 0

        for row_idx, chunk in enumerate(chunks):
            is_even = row_idx % 2 == 0
            is_last = row_idx == last_row
            base_i = row_idx * cols
            indexed = [(base_i + j, it) for j, it in enumerate(chunk)]
            display = indexed if is_even else list(reversed(indexed))

            labels = [
                _label_frags(n, st_i, is_d, real_i == inspect_idx, name_limit, th)
                for real_i, (_s, n, st_i, is_d) in display
            ]
            statuses = [it[2] for _, it in display]
            k = len(display)

            if any(real_i == inspect_idx for real_i, _ in display):
                inspected_line_pos = len(map_lines)

            full_row = (k == cols and k > 1) or (not is_last and k > 1)
            body: list[tuple[str, str]] = []
            if full_row:
                labels_w = sum(line_len(lb) for lb in labels)
                gaps = k - 1
                total_arr = max(gaps * 5, body_target - labels_w)
                base_w, rem = divmod(total_arr, gaps)
                for j, lb in enumerate(labels):
                    body.extend(lb)
                    if j < gaps:
                        aw = base_w + (1 if j < rem else 0)
                        t_st = statuses[j + 1] if is_even else statuses[j]
                        body.append(_arr_frag("right" if is_even else "left", aw, _trk_sty(t_st)))
            else:
                for j, lb in enumerate(labels):
                    body.extend(lb)
                    if j < k - 1:
                        t_st = statuses[j + 1] if is_even else statuses[j]
                        body.append(_arr_frag("right" if is_even else "left", 6, _trk_sty(t_st)))

            entry_sty = _trk_sty(chunk[0][2])
            next_sty = _trk_sty(chunks[row_idx + 1][0][2]) if not is_last else th["dim"]
            bw = line_len(body)

            line: list[tuple[str, str]] = []
            if is_even:
                line.append(("", "      ") if row_idx == 0 else (entry_sty, " " + BL + H * 2 + ARROW_R + " "))
                line.extend(body)
                if not is_last:
                    dashes = max(1, right_rail - (6 + bw) - 1)
                    line.append((next_sty, " " + H * dashes + TR))
            else:
                if is_last and k < cols:
                    pad_l = max(0, right_rail - 4 - bw)
                    line.append(("", " " * pad_l))
                    line.extend(body)
                    line.append((entry_sty, " " + ARROW_L + H * 2 + BR))
                else:
                    line.append(("", "      ") if is_last else (next_sty, " " + TL + H * 3 + " "))
                    line.extend(body)
                    extra_r = max(0, body_target - bw)
                    line.append((entry_sty, " " + ARROW_L + H * (2 + extra_r) + BR))
            map_lines.append(line)

            if not is_last:
                if is_even:
                    map_lines.append([("", " " * right_rail), (next_sty, V)])
                else:
                    map_lines.append([(next_sty, " " + V)])

        # Scroll window vertically if route exceeds map_h - 1 (reserving 1 row for legend)
        avail_lines = max(3, map_h - 1)
        if len(map_lines) > avail_lines:
            start_l = max(0, min(inspected_line_pos - avail_lines // 2, len(map_lines) - avail_lines))
            shown_lines = map_lines[start_l:start_l + avail_lines]
        else:
            shown_lines = list(map_lines)
            while len(shown_lines) < avail_lines:
                shown_lines.append([])

        legend = [
            (th["dim"], f" {DOT} passed (dim)   "),
            (th["accent"], f"{NOW} current   "),
            (th["accent_alt"], f"{OPEN} upcoming   "),
            (th["accent_alt"], f"{DEST} destination   "),
            (th["dim"], f"[Stop {inspect_idx + 1}/{len(items)}]"),
        ]
        shown_lines.append(legend)

        framed = [[(th["border"], V + " ")] + fit(r, inner_w) + [(th["border"], " " + V)] for r in shown_lines]
        return lines_to_ft(framed)

    def _render_inspector():
        th = get_theme()
        with lock:
            data = state["data"]
            inspect_idx = state["inspect_idx"]

        iw = inner_w - 2
        if not data or "error" in data or not (data.get("stations") or []):
            rows = [[(th["dim"], "  Select a train to inspect per-station platform, timings, and journey telemetry.")]]
            b = box_lines("STATION INSPECTOR", rows, inner_w, inspector_h, focused=False)
            framed = [[(th["border"], V + " ")] + line + [(th["border"], " " + V)] for line in b]
            return lines_to_ft(framed)

        stations = [s for s in (data.get("stations") or []) if s.get("station_code")]
        idx = max(0, min(inspect_idx, len(stations) - 1))
        stn = stations[idx]
        nm, cd = _stn_name_code(stn)

        pf = str(stn.get("platform") or EM)
        sta = _clock(stn.get("scheduled_arrival"))
        std = _clock(stn.get("scheduled_departure"))
        act_a = _clock(stn.get("actual_arrival"))
        act_d = _clock(stn.get("actual_departure"))
        del_a = int(stn.get("delay_arrival") or 0)
        del_d = int(stn.get("delay_departure") or 0)

        exp_a = act_a or (_add_minutes(sta, del_a) if sta else "")
        exp_d = act_d or (_add_minutes(std, del_d) if std else "")

        arr_val = f"{sta or EM} / {exp_a or EM}" if (sta or exp_a) else "SOURCE"
        arr_del = f" (+{del_a}m)" if del_a > 0 else (" (On time)" if sta else "")
        dep_val = f"{std or EM} / {exp_d or EM}" if (std or exp_d) else "DEST"
        dep_del = f" (+{del_d}m)" if del_d > 0 else (" (On time)" if std else "")

        dist = int(stn.get("distance_km") or 0)
        day = int(stn.get("day") or 1)
        halt = _halt_minutes(sta, std)
        telem = f"{dist:,} km {BULLET} Day {day}" + (f" {BULLET} Halt {halt}m" if halt else "")

        c1 = max(12, int(iw * 0.14))
        c2 = max(24, int(iw * 0.29))
        c3 = max(24, int(iw * 0.29))
        c4 = max(16, iw - c1 - c2 - c3 - 3)

        def _col(frags, w):
            pad_l = max(0, (w - line_len(frags)) // 2)
            return fit([("", " " * pad_l)] + frags, w)

        r_hdr = (
            _col([(th["dim"], "PLATFORM")], c1) + [(th["border"], V)]
            + _col([(th["dim"], "ARRIVAL (SCH / EXP)")], c2) + [(th["border"], V)]
            + _col([(th["dim"], "DEPARTURE (SCH / EXP)")], c3) + [(th["border"], V)]
            + _col([(th["dim"], "JOURNEY TELEMETRY")], c4)
        )
        r_val = (
            _col([(th["accent_alt"], pf)], c1) + [(th["border"], V)]
            + _col([(th["text"], arr_val), (th["err"] if del_a > 0 else th["ok"], arr_del)], c2) + [(th["border"], V)]
            + _col([(th["text"], dep_val), (th["err"] if del_d > 0 else th["ok"], dep_del)], c3) + [(th["border"], V)]
            + _col([(th["text"], telem)], c4)
        )

        title = f"STATION INSPECTOR  {BULLET}  {nm.upper()} ({cd})"
        b = box_lines(title, [r_hdr, r_val], inner_w, inspector_h, focused=False)
        framed = [[(th["border"], V + " ")] + line + [(th["border"], " " + V)] for line in b]
        return lines_to_ft(framed)

    map_win = Window(
        FormattedTextControl(_render_map, focusable=True, show_cursor=False),
        width=frame_w,
        height=map_h,
        dont_extend_width=True,
        dont_extend_height=True,
    )

    root = HSplit([
        Window(FormattedTextControl(_top_nav, show_cursor=False), width=frame_w, height=1, dont_extend_width=True, dont_extend_height=True),
        Window(FormattedTextControl(_outer_top, show_cursor=False), width=frame_w, height=1, dont_extend_width=True, dont_extend_height=True),
        VSplit([
            Window(FormattedTextControl(_hdr1_left, show_cursor=False), width=10, height=1, dont_extend_width=True, dont_extend_height=True),
            train_win,
            Window(FormattedTextControl(_hdr1_right, show_cursor=False), width=max(20, frame_w - 17), height=1, dont_extend_width=True, dont_extend_height=True),
        ]),
        Window(FormattedTextControl(_hdr_telemetry, show_cursor=False), width=frame_w, height=2, dont_extend_width=True, dont_extend_height=True),
        Window(FormattedTextControl(_render_coach, show_cursor=False), width=frame_w, height=coach_h, dont_extend_width=True, dont_extend_height=True),
        map_win,
        Window(FormattedTextControl(_render_inspector, show_cursor=False), width=frame_w, height=inspector_h, dont_extend_width=True, dont_extend_height=True),
        Window(FormattedTextControl(_outer_bottom, show_cursor=False), width=frame_w, height=1, dont_extend_width=True, dont_extend_height=True),
    ])

    @Condition
    def not_in_input():
        return _focused_win() != train_win

    kb = KeyBindings()

    @kb.add("tab")
    def _(e):
        e.app.layout.focus(map_win if e.app.layout.current_window == train_win else train_win)

    @kb.add("t", filter=not_in_input)
    @kb.add("T", filter=not_in_input)
    def _(e):
        e.app.layout.focus(train_win)

    @kb.add("left", filter=not_in_input)
    def _(e):
        with lock:
            state["inspect_idx"] = max(0, state["inspect_idx"] - 1)
        e.app.invalidate()

    @kb.add("right", filter=not_in_input)
    def _(e):
        with lock:
            stns = (state["data"] or {}).get("stations") or []
            if stns:
                state["inspect_idx"] = min(len(stns) - 1, state["inspect_idx"] + 1)
        e.app.invalidate()

    @kb.add("up", filter=not_in_input)
    def _(e):
        with lock:
            state["inspect_idx"] = max(0, state["inspect_idx"] - state["grid_cols"])
        e.app.invalidate()

    @kb.add("down", filter=not_in_input)
    def _(e):
        with lock:
            stns = (state["data"] or {}).get("stations") or []
            if stns:
                state["inspect_idx"] = min(len(stns) - 1, state["inspect_idx"] + state["grid_cols"])
        e.app.invalidate()

    @kb.add("c", filter=not_in_input)
    def _(e):
        with lock:
            n = len((state["coach_data"] or {}).get("coaches") or [])
            state["coach_idx"] = (state["coach_idx"] + 1) % (n + 1) if n else 0
        e.app.invalidate()

    @kb.add("C", filter=not_in_input)
    def _(e):
        with lock:
            n = len((state["coach_data"] or {}).get("coaches") or [])
            state["coach_idx"] = (state["coach_idx"] - 1) % (n + 1) if n else 0
        e.app.invalidate()

    @kb.add("d", filter=not_in_input)
    @kb.add("D", filter=not_in_input)
    def _(e):
        with lock:
            state["day_idx"] = (state["day_idx"] + 1) % len(_DAYS)
            tnum = state["train_no"]
        if tnum:
            _start_fetch(tnum, auto_focus_map=False)
        else:
            e.app.invalidate()

    @kb.add("p", filter=not_in_input)
    @kb.add("P", filter=not_in_input)
    def _(e):
        with lock:
            state["auto_refresh"] = not state["auto_refresh"]
        e.app.invalidate()

    @kb.add("r", filter=not_in_input)
    @kb.add("R", filter=not_in_input)
    @kb.add("c-r")
    def _(e):
        if state["train_no"] or train_buf.text.strip():
            _start_fetch(auto_focus_map=False)

    @kb.add("f", filter=not_in_input)
    @kb.add("F", filter=not_in_input)
    def _(e):
        with lock:
            tnum = state["train_no"]
            state["stop_threads"] = True
            state["nav_action"] = {"module": "fare", "train": tnum}
        set_pending("fare", {"train": tnum})
        e.app.exit()

    @kb.add("c-t")
    def _(e):
        cycle_theme()
        e.app.invalidate()

    @kb.add("c-k")
    def _(e):
        with lock:
            state["stop_threads"] = True
            state["nav_action"] = {"module": "__palette__"}
        e.app.exit()

    for _fk, _mod, _flbl, _mname in NAV_MODULES:
        @kb.add(_fk)
        def _(e, target=_mod):
            if target == "status":
                return
            with lock:
                state["stop_threads"] = True
                state["nav_action"] = {"module": target}
            e.app.exit()

    @kb.add("escape")
    @kb.add("c-c")
    def _(e):
        with lock:
            state["stop_threads"] = True
        e.app.exit()

    @kb.add("q", filter=not_in_input)
    @kb.add("Q", filter=not_in_input)
    def _(e):
        with lock:
            state["stop_threads"] = True
        e.app.exit()

    style = Style.from_dict({"train-input": "bold fg:ansibrightcyan"})
    app = Application(
        layout=Layout(root, focused_element=map_win if start_train else train_win),
        key_bindings=kb,
        style=style,
        full_screen=True,
        output=output,
    )
    app_ref[0] = app

    if start_train:
        _start_fetch(start_train, auto_focus_map=True)

    try:
        app.run()
    except (KeyboardInterrupt, EOFError):
        pass
    finally:
        with lock:
            state["stop_threads"] = True

    nav = state["nav_action"]
    if nav and nav.get("module") == "__palette__":
        act = open_command_palette(output=output)
        if act:
            return act
        return interactive_status(state["train_no"] or None, _DAYS[state["day_idx"]][0])
    if nav:
        return nav

    if state["data"]:
        _coach = None
        try:
            _res = CoachPosition().get_coach_position(state["train_no"], _formation_station(state["data"]))
            if _res and not _res.get("error"):
                _coach = _res
        except Exception:
            _coach = None
        print_status_result(state["data"], coach_data=_coach)
    return None