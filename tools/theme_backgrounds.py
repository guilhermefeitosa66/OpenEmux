#!/usr/bin/env python3
"""The ready-made themes' background illustrations (issue 1012).

Every picture is drawn here, from shapes, for OpenEmux: no image from another
project, wallpaper site or desktop is used or traced. The script writes an SVG
(the source, kept beside the result) and renders it to the PNG the app paints:
``src/openemux/ui/assets/themes/<id>/library.svg`` and ``images/library.png``.
Licensed as the app (MIT).

The scenes are the Android app's (``openemux-android``,
``pkg/android/openemux/art/themes/``, drawn for a phone held upright), laid out
again for a desktop window, which is wide: the same motifs -- Pastel's clouds
and pastel waves, Dracula's moon, bats and pines, Kitty's cat by a ball of
yarn, Neon's striped sun and grid, Tokyo Night's skyline -- where a wide
window shows them. Rosé Pine was drawn for the desktop first: plants -- ferns,
broad leaves, buds and a pine or two -- in the bottom corners under a dusk sky;
Rosé Pine Dawn is the same scene in the morning's pale light. Nord's flat,
stepped ridges with frost-blue snow caps are the desktop's own too, and Nord
Light's are the same mountains in daylight. Gruvbox's and Gruvbox Light's pixel
invaders over chunky hills are the desktop's own as well.

One SVG fits every window shape
-------------------------------
The app rasterises the SVG at the library's own size (``theme_images``), from
a 1280x800 window to a 5120x1440 ultrawide, by writing that size into the
root element. So a scene is not one fixed 1600x1000 picture but layers, each
anchored to an edge or a corner:

* the root has a size and **no viewBox**; the sky is a ``100%`` rectangle
  and stretches to anything;
* every other piece is drawn in a :func:`layer`: a nested ``<svg>`` whose
  viewBox is the 1600x1000 design box, scaled to *fit* the window
  (``meet``) and pinned by its ``preserveAspectRatio`` to an edge or corner
  (:data:`BOTTOM`, :data:`TOP_RIGHT`...), with ``overflow="visible"`` so what
  is drawn outside the box still shows;
* what runs the width of the window (ground, hills, a skyline, stars) is
  drawn from :data:`SPAN_LEFT` to :data:`SPAN_RIGHT`, well past the box, in a
  centered layer: a 32:9 window sees it all the way to its edges;
* a subject (Kitty's cat, Dracula's moon, Rosé Pine's plants) sits in the corner layer it
  belongs to, inside the box, so it is never cut off and never drifts to the
  middle of a wide window.

At 16:10 the result is exactly the box; wider, the scene grows sideways;
taller, the sky grows upward.

    PYTHONPATH=src python3 tools/theme_backgrounds.py [<id> ...]

Run it again after changing a drawing; the output is deterministic (seeded).
"""

import math
import random
import sys
from dataclasses import dataclass, replace
from pathlib import Path

import gi

gi.require_version("Rsvg", "2.0")
import cairo
from gi.repository import Rsvg

#: The design box every layer is drawn in, and the size of the PNG fallback.
WIDTH, HEIGHT = 1600, 1000
#: How far sideways what runs the window's width is drawn, in design units:
#: a centered layer at 32:9 shows x -978..2578, so this covers up to ~5:1.
SPAN_LEFT, SPAN_RIGHT = -1800, 3400
OUT = Path(__file__).resolve().parents[1] / "src" / "openemux" / "ui" / "assets" / "themes"

#: Anchors for :func:`layer` (SVG ``preserveAspectRatio`` alignments).
BOTTOM, TOP = "xMidYMax", "xMidYMin"
BOTTOM_LEFT, BOTTOM_RIGHT = "xMinYMax", "xMaxYMax"
TOP_LEFT, TOP_RIGHT = "xMinYMin", "xMaxYMin"


def layer(anchor, body):
    """``body``, drawn in the design box, pinned to ``anchor`` at any shape."""
    return (
        f'<svg width="100%" height="100%" viewBox="0 0 {WIDTH} {HEIGHT}" '
        f'preserveAspectRatio="{anchor} meet" overflow="visible">{body}</svg>\n'
    )


def svg(sky, layers, defs=""):
    """The whole scene: a stretching ``sky`` fill, then the anchored layers."""
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}">\n'
        f'<defs>{defs}</defs>\n<rect width="100%" height="100%" fill="{sky}"/>\n'
        + "".join(layer(anchor, body) for anchor, body in layers)
        + "</svg>\n"
    )


def gradient(name, stops, vertical=True):
    coords = 'x1="0" y1="0" x2="0" y2="1"' if vertical else 'x1="0" y1="0" x2="1" y2="0"'
    inner = "".join(f'<stop offset="{o}" stop-color="{c}"/>' for o, c in stops)
    return f'<linearGradient id="{name}" {coords}>{inner}</linearGradient>'


def wide(count):
    """``count`` things across the box, scaled to as many across the span."""
    return round(count * (SPAN_RIGHT - SPAN_LEFT) / WIDTH)


def wave(y, amplitude, period, color, bottom=HEIGHT):
    """A band of gentle hills across the whole span, filled down to ``bottom``."""
    start = math.floor(SPAN_LEFT / period) * period
    d = [f"M{start} {y} Q{start + period / 4:.0f} {y - amplitude} {start + period / 2:.0f} {y}"]
    x = start + period / 2
    while x < SPAN_RIGHT:
        x += period / 2
        d.append(f"T{x:.0f} {y}")
    d.append(f"V{bottom} H{start}Z")
    return f'<path d="{" ".join(d)}" fill="{color}"/>'


def wave_y(x, y, amplitude, period):
    """The height of :func:`wave`'s ridge at ``x``: where to stand things on it.

    Each half period is one quadratic curve with its control point midway,
    rising to ``y - amplitude / 2`` and then dipping as far below.
    """
    start = math.floor(SPAN_LEFT / period) * period
    half = period / 2
    segment, t = divmod((x - start) / half, 1)
    sign = 1 if int(segment) % 2 == 0 else -1
    return y - sign * 2 * amplitude * t * (1 - t)


def stars(rng, count, color, top, bottom, size=(1, 3), opacity=(0.4, 1.0)):
    """``count`` stars per box width, scattered across the whole span."""
    out = []
    for _ in range(wide(count)):
        x = rng.uniform(SPAN_LEFT, SPAN_RIGHT)
        y = rng.uniform(top, bottom)
        r = rng.uniform(*size)
        o = rng.uniform(*opacity)
        out.append(f'<circle cx="{x:.0f}" cy="{y:.0f}" r="{r:.1f}" fill="{color}" opacity="{o:.2f}"/>')
    return "\n".join(out)


def pastel():
    rng = random.Random(1)
    defs = gradient("sky", [(0, "#FDE2F3"), (0.55, "#E7E3FF"), (1, "#DDF3FF")])
    clouds = []
    for cx, cy, s in ((260, 220, 1.0), (980, 150, 1.3), (1380, 300, 0.8), (620, 380, 0.7),
                      (-420, 300, 0.9), (-1100, 170, 1.2), (-1650, 340, 0.8),
                      (1950, 190, 1.1), (2550, 340, 0.8), (3150, 210, 1.2)):
        clouds.append(
            f'<g fill="#FFFFFF" opacity="0.85" transform="translate({cx} {cy}) scale({s})">'
            '<ellipse cx="0" cy="0" rx="110" ry="42"/><ellipse cx="-60" cy="-18" rx="60" ry="46"/>'
            '<ellipse cx="45" cy="-30" rx="70" ry="56"/></g>'
        )
    hills = (
        wave(700, 80, 1600, "#DDD6FE") + wave(770, 80, 1640, "#BFDBFE")
        + wave(840, 70, 1600, "#BBF7D0") + wave(910, 60, 1760, "#FED7AA")
    )
    flowers = []
    for _ in range(wide(26)):
        x, y = rng.uniform(SPAN_LEFT, SPAN_RIGHT), rng.uniform(870, 980)
        color = rng.choice(["#FFFFFF", "#FEF08A", "#BFDBFE", "#DDD6FE"])
        flowers.append(f'<circle cx="{x:.0f}" cy="{y:.0f}" r="{rng.uniform(4, 8):.1f}" fill="{color}"/>')
    sun = '<circle cx="1320" cy="160" r="70" fill="#FEF08A" opacity="0.9"/>'
    return svg("url(#sky)", [
        (TOP_RIGHT, sun),
        (TOP, "".join(clouds)),
        (BOTTOM, hills + "".join(flowers)),
    ], defs)


def dracula():
    rng = random.Random(2)
    # The crescent is the full moon with a disc of the sky's own color over
    # it, which also hides the stars behind it. The sky is flat over its top
    # 30%, and the moon's layer is pinned to the top and scaled by at most
    # height / 1000, so the disc (down to y 280) always lies in that flat
    # band: it matches the sky at every window shape.
    top_sky = "#1E1F29"
    defs = gradient("night", [(0, top_sky), (0.3, top_sky), (0.6, "#282A36"), (1, "#3A2E4F")])
    moon = (
        # Opaque, in the color it had at 92% over the sky: no star shows through.
        '<circle cx="1260" cy="210" r="110" fill="#E6E6E1"/>'
        f'<circle cx="1305" cy="180" r="100" fill="{top_sky}"/>'
    )
    # The pines stand on the far hill's ridge (their feet a little into it),
    # wherever the window cuts the span; the near hill comes in front.
    back = (780, 90, 1040)
    pines = []
    first = math.floor((SPAN_LEFT - 30) / 74)
    for i in range(first, math.ceil((SPAN_RIGHT - 30) / 74) + 1):
        x = 30 + i * 74 + rng.uniform(-14, 14)
        h = rng.uniform(70, 150)
        base_y = wave_y(x, *back) + 14
        pines.append(f'<polygon points="{x - h / 5:.0f},{base_y:.0f} {x:.0f},{base_y - h:.0f} '
                     f'{x + h / 5:.0f},{base_y:.0f}" fill="#191A21"/>')
    hills = wave(*back, "#44475A") + "".join(pines) + wave(880, 60, 1640, "#21222C")
    # The bats share one layer, so boxes kept apart here stay apart at every
    # window shape; they keep off the moon too.
    bats, boxes = [], [(1130, 80, 260, 260)]  # the moon, and a margin round it
    while len(bats) < 7:
        x, y, s = rng.uniform(700, 1150), rng.uniform(220, 520), rng.uniform(0.6, 1.2)
        box = (x - 12, y - 16 * s - 12, 72 * s + 24, 26 * s + 24)  # the wings' reach, plus a gap
        if any(_overlap(box, other) for other in boxes):
            continue
        boxes.append(box)
        bats.append(
            f'<path transform="translate({x:.0f} {y:.0f}) scale({s:.2f})" fill="#BD93F9" opacity="0.7" '
            'd="M0 0 Q10 -14 22 -4 Q30 -16 36 -2 Q42 -16 50 -4 Q62 -14 72 0 Q54 -2 44 10 Q36 4 28 10 Q18 -2 0 0Z"/>'
        )
    return svg("url(#night)", [
        (TOP, sky_stars(rng, 140, "#F8F8F2")),
        (TOP_RIGHT, moon + "".join(bats)),
        (BOTTOM, hills),
    ], defs)


def _overlap(first, second):
    """Whether two (x, y, width, height) boxes touch."""
    return (first[0] < second[0] + second[2] and second[0] < first[0] + first[2]
            and first[1] < second[1] + second[3] and second[1] < first[1] + first[3])


#: How far down a TOP layer can show: a window 2.5 times as tall as wide.
TALL_SKY = 4000


def sky_stars(rng, count, color):
    """Stars over the whole sky a TOP layer can show, at ``count`` per 1600 x 600.

    A wide window shows the span's full width but only the box's height; a
    tall one shows the box's width but far down (to :data:`TALL_SKY`). Both
    parts are filled at one density, so no edge shows; the hills, in front,
    hide what falls behind them. One path per opacity keeps the file small.
    """
    density = count / (WIDTH * 600)
    parts = ((SPAN_LEFT, 0, SPAN_RIGHT - SPAN_LEFT, HEIGHT),
             (-100, HEIGHT, WIDTH + 200, TALL_SKY - HEIGHT))
    by_opacity = {}
    for x0, y0, w, h in parts:
        for _ in range(round(density * w * h)):
            x, y = x0 + rng.uniform(0, w), y0 + rng.uniform(0, h)
            r = round(rng.uniform(1, 3) * 2) / 2
            o = round(rng.uniform(0.4, 1.0), 1)
            by_opacity.setdefault(o, []).append(
                f"M{x - r:.0f} {y:.0f}a{r:g} {r:g} 0 1 0 {2 * r:g} 0a{r:g} {r:g} 0 1 0 {-2 * r:g} 0")
    return "".join(f'<path d="{"".join(arcs)}" fill="{color}" opacity="{o:.1f}"/>'
                   for o, arcs in sorted(by_opacity.items()))


def kitty():
    rng = random.Random(3)
    defs = gradient("dusk", [(0, "#2A2438"), (0.7, "#352B45"), (1, "#3E3050")])
    sparkles = []
    for _ in range(wide(40)):
        x, y = rng.uniform(SPAN_LEFT, SPAN_RIGHT), rng.uniform(0, 700)
        color = rng.choice(["#F5C2E7", "#B4BEFE", "#F9E2AF", "#A6E3A1"])
        r = rng.uniform(2, 5)
        sparkles.append(f'<circle cx="{x:.0f}" cy="{y:.0f}" r="{r:.1f}" fill="{color}" opacity="0.7"/>')
    hearts = []
    for x, y, s in ((300, 260, 1.0), (760, 180, 0.7), (520, 520, 0.6)):
        hearts.append(
            f'<path transform="translate({x} {y}) scale({s})" fill="#F5C2E7" opacity="0.5" '
            'd="M0 12 C-20 -8 -40 12 0 44 C40 12 20 -8 0 12Z"/>'
        )
    # The cat, sitting beside a ball of yarn in the lower right: our shapes.
    cat = (
        '<ellipse cx="1210" cy="910" rx="300" ry="50" fill="#4A3B5C"/>'
        '<g transform="translate(1250 760)">'
        # tail
        '<path d="M110 120 Q200 110 190 30 Q182 -10 150 0" fill="none" stroke="#F2CDCD" '
        'stroke-width="30" stroke-linecap="round"/>'
        # body
        '<ellipse cx="20" cy="80" rx="120" ry="95" fill="#F2CDCD"/>'
        '<ellipse cx="20" cy="105" rx="70" ry="60" fill="#FFE4E1"/>'
        # head
        '<circle cx="20" cy="-40" r="85" fill="#F2CDCD"/>'
        '<polygon points="-50,-90 -60,-175 5,-118" fill="#F2CDCD"/>'
        '<polygon points="35,-118 100,-175 90,-90" fill="#F2CDCD"/>'
        '<polygon points="-42,-100 -48,-150 -10,-115" fill="#F5C2E7"/>'
        '<polygon points="50,-115 88,-150 82,-100" fill="#F5C2E7"/>'
        # eyes open, nose, mouth, blush, whiskers
        '<circle cx="-12" cy="-45" r="10" fill="#45475A"/><circle cx="52" cy="-45" r="10" fill="#45475A"/>'
        '<circle cx="-9" cy="-49" r="3" fill="#FFFFFF"/><circle cx="55" cy="-49" r="3" fill="#FFFFFF"/>'
        '<path d="M13 -22 L27 -22 L20 -13Z" fill="#E78284"/>'
        '<path d="M20 -13 Q13 -2 3 -6 M20 -13 Q27 -2 37 -6" stroke="#45475A" stroke-width="4" fill="none" stroke-linecap="round"/>'
        '<ellipse cx="-38" cy="-18" rx="15" ry="8" fill="#F5C2E7" opacity="0.8"/>'
        '<ellipse cx="78" cy="-18" rx="15" ry="8" fill="#F5C2E7" opacity="0.8"/>'
        '<path d="M-60 -25 L-110 -35 M-60 -15 L-110 -12 M100 -25 L150 -35 M100 -15 L150 -12" '
        'stroke="#C9B8D6" stroke-width="3" stroke-linecap="round"/>'
        # front paws
        '<ellipse cx="-20" cy="165" rx="30" ry="18" fill="#FFE4E1"/>'
        '<ellipse cx="55" cy="165" rx="30" ry="18" fill="#FFE4E1"/>'
        '</g>'
        # the ball of yarn and its loose thread
        '<circle cx="1030" cy="880" r="46" fill="#94E2D5"/>'
        '<path d="M995 860 Q1030 840 1065 870 M990 885 Q1030 865 1072 893 M1000 905 Q1030 890 1060 912" '
        'stroke="#6CBFB2" stroke-width="5" fill="none"/>'
        '<path d="M1074 890 Q1110 930 1150 905" stroke="#94E2D5" stroke-width="5" fill="none"/>'
    )
    paws = []
    for x, y, a in ((180, 900, -20), (330, 860, -10), (480, 905, -25)):
        paws.append(
            f'<g transform="translate({x} {y}) rotate({a})" fill="#F5C2E7" opacity="0.35">'
            '<ellipse cx="0" cy="0" rx="22" ry="18"/><circle cx="-20" cy="-24" r="8"/>'
            '<circle cx="-6" cy="-32" r="8"/><circle cx="10" cy="-32" r="8"/><circle cx="23" cy="-23" r="8"/></g>'
        )
    return svg("url(#dusk)", [
        (TOP, "".join(sparkles)),
        (TOP_LEFT, "".join(hearts)),
        (BOTTOM_LEFT, "".join(paws)),
        (BOTTOM_RIGHT, cat),
    ], defs)


def neon():
    defs = (
        gradient("sky", [(0, "#0D0221"), (0.6, "#1B0838"), (1, "#2A0B4A")])
        + gradient("sun", [(0, "#F9C80E"), (0.5, "#FF2A6D"), (1, "#7B2FF7")])
    )
    sun = ['<circle cx="800" cy="520" r="230" fill="url(#sun)"/>']
    for i, y in enumerate(range(560, 760, 26)):
        sun.append(f'<rect x="560" y="{y}" width="480" height="{6 + i * 2}" fill="#1B0838"/>')
    horizon = 640
    span = SPAN_RIGHT - SPAN_LEFT
    grid = [f'<rect x="{SPAN_LEFT}" y="{horizon}" width="{span}" height="{HEIGHT - horizon}" fill="#0D0221"/>']
    # Lines from the vanishing point, three times as far apart at the bottom
    # edge as at the box's: as many as reach the bottom inside the span.
    reach = math.ceil(max(800 - SPAN_LEFT, SPAN_RIGHT - 800) / 360)
    for i in range(-reach, reach + 1):
        grid.append(f'<line x1="800" y1="{horizon}" x2="{800 + i * 360}" y2="{HEIGHT}" stroke="#FF2A6D" '
                    'stroke-width="2" opacity="0.7"/>')
    y, step = horizon + 6, 6
    while y < HEIGHT:
        grid.append(f'<line x1="{SPAN_LEFT}" y1="{y:.0f}" x2="{SPAN_RIGHT}" y2="{y:.0f}" stroke="#05D9E8" '
                    'stroke-width="2" opacity="0.6"/>')
        step *= 1.35
        y += step
    # The two ranges either side of the sun, repeated outward every box width.
    ranges = (
        '<path d="M0 640 L180 520 L320 600 L470 480 L620 640Z" fill="#2A0B4A" stroke="#05D9E8" stroke-width="2" opacity="0.9"/>'
        '<path d="M980 640 L1130 470 L1280 590 L1420 500 L1600 640Z" fill="#2A0B4A" stroke="#05D9E8" stroke-width="2" opacity="0.9"/>'
    )
    mountains = "".join(
        f'<g transform="translate({offset} 0)">{ranges}</g>' if offset else ranges
        for offset in range(math.floor(SPAN_LEFT / WIDTH) * WIDTH, SPAN_RIGHT, WIDTH)
    )
    rng = random.Random(4)
    return svg("url(#sky)", [
        (TOP, stars(rng, 90, "#D1F7FF", 0, 420)),
        (BOTTOM, "".join(sun) + mountains + "".join(grid)),
    ], defs)


def tokyo_night():
    rng = random.Random(5)
    defs = gradient("night", [(0, "#16161E"), (0.55, "#1A1B26"), (1, "#24283B")])
    moon = '<circle cx="250" cy="180" r="60" fill="#C0CAF5" opacity="0.85"/>'
    sky = stars(rng, 110, "#C0CAF5", 0, 520)
    city = []
    for layer_index, (color, base, low, high, wmin, wmax) in enumerate((
        ("#1F2335", 760, 180, 420, 60, 140),
        ("#16161E", 860, 120, 360, 50, 120),
    )):
        x = SPAN_LEFT - 20
        windows = {}
        while x < SPAN_RIGHT:
            w = rng.randint(wmin, wmax)
            h = rng.randint(low, high)
            top = base - h
            city.append(f'<rect x="{x}" y="{top}" width="{w}" height="{HEIGHT - top}" fill="{color}"/>')
            for wy in range(top + 18, base - 10, 26):
                for wx in range(x + 10, x + w - 14, 20):
                    if rng.random() < 0.28:
                        lit = rng.choice(["#7AA2F7", "#BB9AF7", "#FF9E64", "#E0AF68", "#7DCFFF"])
                        windows.setdefault(lit, []).append(f"M{wx} {wy}h8v12h-8z")
            x += w + rng.randint(4, 18)
        # One path per color: thousands of little rects are slow to draw at
        # an ultrawide's size, one path each is not.
        for lit, squares in windows.items():
            city.append(f'<path d="{"".join(squares)}" fill="{lit}" '
                        f'opacity="{0.5 + 0.4 * layer_index:.2f}"/>')
    span = SPAN_RIGHT - SPAN_LEFT
    water = (f'<rect x="{SPAN_LEFT}" y="860" width="{span}" height="140" fill="#1A1B26"/>'
             f'<rect x="{SPAN_LEFT}" y="860" width="{span}" height="3" fill="#7AA2F7" opacity="0.4"/>')
    return svg("url(#night)", [
        (TOP, sky),
        (TOP_LEFT, moon),
        (BOTTOM, "".join(city) + water),
    ], defs)


def _quad(p0, p1, p2, t):
    """The point at ``t`` on a quadratic curve, and the angle of its tangent there."""
    x = (1 - t) ** 2 * p0[0] + 2 * (1 - t) * t * p1[0] + t * t * p2[0]
    y = (1 - t) ** 2 * p0[1] + 2 * (1 - t) * t * p1[1] + t * t * p2[1]
    dx = 2 * (1 - t) * (p1[0] - p0[0]) + 2 * t * (p2[0] - p1[0])
    dy = 2 * (1 - t) * (p1[1] - p0[1]) + 2 * t * (p2[1] - p1[1])
    return x, y, math.degrees(math.atan2(dy, dx))


def _leaf(length, width):
    """A pointed leaf along +x from the origin."""
    return (f"M0 0 Q{length * 0.45:.0f} {-width:.0f} {length:.0f} 0 "
            f"Q{length * 0.45:.0f} {width:.0f} 0 0Z")


def _fern(base, bend, tip, color, leaflet, opacity=1.0):
    """A frond: a curved stem with paired leaflets shrinking toward the tip."""
    out = [f'<g opacity="{opacity:.2f}">',
           f'<path d="M{base[0]} {base[1]} Q{bend[0]} {bend[1]} {tip[0]} {tip[1]}" '
           f'stroke="{color}" stroke-width="3" fill="none"/>']
    steps = 16
    for i in range(1, steps):
        t = i / steps
        x, y, angle = _quad(base, bend, tip, t)
        size = leaflet * (1 - t * 0.75)
        for side in (-62, 62):
            out.append(f'<path transform="translate({x:.0f} {y:.0f}) rotate({angle + side:.0f})" '
                       f'd="{_leaf(size, size * 0.3)}" fill="{color}"/>')
    out.append("</g>")
    return "".join(out)


def _broad_leaf(clip, x, y, angle, length, color, vein, notch):
    """A broad leaf on a stalk, notched at the edges: the monstera's mood, our own outline.

    ``clip`` names the clip path that keeps the notches inside the leaf, so
    it must be unique in the document.
    """
    width = length * 0.42
    tip = length * 1.1
    notches = []
    for i in range(1, 5):
        at = tip * (0.2 + i * 0.14)
        # How wide the leaf is there, so each notch starts past the edge.
        t = at / tip
        edge = 2 * width * t * (1 - t) * 1.1
        for side in (-1, 1):
            notches.append(f"M{at + length * 0.06:.0f} {side * edge * 1.3:.0f} "
                           f"L{at:.0f} {side * edge * 0.45:.0f}")
    return (
        f'<g transform="translate({x:.0f} {y:.0f}) rotate({angle:.0f})">'
        f'<clipPath id="{clip}"><path d="{_leaf(tip, width)}"/></clipPath>'
        f'<path d="{_leaf(tip, width)}" fill="{color}"/>'
        f'<path d="M0 0 L{length:.0f} 0" stroke="{vein}" stroke-width="2.5" opacity="0.7"/>'
        f'<path d="{" ".join(notches)}" stroke="{notch}" stroke-width="7" '
        f'stroke-linecap="round" clip-path="url(#{clip})"/></g>'
    )


def _stem(base, bend, tip, color, leaf_color, leaves, size):
    """A leafy stem: small leaves alternating up a curved stalk."""
    out = [f'<path d="M{base[0]} {base[1]} Q{bend[0]} {bend[1]} {tip[0]} {tip[1]}" '
           f'stroke="{color}" stroke-width="3" fill="none"/>']
    for i in range(1, leaves + 1):
        x, y, angle = _quad(base, bend, tip, i / (leaves + 1))
        side = -50 if i % 2 else 50
        out.append(f'<path transform="translate({x:.0f} {y:.0f}) rotate({angle + side:.0f})" '
                   f'd="{_leaf(size, size * 0.35)}" fill="{leaf_color}"/>')
    return "".join(out)


def _bud(x, y, height, color, stalk, lean=0):
    return (f'<path d="M{x} {y} Q{x + lean / 2} {y - height / 2} {x + lean} {y - height}" '
            f'stroke="{stalk}" stroke-width="2.5" fill="none"/>'
            f'<ellipse cx="{x + lean}" cy="{y - height - 6}" rx="6" ry="9" fill="{color}"/>')


def _pine(x, base, height, color):
    tiers = []
    for t in range(4):
        top = base - height + t * height / 5
        spread = height * (0.12 + t * 0.06)
        tiers.append(f"M{x - spread:.0f} {top + height / 3.2:.0f} L{x} {top:.0f} "
                     f"L{x + spread:.0f} {top + height / 3.2:.0f}Z")
    return f'<path d="{" ".join(tiers)}" fill="{color}"/>'


def botanical(rng, c, prefix):
    """Rosé Pine's scene, in the palette ``c``: the layers and their defs.

    The sky is a gradient that stretches; a soft glow, the ground and a few
    sprouts run the whole span along the bottom; the plants grow in the two
    bottom corners, standing on the ground line, so the middle of the
    window stays clear for the covers. ``prefix`` keeps the
    ids of one variant apart from another's.
    """
    rose, gold = c["glow"]
    strength = c["glow_strength"]
    # Clear at the top, warming to rose and then gold at the horizon (the
    # ground line, 73% of the way down the band).
    defs = gradient(f"{prefix}sky", c["sky"]) + (
        f'<linearGradient id="{prefix}glow" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0" stop-color="{rose}" stop-opacity="0"/>'
        f'<stop offset="0.45" stop-color="{rose}" stop-opacity="{strength * 0.6:.2f}"/>'
        f'<stop offset="0.73" stop-color="{gold}" stop-opacity="{strength:.2f}"/>'
        f'<stop offset="1" stop-color="{gold}" stop-opacity="0"/></linearGradient>'
    )
    span = SPAN_RIGHT - SPAN_LEFT
    glow = f'<rect x="{SPAN_LEFT}" y="560" width="{span}" height="440" fill="url(#{prefix}glow)"/>'
    ground_line = (880, 14, 2400)
    ground = (f'<g opacity="0.5">{wave(ground_line[0] - 2, *ground_line[1:], c["rim"])}</g>'
              + wave(*ground_line, c["ground"]))
    sprouts = []
    for _ in range(wide(10)):
        x = rng.uniform(SPAN_LEFT, SPAN_RIGHT)
        if 300 < x < 1300:
            continue  # the middle stays clear
        y = wave_y(x, *ground_line) + 6
        h = rng.uniform(10, 22)
        sprouts.append(f"M{x:.0f} {y:.0f} q-3 {-h / 2:.0f} -8 {-h:.0f} "
                       f"M{x:.0f} {y:.0f} q3 {-h / 2:.0f} 8 {-h:.0f}")
    sprout_path = (f'<path d="{" ".join(sprouts)}" stroke="{c["pine"]}" stroke-width="2" '
                   'fill="none"/>')

    def leaf(name, *args):
        return _broad_leaf(f"{prefix}{name}", *args, c["vein"], c["notch"])

    left = "".join([
        _pine(70, 880, 330, c["far_pine"]),
        _pine(150, 885, 230, c["near_pine"]),
        _fern((40, 900), (60, 640), (250, 470), c["pine"], 46),
        _fern((120, 900), (140, 720), (330, 620), c["foam"], 34, 0.85),
        leaf("l1", 20, 860, -48, 230, c["pine"]),
        leaf("l2", 150, 890, -28, 190, c["deep"]),
        _stem((260, 895), (250, 760), (340, 690), c["pine"], c["rose"], 7, 34),
        _fern((10, 880), (0, 700), (90, 560), c["frond"], 26, 0.55),
        _bud(300, 895, 70, c["rose"], c["pine"], 8), _bud(345, 897, 48, c["gold"], c["pine"], -6),
        _bud(390, 898, 30, c["iris"], c["pine"], 4),
    ])
    right = "".join([
        _pine(90, 870, 380, c["far_pine"]),
        _pine(185, 880, 260, c["near_pine"]),
        leaf("r1", 10, 880, -40, 260, c["deep"]),
        _fern((60, 890), (40, 620), (220, 440), c["foam"], 44, 0.8),
        _stem((170, 890), (150, 740), (260, 640), c["pine"], c["foam"], 8, 32),
        _fern((140, 895), (200, 760), (360, 700), c["pine"], 30),
        leaf("r2", 120, 892, -18, 160, c["pine"]),
        _fern((30, 875), (110, 690), (150, 540), c["frond"], 24, 0.5),
        _bud(280, 893, 60, c["rose"], c["pine"], -6), _bud(320, 895, 38, c["iris"], c["pine"], 5),
        _bud(360, 896, 26, c["gold"], c["pine"]),
    ])
    layers = [
        (BOTTOM, glow + ground + sprout_path),
        (BOTTOM_LEFT, left),
        # Drawn as the left one is, then mirrored onto the right edge of the box.
        (BOTTOM_RIGHT, f'<g transform="translate({WIDTH} 0) scale(-1 1)">{right}</g>'),
    ]
    if c.get("stars"):
        layers.insert(0, (TOP, stars(rng, 50, c["stars"], 0, 380, opacity=(0.2, 0.6))))
    return f"url(#{prefix}sky)", layers, defs


def rose_pine():
    sky, layers, defs = botanical(random.Random(6), {
        "sky": [(0, "#191724"), (0.45, "#1F1D2E"), (0.72, "#2A2539"), (0.86, "#3A2F44"),
                (1, "#3A2F44")],
        "glow": ("#EBBCBA", "#F6C177"), "glow_strength": 0.22,
        "stars": "#E0DEF4", "ground": "#15131F", "rim": "#31748F",
        "pine": "#31748F", "deep": "#286479", "foam": "#9CCFD8", "rose": "#EBBCBA",
        "gold": "#F6C177", "iris": "#C4A7E7", "frond": "#E0DEF4",
        "far_pine": "#1F2D3D", "near_pine": "#22384A", "vein": "#9CCFD8", "notch": "#1F1D2E",
    }, "rp-")
    return svg(sky, layers, defs)


def rose_pine_dawn():
    sky, layers, defs = botanical(random.Random(7), {
        "sky": [(0, "#FAF4ED"), (0.5, "#F7F0EA"), (0.75, "#F4E6DF"), (0.88, "#F2DFD6"),
                (1, "#F2DFD6")],
        "glow": ("#D7827E", "#EA9D34"), "glow_strength": 0.18,
        "ground": "#E9DED6", "rim": "#286983",
        "pine": "#286983", "deep": "#1F5A70", "foam": "#56949F", "rose": "#D7827E",
        "gold": "#EA9D34", "iris": "#907AA9", "frond": "#575279",
        "far_pine": "#DFDAD9", "near_pine": "#CECACD", "vein": "#FAF4ED", "notch": "#F4E6DF",
    }, "rpd-")
    return svg(sky, layers, defs)
@dataclass(frozen=True)
class Range:
    low: float
    high: float

    def pick(self, rng):
        return rng.uniform(self.low, self.high)


@dataclass(frozen=True)
class MountainLayer:
    """One ridge of a procedural mountain range; every knob is here."""

    fill: str
    valley: float               # y of the valleys between peaks
    rise: Range                 # peak height above the valley, px
    lean: Range = Range(0.6, 1.0)   # slope width / peak height, per side; lower is pointier
    spread: float = 1.0         # widens every slope: fewer, broader peaks
    ledge_chance: float = 0.35  # odds a peak has a flatter ledge partway up one side
    valley_jitter: float = 15   # valleys go up or down by up to this much
    snow: str = ""              # cap color; "" for no snow
    snow_line: float = 0        # y the snow reaches down to (higher peaks, deeper caps)
    snow_line_jitter: float = 25    # the snow line moves by up to this much per peak
    snow_min: float = 20        # a peak reaching less far above the snow line gets no snow, px
    snow_max: float = 0.4       # the deepest cap, as a share of the peak's height
    snow_skip: float = 0.0      # odds a snowy peak gets no snow anyway
    teeth: Range = Range(1, 3.4)    # tongues of snow down the cap's lower edge
    tooth_depth: Range = Range(0.1, 0.35)   # how far a tongue runs below the cap, as a share of it
    notch_depth: Range = Range(0.05, 0.2)   # how far a notch cuts back up into the cap
    snow_opacity: float = 0.85


#: Nord's range, back to front: each layer a step darker in Nord's grey scale.
NORD_SEED = 6
NORD_SLIDE = 200        # how far a ridge may slide sideways to keep its peaks apart
NORD_CANDIDATES = 12    # ridges tried per layer; the best-spaced one is kept
NORD_LAYERS = (
    MountainLayer("#4C566A", valley=770, rise=Range(80, 250), spread=1.1,
                  snow="#8FBCBB", snow_line=650),
    MountainLayer("#434C5E", valley=830, rise=Range(60, 190), spread=1.2,
                  snow="#88C0D0", snow_line=745, snow_skip=0.1),
    MountainLayer("#3B4252", valley=900, rise=Range(50, 140), spread=1.4,
                  snow="#8FBCBB", snow_line=830, snow_skip=0.25, snow_max=0.3,
                  teeth=Range(1, 2.4)),
    MountainLayer("#2E3440", valley=960, rise=Range(30, 70), spread=2.4, ledge_chance=0.2),
)
#: Nord Light's range: the same mountains in daylight, far ridges hazier
#: (closer to the pale sky), white snow.
NORD_LIGHT_LAYERS = tuple(
    replace(layer, fill=fill, snow=snow)
    for layer, fill, snow in zip(NORD_LAYERS, ("#C7D0DD", "#AEB9CA", "#95A2B7", "#7B88A1"),
                                 ("#F8F9FB", "#F3F5F8", "#ECEFF4", ""))
)


def _ridge(rng, layer):
    """A ridge's outline across the whole span, and a slide's worth past it."""
    valley = layer.valley
    x = SPAN_LEFT - NORD_SLIDE
    pts = [(x, valley + rng.uniform(-1, 1) * layer.valley_jitter)]
    while x < SPAN_RIGHT + NORD_SLIDE:
        rise = layer.rise.pick(rng)
        left = rise * layer.lean.pick(rng) * layer.spread
        right = rise * layer.lean.pick(rng) * layer.spread
        base = pts[-1][1]
        if rng.random() < layer.ledge_chance:  # still climbing, only flatter for a while
            climb = base - valley + rise
            pts.append((x + left * 0.4, base - climb * 0.5))
            pts.append((x + left * 0.65, base - climb * 0.6))
        pts.append((x + left, valley - rise))
        x += left + right
        pts.append((x, valley + rng.uniform(-1, 1) * layer.valley_jitter))
    return pts


def _peaks(pts):
    """(index, x) of every peak inside the span."""
    return [(i, pts[i][0]) for i in range(1, len(pts) - 1)
            if pts[i][1] < pts[i - 1][1] and pts[i][1] < pts[i + 1][1]
            and SPAN_LEFT <= pts[i][0] <= SPAN_RIGHT]


def _placed(rng, layer, behind):
    """The best-spaced of a few candidate ridges, each slid to every offset.

    "Best" is the one whose peaks keep farthest from the peaks behind it (the
    nearest layer counting fully, further ones for less), so no mountain
    stacks right on top of another.
    """
    def gap(pts):
        return min((abs(a - b) * weight for xs, weight in behind
                    for _, a in _peaks(pts) for b in xs), default=WIDTH)

    candidates = (_ridge(rng, layer) for _ in range(NORD_CANDIDATES))
    moved = ([(x + shift, y) for x, y in pts]
             for pts in candidates for shift in range(-NORD_SLIDE, NORD_SLIDE + 1, 5))
    return max(moved, key=gap)


def _snow_cap(rng, layer, left, peak, right):
    """A cap from ``peak`` down to the snow line, its lower edge in tongues."""
    (px, py) = peak
    rise = layer.valley - py
    if rng.random() < layer.snow_skip:
        return ""
    line = layer.snow_line + rng.uniform(-1, 1) * layer.snow_line_jitter
    if line - py < layer.snow_min:  # the peak barely reaches the snow line: bare rock
        return ""
    depth = min(line - py, rise * layer.snow_max)

    def down(toward, d):  # the point ``d`` below the peak on the slope to ``toward``
        tx, ty = toward
        t = min(1.0, d / (ty - py))
        return px + t * (tx - px), py + t * (ty - py)

    def surface(x):  # the mountain's outline at ``x``, near the peak
        tx, ty = left if x < px else right
        return py + (ty - py) * (x - px) / (tx - px) if tx != px else py

    # Each side ends at its own depth, so caps are never quite symmetric.
    lx, ly = down(left, depth * rng.uniform(0.75, 1.15))
    rx, ry = down(right, depth * rng.uniform(0.75, 1.15))
    edge = [(lx, ly)]
    teeth = round(layer.teeth.pick(rng))
    # Along the edge: a tongue running down, a notch back up, ... a tongue.
    for j in range(1, 2 * teeth):
        t = j / (2 * teeth)
        x, y = lx + (rx - lx) * t, ly + (ry - ly) * t
        if j % 2:  # a tongue
            y += depth * layer.tooth_depth.pick(rng)
        else:  # a notch, never so high that the cap turns into a chevron
            y -= depth * layer.notch_depth.pick(rng)
        edge.append((x, max(y, surface(x) + 4, py + depth * 0.55)))
    edge.append((rx, ry))
    outline = [(px, py), *edge[::-1]]
    return ('<path d="M' + " L".join(f"{x:.0f} {y:.0f}" for x, y in outline)
            + f'Z" fill="{layer.snow}" opacity="{layer.snow_opacity}"/>')


def _aurora(color, opacity):
    """One wide, faint band across the span's sky.

    Its edges are sums of waves whose lengths share no common period, so
    nothing repeats across an ultrawide.
    """
    def edge(x, base, phase):
        return (base + 45 * math.sin(x / 470 + phase) + 25 * math.sin(x / 183 + 2.1 * phase)
                + 35 * math.sin(x / 1290 + 0.7 * phase))

    xs = range(SPAN_LEFT, SPAN_RIGHT + 1, 40)
    top = [(x, edge(x, 280, 0.4)) for x in xs]
    # The band's thickness wanders too, but never closes up.
    bottom = [(x, y + 70 + 30 * math.sin(x / 610 + 1.2) + 15 * math.sin(x / 233))
              for x, y in reversed(top)]
    return ('<path d="M' + " L".join(f"{x} {y:.0f}" for x, y in top + bottom)
            + f'Z" fill="{color}" opacity="{opacity}"/>')


def _mountains(layers, seed):
    """The procedural range: ridges back to front, spanning the window."""
    rng = random.Random(seed)
    shapes, behind = [], []
    for layer in layers:
        pts = _placed(rng, layer, behind)
        behind = [([x for _, x in _peaks(pts)], 1.0)] + [(xs, w * 1.6) for xs, w in behind]
        shapes.append('<path d="M' + " L".join(f"{x:.0f} {y:.0f}" for x, y in pts)
                      + f' V{HEIGHT} H{pts[0][0]:.0f}Z" fill="{layer.fill}"/>')
        if layer.snow:
            for i, _ in _peaks(pts):
                shapes.append(_snow_cap(rng, layer, pts[i - 1], pts[i], pts[i + 1]))
    return "".join(shapes)


def nord():
    # Very abstract: flat, matte ridges in Nord's own grey scale, each a step
    # lighter toward the back, snow caps in the frost blues, and one faint
    # aurora band. The range spans the window along the bottom, low enough
    # that the covers above stay clear; the aurora spans the sky.
    # Tweak the range through NORD_LAYERS and the NORD_* values above.
    defs = gradient("polar", [(0, "#22262e"), (1, "#2a2f39")])
    return svg("url(#polar)", [
        (TOP, _aurora("#8FBCBB", 0.10)),
        (BOTTOM, _mountains(NORD_LAYERS, NORD_SEED)),
    ], defs)



def nord_light():
    # Nord's mountains in daylight: a pale Snow Storm sky, no aurora.
    defs = gradient("day", [(0, "#D8DEE9"), (0.6, "#E5E9F0"), (1, "#ECEFF4")])
    return svg("url(#day)", [(BOTTOM, _mountains(NORD_LIGHT_LAYERS, NORD_SEED))], defs)
# Two invaders of our own: a one-eyed walker and a domed jelly. "#" is the
# body, "w" the white of an eye and "o" its dark; neither is any arcade game's
# sprite.
_CYCLOPS = (
    "...####...",
    ".########.",
    "###wwww###",
    "###woow###",
    "###wwww###",
    ".########.",
    "..#.##.#..",
    ".#..##..#.",
    "#..#..#..#",
)
_JELLY = (
    "...####...",
    ".########.",
    "##o####o##",
    "##########",
    ".#.#..#.#.",
    "#..#..#..#",
    ".#..##..#.",
)
_BUNKER = ("..######..", ".########.", "##########", "###....###", "##......##")
_CANNON = ("....##....", "...####...", ".########.", "##########", "##########")


def _pixels(rows, x, y, cell, colors):
    """A pixel sprite as one path per color: ``colors`` maps a cell's letter to its fill.

    Whole design units and ``crispEdges``, so the squares stay squares when an
    ultrawide window scales the layer up.
    """
    paths = {}
    for r, line in enumerate(rows):
        for c, ch in enumerate(line):
            if ch in colors:
                paths.setdefault(colors[ch], []).append(
                    f"M{x + c * cell} {y + r * cell}h{cell}v{cell}h-{cell}z")
    return "".join(f'<path d="{"".join(d)}" fill="{fill}"/>' for fill, d in paths.items())


def _crisp(body):
    return f'<g shape-rendering="crispEdges">{body}</g>'


def _gruvbox(p, seed):
    """The Gruvbox scene: invaders in the top corners, a cannon, bunkers and hills."""
    rng = random.Random(seed)
    defs = gradient("sky", p["sky"])
    # Pixel stars across the whole span: small squares, one path per color.
    dots = {}
    for _ in range(wide(80)):
        px, py = rng.randint(SPAN_LEFT, SPAN_RIGHT), rng.randint(0, 760)
        size = rng.choice([3, 4, 6])
        dots.setdefault(rng.choice(p["stars"]), []).append(f"M{px} {py}h{size}v{size}h-{size}z")
    sky = "".join(f'<path d="{"".join(d)}" fill="{c}" opacity="0.6"/>' for c, d in dots.items())

    def invader(rows, x, y, cell, color):
        return _pixels(rows, x, y, cell, {"#": color, "w": p["eye_white"], "o": p["eye"]})

    def shot(x, y):
        return _pixels(("#.", ".#", "#.", ".#", "#."), x, y, 6, {"#": p["shot"]})

    left = (invader(_CYCLOPS, 70, 70, 14, p["invaders"][0])
            + invader(_JELLY, 250, 150, 12, p["invaders"][1])
            + invader(_JELLY, 90, 300, 10, p["invaders"][2])
            + shot(174, 430))
    right = (invader(_CYCLOPS, 1390, 90, 14, p["invaders"][2])
             + invader(_JELLY, 1250, 210, 11, p["invaders"][0])
             + invader(_CYCLOPS, 1440, 330, 10, p["invaders"][1])
             + shot(1324, 330) + shot(1494, 460))
    # Chunky stepped hills and a flat ground strip across the whole span.
    ground = []
    x, step = SPAN_LEFT, 40
    while x < SPAN_RIGHT:
        w = step * rng.randint(2, 4)
        h = 40 + 40 * rng.randint(0, 3)
        ground.append(f"M{x} {900 - h}h{w}v{h}h-{w}z")
        x += w
    span = SPAN_RIGHT - SPAN_LEFT
    floor = (f'<path d="{"".join(ground)}" fill="{p["hills"]}"/>'
             f'<rect x="{SPAN_LEFT}" y="900" width="{span}" height="100" fill="{p["ground"]}"/>'
             f'<rect x="{SPAN_LEFT}" y="900" width="{span}" height="8" fill="{p["ground_edge"]}"/>')
    # Bunkers stand in the bottom corners with the cannon, not in the wide
    # layer: there they would slide under the cannon as the window widens.
    def bunkers(*xs):
        return "".join(_pixels(_BUNKER, bx, 840, 12, {"#": p["bunker"]}) for bx in xs)

    cannon = (bunkers(120, 640) + _pixels(_CANNON, 360, 840, 12, {"#": p["cannon"]})
              + f'<rect x="417" y="790" width="6" height="34" fill="{p["invaders"][1]}"/>')
    return svg("url(#sky)", [
        (TOP, _crisp(sky)),
        (BOTTOM, _crisp(floor)),
        (BOTTOM_LEFT, _crisp(cannon)),
        (BOTTOM_RIGHT, _crisp(bunkers(1000, 1360))),
        (TOP_LEFT, _crisp(left)),
        (TOP_RIGHT, _crisp(right)),
    ], defs)


GRUVBOX = {
    "sky": [(0, "#1D2021"), (0.6, "#282828"), (1, "#32302F")],
    "stars": ["#EBDBB2", "#EBDBB2", "#FABD2F", "#8EC07C"],
    "invaders": ["#FE8019", "#FABD2F", "#8EC07C"],
    "eye_white": "#EBDBB2", "eye": "#282828", "shot": "#FB4934",
    "hills": "#3C3836", "ground": "#504945", "ground_edge": "#665C54",
    "bunker": "#665C54", "cannon": "#83A598",
}


def gruvbox():
    return _gruvbox(GRUVBOX, 6)


#: The light palette's faded accents, which stay readable on cream.
GRUVBOX_LIGHT = {
    "sky": [(0, "#F9F5D7"), (0.6, "#FBF1C7"), (1, "#F2E5BC")],
    "stars": ["#D5C4A1", "#D5C4A1", "#B57614", "#427B58"],
    "invaders": ["#AF3A03", "#B57614", "#427B58"],
    "eye_white": "#FBF1C7", "eye": "#3C3836", "shot": "#9D0006",
    "hills": "#EBDBB2", "ground": "#D5C4A1", "ground_edge": "#BDAE93",
    "bunker": "#BDAE93", "cannon": "#076678",
}


def gruvbox_light():
    return _gruvbox(GRUVBOX_LIGHT, 7)
#: Ethan Schoonover's Solarized palette (https://ethanschoonover.com/solarized).
SOLARIZED = {
    "base03": "#002B36", "base02": "#073642", "base01": "#586E75", "base00": "#657B83",
    "base0": "#839496", "base1": "#93A1A1", "base2": "#EEE8D5", "base3": "#FDF6E3",
    "yellow": "#B58900", "orange": "#CB4B16", "red": "#DC322F", "magenta": "#D33682",
    "violet": "#6C71C4", "blue": "#268BD2", "cyan": "#2AA198", "green": "#859900",
}


def solarized_scene(sky, sun, halos, bands, glints):
    """A big flat sun low in the right corner, set behind calm horizon bands.

    ``sky`` is the gradient's stops; ``sun`` the disc's (top to bottom);
    ``halos`` the rings around it, ``(radius, color, opacity)``; ``bands``
    the horizontal strips from the horizon down, ``(height, color)``;
    ``glints`` the sun's reflection, ``(color, opacity)``. The sun and its
    reflection sit in the bottom-right corner layer, so they keep to that
    corner at every window shape; the bands run the whole span.
    """
    horizon, cx, r = 640, 1230, 200
    defs = gradient("sky", sky) + gradient("sun", sun)
    disc = "".join(
        f'<circle cx="{cx}" cy="{horizon}" r="{radius}" fill="{color}" opacity="{opacity}"/>'
        for radius, color, opacity in halos
    ) + f'<circle cx="{cx}" cy="{horizon}" r="{r}" fill="url(#sun)"/>'
    span = SPAN_RIGHT - SPAN_LEFT
    strips, y = [], horizon
    for height, color in bands:
        strips.append(f'<rect x="{SPAN_LEFT}" y="{y}" width="{span}" height="{HEIGHT + 200 - y}" '
                      f'fill="{color}"/>')
        y += height
    # The reflection: the disc mirrored in the water as strips, thinner and
    # further apart toward the viewer, all in one path.
    color, opacity = glints
    dashes, depth, step = [], 10, 9
    while depth < r:
        half = math.sqrt(r * r - depth * depth)
        dashes.append(f"M{cx - half:.0f} {horizon + depth:.0f}h{2 * half:.0f}v{step / 2.5:.0f}"
                      f"h{-2 * half:.0f}z")
        depth += step
        step *= 1.25
    glint = f'<path d="{"".join(dashes)}" fill="{color}" opacity="{opacity}"/>'
    return svg("url(#sky)", [
        (BOTTOM_RIGHT, disc),
        (BOTTOM, "".join(strips)),
        (BOTTOM_RIGHT, glint),
    ], defs)


def solarized():
    s = SOLARIZED
    return solarized_scene(
        sky=[(0, "#00212B"), (0.55, s["base03"]), (0.9, "#0A3A44"), (1, "#173F42")],
        sun=[(0, s["yellow"]), (1, s["orange"])],
        halos=[(330, "#04313D", 1), (270, "#083945", 1), (232, "#0E414C", 1)],
        bands=[(26, "#0B4250"), (40, s["base02"]), (62, "#05313C"), (96, s["base03"]),
               (300, "#00232C")],
        glints=(s["orange"], 0.75),
    )


def solarized_light():
    s = SOLARIZED
    return solarized_scene(
        sky=[(0, s["base3"]), (0.7, "#FBF2DA"), (1, "#F6EBCB")],
        sun=[(0, "#F2D477"), (1, "#E9C04C")],
        halos=[(330, s["yellow"], 0.06), (270, s["yellow"], 0.09), (232, "#F2D477", 0.25)],
        bands=[(26, "#EFE5C9"), (40, s["base2"]), (62, "#F4EEDC"), (96, "#F8F2E1"),
               (300, s["base3"])],
        glints=("#E9C04C", 0.5),
    )


def _crown(cx, cy, r):
    """A circle as path data, always wound the same way so crowns merge."""
    return f"M{cx - r:.0f} {cy:.0f}a{r:.0f} {r:.0f} 0 1 0 {2 * r:.0f} 0a{r:.0f} {r:.0f} 0 1 0 {-2 * r:.0f} 0Z"


def _treeline(rng, ground, color, height, spacing):
    """A row of round broadleaf and soft conifer silhouettes across the span.

    ``ground`` is the :func:`wave` the trees stand on, ``height`` the range of
    their heights and ``spacing`` the range of gaps between them. Every tree
    goes into one path (each shape wound the same way, so they merge into a
    single silhouette) with its hill under it: cheap to draw at any width.
    """
    y, amplitude, period = ground
    d = []
    x = SPAN_LEFT - 60
    while x < SPAN_RIGHT + 60:
        h = rng.uniform(*height)
        base = wave_y(x, y, amplitude, period) + 12
        if rng.random() < 0.55:
            # A broadleaf: a round crown of three overlapping discs.
            r = h * 0.36
            d.append(_crown(x, base - r, r * 1.05))
            d.append(_crown(x - r * 0.65, base - r * 0.9, r * 0.8))
            d.append(_crown(x + r * 0.15, base - h + r, r * 0.95))
            d.append(_crown(x + r * 0.7, base - r * 1.05, r * 0.75))
            x += r * 1.6
        else:
            # A conifer: a soft, rounded spire.
            w = h * 0.3
            d.append(f"M{x - w:.0f} {base:.0f}L{x + w:.0f} {base:.0f}"
                     f"Q{x + w * 0.45:.0f} {base - h * 0.55:.0f} {x:.0f} {base - h:.0f}"
                     f"Q{x - w * 0.45:.0f} {base - h * 0.55:.0f} {x - w:.0f} {base:.0f}Z")
            x += w * 1.3
        x += rng.uniform(*spacing)
        if rng.random() < 0.06:
            x += rng.uniform(40, 120)  # a clearing
    return wave(y, amplitude, period, color) + f'<path d="{"".join(d)}" fill="{color}"/>'


#: The rolling ground under each treeline, back to front: (y, amplitude,
#: period). Periods no multiple of one another or of the box, so the hills
#: never fall into step on a wide window.
EVERFOREST_GROUNDS = ((700, 70, 2300), (780, 80, 1700), (865, 60, 2900), (945, 50, 1300))
EVERFOREST_TREES = (((40, 100), (-8, 4)), ((55, 120), (-6, 6)), ((65, 145), (-2, 12)),
                    ((80, 170), (2, 20)))


def _mist(top, depth, opacity):
    """A soft band of mist across the span, thickest in its middle."""
    return (f'<rect x="{SPAN_LEFT}" y="{top}" width="{SPAN_RIGHT - SPAN_LEFT}" height="{depth}" '
            f'fill="url(#mist)" opacity="{opacity}"/>')


def everforest():
    # A forest edge at dusk: treelines darkening toward the front, a warm
    # glow low in the sky, a few stars and fireflies over the trees.
    rng = random.Random(6)
    defs = gradient("dusk", [(0, "#232A2E"), (0.5, "#2D353B"), (0.8, "#3A464A"), (1, "#4D4C43")]) + (
        '<radialGradient id="glow"><stop offset="0" stop-color="#DBBC7F" stop-opacity="0.55"/>'
        '<stop offset="1" stop-color="#DBBC7F" stop-opacity="0"/></radialGradient>'
    )
    colors = ("#425047", "#374139", "#2B332F", "#1E2326")
    forest = "".join(
        _treeline(rng, ground, color, *trees)
        for ground, color, trees in zip(EVERFOREST_GROUNDS, colors, EVERFOREST_TREES)
    )
    glows, cores = [], []
    for _ in range(wide(22)):
        x, y = rng.uniform(SPAN_LEFT, SPAN_RIGHT), rng.uniform(640, 960)
        r = rng.uniform(9, 16)
        glows.append(f'<circle cx="{x:.0f}" cy="{y:.0f}" r="{r:.0f}" fill="url(#glow)"/>')
        cores.append(_crown(x, y, rng.uniform(1.4, 2.2)))
    fireflies = "".join(glows) + f'<path d="{"".join(cores)}" fill="#E1D58F" opacity="0.9"/>'
    return svg("url(#dusk)", [
        (TOP, stars(rng, 40, "#D3C6AA", 0, 480, size=(0.8, 2), opacity=(0.25, 0.7))),
        (BOTTOM, forest + fireflies),
    ], defs)


def everforest_light():
    # The same forest edge on a hazy morning: pale greens fading into the
    # mist that lies between the treelines, a soft sun high on the right.
    rng = random.Random(6)
    defs = gradient("morning", [(0, "#F1F5EC"), (0.55, "#FDF6E3"), (1, "#FBF0D5")]) + (
        '<linearGradient id="mist" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0" stop-color="#FDF6E3" stop-opacity="0"/>'
        '<stop offset="0.7" stop-color="#FDF6E3"/>'
        '<stop offset="1" stop-color="#FDF6E3" stop-opacity="0"/></linearGradient>'
        + '<radialGradient id="sun"><stop offset="0" stop-color="#FFFBEF"/>'
        '<stop offset="0.35" stop-color="#FAEDCD" stop-opacity="0.9"/>'
        '<stop offset="1" stop-color="#FAEDCD" stop-opacity="0"/></radialGradient>'
    )
    colors = ("#D3DBBF", "#BDCAA0", "#A5B886", "#8CA26C")
    forest = []
    for ground, color, trees in zip(EVERFOREST_GROUNDS, colors, EVERFOREST_TREES):
        forest.append(_treeline(rng, ground, color, *trees))
        # Mist settles at the foot of each line, in front of it.
        forest.append(_mist(ground[0] - 90, 130, 0.6))
    sun = '<circle cx="1250" cy="200" r="190" fill="url(#sun)"/>'
    return svg("url(#morning)", [
        (TOP_RIGHT, sun),
        (BOTTOM, "".join(forest[:-1])),
    ], defs)


DRAWINGS = {
    "pastel": pastel,
    "dracula": dracula,
    "kitty": kitty,
    "neon": neon,
    "tokyo-night": tokyo_night,
    "rose-pine": rose_pine,
    "rose-pine-dawn": rose_pine_dawn,
    "nord": nord,
    "nord-light": nord_light,
    "gruvbox": gruvbox,
    "gruvbox-light": gruvbox_light,
    "solarized": solarized,
    "solarized-light": solarized_light,
    "everforest": everforest,
    "everforest-light": everforest_light,
}


def render(svg_path, png_path):
    handle = Rsvg.Handle.new_from_file(str(svg_path))
    surface = cairo.ImageSurface(cairo.FORMAT_RGB24, WIDTH, HEIGHT)
    context = cairo.Context(surface)
    viewport = Rsvg.Rectangle()
    viewport.x, viewport.y, viewport.width, viewport.height = 0, 0, WIDTH, HEIGHT
    handle.render_document(context, viewport)
    surface.write_to_png(str(png_path))


def main(argv=()):
    """Draw every theme, or only the ids named on the command line."""
    for theme_id, draw in DRAWINGS.items():
        if argv and theme_id not in argv:
            continue
        folder = OUT / theme_id
        (folder / "images").mkdir(parents=True, exist_ok=True)
        source = folder / "library.svg"
        source.write_text(draw(), encoding="utf-8")
        png = folder / "images" / "library.png"
        render(source, png)
        print(png, png.stat().st_size)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
