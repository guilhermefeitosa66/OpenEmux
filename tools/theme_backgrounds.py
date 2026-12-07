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
window shows them.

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
* a subject (Kitty's cat, Dracula's moon) sits in the corner layer it
  belongs to, inside the box, so it is never cut off and never drifts to the
  middle of a wide window.

At 16:10 the result is exactly the box; wider, the scene grows sideways;
taller, the sky grows upward.

    PYTHONPATH=src python3 tools/theme_backgrounds.py

Run it again after changing a drawing; the output is deterministic (seeded).
"""

import math
import random
import sys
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


DRAWINGS = {
    "pastel": pastel,
    "dracula": dracula,
    "kitty": kitty,
    "neon": neon,
    "tokyo-night": tokyo_night,
}


def render(svg_path, png_path):
    handle = Rsvg.Handle.new_from_file(str(svg_path))
    surface = cairo.ImageSurface(cairo.FORMAT_RGB24, WIDTH, HEIGHT)
    context = cairo.Context(surface)
    viewport = Rsvg.Rectangle()
    viewport.x, viewport.y, viewport.width, viewport.height = 0, 0, WIDTH, HEIGHT
    handle.render_document(context, viewport)
    surface.write_to_png(str(png_path))


def main():
    for theme_id, draw in DRAWINGS.items():
        folder = OUT / theme_id
        (folder / "images").mkdir(parents=True, exist_ok=True)
        source = folder / "library.svg"
        source.write_text(draw(), encoding="utf-8")
        png = folder / "images" / "library.png"
        render(source, png)
        print(png, png.stat().st_size)
    return 0


if __name__ == "__main__":
    sys.exit(main())
