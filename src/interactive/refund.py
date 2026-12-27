import calendar
from datetime import datetime as _dt

from prompt_toolkit import Application
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout.containers import Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.layout.layout import Layout

from src.constants import AC_CLASSES, CLASS_ALIASES, CLASS_LABELS, QUOTA_OPTIONS
from src.display.refund import print_refund_result
from src.services.fare import FareCalculator, _is_peak_season, get_fare_calculator
from src.services.refund import CancellationCalculator
from src.services.ui import (
    GW_LABELS,
    MODE_GATEWAYS,
    PMT_CHARGE_KEY,
    PMT_OPTIONS,
    _make_output,
    tool_header,
)

RS = "\u20b9"
EM = "\u2014"
DEST = "\u25c6"
BULLET = "\u2022"
PTR = "\u25b8"
H = "\u2500"
V = "\u2502"
TL = "\u256d"
TR = "\u256e"
BL = "\u2570"
BR = "\u256f"
CROSS = "\u253c"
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
_STATUS_OPTIONS = [("confirmed", "CONF"), ("rac", "RAC"), ("waitlisted", "WL")]
_HOUR_PRESETS = [None, 96.0, 72.0, 48.0, 36.0, 24.0, 16.0, 12.0, 8.0, 4.0, 2.0, 0.0]


def _fmt_rs(val):
    v = float(val or 0)
    if v % 1 == 0:
        return RS + "{:,.0f}".format(v)
    return RS + "{:,.2f}".format(v)


def _fmt_hrs_short(hrs):
    if hrs is None:
        return "FULL"
    h_val = float(hrs)
    return f"{int(h_val)}h" if h_val % 1 == 0 else f"{h_val:.1f}h"


def _trunc(s, n):
    s = str(s)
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


def _box(title, body_rows, width, height, focused=False, border_style="fg:ansicyan", bottom_text=None):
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

    if bottom_text:
        b_clean = _trunc(bottom_text, max(1, iw - 4))
        b_lbl = f" {b_clean} "
        dashes = max(0, iw - len(b_lbl))
        ld = dashes // 2
        rd = dashes - ld
        bottom = [(b_sty, BL + H * ld), ("fg:ansiwhite", b_lbl), (b_sty, H * rd + BR)]
    else:
        bottom = [(b_sty, BL + H * iw + BR)]
    rows.append(bottom)
    return rows


def _hstack(boxes, gap=1):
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


def _build_station_grid(stops, sel_idx, width, height, title, focused, sel_style):
    iw = width - 2
    per_page = 8
    total_pages = max(1, (len(stops) + per_page - 1) // per_page)
    page = sel_idx // per_page
    start = page * per_page

    cols = 4
    base_cw, rem = divmod(iw - (cols - 1), cols)
    col_ws = [base_cw + (1 if c < rem else 0) for c in range(cols)]

    div_sty = "fg:ansicyan" if not focused else "fg:ansiyellow"
    rows = []
    for grid_r in range(2):
        code_line = []
        km_line = []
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
                sty = sel_style if is_sel else "fg:ansiwhite"
                prefix = f"{PTR} " if is_sel else "  "
                code_line.append((sty, _trunc(prefix + code, cw).ljust(cw)))
                km_line.append((sty, _trunc("  " + km, cw).ljust(cw)))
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
    return _box(full_title, rows, width, height, focused=focused)


def _build_class_box(classes, sel_idx, width, height, focused):
    iw = width - 2
    visible = height - 2
    scroll = max(0, min(sel_idx - visible + 1, max(0, len(classes) - visible)))
    rows = []
    for i in range(scroll, min(len(classes), scroll + visible)):
        code = classes[i]
        label = CLASS_LABELS.get(code, "")
        is_sel = i == sel_idx
        sty = "bold fg:ansiyellow" if is_sel else "fg:ansiwhite"
        prefix = f" {PTR} " if is_sel else "   "
        rows.append([(sty, _trunc(f"{prefix}{code:<3s} {label}", iw))])
    return _box("SELECT CLASS", rows, width, height, focused=focused)


def _build_quota_box(quotas, sel_idx, width, height, focused):
    iw = width - 2
    visible = height - 2
    scroll = max(0, min(sel_idx - visible + 1, max(0, len(quotas) - visible)))
    rows = []
    for i in range(scroll, min(len(quotas), scroll + visible)):
        code, _desc = quotas[i]
        is_sel = i == sel_idx
        sty = "bold fg:ansiyellow" if is_sel else "fg:ansiwhite"
        prefix = f" {PTR} " if is_sel else "   "
        line = f"{prefix}GN  General" if code == "GN" else f"{prefix}{code.replace('_', ' ')}"
        rows.append([(sty, _trunc(line, iw))])
    return _box("SELECT QUOTA", rows, width, height, focused=focused)


def _build_cancel_pax_box(
    status_idx, hrs, pax, has_pl, peak_override, journey_date, cursor_row, width, height, focused
):
    iw = width - 2
    rows = []

    def _row(idx, label, val_str, val_style="bold fg:ansiyellow"):
        active = focused and cursor_row == idx
        p = f" {PTR} " if active else "   "
        box_txt = f"[{val_str:^6s}]"
        lbl_w = max(4, iw - len(p) - len(box_txt) - 1)
        return [
            ("bold fg:ansiyellow" if active else "", p),
            ("bold fg:ansiwhite" if active else "fg:ansiwhite", _trunc(label, lbl_w).ljust(lbl_w)),
            ("", " "),
            (val_style, box_txt),
        ]

    status_lbl = _STATUS_OPTIONS[status_idx][1]
    st_sty = "bold fg:ansigreen" if status_idx == 0 else "bold fg:ansiyellow"
    rows.append(_row(0, "Status:", status_lbl, val_style=st_sty))

    hrs_lbl = _fmt_hrs_short(hrs)
    hrs_sty = "bold fg:ansigreen" if hrs is None else ("bold fg:ansired" if hrs < 8 else "bold fg:ansiyellow")
    rows.append(_row(1, "Before dep:", hrs_lbl, val_style=hrs_sty))

    rows.append(_row(2, "Passengers:", str(pax), val_style="bold fg:ansibrightcyan"))

    if has_pl:
        if peak_override is True:
            s_val, s_sty = "PEAK", "bold fg:ansiyellow"
        elif peak_override is False:
            s_val, s_sty = "LEAN", "bold fg:ansibrightcyan"
        else:
            auto = _is_peak_season(journey_date)
            s_val = "PEAK" if auto is not False else "LEAN"
            s_sty = "fg:ansiyellow" if auto is not False else "fg:ansibrightcyan"
        rows.append(_row(3, "Season:", s_val, val_style=s_sty))
    else:
        rows.append([("fg:ansibrightblack", _trunc("   [<-/->] Adjust | [F] Full", iw))])

    return _box("CANCEL & PAX", rows, width, height, focused=focused)


def _build_date_box(year, month, day, width, height, focused):
    iw = width - 2
    month_abbr = calendar.month_abbr[month]
    header = f"{L_ARR} {month_abbr} {year} {R_ARR}"
    h_pad = max(0, (iw - len(header)) // 2)
    cal_pad = max(0, (iw - 20) // 2)

    rows = [
        [("", " " * h_pad), ("bold fg:ansiwhite", header)],
        [("", " " * cal_pad), ("bold fg:ansicyan", "Mo Tu We Th Fr Sa Su")],
    ]

    weeks = calendar.monthcalendar(year, month)
    for wk in weeks:
        line = [("", " " * cal_pad)]
        for col_i, d in enumerate(wk):
            if col_i > 0:
                line.append(("", " "))
            if d == 0:
                line.append(("", "  "))
            elif d == day:
                line.append(("bold bg:ansiyellow fg:ansiblack", f"{d:>2d}"))
            elif col_i == 6:
                line.append(("fg:ansibrightblack", f"{d:>2d}"))
            else:
                line.append(("fg:ansiwhite", f"{d:>2d}"))
        rows.append(line)

    while len(rows) < height - 2:
        rows.append([])
    return _box("SELECT DATE", rows, width, height, focused=focused)


def _build_pmode_box(payment_mode, is_ac, surcharges, width, height, focused):
    iw = width - 2
    cf = surcharges.get("convenience_fee", {}).get("e_ticket", {})
    key = "ac" if is_ac else "non_ac"
    reg_fee = cf.get("regular", {}).get(key, 30 if is_ac else 15)
    upi_fee = cf.get("upi_bhim", {}).get(key, 20 if is_ac else 10)
    reg_gst = round(reg_fee * 0.18, 2)
    upi_gst = round(upi_fee * 0.18, 2)

    m1_sel = payment_mode == 1
    m2_sel = payment_mode == 2
    s1 = "bold fg:ansiyellow" if m1_sel else "fg:ansiwhite"
    s2 = "bold fg:ansiyellow" if m2_sel else "fg:ansiwhite"

    rows = [
        [(s1, _trunc(f"{PTR if m1_sel else ' '} Cards/NB/Wallets", iw))],
        [("fg:ansiyellow" if m1_sel else "fg:ansibrightblack", _trunc(f"  (Rs.{reg_fee}+{reg_gst:.2f})", iw))],
        [],
        [(s2, _trunc(f"{PTR if m2_sel else ' '} BHIM/UPI", iw))],
        [("fg:ansiyellow" if m2_sel else "fg:ansibrightblack", _trunc(f"  (Rs.{upi_fee}+{upi_gst:.2f})", iw))],
    ]
    return _box("PAYMENT MODE", rows, width, height, focused=focused)


def _build_ptype_box(shown_pmts, sel_idx, gateway, avail_gws, width, height, focused):
    iw = width - 2
    left_w = min(13, iw // 2)
    right_w = iw - left_w

    rows = []
    for r in range(5):
        line = []
        if r < len(shown_pmts):
            code, label = shown_pmts[r]
            short = _SHORT_PMT.get(code, label)
            is_sel = r == sel_idx
            sty = "bold fg:ansibrightcyan" if is_sel else "fg:ansiwhite"
            pref = f"{PTR}" if is_sel else " "
            line.append((sty, _trunc(f"{pref} {short}", left_w).ljust(left_w)))
        else:
            line.append(("", " " * left_w))

        idx_r = 5 + r
        if idx_r < len(shown_pmts):
            code, label = shown_pmts[idx_r]
            short = _SHORT_PMT.get(code, label)
            is_sel = idx_r == sel_idx
            sty = "bold fg:ansibrightcyan" if is_sel else "fg:ansiwhite"
            pref = f"{PTR}" if is_sel else " "
            line.append((sty, _trunc(f"{pref} {short}", right_w).ljust(right_w)))
        else:
            line.append(("", " " * right_w))
        rows.append(line)

    rows.append([("fg:ansicyan", H * iw)])
    gw_lbl = GW_LABELS.get(gateway, gateway)
    if len(avail_gws) > 1:
        rows.append([("bold fg:ansiyellow", _trunc(f" GW: {L_ARR} {gw_lbl} {R_ARR}", iw))])
        rows.append([("fg:ansibrightblack", _trunc(" [G] Cycle gateway", iw))])
    else:
        rows.append([("fg:ansibrightcyan", _trunc(f" GW: {gw_lbl}", iw))])
        rows.append([])

    return _box("PAYMENT TYPE", rows, width, height, focused=focused)


def _build_refund_statement_box(calc, ctx, width, height):
    iw = width - 2
    div_sty = "fg:ansicyan"

    q_short = _QUOTA_SHORT.get(ctx["quota"], ctx["quota"])
    st_short = _STATUS_OPTIONS[ctx["status_idx"]][1]
    hrs_short = _fmt_hrs_short(ctx["hrs"])

    summary = [
        ("bold fg:ansibrightcyan", f" {ctx['cls']}"),
        ("fg:ansibrightblack", f" {BULLET} "),
        ("bold fg:ansiyellow", q_short),
        ("fg:ansibrightblack", f" {BULLET} "),
        ("fg:ansiwhite", f"{ctx['pax']} Pax"),
        ("fg:ansibrightblack", f" {BULLET} "),
        ("bold fg:ansigreen" if ctx["status"] == "confirmed" else "bold fg:ansiyellow", st_short),
        ("fg:ansibrightblack", f" {BULLET} "),
        ("bold fg:ansibrightcyan", hrs_short),
    ]

    fare = calc["fare"]
    if "error" in fare:
        err_msg = str(fare["error"])
        rows = [
            summary,
            [(div_sty, H * iw)],
            [],
            [("bold fg:ansired", "  Cannot calculate refund:")],
        ]
        words = err_msg.split()
        cur = "  "
        for w in words:
            if len(cur) + len(w) + 1 > iw - 1:
                rows.append([("fg:ansired", cur)])
                cur = "  " + w
            else:
                cur += (" " if cur.strip() else "") + w
        if cur.strip():
            rows.append([("fg:ansired", cur)])
        return _box("REFUND STATEMENT", rows, width, height, focused=False)

    w_per = 10 if iw >= 42 else 9
    w_tot = 11 if iw >= 42 else 10
    w_comp = max(12, iw - 2 - w_per - w_tot)

    def _tbl_row(c1, c2, c3, s1="fg:ansiwhite", s2="fg:ansiwhite", s3="fg:ansiwhite"):
        return [
            (s1, " " + _trunc(c1, w_comp - 1).ljust(w_comp - 1)),
            (div_sty, V),
            (s2, _trunc(c2, w_per - 1).rjust(w_per - 1) + " "),
            (div_sty, V),
            (s3, _trunc(c3, w_tot - 1).rjust(w_tot - 1) + " "),
        ]

    def _tbl_rule():
        return [(div_sty, H * w_comp + CROSS + H * w_per + CROSS + H * w_tot)]

    pax_n = ctx["pax"]
    bf = float(fare.get("base_fare", 0) or 0)
    tc = float(fare.get("tatkal_charge", 0) or 0)
    sf = float(fare.get("superfast_surcharge", 0) or 0)
    rf = float(fare.get("reservation_fee", 0) or 0)
    gf = float(fare.get("gst_on_fare", 0) or 0)
    rnd = float(fare.get("rounding_adjustment", 0) or 0)
    cf = float(fare.get("convenience_fee", 0) or 0) + float(fare.get("convenience_fee_gst", 0) or 0)
    pg = float(fare.get("payment_gateway_charge", 0) or 0) + float(fare.get("payment_gateway_gst", 0) or 0)
    non_ref = round(cf + pg, 2)

    extras_per = tc + sf + rf
    extras_tot = extras_per * pax_n
    gst_tot = gf * pax_n + rnd

    cancel = calc["cancel"]
    forfeited = calc["forfeited"]
    cancel_per = float(cancel.get("charge", 0) or 0) if cancel else 0.0
    cancel_gst_per = float(cancel.get("gst", 0) or 0) if cancel else 0.0
    forf_per = sum(float(v or 0) for v in forfeited.values())

    cancel_tot = round(cancel_per * pax_n, 2)
    cancel_gst_tot = round(cancel_gst_per * pax_n, 2)
    forf_tot = round(forf_per * pax_n, 2)
    tot_ded = round(cancel_tot + cancel_gst_tot + non_ref + forf_tot, 2)
    ded_per = round(tot_ded / pax_n, 2)

    total_paid = calc["total_paid"]
    total_paid_per = calc["total_paid_per_pax"]
    net_ref = calc["net_refund_total"]
    net_ref_per = calc["net_refund_per_pax"]
    ref_pct = (net_ref / total_paid * 100.0) if total_paid else 0.0

    ref_sty = "bold fg:ansigreen" if net_ref > 0 else "bold fg:ansired"
    bar_w = max(8, min(14, iw - 24))
    filled = round(bar_w * max(0.0, min(100.0, ref_pct)) / 100.0)
    note = str(cancel.get("note", "Full ticket refund") if cancel else "Full ticket refund")

    rows = [
        summary,
        [(div_sty, H * iw)],
        _tbl_row("Component", "Per pax", "Total", "bold fg:ansiwhite", "bold fg:ansiwhite", "bold fg:ansiwhite"),
        _tbl_rule(),
        _tbl_row("Base fare", _fmt_rs(bf), _fmt_rs(bf * pax_n)),
        _tbl_row("Tatkal/SF/Res", _fmt_rs(extras_per) if extras_per else EM, _fmt_rs(extras_tot) if extras_tot else EM),
        _tbl_row("GST + Rounding", _fmt_rs(gf) if gf else EM, _fmt_rs(gst_tot) if gst_tot else EM),
        _tbl_row("Conv + PG (NR)", EM, _fmt_rs(non_ref) if non_ref else EM, "fg:ansibrightblack", "fg:ansibrightblack", "fg:ansiwhite"),
        _tbl_rule(),
        _tbl_row("TOTAL PAID", _fmt_rs(total_paid_per), _fmt_rs(total_paid), "bold fg:ansiwhite", "bold fg:ansiwhite", "bold fg:ansiwhite"),
        [(div_sty, H * iw)],
        [("bold fg:ansiyellow", f" DEDUCTIONS ({hrs_short})")],
        _tbl_row(
            "Cancel charge",
            "-" + _fmt_rs(cancel_per) if cancel_per else EM,
            "-" + _fmt_rs(cancel_tot) if cancel_tot else EM,
            "fg:ansired", "fg:ansired", "fg:ansired",
        ),
        _tbl_row(
            "Cancel GST (5%)",
            "-" + _fmt_rs(cancel_gst_per) if cancel_gst_per else EM,
            "-" + _fmt_rs(cancel_gst_tot) if cancel_gst_tot else EM,
            "fg:ansired", "fg:ansired", "fg:ansired",
        ),
        _tbl_row(
            "Non-ref fees(NR)",
            EM,
            "-" + _fmt_rs(non_ref) if non_ref else EM,
            "fg:ansired", "fg:ansibrightblack", "fg:ansired",
        ),
        _tbl_row(
            "Forfeited Tatkal",
            "-" + _fmt_rs(forf_per) if forf_per else EM,
            "-" + _fmt_rs(forf_tot) if forf_tot else EM,
            "fg:ansired", "fg:ansired", "fg:ansired",
        ),
        _tbl_rule(),
        _tbl_row("TOTAL DEDUCTED", "-" + _fmt_rs(ded_per), "-" + _fmt_rs(tot_ded), "bold fg:ansired", "bold fg:ansired", "bold fg:ansired"),
        _tbl_rule(),
        _tbl_row("NET REFUND", _fmt_rs(net_ref_per), _fmt_rs(net_ref), ref_sty, "bold fg:ansiyellow", ref_sty),
        [(div_sty, H * iw)],
        [
            ("fg:ansibrightblack", " ["),
            (ref_sty, "\u2588" * filled),
            ("fg:ansibrightblack", "." * (bar_w - filled) + "] "),
            (ref_sty, f"{ref_pct:.1f}% Refund"),
        ],
        [("fg:ansibrightblack", _trunc(f" {note}", iw))],
    ]
    return _box("REFUND STATEMENT", rows, width, height, focused=False)


def _run_refund_dashboard(fc, cc, tnum, train_data, category):
    route_stops = train_data.get("route", [])
    available = train_data.get("classes", [])
    train_name = train_data.get("train_name", "")

    now = _dt.now()
    quotas = list(QUOTA_OPTIONS)
    default_cls_idx = available.index("3A") if "3A" in available else 0

    state = {
        "focus": 0,  # 0:FROM, 1:TO, 2:CLASS, 3:QUOTA, 4:CANCEL&PAX, 5:DATE, 6:PMODE, 7:PTYPE
        "from_idx": 0,
        "to_rel_idx": max(0, len(route_stops) - 2),
        "cls_idx": default_cls_idx,
        "quota_idx": 0,
        "status_idx": 0,  # 0:confirmed, 1:rac, 2:waitlisted
        "hrs": 48.0,      # None = full refund
        "pax": 1,
        "cancel_row": 0,  # 0:status, 1:hrs, 2:pax, 3:season
        "peak_override": None,
        "year": now.year,
        "month": now.month,
        "day": now.day,
        "pmode": 1,
        "pmt_idx": 0,
        "gw_idx": 0,
    }

    def _to_stops():
        return route_stops[state["from_idx"] + 1:]

    def _shown_pmts():
        if state["pmode"] == 2:
            return [p for p in PMT_OPTIONS if p[0] != "irctc_ewallet"]
        return list(PMT_OPTIONS)

    def _avail_gws(pmt_method):
        if pmt_method == "irctc_ewallet":
            return ["irctc_ewallet"]
        charge_key = PMT_CHARGE_KEY.get(pmt_method, "upi")
        gws_data = fc.surcharges.get("payment_gateway_charges", {}).get("_gateways", {})
        avail = [g for g in MODE_GATEWAYS[state["pmode"]] if charge_key in gws_data.get(g, {})]
        return avail or ["irctc_ipay"]

    def _sync_state():
        state["from_idx"] = max(0, min(state["from_idx"], len(route_stops) - 2))
        ts = _to_stops()
        state["to_rel_idx"] = max(0, min(state["to_rel_idx"], len(ts) - 1))

        shown = _shown_pmts()
        state["pmt_idx"] = max(0, min(state["pmt_idx"], len(shown) - 1))
        pmt_method = shown[state["pmt_idx"]][0]
        gws = _avail_gws(pmt_method)
        state["gw_idx"] = state["gw_idx"] % len(gws)

        cls = available[state["cls_idx"]]
        has_pl = fc.has_peak_lean(tnum, cls)
        max_row = 3 if has_pl else 2
        state["cancel_row"] = min(state["cancel_row"], max_row)

        dpm = calendar.monthrange(state["year"], state["month"])[1]
        state["day"] = max(1, min(state["day"], dpm))

    def _compute_live():
        _sync_state()
        frm = route_stops[state["from_idx"]]["station_code"]
        to = _to_stops()[state["to_rel_idx"]]["station_code"]
        cls = available[state["cls_idx"]]
        quota = quotas[state["quota_idx"]][0]
        status = _STATUS_OPTIONS[state["status_idx"]][0]
        hrs = state["hrs"]
        pax_n = state["pax"]

        shown = _shown_pmts()
        pmt_method = shown[state["pmt_idx"]][0]
        gws = _avail_gws(pmt_method)
        gateway = gws[state["gw_idx"]]
        jd = f"{state['year']:04d}-{state['month']:02d}-{state['day']:02d}"
        has_pl = fc.has_peak_lean(tnum, cls)
        peak_val = state["peak_override"] if has_pl else None

        fare = fc.calculate_fare(
            tnum, frm, to, cls, quota, pmt_method, gateway,
            peak_season=peak_val, journey_date=jd, payment_mode=state["pmode"],
            num_adults=pax_n,
        )

        ctx = {
            "frm": frm, "to": to, "cls": cls, "quota": quota,
            "status": status, "status_idx": state["status_idx"], "hrs": hrs, "pax": pax_n,
            "pmt_method": pmt_method, "gateway": gateway, "avail_gws": gws,
            "pmode": state["pmode"], "jd": jd, "has_pl": has_pl, "shown_pmts": shown,
        }

        if "error" in fare:
            return {"fare": fare, "cancel": None, "forfeited": {}}, ctx

        base_fare = float(fare.get("base_fare", 0) or 0)
        cancel = cc.calc_cancellation(
            base_fare, cls, hrs, quota=quota, status=status,
            train_category=fare.get("category", ""), train_name=fare.get("train_name", ""),
            service_profile=fare.get("service_profile") or "",
        ) if hrs is not None else None

        forfeited = {}
        if quota == "TATKAL" and status == "confirmed":
            forfeited["Tatkal Charge"] = fare.get("tatkal_charge", 0)
        elif quota in ("PREMIUM_TATKAL", "PT"):
            forfeited["Premium Tatkal Charge"] = fare.get("tatkal_charge", 0)

        total_paid = round(float(fare["total"]), 2)
        total_paid_per_pax = round(total_paid / pax_n, 2)
        non_refundable = (
            float(fare.get("convenience_fee", 0) or 0)
            + float(fare.get("convenience_fee_gst", 0) or 0)
            + float(fare.get("payment_gateway_charge", 0) or 0)
            + float(fare.get("payment_gateway_gst", 0) or 0)
        )
        refundable_per_pax = round((total_paid - non_refundable) / pax_n, 2)
        forfeited_per_pax = sum(float(v or 0) for v in forfeited.values())

        if cancel and cancel.get("no_refund"):
            cancel_charge_per_pax = round(max(0.0, refundable_per_pax - forfeited_per_pax), 2)
            cancel = dict(cancel, charge=cancel_charge_per_pax, gst=0)
            net_refund_per_pax = 0.0
        else:
            cancel_charge_per_pax = float(cancel["charge"]) if cancel else 0.0
            cancel_gst_per_pax = float(cancel.get("gst", 0) or 0) if cancel else 0.0
            net_refund_per_pax = round(
                max(0.0, refundable_per_pax - cancel_charge_per_pax - cancel_gst_per_pax - forfeited_per_pax),
                2,
            )
        net_refund_total = round(net_refund_per_pax * pax_n, 2)

        calc = {
            "fare": fare,
            "cancel": cancel,
            "forfeited": forfeited,
            "total_paid": total_paid,
            "total_paid_per_pax": total_paid_per_pax,
            "net_refund_per_pax": net_refund_per_pax,
            "net_refund_total": net_refund_total,
        }
        return calc, ctx

    output = _make_output()

    def get_text():
        calc, ctx = _compute_live()
        term_w = max(80, output.get_size().columns or 124)
        side_by_side = term_w >= 118

        if side_by_side:
            frame_w = min(term_w, 146)
            inner_frame_w = frame_w - 4
            left_outer = max(77, min(85, int(inner_frame_w * 0.62)))
            right_outer = inner_frame_w - left_outer - 1
        else:
            frame_w = max(80, min(term_w, 100))
            inner_frame_w = frame_w - 4
            left_outer = inner_frame_w
            right_outer = inner_frame_w

        left_inner = left_outer - 2

        w_from = (left_inner - 1) // 2
        w_to = left_inner - 1 - w_from

        w_cls = max(21, int(left_inner * 0.30))
        w_qta = max(19, int(left_inner * 0.27))
        w_cpax = left_inner - 2 - w_cls - w_qta

        w_date = 24 if left_inner >= 77 else 22
        w_pmode = 21 if left_inner < 77 else 22
        w_ptype = left_inner - 2 - w_date - w_pmode

        from_box = _build_station_grid(
            route_stops[:-1], state["from_idx"], w_from, 7,
            "FROM STATION", state["focus"] == 0, "bold fg:ansiyellow",
        )
        to_box = _build_station_grid(
            _to_stops(), state["to_rel_idx"], w_to, 7,
            "TO STATION", state["focus"] == 1, "bold fg:ansibrightcyan",
        )
        row1 = _hstack([from_box, to_box], gap=1)

        cls_box = _build_class_box(available, state["cls_idx"], w_cls, 6, state["focus"] == 2)
        qta_box = _build_quota_box(quotas, state["quota_idx"], w_qta, 6, state["focus"] == 3)
        cpax_box = _build_cancel_pax_box(
            state["status_idx"], state["hrs"], state["pax"], ctx["has_pl"],
            state["peak_override"], ctx["jd"], state["cancel_row"],
            w_cpax, 6, state["focus"] == 4,
        )
        row2 = _hstack([cls_box, qta_box, cpax_box], gap=1)

        cls_alias = CLASS_ALIASES.get(ctx["cls"], ctx["cls"])
        is_ac = cls_alias in AC_CLASSES
        date_box = _build_date_box(state["year"], state["month"], state["day"], w_date, 10, state["focus"] == 5)
        pmode_box = _build_pmode_box(state["pmode"], is_ac, fc.surcharges, w_pmode, 10, state["focus"] == 6)
        ptype_box = _build_ptype_box(
            ctx["shown_pmts"], state["pmt_idx"], ctx["gateway"], ctx["avail_gws"],
            w_ptype, 10, state["focus"] == 7,
        )
        row3 = _hstack([date_box, pmode_box, ptype_box], gap=1)

        config_box = _box("CONFIGURATION GRID", row1 + row2 + row3, left_outer, 25, focused=False)

        if side_by_side:
            refund_box = _build_refund_statement_box(calc, ctx, right_outer, 25)
            main_rows = _hstack([config_box, refund_box], gap=1)
        else:
            refund_box = _build_refund_statement_box(calc, ctx, right_outer, 25)
            main_rows = config_box + refund_box

        orig = route_stops[0].get("station_code", "?")
        dest = route_stops[-1].get("station_code", "?")
        tot_km = route_stops[-1].get("distance_km", 0)
        d_from = route_stops[state["from_idx"]].get("distance_km", 0)
        d_to = _to_stops()[state["to_rel_idx"]].get("distance_km", 0)
        leg_km = max(0, d_to - d_from)

        left_hdr = [
            ("bold fg:ansibrightcyan", f"[{tnum}] "),
            ("bold fg:ansiyellow", f"{train_name.upper()} "),
            ("fg:ansiwhite", f"({category})  {orig} -> {dest} ({tot_km} km)"),
        ]
        right_hdr = [
            ("fg:ansibrightblack", "[ "),
            ("bold fg:ansiyellow", ctx["jd"]),
            ("fg:ansibrightblack", " ] [ "),
            ("bold fg:ansibrightcyan", f"ROUTE: {ctx['frm']} -> {ctx['to']} {BULLET} {leg_km} km"),
            ("fg:ansibrightblack", " ]"),
        ]
        gap_hdr = max(2, inner_frame_w - _line_len(left_hdr) - _line_len(right_hdr))
        info_bar = left_hdr + [("", " " * gap_hdr)] + right_hdr

        padded_body = [[("", " ")] + _fit(info_bar, inner_frame_w) + [("", " ")]]
        for r in main_rows:
            padded_body.append([("", " ")] + _fit(r, inner_frame_w) + [("", " ")])

        footer = "[Tab] Switch | [Arrows] Adjust | [+/-] Fine Hrs | [F] Full | [G] Gateway | [Enter] OK | [Esc] Cancel"
        outer = _box(
            f"{DEST} INDIAN RAILWAYS - REFUND CALCULATOR {DEST}",
            padded_body,
            frame_w,
            len(padded_body) + 2,
            focused=False,
            bottom_text=footer,
        )

        frags = []
        for idx, line in enumerate(outer):
            frags.extend(line)
            if idx < len(outer) - 1:
                frags.append(("", "\n"))
        return FormattedText(frags)

    def _move_from(delta):
        prev_to_code = _to_stops()[state["to_rel_idx"]]["station_code"]
        max_from = len(route_stops) - 2
        state["from_idx"] = max(0, min(max_from, state["from_idx"] + delta))
        new_ts = _to_stops()
        match = next((i for i, s in enumerate(new_ts) if s["station_code"] == prev_to_code), None)
        state["to_rel_idx"] = match if match is not None else min(state["to_rel_idx"], len(new_ts) - 1)

    def _move_to(delta):
        max_to = len(_to_stops()) - 1
        state["to_rel_idx"] = max(0, min(max_to, state["to_rel_idx"] + delta))

    def _shift_date(days):
        d = _dt(state["year"], state["month"], state["day"]).toordinal() + days
        nd = _dt.fromordinal(max(1, d))
        state["year"], state["month"], state["day"] = nd.year, nd.month, nd.day

    def _shift_month(delta):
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

    def _step_hours_preset(delta):
        cur = state["hrs"]
        if cur in _HOUR_PRESETS:
            idx = _HOUR_PRESETS.index(cur)
        else:
            numeric = [p for p in _HOUR_PRESETS if p is not None]
            nearest = min(numeric, key=lambda p: abs(p - float(cur)))
            idx = _HOUR_PRESETS.index(nearest)
        state["hrs"] = _HOUR_PRESETS[(idx + delta) % len(_HOUR_PRESETS)]

    def _adjust_cancel_pax(delta, fine=False):
        r = state["cancel_row"]
        if r == 0:
            state["status_idx"] = (state["status_idx"] + delta) % len(_STATUS_OPTIONS)
        elif r == 1:
            if fine:
                cur = 48.0 if state["hrs"] is None else float(state["hrs"])
                state["hrs"] = max(0.0, min(240.0, cur + delta))
            else:
                _step_hours_preset(delta)
        elif r == 2:
            state["pax"] = max(1, min(99, state["pax"] + delta))
        else:
            order = [None, True, False]
            cur = order.index(state["peak_override"])
            state["peak_override"] = order[(cur + delta) % len(order)]

    kb = KeyBindings()

    @kb.add("tab")
    def _(e):
        state["focus"] = (state["focus"] + 1) % 8
        e.app.invalidate()

    @kb.add("s-tab")
    def _(e):
        state["focus"] = (state["focus"] - 1) % 8
        e.app.invalidate()

    @kb.add("left")
    def _(e):
        f = state["focus"]
        if f == 0:
            _move_from(-1)
        elif f == 1:
            _move_to(-1)
        elif f == 4:
            _adjust_cancel_pax(-1, fine=False)
        elif f == 5:
            _shift_date(-1)
        elif f == 7:
            shown = _shown_pmts()
            if state["pmt_idx"] >= 5:
                state["pmt_idx"] -= 5
            elif state["pmt_idx"] + 5 < len(shown):
                state["pmt_idx"] += 5
        e.app.invalidate()

    @kb.add("right")
    def _(e):
        f = state["focus"]
        if f == 0:
            _move_from(1)
        elif f == 1:
            _move_to(1)
        elif f == 4:
            _adjust_cancel_pax(1, fine=False)
        elif f == 5:
            _shift_date(1)
        elif f == 7:
            shown = _shown_pmts()
            if state["pmt_idx"] < 5 and state["pmt_idx"] + 5 < len(shown):
                state["pmt_idx"] += 5
            elif state["pmt_idx"] >= 5:
                state["pmt_idx"] -= 5
        e.app.invalidate()

    @kb.add("up")
    def _(e):
        f = state["focus"]
        if f == 0:
            _move_from(-4)
        elif f == 1:
            _move_to(-4)
        elif f == 2:
            state["cls_idx"] = (state["cls_idx"] - 1) % len(available)
        elif f == 3:
            state["quota_idx"] = (state["quota_idx"] - 1) % len(quotas)
        elif f == 4:
            cls = available[state["cls_idx"]]
            rows_n = 4 if fc.has_peak_lean(tnum, cls) else 3
            state["cancel_row"] = (state["cancel_row"] - 1) % rows_n
        elif f == 5:
            _shift_date(-7)
        elif f == 6:
            state["pmode"] = 2 if state["pmode"] == 1 else 1
        elif f == 7:
            shown = _shown_pmts()
            col = state["pmt_idx"] // 5
            row = state["pmt_idx"] % 5
            col_len = min(5, len(shown) - col * 5)
            state["pmt_idx"] = col * 5 + (row - 1) % col_len
        e.app.invalidate()

    @kb.add("down")
    def _(e):
        f = state["focus"]
        if f == 0:
            _move_from(4)
        elif f == 1:
            _move_to(4)
        elif f == 2:
            state["cls_idx"] = (state["cls_idx"] + 1) % len(available)
        elif f == 3:
            state["quota_idx"] = (state["quota_idx"] + 1) % len(quotas)
        elif f == 4:
            cls = available[state["cls_idx"]]
            rows_n = 4 if fc.has_peak_lean(tnum, cls) else 3
            state["cancel_row"] = (state["cancel_row"] + 1) % rows_n
        elif f == 5:
            _shift_date(7)
        elif f == 6:
            state["pmode"] = 2 if state["pmode"] == 1 else 1
        elif f == 7:
            shown = _shown_pmts()
            col = state["pmt_idx"] // 5
            row = state["pmt_idx"] % 5
            col_len = min(5, len(shown) - col * 5)
            state["pmt_idx"] = col * 5 + (row + 1) % col_len
        e.app.invalidate()

    @kb.add("[")
    @kb.add("pageup")
    @kb.add("c-left")
    def _(e):
        f = state["focus"]
        if f == 0:
            _move_from(-8)
        elif f == 1:
            _move_to(-8)
        elif f == 5:
            _shift_month(-1)
        e.app.invalidate()

    @kb.add("]")
    @kb.add("pagedown")
    @kb.add("c-right")
    def _(e):
        f = state["focus"]
        if f == 0:
            _move_from(8)
        elif f == 1:
            _move_to(8)
        elif f == 5:
            _shift_month(1)
        e.app.invalidate()

    @kb.add("+")
    @kb.add("=")
    def _(e):
        if state["focus"] == 4:
            _adjust_cancel_pax(1, fine=True)
            e.app.invalidate()

    @kb.add("-")
    def _(e):
        if state["focus"] == 4:
            _adjust_cancel_pax(-1, fine=True)
            e.app.invalidate()

    @kb.add("f")
    @kb.add("F")
    def _(e):
        state["hrs"] = None if state["hrs"] is not None else 48.0
        e.app.invalidate()

    @kb.add("t")
    @kb.add("T")
    def _(e):
        n = _dt.now()
        state["year"], state["month"], state["day"] = n.year, n.month, n.day
        e.app.invalidate()

    @kb.add("g")
    @kb.add("G")
    def _(e):
        state["gw_idx"] += 1
        e.app.invalidate()

    @kb.add("enter")
    def _(e):
        calc, ctx = _compute_live()
        e.app.exit(result=(calc, ctx))

    @kb.add("escape")
    @kb.add("q")
    @kb.add("Q")
    @kb.add("c-c")
    def _(e):
        e.app.exit(result=None)

    root = Window(FormattedTextControl(get_text, show_cursor=False), dont_extend_height=True)
    app = Application(layout=Layout(root), key_bindings=kb, full_screen=True, output=output)
    try:
        return app.run()
    except (KeyboardInterrupt, EOFError):
        return None


def interactive_refund():
    fc = get_fare_calculator()
    cc = CancellationCalculator()
    tool_header("REFUND CALCULATOR")

    while True:
        tnum = input("\n  Train number (5 digits, blank to cancel): ").strip()
        if not tnum:
            return
        if tnum.isdigit() and len(tnum) == 5:
            break
        print("  Invalid: enter exactly 5 digits.")

    train_data, category = fc.find_train(tnum)
    if not train_data:
        print("  Train not found.")
        return

    route_stops = train_data.get("route", [])
    available = train_data.get("classes", [])
    train_name = train_data.get("train_name", "")
    if len(route_stops) < 2:
        print("  Not enough route stations found for this train.")
        return
    if not available:
        print("  No travel classes found for this train.")
        return

    confirmed = _run_refund_dashboard(fc, cc, tnum, train_data, category)
    if not confirmed:
        return

    calc, ctx = confirmed
    fare = calc["fare"]
    if "error" in fare:
        print("\n  Error: {}".format(fare["error"]))
        return

    print_refund_result(
        fare,
        calc["cancel"],
        calc["forfeited"],
        ctx["pax"],
        tnum,
        train_name,
        category,
        ctx["frm"],
        ctx["to"],
        ctx["cls"],
        ctx["quota"],
        ctx["status"],
        ctx["hrs"],
        calc["total_paid_per_pax"],
        calc["total_paid"],
        calc["net_refund_per_pax"],
        calc["net_refund_total"],
        ctx["pmt_method"],
        ctx["gateway"],
        ctx["pmode"],
    )