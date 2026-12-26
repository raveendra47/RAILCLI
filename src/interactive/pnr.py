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

from src.constants import CLASS_LABELS
from src.display.pnr import calc_trend, print_pnr_result, split_station
from src.services.pnr_alert import build_notifier, detail_map, find_transitions, is_done, status_map
from src.services.pnr_lookup import CAN, CNF, PNRLookup, RAC, WL, chart_sub_text, format_date_label, format_inr, norm_kind, overall_status
from src.services.tui_kit import (
    BL, BR, BULLET, CHECK, CROSS, DEST, DOT, EM, H, NAV_MODULES, PTR, TL, TR, V,
    box_lines, configure_app, consume_pending, fit, get_theme, line_len,
    lines_to_ft, load_store, open_command_palette, record_recent_pnr,
    render_top_nav_bar, safe_invalidate, save_store, set_pending, trunc,
)
from src.services.ui import _make_output
from src.services.validators import validate_pnr

INF = "\u221e"
R_ARR = "\u25b6"

_TRIGGERS = [("rac_to_cnf", "RAC -> CNF"), ("to_cnf", "To CNF"), ("any_change", "Any Change")]
_INTERVALS = [30, 60, 120, 300, 600, 1800]
_MAX_POLLS = [None, 5, 10, 20, 50, 100]
_CHANNEL_OPTS = [("console", "Con"), ("telegram", "TG"), ("email", "Email")]


def _status_pt_style(label, kind, th: dict) -> str:
    k = str(kind or norm_kind(label))
    if k == CNF:
        return th["ok"]
    if k in (RAC, WL):
        return th["warn"]
    if k == CAN:
        return th["err"]
    return th["text"]


def _trend_pt(booking_status, current_status, kind, th: dict) -> tuple[str, str]:
    lbl, cat = calc_trend(booking_status, current_status, kind)
    sty = {"up": th["ok"], "down": th["err"], "can": th["err"], "flat": th["dim"]}.get(cat, th["dim"])
    return lbl, sty


def _fmt_interval(secs: int) -> str:
    return f"{secs}s" if (secs < 60 or secs == 60 or secs % 60 != 0) else f"{secs // 60}m"


def _beep() -> None:
    try:
        import winsound
        winsound.Beep(1000, 300)
    except Exception:
        pass


def interactive_pnr(initial_pnr: str | None = None) -> dict | None:
    """Interactive PNR lookup and live watch dashboard with alert channels and deep links."""
    pending = consume_pending("pnr")
    start_pnr = str(initial_pnr or pending.get("pnr") or "").strip()

    pl = PNRLookup()
    output = _make_output()
    lock = threading.Lock()
    store = load_store()

    size = output.get_size()
    term_w = max(92, size.columns or 124)
    term_h = max(24, size.rows or 29)

    frame_w = min(term_w, 146)
    inner_w = frame_w - 4
    top_h = 7
    bot_h = max(12, min(16, term_h - 12))

    w_lookup = max(32, int((inner_w - 1) * 0.38))
    w_overview = inner_w - 1 - w_lookup
    w_watch = max(38, int((inner_w - 1) * 0.38))
    w_pax = inner_w - 1 - w_watch
    buf_w = max(12, w_lookup - 11)

    state = {
        "pnr": start_pnr,
        "data": None,
        "lookup_mode": "loading" if start_pnr else "idle",
        "lookup_msg": f"Fetching PNR {start_pnr}..." if start_pnr else "Enter a 10-digit PNR & press Enter",
        "lookup_id": 0,
        "pax_scroll": 0,
        "watch_row": 0,
        "trigger_idx": 0,
        "interval_idx": 1,
        "max_polls_idx": 0,
        "channels": set(store.get("channels") or ["console"]),
        "ch_cursor": 0,
        "watching": False,
        "watch_id": 0,
        "watch_polls": 0,
        "watch_next_in": 0,
        "watch_msg": "",
        "last_alert": "",
        "nav_action": None,
    }

    app_ref: list[Application | None] = [None]

    def _invalidate():
        safe_invalidate(app_ref[0])

    def _save_channels():
        st = load_store()
        st["channels"] = [cid for cid, _ in _CHANNEL_OPTS if cid in state["channels"]] or ["console"]
        save_store(st)

    def _toggle_channel(ch_id: str):
        with lock:
            if ch_id in state["channels"]:
                if len(state["channels"]) > 1:
                    state["channels"].remove(ch_id)
            else:
                state["channels"].add(ch_id)
            _save_channels()
        _invalidate()

    def _stop_watch(msg="Watch stopped"):
        with lock:
            if state["watching"]:
                state["watch_id"] += 1
                state["watching"] = False
                state["watch_next_in"] = 0
                state["watch_msg"] = msg
        _invalidate()

    def _start_lookup(pnr_override=None):
        raw = str(pnr_override if pnr_override is not None else pnr_buffer.text).strip()
        ok, val = validate_pnr(raw)
        if not ok:
            with lock:
                state["lookup_mode"] = "error"
                state["lookup_msg"] = val
            _invalidate()
            return

        _stop_watch("")
        with lock:
            state["lookup_id"] += 1
            my_id = state["lookup_id"]
            state["pnr"] = val
            state["lookup_mode"] = "loading"
            state["lookup_msg"] = f"Fetching PNR {val}..."
            state["pax_scroll"] = 0
            state["last_alert"] = ""
            state["watch_msg"] = ""
        _invalidate()

        def worker():
            try:
                res = pl.get_pnr_data(val)
            except Exception as exc:
                res = {"pnr": val, "found": False, "error": f"Lookup error: {exc}"}

            with lock:
                if state["lookup_id"] != my_id:
                    return
                state["data"] = res
                if res.get("found"):
                    state["lookup_mode"] = "done"
                    state["lookup_msg"] = "PNR lookup complete"
                    pax_list = res.get("passengers") or []
                    first_st = str(pax_list[0].get("current_status") or "") if pax_list else ""
                    record_recent_pnr(val, str(res.get("train_number") or ""), first_st)
                else:
                    state["lookup_mode"] = "error"
                    state["lookup_msg"] = str(res.get("error") or "PNR lookup failed.")
            _invalidate()

        threading.Thread(target=worker, daemon=True).start()

    def _toggle_watch():
        with lock:
            if state["watching"]:
                state["watch_id"] += 1
                state["watching"] = False
                state["watch_next_in"] = 0
                state["watch_msg"] = "Watch stopped"
                _invalidate()
                return

            data, pnr = state["data"], state["pnr"]
            if not pnr or not data or not data.get("found"):
                state["watch_msg"] = "Look up a valid PNR first"
                _invalidate()
                return

            cur_map = status_map(data)
            if is_done(data, cur_map):
                state["watch_msg"] = "All pax finalized (no watch needed)"
                _invalidate()
                return

            state["watch_id"] += 1
            my_wid = state["watch_id"]
            state["watching"] = True
            state["watch_polls"] = 0
            state["last_alert"] = ""
            trigger = _TRIGGERS[state["trigger_idx"]][0]
            interval = _INTERVALS[state["interval_idx"]]
            max_polls = _MAX_POLLS[state["max_polls_idx"]]
            state["watch_next_in"] = interval
            state["watch_msg"] = f"Watching every {_fmt_interval(interval)}"
            prev_map = dict(cur_map)
            prev_details = dict(detail_map(data))
        _invalidate()

        def watcher():
            p_map, p_det, polls = prev_map, prev_details, 0
            while True:
                deadline = time.monotonic() + interval
                while True:
                    rem = deadline - time.monotonic()
                    with lock:
                        if state["watch_id"] != my_wid or not state["watching"]:
                            return
                        state["watch_next_in"] = max(0, int(rem + 0.5))
                    _invalidate()
                    if rem <= 0:
                        break
                    time.sleep(min(0.5, rem))

                with lock:
                    if state["watch_id"] != my_wid or not state["watching"]:
                        return
                    state["watch_msg"] = f"Polling #{polls + 1}..."
                    active_channels = list(state["channels"])
                _invalidate()

                try:
                    curr = pl.get_pnr_data(pnr)
                except Exception as exc:
                    curr = {"pnr": pnr, "found": False, "error": str(exc)}

                polls += 1
                dispatch_events = []
                with lock:
                    if state["watch_id"] != my_wid or not state["watching"]:
                        return
                    state["watch_polls"] = polls
                    if curr.get("found"):
                        state["data"] = curr
                        state["lookup_mode"] = "done"
                        state["lookup_msg"] = f"Updated (poll #{polls})"
                        c_map, c_det = status_map(curr), detail_map(curr)
                        events = find_transitions(p_map, c_map, trigger, prev_details=p_det, curr_details=c_det)
                        if events:
                            ev0 = events[0]
                            state["last_alert"] = f"{ev0['key']}: {ev0['from']} -> {ev0['to']}"
                            state["watch_msg"] = "STATUS CHANGED!"
                            if "console" in active_channels:
                                _beep()
                            dispatch_events = [{**ev, "pnr": pnr, "data": curr} for ev in events]
                        else:
                            state["watch_msg"] = f"Poll #{polls}: no change"
                        p_map, p_det = c_map, c_det
                        pax_l = curr.get("passengers") or []
                        if pax_l:
                            record_recent_pnr(pnr, str(curr.get("train_number") or ""), str(pax_l[0].get("current_status") or ""))
                    else:
                        state["watch_msg"] = f"Poll #{polls} error (retrying)"

                ext_channels = [ch for ch in active_channels if ch in ("telegram", "email")]
                if dispatch_events and ext_channels:
                    try:
                        notifier = build_notifier(ext_channels, raise_on_error=True)
                        for payload in dispatch_events:
                            notifier(payload)
                    except Exception as exc:
                        with lock:
                            state["watch_msg"] = trunc(f"Alert err: {exc}", 34)

                with lock:
                    if state["watch_id"] != my_wid or not state["watching"]:
                        return
                    if curr.get("found") and is_done(curr, p_map):
                        state["watching"] = False
                        state["watch_next_in"] = 0
                        state["watch_msg"] = "Done: all pax finalized"
                        _invalidate()
                        return
                    if max_polls is not None and polls >= max_polls:
                        state["watching"] = False
                        state["watch_next_in"] = 0
                        state["watch_msg"] = f"Stopped after {polls} polls"
                        _invalidate()
                        return
                _invalidate()

        threading.Thread(target=watcher, daemon=True).start()

    def _on_pnr_accept(buf):
        _start_lookup(buf.text)
        return True

    pnr_buffer = Buffer(multiline=False, accept_handler=_on_pnr_accept)
    if start_pnr:
        pnr_buffer.text = start_pnr
        pnr_buffer.cursor_position = len(start_pnr)
    pnr_win = Window(
        BufferControl(buffer=pnr_buffer),
        width=buf_w,
        height=1,
        style="class:pnr-input",
        dont_extend_width=True,
        dont_extend_height=True,
    )

    def _focused_win():
        app = app_ref[0]
        return app.layout.current_window if app is not None else pnr_win

    def _top_nav():
        return render_top_nav_bar("pnr", frame_w)

    def _outer_top():
        th = get_theme()
        lbl = f" {DEST} INDIAN RAILWAYS - PNR STATUS & WATCH {DEST} "
        d = max(0, frame_w - 2 - len(lbl))
        return FormattedText([(th["border"], TL + H * (d // 2)), (th["title"], lbl), (th["border"], H * (d - d // 2) + TR)])

    def _outer_bottom():
        th = get_theme()
        lbl = " [Tab] Panel | [Arrows] Nav | [W] Watch | [L] Live Train | [B] Coach | [C] Refund | [Ctrl+R] Refresh | [Ctrl+K] Cmd | [Esc] Back "
        clean = trunc(lbl, frame_w - 6)
        d = max(0, frame_w - 2 - len(clean))
        return FormattedText([(th["border"], BL + H * (d // 2)), (th["text"], clean), (th["border"], H * (d - d // 2) + BR)])

    def _summary_bar():
        th = get_theme()
        with lock:
            pnr = state["pnr"] or pnr_buffer.text.strip() or ("-" * 10)
            data = state["data"]
            mode = state["lookup_mode"]
        if data and data.get("found"):
            train_lbl = f"{data.get('train_number') or ''} {str(data.get('train_name') or '').upper()}".strip()
            jdate, tcls = str(data.get("journey_date") or EM), str(data.get("travel_class") or EM)
            ch = data.get("chart_prepared")
            ch_lbl, ch_sty = ("PREPARED", th["ok"]) if ch is True else (("NOT PREPARED", th["warn"]) if ch is False else ("UNKNOWN", th["dim"]))
        else:
            train_lbl = "FETCHING PNR..." if mode == "loading" else "READY FOR LOOKUP"
            jdate, tcls, ch_lbl, ch_sty = EM, EM, "IDLE", th["dim"]
        left = [(th["accent_alt"], f"[PNR: {trunc(pnr, 10)}]"), (th["accent"], f"  {trunc(train_lbl, 34)}")]
        right = [
            (th["dim"], "[ "), (th["accent"], jdate), (th["dim"], " ] [ "),
            (th["text"], "CLASS: "), (th["accent_alt"], tcls), (th["dim"], " ] [ "),
            (th["text"], "CHART: "), (ch_sty, ch_lbl), (th["dim"], " ]"),
        ]
        gap = max(1, inner_w - line_len(left) - line_len(right))
        return FormattedText([(th["border"], V + " ")] + fit(left + [("", " " * gap)] + right, inner_w) + [(th["border"], " " + V)])

    def _blank_rail():
        th = get_theme()
        return FormattedText([(th["border"], V), ("", " " * (frame_w - 2)), (th["border"], V)])

    def _lk_b():
        th = get_theme()
        return th["focus"] if _focused_win() == pnr_win else th["border"]

    def _lk_top():
        th = get_theme()
        b = _lk_b()
        t = th["focus"] if _focused_win() == pnr_win else th["title"]
        lbl = " PNR LOOKUP "
        d = max(0, w_lookup - 2 - len(lbl))
        return FormattedText([(b, TL + H * (d // 2)), (t, lbl), (b, H * (d - d // 2) + TR)])

    def _lk_blank():
        b = _lk_b()
        return FormattedText([(b, V), ("", " " * (w_lookup - 2)), (b, V)])

    def _lk_in_left():
        th = get_theme()
        b = _lk_b()
        act = _focused_win() == pnr_win
        return FormattedText([(b, V + " "), (th["focus"] if act else th["text"], "PNR: "), (th["focus"] if act else th["dim"], "[")])

    def _lk_in_right():
        th = get_theme()
        b = _lk_b()
        act = _focused_win() == pnr_win
        return FormattedText([(th["focus"] if act else th["dim"], "]"), ("", " "), (b, V)])

    def _lk_status():
        th = get_theme()
        b, iw = _lk_b(), w_lookup - 2
        with lock:
            mode, msg = state["lookup_mode"], state["lookup_msg"]
        frags = (
            [(th["ok"], f" {CHECK} {msg}")] if mode == "done" else
            [(th["warn"], f" {DOT} {msg}")] if mode == "loading" else
            [(th["err"], f" ! {msg}")] if mode == "error" else
            [(th["dim"], f" {msg}")]
        )
        return FormattedText([(b, V)] + fit(frags, iw) + [(b, V)])

    def _lk_div():
        th = get_theme()
        b = _lk_b()
        return FormattedText([(b, V + " "), (th["dim"], H * (w_lookup - 4)), (b, " " + V)])

    def _lk_footer():
        th = get_theme()
        b, iw = _lk_b(), w_lookup - 2
        return FormattedText([(b, V), (th["dim"], trunc(" [Enter] Search   [Ctrl+R] Refresh", iw).ljust(iw)), (b, V)])

    def _lk_bottom():
        b = _lk_b()
        return FormattedText([(b, BL + H * (w_lookup - 2) + BR)])

    def _render_overview_box():
        th = get_theme()
        iw = w_overview - 2
        with lock:
            data = state["data"]
            mode = state["lookup_mode"]
        if not data or not data.get("found"):
            msg = "  Fetching live PNR journey details..." if mode == "loading" else "  Enter a 10-digit PNR number on the left and press [Enter]."
            rows = [[], [(th["warn"] if mode == "loading" else th["dim"], msg)], [], [(th["dim"], "  Shortcuts: [L] Live  |  [B] Coach  |  [C] Refund  |  [W] Watch")]]
            return lines_to_ft(box_lines("JOURNEY OVERVIEW", rows, w_overview, top_h, focused=False))

        fc, fn = split_station(data.get("source_station"))
        tc, tn = split_station(data.get("destination_station"))
        rf = []
        if fc:
            rf.append((th["accent_alt"], f"[{fc}] "))
        if fn:
            rf.append((th["accent"], trunc(fn, 13)))
        dep_clock = str(data.get("departure_time") or "")
        if dep_clock:
            rf.append((th["dim"], f" {dep_clock}"))
        rf.append((th["accent"], f"   {H * 6}{R_ARR}   "))
        if tc:
            rf.append((th["accent_alt"], f"[{tc}] "))
        if tn:
            rf.append((th["accent"], trunc(tn, 13)))
        arr_clock = str(data.get("arrival_time") or "")
        if arr_clock:
            rf.append((th["dim"], f" {arr_clock}"))
        route_row = [("", " " * max(0, (iw - line_len(rf)) // 2))] + rf

        train_str = f"{data.get('train_number') or EM} {data.get('train_name') or ''}".strip()
        jdate, tcls = str(data.get("journey_date") or EM), str(data.get("travel_class") or EM)
        cls_desc = str(CLASS_LABELS.get(tcls, ""))
        cls_full = f"{tcls} ({cls_desc})" if cls_desc else tcls
        quota = str(data.get("quota") or EM)
        ch = data.get("chart_prepared")
        ch_txt, ch_sty = ("Prepared", th["ok"]) if ch is True else (("Not Prepared", th["warn"]) if ch is False else (EM, th["dim"]))

        left_w = max(24, int((iw - 1) * 0.62))
        right_w = iw - 1 - left_w

        def _mr(ll, lv, rl, rv, r_sty):
            lf = [(th["dim"], f" {ll} "), (th["text"], trunc(lv, left_w - len(ll) - 3))]
            rfr = [(th["dim"], f" {rl} "), (r_sty, trunc(rv, right_w - len(rl) - 3))]
            return fit(lf, left_w) + [(th["border"], V)] + fit(rfr, right_w)

        if ch is False:
            ch_txt = chart_sub_text(data)
        dep_label = format_date_label(data.get("source_date") or jdate)
        arr_label = format_date_label(data.get("arrival_date") or "")
        date_txt = dep_label + (f" → {arr_label}" if arr_label and arr_label != dep_label else "")
        cls_full_q = cls_full + (f" • {quota}" if quota and quota != EM else "")
        if data.get("fare"):
            cls_full_q += f" • {format_inr(data['fare'])}"
        overall = overall_status(data.get("passengers") or [])
        status_sty = th["ok"] if overall["kind"] == CNF else th["err"] if overall["kind"] == CAN else th["warn"] if overall["kind"] in ("MIXED", RAC, WL) else th["dim"]
        rows = [
            route_row,
            [(th["border"], H * iw)],
            _mr("Train:", train_str, "Date: ", date_txt or jdate, th["text"]),
            _mr("Class:", cls_full_q, "Chart:", ch_txt, ch_sty),
            _mr("Links:", "[L] Live  [B] Coach  [C] Refund", "Status:", overall["label"], status_sty),
        ]
        return lines_to_ft(box_lines("JOURNEY OVERVIEW", rows, w_overview, top_h, focused=False))

    def _render_pax_box():
        th = get_theme()
        iw, inner_h = w_pax - 2, bot_h - 2
        focused = _focused_win() == pax_win
        with lock:
            data, scroll = state["data"], state["pax_scroll"]

        if not data or not data.get("found"):
            rows = [[], [(th["dim"], "  Passenger booking status, current status, coach, berth, and")], [(th["dim"], "  confirmation trend will appear here after lookup.")]]
            while len(rows) < inner_h - 2:
                rows.append([])
            rows.extend([[(th["border"], H * iw)], [(th["ok"], f"  {DOT} CNF   "), (th["warn"], f"{DOT} RAC / WL   "), (th["err"], f"{DOT} CAN")]])
            return lines_to_ft(box_lines("PASSENGER STATUS & BERTHS", rows, w_pax, bot_h, focused=focused))

        passengers = data.get("passengers") or []
        show_pred = any(
            (p.get("kind") or norm_kind(p.get("current_status"))) in (WL, RAC)
            and (p.get("prediction_percentage") is not None or p.get("prediction"))
            for p in passengers
        )
        w_num, w_coach, w_berth, w_trend = 5, 7, 7, 9
        w_pred = 9 if show_pred else 0
        n_cols = 7 if show_pred else 6
        rem_w = max(18, iw - w_num - w_coach - w_berth - w_trend - w_pred - (n_cols - 1))
        w_book, w_curr = rem_w // 2, rem_w - rem_w // 2
        col_ws = [w_num, w_book, w_curr, w_coach, w_berth, w_trend] + ([w_pred] if show_pred else [])

        def _rl(cells, styles):
            out = []
            for idx, (txt, sty) in enumerate(zip(cells, styles)):
                if idx > 0:
                    out.append((th["border"], V))
                out.append((sty, trunc(txt, max(1, col_ws[idx] - 2)).center(col_ws[idx])))
            return out

        def _ru():
            out = []
            for idx, cw in enumerate(col_ws):
                if idx > 0:
                    out.append((th["border"], CROSS))
                out.append((th["border"], H * cw))
            return out

        headers = ["#", "BOOKING", "CURRENT", "COACH", "BERTH", "TREND"] + (["CHANCE"] if show_pred else [])
        rows = [_rl(headers, [th["title"]] * n_cols), _ru()]
        max_data = max(1, inner_h - 4)
        if passengers:
            scroll = max(0, min(scroll, max(0, len(passengers) - max_data)))
            with lock:
                state["pax_scroll"] = scroll
            for offset, p in enumerate(passengers[scroll:scroll + max_data]):
                num = str(p.get("number") if p.get("number") is not None else scroll + offset + 1)
                b_st, c_st = str(p.get("booking_status") or EM), str(p.get("current_status") or EM)
                kind = str(p.get("kind") or norm_kind(c_st))
                coach = EM if kind == WL else str(p.get("coach") or EM)
                berth = EM if kind in (WL, RAC) else str(p.get("berth") or EM)
                if berth != EM and p.get("berth_type"):
                    berth = f"{berth} {p['berth_type']}"
                tr_lbl, tr_sty = _trend_pt(b_st, c_st, kind, th)
                row_c = [num, b_st, c_st, coach, berth, tr_lbl]
                row_s = [
                    th["accent_alt"],
                    th["text"],
                    _status_pt_style(c_st, kind, th),
                    th["accent_alt"] if coach != EM else th["dim"],
                    th["text"] if berth != EM else th["dim"],
                    tr_sty,
                ]
                if show_pred:
                    pct = p.get("prediction_percentage")
                    if kind in (WL, RAC) and pct is not None:
                        row_c.append(f"{pct}%")
                        row_s.append(th["ok"] if int(pct) >= 70 else (th["warn"] if int(pct) >= 40 else th["err"]))
                    elif kind in (WL, RAC) and p.get("prediction"):
                        row_c.append(trunc(str(p["prediction"]), 7))
                        row_s.append(th["warn"])
                    else:
                        row_c.append(EM)
                        row_s.append(th["dim"])
                rows.append(_rl(row_c, row_s))
        elif data.get("statuses"):
            rows.append([(th["text"], "  Statuses: " + ", ".join(str(s) for s in data["statuses"]))])
        else:
            rows.append([(th["dim"], "  No passenger rows parsed.")])

        while len(rows) < inner_h - 2:
            rows.append([])
        rows.append([(th["border"], H * iw)])
        sh = f" [{scroll + 1}-{min(len(passengers), scroll + max_data)}/{len(passengers)}]" if len(passengers) > max_data else ""
        rows.append([(th["ok"], f"  {DOT} CNF   "), (th["warn"], f"{DOT} RAC/WL   "), (th["err"], f"{DOT} CAN"), (th["accent_alt"], sh)])
        return lines_to_ft(box_lines("PASSENGER STATUS & BERTHS", rows, w_pax, bot_h, focused=focused))

    def _render_watch_box():
        th = get_theme()
        iw, inner_h = w_watch - 2, bot_h - 2
        focused = _focused_win() == watch_win
        with lock:
            watching, next_in, polls = state["watching"], state["watch_next_in"], state["watch_polls"]
            w_row, t_idx, i_idx, m_idx = state["watch_row"], state["trigger_idx"], state["interval_idx"], state["max_polls_idx"]
            channels, ch_cur = set(state["channels"]), state["ch_cursor"]
            w_msg, last_alert = state["watch_msg"], state["last_alert"]

        st_badge = (
            [(th["ok"], f"[ LIVE {next_in}s ] "), (th["accent"], "[W] Stop")]
            if watching else
            [(th["dim"], "[ IDLE ] "), (th["accent_alt"], "[W] Start Watch")]
        )
        rows = [[(th["text"], " Status:   ")] + st_badge]

        for idx, (_code, label) in enumerate(_TRIGGERS):
            is_sel = idx == t_idx
            pref = f"{PTR} " if is_sel else "  "
            sty = th["accent"] if is_sel else th["text"]
            if idx == 0:
                rows.append([(th["focus"] if (focused and w_row == 0) else th["text"], " Trigger:  "), (sty, f"{pref}{label}")])
            else:
                rows.append([("", "           "), (sty, f"{pref}{label}")])

        int_txt = _fmt_interval(_INTERVALS[i_idx])
        max_val = _MAX_POLLS[m_idx]
        max_txt = INF if max_val is None else str(max_val)
        rows.append([
            (th["focus"] if (focused and w_row == 1) else th["text"], " Interval: "),
            (th["accent"] if (focused and w_row == 1) else th["accent_alt"], f"[{int_txt:^4s}]"),
            (th["focus"] if (focused and w_row == 2) else th["text"], " Max: "),
            (th["accent"] if (focused and w_row == 2) else th["accent_alt"], f"[{max_txt:^3s}]"),
        ])

        ch_line = [(th["focus"] if (focused and w_row == 3) else th["text"], " Alerts:   ")]
        for ci, (cid, clbl) in enumerate(_CHANNEL_OPTS):
            on = cid in channels
            active_ch = focused and w_row == 3 and ch_cur == ci
            mark = f"{CHECK}" if on else " "
            sty = th["sel_bg"] if active_ch else (th["ok"] if on else th["dim"])
            ch_line.append((sty, f"[{mark}{clbl}]"))
            ch_line.append(("", " "))
        rows.append(ch_line)

        rows.append([(th["border"], H * iw)])
        if last_alert:
            rows.append([(th["ok"], trunc(f" {CHECK} {last_alert}", iw))])
        elif w_msg:
            pfx = f"(#{polls}) " if polls and watching else ""
            rows.append([(th["warn"] if watching else th["dim"], trunc(f" {pfx}{w_msg}", iw))])
        else:
            rows.append([(th["dim"], trunc(" [Up/Dn] Field | [Lt/Rt/Spc] Toggle", iw))])

        while len(rows) < inner_h:
            rows.append([])
        return lines_to_ft(box_lines("LIVE WATCH & ALERTS", rows, w_watch, bot_h, focused=focused))

    overview_win = Window(FormattedTextControl(_render_overview_box, focusable=False, show_cursor=False), width=w_overview, height=top_h, dont_extend_width=True, dont_extend_height=True)
    pax_win = Window(FormattedTextControl(_render_pax_box, focusable=True, show_cursor=False), width=w_pax, height=bot_h, dont_extend_width=True, dont_extend_height=True)
    watch_win = Window(FormattedTextControl(_render_watch_box, focusable=True, show_cursor=False), width=w_watch, height=bot_h, dont_extend_width=True, dont_extend_height=True)

    lookup_box = HSplit([
        Window(FormattedTextControl(_lk_top, show_cursor=False), width=w_lookup, height=1, dont_extend_width=True, dont_extend_height=True),
        Window(FormattedTextControl(_lk_blank, show_cursor=False), width=w_lookup, height=1, dont_extend_width=True, dont_extend_height=True),
        VSplit([
            Window(FormattedTextControl(_lk_in_left, show_cursor=False), width=8, height=1, dont_extend_width=True, dont_extend_height=True),
            pnr_win,
            Window(FormattedTextControl(_lk_in_right, show_cursor=False), width=3, height=1, dont_extend_width=True, dont_extend_height=True),
        ]),
        Window(FormattedTextControl(_lk_status, show_cursor=False), width=w_lookup, height=1, dont_extend_width=True, dont_extend_height=True),
        Window(FormattedTextControl(_lk_div, show_cursor=False), width=w_lookup, height=1, dont_extend_width=True, dont_extend_height=True),
        Window(FormattedTextControl(_lk_footer, show_cursor=False), width=w_lookup, height=1, dont_extend_width=True, dont_extend_height=True),
        Window(FormattedTextControl(_lk_bottom, show_cursor=False), width=w_lookup, height=1, dont_extend_width=True, dont_extend_height=True),
    ])

    def _side_rail(text_s: str, h_lines: int):
        def _gen():
            th = get_theme()
            return FormattedText([(th["border"], text_s + "\n")] * (h_lines - 1) + [(th["border"], text_s)])
        return Window(FormattedTextControl(_gen, show_cursor=False), width=2, height=h_lines, dont_extend_width=True, dont_extend_height=True)

    def _gap_col(h_lines: int):
        ft = FormattedText([("", " \n")] * (h_lines - 1) + [("", " ")])
        return Window(FormattedTextControl(ft, show_cursor=False), width=1, height=h_lines, dont_extend_width=True, dont_extend_height=True)

    root = HSplit([
        Window(FormattedTextControl(_top_nav, show_cursor=False), width=frame_w, height=1, dont_extend_width=True, dont_extend_height=True),
        Window(FormattedTextControl(_outer_top, show_cursor=False), width=frame_w, height=1, dont_extend_width=True, dont_extend_height=True),
        Window(FormattedTextControl(_summary_bar, show_cursor=False), width=frame_w, height=1, dont_extend_width=True, dont_extend_height=True),
        VSplit([_side_rail(V + " ", top_h), lookup_box, _gap_col(top_h), overview_win, _side_rail(" " + V, top_h)]),
        Window(FormattedTextControl(_blank_rail, show_cursor=False), width=frame_w, height=1, dont_extend_width=True, dont_extend_height=True),
        VSplit([_side_rail(V + " ", bot_h), pax_win, _gap_col(bot_h), watch_win, _side_rail(" " + V, bot_h)]),
        Window(FormattedTextControl(_outer_bottom, show_cursor=False), width=frame_w, height=1, dont_extend_width=True, dont_extend_height=True),
    ])

    focus_ring = [pnr_win, watch_win, pax_win]

    @Condition
    def not_in_input():
        return _focused_win() != pnr_win

    @Condition
    def in_watch():
        return _focused_win() == watch_win

    @Condition
    def in_pax():
        return _focused_win() == pax_win

    kb = KeyBindings()

    @kb.add("tab")
    def _(e):
        cur = e.app.layout.current_window
        idx = focus_ring.index(cur) if cur in focus_ring else 0
        e.app.layout.focus(focus_ring[(idx + 1) % len(focus_ring)])

    @kb.add("s-tab")
    def _(e):
        cur = e.app.layout.current_window
        idx = focus_ring.index(cur) if cur in focus_ring else 0
        e.app.layout.focus(focus_ring[(idx - 1) % len(focus_ring)])

    @kb.add("up", filter=in_watch)
    def _(e):
        with lock:
            state["watch_row"] = (state["watch_row"] - 1) % 4
        e.app.invalidate()

    @kb.add("down", filter=in_watch)
    def _(e):
        with lock:
            state["watch_row"] = (state["watch_row"] + 1) % 4
        e.app.invalidate()

    @kb.add("left", filter=in_watch)
    def _(e):
        with lock:
            r = state["watch_row"]
            if r == 0:
                state["trigger_idx"] = (state["trigger_idx"] - 1) % len(_TRIGGERS)
            elif r == 1:
                state["interval_idx"] = (state["interval_idx"] - 1) % len(_INTERVALS)
            elif r == 2:
                state["max_polls_idx"] = (state["max_polls_idx"] - 1) % len(_MAX_POLLS)
            else:
                state["ch_cursor"] = (state["ch_cursor"] - 1) % len(_CHANNEL_OPTS)
        e.app.invalidate()

    @kb.add("right", filter=in_watch)
    def _(e):
        with lock:
            r = state["watch_row"]
            if r == 0:
                state["trigger_idx"] = (state["trigger_idx"] + 1) % len(_TRIGGERS)
            elif r == 1:
                state["interval_idx"] = (state["interval_idx"] + 1) % len(_INTERVALS)
            elif r == 2:
                state["max_polls_idx"] = (state["max_polls_idx"] + 1) % len(_MAX_POLLS)
            else:
                state["ch_cursor"] = (state["ch_cursor"] + 1) % len(_CHANNEL_OPTS)
        e.app.invalidate()

    @kb.add("space", filter=in_watch)
    def _(e):
        with lock:
            r = state["watch_row"]
            if r == 3:
                cid = _CHANNEL_OPTS[state["ch_cursor"]][0]
            else:
                cid = None
                if r == 0:
                    state["trigger_idx"] = (state["trigger_idx"] + 1) % len(_TRIGGERS)
                elif r == 1:
                    state["interval_idx"] = (state["interval_idx"] + 1) % len(_INTERVALS)
                elif r == 2:
                    state["max_polls_idx"] = (state["max_polls_idx"] + 1) % len(_MAX_POLLS)
        if cid:
            _toggle_channel(cid)
        else:
            e.app.invalidate()

    @kb.add("enter", filter=in_watch)
    def _(e):
        if state["watch_row"] == 3:
            _toggle_channel(_CHANNEL_OPTS[state["ch_cursor"]][0])
        else:
            _toggle_watch()

    for _ci, (_cid, _clbl) in enumerate(_CHANNEL_OPTS):
        @kb.add(str(_ci + 1), filter=not_in_input)
        def _(e, cid=_cid):
            _toggle_channel(cid)

    @kb.add("up", filter=in_pax)
    def _(e):
        with lock:
            state["pax_scroll"] = max(0, state["pax_scroll"] - 1)
        e.app.invalidate()

    @kb.add("down", filter=in_pax)
    def _(e):
        with lock:
            state["pax_scroll"] += 1
        e.app.invalidate()

    @kb.add("enter", filter=in_pax)
    def _(e):
        _start_lookup()

    @kb.add("l", filter=not_in_input)
    @kb.add("L", filter=not_in_input)
    def _(e):
        with lock:
            data = state["data"]
            tnum = str((data or {}).get("train_number") or "")
            if not tnum:
                return
            state["lookup_id"] += 1
            state["watch_id"] += 1
            state["watching"] = False
            payload = {"module": "status", "train": tnum}
            state["nav_action"] = payload
        set_pending("status", payload)
        e.app.exit()

    @kb.add("c", filter=not_in_input)
    @kb.add("C", filter=not_in_input)
    def _(e):
        with lock:
            data = state["data"]
            if not data or not data.get("found") or not data.get("train_number"):
                return
            fc, _fn = split_station(data.get("source_station"))
            tc, _tn = split_station(data.get("destination_station"))
            pax_l = data.get("passengers") or []
            kinds = [p.get("kind") or norm_kind(p.get("current_status")) for p in pax_l]
            st_str = "waitlisted" if WL in kinds else ("rac" if RAC in kinds else "confirmed")
            payload = {
                "module": "refund",
                "train": str(data.get("train_number") or ""),
                "from": fc, "to": tc,
                "class": str(data.get("travel_class") or ""),
                "quota": str(data.get("quota") or "GN"),
                "date": str(data.get("journey_date") or ""),
                "pax": max(1, len(pax_l)),
                "status": st_str,
            }
            state["lookup_id"] += 1
            state["watch_id"] += 1
            state["watching"] = False
            state["nav_action"] = payload
        set_pending("refund", payload)
        e.app.exit()

    @kb.add("b", filter=not_in_input)
    @kb.add("B", filter=not_in_input)
    def _(e):
        with lock:
            data = state["data"]
            if not data or not data.get("found") or not data.get("train_number"):
                return
            tnum = str(data.get("train_number") or "")
            fc, _fn = split_station(data.get("source_station"))
            coach_code = next((str(p.get("coach")) for p in (data.get("passengers") or []) if p.get("coach")), "")
            payload = {"module": "coach", "train": tnum, "coach": coach_code, "station": fc}
            state["lookup_id"] += 1
            state["watch_id"] += 1
            state["watching"] = False
            state["nav_action"] = payload
        set_pending("coach", payload)
        e.app.exit()

    @kb.add("c-w")
    @kb.add("w", filter=not_in_input)
    @kb.add("W", filter=not_in_input)
    def _(e):
        _toggle_watch()

    @kb.add("c-r")
    @kb.add("r", filter=not_in_input)
    @kb.add("R", filter=not_in_input)
    def _(e):
        _start_lookup()

    @kb.add("c-k")
    def _(e):
        with lock:
            state["lookup_id"] += 1
            state["watch_id"] += 1
            state["watching"] = False
            state["nav_action"] = {"module": "__palette__"}
        e.app.exit()

    for _fk, _mod, _flbl, _mname in NAV_MODULES:
        @kb.add(_fk)
        def _(e, target=_mod):
            if target == "pnr":
                return
            with lock:
                state["lookup_id"] += 1
                state["watch_id"] += 1
                state["watching"] = False
                state["nav_action"] = {"module": target}
            e.app.exit()

    @kb.add("escape", eager=True)
    def _(e):
        if e.app.layout.current_window == pnr_win and state["data"] is not None:
            e.app.layout.focus(watch_win)
            e.app.invalidate()
            return
        with lock:
            state["lookup_id"] += 1
            state["watch_id"] += 1
            state["watching"] = False
            state["nav_action"] = {"module": "__menu__"}
        e.app.exit()

    @kb.add("c-c")
    @kb.add("q", filter=not_in_input)
    @kb.add("Q", filter=not_in_input)
    def _(e):
        with lock:
            state["lookup_id"] += 1
            state["watch_id"] += 1
            state["watching"] = False
            state["nav_action"] = {"module": "__menu__"}
        e.app.exit()

    style = Style.from_dict({"pnr-input": "bold fg:#ffd166"})
    app = configure_app(Application(
        layout=Layout(root, focused_element=watch_win if start_pnr else pnr_win),
        key_bindings=kb,
        style=style,
        full_screen=True,
        output=output,
    ))
    app_ref[0] = app

    try:
        app.run(pre_run=(lambda: _start_lookup(start_pnr)) if start_pnr else None)
    except (KeyboardInterrupt, EOFError):
        with lock:
            state["lookup_id"] += 1
            state["watch_id"] += 1
            state["watching"] = False

    nav = state["nav_action"]
    if nav and nav.get("module") == "__palette__":
        act = open_command_palette(output=output)
        if act:
            return act
        return interactive_pnr(state["pnr"] or None)
    if nav:
        return nav

    if state["data"]:
        print_pnr_result(state["data"])
    return None