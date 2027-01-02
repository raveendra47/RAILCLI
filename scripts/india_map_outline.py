import json, math, shutil, sys

def lines(o):
    """Yield every list of [lon, lat] points in a GeoJSON object."""
    if isinstance(o, dict):
        for k in ("features", "geometry", "geometries", "coordinates"):
            if k in o:
                yield from lines(o[k])
    elif isinstance(o, list) and o:
        if isinstance(o[0], list) and o[0] and isinstance(o[0][0], (int, float)):
            yield o
        else:
            for item in o:
                yield from lines(item)

with open(sys.argv[1], encoding="utf-8") as f:
    shapes = list(lines(json.load(f)))

k = math.cos(math.radians(22))  # corrects east-west stretching
shapes = [[(p[0] * k, p[1]) for p in s] for s in shapes]
xs = [x for s in shapes for x, _ in s]
ys = [y for s in shapes for _, y in s]

cols, rows = shutil.get_terminal_size()
scale = min((cols * 2 - 2) / (max(xs) - min(xs)),
            (rows * 4 - 8) / (max(ys) - min(ys)))

BITS = ((1, 8), (2, 16), (4, 32), (64, 128))
grid = {}
for s in shapes:
    pts = [((x - min(xs)) * scale, (max(ys) - y) * scale) for x, y in s]
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        n = int(max(abs(x2 - x1), abs(y2 - y1))) + 1
        for i in range(n + 1):
            x = int(x1 + (x2 - x1) * i / n)
            y = int(y1 + (y2 - y1) * i / n)
            cell = (x // 2, y // 4)
            grid[cell] = grid.get(cell, 0) | BITS[y % 4][x % 2]

for r in range(max(r for _, r in grid) + 1):
    print("".join(chr(0x2800 + grid.get((c, r), 0)) for c in range(cols)))