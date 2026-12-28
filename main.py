import importlib
import inspect
import json
import os
import sys

from src.paths import PROJECT_ROOT

_LOGO = [
    " ██████╗   █████╗  ██╗ ██╗       ██████╗ ██╗      ██╗",
    " ██╔══██╗ ██╔══██╗ ██║ ██║      ██╔════╝ ██║      ██║",
    " ██████╔╝ ███████║ ██║ ██║      ██║      ██║      ██║",
    " ██╔══██╗ ██╔══██║ ██║ ██║      ██║      ██║      ██║",
    " ██║  ██║ ██║  ██║ ██║ ███████╗ ╚██████╗ ███████╗ ██║",
    " ╚═╝  ╚═╝ ╚═╝  ╚═╝ ╚═╝ ╚══════╝  ╚═════╝ ╚══════╝ ╚═╝",
]

_MENU_ITEMS = [
    (
        "1", "fare", "Fare Calculator", "base fare, tatkal, surcharges, GST",
        [
            "Route & class fare breakdown",
            "Tatkal & Premium Tatkal rules",
            "GST, convenience & PG charges",
            "Live interactive split dashboard",
        ],
        "python main.py fare <train> <from> <to> <cls>",
    ),
    (
        "2", "refund", "Refund Calculator", "total paid -> net refund",
        [
            "CNF, RAC & Waitlist cancel slabs",
            "Hourly deductions & GST breakdown",
            "Non-refundable fee accounting",
            "Live refund % progress statement",
        ],
        "python main.py refund <train> <from> <to> <cls>",
    ),
    (
        "3", "status", "Live Train Status", "position, stations, delays",
        [
            "Connected serpentine route map",
            "Station Inspector: PF, halt, timings",
            "Auto-refreshing 60s countdown",
            "Inline train & start-day switcher",
        ],
        "python main.py status <train> [date] --live",
    ),
    (
        "4", "station", "Live Station Status", "arrivals and departures",
        [
            "Concourse arrivals & departures",
            "Configurable 2h / 4h / 8h windows",
            "Platform & delay telemetry",
            "Jump straight to Live Train Status",
        ],
        "python main.py station <code> [hours] --live",
    ),
    (
        "5", "trains", "Trains + Seat Availability", "find trains, then seats",
        [
            "Local timetable station autocomplete",
            "Concurrent multi-class seat matrix",
            "Inline 6-day & multi-quota charts",
            "Instant Fare & Live Train deep links",
        ],
        "python main.py trains <from> <to> [category]",
    ),
    (
        "6", "pnr", "PNR Status", "berths and watch alerts",
        [
            "Live RailYatri PNR & berth lookup",
            "Automatic confirmation trend delta",
            "Background watch with trigger rules",
            "Console, Telegram & Email alerts",
        ],
        "python main.py pnr <10-digit-pnr> --watch",
    ),
    (
        "7", "coach", "Coach Position", "rake, platform & your coach",
        [
            "Engine-to-guard rake strip",
            "Your coach highlighted on platform",
            "Formation flips at reversal stations",
            "Platform number where published",
        ],
        "python main.py coach <train> --rake --coach B2",
    ),
    (
        "8", "exit", "Exit", "",
        [
            "Close RAILCLI cleanly",
            "All local recents saved automatically",
            "Run any module directly via CLI args",
            "Press Enter or Esc to quit",
        ],
        "python main.py --help",
    ),
]


def _load_watched_pnrs() -> list[dict]:
    """Merge valid 10-digit PNRs from railcli_recents.json and pnr_state.json."""
    from src.services.tui_kit import load_store
    store = load_store()
    items = [
        x for x in (store.get("pnrs") or [])
        if str(x.get("pnr") or "").strip().isdigit() and len(str(x.get("pnr") or "").strip()) == 10
    ]
    seen = {str(x.get("pnr")).strip() for x in items}

    state_file = os.path.join(PROJECT_ROOT, "pnr_state.json")
    if os.path.exists(state_file):
        try:
            with open(state_file, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            if isinstance(raw, dict):
                for pnr, entry in raw.items():
                    pnr_s = str(pnr).strip()
                    if not (pnr_s.isdigit() and len(pnr_s) == 10):
                        continue
                    if pnr_s in seen or not isinstance(entry, dict):
                        continue
                    details = entry.get("details") or {}
                    st_val = next(iter(details.values()), "") if isinstance(details, dict) else ""
                    items.append({"pnr": pnr_s, "train_number": "", "status": str(st_val)})
        except (OSError, ValueError):
            pass
    return items[:2]


def _build_recent_entries() -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    """Return (pnrs, routes, trains, flat_selectable_items)."""
    from src.services.tui_kit import load_store
    store = load_store()
    pnrs = _load_watched_pnrs()[:1]
    routes = list(store.get("routes") or [])[:2]
    trains = list(store.get("trains") or [])[:2]

    selectable: list[dict] = []
    for p in pnrs:
        selectable.append({
            "kind": "pnr",
            "item": p,
            "action": {"module": "pnr", "pnr": str(p.get("pnr") or "").strip()},
        })
    for rt in routes:
        selectable.append({
            "kind": "route",
            "item": rt,
            "action": {"module": "trains", "from": str(rt.get("from") or ""), "to": str(rt.get("to") or "")},
        })
    for tr in trains:
        selectable.append({
            "kind": "train",
            "item": tr,
            "action": {"module": "status", "train": str(tr.get("train_number") or "")},
        })
    return pnrs, routes, trains, selectable


def _run_launcher(output) -> dict | None:
    # Launcher-only imports stay local so plain CLI commands never pay for
    # the prompt_toolkit/TUI stack at startup.
    from prompt_toolkit import Application
    from prompt_toolkit.buffer import Buffer
    from prompt_toolkit.filters import Condition
    from prompt_toolkit.formatted_text import FormattedText
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.layout.containers import ConditionalContainer, Float, FloatContainer, HSplit, VSplit, Window
    from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl
    from prompt_toolkit.layout.layout import Layout
    from prompt_toolkit.styles import Style

    from src.services.tui_kit import (
        BL, BR, BULLET, CHECK, DEST, H, NAV_MODULES, PTR, TL, TR, V,
        box_lines, configure_app, fit, get_theme, hstack, line_len, lines_to_ft,
        load_store, parse_palette_input, render_top_nav_bar, save_store,
        set_pending, trunc,
    )

    size = output.get_size()
    term_w = max(92, size.columns or 124)
    frame_w = min(term_w, 146)
    inner_w = frame_w - 4
    hero_h = 10
    split_h = 12

    left_w = max(52, int((inner_w - 1) * 0.56))
    right_w = inner_w - 1 - left_w

    modal_w = min(80, frame_w - 8)
    modal_iw = modal_w - 2
    cmd_input_w = max(12, modal_w - 4 - 31)

    state = {
        "pane": "menu",          # "menu" | "recent"
        "menu_idx": 0,
        "recent_idx": 0,
        "right_tab": "recent",   # "recent" | "info"
        "palette_open": False,
        "pal_idx": 0,
    }

    _train_lookup_cache: dict[str, str] = {}

    def _lookup_train_name(tnum: str) -> str:
        if tnum in _train_lookup_cache:
            return _train_lookup_cache[tnum]
        try:
            from src.services.fare import FareCalculator
            td, _cat = FareCalculator().find_train(tnum)
            name = str(td.get("train_name") or "") if td else ""
        except Exception:
            name = ""
        _train_lookup_cache[tnum] = name
        return name

    def _toggle_channel(ch_id: str) -> None:
        st = load_store()
        chs = list(st.get("channels") or ["console"])
        if ch_id in chs:
            if len(chs) > 1:
                chs.remove(ch_id)
        else:
            chs.append(ch_id)
        st["channels"] = chs
        save_store(st)

    def _on_pal_accept(_buf):
        _b, _h, acts = parse_palette_input(pal_buf.text, _lookup_train_name)
        if acts:
            idx = max(0, min(state["pal_idx"], len(acts) - 1))
            app.exit(result=acts[idx]["action"])
        return True

    pal_buf = Buffer(multiline=False, accept_handler=_on_pal_accept)
    pal_input_win = Window(
        BufferControl(buffer=pal_buf),
        width=cmd_input_w,
        height=1,
        style="class:cmd-input",
        dont_extend_width=True,
        dont_extend_height=True,
    )

    def _render_top_nav():
        return render_top_nav_bar(None, frame_w)

    def _render_main_screen():
        th = get_theme()
        dim_bg = state["palette_open"]
        b_sty = th["dim"] if dim_bg else th["border"]
        t_sty = th["dim"] if dim_bg else th["title"]
        red_s = th["dim"] if dim_bg else th["banner"]
        acc = th["dim"] if dim_bg else th["accent"]
        acc2 = th["dim"] if dim_bg else th["accent_alt"]
        txt = th["dim"] if dim_bg else th["text"]
        ok_s = th["dim"] if dim_bg else th["ok"]

        # Hero Banner Box (Hotrod Red RAILCLI wordmark)
        h_iw = inner_w - 2
        logo_w = max(len(line) for line in _LOGO)
        logo_pad = max(0, (h_iw - logo_w) // 2)
        hero_rows = []
        for logo_line in _LOGO:
            hero_rows.append([("", " " * logo_pad), (red_s, logo_line)])

        track = "\u255e" + "\u256a" * 8 + "\u2561"
        tagline = [
            (b_sty, f"{track}  "),
            (red_s, "LIVE"),
            (txt, f" {BULLET} "),
            (acc, "FAST"),
            (txt, f" {BULLET} "),
            (acc2, "LOCAL-FIRST"),
            (b_sty, f"  {track}"),
        ]
        tag_pad = max(0, (h_iw - line_len(tagline)) // 2)
        hero_rows.append([])
        hero_rows.append([("", " " * tag_pad)] + tagline)
        hero_box = box_lines("", hero_rows, inner_w, hero_h, focused=False, border_style=b_sty)

        # Left Menu Box
        l_iw = left_w - 2
        menu_focused = (state["pane"] == "menu") and not dim_bg
        menu_rows = []
        name_w = 27
        for idx, (num, _mod, label, desc, _bullets, _cli) in enumerate(_MENU_ITEMS):
            if idx == 6:
                menu_rows.append([(b_sty, " " + H * (l_iw - 2) + " ")])
            is_sel = (idx == state["menu_idx"]) and menu_focused
            if is_sel:
                pref = f" {PTR} [{num}] "
                desc_w = max(0, l_iw - len(pref) - name_w - 1)
                row_txt = f"{pref}{label.ljust(name_w)}{trunc(desc, desc_w)}"
                menu_rows.append([(th["sel_bg"], row_txt.ljust(l_iw))])
            else:
                num_sty = th["dim"] if (idx == 6 or dim_bg) else acc2
                lbl_sty = th["dim"] if (idx == 6 or dim_bg) else (acc if idx == state["menu_idx"] else txt)
                desc_w = max(0, l_iw - 7 - name_w - 1)
                menu_rows.append([
                    (num_sty, f"   [{num}] "),
                    (lbl_sty, label.ljust(name_w)),
                    (th["dim"], trunc(desc, desc_w)),
                ])
        left_box = box_lines("INDIAN RAILWAYS", menu_rows, left_w, split_h, focused=menu_focused, border_style=b_sty)

        # Right Panel: RECENT & SAVED (interactive) or SELECTED MODULE
        r_iw = right_w - 2
        right_focused = (state["pane"] == "recent") and (state["right_tab"] == "recent") and not dim_bg
        if state["right_tab"] == "info":
            num, _mod, label, _desc, bullets, cli_hint = _MENU_ITEMS[state["menu_idx"]]
            head_txt = f"[{num}] {label.upper()}"
            hp = max(0, (r_iw - len(head_txt)) // 2)
            r_rows = [
                [("", " " * hp), (acc, head_txt)],
                [(b_sty, " " + H * (r_iw - 2) + " ")],
            ]
            for b_txt in bullets:
                r_rows.append([(acc2, f" {DEST} "), (txt, trunc(b_txt, r_iw - 4))])
            while len(r_rows) < split_h - 4:
                r_rows.append([])
            r_rows.append([(b_sty, " " + H * (r_iw - 2) + " ")])
            r_rows.append([(acc2, " CLI: "), (th["dim"], trunc(cli_hint, r_iw - 7))])
            right_box = box_lines("SELECTED MODULE", r_rows, right_w, split_h, focused=False, border_style=b_sty, right_title="Tab: Recent")
        else:
            store = load_store()
            pnrs, routes, trains, selectable = _build_recent_entries()
            channels = set(store.get("channels") or ["console"])
            if selectable:
                state["recent_idx"] = max(0, min(state["recent_idx"], len(selectable) - 1))

            def _sub_hdr(title_s: str):
                lbl = f" {title_s} "
                d = max(0, r_iw - 2 - len(lbl))
                ld = d // 2
                rd = d - ld
                return [(b_sty, " " + H * ld), (t_sty, lbl), (b_sty, H * rd + " ")]

            flat_i = 0
            r_rows = [_sub_hdr("WATCHED PNR")]
            if pnrs:
                p0 = pnrs[0]
                is_sel = right_focused and (flat_i == state["recent_idx"])
                p_str = f" {PTR if is_sel else DEST} {p0.get('pnr', '')}   {p0.get('train_number', '')}   {p0.get('status', '')}".rstrip()
                r_rows.append([(th["sel_bg"], trunc(p_str, r_iw).ljust(r_iw))] if is_sel else [(acc, trunc(p_str, r_iw))])
                flat_i += 1
            else:
                r_rows.append([(th["dim"], "   No watched PNRs yet (open [6] PNR)")])

            ch_frags = [("", "  ")]
            for _key_c, ch_id, ch_lbl in (("C", "console", "Console"), ("T", "telegram", "Telegram"), ("E", "email", "Email")):
                on = ch_id in channels
                mark = f"{CHECK} " if on else "  "
                ch_frags.append((ok_s if on else th["dim"], f"[{mark}{ch_lbl}] "))
            r_rows.append(ch_frags)

            r_rows.append(_sub_hdr("RECENT ROUTES"))
            if routes:
                for rt in routes:
                    is_sel = right_focused and (flat_i == state["recent_idx"])
                    tag = f" ({rt['tag']})" if rt.get("tag") else ""
                    dt = f"  {rt['date']}" if rt.get("date") else ""
                    line_s = f" {PTR if is_sel else DEST} {rt['from']} -> {rt['to']}{dt}{tag}"
                    if is_sel:
                        r_rows.append([(th["sel_bg"], trunc(line_s, r_iw).ljust(r_iw))])
                    else:
                        r_rows.append([(acc2, f" {DEST} "), (txt, f"{rt['from']} -> {rt['to']}"), (acc2, trunc(f"{dt}{tag}", max(4, r_iw - 18)))])
                    flat_i += 1
            else:
                r_rows.append([(th["dim"], "   Search routes in [5] Trains or [1] Fare")])

            r_rows.append(_sub_hdr("RECENT TRAINS"))
            if trains:
                for tr in trains:
                    is_sel = right_focused and (flat_i == state["recent_idx"])
                    del_s = f" (+{tr['delay']}m)" if tr.get("delay") else ""
                    tname_u = str(tr.get("train_name") or "").upper()
                    if is_sel:
                        line_s = f" {PTR} {tr['train_number']} {tname_u}{del_s}"
                        r_rows.append([(th["sel_bg"], trunc(line_s, r_iw).ljust(r_iw))])
                    else:
                        r_rows.append([
                            (acc2, f" {DEST} "),
                            (txt, f"{tr['train_number']} "),
                            (acc2, trunc(tname_u, max(6, r_iw - 19))),
                            (acc if del_s else th["dim"], del_s),
                        ])
                    flat_i += 1
            else:
                r_rows.append([(th["dim"], "   Track a train in [3] Live Train Status")])

            right_box = box_lines("RECENT & SAVED", r_rows, right_w, split_h, focused=right_focused, border_style=b_sty, right_title="Tab: Info")

        split_rows = hstack([left_box, right_box], gap=1)
        body = []
        for r in hero_box:
            body.append([("", " ")] + r + [("", " ")])
        for r in split_rows:
            body.append([("", " ")] + r + [("", " ")])

        footer = "[Arrows] Nav/Pane | [Tab] Recent/Info | [C/T/E] Alerts | [Ctrl+K] Command | [Enter] Launch | [Esc] Exit"
        outer = box_lines(
            f"{DEST} INDIAN RAILWAYS INTELLIGENCE {DEST}",
            body,
            frame_w,
            len(body) + 2,
            focused=False,
            border_style=b_sty,
            bottom_text=footer,
        )
        return lines_to_ft(outer)

    # Floating Command Palette overlay
    def _pal_top():
        th = get_theme()
        lbl = f" {DEST} COMMAND PALETTE (Ctrl+K) {DEST} "
        d = max(0, modal_iw - len(lbl))
        return FormattedText([(th["focus"], TL + H * (d // 2) + lbl + H * (d - d // 2) + TR)])

    def _pal_in_left():
        th = get_theme()
        return FormattedText([(th["focus"], V + " "), (th["red"], "> ")])

    def _pal_in_right():
        th = get_theme()
        badge, _, _ = parse_palette_input(pal_buf.text, _lookup_train_name)
        return FormattedText([(th["accent_alt"], f"[ {badge} ] ".rjust(30)), (th["focus"], V)])

    def _pal_body():
        th = get_theme()
        _badge, heading, actions = parse_palette_input(pal_buf.text, _lookup_train_name)
        if actions:
            state["pal_idx"] = max(0, min(state["pal_idx"], len(actions) - 1))

        rows = []
        h_lbl = f" {trunc(heading, modal_iw - 6)} "
        d = max(0, modal_iw - len(h_lbl))
        rows.append([(th["border"], H * (d // 2)), (th["title"], h_lbl), (th["border"], H * (d - d // 2))])

        for idx, act in enumerate(actions[:6]):
            is_sel = idx == state["pal_idx"]
            pref = f" {PTR} " if is_sel else "   "
            left_s = f"{pref}[{act['key']}] {act['label']}".ljust(28)
            desc_s = trunc(act["desc"], max(4, modal_iw - 30))
            if is_sel:
                rows.append([(th["sel_bg"], (left_s + desc_s).ljust(modal_iw))])
            else:
                rows.append([(th["accent_alt"], f"   [{act['key']}] "), (th["text"], act["label"].ljust(21)), (th["dim"], desc_s)])

        while len(rows) < 7:
            rows.append([])

        ex_lbl = " SMART ROUTING EXAMPLES "
        ed = max(0, modal_iw - len(ex_lbl))
        rows.append([(th["border"], H * (ed // 2)), (th["title"], ex_lbl), (th["border"], H * (ed - ed // 2))])
        rows.append([(th["accent_alt"], f" {DEST} "), (th["text"], "Type 5 digits   (12775)       -> "), (th["dim"], "Live Status / Fare / Refund")])
        rows.append([(th["accent_alt"], f" {DEST} "), (th["text"], "Type 10 digits  (5005875672)  -> "), (th["dim"], "PNR Status & Live Watch")])
        rows.append([(th["accent_alt"], f" {DEST} "), (th["text"], "Type route pair (TNKU-BMT)    -> "), (th["dim"], "Trains & Seat Availability")])
        rows.append([(th["border"], H * modal_iw)])
        rows.append([(th["dim"], trunc("  [Up/Down] Select Action  |  [Enter] Jump Immediately  |  [Esc] Close", modal_iw))])

        framed = [[(th["focus"], V)] + fit(r, modal_iw) + [(th["focus"], V)] for r in rows]
        framed.append([(th["focus"], BL + H * modal_iw + BR)])
        return lines_to_ft(framed)

    main_win = Window(
        FormattedTextControl(_render_main_screen, focusable=True, show_cursor=False),
        width=frame_w,
        height=hero_h + split_h + 2,
        dont_extend_width=True,
        dont_extend_height=True,
    )

    palette_modal = HSplit([
        Window(FormattedTextControl(_pal_top, show_cursor=False), width=modal_w, height=1, dont_extend_width=True, dont_extend_height=True),
        VSplit([
            Window(FormattedTextControl(_pal_in_left, show_cursor=False), width=4, height=1, dont_extend_width=True, dont_extend_height=True),
            pal_input_win,
            Window(FormattedTextControl(_pal_in_right, show_cursor=False), width=31, height=1, dont_extend_width=True, dont_extend_height=True),
        ]),
        Window(FormattedTextControl(_pal_body, show_cursor=False), width=modal_w, height=14, dont_extend_width=True, dont_extend_height=True),
    ])

    @Condition
    def is_pal_open():
        return state["palette_open"]

    @Condition
    def is_pal_closed():
        return not state["palette_open"]

    base_layout = HSplit([
        Window(FormattedTextControl(_render_top_nav, show_cursor=False), width=frame_w, height=1, dont_extend_width=True, dont_extend_height=True),
        main_win,
    ])

    root = FloatContainer(
        content=base_layout,
        floats=[
            Float(
                content=ConditionalContainer(palette_modal, filter=is_pal_open),
                top=4,
                left=max(2, (frame_w - modal_w) // 2),
            )
        ],
    )

    kb = KeyBindings()

    # Main menu & Recent pane navigation
    @kb.add("up", filter=is_pal_closed)
    def _(e):
        if state["pane"] == "recent":
            _, _, _, selectable = _build_recent_entries()
            if selectable:
                state["recent_idx"] = (state["recent_idx"] - 1) % len(selectable)
        else:
            state["menu_idx"] = (state["menu_idx"] - 1) % len(_MENU_ITEMS)
        e.app.invalidate()

    @kb.add("down", filter=is_pal_closed)
    def _(e):
        if state["pane"] == "recent":
            _, _, _, selectable = _build_recent_entries()
            if selectable:
                state["recent_idx"] = (state["recent_idx"] + 1) % len(selectable)
        else:
            state["menu_idx"] = (state["menu_idx"] + 1) % len(_MENU_ITEMS)
        e.app.invalidate()

    @kb.add("right", filter=is_pal_closed)
    def _(e):
        if state["right_tab"] == "recent":
            _, _, _, selectable = _build_recent_entries()
            if selectable:
                state["pane"] = "recent"
                state["recent_idx"] = min(state["recent_idx"], len(selectable) - 1)
        e.app.invalidate()

    @kb.add("left", filter=is_pal_closed)
    def _(e):
        state["pane"] = "menu"
        e.app.invalidate()

    @kb.add("tab", filter=is_pal_closed)
    def _(e):
        if state["right_tab"] == "recent":
            state["right_tab"] = "info"
            state["pane"] = "menu"
        else:
            state["right_tab"] = "recent"
        e.app.invalidate()

    @kb.add("enter", filter=is_pal_closed)
    def _(e):
        if state["pane"] == "recent":
            _, _, _, selectable = _build_recent_entries()
            if selectable and 0 <= state["recent_idx"] < len(selectable):
                e.app.exit(result=selectable[state["recent_idx"]]["action"])
                return
        mod = _MENU_ITEMS[state["menu_idx"]][1]
        e.app.exit(result=None if mod == "exit" else {"module": mod})

    # Alert channel quick toggles on launcher
    @kb.add("c", filter=is_pal_closed)
    @kb.add("C", filter=is_pal_closed)
    def _(e):
        _toggle_channel("console")
        e.app.invalidate()

    @kb.add("t", filter=is_pal_closed)
    @kb.add("T", filter=is_pal_closed)
    def _(e):
        _toggle_channel("telegram")
        e.app.invalidate()

    @kb.add("e", filter=is_pal_closed)
    @kb.add("E", filter=is_pal_closed)
    def _(e):
        _toggle_channel("email")
        e.app.invalidate()

    for _idx, (_num, _mod, *_rest) in enumerate(_MENU_ITEMS):
        @kb.add(_num, filter=is_pal_closed)
        def _(e, m=_mod):
            e.app.exit(result=None if m == "exit" else {"module": m})

    for _fk, _mod, _flbl, _mname in NAV_MODULES:
        @kb.add(_fk)
        def _(e, target=_mod):
            e.app.exit(result={"module": target})

    # Command Palette bindings
    @kb.add("c-k")
    def _(e):
        if state["palette_open"]:
            state["palette_open"] = False
            e.app.layout.focus(main_win)
        else:
            state["palette_open"] = True
            state["pal_idx"] = 0
            pal_buf.text = ""
            e.app.layout.focus(pal_input_win)
        e.app.invalidate()

    @kb.add("up", filter=is_pal_open)
    def _(e):
        _b, _h, acts = parse_palette_input(pal_buf.text, _lookup_train_name)
        if acts:
            state["pal_idx"] = (state["pal_idx"] - 1) % len(acts)
        e.app.invalidate()

    @kb.add("down", filter=is_pal_open)
    def _(e):
        _b, _h, acts = parse_palette_input(pal_buf.text, _lookup_train_name)
        if acts:
            state["pal_idx"] = (state["pal_idx"] + 1) % len(acts)
        e.app.invalidate()

    @kb.add("escape", eager=True)
    def _(e):
        if state["palette_open"]:
            state["palette_open"] = False
            e.app.layout.focus(main_win)
            e.app.invalidate()
        elif state["pane"] == "recent":
            state["pane"] = "menu"
            e.app.invalidate()
        else:
            e.app.exit(result=None)

    @kb.add("q", filter=is_pal_closed)
    @kb.add("Q", filter=is_pal_closed)
    @kb.add("c-c")
    def _(e):
        e.app.exit(result=None)

    style = Style.from_dict({"cmd-input": "bold fg:#ffd166"})
    app = configure_app(Application(
        layout=Layout(root, focused_element=main_win),
        key_bindings=kb,
        style=style,
        full_screen=True,
        output=output,
    ))
    try:
        return app.run()
    except (KeyboardInterrupt, EOFError):
        return None


_CLI_DISPATCH = {
    "fare": ("src.cli.fare", "cli_fare"),
    "cancel": ("src.cli.refund", "cli_cancel"),
    "refund": ("src.cli.refund", "cli_refund"),
    "status": ("src.cli.status", "cli_status"),
    "station": ("src.cli.station", "cli_station"),
    "trains": ("src.cli.trains", "cli_trains"),
    "peak": ("src.cli.peak", "cli_peak"),
    "pnr": ("src.cli.pnr", "cli_pnr"),
    "coach": ("src.cli.coach", "cli_coach"),
    "map": ("src.cli.map", "cli_map"),
}

_INTERACTIVE_MODULES = ("fare", "refund", "status", "station", "trains", "pnr", "coach")


def main():
    if len(sys.argv) >= 2:
        cmd = sys.argv[1].lower()
        rest = sys.argv[2:]
        if cmd in _CLI_DISPATCH:
            mod_name, attr = _CLI_DISPATCH[cmd]
            handler = getattr(importlib.import_module(mod_name), attr)
            handler(rest)
        else:
            print("Usage:")
            print("  python main.py fare <train> <from> <to> <class> [quota] [payment] [gateway] [peak] [date] [pmode] [adults] [children] [--allow-static-estimate]")
            print("  python main.py cancel <base> <class> <hours> [quota] [status]")
            print("  python main.py refund <train> <from> <to> <class> [quota] [payment] [gateway] [peak] [date] [hours] [status] [pax] [pmode] [--allow-static-estimate]")
            print("  python main.py status <train> [date] [-w|--live] [--coach CODE]")
            print("  python main.py station <code> [hours] [-w|--live]")
            print("  python main.py trains <from> <to> [category]")
            print("  python main.py peak <train>")
            print("  python main.py pnr <number> [--watch|-w] [--interval N] [--trigger rac_to_cnf|to_cnf|any_change] [--max-polls N] [--raw]")
            print("  python main.py coach <train> [--station CODE] [--coach CODE] [--rake]")
            print("  python main.py map [--zone ZONE] [--state STATE] [--station CODE] [--radius KM] [--train NUMBER] [--width N] [--height N] [--detail|--overview] [--style schematic|ascii|outline|sixel] [--network] [--outline-only] [--live] [--json]  (default style: sixel on capable terminals, else ascii)")
            print("  python main.py                                (interactive menu)")
        return

    from src.services.banner import clear_screen
    from src.services.tui_kit import set_pending
    from src.services.ui import _make_output, pause_prompt

    output = _make_output()
    _handler_cache: dict[str, object] = {}

    def _get_handler(mod_name: str):
        if mod_name not in _handler_cache:
            module = importlib.import_module(f"src.interactive.{mod_name}")
            _handler_cache[mod_name] = getattr(module, f"interactive_{mod_name}")
        return _handler_cache[mod_name]

    pending_action: dict | None = None

    while True:
        action = pending_action or _run_launcher(output)
        pending_action = None

        if not action or action.get("module") in (None, "exit"):
            print("\nSee you Soon.")
            break

        mod = str(action["module"])
        handler = _get_handler(mod) if mod in _INTERACTIVE_MODULES else None
        if handler is None:
            continue

        while True:
            clear_screen()
            set_pending(mod, action)
            sig = inspect.signature(handler).parameters
            if mod == "status" and "initial_train" in sig:
                res = handler(initial_train=action.get("train"))
            elif mod == "pnr" and "initial_pnr" in sig:
                res = handler(initial_pnr=action.get("pnr"))
            elif mod == "station" and "initial_station" in sig:
                res = handler(initial_station=action.get("station"))
            elif mod == "trains" and "initial_from" in sig:
                res = handler(initial_from=action.get("from"), initial_to=action.get("to"))
            elif mod in ("fare", "refund", "coach") and "initial_train" in sig:
                res = handler(initial_train=action.get("train"))
            else:
                res = handler()

            if isinstance(res, dict) and res.get("module"):
                if res["module"] != "__menu__":
                    pending_action = res
                break

            pause_act = pause_prompt(output=output)
            if pause_act == "again":
                continue
            if pause_act == "quit":
                print("\nSee you Soon.")
                return
            break


if __name__ == "__main__":
    main()