#!/usr/bin/env python3
"""Draw the Sega Dreamcast console icon, 16 px and its 32 px @2x (issue 1141).

The other console icons are OpenEmu's, but OpenEmu has no Dreamcast one: its
``dc_library.png`` is the same file as its arcade placeholder. So this one is
OpenEmux's own drawing, in the same style (a 3/4 view of the console, a dark
outline and a soft drop shadow): the off-white body, the lid with the orange
swirl and the four controller ports. Each size is drawn 16 times larger and
scaled down, so the edges are smoothed like the others'.

    .venv/bin/python tools/draw_dreamcast_icon.py src/openemux/ui/assets/icons/systems

Needs Pillow, which only the development tools use.
"""
import math
import sys

from PIL import Image, ImageDraw, ImageFilter

#: How many times larger each size is drawn before it is scaled down.
SS = 16


def draw(size):
    """The icon at ``size`` px, on a 32-unit grid whatever the size."""
    S = size * SS
    u = S / 32.0  # one 32-grid unit
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    def box(x0, y0, x1, y1):
        return [x0 * u, y0 * u, x1 * u, y1 * u]

    # drop shadow
    sh = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle(box(2.5, 4.5, 29.5, 31), radius=4 * u, fill=(0, 0, 0, 110))
    sh = sh.filter(ImageFilter.GaussianBlur(0.8 * u))
    img.alpha_composite(sh)
    # body outline + body
    d.rounded_rectangle(box(2, 2, 30, 29.5), radius=4 * u, fill=(96, 96, 100, 255))
    d.rounded_rectangle(box(3, 3, 29, 28.5), radius=3.2 * u, fill=(226, 226, 222, 255))
    # front face (lower band), slightly darker
    d.rounded_rectangle(box(3, 20.5, 29, 28.5), radius=3.2 * u, fill=(196, 196, 192, 255))
    d.rectangle(box(3, 20.5, 29, 23), fill=(196, 196, 192, 255))
    d.line(box(3, 20.5, 29, 20.5), fill=(150, 150, 148, 255), width=max(1, int(0.8 * u)))
    # top highlight
    d.line(box(5, 3.7, 27, 3.7), fill=(250, 250, 248, 255), width=max(1, int(0.8 * u)))
    # lid: a big circle with a rim
    d.ellipse(box(7.5, 4.8, 24.5, 19.6), fill=(150, 150, 150, 255))
    d.ellipse(box(8.3, 5.6, 23.7, 18.8), fill=(208, 208, 204, 255))
    d.ellipse(box(9.3, 6.4, 22.7, 17.6), fill=(232, 232, 228, 255))
    # the swirl: one continuous spiral, two turns outward
    cx, cy = 16, 12.2
    orange = (240, 106, 24, 255)
    pts = []
    turns = 2.1
    steps = 240
    for k in range(steps + 1):
        t = k / steps
        a = math.radians(200) + t * turns * 2 * math.pi
        r = 0.6 + t * 4.4
        pts.append(((cx + r * math.cos(a)) * u, (cy + 0.9 * r * math.sin(a)) * u))
    d.line(pts, fill=orange, width=int(1.25 * u), joint="curve")
    # four controller ports on the front
    for i in range(4):
        x0 = 6 + i * 5.4
        d.rounded_rectangle(box(x0, 23, x0 + 3.6, 26.3), radius=0.6 * u, fill=(60, 60, 64, 255))
        d.rectangle(box(x0 + 0.7, 23.7, x0 + 2.9, 24.5), fill=(110, 110, 114, 255))
    # power and open buttons, top corners
    d.ellipse(box(4.6, 15.2, 6.6, 17.2), fill=(170, 170, 168, 255))
    d.ellipse(box(25.4, 15.2, 27.4, 17.2), fill=(170, 170, 168, 255))
    d.ellipse(box(25.9, 6.0, 27.1, 7.2), fill=(240, 106, 24, 255))  # power LED
    return img.resize((size, size), Image.LANCZOS)

def main(argv):
    out = argv[1] if len(argv) > 1 else "src/openemux/ui/assets/icons/systems"
    draw(32).save(f"{out}/dreamcast__dreamcast_library@2x.png", optimize=True)
    draw(16).save(f"{out}/dreamcast__dreamcast_library.png", optimize=True)


if __name__ == "__main__":
    main(sys.argv)
