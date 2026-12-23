from rich.box import ROUNDED
from rich.panel import Panel
from rich.text import Text

from src.services.ui import _rich_console
from src.display.coach import rake_lines

DOT = "\u25cf"          # ● passed
NOW = "\u25c9"          # ◉ current
OPEN = "\u25cb"         # ○ upcoming / next
DEST = "\u25c6"         # ◆ destination marker
WARN = "\u25b2"         # ▲ delay indicator
H = "\u2500"            # ─
V = "\u2502"            # │
TL = "\u256d"           # ╭
TR = "\u256e"           # ╮
BL = "\u2570"           # ╰
BR = "\u256f"           # ╯
ARROW_R = "\u25b6"      # ▶
ARROW_L = "\u25c0"      # ◀
ROUTE_ARROW = "\u2192"  # →


def _station_name(s):
    code = s.get("station_code", "") or ""
    name = (s.get("station_name") or "").split("(")[0].strip() or code
    return name, code


def _clock(val):
    if not val or val in ("SRC", "DSTN"):
        return ""
    return str(val)


def _items(stations, cur_code):
    """Build [(name, status, is_dest), ...] with passed/current/next/upcoming states."""
    valid = []
    for s in stations:
        name, code = _station_name(s)
        if code:
            valid.append((name, code))

    if not valid:
        return []

    cur_idx = next((i for i, (_, code) in enumerate(valid) if cur_code and code == cur_code), None)
    last_idx = len(valid) - 1
    items = []
    for i, (name, _) in enumerate(valid):
        if cur_idx is None:
            status = "upcoming"
        elif i < cur_idx:
            status = "passed"
        elif i == cur_idx:
            status = "current"
        elif i == cur_idx + 1:
            status = "next"
        else:
            status = "upcoming"
        items.append((name, status, i == last_idx))
    return items


def _overall_delay(stations):
    delay = 0
    for s in stations:
        d = s.get("delay_arrival", 0) or 0
        if d > delay and s.get("actual_arrival"):
            delay = d
    return delay


def _panel_inner():
    width = _rich_console.size.width or 100
    return max(52, width - 4)


def _calc_progress(stations, cur_code, train_status):
    """Compute percentage covered using distance_km, falling back to station index."""
    if train_status == "reached_destination":
        return 100
    if train_status == "yet_to_start" or not cur_code or not stations:
        return 0

    cur_idx = next(
        (i for i, s in enumerate(stations) if (s.get("station_code") or "") == cur_code),
        None,
    )
    if cur_idx is None:
        return 0

    total_km = max((s.get("distance_km") or 0) for s in stations)
    cur_km = stations[cur_idx].get("distance_km") or 0
    if total_km > 0 and cur_km > 0:
        return max(0, min(100, round(cur_km * 100 / total_km)))

    if len(stations) <= 1:
        return 100
    return max(0, min(100, round(cur_idx * 100 / (len(stations) - 1))))


def _station_label(name, status, is_dest, name_limit):
    short = name[:name_limit].upper()
    t = Text()
    if status == "passed":
        t.append(f"{DOT} {short}", style="dim")
    elif status == "current":
        suffix = " (Arrived)" if is_dest else " (Current)"
        t.append(f"{NOW} {short}{suffix}", style="bold yellow")
    elif status == "next":
        prefix = f"{DEST} " if is_dest else ""
        t.append(f"{prefix}{OPEN} [NEXT] {short}", style="bold bright_cyan")
    else:
        if is_dest:
            t.append(f"{DEST} ", style="bold bright_cyan")
        t.append(f"{OPEN} {short}", style="bright_white")
    return t


def _track_style(target_status):
    return "dim" if target_status == "passed" else "bright_yellow"


def _arrow(direction, length, style):
    dashes = max(1, length - 3)
    if direction == "right":
        return Text(" " + H * dashes + ARROW_R + " ", style=style)
    return Text(" " + ARROW_L + H * dashes + " ", style=style)


def _choose_grid(items, body_target):
    """Pick the highest column count (up to 5) that fits cleanly without wrapping."""
    min_arrow = 5
    for limit in (18, 16, 14, 12, 10):
        for cols in (5, 4, 3, 2, 1):
            if cols > len(items):
                continue
            fits = True
            for i in range(0, len(items), cols):
                chunk = items[i:i + cols]
                row_min = sum(
                    _station_label(n, st, d, limit).cell_len for n, st, d in chunk
                ) + max(0, len(chunk) - 1) * min_arrow
                if row_min > body_target:
                    fits = False
                    break
            if fits:
                return cols, limit
    return 1, max(6, body_target - 16)


def route_strip(stations, cur_code, width=None):
    """Arrow-connected serpentine route map with aligned corner rails."""
    items = _items(stations, cur_code)
    if not items:
        return Text()
    if width is None:
        width = _panel_inner()

    right_rail = max(44, width - 2)
    body_target = max(30, right_rail - 10)  # 6 left gutter + 4 right turn (" ◀──")

    cols, name_limit = _choose_grid(items, body_target)
    chunks = [items[i:i + cols] for i in range(0, len(items), cols)]
    last_row = len(chunks) - 1
    out = Text()

    for row_idx, chunk in enumerate(chunks):
        is_even = row_idx % 2 == 0
        is_last = row_idx == last_row
        display = list(chunk) if is_even else list(reversed(chunk))
        labels = [_station_label(n, st, d, name_limit) for n, st, d in display]
        statuses = [st for _, st, _ in display]
        k = len(display)

        full_row = (k == cols and k > 1) or (not is_last and k > 1)
        body = Text()
        if full_row:
            labels_w = sum(lbl.cell_len for lbl in labels)
            gaps = k - 1
            total_arrow_w = max(gaps * 5, body_target - labels_w)
            base_w, rem = divmod(total_arrow_w, gaps)
            for j, lbl in enumerate(labels):
                body.append_text(lbl)
                if j < gaps:
                    arr_w = base_w + (1 if j < rem else 0)
                    target_st = statuses[j + 1] if is_even else statuses[j]
                    body.append_text(
                        _arrow("right" if is_even else "left", arr_w, _track_style(target_st))
                    )
        else:
            for j, lbl in enumerate(labels):
                body.append_text(lbl)
                if j < k - 1:
                    target_st = statuses[j + 1] if is_even else statuses[j]
                    body.append_text(
                        _arrow("right" if is_even else "left", 6, _track_style(target_st))
                    )

        entry_style = _track_style(chunk[0][1])
        next_row_style = _track_style(chunks[row_idx + 1][0][1]) if not is_last else "dim"

        line = Text()
        if is_even:
            if row_idx == 0:
                line.append("      ")
            else:
                line.append(" " + BL + H * 2 + ARROW_R + " ", style=entry_style)
            line.append_text(body)
            if not is_last:
                cur_col = 6 + body.cell_len
                dashes = max(1, right_rail - cur_col - 1)
                line.append(" " + H * dashes + TR, style=next_row_style)
        else:
            if is_last and k < cols:
                pad_left = max(0, right_rail - 4 - body.cell_len)
                line.append(" " * pad_left)
                line.append_text(body)
                line.append(" " + ARROW_L + H * 2 + BR, style=entry_style)
            else:
                if is_last:
                    line.append("      ")
                else:
                    line.append(" " + TL + H * 3 + " ", style=next_row_style)
                line.append_text(body)
                extra_right = max(0, body_target - body.cell_len)
                line.append(" " + ARROW_L + H * (2 + extra_right) + BR, style=entry_style)

        out.append_text(line)

        if not is_last:
            out.append("\n")
            if is_even:
                out.append(" " * right_rail + V, style=next_row_style)
            else:
                out.append(" " + V, style=next_row_style)
            out.append("\n")

    legend = Text("\n\n  ")
    legend.append(f"{DOT} passed (dim)", style="dim")
    legend.append("    ")
    legend.append(f"{NOW} current", style="bold yellow")
    legend.append("    ")
    legend.append(f"{OPEN} upcoming", style="bold bright_cyan")
    legend.append("    ")
    legend.append(f"{DEST} destination", style="bold bright_cyan")
    out.append_text(legend)

    return out


def _find_current(stations, cur_code):
    current = None
    nxt = None
    found = False
    for s in stations:
        code = s.get("station_code") or ""
        if not code:
            continue
        if cur_code and not found and code == cur_code:
            current = s
            found = True
        elif found and nxt is None:
            nxt = s
            break
    return current, nxt


def _formation_station(result):
    """Station whose marshalled formation applies at the current journey state."""
    stations = result.get("stations") or []
    cur = str(result.get("current_station_code") or "")
    if cur:
        return cur
    st = result.get("train_status") or ""
    if st == "yet_to_start" and stations:
        return str(stations[0].get("station_code") or "")
    if st == "reached_destination" and stations:
        return str(stations[-1].get("station_code") or "")
    return ""


def _format_train_name(name):
    cleaned = name.strip().upper()
    for sep in (" - ", " \u2013 ", " \u2014 "):
        if sep in cleaned:
            return cleaned.replace(sep, f" {ROUTE_ARROW} ")
    return cleaned


def _status_badge(train_status, delay):
    badge = Text()
    if train_status == "cancelled":
        label, style = "CANCELLED", "bold red"
    elif train_status == "terminated":
        label, style = "TERMINATED", "bold yellow"
    elif train_status == "yet_to_start":
        label, style = "YET TO START", "bold bright_cyan"
    elif train_status == "reached_destination":
        label, style = "ARRIVED", "bold green"
    elif delay > 0:
        label, style = "RUNNING", "bold yellow"
    else:
        label, style = "RUNNING", "bold green"

    badge.append("[ ", style="dim white")
    badge.append("STATUS: ", style="white")
    badge.append(label, style=style)
    badge.append(" ]", style="dim white")
    return badge


def _progress_bar(pct, bar_width=18):
    filled = round(bar_width * pct / 100)
    bar = Text()
    bar.append("[", style="dim white")
    bar.append("\u2588" * filled, style="bold bright_white")
    bar.append("." * (bar_width - filled), style="dim")
    bar.append("] ", style="dim white")
    bar.append(f"{pct}% Covered", style="white")
    return bar


def _join_left_right(left, right, width):
    line = Text("  ")
    line.append_text(left)
    gap = width - 4 - left.cell_len - right.cell_len
    if gap >= 2:
        line.append(" " * gap)
        line.append_text(right)
    else:
        line.append("\n  ")
        line.append_text(right)
    return line


def _at_line(current, train_status):
    name, code = _station_name(current)
    arr = _clock(current.get("actual_arrival")) or _clock(current.get("scheduled_arrival"))
    dep = _clock(current.get("actual_departure")) or _clock(current.get("scheduled_departure"))

    line = Text("  ")
    if train_status == "yet_to_start":
        line.append("Departs ", style="white")
        line.append(f"{name.upper()} ({code})", style="bold yellow")
        if dep:
            line.append(f"   SCH {dep}", style="bright_white")
        return line

    if train_status == "reached_destination":
        line.append("Arrived at ", style="white")
        line.append(f"{name.upper()} ({code})", style="bold green")
        if arr:
            line.append(f"   ARR {arr}", style="bright_white")
        return line

    bits = []
    if arr:
        bits.append(f"ARR {arr}")
    if dep:
        bits.append(f"DEP {dep}")
    line.append("At ", style="white")
    line.append(f"{name.upper()} ({code})", style="bold yellow")
    if bits:
        line.append("   " + " \u00b7 ".join(bits), style="bright_white")
    return line


def _telemetry_line(nxt, delay, pct, train_status, width):
    left = Text()
    if nxt and train_status != "reached_destination":
        name, code = _station_name(nxt)
        sch = _clock(nxt.get("scheduled_arrival"))
        left.append("Next Stop: ", style="white")
        left.append(f"{name.upper()} ({code})", style="bold yellow")
        if sch:
            left.append(f"   SCH {sch}", style="bright_white")
        left.append("   ")

    if train_status not in ("cancelled", "yet_to_start"):
        if delay > 0:
            left.append("[ ", style="dim red")
            left.append(f"{WARN} ", style="bold yellow")
            left.append(f"+{delay} min DELAY", style="bold red")
            left.append(" ]", style="dim red")
        else:
            left.append("[ ", style="dim green")
            left.append("ON TIME", style="bold green")
            left.append(" ]", style="dim green")

    prog = _progress_bar(pct)
    return _join_left_right(left, prog, width)


def _print_panel(body, border="cyan"):
    title = Text(f" {DEST} INDIAN RAILWAYS - LIVE TRAIN STATUS {DEST} ", style="bold bright_cyan")
    _rich_console.print(Panel(
        body,
        box=ROUNDED,
        title=title,
        border_style=border,
        expand=True,
        padding=(0, 1),
    ))


def print_status_result(result, coach_data=None, selected_coach=""):
    if "error" in result:
        body = Text(result["error"], style="bold red")
        if result.get("train_name"):
            body.append("\nTrain: {} ({})".format(
                result["train_name"], result.get("train_number", "")
            ))
        _print_panel(body, border="red")
        return

    num = str(result.get("train_number", "") or "")
    tn = result.get("train_name", "") or ""
    dt = str(result.get("date", "") or "")
    st = result.get("train_status", "") or ""
    stations = result.get("stations") or []
    cur = result.get("current_station_code", "") or ""
    width = _panel_inner()

    if st == "reached_destination" and stations and not cur:
        cur = stations[-1].get("station_code", "") or ""

    current, nxt = _find_current(stations, cur)
    if st == "yet_to_start" and stations:
        current = stations[0]
        nxt = stations[1] if len(stations) > 1 else None
    elif st == "reached_destination" and stations:
        current = stations[-1]
        nxt = None

    delay = (nxt.get("delay_arrival") or 0) if nxt else 0
    if not delay:
        delay = _overall_delay(stations)
    pct = _calc_progress(stations, cur, st)

    header_left = Text()
    header_left.append(f"[{num}]", style="bold bright_cyan")
    header_left.append(" " + _format_train_name(tn), style="bold yellow")

    header_right = Text()
    if dt:
        header_right.append("[ ", style="dim white")
        header_right.append("DATE: ", style="white")
        header_right.append(dt, style="bold yellow")
        header_right.append(" ]  ", style="dim white")
    header_right.append_text(_status_badge(st, delay))

    body = Text()
    body.append_text(_join_left_right(header_left, header_right, width))

    if current:
        body.append("\n")
        body.append_text(_at_line(current, st))

    body.append("\n")
    body.append_text(_telemetry_line(nxt, delay, pct, st, width))

    if coach_data and not coach_data.get("error"):
        body.append("\n\n")
        body.append_text(Text(f"Coach rake (from {coach_data.get('formation_station') or cur}):", style="dim"))
        for _line in rake_lines(coach_data, selected_coach):
            body.append("\n")
            body.append_text(_line)

    if stations:
        body.append("\n\n")
        route_cur = None if st == "yet_to_start" else cur
        body.append_text(route_strip(stations, route_cur, width))

    _print_panel(body, border="red" if st == "cancelled" else "cyan")


def live_status_loop(ls, tnum, start_day=0, coach_code="", coach_fetcher=None):
    import time
    from src.services.banner import clear_screen
    try:
        while True:
            result = ls.get_status(tnum, start_day=start_day)
            clear_screen()
            coach_data = None
            if coach_fetcher and result and "error" not in result:
                try:
                    coach_data = coach_fetcher(result)
                except Exception:
                    coach_data = None
            print_status_result(result, coach_data=coach_data, selected_coach=coach_code)
            _rich_console.print(Text("  refreshing every 60s \u00b7 Ctrl+C to stop", style="dim"))
            time.sleep(60)
    except KeyboardInterrupt:
        print()