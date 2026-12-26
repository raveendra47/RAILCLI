import calendar
import threading
from datetime import datetime as _dt

from prompt_toolkit import Application
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.filters import Condition
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout.containers import HSplit, VSplit, Window
from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl
from prompt_toolkit.layout.layout import Layout
from prompt_toolkit.styles import Style

from src.constants import AC_CLASSES, CLASS_ALIASES, CLASS_LABELS, QUOTA_OPTIONS
from src.display.fare import print_fare_result
from src.services.fare import FareCalculator, _is_peak_season, get_fare_calculator
from src.services.tui_kit import (
    BL, BR, BULLET, CROSS, DEST, EM, H, NAV_MODULES, PTR, TL, TR, V,
    box_lines, consume_pending, cycle_theme, fit, get_theme, hstack,
    line_len, lines_to_ft, open_command_palette, record_recent_route,
    record_recent_train, render_top_nav_bar, set_pending, trunc,
)
from src.services.ui import (
    GW_LABELS, MODE_GATEWAYS, PMT_CHARGE_KEY, PMT_OPTIONS, _make_output,
)
from src.services.validators import validate_train

RS = "\u20b9"
L_ARR = "\u25c0"
R_ARR = "\u25b6"

_SHORT_PMT = {
    "upi": "UPI",
    "debit": "Debit Card",
    "credit": "Credit Card",
    "rupay": "RuPay Debit",
    "net_banking": "Net Banking",
    "wallet": "Wallet",
    "autopay": "Autopay",
    "international": "Int'l Card",
    "irctc_ewallet": "IRCTC eWallet",
}
_QUOTA_SHORT = {"GN": "General", "TATKAL": "Tatkal", "PREMIUM_TATKAL": "Prem. Tatkal"}


def _fmt_rs(val) -> str:
    v = float(val or 0)
    return RS + ("{:,.0f}".format(v) if v % 1 == 0 else "{:,.2f}".format(v))


def _parse_ymd(raw) -> tuple[int, int, int]:
    now = _dt.now()
    s = str(raw or "").strip()
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d-%b-%Y", "%d %b %Y"):
        try:
            d = _dt.strptime(s, fmt)
            return d.year, d.month, d.day
        except ValueError:
            continue
    return now.year, now.month, now.day


def _build_station_grid(stops, sel_idx, width, height, title, focused, sel_style):
    th = get_theme()
    iw = width - 2
    per_page = 8
    total_pages = max(1, (len(stops) + per_page - 1) // per_page)
    page = sel_idx // per_page
    start = page * per_page

    cols = 4
    base_cw, rem = divmod(iw - (cols - 1), cols)
    col_ws = [base_cw + (1 if c < rem else 0) for c in range(cols)]
    div_sty = th["focus"] if focused else th["border"]

    rows = []
    for grid_r in range(2):
        code_line, km_line = [], []
        for c in range(cols):
            if c > 0:
                code_line.append((div_sty, V))
                km_line.append((div_sty, V))
            cw = col_ws[c]
            idx = start + grid_r * cols + c
            if idx < len(stops):
                st = stops[idx]
                code = str(st.get("station_code", ""))
                km = "{}km".format(st.get("distance_km", 0))
                is_sel = idx == sel_idx
                sty = sel_style if is_sel else th["text"]
                pref = f"{PTR} " if is_sel else "  "
                code_line.append((sty, trunc(pref + code, cw).ljust(cw)))
                km_line.append((sty, trunc("  " + km, cw).ljust(cw)))
            else:
                code_line.append(("", " " * cw))
                km_line.append(("", " " * cw))
        rows.append(code_line)
        rows.append(km_line)
        if grid_r == 0:
            mid = []
            for c, cw in enumerate(col_ws):
                if c > 0:
                    mid.append((div_sty, CROSS))
                mid.append((div_sty, H * cw))
            rows.append(mid)

    full_title = f"{title} ({page + 1}/{total_pages})" if total_pages > 1 else title
    return box_lines(full_title, rows, width, height, focused=focused)


def _build_class_box(classes, sel_idx, width, height, focused):
    th = get_theme()
    iw = width - 2
    visible = height - 2
    scroll = max(0, min(sel_idx - visible + 1, max(0, len(classes) - visible)))
    rows = []
    for i in range(scroll, min(len(classes), scroll + visible)):
        code = classes[i]
        is_sel = i == sel_idx
        sty = th["accent"] if is_sel else th["text"]
        pref = f" {PTR} " if is_sel else "   "
        rows.append([(sty, trunc(f"{pref}{code:<3s} {CLASS_LABELS.get(code, '')}", iw))])
    return box_lines("SELECT CLASS", rows, width, height, focused=focused)


def _build_quota_box(quotas, sel_idx, width, height, focused):
    th = get_theme()
    iw = width - 2
    visible = height - 2
    scroll = max(0, min(sel_idx - visible + 1, max(0, len(quotas) - visible)))
    rows = []
    for i in range(scroll, min(len(quotas), scroll + visible)):
        code, _desc = quotas[i]
        is_sel = i == sel_idx
        sty = th["accent"] if is_sel else th["text"]
        pref = f" {PTR} " if is_sel else "   "
        line = f"{pref}GN  General" if code == "GN" else f"{pref}{code.replace('_', ' ')}"
        rows.append([(sty, trunc(line, iw))])
    return box_lines("SELECT QUOTA", rows, width, height, focused=focused)


def _build_passengers_box(adults, children, has_pl, peak_override, journey_date, cursor_row, width, height, focused):
    th = get_theme()
    iw = width - 2
    rows = []

    def _row(idx, label, val_str, val_sty):
        active = focused and cursor_row == idx
        p = f" {PTR} " if active else "   "
        box_txt = f"[{val_str:^4s}]"
        lbl_w = max(4, iw - len(p) - len(box_txt) - 1)
        return [
            (th["focus"] if active else "", p),
            (th["text"], trunc(label, lbl_w).ljust(lbl_w)),
            ("", " "),
            (val_sty, box_txt),
        ]

    rows.append(_row(0, "Adults (incl. Sr.):", str(adults), th["accent"]))
    rows.append(_row(1, "Children (5-12):", str(children), th["accent_alt"]))

    if has_pl:
        if peak_override is True:
            s_val, s_sty = "PEAK", th["accent"]
        elif peak_override is False:
            s_val, s_sty = "LEAN", th["accent_alt"]
        else:
            auto = _is_peak_season(journey_date)
            s_val = "PEAK" if auto is not False else "LEAN"
            s_sty = th["accent"] if auto is not False else th["accent_alt"]
        rows.append(_row(2, "Season (Auto/Tog):", s_val, s_sty))
    else:
        rows.append([(th["dim"], trunc("   [<-/->] Adjust count", iw))])

    return box_lines("PASSENGERS", rows, width, height, focused=focused)


def _build_date_box(year, month, day, width, height, focused):
    th = get_theme()
    iw = width - 2
    header = f"{L_ARR} {calendar.month_abbr[month]} {year} {R_ARR}"
    h_pad = max(0, (iw - len(header)) // 2)
    cal_pad = max(0, (iw - 20) // 2)
    rows = [
        [("", " " * h_pad), (th["text"], header)],
        [("", " " * cal_pad), (th["title"], "Mo Tu We Th Fr Sa Su")],
    ]
    for wk in calendar.monthcalendar(year, month):
        line = [("", " " * cal_pad)]
        for col_i, d in enumerate(wk):
            if col_i > 0:
                line.append(("", " "))
            if d == 0:
                line.append(("", "  "))
            elif d == day:
                line.append((th["sel_bg"], f"{d:>2d}"))
            elif col_i == 6:
                line.append((th["dim"], f"{d:>2d}"))
            else:
                line.append((th["text"], f"{d:>2d}"))
        rows.append(line)
    while len(rows) < height - 2:
        rows.append([])
    return box_lines("SELECT DATE", rows, width, height, focused=focused)


def _build_pmode_box(payment_mode, is_ac, surcharges, width, height, focused):
    th = get_theme()
    iw = width - 2
    cf = surcharges.get("convenience_fee", {}).get("e_ticket", {})
    key = "ac" if is_ac else "non_ac"
    reg_fee = cf.get("regular", {}).get(key, 30 if is_ac else 15)
    upi_fee = cf.get("upi_bhim", {}).get(key, 20 if is_ac else 10)
    m1_sel = payment_mode == 1
    m2_sel = payment_mode == 2
    rows = [
        [(th["accent"] if m1_sel else th["text"], trunc(f"{PTR if m1_sel else ' '} Cards/NB/Wallets", iw))],
        [(th["accent"] if m1_sel else th["dim"], trunc(f"  (Rs.{reg_fee}+{reg_fee * 0.18:.2f})", iw))],
        [],
        [(th["accent"] if m2_sel else th["text"], trunc(f"{PTR if m2_sel else ' '} BHIM/UPI", iw))],
        [(th["accent"] if m2_sel else th["dim"], trunc(f"  (Rs.{upi_fee}+{upi_fee * 0.18:.2f})", iw))],
    ]
    return box_lines("PAYMENT MODE", rows, width, height, focused=focused)


def _build_ptype_box(shown_pmts, sel_idx, gateway, avail_gws, width, height, focused):
    th = get_theme()
    iw = width - 2
    left_w = min(13, iw // 2)
    right_w = iw - left_w
    rows = []
    for r in range(5):
        line = []
        for col_offset, col_w in ((0, left_w), (5, right_w)):
            idx = col_offset + r
            if idx < len(shown_pmts):
                code, label = shown_pmts[idx]
                short = _SHORT_PMT.get(code, label)
                is_sel = idx == sel_idx
                sty = th["accent_alt"] if is_sel else th["text"]
                pref = PTR if is_sel else " "
                line.append((sty, trunc(f"{pref} {short}", col_w).ljust(col_w)))
            else:
                line.append(("", " " * col_w))
        rows.append(line)

    rows.append([(th["border"], H * iw)])
    gw_lbl = GW_LABELS.get(gateway, gateway)
    if len(avail_gws) > 1:
        rows.append([(th["accent"], trunc(f" GW: {L_ARR} {gw_lbl} {R_ARR}", iw))])
        rows.append([(th["dim"], trunc(" [G] Cycle gateway", iw))])
    else:
        rows.append([(th["accent_alt"], trunc(f" GW: {gw_lbl}", iw))])
        rows.append([])
    return box_lines("PAYMENT TYPE", rows, width, height, focused=focused)


def _build_fare_statement_box(result, ctx, width, height):
    th = get_theme()
    iw = width - 2
    div_sty = th["border"]

    q_short = _QUOTA_SHORT.get(ctx["quota"], ctx["quota"])
    pax = f"{ctx['adults']} Adult" + ("" if ctx["adults"] == 1 else "s")
    if ctx["children"]:
        pax += f" +{ctx['children']}Ch"
    pmt_short = _SHORT_PMT.get(ctx["pmt_method"], ctx["pmt_method"].upper())
    if ctx["pmt_method"] != "irctc_ewallet":
        pmt_short = f"{pmt_short}/{GW_LABELS.get(ctx['gateway'], ctx['gateway'])}"

    summary = [
        (th["accent_alt"], f" {ctx['cls']}"),
        (th["dim"], f" {BULLET} "),
        (th["accent"], q_short),
        (th["dim"], f" {BULLET} "),
        (th["text"], pax),
        (th["dim"], f" {BULLET} "),
        (th["accent_alt"], pmt_short),
    ]

    if "error" in result:
        err_msg = str(result["error"])
        rows = [summary, [(div_sty, H * iw)], [], [(th["err"], "  Cannot calculate fare:")]]
        cur = "  "
        for w in err_msg.split():
            if len(cur) + len(w) + 1 > iw - 1:
                rows.append([(th["err"], cur)])
                cur = "  " + w
            else:
                cur += (" " if cur.strip() else "") + w
        if cur.strip():
            rows.append([(th["err"], cur)])
        return box_lines("FARE STATEMENT", rows, width, height, focused=False)

    w_per = 10 if iw >= 42 else 9
    w_tot = 11 if iw >= 42 else 10
    w_comp = max(12, iw - 2 - w_per - w_tot)

    def _tbl_row(c1, c2, c3, s1=None, s2=None, s3=None):
        return [
            (s1 or th["text"], " " + trunc(c1, w_comp - 1).ljust(w_comp - 1)),
            (div_sty, V),
            (s2 or th["text"], trunc(c2, w_per - 1).rjust(w_per - 1) + " "),
            (div_sty, V),
            (s3 or th["text"], trunc(c3, w_tot - 1).rjust(w_tot - 1) + " "),
        ]

    def _tbl_rule():
        return [(div_sty, H * w_comp + CROSS + H * w_per + CROSS + H * w_tot)]

    base_per = float(result.get("base_fare", 0) or 0)
    tatkal_per = float(result.get("tatkal_charge", 0) or 0)
    sf_per = float(result.get("superfast_surcharge", 0) or 0)
    res_per = float(result.get("reservation_fee", 0) or 0)
    gst_per = float(result.get("gst_on_fare", 0) or 0)

    base_tot = float(result.get("base_total", 0) or 0)
    tatkal_tot = float(result.get("tatkal_total", 0) or 0)
    sf_tot = float(result.get("superfast_total", 0) or 0)
    res_tot = float(result.get("reservation_total", 0) or 0)
    gst_tot = float(result.get("gst_on_fare_total", 0) or 0)
    rnd = float(result.get("rounding_adjustment", 0) or 0)

    cf = float(result.get("convenience_fee", 0) or 0) + float(result.get("convenience_fee_gst", 0) or 0)
    pg = float(result.get("payment_gateway_charge", 0) or 0) + float(result.get("payment_gateway_gst", 0) or 0)

    sub_per = base_per + tatkal_per + sf_per + res_per + gst_per
    sub_tot = base_tot + tatkal_tot + sf_tot + res_tot + gst_tot + rnd
    total = float(result.get("total", round(sub_tot + cf + pg, 2)) or 0)
    grand_per = total / max(ctx["adults"] + ctx["children"], 1)

    ps = result.get("peak_season", None)
    ps_tag, ps_sty = (
        ("[PEAK]", th["accent"]) if ps is True else
        ("[LEAN]", th["accent_alt"]) if ps is False else
        ("[STD]", th["dim"])
    )

    rows = [
        summary,
        [(div_sty, H * iw)],
        _tbl_row("Component", "Per adult", "Total", th["title"], th["title"], th["title"]),
        _tbl_rule(),
        _tbl_row("Base fare", _fmt_rs(base_per), _fmt_rs(base_tot)),
        _tbl_row("Tatkal charge", _fmt_rs(tatkal_per) if tatkal_per else EM, _fmt_rs(tatkal_tot) if tatkal_tot else EM),
        _tbl_row("Superfast surcharge", _fmt_rs(sf_per) if sf_per else EM, _fmt_rs(sf_tot) if sf_tot else EM),
        _tbl_row("Reservation fee", _fmt_rs(res_per) if res_per else EM, _fmt_rs(res_tot) if res_tot else EM),
        _tbl_row("GST on fare (5%)", _fmt_rs(gst_per) if gst_per else EM, _fmt_rs(gst_tot) if gst_tot else EM),
        _tbl_row("Rounding (to \u20b95)", EM, _fmt_rs(rnd) if rnd else EM),
        _tbl_rule(),
        _tbl_row("Ticket subtotal", _fmt_rs(sub_per), _fmt_rs(sub_tot), th["title"], th["title"], th["title"]),
        _tbl_row("Convenience fee(NR)", EM, _fmt_rs(cf) if cf else EM, th["dim"], th["dim"], th["text"]),
        _tbl_row("PG charge (NR)", EM, _fmt_rs(pg) if pg else EM, th["dim"], th["dim"], th["text"]),
        [],
        _tbl_rule(),
        _tbl_row("GRAND TOTAL", _fmt_rs(grand_per), _fmt_rs(total), th["accent"], th["accent"], th["accent_alt"]),
        [],
        [(ps_sty, f" {ps_tag}"), (th["dim"], " NR = non-refundable on cancel")],
    ]
    return box_lines("FARE STATEMENT", rows, width, height, focused=False)


def interactive_fare(initial_train: str | None = None) -> dict | None:
    """Interactive split-screen Fare Calculator TUI with inline train switching and deep links."""
    pending = consume_pending("fare")
    fc = get_fare_calculator()
    output = _make_output()
    quotas = list(QUOTA_OPTIONS)

    y0, m0, d0 = _parse_ymd(pending.get("date"))
    state = {
        "tnum": "",
        "train_data": None,
        "category": "",
        "err_msg": "Type a 5-digit train number above and press [Enter]",
        "focus": 0,  # 0:FROM, 1:TO, 2:CLASS, 3:QUOTA, 4:PAX, 5:DATE, 6:PMODE, 7:PTYPE
        "from_idx": 0,
        "to_rel_idx": 0,
        "cls_idx": 0,
        "quota_idx": 0,
        "adults": max(1, int(pending.get("adults") or 1)),
        "children": max(0, int(pending.get("children") or 0)),
        "pax_row": 0,
        "peak_override": None,
        "year": y0,
        "month": m0,
        "day": d0,
        "pmode": int(pending.get("pmode") or 1),
        "pmt_idx": 0,
        "gw_idx": 0,
        "nav_action": None,
        "confirmed": None,
        "load_seq": 0,
        "loading_train": "",
    }

    size = output.get_size()
    term_w = max(80, size.columns or 124)
    side_by_side = term_w >= 118
    frame_w = min(term_w, 146) if side_by_side else max(80, min(term_w, 100))
    inner_frame_w = frame_w - 4

    app_ref: list[Application | None] = [None]

    def _route_stops():
        return (state["train_data"] or {}).get("route") or []

    def _classes():
        return (state["train_data"] or {}).get("classes") or []

    def _to_stops():
        rs = _route_stops()
        return rs[state["from_idx"] + 1:] if len(rs) > 1 else []

    def _shown_pmts():
        return [p for p in PMT_OPTIONS if p[0] != "irctc_ewallet"] if state["pmode"] == 2 else list(PMT_OPTIONS)

    def _avail_gws(pmt_method):
        if pmt_method == "irctc_ewallet":
            return ["irctc_ewallet"]
        charge_key = PMT_CHARGE_KEY.get(pmt_method, "upi")
        gws_data = fc.surcharges.get("payment_gateway_charges", {}).get("_gateways", {})
        avail = [g for g in MODE_GATEWAYS[state["pmode"]] if charge_key in gws_data.get(g, {})]
        return avail or ["irctc_ipay"]

    def _apply_loaded_train(val: str, td, cat, prefill: dict | None = None) -> bool:
        if not td:
            state["err_msg"] = f"Train {val} not found in local timetable."
            return False
        rs = td.get("route") or []
        avail = td.get("classes") or []
        if len(rs) < 2 or not avail:
            state["err_msg"] = f"Train {val} has incomplete route or class data."
            return False

        state["tnum"] = val
        state["train_data"] = td
        state["category"] = str(cat or "")
        state["err_msg"] = ""
        state["from_idx"] = 0
        state["to_rel_idx"] = max(0, len(rs) - 2)
        state["cls_idx"] = avail.index("3A") if "3A" in avail else 0
        state["quota_idx"] = 0
        state["peak_override"] = None

        if prefill:
            pf_from = str(prefill.get("from") or "").upper()
            pf_to = str(prefill.get("to") or "").upper()
            if pf_from:
                fi = next((i for i, s in enumerate(rs[:-1]) if s.get("station_code") == pf_from), None)
                if fi is not None:
                    state["from_idx"] = fi
            if pf_to:
                ts = rs[state["from_idx"] + 1:]
                ti = next((i for i, s in enumerate(ts) if s.get("station_code") == pf_to), None)
                if ti is not None:
                    state["to_rel_idx"] = ti
            pf_cls = str(prefill.get("class") or "").upper()
            if pf_cls in avail:
                state["cls_idx"] = avail.index(pf_cls)
            pf_q = str(prefill.get("quota") or "").upper()
            if pf_q == "TQ":
                pf_q = "TATKAL"
            qi = next((i for i, (code, _) in enumerate(quotas) if code == pf_q), None)
            if qi is not None:
                state["quota_idx"] = qi

        record_recent_train(val, str(td.get("train_name") or ""))
        return True

    def _load_train(raw_tnum: str, prefill: dict | None = None) -> bool:
        ok, val = validate_train(raw_tnum)
        if not ok:
            state["err_msg"] = val
            return False
        td, cat = fc.find_train(val)
        return _apply_loaded_train(val, td, cat, prefill=prefill)

    def _finish_loaded(seq: int, val: str, td, cat) -> None:
        if seq != state["load_seq"]:
            return
        state["loading_train"] = ""
        if _apply_loaded_train(val, td, cat) and app_ref[0] is not None:
            app_ref[0].layout.focus(grid_win)
        if app_ref[0] is not None:
            app_ref[0].invalidate()

    def _load_train_async(raw_tnum: str) -> None:
        ok, val = validate_train(raw_tnum)
        if not ok:
            state["err_msg"] = val
            return
        state["load_seq"] += 1
        seq = state["load_seq"]
        state["loading_train"] = val
        state["err_msg"] = f"Loading train {val}…"

        def _worker() -> None:
            try:
                td, cat = fc.find_train(val)
            except Exception:
                td, cat = None, None
            app = app_ref[0]
            if app is not None:
                app.loop.call_soon_threadsafe(_finish_loaded, seq, val, td, cat)
            else:
                _finish_loaded(seq, val, td, cat)

        threading.Thread(target=_worker, daemon=True).start()

    def _sync_state():
        rs = _route_stops()
        if len(rs) >= 2:
            state["from_idx"] = max(0, min(state["from_idx"], len(rs) - 2))
            ts = _to_stops()
            state["to_rel_idx"] = max(0, min(state["to_rel_idx"], len(ts) - 1))
        shown = _shown_pmts()
        state["pmt_idx"] = max(0, min(state["pmt_idx"], len(shown) - 1))
        pmt_m = shown[state["pmt_idx"]][0]
        gws = _avail_gws(pmt_m)
        state["gw_idx"] = state["gw_idx"] % len(gws)
        av = _classes()
        if av and state["tnum"]:
            state["cls_idx"] = max(0, min(state["cls_idx"], len(av) - 1))
            has_pl = fc.has_peak_lean(state["tnum"], av[state["cls_idx"]])
            state["pax_row"] = min(state["pax_row"], 2 if has_pl else 1)
        dpm = calendar.monthrange(state["year"], state["month"])[1]
        state["day"] = max(1, min(state["day"], dpm))

    def _compute_live():
        _sync_state()
        rs = _route_stops()
        av = _classes()
        if not state["train_data"] or len(rs) < 2 or not av:
            return None, None
        frm = rs[state["from_idx"]]["station_code"]
        to = _to_stops()[state["to_rel_idx"]]["station_code"]
        cls = av[state["cls_idx"]]
        quota = quotas[state["quota_idx"]][0]
        shown = _shown_pmts()
        pmt_method = shown[state["pmt_idx"]][0]
        gws = _avail_gws(pmt_method)
        gateway = gws[state["gw_idx"]]
        jd = f"{state['year']:04d}-{state['month']:02d}-{state['day']:02d}"
        has_pl = fc.has_peak_lean(state["tnum"], cls)
        peak_val = state["peak_override"] if has_pl else None

        res = fc.calculate_fare(
            state["tnum"], frm, to, cls, quota, pmt_method, gateway,
            peak_season=peak_val, journey_date=jd, payment_mode=state["pmode"],
            num_adults=state["adults"], num_children=state["children"],
        )
        ctx = {
            "frm": frm, "to": to, "cls": cls, "quota": quota,
            "pmt_method": pmt_method, "gateway": gateway, "avail_gws": gws,
            "pmode": state["pmode"], "adults": state["adults"], "children": state["children"],
            "jd": jd, "has_pl": has_pl, "shown_pmts": shown,
        }
        return res, ctx

    def _on_train_accept(buf):
        _load_train_async(buf.text)
        if app_ref[0] is not None:
            app_ref[0].invalidate()
        return True

    train_buf = Buffer(multiline=False, accept_handler=_on_train_accept)
    start_tnum = str(initial_train or pending.get("train") or "").strip()
    loaded_initial = False
    if start_tnum:
        train_buf.text = start_tnum
        train_buf.cursor_position = len(start_tnum)
        loaded_initial = _load_train(start_tnum, prefill=pending)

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
        return render_top_nav_bar("fare", frame_w)

    def _outer_top():
        th = get_theme()
        lbl = f" {DEST} INDIAN RAILWAYS - FARE CALCULATOR {DEST} "
        d = max(0, frame_w - 2 - len(lbl))
        return FormattedText([(th["border"], TL + H * (d // 2)), (th["title"], lbl), (th["border"], H * (d - d // 2) + TR)])

    def _outer_bottom():
        th = get_theme()
        lbl = " [Tab] Panel | [Arrows] Adjust | [T] Train | [G] Gateway | [L] Live | [C] Refund | [Ctrl+K] Cmd | [Enter] OK | [Esc] Back "
        clean = trunc(lbl, frame_w - 6)
        d = max(0, frame_w - 2 - len(clean))
        return FormattedText([(th["border"], BL + H * (d // 2)), (th["text"], clean), (th["border"], H * (d - d // 2) + BR)])

    def _hdr_left():
        th = get_theme()
        brk = th["focus"] if _focused_win() == train_win else th["border"]
        return FormattedText([(th["border"], V + " "), (th["text"], "Train: "), (brk, "[")])

    def _hdr_right():
        th = get_theme()
        brk = th["focus"] if _focused_win() == train_win else th["border"]
        rem_w = max(20, frame_w - 17)
        inner_rem = rem_w - 2
        _res, ctx = _compute_live()
        if state["train_data"] and ctx is not None:
            rs = _route_stops()
            tname = str(state["train_data"].get("train_name") or "").upper()
            orig, dest = rs[0].get("station_code", "?"), rs[-1].get("station_code", "?")
            tot_km = rs[-1].get("distance_km", 0)
            d_from = rs[state["from_idx"]].get("distance_km", 0)
            d_to = _to_stops()[state["to_rel_idx"]].get("distance_km", 0)
            leg_km = max(0, d_to - d_from)

            left = [
                (brk, "] "),
                (th["accent"], f"{trunc(tname, 26)} "),
                (th["text"], f"({state['category']}) {orig}->{dest} ({tot_km}km)"),
            ]
            right = [
                (th["dim"], "[ "), (th["accent"], ctx["jd"]),
                (th["dim"], " ] [ "),
                (th["accent_alt"], f"ROUTE: {ctx['frm']}->{ctx['to']} {BULLET} {leg_km} km"),
                (th["dim"], " ]"),
            ]
        else:
            is_err = "not found" in state["err_msg"].lower() or "invalid" in state["err_msg"].lower()
            left = [(brk, "] "), (th["err"] if is_err else th["dim"], state["err_msg"])]
            right = [(th["dim"], "[Enter] Load Train")]

        gap = max(1, inner_rem - line_len(left) - line_len(right))
        return FormattedText(fit(left + [("", " " * gap)] + right, inner_rem) + [(th["border"], " " + V)])

    def _render_grid():
        th = get_theme()
        res, ctx = _compute_live()
        if res is None or ctx is None:
            rows = [
                [],
                [(th["accent"], "  Enter a 5-digit Indian Railways train number in the top bar and press [Enter].")],
                [],
                [(th["dim"], "  Examples: 19210 (Bhavnagar Exp), 18520 (LTT-VSKP Exp), 12775 (Cocanada SF Exp)")],
                [(th["dim"], "  Shortcuts: [Ctrl+K] Command Palette  |  [Ctrl+T] Switch Theme  |  [F1-F6] Modules")],
            ]
            while len(rows) < 24:
                rows.append([])
            framed = [[(th["border"], V + " ")] + fit(r, inner_frame_w) + [(th["border"], " " + V)] for r in rows]
            return lines_to_ft(framed)

        if side_by_side:
            left_outer = max(77, min(85, int(inner_frame_w * 0.62)))
            right_outer = inner_frame_w - left_outer - 1
        else:
            left_outer = right_outer = inner_frame_w

        left_inner = left_outer - 2
        w_from = (left_inner - 1) // 2
        w_to = left_inner - 1 - w_from
        w_cls = max(22, int(left_inner * 0.31))
        w_qta = max(20, int(left_inner * 0.29))
        w_pax = left_inner - 2 - w_cls - w_qta
        w_date = 24 if left_inner >= 77 else 22
        w_pmode = 21 if left_inner < 77 else 22
        w_ptype = left_inner - 2 - w_date - w_pmode

        in_grid_now = _focused_win() == grid_win
        rs = _route_stops()
        av = _classes()

        from_box = _build_station_grid(rs[:-1], state["from_idx"], w_from, 7, "FROM STATION", in_grid_now and state["focus"] == 0, th["accent"])
        to_box = _build_station_grid(_to_stops(), state["to_rel_idx"], w_to, 7, "TO STATION", in_grid_now and state["focus"] == 1, th["accent_alt"])
        row1 = hstack([from_box, to_box], gap=1)

        cls_box = _build_class_box(av, state["cls_idx"], w_cls, 5, in_grid_now and state["focus"] == 2)
        qta_box = _build_quota_box(quotas, state["quota_idx"], w_qta, 5, in_grid_now and state["focus"] == 3)
        pax_box = _build_passengers_box(
            state["adults"], state["children"], ctx["has_pl"], state["peak_override"],
            ctx["jd"], state["pax_row"], w_pax, 5, in_grid_now and state["focus"] == 4,
        )
        row2 = hstack([cls_box, qta_box, pax_box], gap=1)

        is_ac = CLASS_ALIASES.get(ctx["cls"], ctx["cls"]) in AC_CLASSES
        date_box = _build_date_box(state["year"], state["month"], state["day"], w_date, 10, in_grid_now and state["focus"] == 5)
        pmode_box = _build_pmode_box(state["pmode"], is_ac, fc.surcharges, w_pmode, 10, in_grid_now and state["focus"] == 6)
        ptype_box = _build_ptype_box(ctx["shown_pmts"], state["pmt_idx"], ctx["gateway"], ctx["avail_gws"], w_ptype, 10, in_grid_now and state["focus"] == 7)
        row3 = hstack([date_box, pmode_box, ptype_box], gap=1)

        config_box = box_lines("CONFIGURATION GRID", row1 + row2 + row3, left_outer, 24, focused=False)
        fare_box = _build_fare_statement_box(res, ctx, right_outer, 24 if side_by_side else 21)
        main_rows = hstack([config_box, fare_box], gap=1) if side_by_side else (config_box + fare_box)

        framed = [[(th["border"], V + " ")] + fit(r, inner_frame_w) + [(th["border"], " " + V)] for r in main_rows]
        return lines_to_ft(framed)

    grid_win = Window(FormattedTextControl(_render_grid, focusable=True, show_cursor=False), dont_extend_height=True)

    root = HSplit([
        Window(FormattedTextControl(_top_nav, show_cursor=False), width=frame_w, height=1, dont_extend_width=True, dont_extend_height=True),
        Window(FormattedTextControl(_outer_top, show_cursor=False), width=frame_w, height=1, dont_extend_width=True, dont_extend_height=True),
        VSplit([
            Window(FormattedTextControl(_hdr_left, show_cursor=False), width=10, height=1, dont_extend_width=True, dont_extend_height=True),
            train_win,
            Window(FormattedTextControl(_hdr_right, show_cursor=False), width=max(20, frame_w - 17), height=1, dont_extend_width=True, dont_extend_height=True),
        ]),
        grid_win,
        Window(FormattedTextControl(_outer_bottom, show_cursor=False), width=frame_w, height=1, dont_extend_width=True, dont_extend_height=True),
    ])

    @Condition
    def in_grid():
        return _focused_win() == grid_win and state["train_data"] is not None

    def _move_from(delta):
        rs = _route_stops()
        prev_to = _to_stops()[state["to_rel_idx"]]["station_code"]
        state["from_idx"] = max(0, min(len(rs) - 2, state["from_idx"] + delta))
        new_ts = _to_stops()
        match = next((i for i, s in enumerate(new_ts) if s["station_code"] == prev_to), None)
        state["to_rel_idx"] = match if match is not None else min(state["to_rel_idx"], len(new_ts) - 1)

    def _move_to(delta):
        state["to_rel_idx"] = max(0, min(len(_to_stops()) - 1, state["to_rel_idx"] + delta))

    def _shift_date(days):
        nd = _dt.fromordinal(max(1, _dt(state["year"], state["month"], state["day"]).toordinal() + days))
        state["year"], state["month"], state["day"] = nd.year, nd.month, nd.day

    def _shift_month(delta):
        m, y = state["month"] + delta, state["year"]
        while m < 1:
            m += 12
            y -= 1
        while m > 12:
            m -= 12
            y += 1
        state["year"], state["month"], state["day"] = y, m, min(state["day"], calendar.monthrange(y, m)[1])

    def _adjust_pax(delta):
        if state["pax_row"] == 0:
            state["adults"] = max(1, min(99, state["adults"] + delta))
        elif state["pax_row"] == 1:
            state["children"] = max(0, min(99, state["children"] + delta))
        else:
            order = [None, True, False]
            state["peak_override"] = order[(order.index(state["peak_override"]) + delta) % 3]

    kb = KeyBindings()

    @kb.add("tab")
    def _(e):
        if e.app.layout.current_window == train_win:
            if state["train_data"] is not None:
                e.app.layout.focus(grid_win)
            return
        state["focus"] = (state["focus"] + 1) % 8
        e.app.invalidate()

    @kb.add("s-tab")
    def _(e):
        if e.app.layout.current_window == train_win:
            if state["train_data"] is not None:
                e.app.layout.focus(grid_win)
            return
        state["focus"] = (state["focus"] - 1) % 8
        e.app.invalidate()

    @kb.add("t", filter=in_grid)
    @kb.add("T", filter=in_grid)
    def _(e):
        if state["focus"] == 5:
            n = _dt.now()
            state["year"], state["month"], state["day"] = n.year, n.month, n.day
            e.app.invalidate()
        else:
            e.app.layout.focus(train_win)

    @kb.add("left", filter=in_grid)
    def _(e):
        f = state["focus"]
        if f == 0:
            _move_from(-1)
        elif f == 1:
            _move_to(-1)
        elif f == 4:
            _adjust_pax(-1)
        elif f == 5:
            _shift_date(-1)
        elif f == 7:
            shown = _shown_pmts()
            if state["pmt_idx"] >= 5:
                state["pmt_idx"] -= 5
            elif state["pmt_idx"] + 5 < len(shown):
                state["pmt_idx"] += 5
        e.app.invalidate()

    @kb.add("right", filter=in_grid)
    def _(e):
        f = state["focus"]
        if f == 0:
            _move_from(1)
        elif f == 1:
            _move_to(1)
        elif f == 4:
            _adjust_pax(1)
        elif f == 5:
            _shift_date(1)
        elif f == 7:
            shown = _shown_pmts()
            if state["pmt_idx"] < 5 and state["pmt_idx"] + 5 < len(shown):
                state["pmt_idx"] += 5
            elif state["pmt_idx"] >= 5:
                state["pmt_idx"] -= 5
        e.app.invalidate()

    @kb.add("up", filter=in_grid)
    def _(e):
        f = state["focus"]
        if f == 0:
            _move_from(-4)
        elif f == 1:
            _move_to(-4)
        elif f == 2:
            state["cls_idx"] = (state["cls_idx"] - 1) % len(_classes())
        elif f == 3:
            state["quota_idx"] = (state["quota_idx"] - 1) % len(quotas)
        elif f == 4:
            rows_n = 3 if fc.has_peak_lean(state["tnum"], _classes()[state["cls_idx"]]) else 2
            state["pax_row"] = (state["pax_row"] - 1) % rows_n
        elif f == 5:
            _shift_date(-7)
        elif f == 6:
            state["pmode"] = 2 if state["pmode"] == 1 else 1
        elif f == 7:
            shown = _shown_pmts()
            col, row = divmod(state["pmt_idx"], 5)
            col_len = min(5, len(shown) - col * 5)
            state["pmt_idx"] = col * 5 + (row - 1) % col_len
        e.app.invalidate()

    @kb.add("down", filter=in_grid)
    def _(e):
        f = state["focus"]
        if f == 0:
            _move_from(4)
        elif f == 1:
            _move_to(4)
        elif f == 2:
            state["cls_idx"] = (state["cls_idx"] + 1) % len(_classes())
        elif f == 3:
            state["quota_idx"] = (state["quota_idx"] + 1) % len(quotas)
        elif f == 4:
            rows_n = 3 if fc.has_peak_lean(state["tnum"], _classes()[state["cls_idx"]]) else 2
            state["pax_row"] = (state["pax_row"] + 1) % rows_n
        elif f == 5:
            _shift_date(7)
        elif f == 6:
            state["pmode"] = 2 if state["pmode"] == 1 else 1
        elif f == 7:
            shown = _shown_pmts()
            col, row = divmod(state["pmt_idx"], 5)
            col_len = min(5, len(shown) - col * 5)
            state["pmt_idx"] = col * 5 + (row + 1) % col_len
        e.app.invalidate()

    @kb.add("[", filter=in_grid)
    @kb.add("pageup", filter=in_grid)
    @kb.add("c-left", filter=in_grid)
    def _(e):
        f = state["focus"]
        if f == 0:
            _move_from(-8)
        elif f == 1:
            _move_to(-8)
        elif f == 5:
            _shift_month(-1)
        e.app.invalidate()

    @kb.add("]", filter=in_grid)
    @kb.add("pagedown", filter=in_grid)
    @kb.add("c-right", filter=in_grid)
    def _(e):
        f = state["focus"]
        if f == 0:
            _move_from(8)
        elif f == 1:
            _move_to(8)
        elif f == 5:
            _shift_month(1)
        e.app.invalidate()

    @kb.add("+", filter=in_grid)
    @kb.add("=", filter=in_grid)
    def _(e):
        if state["focus"] == 4:
            _adjust_pax(1)
            e.app.invalidate()

    @kb.add("-", filter=in_grid)
    def _(e):
        if state["focus"] == 4:
            _adjust_pax(-1)
            e.app.invalidate()

    @kb.add("g", filter=in_grid)
    @kb.add("G", filter=in_grid)
    def _(e):
        state["gw_idx"] += 1
        e.app.invalidate()

    @kb.add("l", filter=in_grid)
    @kb.add("L", filter=in_grid)
    def _(e):
        state["nav_action"] = {"module": "status", "train": state["tnum"]}
        set_pending("status", {"train": state["tnum"]})
        e.app.exit()

    @kb.add("c", filter=in_grid)
    @kb.add("C", filter=in_grid)
    def _(e):
        _res, ctx = _compute_live()
        if ctx:
            payload = {
                "module": "refund",
                "train": state["tnum"],
                "from": ctx["frm"],
                "to": ctx["to"],
                "class": ctx["cls"],
                "quota": ctx["quota"],
                "date": ctx["jd"],
                "pax": ctx["adults"],
                "pmode": ctx["pmode"],
            }
            state["nav_action"] = payload
            set_pending("refund", payload)
            e.app.exit()

    @kb.add("c-t")
    def _(e):
        cycle_theme()
        e.app.invalidate()

    @kb.add("c-k")
    def _(e):
        state["nav_action"] = {"module": "__palette__"}
        e.app.exit()

    for _fk, _mod, _flbl, _mname in NAV_MODULES:
        @kb.add(_fk)
        def _(e, target=_mod):
            if target == "fare":
                return
            state["nav_action"] = {"module": target}
            e.app.exit()

    @kb.add("enter", filter=in_grid)
    def _(e):
        res, ctx = _compute_live()
        if res is not None and ctx is not None:
            record_recent_route(ctx["frm"], ctx["to"], ctx["jd"], ctx["cls"])
            state["confirmed"] = (res, ctx)
        e.app.exit()

    @kb.add("escape")
    @kb.add("c-c")
    def _(e):
        e.app.exit()

    @kb.add("q", filter=in_grid)
    @kb.add("Q", filter=in_grid)
    def _(e):
        e.app.exit()

    style = Style.from_dict({"train-input": "bold fg:ansibrightcyan"})
    app = Application(
        layout=Layout(root, focused_element=grid_win if loaded_initial else train_win),
        key_bindings=kb,
        style=style,
        full_screen=True,
        output=output,
    )
    app_ref[0] = app

    try:
        app.run()
    except (KeyboardInterrupt, EOFError):
        return None

    nav = state["nav_action"]
    if nav and nav.get("module") == "__palette__":
        act = open_command_palette(output=output)
        if act:
            return act
        return interactive_fare(state["tnum"] or None)
    if nav:
        return nav

    if state["confirmed"]:
        result, ctx = state["confirmed"]
        if "error" in result:
            print("\n  Error: {}".format(result["error"]))
        else:
            print_fare_result(
                result,
                ctx["pmt_method"],
                ctx["gateway"],
                ctx["pmode"],
                ctx["adults"],
                ctx["children"],
            )
    return None