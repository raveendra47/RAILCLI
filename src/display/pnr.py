import re

from rich.box import ROUNDED, Box
from rich.console import group as render_group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from src.constants import BERTH_LABELS, CLASS_LABELS
from src.services.pnr_lookup import CAN, CNF, RAC, WL, chart_sub_text, format_date_label, format_inr, norm_kind, norm_status, overall_status
from src.services.ui import _rich_console

DEST = "\u25c6"
BULLET = "\u2022"
DOT = "\u25cf"
EM = "\u2014"
UP_TRI = "\u25b2"
DN_TRI = "\u25bc"
R_ARR = "\u25b6"
H = "\u2500"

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

_STATUS_STYLES = {
    CNF: "bold green",
    RAC: "bold yellow",
    WL: "bold yellow",
    CAN: "bold red",
    "MIXED": "bold yellow",
}


def split_station(raw) -> tuple[str, str]:
    """Parse station strings like 'BEGAMPET | BMT' or 'BMT - BEGAMPET' into (code, name)."""
    txt = re.sub(r"\s+", " ", str(raw or "")).strip()
    if not txt or txt == EM:
        return "", EM

    if "|" in txt:
        parts = [p.strip() for p in txt.split("|") if p.strip()]
        if len(parts) >= 2:
            if re.fullmatch(r"[A-Z]{2,5}", parts[1].upper()):
                return parts[1].upper(), parts[0].upper()
            if re.fullmatch(r"[A-Z]{2,5}", parts[0].upper()):
                return parts[0].upper(), parts[1].upper()

    m = re.match(r"^(.+?)\s*\(([A-Za-z]{2,5})\)$", txt)
    if m:
        return m.group(2).upper(), m.group(1).strip().upper()

    if " - " in txt:
        left, right = [p.strip() for p in txt.split(" - ", 1)]
        if re.fullmatch(r"[A-Z]{2,5}", left.upper()):
            return left.upper(), right.upper()
        if re.fullmatch(r"[A-Z]{2,5}", right.upper()):
            return right.upper(), left.upper()

    if re.fullmatch(r"[A-Z]{2,5}", txt.upper()):
        return txt.upper(), ""
    return "", txt.upper()


def calc_trend(booking_status, current_status, kind=None) -> tuple[str, str]:
    """Return (label, category) where category is 'up' | 'down' | 'can' | 'flat'."""
    b_raw = str(booking_status or "").strip()
    c_raw = str(current_status or "").strip()
    b_kind = norm_kind(b_raw)
    c_kind = str(kind or norm_kind(c_raw))

    if c_kind == CAN:
        return "CAN", "can"
    if c_kind == CNF and b_kind in (RAC, WL):
        return f"{UP_TRI} CNF", "up"
    if c_kind == RAC and b_kind == WL:
        return f"{UP_TRI} RAC", "up"
    if c_kind == b_kind and c_kind in (RAC, WL):
        bm = re.search(r"(\d+)", norm_status(b_raw))
        cm = re.search(r"(\d+)", norm_status(c_raw))
        if bm and cm:
            diff = int(bm.group(1)) - int(cm.group(1))
            if diff > 0:
                return f"{UP_TRI} +{diff}", "up"
            if diff < 0:
                return f"{DN_TRI} {diff}", "down"
    return EM, "flat"


def _status_text(label, kind=None) -> Text:
    val = str(label or EM)
    k = str(kind or norm_kind(val))
    return Text(val, style=_STATUS_STYLES.get(k, "white"))


def _trend_text(booking_status, current_status, kind=None) -> Text:
    lbl, cat = calc_trend(booking_status, current_status, kind)
    style = {
        "up": "bold green",
        "down": "bold red",
        "can": "bold red",
        "flat": "dim",
    }.get(cat, "dim")
    return Text(lbl, style=style)


def _pred_text(p: dict, kind: str) -> Text:
    if kind not in (WL, RAC):
        return Text(EM, style="dim")
    pct = p.get("prediction_percentage")
    if pct is not None:
        lbl = f"{pct}%"
        sty = "bold green" if int(pct) >= 70 else ("bold yellow" if int(pct) >= 40 else "bold red")
        return Text(lbl, style=sty)
    pred = str(p.get("prediction") or "").strip()
    if pred:
        return Text(pred[:10], style="bold yellow")
    return Text(EM, style="dim")


def print_pnr_result(data: dict) -> None:
    """Render a PNR lookup dictionary as a redesigned cyan/amber rich panel."""
    pnr = str(data.get("pnr") or "")
    if not data.get("found"):
        err = str(data.get("error") or "PNR lookup failed.")
        body = Text()
        body.append(f"[PNR: {pnr}]  ", style="bold bright_cyan")
        body.append(err, style="bold red")
        title = Text(f" {DEST} INDIAN RAILWAYS - PNR STATUS {DEST} ", style="bold red")
        _rich_console.print()
        _rich_console.print(Panel.fit(body, title=title, box=ROUNDED, border_style="red", padding=(0, 2)))
        return

    tnum = str(data.get("train_number") or EM)
    tname = str(data.get("train_name") or "")
    train_str = f"{tnum} {tname}".strip()
    frm_code, frm_name = split_station(data.get("source_station"))
    to_code, to_name = split_station(data.get("destination_station"))
    jdate = str(data.get("journey_date") or EM)
    tclass = str(data.get("travel_class") or EM)
    cls_desc = str(CLASS_LABELS.get(tclass, ""))
    cls_full = f"{tclass} ({cls_desc})" if cls_desc else tclass
    quota = str(data.get("quota") or "")
    chart = data.get("chart_prepared")

    if chart is True:
        chart_badge_lbl, chart_style = "PREPARED", "bold green"
        chart_val = Text("Prepared", style="bold green")
    elif chart is False:
        chart_badge_lbl, chart_style = "NOT PREPARED", "bold yellow"
        chart_val = Text(chart_sub_text(data), style="bold yellow")
    else:
        chart_badge_lbl, chart_style = "UNKNOWN", "dim"
        chart_val = Text(EM, style="dim")

    top_strip = Text()
    top_strip.append(f"[PNR: {pnr}]  ", style="bold bright_cyan")
    top_strip.append(train_str.upper(), style="bold yellow")
    top_strip.append("    [ ", style="dim white")
    top_strip.append(jdate, style="bold yellow")
    top_strip.append(" ]  [ ", style="dim white")
    top_strip.append(f"CLASS: {tclass}", style="bold bright_cyan")
    top_strip.append(" ]  [ ", style="dim white")
    top_strip.append("CHART: ", style="white")
    top_strip.append(chart_badge_lbl, style=chart_style)
    top_strip.append(" ]", style="dim white")

    overall = overall_status(data.get("passengers") or [])
    top_strip.append("  [ ", style="dim white")
    top_strip.append(overall["label"], style=_STATUS_STYLES.get(overall["kind"], "white"))
    top_strip.append(" ]", style="dim white")

    route_line = Text("  ")
    if frm_code:
        route_line.append(f"[{frm_code}] ", style="bold bright_cyan")
    if frm_name:
        route_line.append(frm_name, style="bold yellow")
    dep_when = " • ".join(
        x for x in [str(data.get("departure_time") or ""), format_date_label(data.get("source_date") or jdate)] if x and x != EM
    )
    if dep_when:
        route_line.append(f"  {dep_when}", style="dim white")
    route_line.append(f"   {H * 6}{R_ARR}   ", style="bold yellow")
    if to_code:
        route_line.append(f"[{to_code}] ", style="bold bright_cyan")
    if to_name:
        route_line.append(to_name, style="bold yellow")
    arr_when = " • ".join(
        x for x in [str(data.get("arrival_time") or ""), format_date_label(data.get("arrival_date") or jdate)] if x and x != EM
    )
    if arr_when:
        route_line.append(f"  {arr_when}", style="dim white")

    meta = Table.grid(padding=(0, 3))
    meta.add_column()
    meta.add_column()
    meta.add_row(
        Text.assemble(("  Train: ", "dim"), (train_str, "bold white")),
        Text.assemble(("Date:  ", "dim"), (jdate, "bold white")),
    )
    cls_line = f"{cls_full}  {BULLET}  Quota: {quota}" if quota else cls_full
    meta.add_row(
        Text.assemble(("  Class: ", "dim"), (cls_line, "white")),
        Text.assemble(("Chart: ", "dim"), chart_val),
    )
    fare_val = format_inr(data["fare"]) if data.get("fare") else EM
    meta.add_row(
        Text.assemble(("  Status:", "dim"), (overall["label"], _STATUS_STYLES.get(overall["kind"], "white"))),
        Text.assemble(("Fare:    ", "dim"), (fare_val, "bold white" if fare_val != EM else "dim")),
    )

    passengers = data.get("passengers") or []
    parts: list = [top_strip, Text(""), route_line, Text(""), meta]

    if passengers:
        has_pred = any(
            (p.get("kind") or norm_kind(p.get("current_status"))) in (WL, RAC)
            and (p.get("prediction_percentage") is not None or p.get("prediction"))
            for p in passengers
        )
        tbl = Table(
            box=_INNER_BOX,
            show_header=True,
            expand=True,
            padding=(0, 1),
            header_style="bold bright_white",
            border_style="dim cyan",
        )
        tbl.add_column("#", justify="center", style="bold bright_cyan", no_wrap=True)
        tbl.add_column("BOOKING", justify="center", no_wrap=True)
        tbl.add_column("CURRENT", justify="center", no_wrap=True)
        tbl.add_column("COACH", justify="center", no_wrap=True)
        tbl.add_column("BERTH", justify="center", no_wrap=True)
        tbl.add_column("TREND", justify="center", no_wrap=True)
        if has_pred:
            tbl.add_column("CHANCE", justify="center", no_wrap=True)

        for idx, p in enumerate(passengers, 1):
            num = str(p.get("number") if p.get("number") is not None else idx)
            b_st = str(p.get("booking_status") or EM)
            c_st = str(p.get("current_status") or EM)
            kind = str(p.get("kind") or norm_kind(c_st))
            coach = EM if kind == WL else str(p.get("coach") or EM)
            berth = EM if kind in (WL, RAC) else str(p.get("berth") or EM)
            if berth != EM and p.get("berth_type"):
                berth_label = BERTH_LABELS.get(str(p["berth_type"]).upper())
                if berth_label:
                    berth = f"{berth} ({berth_label})"
            row_vals: list = [
                num,
                b_st,
                _status_text(c_st, kind),
                Text(coach, style="bold bright_cyan" if coach != EM else "dim"),
                Text(berth, style="bold white" if berth != EM else "dim"),
                _trend_text(b_st, c_st, kind),
            ]
            if has_pred:
                row_vals.append(_pred_text(p, kind))
            tbl.add_row(*row_vals)
        parts.append(Text(""))
        parts.append(tbl)
    elif data.get("statuses"):
        parts.append(Text(""))
        parts.append(Text("  Statuses: " + ", ".join(str(s) for s in data["statuses"]), style="bold white"))

    legend = Text("  ")
    legend.append(f"{DOT} CNF (Green)   ", style="bold green")
    legend.append(f"{DOT} RAC / WL (Amber)   ", style="bold yellow")
    legend.append(f"{DOT} CAN (Red)", style="bold red")
    parts.append(Text(""))
    parts.append(legend)

    @render_group()
    def content():
        for item in parts:
            yield item

    title = Text(f" {DEST} INDIAN RAILWAYS - PNR STATUS {DEST} ", style="bold bright_cyan")
    _rich_console.print()
    _rich_console.print(Panel.fit(content(), title=title, box=ROUNDED, border_style="cyan", padding=(0, 1)))