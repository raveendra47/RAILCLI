import math
from rich.box import ROUNDED, Box
from rich.console import group as render_group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from src.constants import AC_CLASSES, CLASS_ALIASES
from src.services.ui import GW_LABELS, PMT_OPTIONS, _rich_console

RS = "\u20b9"
EM = "\u2014"
DEST = "\u25c6"
BULLET = "\u2022"


def _fmt_rs(val):
    if isinstance(val, float) and val % 1 == 0:
        return RS + "{:,.0f}".format(val)
    return RS + "{:,.2f}".format(val) if isinstance(val, float) else RS + "{:,.0f}".format(val)


def _trunc(s, n):
    s = str(s).strip()
    return s if len(s) <= n else s[:n - 1] + "\u2026"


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

_CLASS_LABEL = {
    "1A": "AC First Class", "2A": "AC 2-Tier", "3A": "AC 3-Tier", "3E": "AC 3-Tier Economy",
    "EC": "Executive Anubhuti", "EV": "AC Vistadome", "FC": "First Class", "SL": "Sleeper",
    "CC": "Chair Car", "2S": "Second Sitting", "GS": "General",
    "1A_Peak": "AC First Class (Peak)", "2A_Peak": "AC 2-Tier (Peak)",
    "1A_Lean": "AC First Class (Lean)", "2A_Lean": "AC 2-Tier (Lean)",
}
_QUOTA_LABEL = {"GN": "General", "TATKAL": "Tatkal", "PREMIUM_TATKAL": "Premium Tatkal"}


def print_fare_result(r, payment_method, gateway, payment_mode, num_adults=1, num_children=0):
    quota_code = str(r.get("quota") or "")
    cname = str(r.get("class") or "")

    base_per = float(r.get("base_fare", 0) or 0)
    tatkal_per = float(r.get("tatkal_charge", 0) or 0)
    superfast_per = float(r.get("superfast_surcharge", 0) or 0)
    reservation_per = float(r.get("reservation_fee", 0) or 0)
    child_factor = 1.0 if quota_code in ("TATKAL", "PREMIUM_TATKAL", "PT") else 0.5

    cls_alias = CLASS_ALIASES.get(cname, cname)
    is_ac = cls_alias in AC_CLASSES

    base_total = float(r.get("base_total", num_adults * base_per + num_children * round(base_per * child_factor)))
    tatkal_total = float(r.get("tatkal_total", (num_adults + num_children) * tatkal_per))
    superfast_total = float(r.get("superfast_total", (num_adults + num_children) * superfast_per))
    reservation_total = float(r.get("reservation_total", (num_adults + num_children) * reservation_per))

    gst_per_adult = float(r.get("gst_on_fare", 0) or 0)
    if "gst_on_fare_total" in r:
        gst_total = float(r["gst_on_fare_total"] or 0)
    elif is_ac:
        gst_per_adult = math.ceil(0.05 * (base_per + tatkal_per + superfast_per + reservation_per))
        gst_total = (
            num_adults * gst_per_adult
            + num_children * math.ceil(0.05 * (round(base_per * child_factor) + tatkal_per + superfast_per + reservation_per))
        )
    else:
        gst_total = 0.0

    rounding_adj = float(r.get("rounding_adjustment", 0) or 0)
    cf = float(r.get("convenience_fee", 0) or 0)
    cgst = float(r.get("convenience_fee_gst", 0) or 0)
    pg = float(r.get("payment_gateway_charge", 0) or 0)
    pggst = float(r.get("payment_gateway_gst", 0) or 0)

    total = round(
        base_total + tatkal_total + superfast_total + reservation_total
        + gst_total + rounding_adj + cf + cgst + pg + pggst,
        2,
    )

    pmt_labels = dict(PMT_OPTIONS)
    pmt_key = str(payment_method or "")
    pmt_label = pmt_labels.get(pmt_key, pmt_key.upper())
    if pmt_key == "irctc_ewallet":
        pmt_str = pmt_label
    else:
        gw_key = str(gateway or "")
        pmt_str = "{} via {}".format(pmt_label, GW_LABELS.get(gw_key, gw_key))

    cat = str(r.get("category") or "")
    dist = r.get("distance_km", 0)
    ps = r.get("peak_season", None)
    hp_lean = r.get("has_peak_lean", False)
    lean_base = r.get("lean_base_fare", None)
    if ps:
        ps_disp = "[bold yellow][PEAK][/bold yellow]"
    elif ps is False:
        ps_disp = "[bold cyan][LEAN][/bold cyan]"
    elif hp_lean:
        lean_s = " [dim](Lean {}{})[/dim]".format(RS, lean_base) if lean_base else ""
        ps_disp = "[bold yellow][PEAK][/bold yellow]{}".format(lean_s)
    else:
        ps_disp = "[dim][STD][/dim]"

    qlabel = _QUOTA_LABEL.get(quota_code, quota_code)
    pax_label = "{} Adult{}".format(num_adults, "" if num_adults == 1 else "s")
    if num_children:
        pax_label += ", {} Child{}".format(num_children, "" if num_children == 1 else "ren")

    top_strip = Text()
    top_strip.append("[{}] ".format(r["train_number"]), style="bold bright_cyan")
    top_strip.append("{} ".format(str(r["train_name"]).upper()), style="bold yellow")
    if cat:
        top_strip.append("({})  ".format(cat), style="white")
    top_strip.append("[ ROUTE: {} -> {} {} {} km ]".format(r["from_station"], r["to_station"], BULLET, dist), style="bold bright_cyan")

    summary_strip = Text()
    summary_strip.append(cname, style="bold bright_cyan")
    summary_strip.append(f" {BULLET} ", style="dim white")
    summary_strip.append(qlabel, style="bold yellow")
    summary_strip.append(f" {BULLET} ", style="dim white")
    summary_strip.append(pax_label, style="bright_white")
    summary_strip.append(f" {BULLET} ", style="dim white")
    summary_strip.append(pmt_str, style="bold bright_cyan")

    tbl = Table(
        box=_INNER_BOX,
        show_header=True,
        expand=True,
        padding=(0, 1),
        header_style="bold bright_white",
        border_style="dim cyan",
    )
    tbl.add_column("Component", no_wrap=True)
    tbl.add_column("Per adult", justify="right", no_wrap=True)
    tbl.add_column("Total", justify="right", no_wrap=True)

    tbl.add_row("Base fare", _fmt_rs(base_per), _fmt_rs(base_total))
    if tatkal_per:
        _tatkal_label = (
            "Premium Tatkal charge (starts at)"
            if r.get("tatkal_pricing_type") == "dynamic_starting_estimate"
            else "Tatkal charge"
        )
        tbl.add_row(_tatkal_label, _fmt_rs(tatkal_per), _fmt_rs(tatkal_total))
    tbl.add_row(
        "Superfast surcharge",
        EM if not superfast_per else _fmt_rs(superfast_per),
        EM if not superfast_total else _fmt_rs(superfast_total),
    )
    tbl.add_row("Reservation fee", _fmt_rs(reservation_per), _fmt_rs(reservation_total))
    tbl.add_row("GST on fare (5%)", _fmt_rs(gst_per_adult), _fmt_rs(gst_total))
    if rounding_adj:
        tbl.add_row("Rounding (to \u20b95)", EM, _fmt_rs(rounding_adj))
    tbl.add_section()

    subtotal = base_total + tatkal_total + superfast_total + reservation_total + gst_total + rounding_adj
    subtotal_per = base_per + tatkal_per + superfast_per + reservation_per + gst_per_adult
    tbl.add_row(
        "[bold bright_white]Ticket subtotal[/bold bright_white]",
        "[bold bright_white]{}[/bold bright_white]".format(_fmt_rs(subtotal_per)),
        "[bold bright_white]{}[/bold bright_white]".format(_fmt_rs(subtotal)),
    )

    one_time = cf + cgst
    if one_time:
        tbl.add_row(
            "[dim]Convenience fee (NR)[/dim]",
            "[dim]{}[/dim]".format(EM),
            "[dim]{}[/dim]".format(_fmt_rs(one_time)),
        )
    one_time_pg = pg + pggst
    if one_time_pg:
        tbl.add_row(
            "[dim]PG charge (NR)[/dim]",
            "[dim]{}[/dim]".format(EM),
            "[dim]{}[/dim]".format(_fmt_rs(one_time_pg)),
        )
    tbl.add_section()

    grand_per = total / max(num_adults + num_children, 1)
    tbl.add_row(
        "[bold yellow]GRAND TOTAL[/bold yellow]",
        "[bold yellow]{}[/bold yellow]".format(_fmt_rs(grand_per)),
        "[bold bright_cyan]{}[/bold bright_cyan]".format(_fmt_rs(total)),
    )

    @render_group()
    def content():
        yield top_strip
        yield summary_strip
        yield Text("")
        yield tbl
        yield Text.from_markup("  {} NR = non-refundable on cancellation".format(ps_disp))

    title = Text(f" {DEST} INDIAN RAILWAYS - FARE STATEMENT {DEST} ", style="bold bright_cyan")
    _rich_console.print()
    _rich_console.print(Panel.fit(content(), box=ROUNDED, title=title, border_style="cyan", padding=(0, 1)))