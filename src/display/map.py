import math
import os
import shutil
import sys

from rich.panel import Panel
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
_OUTLINE_LEGEND_LINES = ["* National Capital", "o Major City", ". National border", ": State border", "• Station"]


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
                style = "bold yellow"
            grid[y][x] = (glyph, style)

    _draw_metros(grid, pos, cols, rows)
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

    # highlighted train path over the clean outline
    if highlight:
        hl_cells = _rasterize_edges(nodes, [e for e in edges if tuple(sorted(e)) in hl_edges], pos, hl_edges)
        for (x, y) in hl_cells:
            if 0 <= x < cols and 0 <= y < rows:
                grid[y][x] = ("•", "bold yellow")

    # station dots
    for code, (x, y) in pos.items():
        if code in hl_set:
            grid[y][x] = ("●", "bold yellow")
        elif (nodes[code].get("trains_passing") or 0) >= 50:
            grid[y][x] = ("●", "white")
        else:
            grid[y][x] = ("•", f"dim {_ASCII_INK}")

    _draw_metros(grid, pos, cols, rows)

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


_SIXEL_PALETTE = [
    (0, 0, 0),          # 0 black background
    (232, 228, 216),    # 1 ink (borders)
    (138, 133, 120),    # 2 dim grey (state lines, small stations)
    (184, 178, 159),    # 3 mid grey (anti-alias / stations)
    (255, 255, 255),    # 4 white (junctions, metros, legend)
    (255, 209, 102),    # 5 yellow (train highlight)
]


def render_map_image(result, width_px=1400, height_px=850):
    """Render the map to a PIL Image (supersampled, then downscaled) for sixel output."""
    from PIL import Image, ImageDraw, ImageFont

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

    mean_lat = (bounds["min_lat"] + bounds["max_lat"]) / 2.0
    cos_lat = max(0.2, math.cos(math.radians(mean_lat)))
    lon_span_p = max(0.01, (bounds["max_lon"] - bounds["min_lon"]) * cos_lat)
    lat_span_p = max(0.01, bounds["max_lat"] - bounds["min_lat"])
    scale = min(width_px / lon_span_p, height_px / lat_span_p)
    ox = (width_px - lon_span_p * scale) / 2.0
    oy = (height_px - lat_span_p * scale) / 2.0

    def px(lat, lon):
        return (ox + (lon - bounds["min_lon"]) * cos_lat * scale,
                oy + (bounds["max_lat"] - lat) * scale)

    SS = 2
    img = Image.new("RGB", (width_px * SS, height_px * SS), (0, 0, 0))
    draw = ImageDraw.Draw(img)

    def sxy(lat, lon):
        x, y = px(lat, lon)
        return (x * SS, y * SS)

    ink = _SIXEL_PALETTE[1]
    dim_grey = _SIXEL_PALETTE[2]
    # state boundaries (all rings, joint="curve" for smooth joins)
    for feat in _get_state_features():
        for poly in _feature_polys(feat.get("geometry") or {}):
            for ring in poly:
                pts = [sxy(lat, lon) for lon, lat in _smooth_ring(ring, iterations=1)]
                if len(pts) > 1:
                    draw.line(pts, fill=dim_grey, width=max(1, SS), joint="curve")

    # highlighted train route
    if highlight:
        route_pts = [sxy(nodes[c]["lat"], nodes[c]["lon"]) for c in highlight if c in nodes]
        if len(route_pts) > 1:
            draw.line(route_pts, fill=_SIXEL_PALETTE[5], width=max(2, 2 * SS), joint="curve")

    # station dots
    r_junction = max(2.0, height_px / 300.0) * SS
    r_plain = max(1.2, height_px / 600.0) * SS
    for code, n in nodes.items():
        x, y = sxy(n["lat"], n["lon"])
        if code in hl_set:
            r, col = r_junction, _SIXEL_PALETTE[5]
        elif (n.get("trains_passing") or 0) >= 50:
            r, col = r_junction, _SIXEL_PALETTE[4]
        else:
            r, col = r_plain, _SIXEL_PALETTE[3]
        draw.ellipse([x - r, y - r, x + r, y + r], fill=col)

    def _font(size):
        try:
            return ImageFont.load_default(size=max(8, int(size)))
        except TypeError:
            return ImageFont.load_default()

    metro_r = max(5.0, height_px / 90.0) * SS
    metro_font = _font(height_px * 0.032 * SS)
    for metro in _METROS:
        code, name, is_cap, side = metro[:4]
        dy = metro[4] if len(metro) > 4 else 0
        if code not in nodes:
            continue
        n = nodes[code]
        x, y = sxy(n["lat"], n["lon"])
        draw.ellipse([x - metro_r, y - metro_r, x + metro_r, y + metro_r],
                     outline=(255, 255, 255), width=max(1, SS))
        label = f"[{code}] {name} ({'*' if is_cap else 'o'})"
        ly = y + dy * SS * 10
        if side == "left":
            draw.text((x - metro_r - 8 * SS, ly), label, fill=(255, 255, 255), font=metro_font, anchor="rm")
        else:
            draw.text((x + metro_r + 8 * SS, ly), label, fill=(255, 255, 255), font=metro_font, anchor="lm")

    # legend box (bottom-left) + north arrow (top-left), in final-pixel coordinates
    small_font = _font(height_px * 0.028 * SS)
    lw, lh = width_px * 0.17, height_px * 0.17
    lx0, ly0 = 10 * SS, (height_px - lh) * SS - 10 * SS
    lx1, ly1 = lx0 + lw * SS, ly0 + lh * SS
    draw.rectangle([lx0, ly0, lx1, ly1], outline=_SIXEL_PALETTE[4], width=max(1, SS))
    draw.text(((lx0 + lx1) / 2, ly0), "LEGEND", fill=_SIXEL_PALETTE[4], font=small_font, anchor="mm")
    line_h = (lh * SS) / 7.0
    for i, line in enumerate(_LEGEND_LINES):
        draw.text((lx0 + 10 * SS, ly0 + line_h * (i + 1.4)), line, fill=_SIXEL_PALETTE[4], font=small_font)
    nx, ny = 16 * SS, 8 * SS
    draw.text((nx, ny), "[N]", fill=_SIXEL_PALETTE[4], font=small_font)
    ax = nx + 14 * SS
    draw.line([(ax, ny + 36 * SS), (ax, ny + 86 * SS)], fill=_SIXEL_PALETTE[4], width=max(1, SS))
    draw.line([(ax - 12 * SS, ny + 62 * SS), (ax + 12 * SS, ny + 62 * SS)], fill=_SIXEL_PALETTE[4], width=max(1, SS))
    draw.polygon([(ax, ny + 24 * SS), (ax - 7 * SS, ny + 38 * SS), (ax + 7 * SS, ny + 38 * SS)], fill=_SIXEL_PALETTE[4])

    return img.resize((width_px, height_px), Image.LANCZOS)


def encode_sixel(img):
    """Encode an RGB PIL image as a sixel string using _SIXEL_PALETTE (no dithering)."""
    from PIL import Image

    palette_img = Image.new("P", (1, 1))
    flat = [c for rgb in _SIXEL_PALETTE for c in rgb]
    palette_img.putpalette(flat + [0] * (768 - len(flat)))
    q = img.convert("RGB").quantize(palette=palette_img, dither=Image.NONE)
    w, h = q.size
    px = q.load()
    out = [f'\x1bPq"1;1;{w};{h}']
    for i, (r, g, b) in enumerate(_SIXEL_PALETTE):
        out.append(f"#{i};2;{r * 100 // 255};{g * 100 // 255};{b * 100 // 255}")
    for top in range(0, h, 6):
        for idx in range(len(_SIXEL_PALETTE)):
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


def print_sixel_map(result, title="Indian Railways Network", width_px=1400, height_px=850):
    img = render_map_image(result, width_px=width_px, height_px=height_px)
    sys.stdout.write(encode_sixel(img) + "\n")
    sys.stdout.flush()
    _rich_console.print(
        f"[dim]{title} · sixel {width_px}×{height_px}px · "
        f"{result.get('node_count', len(result.get('nodes', [])))} stations · "
        f"{result.get('edge_count', 0)} segments[/dim]"
    )


def print_map(result, title="Indian Railways Network", width=None, height=None, mode="auto", centre_code=None, style="schematic"):
    if style == "sixel":
        print_sixel_map(result, title=title, width_px=width or 1400, height_px=height or 850)
        return
    text, cols, rows = render_map_text(result, width=width, height=height, mode=mode, centre_code=centre_code, style=style)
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
    if len(zones_present) > 1 and style not in ("ascii", "outline"):
        footer_lines.append("Zones: " + "  ".join(zones_present))
    body = Text()
    body.append_text(text)
    body.append("\n" + "\n".join(footer_lines), style="dim")
    _rich_console.print(Panel(body, title=title, expand=False))
