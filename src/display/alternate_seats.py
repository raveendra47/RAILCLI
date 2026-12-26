from __future__ import annotations

from rich.box import ROUNDED
from rich.console import group as render_group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from src.services.alternate_seats import AlternateScanResult
from src.services.ui import _rich_console

DEST = "\u25c6"
EM = "\u2014"
RS = "\u20b9"

_WL_PREFIXES = ("WL", "GNWL", "RLWL", "PQWL", "TQWL", "RSWL", "CKWL", "RQWL", "DPWL", "RLGN", "GNRS")

_STRATEGY_BADGES = {
    "upstream": ("UPSTREAM", "bold bright_cyan"),
    "mid_split": ("MID-SPLIT", "bold magenta"),
    "extended_dest": ("EXT-DEST", "bold blue"),
    "nearby_dest": ("NEAR-HUB", "bold green"),
}


def _single_status_style(part: str) -> str:
    s = part.strip().upper()
    if s in ("ERR", "REGRET", "CANCELLED", "DEPARTED", "NO DIRECT"):
        return "bold red" if s != "NO DIRECT" else "dim"
    if s in ("ARP", "CHARTED"):
        return "bold magenta"
    if s.startswith("RAC") or s.startswith(_WL_PREFIXES):
        return "bold yellow"
    if s.startswith("CURR"):
        return "bold bright_cyan"
    if s.startswith(("AVBL", "AVAILABLE")):
        return "bold green"
    return "white"


def _status_style(status: str) -> str:
    s = str(status or "").strip().upper()
    if not s or s in (EM, "-"):
        return "dim"
    if "+" in s:
        # Color combined split status by its weaker leg
        styles = [_single_status_style(p) for p in s.split("+")]
        for prio in ("bold red", "bold yellow", "bold bright_cyan", "bold green"):
            if prio in styles:
                return prio
        return "white"
    return _single_status_style(s)


def print_alternate_results(scan: AlternateScanResult, limit: int = 20) -> None:
    if scan.error:
        _rich_console.print(f"[bold red]Alternate scan failed:[/bold red] {scan.error}")
        return

    header = Text()
    header.append(f"[{scan.from_station}] -> [{scan.to_station}]", style="bold bright_cyan")
    header.append(
        f"   [ {scan.journey_date.strftime('%d-%m-%Y')} ]   [ QUOTA: {scan.quota} ]",
        style="bold yellow",
    )
    if scan.cls_filter:
        header.append(f"   [ CLASS: {scan.cls_filter} ]", style="bold white")
    header.append(
        f"   [ {scan.probes_run} PROBES | {len(scan.alternates)} FOUND ]",
        style="dim",
    )

    if not scan.alternates:
        panel = Panel(
            Text.assemble(
                header,
                "\n\n",
                (
                    "No better-quota alternates found across probed hubs "
                    "(direct trains may already be AVBL or all hubs are in the same WL pool).",
                    "yellow",
                ),
            ),
            box=ROUNDED,
            title=Text(f" {DEST} QUOTA & ALTERNATE SEAT FINDER {DEST} ", style="bold bright_cyan"),
            border_style="cyan",
            padding=(0, 1),
        )
        _rich_console.print()
        _rich_console.print(panel)
        return

    tbl = Table(
        box=ROUNDED,
        show_header=True,
        expand=True,
        padding=(0, 1),
        header_style="bold bright_white",
        border_style="dim cyan",
    )
    tbl.add_column("TRAIN", style="bold bright_cyan", no_wrap=True)
    tbl.add_column("CLS", justify="center", no_wrap=True)
    tbl.add_column("TYPE", justify="center", no_wrap=True)
    tbl.add_column("BOOK AS", style="bold white", no_wrap=True)
    tbl.add_column("DATE", justify="center", no_wrap=True)
    tbl.add_column("DIRECT", justify="center", no_wrap=True)
    tbl.add_column("ALT STATUS", justify="center", no_wrap=True)
    tbl.add_column("FARE / DELTA", justify="right", no_wrap=True)
    tbl.add_column("RULE / NOTE", style="dim")

    for opt in scan.alternates[:limit]:
        s_lbl, s_sty = _STRATEGY_BADGES.get(opt.strategy, (opt.strategy.upper(), "white"))
        train_col = f"{opt.train_number} {opt.train_name.upper()[:16]}"
        book_col = (
            f"{opt.book_from}->{opt.split_hub}->{opt.book_to}"
            if opt.strategy == "mid_split"
            else f"{opt.book_from} -> {opt.book_to}"
        )
        if opt.alt_fare and opt.base_fare:
            sign = "+" if opt.fare_delta >= 0 else ""
            fare_col = f"{RS}{opt.alt_fare:,} ({sign}{RS}{opt.fare_delta:,})"
        elif opt.alt_fare:
            fare_col = f"{RS}{opt.alt_fare:,}"
        else:
            fare_col = EM

        tbl.add_row(
            train_col,
            opt.cls_code,
            Text(s_lbl, style=s_sty),
            book_col,
            opt.probe_date.strftime("%d %b"),
            Text(opt.base_status, style=_status_style(opt.base_status)),
            Text(opt.status, style=_status_style(opt.status)),
            fare_col,
            opt.note,
        )

    footer = Text(
        "  IRCTC Rule (Apr 2026): Online boarding-point change is allowed ONCE up to 30 min before departure "
        "for Confirmed / RAC tickets only (waitlisted tickets are not eligible).",
        style="dim yellow",
    )

    @render_group()
    def body():
        yield header
        yield Text("")
        yield tbl
        yield Text("")
        yield footer

    _rich_console.print()
    _rich_console.print(
        Panel(
            body(),
            box=ROUNDED,
            title=Text(f" {DEST} QUOTA & ALTERNATE SEAT FINDER {DEST} ", style="bold bright_cyan"),
            border_style="cyan",
            padding=(0, 1),
        )
    )