#!/usr/bin/env python3
"""Draw the 32 px Arcade icon in the style of OpenEmu's 16 px cabinet (issue 1142).

OpenEmu ships its Arcade icon at 16 px only. This redraws the same cabinet at
32 px, pixel by pixel, sampling the side panels from the 16 px file:

    python3 tools/draw_arcade_icon.py \
        src/openemux/ui/assets/icons/systems/arcade__arcade_library.png \
        src/openemux/ui/assets/icons/systems/arcade__arcade_library@2x.png

Needs Pillow. Deterministic: a re-run leaves no diff.
"""
import sys
from PIL import Image

src = Image.open(sys.argv[1]).convert("RGBA")
out = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
px = out.putpixel

def shade(c, d):
    return tuple(max(0, min(255, v + d)) for v in c[:3]) + (255,)

def rect(x0, y0, x1, y1, c):
    for y in range(y0, y1 + 1):
        for x in range(x0, x1 + 1):
            px((x, y), c if len(c) == 4 else c + (255,))

# Side panels: the 16 px side column, doubled, lit on the outside.
for y in range(1, 30):
    base = src.getpixel((2, min(14, max(1, (y + 1) // 2))))[:3]
    for x, d in ((3, 18), (4, 0), (5, -22)):
        px((x, y), shade(base, d))
        px((31 - x, y), shade(base, d - 8))
    px((6, y), (0, 0, 0, 255))
    px((25, y), (0, 0, 0, 255))

# Top cap and marquee.
rect(7, 1, 24, 1, (62, 62, 62))
rect(7, 2, 24, 2, (41, 41, 41))
rect(7, 3, 24, 5, (0, 60, 95))
rect(10, 4, 21, 4, (14, 96, 146))
rect(7, 6, 24, 7, (0, 17, 28))

# Screen: a vertical gradient inside a dark bezel, a glare at the top left.
top, bottom = (0, 86, 136), (0, 160, 252)
for y in range(8, 17):
    t = (y - 8) / 8
    c = tuple(round(a + (b - a) * t) for a, b in zip(top, bottom))
    rect(8, y, 23, y, c)
    px((7, y), (23, 41, 52, 255))
    px((24, y), (23, 41, 52, 255))
for x, y in ((9, 11), (10, 10), (11, 9), (10, 11), (11, 10), (12, 9)):
    px((x, y), (70, 178, 245, 255))

# Control panel, joystick and two buttons.
rect(7, 17, 24, 19, (31, 56, 70))
rect(7, 17, 24, 17, (48, 80, 98))
rect(10, 15, 11, 16, (255, 0, 0))
px((10, 15), (255, 130, 130, 255))
px((11, 16), (170, 0, 0, 255))
rect(10, 17, 11, 19, (114, 113, 113))
px((11, 18), (78, 78, 78, 255))
px((11, 19), (78, 78, 78, 255))
for x0, c in ((15, (242, 200, 34)), (19, (0, 205, 0))):
    rect(x0, 18, x0 + 1, 19, c)
    px((x0, 18), shade(c, 60))
    px((x0 + 1, 19), shade(c, -70))
rect(7, 20, 24, 21, (9, 0, 0))

# Kick plate and coin door.
rect(7, 22, 24, 23, (54, 54, 54))
rect(7, 22, 24, 22, (70, 70, 70))
rect(7, 24, 24, 25, (25, 25, 25))
rect(7, 26, 24, 27, (90, 82, 0))
rect(7, 28, 24, 29, (148, 139, 0))
for x0 in (12, 18):
    rect(x0, 26, x0 + 1, 28, (20, 18, 0))
    px((x0, 27), (255, 90, 0, 255))

# Outline and drop shadow, as in the 16 px icon.
for x in range(2, 30):
    px((x, 0), (0, 0, 0, 160))
    px((x, 30), (0, 0, 0, 150))
    px((x, 31), (0, 0, 0, 70))
for y in range(1, 30):
    px((2, y), (0, 0, 0, 158))
    px((29, y), (0, 0, 0, 158))
for x, y in ((2, 0), (29, 0), (2, 30), (29, 30)):
    px((x, y), (0, 0, 0, 90))

out.save(sys.argv[2])
