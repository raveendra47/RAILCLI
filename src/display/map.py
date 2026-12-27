import math
import shutil

from rich.panel import Panel
from rich.text import Text

from src.services.ui import _rich_console

# Zone palette (matches railtools-web/map-view.js zone colours, extended for renamed zones)
ZONE_STYLES = {
    "CR": "#f97316", "ER": "#3b82f6", "ECR": "#14b8a6", "ECOR": "#06b6d4",
    "KR": "#a855f7", "NCR": "#ec4899", "NER": "#22c55e", "NFR": "#84cc16",
    "NR": "#eab308", "NWR": "#d946ef", "SCR": "#ef4444", "SCOR": "#f87171",
    "SECR": "#b45309", "SER": "#6366f1", "SR": "#10b981", "SWR": "#f59e0b",
    "WCR": "#0ea5e9", "WR": "#fb7185", "BR": "#94a3b8",
}

DIR_GLYPHS = {"h": "─", "v": "│", "d1": "╲", "d2": "╱"}


def _projector(bounds, cols, rows):
    min_lon, max_lon = bounds["min_lon"], bounds["max_lon"]
    min_lat, max_lat = bounds["min_lat"], bounds["max_lat"]
    mean_lat = (min_lat + max_lat) / 2.0
    cos_lat = max(0.2, math.cos(math.radians(mean_lat)))
    lon_span = max(0.01, (max_lon - min_lon) * cos_lat)
    lat_span = max(0.01, max_lat - min_lat)
    scale = min(cols / lon_span, 2.0 * rows / lat_span)
    grid_cols = max(10, int(lon_span * scale))
    grid_rows = max(8, int(lat_span * scale / 2.0))

    def project(lat, lon):
        x = int((lon - min_lon) * cos_lat * scale)
        y = int((max_lat - lat) * scale / 2.0)
        return (min(max(x, 0), grid_cols - 1), min(max(y, 0), grid_rows - 1))

    return project, grid_cols, grid_rows, cos_lat


def render_map_text(result, width=None, height=None, mode="auto", centre_code=None):
    nodes = {n["code"]: n for n in result.get("nodes", [])}
    edges = [tuple(e) for e in result.get("edges", [])]
    highlight = list(result.get("highlight") or [])
    hl_set = set(highlight)
    hl_edges = {tuple(sorted(p)) for p in zip(highlight, highlight[1:])}
    bounds = result.get("bounds") or {}

    term_w, term_h = shutil.get_terminal_size((120, 40))
    avail_w = width or min(term_w, 180)
    avail_h = height or max(12, min(term_h - 6, 60))
    project, cols, rows, cos_lat = _projector(bounds, avail_w, avail_h)

    detail = mode == "detail" or (mode == "auto" and (len(nodes) <= 500 or centre_code is not None))

    # rasterize edges
    cells = {}  # (x,y) -> [set(dirs), count, hl, zone]
    pos = {}
    for code, n in nodes.items():
        pos[code] = project(n["lat"], n["lon"])
    for a, b in edges:
        if a not in pos or b not in pos:
            continue
        x1, y1 = pos[a]
        x2, y2 = pos[b]
        dx, dy = x2 - x1, y2 - y1
        if dx == 0 and dy == 0:
            direction = "h"
        elif dy == 0:
            direction = "h"
        elif dx == 0:
            direction = "v"
        elif dx * dy > 0:
            direction = "d1"
        else:
            direction = "d2"
        steps = max(abs(dx), abs(dy)) * 2 + 1
        is_hl = tuple(sorted((a, b))) in hl_edges
        zone = (nodes[a].get("zone") or "").upper()
        for i in range(steps):
            t = i / (steps - 1) if steps > 1 else 0.0
            cx = round(x1 + dx * t)
            cy = round(y1 + dy * t)
            cell = cells.setdefault((cx, cy), [set(), 0, False, zone])
            cell[0].add(direction)
            cell[1] += 1
            cell[2] = cell[2] or is_hl

    single_zone = len({n["zone"] for n in nodes.values() if n.get("zone")}) <= 1

    def edge_style(zone, is_hl):
        if is_hl:
            return "bold yellow"
        if single_zone:
            return "dim white"
        hexcol = ZONE_STYLES.get(zone)
        return f"dim {hexcol}" if hexcol else "dim white"

    # labels (detail mode): centre/highlight endpoints first, then busiest stations
    labels = {}  # (x,y) -> (text, style)
    label_cells = set()
    if detail:
        priority = []
        if centre_code and centre_code in pos:
            priority.append(centre_code)
        if highlight:
            priority += [highlight[0], highlight[-1]]
        rest = sorted((c for c in nodes if c not in priority),
                      key=lambda c: -(nodes[c].get("trains_passing") or 0))
        for code in priority + rest:
            if code not in pos:
                continue
            x, y = pos[code]
            lx = x + 2
            if lx + len(code) > cols:
                lx = max(0, x - 1 - len(code))
            cells_needed = [(lx + i, y) for i in range(len(code))]
            if any(c in label_cells or c in pos.values() for c in cells_needed):
                continue
            if any(not (0 <= cx < cols) for cx, _ in cells_needed):
                continue
            labels[(lx, y)] = (code, "bold yellow" if code in hl_set or code == centre_code else "white")
            label_cells.update(cells_needed)

    node_at = {}
    for code, p in pos.items():
        # Overview: only junctions get glyphs (density chars carry the rest).
        # Detail: every station gets a glyph. Busiest station wins a shared cell.
        if not detail and code not in hl_set and code != centre_code and (nodes[code].get("trains_passing") or 0) < 50:
            continue
        cur = node_at.get(p)
        if cur is None or (nodes[code].get("trains_passing") or 0) > (nodes[cur].get("trains_passing") or 0):
            node_at[p] = code

    text = Text()
    for y in range(rows):
        x = 0
        while x < cols:
            if (x, y) in labels:
                label, style = labels[(x, y)]
                text.append(label, style=style)
                x += len(label)
                continue
            cell = cells.get((x, y))
            code = node_at.get((x, y))
            if code is not None:
                if code == centre_code:
                    text.append("◎", style="bold yellow")
                elif code in hl_set:
                    text.append("●", style="bold yellow")
                elif (nodes[code].get("trains_passing") or 0) >= 50:
                    z = (nodes[code].get("zone") or "").upper()
                    text.append("●", style=ZONE_STYLES.get(z, "white") if not single_zone else "white")
                else:
                    text.append("•", style="dim white")
            elif cell is None:
                text.append(" ")
            else:
                dirs, count, is_hl, zone = cell
                style = edge_style(zone, is_hl)
                if detail:
                    glyph = DIR_GLYPHS.get(next(iter(dirs)), "·") if len(dirs) == 1 else "┼"
                    text.append(glyph, style=style)
                else:
                    if is_hl:
                        glyph = "▓"
                    else:
                        glyph = "·" if count < 2 else "░" if count < 4 else "▒" if count < 7 else "▓" if count < 10 else "█"
                    text.append(glyph, style=style)
            x += 1
        if y < rows - 1:
            text.append("\n")
    return text, cols, rows


def print_map(result, title="Indian Railways Network", width=None, height=None, mode="auto", centre_code=None):
    text, cols, rows = render_map_text(result, width=width, height=height, mode=mode, centre_code=centre_code)
    nodes = result.get("nodes", [])
    zones_present = sorted({n["zone"] for n in nodes if n.get("zone")})
    bounds = result.get("bounds") or {}
    lon_span = bounds.get("max_lon", 0) - bounds.get("min_lon", 0)
    mean_lat = (bounds.get("min_lat", 0) + bounds.get("max_lat", 0)) / 2.0
    km_per_cell = (lon_span / cols) * 111.32 * math.cos(math.radians(mean_lat)) if cols else 0
    footer_lines = [
        f"● junction   • station   ─ rail line   ({result.get('node_count', len(nodes))} stations · {result.get('edge_count', 0)} segments)",
        f"1 cell ≈ {km_per_cell:.0f} km   ·   {mode if mode != 'auto' else 'auto'} render {cols}×{rows}",
    ]
    if result.get("highlight"):
        footer_lines.append(f"Highlighted route: {' → '.join(result['highlight'][:2])} … ({len(result['highlight'])} stations)")
    if len(zones_present) > 1:
        footer_lines.append("Zones: " + "  ".join(zones_present))
    body = Text()
    body.append_text(text)
    body.append("\n" + "\n".join(footer_lines), style="dim")
    _rich_console.print(Panel(body, title=title, expand=False))
