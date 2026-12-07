import threading
import time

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

from src.display.station import filter_station_trains, format_board_row, print_station_result
from src.services.station_live import StationLive
from src.services.train_between import TrainsBetweenStations
from src.services.tui_kit import (
    BL, BR, BULLET, CROSS, DEST, DOT, EM, H, NAV_MODULES, PTR, TL, TR, V,
    box_lines, consume_pending, cycle_theme, fit, get_theme, line_len,
    lines_to_ft, open_command_palette, render_top_nav_bar, set_pending, trunc,
)
from src.services.ui import _make_output
from src.services.validators import validate_station

_WINDOWS = [2, 4, 8]
_FILTERS = [("all", "All"), ("arrivals", "Arrivals"), ("departures", "Departures")]
_REFRESH_SECS = 60


def _extract_code(text: str) -> str:
    return str(text or "").split(" - ", 1)[0].strip().upper()


def interactive_station(initial_station: str | None = None, initial_hours: int = 4) -> dict | None:
    """Interactive Live Station Status Concourse Board TUI."""
    pending = consume_pending("station")
    start_stn = str(initial_station or pending.get("station") or "").strip().upper()
    start_wh = int(pending.get("hours", initial_hours) or 4)
    start_win_idx = next((i for i, w in enumerate(_WINDOWS) if w == start_wh), 1)

    sl = StationLive()
    tb = TrainsBetweenStations()
    output = _make_output()
    lock = threading.Lock()

    stn_names: dict[str, str] = {}
    for entry in tb.station_list:
        if " - " in entry:
            c, n = entry.split(" - ", 1)
            stn_names[c.strip().upper()] = n.strip()

    size = output.get_size()
    term_w = max(92, size.columns or 124)
    term_h = max(24, size.rows or 30)

    frame_w = min(term_w, 146)
    inner_w = frame_w - 4
    ctrl_h = 3
    board_h = max(10, min(20, term_h - 9))

    avail_top = inner_w - 2
    w_win = 24
    w_flt = 34
    w_stn = max(28, avail_top - w_win - w_flt)
    buf_w = max(14, w_stn - 12)  # "│ Code: [" (9) + buf_w + "] │" (3)

    state = {
        "station_code": start_stn,
        "win_idx": start_win_idx,
        "filter_idx": 0,
        "data": None,
        "mode": "idle",        # "idle" | "loading" | "ready" | "error"
        "msg": "Enter a station code (e.g. SC, BZA, TNKU) and press [Enter]",
        "fetch_id": 0,
        "sel_row": 0,
        "scroll": 0,
        "auto_refresh": True,
        "countdown": _REFRESH_SECS,
        "stop_threads": False,
        "nav_action": None,
    }

    app_ref: list[Application | None] = [None]

    def _invalidate():
        app = app_ref[0]
        if app is not None:
            app.invalidate()

    def _filtered_trains() -> list[dict]:
        data = state["data"]
        if not data or "error" in data:
            return []
        f_key = _FILTERS[state["filter_idx"]][0]
        return filter_station_trains(data.get("trains") or [], f_key)

    def _start_fetch(code_override: str | None = None, auto_focus_board: bool = True):
        raw = _extract_code(code_override if code_override is not None else stn_buf.text)
        ok, val = validate_station(raw)
        if not ok:
            with lock:
                state["mode"] = "error"
                state["msg"] = val
            _invalidate()
            return

        with lock:
            state["fetch_id"] += 1
            my_id = state["fetch_id"]
            state["station_code"] = val
            wh = _WINDOWS[state["win_idx"]]
            state["mode"] = "loading"
            state["msg"] = f"Fetching live station board for [{val}] (next {wh}h)..."
            state["countdown"] = _REFRESH_SECS
            state["sel_row"] = 0
            state["scroll"] = 0
        _invalidate()

        def worker():
            res = sl.get_station_status(val, window_hours=wh)
            with lock:
                if state["fetch_id"] != my_id or state["stop_threads"]:
                    return
                state["data"] = res
                if res.get("error"):
                    state["mode"] = "error"
                    state["msg"] = str(res["error"])
                else:
                    state["mode"] = "ready"
                    state["msg"] = "Board updated"
            if auto_focus_board and app_ref[0] is not None:
                app_ref[0].layout.focus(board_win)
            _invalidate()

        threading.Thread(target=worker, daemon=True).start()

    def _ticker():
        while True:
            time.sleep(1.0)
            do_refresh = False
            with lock:
                if state["stop_threads"]:
                    return
                if state["mode"] == "ready" and state["auto_refresh"] and state["station_code"]:
                    state["countdown"] -= 1
                    if state["countdown"] <= 0:
                        state["countdown"] = _REFRESH_SECS
                        do_refresh = True
            if do_refresh:
                _start_fetch(state["station_code"], auto_focus_board=False)
            else:
                _invalidate()

    threading.Thread(target=_ticker, daemon=True).start()

    def _on_stn_accept(buf):
        _start_fetch(buf.text, auto_focus_board=True)
        return True

    stn_buf = Buffer(
        completer=tb.station_completer,
        complete_while_typing=True,
        multiline=False,
        accept_handler=_on_stn_accept,
    )
    if start_stn:
        init_txt = f"{start_stn} - {stn_names[start_stn]}" if start_stn in stn_names else start_stn
        stn_buf.text = init_txt
        stn_buf.cursor_position = len(init_txt)

    stn_win = Window(
        BufferControl(buffer=stn_buf),
        width=buf_w,
        height=1,
        style="class:stn-input",
        dont_extend_width=True,
        dont_extend_height=True,
    )

    def _focused_win():
        app = app_ref[0]
        return app.layout.current_window if app is not None else stn_win

    # ── Renderers ──
    def _top_nav():
        return render_top_nav_bar("station", frame_w)

    def _outer_top():
        th = get_theme()
        lbl = f" {DEST} INDIAN RAILWAYS - LIVE STATION BOARD {DEST} "
        dashes = max(0, frame_w - 2 - len(lbl))
        ld = dashes // 2
        rd = dashes - ld
        return FormattedText([(th["border"], TL + H * ld), (th["title"], lbl), (th["border"], H * rd + TR)])

    def _outer_bottom():
        th = get_theme()
        lbl = " [Tab] Switch | [1/2/3] Window | [F] Filter | [R] Refresh | [Enter/L] Live Track | [Ctrl+K] Command | [Esc] Back "
        clean = trunc(lbl, frame_w - 6)
        dashes = max(0, frame_w - 2 - len(clean))
        ld = dashes // 2
        rd = dashes - ld
        return FormattedText([(th["border"], BL + H * ld), (th["text"], clean), (th["border"], H * rd + BR)])

    def _stn_border():
        th = get_theme()
        return th["focus"] if _focused_win() == stn_win else th["border"]

    def _stn_top():
        th = get_theme()
        b_sty = _stn_border()
        t_sty = th["focus"] if _focused_win() == stn_win else th["title"]
        lbl = " STATION "
        d = max(0, w_stn - 2 - len(lbl))
        return FormattedText([(b_sty, TL + H * (d // 2)), (t_sty, lbl), (b_sty, H * (d - d // 2) + TR)])

    def _stn_left():
        th = get_theme()
        b_sty = _stn_border()
        brk = th["focus"] if _focused_win() == stn_win else th["dim"]
        return FormattedText([(b_sty, V + " "), (th["text"], "Code: "), (brk, "[")])

    def _stn_right():
        th = get_theme()
        b_sty = _stn_border()
        brk = th["focus"] if _focused_win() == stn_win else th["dim"]
        return FormattedText([(brk, "]"), ("", " "), (b_sty, V)])

    def _stn_bot():
        b_sty = _stn_border()
        return FormattedText([(b_sty, BL + H * (w_stn - 2) + BR)])

    def _render_window_box():
        th = get_theme()
        focused = _focused_win() == win_box_win
        with lock:
            wi = state["win_idx"]
        iw = w_win - 2
        pills: list[tuple[str, str]] = []
        for idx, hrs in enumerate(_WINDOWS):
            if idx:
                pills.append(("", " "))
            sty = th["sel_bg"] if idx == wi else th["text"]
            pills.append((sty, f"[ {hrs}h ]"))
        pad_l = max(0, (iw - line_len(pills)) // 2)
        rows = [[("", " " * pad_l)] + pills]
        return lines_to_ft(box_lines("TIME WINDOW", rows, w_win, ctrl_h, focused=focused))

    def _render_filter_box():
        th = get_theme()
        focused = _focused_win() == flt_box_win
        with lock:
            fi = state["filter_idx"]
        iw = w_flt - 2
        pills: list[tuple[str, str]] = []
        for idx, (_key, lbl) in enumerate(_FILTERS):
            if idx:
                pills.append(("", " "))
            sty = th["alt_bg"] if idx == fi else th["text"]
            pills.append((sty, f"[ {lbl} ]"))
        pad_l = max(0, (iw - line_len(pills)) // 2)
        rows = [[("", " " * pad_l)] + pills]
        return lines_to_ft(box_lines("FILTER", rows, w_flt, ctrl_h, focused=focused))

    def _render_telemetry():
        th = get_theme()
        with lock:
            mode = state["mode"]
            msg = state["msg"]
            code = state["station_code"] or _extract_code(stn_buf.text) or "---"
            data = state["data"]
            wh = _WINDOWS[state["win_idx"]]
            cd = state["countdown"]
            auto_r = state["auto_refresh"]
            shown_cnt = len(_filtered_trains())

        sname = ""
        if data and not data.get("error"):
            sname = str(data.get("station_name") or "").upper()
        if not sname and code in stn_names:
            sname = stn_names[code].upper()

        if mode == "ready":
            stn_disp = f"{code} ({trunc(sname, 20)})" if sname else code
            left = [
                (th["ok"], f"{DOT} LIVE"),
                (th["dim"], f" {BULLET} "),
                (th["accent_alt"], stn_disp),
                (th["dim"], f" {BULLET} "),
                (th["text"], f"Showing {shown_cnt} train" + ("" if shown_cnt == 1 else "s") + f" in next {wh}h"),
            ]
        elif mode == "loading":
            left = [(th["warn"], f"{DOT} LOADING"), (th["dim"], f" {BULLET} "), (th["text"], msg)]
        elif mode == "error":
            left = [(th["err"], f"! {msg}")]
        else:
            left = [(th["accent_alt"], f"{DOT} "), (th["dim"], msg)]

        bar_w = 10
        filled = round(bar_w * max(0, min(_REFRESH_SECS, cd)) / _REFRESH_SECS) if auto_r else 0
        right = [
            (th["text"] if auto_r else th["dim"], f"Refreshing in {cd:02d}s " if auto_r else "Auto-refresh OFF "),
            (th["dim"], "["),
            (th["accent_alt"], "\u2588" * filled),
            (th["dim"], "\u2591" * (bar_w - filled) + "] "),
            (th["accent"], "[R]"),
            (th["text"], " Now"),
        ]
        max_l = max(12, inner_w - line_len(right) - 2)
        left_fit = fit(left, min(line_len(left), max_l))
        gap = max(1, inner_w - line_len(left_fit) - line_len(right))
        row = [(th["border"], V + " ")] + fit(left_fit + [("", " " * gap)] + right, inner_w) + [(th["border"], " " + V)]
        return FormattedText(row)

    def _render_board():
        th = get_theme()
        focused = _focused_win() == board_win
        iw = inner_w - 2
        inner_h = board_h - 2

        with lock:
            mode = state["mode"]
            data = state["data"]
            f_key = _FILTERS[state["filter_idx"]][0]
            wh = _WINDOWS[state["win_idx"]]
            trains = _filtered_trains()
            sel = state["sel_row"]
            scroll = state["scroll"]

        if not data or data.get("error"):
            hint = (
                "  Loading station arrivals & departures..."
                if mode == "loading"
                else "  Type a station code (e.g. SC, BZA, TNKU, BMT) above and press [Enter]."
            )
            rows = [[], [(th["warn"] if mode == "loading" else th["dim"], hint)]]
            while len(rows) < inner_h - 2:
                rows.append([])
            rows.append([(th["border"], H * iw)])
            rows.append([
                (th["ok"], f"  {DOT} ON TIME (Green)   "),
                (th["warn"], f"{DOT} DELAYED (Amber)   "),
                (th["err"], f"{DOT} CANCELLED (Red)   "),
                (th["dim"], "[Enter] Track Live Train"),
            ])
            return lines_to_ft(box_lines("LIVE ARRIVAL / DEPARTURE BOARD", rows, inner_w, board_h, focused=focused))

        if not trains:
            rows = [
                [],
                [(th["dim"], f"  No matching trains in the next {wh}h window. Try [3] 8h or [F] All filter.")],
            ]
            while len(rows) < inner_h - 2:
                rows.append([])
            rows.append([(th["border"], H * iw)])
            rows.append([
                (th["ok"], f"  {DOT} ON TIME (Green)   "),
                (th["warn"], f"{DOT} DELAYED (Amber)   "),
                (th["err"], f"{DOT} CANCELLED (Red)   "),
                (th["dim"], "[Enter] Track Live Train"),
            ])
            return lines_to_ft(box_lines("LIVE ARRIVAL / DEPARTURE BOARD", rows, inner_w, board_h, focused=focused))

        # Columns: TRAIN | NAME | TYPE | SCH | EXP | DELAY | PF | STATUS
        w_trn = 8
        w_type = 6
        w_sch = 7
        w_exp = 7
        w_del = 11
        w_pf = 8
        w_st = 11
        n_divs = 7
        w_name = max(16, iw - w_trn - w_type - w_sch - w_exp - w_del - w_pf - w_st - n_divs)
        col_ws = [w_trn, w_name, w_type, w_sch, w_exp, w_del, w_pf, w_st]

        def _row_line(cells, styles):
            out = []
            for idx, (txt, sty) in enumerate(zip(cells, styles)):
                if idx > 0:
                    out.append((th["border"], V))
                cw = col_ws[idx]
                s_clean = trunc(txt, max(1, cw - 2))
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
                    out.append((th["border"], CROSS))
                out.append((th["border"], H * cw))
            return out

        rows = [
            _row_line(["TRAIN", "NAME", "TYPE", "SCH", "EXP", "DELAY", "PF", "STATUS"], [th["text"]] * 8),
            _rule(),
        ]

        max_data = max(1, inner_h - 4)
        sel = max(0, min(sel, len(trains) - 1))
        if sel < scroll:
            scroll = sel
        elif sel >= scroll + max_data:
            scroll = sel - max_data + 1
        with lock:
            state["sel_row"] = sel
            state["scroll"] = scroll

        for offset, t in enumerate(trains[scroll:scroll + max_data]):
            real_i = scroll + offset
            is_sel = focused and (real_i == sel)
            r = format_board_row(t, f_key)

            type_sty = th["accent_alt"] if r["type"] == "DEP" else th["accent"]
            if r["kind"] == "cancelled":
                del_sty = st_sty = th["err"]
                pf_sty = th["dim"]
            elif r["kind"] == "delayed":
                del_sty = st_sty = th["warn"]
                pf_sty = th["sel_bg"] if (is_sel and r["pf"] != EM) else (th["accent"] if r["pf"] != EM else th["dim"])
            else:
                del_sty = st_sty = th["ok"]
                pf_sty = th["sel_bg"] if (is_sel and r["pf"] != EM) else (th["accent"] if r["pf"] != EM else th["dim"])

            trn_txt = f"{PTR}{r['train_number']}" if is_sel else r["train_number"]
            pf_disp = f"[{r['pf']}]" if r["pf"] != EM else EM

            rows.append(_row_line(
                [trn_txt, r["train_name"], r["type"], r["sch"], r["exp"], r["delay"], pf_disp, r["status"]],
                [
                    th["focus"] if is_sel else th["accent_alt"],
                    th["focus"] if is_sel else th["text"],
                    type_sty,
                    th["text"],
                    th["dim"] if r["exp"] == EM else th["text"],
                    del_sty,
                    pf_sty,
                    st_sty,
                ],
            ))

        while len(rows) < inner_h - 2:
            rows.append([])

        rows.append([(th["border"], H * iw)])
        scroll_hint = f"  [{scroll + 1}-{min(len(trains), scroll + max_data)}/{len(trains)}]" if len(trains) > max_data else ""
        rows.append([
            (th["ok"], f"  {DOT} ON TIME (Green)   "),
            (th["warn"], f"{DOT} DELAYED (Amber)   "),
            (th["err"], f"{DOT} CANCELLED (Red)   "),
            (th["accent_alt"], "[Enter] Track Live Train" + scroll_hint),
        ])

        title = f"LIVE ARRIVAL / DEPARTURE BOARD ({len(trains)})"
        return lines_to_ft(box_lines(title, rows, inner_w, board_h, focused=focused))

    win_box_win = Window(
        FormattedTextControl(_render_window_box, focusable=True, show_cursor=False),
        width=w_win,
        height=ctrl_h,
        dont_extend_width=True,
        dont_extend_height=True,
    )
    flt_box_win = Window(
        FormattedTextControl(_render_filter_box, focusable=True, show_cursor=False),
        width=w_flt,
        height=ctrl_h,
        dont_extend_width=True,
        dont_extend_height=True,
    )
    board_win = Window(
        FormattedTextControl(_render_board, focusable=True, show_cursor=False),
        width=inner_w,
        height=board_h,
        dont_extend_width=True,
        dont_extend_height=True,
    )

    stn_box = HSplit([
        Window(FormattedTextControl(_stn_top, show_cursor=False), width=w_stn, height=1, dont_extend_width=True, dont_extend_height=True),
        VSplit([
            Window(FormattedTextControl(_stn_left, show_cursor=False), width=9, height=1, dont_extend_width=True, dont_extend_height=True),
            stn_win,
            Window(FormattedTextControl(_stn_right, show_cursor=False), width=3, height=1, dont_extend_width=True, dont_extend_height=True),
        ]),
        Window(FormattedTextControl(_stn_bot, show_cursor=False), width=w_stn, height=1, dont_extend_width=True, dont_extend_height=True),
    ])

    def _side_rail(text_s: str, h_lines: int):
        def _gen():
            th = get_theme()
            return FormattedText([(th["border"], text_s + "\n")] * (h_lines - 1) + [(th["border"], text_s)])
        return Window(FormattedTextControl(_gen, show_cursor=False), width=2, height=h_lines, dont_extend_width=True, dont_extend_height=True)

    def _gap_col(h_lines: int):
        ft = FormattedText([("", " \n")] * (h_lines - 1) + [("", " ")])
        return Window(FormattedTextControl(ft, show_cursor=False), width=1, height=h_lines, dont_extend_width=True, dont_extend_height=True)

    body = HSplit([
        Window(FormattedTextControl(_top_nav, show_cursor=False), width=frame_w, height=1, dont_extend_width=True, dont_extend_height=True),
        Window(FormattedTextControl(_outer_top, show_cursor=False), width=frame_w, height=1, dont_extend_width=True, dont_extend_height=True),
        VSplit([
            _side_rail(V + " ", ctrl_h),
            stn_box,
            _gap_col(ctrl_h),
            win_box_win,
            _gap_col(ctrl_h),
            flt_box_win,
            _side_rail(" " + V, ctrl_h),
        ]),
        Window(FormattedTextControl(_render_telemetry, show_cursor=False), width=frame_w, height=1, dont_extend_width=True, dont_extend_height=True),
        VSplit([
            _side_rail(V + " ", board_h),
            board_win,
            _side_rail(" " + V, board_h),
        ]),
        Window(FormattedTextControl(_outer_bottom, show_cursor=False), width=frame_w, height=1, dont_extend_width=True, dont_extend_height=True),
    ])

    root = FloatContainer(
        content=body,
        floats=[Float(xcursor=True, ycursor=True, content=CompletionsMenu(max_height=7))],
    )

    focus_ring = [stn_win, win_box_win, flt_box_win, board_win]

    @Condition
    def in_stn():
        return _focused_win() == stn_win

    @Condition
    def not_in_stn():
        return _focused_win() != stn_win

    @Condition
    def in_win_box():
        return _focused_win() == win_box_win

    @Condition
    def in_flt_box():
        return _focused_win() == flt_box_win

    @Condition
    def in_board():
        return _focused_win() == board_win

    def _jump_live_selected(e):
        with lock:
            trains = _filtered_trains()
            sel = state["sel_row"]
            if not trains or not (0 <= sel < len(trains)):
                return
            tnum = str(trains[sel].get("train_number") or "")
            if not tnum:
                return
            state["stop_threads"] = True
            state["nav_action"] = {"module": "status", "train": tnum}
        set_pending("status", {"train": tnum})
        e.app.exit()

    kb = KeyBindings()

    @kb.add("tab")
    def _(e):
        cur = e.app.layout.current_window
        if cur == stn_win:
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

    @kb.add("enter", filter=in_stn)
    def _(e):
        buf = e.app.current_buffer
        if buf.complete_state and buf.complete_state.current_completion:
            buf.apply_completion(buf.complete_state.current_completion)
        elif buf.complete_state:
            buf.cancel_completion()
        buf.validate_and_handle()

    @kb.add("enter", filter=in_win_box)
    @kb.add("enter", filter=in_flt_box)
    def _(e):
        if state["station_code"] or _extract_code(stn_buf.text):
            _start_fetch(auto_focus_board=True)

    @kb.add("enter", filter=in_board)
    def _(e):
        _jump_live_selected(e)

    @kb.add("l", filter=not_in_stn)
    @kb.add("L", filter=not_in_stn)
    def _(e):
        _jump_live_selected(e)

    # Time window selection
    @kb.add("left", filter=in_win_box)
    def _(e):
        with lock:
            state["win_idx"] = (state["win_idx"] - 1) % len(_WINDOWS)
        if state["station_code"]:
            _start_fetch(state["station_code"], auto_focus_board=False)
        else:
            e.app.invalidate()

    @kb.add("right", filter=in_win_box)
    def _(e):
        with lock:
            state["win_idx"] = (state["win_idx"] + 1) % len(_WINDOWS)
        if state["station_code"]:
            _start_fetch(state["station_code"], auto_focus_board=False)
        else:
            e.app.invalidate()

    for _wi in range(len(_WINDOWS)):
        @kb.add(str(_wi + 1), filter=not_in_stn)
        def _(e, wi=_wi):
            with lock:
                state["win_idx"] = wi
            if state["station_code"]:
                _start_fetch(state["station_code"], auto_focus_board=False)
            else:
                e.app.invalidate()

    # Filter selection
    @kb.add("left", filter=in_flt_box)
    def _(e):
        with lock:
            state["filter_idx"] = (state["filter_idx"] - 1) % len(_FILTERS)
            state["sel_row"] = 0
            state["scroll"] = 0
        e.app.invalidate()

    @kb.add("right", filter=in_flt_box)
    def _(e):
        with lock:
            state["filter_idx"] = (state["filter_idx"] + 1) % len(_FILTERS)
            state["sel_row"] = 0
            state["scroll"] = 0
        e.app.invalidate()

    @kb.add("f", filter=not_in_stn)
    @kb.add("F", filter=not_in_stn)
    def _(e):
        with lock:
            state["filter_idx"] = (state["filter_idx"] + 1) % len(_FILTERS)
            state["sel_row"] = 0
            state["scroll"] = 0
        e.app.invalidate()

    # Board navigation
    @kb.add("up", filter=in_board)
    def _(e):
        with lock:
            trains = _filtered_trains()
            if trains:
                state["sel_row"] = (state["sel_row"] - 1) % len(trains)
        e.app.invalidate()

    @kb.add("down", filter=in_board)
    def _(e):
        with lock:
            trains = _filtered_trains()
            if trains:
                state["sel_row"] = (state["sel_row"] + 1) % len(trains)
        e.app.invalidate()

    # Refresh & Auto-refresh toggle
    @kb.add("r", filter=not_in_stn)
    @kb.add("R", filter=not_in_stn)
    @kb.add("c-r")
    def _(e):
        if state["station_code"] or _extract_code(stn_buf.text):
            _start_fetch(auto_focus_board=False)

    @kb.add("p", filter=not_in_stn)
    @kb.add("P", filter=not_in_stn)
    def _(e):
        with lock:
            state["auto_refresh"] = not state["auto_refresh"]
        e.app.invalidate()

    # Theme, Palette & F1-F6 switching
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
            if target == "station":
                return
            with lock:
                state["stop_threads"] = True
                state["nav_action"] = {"module": target}
            e.app.exit()

    @kb.add("escape")
    def _(e):
        if e.app.layout.current_window == stn_win:
            buf = e.app.current_buffer
            if buf.complete_state:
                buf.cancel_completion()
                return
        with lock:
            state["stop_threads"] = True
        e.app.exit()

    @kb.add("q", filter=not_in_stn)
    @kb.add("Q", filter=not_in_stn)
    @kb.add("c-c")
    def _(e):
        with lock:
            state["stop_threads"] = True
        e.app.exit()

    style = Style.from_dict({
        "stn-input": "bold fg:ansiyellow",
        "completion-menu": "bg:ansiblack fg:ansiwhite",
        "completion-menu.completion": "bg:ansiblack fg:ansiwhite",
        "completion-menu.completion.current": "bg:ansicyan fg:ansiblack bold",
        "scrollbar.background": "bg:ansibrightblack",
        "scrollbar.button": "bg:ansicyan",
    })

    app = Application(
        layout=Layout(root, focused_element=board_win if start_stn else stn_win),
        key_bindings=kb,
        style=style,
        full_screen=True,
        output=output,
    )
    app_ref[0] = app

    if start_stn:
        _start_fetch(start_stn, auto_focus_board=True)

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
        return interactive_station(state["station_code"] or None, _WINDOWS[state["win_idx"]])
    if nav:
        return nav

    if state["data"]:
        print_station_result(state["data"], _FILTERS[state["filter_idx"]][0])
    return None