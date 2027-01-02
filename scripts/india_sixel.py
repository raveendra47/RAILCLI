import json, math, sys
from PIL import Image, ImageDraw

def lines(o):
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
    k = math.cos(math.radians(22))
    shapes = [[(p[0] * k, p[1]) for p in s] for s in lines(json.load(f))]

x0 = min(x for s in shapes for x, _ in s)
x1 = max(x for s in shapes for x, _ in s)
y0 = min(y for s in shapes for _, y in s)
y1 = max(y for s in shapes for _, y in s)

H = int(sys.argv[2]) if len(sys.argv) > 2 else 600  # height in pixels
scale = (H - 10) / (y1 - y0)
W = int((x1 - x0) * scale) + 10

# draw at 3x size, then shrink for smooth edges
img = Image.new("L", (W * 3, H * 3), 0)
draw = ImageDraw.Draw(img)
for s in shapes:
    draw.line([(((x - x0) * scale + 5) * 3, ((y1 - y) * scale + 5) * 3)
               for x, y in s], fill=255, width=4, joint="curve")
img = img.resize((W, H), Image.LANCZOS)

# convert to Sixel using 5 grey levels
px = img.load()
out = [f'\033Pq"1;1;{W};{H}']
out += [f"#{i};2;{i * 25};{i * 25};{i * 25}" for i in range(5)]
for top in range(0, H, 6):
    for level in range(5):
        row = "".join(
            chr(63 + sum(1 << b for b in range(6)
                         if top + b < H and (px[x, top + b] * 4 + 127) // 255 == level))
            for x in range(W))
        out.append(f"#{level}{row}$")
    out.append("-")
out.append("\033\\")
print("".join(out))