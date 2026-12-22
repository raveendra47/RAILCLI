"""Terminal rake + platform coach-position view (mirrors the web strip)."""

import csv
import json
from pathlib import Path

from rich.box import HEAVY
from rich.panel import Panel
from rich.text import Text

from src.paths import PROJECT_ROOT
from src.services.ui import _rich_console

_COORDS = None
_FC = None


def _coord_map() -> dict:
    global _COORDS
    if _COORDS is not None:
        return _COORDS
    _COORDS = {}
    master = Path(PROJECT_ROOT) / "data" / "processed" / "station_data_master.csv"
    if master.exists():
        try:
            with open(master, encoding="utf-8-sig") as fh:
                for r in csv.DictReader(fh):
                    try:
                        _COORDS[r["code"].strip().upper()] = (float(r["longitude"]), float(r["latitude"]))
                    except (ValueError, KeyError, TypeError):
                        continue
        except Exception:
            pass
    enr_path = Path(PROJECT_ROOT) / "data" / "reference" / "station_enrichment.json"
    if enr_path.exists():
        try:
            enr = json.loads(enr_path.read_text(encoding="utf-8"))
            for code, v in enr.items():
                if isinstance(v, dict) and v.get("lat") is not None and v.get("lng") is not None:
                    _COORDS.setdefault(str(code).upper(), (float(v["lng"]), float(v["lat"])))
        except Exception:
            pass
    return _COORDS


def engine_direction(train_number: str, station_code: str) -> str:
    """EAST/WEST the engine faces at a station, from next-stop longitude."""
    global _FC
    code = str(station_code or "").strip().upper()
    if not code:
        return ""
    try:
        if _FC is None:
            from src.services.fare import FareCalculator
            _FC = FareCalculator()
        train_data, _cat = _FC.find_train(str(train_number))
    except Exception:
        return ""
    route = (train_data or {}).get("route") or []
    codes = [str(s.get("station_code") or "").upper() for s in route if isinstance(s, dict)]
    if code not in codes:
        return ""
    i = codes.index(code)
    neighbour = codes[i + 1] if i + 1 < len(codes) else (codes[i - 1] if i else None)
    coords = _coord_map()
    if not neighbour or code not in coords or neighbour not in coords:
        return ""
    dlon = coords[neighbour][0] - coords[code][0]
    if dlon > 0.05:
        return "EAST"
    if dlon < -0.05:
        return "WEST"
    return ""


def _zone_spans(kinds: list[str]) -> list[tuple[int, int, str]]:
    """(start, end_exclusive, label) front/middle/rear coach zones."""
    n = len(kinds)
    front_end = next((i for i, k in enumerate(kinds) if k in ("pantry", "ac1", "ac2", "ac3", "chair")), n)
    last_mid = max((i for i, k in enumerate(kinds) if k in ("ac3", "chair")), default=front_end - 1)
    rear_start = next((i for i in range(max(front_end, last_mid + 1), n) if kinds[i] in ("ac1", "ac2")), n)
    spans = []
    if front_end > 0:
        spans.append((0, front_end, "Front Zone (Gen/Sleeper)"))
    if rear_start > front_end:
        spans.append((front_end, rear_start, "Middle (Pantry/AC)"))
    if rear_start < n:
        spans.append((rear_start, n, "Rear Zone (2A/1A/SLR)"))
    return spans


def _chunk_boxes(boxes: list[str], joiner: str, max_w: int = 108) -> list[list[str]]:
    rows, cur, cur_len = [], [], 0
    for b in boxes:
        add = len(b) if not cur else len(joiner) + len(b)
        if cur and cur_len + add > max_w:
            rows.append(cur)
            cur, cur_len = [], 0
            add = len(b)
        cur.append(b)
        cur_len += add
    if cur:
        rows.append(cur)
    return rows


def coach_lines(data: dict, selected_code: str = "") -> list[str]:
    coaches = data.get("coaches") or []
    station = str(data.get("formation_station") or "").strip().upper()
    selected = str(selected_code or "").strip().upper()
    sel = next((c for c in coaches if c["code"] == selected), None) if selected else None

    header = f"Train: {data.get('train_number') or ''} {str(data.get('train_name') or '').upper()}".strip()
    platform = data.get("platform")
    if platform:
        header += f" | Platform: {platform} ({station})" if station else f" | Platform: {platform}"
    header += f" | Length: {data.get('coach_count', len(coaches))} Coaches"
    direction = engine_direction(data.get("train_number", ""), station) if station else ""
    if direction:
        arrow = "\u27f6" if direction == "EAST" else "\u27f5"
        header += f" | Direction: {arrow} {direction} [ENGINE FRONT]"
    lines = [header]
    if selected and sel is None:
        lines.append(f"Warning: coach {selected} is not in this formation")

    units = []
    if data.get("front_loco"):
        units.append(("LOCO", None))
    units += [(c["code"], c) for c in coaches]
    if data.get("rear_loco"):
        units.append(("LOCO", None))

    def box(label, coach):
        if coach is not None and sel is not None and coach is sel:
            return f"[\u25ca {label} \u25ca]"
        return f"[{label}]"

    for row in _chunk_boxes([box(label, c) for label, c in units], "="):
        row_str = "=".join(row)
        lines.append(row_str)
        if sel is not None and any(b == box(sel["code"], sel) for b in row):
            sel_box = box(sel["code"], sel)
            center = row_str.index(sel_box) + len(sel_box) // 2
            lines.append(" " * center + f"\u25b2 YOU ARE HERE (Coach {sel['code']}, {sel.get('label') or sel.get('chip') or ''})")

    if coaches:
        plat_header = f"Platform {platform}" if platform else "Coach positions"
        if station:
            plat_header += f" ({station})" if platform else f" at {station}"
        lines += ["", plat_header]
        markers = []
        for c in coaches:
            markers.append(f"[\u25ca{c['position']}\u25ca]" if sel is not None and c is sel else f"[{c['position']}]")
        for row in _chunk_boxes(markers, "-"):
            lines.append("-".join(row))
        spans = _zone_spans([c["kind"] for c in coaches])
        if spans:
            lines.append("\u25c0 " + " | ".join(label for _s, _e, label in spans) + " \u25b6")
        if sel is not None:
            from_engine = sel["position"] + (1 if data.get("front_loco") else 0)
            detail = f" | {sel['detail']}" if sel.get("detail") else ""
            lines.append(f"Coach #{from_engine} from Engine | {sel['code']} \u00b7 {sel.get('label') or sel.get('chip') or ''}{detail}")
    if station:
        lines.append(f"Formation as marshalled from {station} \u00b7 Source: RailRadar")
    return lines


def print_coach_result(data: dict, selected_code: str = "") -> None:
    if data.get("error"):
        _rich_console.print(Panel(Text(str(data["error"]), style="red"), title="COACH POSITION", box=HEAVY, expand=False))
        return
    lines = coach_lines(data, selected_code)
    _rich_console.print(Panel("\n".join(lines), title="COACH POSITION", box=HEAVY, expand=False))
