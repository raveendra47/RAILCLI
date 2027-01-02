import math
import os
import shutil
import sys

from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from src.paths import PROJECT_ROOT
from src.services.ui import _rich_console
from src.utils import load_json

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

    def project_raw(lat, lon):
        x = int((lon - min_lon) * cos_lat * scale)
        y = int((max_lat - lat) * scale / 2.0)
        return (x, y)

    def project(lat, lon):
        x, y = project_raw(lat, lon)
        return (min(max(x, 0), grid_cols - 1), min(max(y, 0), grid_rows - 1))

    return project, project_raw, grid_cols, grid_rows, cos_lat, scale, min_lon, max_lat


def _avail_size(width, height):
    term_w, term_h = shutil.get_terminal_size((120, 40))
    avail_w = width or min(term_w, 180)
    avail_h = height or max(12, min(term_h - 6, 60))
    return avail_w, avail_h


def _get_state_features():
    path = os.path.join(PROJECT_ROOT, "data", "reference", "india-states-simplified.geojson")
    data = load_json(path)
    return data.get("features", [])


def _point_in_ring(lon, lat, ring):
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if ((yi > lat) != (yj > lat)) and (lon < (xj - xi) * (lat - yi) / ((yj - yi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _point_in_polys(lon, lat, polys):
    """polys: list of polygons, each a list of rings (outer first)."""
    for poly in polys:
        if not poly:
            continue
        if _point_in_ring(lon, lat, poly[0]) and not any(_point_in_ring(lon, lat, r) for r in poly[1:]):
            return True
    return False


def _feature_polys(geom):
    if geom["type"] == "Polygon":
        return [geom["coordinates"]]
    if geom["type"] == "MultiPolygon":
        return geom["coordinates"]
    return []


# Rough Himalayan arc + Northeast hill belts (lon, lat), for the '#' mountain texture.
_HIMALAYA_POLY = [(73.0, 34.8), (76.0, 34.2), (79.0, 32.5), (82.0, 30.5), (85.0, 28.8),
                  (88.0, 28.0), (91.0, 28.2), (94.0, 29.0), (96.5, 29.5), (97.8, 29.0),
                  (97.8, 27.6), (95.0, 27.8), (92.0, 27.0), (89.0, 26.8), (86.0, 27.6),
                  (83.0, 29.2), (80.0, 30.8), (77.0, 32.2), (74.5, 33.2), (73.0, 34.0)]
_NE_HILLS_POLY = [(92.0, 26.5), (93.5, 27.5), (95.0, 29.3), (97.8, 29.0), (97.8, 26.5),
                  (97.0, 24.8), (95.8, 23.3), (94.8, 23.2), (93.8, 24.0), (92.8, 25.0), (92.0, 25.8)]
_MOUNTAIN_POLYS = [[_HIMALAYA_POLY], [_NE_HILLS_POLY]]

# (station code, display name, is_capital, label side) — markers styled like the reference image
_METROS = [
    ("NDLS", "New Delhi", True, "left"),
    ("MMCT", "Mumbai", False, "left"),
    ("HWH", "Kolkata", False, "right"),
    ("SC", "Hyderabad", False, "right"),
    ("SBC", "Bengaluru", False, "left", -1),
    ("MAS", "Chennai", False, "right"),
]

_ASCII_INK = "#e8e4d8"
_LEGEND_LINES = ["* National Capital", "o Major City", "# Mountain Ranges", ": Coastal/Plains", ". Coastline"]
_OUTLINE_LEGEND_LINES = ["* National Capital", "o Major City", ". National border", ": State border", "- Station"]


def _smooth_ring(ring, iterations=2):
    """Chaikin corner-cutting for closed rings -> curved borders from sparse points."""
    pts = [(float(p[0]), float(p[1])) for p in ring]
    if len(pts) > 1 and pts[0] == pts[-1]:
        pts = pts[:-1]
    if len(pts) < 3:
        return pts
    for _ in range(iterations):
        smoothed = []
        n = len(pts)
        for i in range(n):
            x1, y1 = pts[i]
            x2, y2 = pts[(i + 1) % n]
            smoothed.append((0.75 * x1 + 0.25 * x2, 0.75 * y1 + 0.25 * y2))
            smoothed.append((0.25 * x1 + 0.75 * x2, 0.25 * y1 + 0.75 * y2))
        pts = smoothed
    return pts


_STATE_CACHE = None


def _state_data():
    """(polys_with_bbox, smoothed_segments) from the states geojson, cached."""
    global _STATE_CACHE
    if _STATE_CACHE is None:
        feat_polys = []
        segments = []
        for feat in _get_state_features():
            polys = _feature_polys(feat.get("geometry") or {})
            if not polys:
                continue
            xs = [pt[0] for poly in polys for ring in poly for pt in ring]
            ys = [pt[1] for poly in polys for ring in poly for pt in ring]
            feat_polys.append(((min(xs), max(xs), min(ys), max(ys)), polys))
            for poly in polys:
                for ring in poly:
                    pts = _smooth_ring(ring)
                    for a, b in zip(pts, pts[1:] + pts[:1]):
                        segments.append((a, b))
        _STATE_CACHE = (feat_polys, segments)
    return _STATE_CACHE


def _in_land(lon, lat, feat_polys):
    for (x0, x1, y0, y1), polys in feat_polys:
        if x0 <= lon <= x1 and y0 <= lat <= y1 and _point_in_polys(lon, lat, polys):
            return True
    return False


def _boundary_cells(project_raw, segments, cols, rows):
    cells = set()
    for (lon1, lat1), (lon2, lat2) in segments:
        x1, y1 = project_raw(lat1, lon1)
        x2, y2 = project_raw(lat2, lon2)
        steps = max(abs(x2 - x1), abs(y2 - y1)) * 2 + 1
        for i in range(steps):
            t = i / (steps - 1) if steps > 1 else 0.0
            cx = round(x1 + (x2 - x1) * t)
            cy = round(y1 + (y2 - y1) * t)
            if 0 <= cx < cols and 0 <= cy < rows:
                cells.add((cx, cy))
    return cells


def _outer_cells(boundary_cells, land_grid, cols, rows):
    outer = set()
    for (x, y) in boundary_cells:
        if any(not (0 <= nx < cols and 0 <= ny < rows) or not land_grid[ny][nx]
               for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1))):
            outer.add((x, y))
    return outer


def _draw_metros(grid, pos, cols, rows):
    for metro in _METROS:
        code, name, is_cap, side = metro[:4]
        dy = metro[4] if len(metro) > 4 else 0
        if code not in pos:
            continue
        cx, cy = pos[code]
        label = f"[{code}] {name} ({'*' if is_cap else 'o'})"
        grid[cy][cx] = ("○", "bold white")
        ly = min(max(cy + dy, 0), rows - 1)
        if side == "left":
            lx = max(0, cx - len(label) - 2)
        else:
            lx = min(cols - len(label), cx + 2)
        if lx < 0:
            continue
        for i, ch in enumerate(label):
            if lx + i < cols:
                grid[ly][lx + i] = (ch, "white")


def _draw_north(grid, cols, rows):
    if rows >= 6 and cols >= 12:
        for dy, line in enumerate(("[N]", " ↑ ", " ┼ ", " │ ")):
            for i, ch in enumerate(line):
                if 1 + i < cols:
                    grid[dy][1 + i] = (ch, "white")


def _draw_legend(grid, cols, rows, lines_list):
    if rows >= 12 and cols >= 32:
        bw, bh = 24, 8
        x0, y0 = 0, rows - bh
        top = "┌─ LEGEND " + "─" * (bw - 11) + "┐"
        lines = [top] + ["│ " + s.ljust(bw - 3) + "│" for s in lines_list] + ["│" + " " * (bw - 2) + "│", "└" + "─" * (bw - 2) + "┘"]
        for dy, line in enumerate(lines[:bh]):
            for i, ch in enumerate(line[:bw]):
                grid[y0 + dy][x0 + i] = (ch, "white")


def _rasterize_edges(nodes, edges, pos, hl_edges):
    """Returns {(x,y): [dirs, edge_count, is_highlight, zone]}; count = distinct edges per cell."""
    cells = {}
    for ei, (a, b) in enumerate(edges):
        if a not in pos or b not in pos:
            continue
        x1, y1 = pos[a]
        x2, y2 = pos[b]
        dx, dy = x2 - x1, y2 - y1
        if dy == 0:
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
        seen = set()
        for i in range(steps):
            t = i / (steps - 1) if steps > 1 else 0.0
            cx = round(x1 + dx * t)
            cy = round(y1 + dy * t)
            if (cx, cy) in seen:
                continue
            seen.add((cx, cy))
            cell = cells.setdefault((cx, cy), [set(), 0, False, zone])
            cell[0].add(direction)
            cell[1] += 1
            cell[2] = cell[2] or is_hl
    return cells


def _render_ascii(result, width=None, height=None):
    nodes = {n["code"]: n for n in result.get("nodes", [])}
    edges = [tuple(e) for e in result.get("edges", [])]
    highlight = list(result.get("highlight") or [])
    hl_edges = {tuple(sorted(p)) for p in zip(highlight, highlight[1:])}
    bounds = dict(result.get("bounds") or {})
    # pad longitude so outside metro labels fit beside the landmass
    lon_span = bounds.get("max_lon", 97.0) - bounds.get("min_lon", 68.0)
    bounds["min_lon"] = bounds.get("min_lon", 68.0) - lon_span * 0.22
    bounds["max_lon"] = bounds.get("max_lon", 97.0) + lon_span * 0.22

    avail_w, avail_h = _avail_size(width, height)
    project, project_raw, cols, rows, cos_lat, scale, min_lon, max_lat = _projector(bounds, avail_w, avail_h)

    def cell_lonlat(x, y):
        return (min_lon + (x + 0.5) / (scale * cos_lat), max_lat - (y + 0.5) * 2.0 / scale)

    pos = {code: project(n["lat"], n["lon"]) for code, n in nodes.items()}
    cells = _rasterize_edges(nodes, edges, pos, hl_edges)

    _live = result.get("live") or {}
    _passed = set(_live.get("passed_codes") or []) if _live.get("source") == "live" else set()
    _passed_edges = [(highlight[i], highlight[i + 1]) for i in range(len(highlight) - 1)
                     if highlight[i] in _passed and highlight[i + 1] in _passed]
    _passed_cells = set(_rasterize_edges(nodes, _passed_edges, pos, set()).keys()) if _passed_edges else set()
    _marker_cell = project(_live["marker_lat"], _live["marker_lon"]) if _live.get("source") == "live" and _live.get("marker_lat") is not None else None

    # state boundaries (smoothed, dotted outline) + land polygons
    feat_polys, segments = _state_data()
    boundary_cells = _boundary_cells(project_raw, segments, cols, rows)

    def in_land(lon, lat):
        return _in_land(lon, lat, feat_polys)

    land_grid = [[False] * cols for _ in range(rows)]
    for y in range(rows):
        for x in range(cols):
            lon, lat = cell_lonlat(x, y)
            land_grid[y][x] = in_land(lon, lat)
    outer_cells = _outer_cells(boundary_cells, land_grid, cols, rows)

    # density thresholds from the actual count distribution (quantiles)
    _counts = sorted(c[1] for c in cells.values()) or [1]
    def _q(p):
        return _counts[min(len(_counts) - 1, int(p * len(_counts)))]
    _t_colon = max(1, _q(0.45))
    _t_plus = max(_t_colon, _q(0.72))
    _t_eq = max(_t_plus, _q(0.93))

    grid = [[(" ", None) for _ in range(cols)] for _ in range(rows)]
    for y in range(rows):
        for x in range(cols):
            lon, lat = cell_lonlat(x, y)
            land = land_grid[y][x]
            cell = cells.get((x, y))
            count = cell[1] if cell else 0
            is_hl = bool(cell and cell[2])
            if not land and (x, y) not in outer_cells and count == 0:
                continue
            if _point_in_polys(lon, lat, _MOUNTAIN_POLYS) and land:
                glyph, style = "#", _ASCII_INK
            elif (x, y) in outer_cells and count < 2 and not is_hl:
                glyph, style = ".", f"dim {_ASCII_INK}"
            elif count == 0:
                glyph, style = ("·", f"dim {_ASCII_INK}") if land else (".", f"dim {_ASCII_INK}")
            elif count <= _t_colon:
                glyph, style = ":", _ASCII_INK
            elif count <= _t_plus:
                glyph, style = "+", _ASCII_INK
            elif count <= _t_eq:
                glyph, style = "=", _ASCII_INK
            else:
                glyph, style = "%", _ASCII_INK
            if is_hl:
                style = "dim yellow" if (x, y) in _passed_cells else "bold yellow"
            grid[y][x] = (glyph, style)

    _draw_metros(grid, pos, cols, rows)

    # highlighted-route markers over the texture (after metros so origin/destination win their cells)
    if highlight:
        for idx, code in enumerate(highlight):
            if code not in pos:
                continue
            x, y = pos[code]
            if idx == 0:
                grid[y][x] = ("◎", "bold yellow")
            elif idx == len(highlight) - 1:
                grid[y][x] = ("⚑", "bold yellow")
            else:
                grid[y][x] = ("◆" if (nodes[code].get("trains_passing") or 0) >= 50 else "●", "bold yellow")
        # endpoints last: neighbouring stations sharing their cell must not overwrite them
        if len(highlight) > 1:
            if highlight[0] in pos:
                _x, _y = pos[highlight[0]]
                grid[_y][_x] = ("◎", "bold yellow")
            if highlight[-1] in pos:
                _x, _y = pos[highlight[-1]]
                grid[_y][_x] = ("⚑", "bold yellow")
    if _marker_cell is not None:
        _mx, _my = _marker_cell
        grid[_my][_mx] = ("◉", "bold yellow")
    _draw_north(grid, cols, rows)
    _draw_legend(grid, cols, rows, _LEGEND_LINES)

    text = Text()
    for y in range(rows):
        for ch, style in grid[y]:
            text.append(ch, style=style)
        if y < rows - 1:
            text.append("\n")
    return text, cols, rows


def _render_outline(result, width=None, height=None):
    """Clean India outline: curved national border (.) + state borders (:), station dots, empty interior."""
    nodes = {n["code"]: n for n in result.get("nodes", [])}
    edges = [tuple(e) for e in result.get("edges", [])]
    highlight = list(result.get("highlight") or [])
    hl_set = set(highlight)
    hl_edges = {tuple(sorted(p)) for p in zip(highlight, highlight[1:])}
    bounds = dict(result.get("bounds") or {})
    lon_span = bounds.get("max_lon", 97.0) - bounds.get("min_lon", 68.0)
    lat_span = bounds.get("max_lat", 37.0) - bounds.get("min_lat", 8.0)
    bounds["min_lon"] = bounds.get("min_lon", 68.0) - lon_span * 0.22
    bounds["max_lon"] = bounds.get("max_lon", 97.0) + lon_span * 0.22
    bounds["min_lat"] = bounds.get("min_lat", 8.0) - lat_span * 0.04
    bounds["max_lat"] = bounds.get("max_lat", 37.0) + lat_span * 0.04

    avail_w, avail_h = _avail_size(width, height)
    project, project_raw, cols, rows, cos_lat, scale, min_lon, max_lat = _projector(bounds, avail_w, avail_h)

    def cell_lonlat(x, y):
        return (min_lon + (x + 0.5) / (scale * cos_lat), max_lat - (y + 0.5) * 2.0 / scale)

    pos = {code: project(n["lat"], n["lon"]) for code, n in nodes.items()}
    feat_polys, segments = _state_data()
    boundary_cells = _boundary_cells(project_raw, segments, cols, rows)

    land_grid = [[False] * cols for _ in range(rows)]
    for y in range(rows):
        for x in range(cols):
            lon, lat = cell_lonlat(x, y)
            land_grid[y][x] = _in_land(lon, lat, feat_polys)
    outer = _outer_cells(boundary_cells, land_grid, cols, rows)
    internal = boundary_cells - outer

    grid = [[(" ", None) for _ in range(cols)] for _ in range(rows)]
    for (x, y) in internal:
        if 0 <= x < cols and 0 <= y < rows:
            grid[y][x] = (":", f"dim {_ASCII_INK}")
    for (x, y) in outer:
        if 0 <= x < cols and 0 <= y < rows:
            grid[y][x] = (".", _ASCII_INK)

    # highlighted train path over the clean outline (passed portion dim when live)
    _live = result.get("live") or {}
    _passed = set(_live.get("passed_codes") or []) if _live.get("source") == "live" else set()
    _passed_edges = [(highlight[i], highlight[i + 1]) for i in range(len(highlight) - 1)
                     if highlight[i] in _passed and highlight[i + 1] in _passed]
    _passed_cells = set(_rasterize_edges(nodes, _passed_edges, pos, set()).keys()) if _passed_edges else set()
    if highlight:
        hl_cells = _rasterize_edges(nodes, [e for e in edges if tuple(sorted(e)) in hl_edges], pos, hl_edges)
        for (x, y) in hl_cells:
            if 0 <= x < cols and 0 <= y < rows:
                grid[y][x] = ("•", "dim yellow" if (x, y) in _passed_cells else "bold yellow")

    _draw_metros(grid, pos, cols, rows)

    # station dots (route markers: origin ◎, destination ⚑, stops ●/◆) - drawn after metros so endpoints win their cells
    for code, (x, y) in pos.items():
        if highlight and code == highlight[0]:
            grid[y][x] = ("◎", "bold yellow")
        elif highlight and code == highlight[-1]:
            grid[y][x] = ("⚑", "bold yellow")
        elif code in hl_set:
            grid[y][x] = ("◆" if (nodes[code].get("trains_passing") or 0) >= 50 else "●",
                          "dim yellow" if code in _passed else "bold yellow")
        elif (nodes[code].get("trains_passing") or 0) >= 50:
            grid[y][x] = ("●", "white")
        else:
            grid[y][x] = ("•", f"dim {_ASCII_INK}")

    # endpoints last: neighbouring stations sharing their cell must not overwrite them
    if highlight and len(highlight) > 1:
        if highlight[0] in pos:
            _x, _y = pos[highlight[0]]
            grid[_y][_x] = ("◎", "bold yellow")
        if highlight[-1] in pos:
            _x, _y = pos[highlight[-1]]
            grid[_y][_x] = ("⚑", "bold yellow")

    if _live.get("source") == "live" and _live.get("marker_lat") is not None:
        _mx, _my = project(_live["marker_lat"], _live["marker_lon"])
        grid[_my][_mx] = ("◉", "bold yellow")

    # endpoint labels for a highlighted route (non-metro endpoints only)
    metro_codes = {m[0] for m in _METROS}
    for ep in ([highlight[0], highlight[-1]] if highlight else []):
        if ep in pos and ep not in metro_codes:
            cx, cy = pos[ep]
            lx = cx + 2
            if lx + len(ep) > cols:
                lx = max(0, cx - 1 - len(ep))
            for i, ch in enumerate(ep):
                if lx + i < cols:
                    grid[cy][lx + i] = (ch, "bold yellow")

    _draw_north(grid, cols, rows)
    _draw_legend(grid, cols, rows, _OUTLINE_LEGEND_LINES)

    text = Text()
    for y in range(rows):
        for ch, style in grid[y]:
            text.append(ch, style=style)
        if y < rows - 1:
            text.append("\n")
    return text, cols, rows


def _geojson_rings(obj):
    """Yield every [lon, lat] ring in a GeoJSON object (port of india_sixel.py lines())."""
    if isinstance(obj, dict):
        for k in ("features", "geometry", "geometries", "coordinates"):
            if k in obj:
                yield from _geojson_rings(obj[k])
    elif isinstance(obj, list) and obj:
        if isinstance(obj[0], list) and obj[0] and isinstance(obj[0][0], (int, float)):
            yield obj
        else:
            for item in obj:
                yield from _geojson_rings(item)


def _sixel_geojson():
    """Boundary data for sixel: local high-detail in.json if present, else repo geojson.

    in.json is a user-provided, uncommitted file (provenance unconfirmed), so it is
    used only as a local enhancement; fresh clones fall back to the committed
    india-states-simplified.geojson.
    """
    local = os.path.join(PROJECT_ROOT, "data", "reference", "in.json")
    path = local if os.path.exists(local) else os.path.join(
        PROJECT_ROOT, "data", "reference", "india-states-simplified.geojson")
    return load_json(path)


def _edge_geoms():
    path = os.path.join(PROJECT_ROOT, "data", "reference", "map-edge-geom.json")
    return load_json(path).get("geoms", {})


def render_map_image(result, width_px=1400, height_px=850, network=False, outline_only=False):
    """Sixel source image.

    outline_only=True is byte-faithful to india_sixel.py: outline-only white
    width-4 joint-curve lines at 3x supersample from the raw GeoJSON rings,
    LANCZOS-downscaled. The default mode keeps those exact plain boundaries
    and paints only rail routes on top, thinner than the outline: the curved
    rail network (width 2) and, for a highlighted train, its route over a slim
    black halo underlay (halo 5 / yellow 3). No stations, metros, legend or
    north arrow are drawn in sixel mode. The `network` parameter is accepted
    for compatibility; routes are always drawn when not outline_only.
    """
    from PIL import Image, ImageDraw, ImageFont

    nodes = {n["code"]: n for n in (result or {}).get("nodes", [])}
    edges = [tuple(e) for e in (result or {}).get("edges", [])]
    highlight = list((result or {}).get("highlight") or [])
    layered = not outline_only
    _live = (result or {}).get("live") or {}

    k = math.cos(math.radians(22))
    shapes = [[(p[0] * k, p[1]) for p in s] for s in _geojson_rings(_sixel_geojson())]
    x0 = min(x for s in shapes for x, _ in s)
    x1 = max(x for s in shapes for x, _ in s)
    y0 = min(y for s in shapes for _, y in s)
    y1 = max(y for s in shapes for _, y in s)

    if not layered:
        scale = (height_px - 10) / (y1 - y0)
        W = int((x1 - x0) * scale) + 10
        H = height_px
        if W > width_px:
            scale = (width_px - 10) / (x1 - x0)
            W = width_px
            H = int((y1 - y0) * scale) + 10
        img = Image.new("L", (W * 3, H * 3), 0)
        draw = ImageDraw.Draw(img)
        for s in shapes:
            draw.line([(((x - x0) * scale + 5) * 3, ((y1 - y) * scale + 5) * 3)
                       for x, y in s], fill=255, width=4, joint="curve")
        return img.resize((W, H), Image.LANCZOS)

    # layered bounds: zoom to a filtered result (<=1000 nodes), else geojson extent; both padded for labels
    rb = (result or {}).get("bounds") or {}
    if nodes and len(nodes) <= 1000 and rb:
        bx0 = rb.get("min_lon", x0 / k) * k
        bx1 = rb.get("max_lon", x1 / k) * k
        by0 = rb.get("min_lat", y0)
        by1 = rb.get("max_lat", y1)
        pad_x = (bx1 - bx0) * 0.22
        pad_y = (by1 - by0) * 0.05
        bx0 -= pad_x; bx1 += pad_x; by0 -= pad_y; by1 += pad_y
    else:
        pad_x = (x1 - x0) * 0.14
        pad_y = (y1 - y0) * 0.03
        bx0, bx1, by0, by1 = x0 - pad_x, x1 + pad_x, y0 - pad_y, y1 + pad_y
    scale = min((width_px - 10) / (bx1 - bx0), (height_px - 10) / (by1 - by0))
    W = int((bx1 - bx0) * scale) + 10
    H = int((by1 - by0) * scale) + 10
    SS = 3

    def sxy(lat, lon):
        return (((lon * k - bx0) * scale + 5) * SS, ((by1 - lat) * scale + 5) * SS)

    _panel_w = max(280, int(width_px * 0.26)) if _live else 0
    img = Image.new("RGB", ((W + _panel_w) * SS, H * SS), (0, 0, 0))
    draw = ImageDraw.Draw(img)
    # 1. boundaries: exact plain style (white, width 4) — layers go on top, base never restyles
    for s in shapes:
        pts = [(((x - bx0) * scale + 5) * SS, ((by1 - y) * scale + 5) * SS) for x, y in s]
        if len(pts) > 1:
            draw.line(pts, fill=(255, 255, 255), width=4, joint="curve")
    # 2. full rail network on curved geometries, thinner than the outline (width 2 vs 4)
    geoms = _edge_geoms()
    for a, b in edges:
        geom = geoms.get(f"{a}|{b}") or geoms.get(f"{b}|{a}")
        if geom:
            pts = [sxy(lat, lon) for lon, lat in geom]
        elif a in nodes and b in nodes:
            pts = [sxy(nodes[a]["lat"], nodes[a]["lon"]), sxy(nodes[b]["lat"], nodes[b]["lon"])]
        else:
            continue
        if len(pts) > 1:
            draw.line(pts, fill=(185, 180, 160), width=2, joint="curve" if len(pts) > 2 else None)
    # 3. highlighted route: black halo underlay, then yellow; passed portion dim when live
    _live = (result or {}).get("live") or {}
    _split = None
    if highlight:
        hl_nodes = [c for c in highlight if c in nodes]
        route_pts = [sxy(nodes[c]["lat"], nodes[c]["lon"]) for c in hl_nodes]
        if len(route_pts) > 1:
            draw.line(route_pts, fill=(0, 0, 0), width=13, joint="curve")
        if _live.get("source") == "live" and _live.get("marker_lat") is not None and len(route_pts) > 1:
            _passed = set(_live.get("passed_codes") or [])
            _mxy = sxy(_live["marker_lat"], _live["marker_lon"])
            _pp = [pt for c, pt in zip(hl_nodes, route_pts) if c in _passed]
            _up = [pt for c, pt in zip(hl_nodes, route_pts) if c not in _passed]
            passed_pts = _pp + ([_mxy] if _pp and _mxy != _pp[-1] else [])
            upcoming_pts = ([_mxy] if (_pp or _up) else []) + _up
            _split = (passed_pts, upcoming_pts, _mxy)
            if len(passed_pts) > 1:
                draw.line(passed_pts, fill=(176, 141, 87), width=9, joint="curve")
            if len(upcoming_pts) > 1:
                draw.line(upcoming_pts, fill=(255, 209, 102), width=9, joint="curve")
        elif len(route_pts) > 1:
            draw.line(route_pts, fill=(255, 209, 102), width=9, joint="curve")
    # 3b. route markers: halo discs first, route core redrawn over them, then fills.
    # (One-pass halo+fill punched gaps in the line at every station.)
    if highlight:
        hl_nodes = [c for c in highlight if c in nodes]
        r_j = max(2.5, H / 300.0) * SS
        r_p = max(1.4, H / 600.0) * SS
        yellow = (255, 209, 102)
        for idx, code in enumerate(hl_nodes):
            n = nodes[code]
            x, y = sxy(n["lat"], n["lon"])
            if idx == 0 and len(hl_nodes) > 1:
                r = max(4.0, H / 110.0) * SS
                draw.ellipse([x - r - 1.5 * SS, y - r - 1.5 * SS, x + r + 1.5 * SS, y + r + 1.5 * SS], fill=(0, 0, 0))
            elif idx == len(hl_nodes) - 1 and len(hl_nodes) > 1:
                r = max(5.0, H / 110.0) * SS
                top = y - r * 1.6
                bot = y + r * 0.5
                fw = r * 1.9
                fh = r * 1.2
                draw.line([(x, top), (x, bot)], fill=(0, 0, 0), width=2 * SS)
                draw.polygon([(x, top - 1.5 * SS), (x + fw + 2 * SS, top + fh / 2), (x, top + fh + 1.5 * SS)], fill=(0, 0, 0))
            else:
                r = r_j if (n.get("trains_passing") or 0) >= 50 else r_p
                if (n.get("trains_passing") or 0) >= 50:
                    draw.polygon([(x, y - r - 1.5 * SS), (x + r + 1.5 * SS, y), (x, y + r + 1.5 * SS), (x - r - 1.5 * SS, y)], fill=(0, 0, 0))
                else:
                    draw.ellipse([x - r - 1.5 * SS, y - r - 1.5 * SS, x + r + 1.5 * SS, y + r + 1.5 * SS], fill=(0, 0, 0))
        if _split:
            if len(_split[0]) > 1:
                draw.line(_split[0], fill=(176, 141, 87), width=9, joint="curve")
            if len(_split[1]) > 1:
                draw.line(_split[1], fill=yellow, width=9, joint="curve")
        elif len(route_pts) > 1:
            draw.line(route_pts, fill=yellow, width=9, joint="curve")
        for idx, code in enumerate(hl_nodes):
            n = nodes[code]
            x, y = sxy(n["lat"], n["lon"])
            if idx == 0 and len(hl_nodes) > 1:
                r = max(4.0, H / 110.0) * SS
                draw.ellipse([x - r, y - r, x + r, y + r], outline=yellow, width=max(2, SS))
                ri = r * 0.35
                draw.ellipse([x - ri, y - ri, x + ri, y + ri], fill=yellow)
            elif idx == len(hl_nodes) - 1 and len(hl_nodes) > 1:
                r = max(5.0, H / 110.0) * SS
                top = y - r * 1.6
                bot = y + r * 0.5
                fw = r * 1.9
                fh = r * 1.2
                draw.line([(x, top), (x, bot)], fill=yellow, width=SS)
                draw.polygon([(x, top), (x + fw, top + fh / 2), (x, top + fh)], fill=yellow)
            else:
                r = r_j if (n.get("trains_passing") or 0) >= 50 else r_p
                if (n.get("trains_passing") or 0) >= 50:
                    draw.polygon([(x, y - r), (x + r, y), (x, y + r), (x - r, y)], fill=yellow)
                else:
                    draw.ellipse([x - r, y - r, x + r, y + r], fill=yellow)
    if _split:
        _mxy = _split[2]
        _mr = max(5.0, H / 90.0) * SS
        draw.ellipse([_mxy[0] - _mr - 1.5 * SS, _mxy[1] - _mr - 1.5 * SS, _mxy[0] + _mr + 1.5 * SS, _mxy[1] + _mr + 1.5 * SS], fill=(0, 0, 0))
        draw.ellipse([_mxy[0] - _mr, _mxy[1] - _mr, _mxy[0] + _mr, _mxy[1] + _mr], outline=yellow, width=max(2, SS))
        _ri = _mr * 0.35
        draw.ellipse([_mxy[0] - _ri, _mxy[1] - _ri, _mxy[0] + _ri, _mxy[1] + _ri], fill=yellow)
    if _live:
        def _pfont(size):
            try:
                return ImageFont.load_default(size=max(8, int(size)))
            except TypeError:
                return ImageFont.load_default()

        _pf = _pfont(H * 0.026 * SS)
        _px0 = (W + 6) * SS
        _px1 = (W + _panel_w - 6) * SS
        _py0 = 10 * SS
        _py1 = (H - 10) * SS
        draw.rectangle([_px0, _py0, _px1, _py1], fill=(0, 0, 0), outline=(255, 255, 255), width=max(1, SS))
        draw.text(((_px0 + _px1) / 2, _py0 + 14 * SS), "LIVE STATUS", fill=(255, 255, 255), font=_pf, anchor="ma")
        _inner_w = (_px1 - _px0) - 16 * SS
        _yy = _py0 + 44 * SS
        _lh = H * 0.026 * SS * 1.45
        _panel_lines = [_l.replace("→", "->").replace("─", "-").replace("▓", "#").replace("░", ".")
                        for _l in _live_stats_lines(_live)]
        for _line in _panel_lines:
            _words = _line.split()
            _cur = ""
            _wrapped = []
            for _w in _words:
                _trial = (_cur + " " + _w).strip()
                if draw.textlength(_trial, font=_pf) <= _inner_w or not _cur:
                    _cur = _trial
                else:
                    _wrapped.append(_cur)
                    _cur = _w
            if _cur:
                _wrapped.append(_cur)
            for _seg in _wrapped:
                if _yy > _py1 - _lh:
                    break
                draw.text((_px0 + 8 * SS, _yy), _seg, fill=(255, 255, 255), font=_pf)
                _yy += _lh
    return img.resize((W + _panel_w, H), Image.LANCZOS)


_LAYER_PALETTE = [(0, 0, 0), (150, 145, 130), (232, 228, 216), (255, 255, 255), (255, 209, 102), (96, 92, 82)]


def encode_sixel(img):
    """Encode a PIL image as sixel.

    Grayscale ('L') images use the exact india_sixel.py 5-grey scheme;
    RGB layered images are palette-quantized first.
    """
    if img.mode != "L":
        from PIL import Image
        pal = Image.new("P", (1, 1))
        flat = [c for rgb in _LAYER_PALETTE for c in rgb]
        pal.putpalette(flat + [0] * (768 - len(flat)))
        q = img.convert("RGB").quantize(palette=pal, dither=Image.NONE)
        w, h = q.size
        px = q.load()
        out = [f'\x1bPq"1;1;{w};{h}']
        for i, (r, g, b) in enumerate(_LAYER_PALETTE):
            out.append(f"#{i};2;{r * 100 // 255};{g * 100 // 255};{b * 100 // 255}")
        for top in range(0, h, 6):
            for idx in range(len(_LAYER_PALETTE)):
                row_chars = []
                for x in range(w):
                    bits = 0
                    for bit in range(6):
                        yy = top + bit
                        if yy < h and px[x, yy] == idx:
                            bits |= 1 << bit
                    row_chars.append(chr(63 + bits))
                out.append(f"#{idx}{''.join(row_chars)}$")
            out.append("-")
        out.append("\x1b\\")
        return "".join(out)
    w, h = img.size
    px = img.load()
    out = [f'\x1bPq"1;1;{w};{h}']
    out += [f"#{i};2;{i * 25};{i * 25};{i * 25}" for i in range(5)]
    for top in range(0, h, 6):
        for level in range(5):
            row = "".join(
                chr(63 + sum(1 << b for b in range(6)
                             if top + b < h and (px[x, top + b] * 4 + 127) // 255 == level))
                for x in range(w))
            out.append(f"#{level}{row}$")
        out.append("-")
    out.append("\x1b\\")
    return "".join(out)


def render_map_text(result, width=None, height=None, mode="auto", centre_code=None, style="schematic"):
    if style == "ascii":
        return _render_ascii(result, width=width, height=height)
    if style == "outline":
        return _render_outline(result, width=width, height=height)
    nodes = {n["code"]: n for n in result.get("nodes", [])}
    edges = [tuple(e) for e in result.get("edges", [])]
    highlight = list(result.get("highlight") or [])
    hl_set = set(highlight)
    hl_edges = {tuple(sorted(p)) for p in zip(highlight, highlight[1:])}
    bounds = result.get("bounds") or {}

    avail_w, avail_h = _avail_size(width, height)
    project, _project_raw, cols, rows, cos_lat, *_ = _projector(bounds, avail_w, avail_h)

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

    live = result.get("live") or {}
    _passed = set(live.get("passed_codes") or []) if live.get("source") == "live" else set()
    _passed_edges = [(highlight[i], highlight[i + 1]) for i in range(len(highlight) - 1)
                     if highlight[i] in _passed and highlight[i + 1] in _passed]
    _passed_cells = set(_rasterize_edges(nodes, _passed_edges, pos, set()).keys()) if _passed_edges else set()
    _marker_cell = project(live["marker_lat"], live["marker_lon"]) if live.get("source") == "live" and live.get("marker_lat") is not None else None

    text = Text()
    for y in range(rows):
        x = 0
        while x < cols:
            if (x, y) in labels:
                label, style = labels[(x, y)]
                text.append(label, style=style)
                x += len(label)
                continue
            if _marker_cell is not None and (x, y) == _marker_cell:
                text.append("◉", style="bold yellow")
                x += 1
                continue
            cell = cells.get((x, y))
            code = node_at.get((x, y))
            if code is not None:
                if code == centre_code or (highlight and code == highlight[0]):
                    text.append("◎", style="bold yellow")
                elif highlight and code == highlight[-1]:
                    text.append("⚑", style="bold yellow")
                elif code in hl_set:
                    text.append("◆" if (nodes[code].get("trains_passing") or 0) >= 50 else "●",
                                style="dim yellow" if code in _passed else "bold yellow")
                elif (nodes[code].get("trains_passing") or 0) >= 50:
                    z = (nodes[code].get("zone") or "").upper()
                    text.append("●", style=ZONE_STYLES.get(z, "white") if not single_zone else "white")
                else:
                    text.append("•", style="dim white")
            elif cell is None:
                text.append(" ")
            else:
                dirs, count, is_hl, zone = cell
                style = "dim yellow" if is_hl and (x, y) in _passed_cells else edge_style(zone, is_hl)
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


def print_sixel_map(result, title="Indian Railways Network", width_px=1400, height_px=850):
    img = render_map_image(result, width_px=width_px, height_px=height_px)
    sys.stdout.write(encode_sixel(img) + "\n")
    sys.stdout.flush()
    _rich_console.print(
        f"[dim]{title} · sixel {width_px}×{height_px}px · "
        f"{result.get('node_count', len(result.get('nodes', [])))} stations · "
        f"{result.get('edge_count', 0)} segments[/dim]"
    )


def _live_footer_text(live):
    bits = ["Live" if live.get("source") == "live" else "Scheduled"]
    if live.get("current_code"):
        bits.append(f"at {live['current_code']}")
    if live.get("next_code"):
        bits.append(f"next {live['next_code']}")
    if live.get("eta_next") and live.get("next_code"):
        bits.append(f"ETA {live['eta_next']}")
    if live.get("delay_min"):
        bits.append(f"delay {live['delay_min']} min")
    if live.get("speed_kmh"):
        bits.append(f"~{live['speed_kmh']:.0f} km/h")
    return " · ".join(bits)


def _live_stats_lines(live):
    lines = []
    lines.append(f"{live.get('train_number') or ''} {live.get('train_name') or ''}".strip())
    route = f"{live.get('origin_code') or ''} → {live.get('dest_code') or ''}"
    if live.get("total_km"):
        route += f" · {live['total_km']} km"
    lines.append(route)
    lines.append("─" * 30)
    ts = live.get("train_status")
    status = "Running" if live.get("source") == "live" else "Scheduled"
    if ts == "yet_to_start":
        status = "Yet to start"
    elif ts == "reached_destination":
        status = "Reached destination"
    elif ts == "cancelled":
        status = "Cancelled"
    elif ts == "terminated":
        status = "Terminated"
    lines.append(f"STATUS    {status}")
    pct = live.get("progress_pct") or 0
    filled = round(pct / 100 * 8)
    bar = "▓" * filled + "░" * (8 - filled)
    lines.append(f"POSITION  {live.get('marker_distance_km') or 0:.0f} km · {pct}% {bar}")
    if live.get("source") == "live":
        recent = [r for r in (live.get("recent") or []) if r.get("actual")]
        if recent:
            r = recent[-1]
            late = f" ({r['delay']}m late)" if r.get("delay") else ""
            lines.append(f"LAST DEP  {r['code']} {r['actual']}{late}")
        upcoming = live.get("upcoming") or []
        if upcoming:
            u = upcoming[0]
            eta = f" · ETA {u['eta']}" if u.get("eta") else ""
            pf = f" · {u['platform']}" if u.get("platform") else ""
            lines.append(f"NEXT      {u['code']}{eta}{pf}")
        if live.get("delay_min"):
            lines.append(f"DELAY     {live['delay_min']} min late")
        else:
            lines.append("DELAY     On time")
        if live.get("speed_kmh"):
            lines.append(f"SPEED     ~{live['speed_kmh']:.0f} km/h")
    else:
        if live.get("origin_sched_dep"):
            lines.append(f"STARTS    {live.get('origin_code')} {live['origin_sched_dep']}")
        if live.get("dest_sched_arr"):
            lines.append(f"DEST      {live.get('dest_code')} {live['dest_sched_arr']}")
    upcoming = live.get("upcoming") or []
    if upcoming:
        lines.append("─" * 30)
        lines.append("NEXT HALTS")
        for u in upcoming:
            pf = f" {u['platform']}" if u.get("platform") else ""
            lines.append(f"  {u['code']}  {u.get('eta') or ''}{pf}")
    recent = [r for r in (live.get("recent") or []) if r.get("actual")]
    if recent:
        lines.append("─" * 30)
        lines.append("RECENT")
        for r in recent:
            late = f" +{r['delay']}m" if r.get("delay") else ""
            lines.append(f"  {r['code']}  {r['actual']}{late}")
    return lines


def print_sixel_map(result, title="Indian Railways Network", width_px=1400, height_px=850, network=False, outline_only=False):
    img = render_map_image(result, width_px=width_px, height_px=height_px, network=network, outline_only=outline_only)
    sys.stdout.write(encode_sixel(img) + "\n")
    sys.stdout.flush()
    _mode = "outline-only" if outline_only else "routes"
    _rich_console.print(
        f"[dim]{title} · sixel ({_mode}) {img.size[0]}×{img.size[1]}px · "
        f"{result.get('node_count', len(result.get('nodes', [])))} stations · "
        f"{result.get('edge_count', 0)} segments[/dim]"
    )


def print_map(result, title="Indian Railways Network", width=None, height=None, mode="auto", centre_code=None, style="schematic", network=False, outline_only=False):
    if style == "sixel":
        print_sixel_map(result, title=title, width_px=width or 1400, height_px=height or 850, network=network, outline_only=outline_only)
        return
    live = result.get("live") or {}
    _use_panel = bool(live)
    _map_width = width
    if _use_panel:
        _aw, _ = _avail_size(width, height)
        _map_width = max(40, _aw - 48)
    text, cols, rows = render_map_text(result, width=_map_width, height=height, mode=mode, centre_code=centre_code, style=style)
    nodes = result.get("nodes", [])
    zones_present = sorted({n["zone"] for n in nodes if n.get("zone")})
    bounds = result.get("bounds") or {}
    lon_span = bounds.get("max_lon", 0) - bounds.get("min_lon", 0)
    mean_lat = (bounds.get("min_lat", 0) + bounds.get("max_lat", 0)) / 2.0
    km_per_cell = (lon_span / cols) * 111.32 * math.cos(math.radians(mean_lat)) if cols else 0
    if style == "ascii":
        footer_lines = [
            f"ASCII density overview · {result.get('node_count', len(nodes))} stations · {result.get('edge_count', 0)} segments · 1 cell ≈ {km_per_cell:.0f} km · render {cols}×{rows}",
        ]
    elif style == "outline":
        footer_lines = [
            f"India outline · {result.get('node_count', len(nodes))} stations · {result.get('edge_count', 0)} segments · 1 cell ≈ {km_per_cell:.0f} km · render {cols}×{rows}",
        ]
    else:
        footer_lines = [
            f"● junction   • station   ─ rail line   ({result.get('node_count', len(nodes))} stations · {result.get('edge_count', 0)} segments)",
            f"1 cell ≈ {km_per_cell:.0f} km   ·   {mode if mode != 'auto' else 'auto'} render {cols}×{rows}",
        ]
    if result.get("highlight"):
        footer_lines.append(f"Highlighted route: {' → '.join(result['highlight'][:2])} … ({len(result['highlight'])} stations)")
    if result.get("live") and not _use_panel:
        footer_lines.append(_live_footer_text(result["live"]))
    if len(zones_present) > 1 and style not in ("ascii", "outline"):
        footer_lines.append("Zones: " + "  ".join(zones_present))
    _footer = Text("\n" + "\n".join(footer_lines), style="dim")
    if _use_panel:
        _grid = Table.grid(expand=False, padding=(0, 1), pad_edge=False)
        _grid.add_column(no_wrap=True)
        _grid.add_column(width=44)
        _stats = Panel(Text("\n".join(_live_stats_lines(live))), title="Live", expand=False)
        _grid.add_row(text, _stats)
        _outer = Table.grid(expand=False, padding=(0, 0), pad_edge=False)
        _outer.add_column(no_wrap=True)
        _outer.add_row(_grid)
        _outer.add_row(_footer)
        _rich_console.print(Panel(_outer, title=title, expand=False))
    else:
        body = Text()
        body.append_text(text)
        body.append_text(_footer)
        _rich_console.print(Panel(body, title=title, expand=False))
