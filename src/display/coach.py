"""Terminal rake + platform-marker view for RAILCLI coach positions."""

import csv
import json
from pathlib import Path

from rich.box import ROUNDED
from rich.panel import Panel
from rich.text import Text

from src.paths import PROJECT_ROOT
from src.services.platform_layout import get_platform_layout
from src.services.ui import _rich_console

_COORDS = None
_FC = None


# ── Existing train-direction support ────────────────────────────────────────

def _coord_map() -> dict:
    """Load station coordinates used to estimate the train's compass direction."""
    global _COORDS
    if _COORDS is not None:
        return _COORDS

    _COORDS = {}
    master = Path(PROJECT_ROOT) / "data" / "processed" / "station_data_master.csv"
    if master.exists():
        try:
            with open(master, encoding="utf-8-sig", newline="") as fh:
                for row in csv.DictReader(fh):
                    try:
                        code = row["code"].strip().upper()
                        _COORDS[code] = (float(row["longitude"]), float(row["latitude"]))
                    except (ValueError, KeyError, TypeError, AttributeError):
                        continue
        except OSError:
            pass

    enrichment = Path(PROJECT_ROOT) / "data" / "reference" / "station_enrichment.json"
    if enrichment.exists():
        try:
            raw = json.loads(enrichment.read_text(encoding="utf-8"))
            for code, value in raw.items():
                if isinstance(value, dict) and value.get("lat") is not None and value.get("lng") is not None:
                    _COORDS.setdefault(str(code).upper(), (float(value["lng"]), float(value["lat"])))
        except (OSError, ValueError, TypeError):
            pass
    return _COORDS


def engine_direction(train_number: str, station_code: str) -> str:
    """Estimate EAST/WEST from the next scheduled station's longitude."""
    global _FC
    code = str(station_code or "").strip().upper()
    if not code:
        return ""

    try:
        if _FC is None:
            from src.services.fare import get_fare_calculator
            _FC = get_fare_calculator()
        train_data, _category = _FC.find_train(str(train_number))
    except Exception:
        return ""

    route = (train_data or {}).get("route") or []
    codes = [str(stop.get("station_code") or "").upper() for stop in route if isinstance(stop, dict)]
    if code not in codes:
        return ""

    index = codes.index(code)
    coords = _coord_map()
    if code not in coords:
        return ""

    # Direction of travel: scan forward for the first station with a clear
    # longitude change (immediate neighbours are often only a few km away);
    # at the terminus, scan backward and invert (direction of arrival).
    for nxt in codes[index + 1:]:
        if nxt in coords:
            delta = coords[nxt][0] - coords[code][0]
            if delta > 0.05:
                return "EAST"
            if delta < -0.05:
                return "WEST"
    for prv in reversed(codes[:index]):
        if prv in coords:
            delta = coords[code][0] - coords[prv][0]
            if delta > 0.05:
                return "EAST"
            if delta < -0.05:
                return "WEST"
    return ""


# ── Coach and platform helpers ──────────────────────────────────────────────

def _zone_spans(kinds: list[str]) -> list[tuple[int, int, str]]:
    """Return approximate front/middle/rear class zones from coach categories."""
    count = len(kinds)
    if not count:
        return []

    front_end = next(
        (i for i, kind in enumerate(kinds) if kind in ("pantry", "ac1", "ac2", "ac3", "chair")),
        count,
    )
    last_mid = max(
        (i for i, kind in enumerate(kinds) if kind in ("ac3", "chair")),
        default=front_end - 1,
    )
    rear_start = next(
        (i for i in range(max(front_end, last_mid + 1), count) if kinds[i] in ("ac1", "ac2")),
        count,
    )

    spans = []
    if front_end > 0:
        spans.append((0, front_end, "Front Zone (Gen/Sleeper)"))
    if rear_start > front_end:
        spans.append((front_end, rear_start, "Middle (Pantry/AC)"))
    if rear_start < count:
        spans.append((rear_start, count, "Rear Zone (2A/1A/SLR)"))
    return spans


def _terminal_content_width() -> int:
    """Leave room for the outer panel border and its padding."""
    try:
        width = int(_rich_console.width or 100)
    except (TypeError, ValueError):
        width = 100
    return max(36, width - 8)


def _pack_tokens(items: list[dict], max_width: int, separator: str) -> list[list[dict]]:
    """Pack display tokens into rows without splitting a coach or marker."""
    rows = []
    current = []
    used = 0

    for item in items:
        token_width = len(item["label"])
        extra = token_width + (len(separator) if current else 0)
        if current and used + extra > max_width:
            rows.append(current)
            current = []
            used = 0
            extra = token_width
        current.append(item)
        used += extra

    if current:
        rows.append(current)
    return rows


def _token_rows(items: list[dict], max_width: int, separator: str) -> list[tuple[Text, list[dict]]]:
    """Build rich-styled rows from coach or platform marker tokens."""
    rendered = []
    for group in _pack_tokens(items, max_width, separator):
        line = Text()
        for index, item in enumerate(group):
            if index:
                line.append(separator, style="dim #718096")
            style = item.get("style") or "#cbd5e1"
            line.append(item["label"], style=style)
        rendered.append((line, group))
    return rendered


def _format_distance(value) -> str:
    if value is None:
        return ""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return ""
    return f"{int(number)}m" if number.is_integer() else f"{number:g}m"


def _rake_units(data: dict, selected_code: str = "") -> tuple[list[dict], dict | None]:
    coaches = list(data.get("coaches") or [])
    selected = str(selected_code or "").strip().upper()
    selected_coach = next(
        (coach for coach in coaches if str(coach.get("code") or "").upper() == selected), None,
    ) if selected else None
    units = []
    if data.get("front_loco"):
        units.append({"label": "[LOCO]", "coach": None, "style": "bold #94a3b8", "code": "LOCO", "selected": False})
    for coach in coaches:
        code = str(coach.get("code") or "?").upper()
        is_selected = bool(selected_coach and coach is selected_coach)
        units.append({
            "label": f"[★ {code} ★]" if is_selected else f"[{code}]",
            "coach": coach,
            "style": "bold black on bright_cyan" if is_selected else "#cbd5e1",
            "code": code,
            "selected": is_selected,
        })
    if data.get("rear_loco"):
        units.append({"label": "[LOCO]", "coach": None, "style": "bold #94a3b8", "code": "LOCO", "selected": False})
    return units, selected_coach


def rake_tokens(data: dict, selected_code: str = "", max_width: int | None = None) -> list[list[dict]]:
    """Packed rake rows of token dicts (label/code/selected/coach) for renderers."""
    if max_width is None:
        max_width = _terminal_content_width()
    units, _sel = _rake_units(data, selected_code)
    return _pack_tokens(units, max_width, "=")


def rake_lines(data: dict, selected_code: str = "") -> list[Text]:
    """Styled rake-strip lines (engine to guard) with optional selected coach."""
    units, selected_coach = _rake_units(data, selected_code)
    max_width = _terminal_content_width()
    lines: list[Text] = []
    for row, group in _token_rows(units, max_width, "="):
        lines.append(row)
        selected_index = next(
            (i for i, item in enumerate(group) if item.get("coach") is selected_coach and selected_coach is not None),
            None,
        )
        if selected_index is not None:
            center = sum(len(item["label"]) + 1 for item in group[:selected_index]) + len(group[selected_index]["label"]) // 2
            helper = f"← YOU ARE HERE · {selected_coach.get('code')} · {selected_coach.get('label') or selected_coach.get('chip') or 'Coach'}"
            start = min(center, max(0, max_width - len(helper)))
            pointer = Text(" " * start)
            pointer.append(helper, style="bold bright_cyan")
            lines.append(pointer)
    return lines


def _compose_lines(data: dict, selected_code: str = "") -> list[Text]:
    """Compose the screenshot-style display as styled Rich text lines."""
    max_width = _terminal_content_width()
    coaches = list(data.get("coaches") or [])
    station = str(data.get("formation_station") or "").strip().upper()
    platform = str(data.get("platform") or "").strip()
    selected = str(selected_code or "").strip().upper()

    selected_coach = next(
        (coach for coach in coaches if str(coach.get("code") or "").upper() == selected),
        None,
    ) if selected else None

    lines: list[Text] = []

    # Command prompt line, matching the reference mockup.
    command = Text()
    command.append("$ ", style="bold #94a3b8")
    command.append(f"railcli coach {data.get('train_number') or ''} --rake", style="bold #e2e8f0")
    lines.append(command)
    lines.append(Text("", style="dim"))

    # Train metadata line.
    train_number = str(data.get("train_number") or "").strip()
    train_name = str(data.get("train_name") or "").strip().upper()
    coach_count = int(data.get("coach_count") or len(coaches))
    metadata = Text()
    metadata.append(f"Train: {train_number} {train_name}".strip(), style="#e2e8f0")
    if platform:
        metadata.append(f" | Platform: {platform}", style="#cbd5e1")
        if station:
            metadata.append(f" ({station})", style="dim")
    elif station:
        metadata.append(f" | Station: {station}", style="#cbd5e1")
    metadata.append(f" | Length: {coach_count} Coaches", style="#cbd5e1")

    direction = engine_direction(train_number, station) if station else ""
    if direction:
        arrow = "⟶" if direction == "EAST" else "⟵"
        metadata.append(f" | Direction: {arrow} {direction} [ENGINE FRONT]", style="bold #94a3b8")
    else:
        metadata.append(" | Direction: unavailable", style="dim")
    lines.append(metadata)
    lines.append(Text("", style="dim"))

    if selected and selected_coach is None:
        warning = Text()
        warning.append(f"Warning: coach {selected} is not in this formation", style="bold yellow")
        lines.append(warning)

    # Horizontal engine-to-guard rake.
    _rake = rake_lines(data, selected)
    if _rake:
        lines.append(Text("HORIZONTAL RAKE · ENGINE TO GUARD", style="bold #7dd3fc"))
        lines.extend(_rake)

    # Platform marker map. Without verified platform geometry, markers are
    # explicitly labelled as coach-order references, not physical FOB markers.
    if coaches:
        lines.append(Text("", style="dim"))
        if platform:
            platform_title = f"PLATFORM {platform}"
        else:
            platform_title = "PLATFORM / COACH MARKERS"
        if station:
            platform_title += f" ({station})"
        lines.append(Text(platform_title, style="bold #7dd3fc"))

        layout = get_platform_layout(station, platform) if station and platform else None
        if layout:
            marker_count = layout["marker_count"]
            wait_point = (layout.get("coach_wait_points") or {}).get(selected) if selected else None
            selected_marker = wait_point.get("marker") if wait_point else None
            marker_subtitle = "Verified platform marker positions"
        else:
            marker_count = max(len(coaches), int(data.get("coach_count") or 0))
            wait_point = None
            selected_marker = int(selected_coach.get("position") or 0) if selected_coach else None
            marker_subtitle = "Coach-order reference only · physical platform markers not verified"

        markers = []
        for marker_number in range(1, marker_count + 1):
            is_selected_marker = selected_marker == marker_number
            markers.append({
                "label": f"[{marker_number}]",
                "style": "bold black on bright_cyan" if is_selected_marker else "#cbd5e1",
            })
        marker_rows = _token_rows(markers, max_width, "─")
        for row_idx, (marker_row, _group) in enumerate(marker_rows):
            decorated = Text()
            if row_idx == 0:
                decorated.append("┌─", style="dim #718096")
            decorated.append_text(marker_row)
            if row_idx == len(marker_rows) - 1:
                decorated.append("─┐", style="dim #718096")
            lines.append(decorated)

        spans = _zone_spans([c.get("kind", "general") for c in coaches])
        if spans and len(marker_rows) == 1:
            zone_line = Text()
            for span_idx, (s, e, label) in enumerate(spans):
                segw = sum(len(f"[{m}]") + 1 for m in range(s + 1, e + 1)) - 1
                txt = f"← {label} →" if segw >= len(label) + 4 else label[:segw]
                left_pad = max(0, (segw - len(txt)) // 2)
                right_pad = max(0, segw - len(txt) - left_pad)
                zone_line.append(" " * left_pad + txt + " " * right_pad, style="dim #94a3b8")
                if span_idx < len(spans) - 1:
                    zone_line.append("|", style="dim")
            lines.append(zone_line)
        elif spans:
            zone_line = Text("← ", style="dim")
            zone_line.append(" | ".join(label for _s, _e, label in spans), style="dim #94a3b8")
            zone_line.append(" →", style="dim")
            lines.append(zone_line)
        lines.append(Text(marker_subtitle, style="dim italic"))

        # FOB + boarding point row. Both are shown only from a verified layout.
        lines.append(Text("", style="dim"))
        fob = layout.get("fob_stairs") if layout else None
        if fob:
            fob_text = f"[▲ {fob['name']}: Marker #{fob['marker']}]"
            fob_style = "bold #cbd5e1"
        else:
            fob_text = "[▲ Main FOB Stairs: Not mapped]"
            fob_style = "yellow"

        if wait_point:
            wait_text = f"[▲ Wait Here: Marker #{wait_point['marker']} for Coach {selected}]"
            wait_style = "bold bright_cyan"
        elif selected_coach:
            wait_text = f"[▲ Wait Here: Not verified for Coach {selected}]"
            wait_style = "yellow"
        else:
            wait_text = "[▲ Select a coach to show its waiting marker]"
            wait_style = "dim"

        guide_line = Text()
        guide_line.append(fob_text, style=fob_style)
        gap = max(3, max_width - len(fob_text) - len(wait_text))
        if len(fob_text) + gap + len(wait_text) <= max_width:
            guide_line.append(" " * gap)
            guide_line.append(wait_text, style=wait_style)
            lines.append(guide_line)
        else:
            lines.append(guide_line)
            lines.append(Text(wait_text, style=wait_style))

        # Bottom boarding summary.
        lines.append(Text("─" * min(max_width, 100), style="dim #475569"))
        summary = Text()
        if selected_coach:
            position = selected_coach.get("position")
            try:
                from_engine = int(position) + (1 if data.get("front_loco") else 0)
            except (TypeError, ValueError):
                from_engine = position
            summary.append(f"Coach #{from_engine} from Engine", style="bold #e2e8f0")
        else:
            summary.append("Coach position: select with --coach CODE", style="bold #e2e8f0")

        if wait_point and wait_point.get("distance_m") is not None:
            distance = _format_distance(wait_point["distance_m"])
            direction_text = wait_point.get("direction") or ""
            summary.append(f" | Distance from Stairs: {distance}", style="#cbd5e1")
            if direction_text:
                summary.append(f" {direction_text.title()}", style="#cbd5e1")
        else:
            summary.append(" | Distance from Stairs: unavailable", style="dim")

        if selected_coach:
            summary.append(f' | Boarding display: "{selected_coach.get("code", selected)}"', style="bold bright_cyan")
        lines.append(summary)

    if station:
        source_line = Text(f"Formation as marshalled from {station} · Source: {data.get('source') or 'RailRadar'}", style="dim")
        lines.append(source_line)

    return lines


def coach_lines(data: dict, selected_code: str = "") -> list[str]:
    """Return plain-text lines (kept for compatibility with existing callers)."""
    if data.get("error"):
        return [str(data["error"])]
    return [line.plain for line in _compose_lines(data, selected_code)]


def print_coach_result(data: dict, selected_code: str = "") -> None:
    """Print the screenshot-style coach and platform view."""
    if data.get("error"):
        _rich_console.print(
            Panel(
                Text(str(data["error"]), style="bold red"),
                title="COACH POSITION UNAVAILABLE",
                title_align="left",
                border_style="red",
                box=ROUNDED,
                expand=True,
            )
        )
        return

    body = Text()
    for index, line in enumerate(_compose_lines(data, selected_code)):
        if index:
            body.append("\n")
        body.append_text(line)

    title = Text()
    title.append("● ", style="bold #ff5f57")
    title.append("● ", style="bold #febc2e")
    title.append("●  ", style="bold #28c840")
    title.append("1. HORIZONTAL RAKE & PLATFORM MARKER VIEW", style="bold #e2e8f0")

    _rich_console.print(
        Panel(
            body,
            title=title,
            title_align="left",
            border_style="#475569",
            box=ROUNDED,
            padding=(0, 1),
            expand=True,
        )
    )
