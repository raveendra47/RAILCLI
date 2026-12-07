from rich.box import ROUNDED, Box
from rich.console import group as render_group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from src.services.ui import GW_LABELS, PMT_OPTIONS, _rich_console

RS = "\u20b9"
EM = "\u2014"
DEST = "\u25c6"
BULLET = "\u2022"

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

_QUOTA_LABEL = {"GN": "General", "TATKAL": "Tatkal", "PREMIUM_TATKAL": "Premium Tatkal"}
_STATUS_LABEL = {"confirmed": "Confirmed", "rac": "RAC", "waitlisted": "Waitlisted"}


def _fmt_rs(val):
    v = float(val or 0)
    if v % 1 == 0:
        return RS + "{:,.0f}".format(v)
    return RS + "{:,.2f}".format(v)


def _fmt_hrs(hrs):
    if hrs is None:
        return "Full refund"
    h_val = float(hrs)
    if h_val % 1 == 0:
        return "{}h before dep".format(int(h_val))
    return "{:.1f}h before dep".format(h_val)


def print_refund_result(
    fare, cancel, forfeited, pax_n, tnum, train_name, category,
    frm, to, cls, quota, status, hrs,
    total_paid_per_pax, total_paid, net_refund_per_pax, net_refund_total,
    payment_method, gateway, payment_mode,
):
    b = fare or {}
    pax_n = max(1, int(pax_n or 1))
    tnum_s = str(tnum or "")
    tname_s = str(train_name or "").upper()
    cat_s = str(category or "")
    frm_s = str(frm or "")
    to_s = str(to or "")
    cls_s = str(cls or "")
    quota_code = str(quota or "")
    status_code = str(status or "").lower()
    dist = b.get("distance_km", 0)

    cancel_charge_per_pax = float(cancel.get("charge", 0) or 0) if cancel else 0.0
    cancel_gst_per_pax = float(cancel.get("gst", 0) or 0) if cancel else 0.0
    cancel_note = str(cancel.get("note", "Full ticket refund") if cancel else "Full ticket refund")

    pmt_labels = dict(PMT_OPTIONS)
    pmt_key = str(payment_method or "")
    pmt_label = pmt_labels.get(pmt_key, pmt_key.upper())
    pmode_lbl = "Mode 1" if payment_mode == 1 else "Mode 2"
    if pmt_key == "irctc_ewallet":
        pmt_str = "{} ({})".format(pmt_label, pmode_lbl)
    else:
        gw_key = str(gateway or "")
        pmt_str = "{} via {}".format(pmt_label, GW_LABELS.get(gw_key, gw_key))

    qlabel = _QUOTA_LABEL.get(quota_code, quota_code)
    slabel = _STATUS_LABEL.get(status_code, status_code.title())
    hrs_label = _fmt_hrs(hrs)
    pax_label = "{} Pax".format(pax_n)

    # Top train + route strip
    top_strip = Text()
    top_strip.append("[{}] ".format(tnum_s), style="bold bright_cyan")
    top_strip.append("{} ".format(tname_s), style="bold yellow")
    if cat_s:
        top_strip.append("({})  ".format(cat_s), style="white")
    route_txt = "[ ROUTE: {} -> {} {} {} km ]".format(frm_s, to_s, BULLET, dist) if dist else "[ ROUTE: {} -> {} ]".format(frm_s, to_s)
    top_strip.append(route_txt, style="bold bright_cyan")

    # Summary strip
    summary_strip = Text()
    summary_strip.append(cls_s, style="bold bright_cyan")
    summary_strip.append(f" {BULLET} ", style="dim white")
    summary_strip.append(qlabel, style="bold yellow")
    summary_strip.append(f" {BULLET} ", style="dim white")
    summary_strip.append(slabel, style="bright_white")
    summary_strip.append(f" {BULLET} ", style="dim white")
    summary_strip.append(hrs_label, style="bold yellow" if hrs is not None else "bold green")
    summary_strip.append(f" {BULLET} ", style="dim white")
    summary_strip.append(pax_label, style="bright_white")

    # Unified breakdown table
    tbl = Table(
        box=_INNER_BOX,
        show_header=True,
        expand=True,
        padding=(0, 1),
        header_style="bold bright_white",
        border_style="dim cyan",
    )
    tbl.add_column("Component", no_wrap=True)
    tbl.add_column("Per pax", justify="right", no_wrap=True)
    tbl.add_column("Total", justify="right", no_wrap=True)

    # PAID rows
    bf = float(b.get("base_fare", 0) or 0)
    tc = float(b.get("tatkal_charge", 0) or 0)
    sf = float(b.get("superfast_surcharge", 0) or 0)
    rf = float(b.get("reservation_fee", 0) or 0)
    gf = float(b.get("gst_on_fare", 0) or 0)
    rnd = float(b.get("rounding_adjustment", 0) or 0)
    cf_total = float(b.get("convenience_fee", 0) or 0) + float(b.get("convenience_fee_gst", 0) or 0)
    pg_total = float(b.get("payment_gateway_charge", 0) or 0) + float(b.get("payment_gateway_gst", 0) or 0)

    tbl.add_row("Base fare", _fmt_rs(bf), _fmt_rs(bf * pax_n))
    if tc:
        tbl.add_row("Tatkal charge", _fmt_rs(tc), _fmt_rs(tc * pax_n))
    if sf:
        tbl.add_row("Superfast surcharge", _fmt_rs(sf), _fmt_rs(sf * pax_n))
    if rf:
        tbl.add_row("Reservation fee", _fmt_rs(rf), _fmt_rs(rf * pax_n))
    if gf:
        tbl.add_row("GST on fare (5%)", _fmt_rs(gf), _fmt_rs(gf * pax_n))
    if rnd:
        tbl.add_row("Rounding (to \u20b95)", EM, _fmt_rs(rnd))
    if cf_total:
        tbl.add_row("[dim]Convenience fee (NR)[/dim]", f"[dim]{EM}[/dim]", f"[dim]{_fmt_rs(cf_total)}[/dim]")
    if pg_total:
        tbl.add_row("[dim]PG charge (NR)[/dim]", f"[dim]{EM}[/dim]", f"[dim]{_fmt_rs(pg_total)}[/dim]")
    tbl.add_section()

    tbl.add_row(
        "[bold bright_white]TOTAL PAID[/bold bright_white]",
        "[bold bright_white]{}[/bold bright_white]".format(_fmt_rs(total_paid_per_pax)),
        "[bold bright_white]{}[/bold bright_white]".format(_fmt_rs(total_paid)),
    )
    tbl.add_section()

    # DEDUCTION rows
    total_deductions = 0.0
    if cancel_charge_per_pax:
        c_tot = round(cancel_charge_per_pax * pax_n, 2)
        total_deductions += c_tot
        tbl.add_row(
            "[red]Cancellation charge[/red]",
            "[red]-{}[/red]".format(_fmt_rs(cancel_charge_per_pax)),
            "[red]-{}[/red]".format(_fmt_rs(c_tot)),
        )
    if cancel_gst_per_pax:
        g_tot = round(cancel_gst_per_pax * pax_n, 2)
        total_deductions += g_tot
        tbl.add_row(
            "[red]GST on cancel (5%)[/red]",
            "[red]-{}[/red]".format(_fmt_rs(cancel_gst_per_pax)),
            "[red]-{}[/red]".format(_fmt_rs(g_tot)),
        )

    non_refundable = round(cf_total + pg_total, 2)
    if non_refundable:
        total_deductions += non_refundable
        tbl.add_row(
            "[red]Non-refundable fees[/red]",
            f"[dim]{EM}[/dim]",
            "[red]-{}[/red]".format(_fmt_rs(non_refundable)),
        )

    if forfeited:
        for comp, val in forfeited.items():
            v_per = float(val or 0)
            v_tot = round(v_per * pax_n, 2)
            total_deductions += v_tot
            tbl.add_row(
                "[red]{} (forfeited)[/red]".format(str(comp)),
                "[red]-{}[/red]".format(_fmt_rs(v_per)),
                "[red]-{}[/red]".format(_fmt_rs(v_tot)),
            )

    if total_deductions == 0:
        tbl.add_row("[dim]Deductions[/dim]", f"[dim]{EM}[/dim]", f"[dim]{_fmt_rs(0)}[/dim]")

    tbl.add_section()
    ded_per_pax = round(total_deductions / pax_n, 2)
    tbl.add_row(
        "[bold red]TOTAL DEDUCTED[/bold red]",
        "[bold red]-{}[/bold red]".format(_fmt_rs(ded_per_pax)),
        "[bold red]-{}[/bold red]".format(_fmt_rs(total_deductions)),
    )
    tbl.add_section()

    refund_pct = (float(net_refund_total) / float(total_paid) * 100.0) if total_paid else 0.0
    ref_style = "bold green" if net_refund_total > 0 else "bold red"
    tbl.add_row(
        f"[{ref_style}]NET REFUND ({refund_pct:.1f}%)[/{ref_style}]",
        f"[bold yellow]{_fmt_rs(net_refund_per_pax)}[/bold yellow]",
        f"[{ref_style}]{_fmt_rs(net_refund_total)}[/{ref_style}]",
    )

    # Progress bar + rule note
    bar_w = 18
    filled = round(bar_w * max(0.0, min(100.0, refund_pct)) / 100.0)
    bar_line = Text("  ")
    bar_line.append("[", style="dim white")
    bar_line.append("\u2588" * filled, style="bold green" if net_refund_total > 0 else "bold red")
    bar_line.append("." * (bar_w - filled), style="dim")
    bar_line.append("] ", style="dim white")
    bar_line.append(f"{refund_pct:.1f}% Refunded", style="bold green" if net_refund_total > 0 else "bold red")
    bar_line.append(f"  {BULLET}  Refund to: ", style="dim")
    bar_line.append(pmt_str, style="bright_cyan")

    note_line = Text("  Rule: ", style="dim")
    note_line.append(cancel_note, style="yellow" if net_refund_total == 0 else "dim white")

    @render_group()
    def content():
        yield top_strip
        yield summary_strip
        yield Text("")
        yield tbl
        yield Text("")
        yield bar_line
        yield note_line

    title = Text(f" {DEST} INDIAN RAILWAYS - REFUND STATEMENT {DEST} ", style="bold bright_cyan")
    _rich_console.print()
    _rich_console.print(Panel.fit(content(), box=ROUNDED, title=title, border_style="cyan", padding=(0, 1)))