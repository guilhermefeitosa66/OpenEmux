#!/usr/bin/env python3
"""Draw the console icons OpenEmu has no art for: Dreamcast, Arcade, 3DS, PS2,
Wii, Pokémon Mini.

OpenEmu has no Dreamcast icon (its ``dc_library.png`` is a copy of the arcade
one), and its arcade icon exists only at 16 px. Both are drawn here in its
style: a front/top view, soft shading, a 1-px translucent black outline. Each
is drawn 8 times larger and box-filtered down, so the edges get the same light
anti-aliasing as OpenEmu's art. Deterministic: running it twice writes the
same bytes.

The drawing is the Android app's (``pkg/android/openemux/tools/
gen-console-dc-arcade.py`` in openemux-android, issue 1194), so both apps show
the same icon for each console: the 32 px ``@2x`` file here is the Android
``console_*.png`` pixel for pixel, and the 16 px file is the same art reduced
to 16 px and outlined at that size (the Dreamcast's swirl placed again pixel by
pixel, so it does not blur away). The Nintendo 3DS (issue 1392) is
``gen-console-n3ds.py``'s, the same way, the PlayStation 2 (issue 1415)
``gen-console-ps2.py``'s, and the Wii and the Pokémon Mini (issue 1513)
``gen-console-wii.py``'s and ``gen-console-pokemini.py``'s.

Only the consoles ``CONSOLE_ICON_FILES`` (``src/openemux/ui/console_icons.py``)
names are written, so the tool never adds a file the UI cannot ask for; the
others are reported as skipped. It exits 1 when it wrote nothing.

    .venv/bin/python tools/draw_console_icons.py [output dir]

Needs Pillow, which only the development tools use.
"""
import ast
import sys
from pathlib import Path

from PIL import Image, ImageDraw

REPO = Path(__file__).resolve().parent.parent
SYSTEMS = REPO / "src" / "openemux" / "ui" / "assets" / "icons" / "systems"
CONSOLE_ICONS = REPO / "src" / "openemux" / "ui" / "console_icons.py"
SIZE = 32
S = 8  # supersampling factor
# OpenEmu's outline: 0x99 beside the art, softer on the diagonals.
EDGE, DIAGONAL = 0x99, 0x75


def canvas():
    return Image.new("RGBA", (SIZE * S, SIZE * S), (0, 0, 0, 0))


def box(x0, y0, x1, y1):
    """A rectangle in 32-px units, as supersampled pixel bounds."""
    return [round(x0 * S), round(y0 * S), round(x1 * S) - 1, round(y1 * S) - 1]


def vgradient(img, rect, top, bottom, mask=None):
    """Fill rect (32-px units) with a vertical gradient, clipped by mask."""
    x0, y0, x1, y1 = box(*rect)
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    height = max(1, y1 - y0)
    for y in range(y0, y1 + 1):
        t = (y - y0) / height
        color = tuple(round(a + (b - a) * t) for a, b in zip(top, bottom))
        draw.line([(x0, y), (x1, y)], fill=color + (255,))
    if mask is not None:
        layer.putalpha(Image.composite(layer.getchannel("A"), Image.new("L", img.size, 0), mask))
    img.alpha_composite(layer)


def shrink(img, size=SIZE):
    return img.resize((size, size), Image.BOX)


def outline(art):
    """OpenEmu's soft black outline under the art, at the art's own size."""
    width, height = art.size
    alpha = art.getchannel("A").load()
    out = Image.new("RGBA", art.size, (0, 0, 0, 0))
    px = out.load()
    for y in range(height):
        for x in range(width):
            best = 0
            for dx, dy, level in ((1, 0, EDGE), (-1, 0, EDGE), (0, 1, EDGE), (0, -1, EDGE),
                                  (1, 1, DIAGONAL), (1, -1, DIAGONAL), (-1, 1, DIAGONAL), (-1, -1, DIAGONAL)):
                nx, ny = x + dx, y + dy
                if 0 <= nx < width and 0 <= ny < height:
                    best = max(best, alpha[nx, ny] * level // 255)
            px[x, y] = (0, 0, 0, best)
    out.alpha_composite(art)
    return out


def dreamcast_body():
    """The Dreamcast from above, 32 px, without its swirl or outline: white
    body, round lid, four ports."""
    img = canvas()
    d = ImageDraw.Draw(img)
    body = Image.new("L", img.size, 0)
    ImageDraw.Draw(body).rounded_rectangle(box(1, 3, 31, 29), radius=4 * S, fill=255)
    # Body: off-white, darker toward the front.
    vgradient(img, (1, 3, 31, 29), (236, 237, 240), (196, 198, 204), body)
    # A light rim along the top and left, a shade along the right.
    rim = Image.new("L", img.size, 0)
    ImageDraw.Draw(rim).rounded_rectangle(box(1, 3, 31, 29), radius=4 * S, outline=255, width=S)
    vgradient(img, (1, 3, 31, 29), (250, 250, 252), (170, 172, 178), rim)
    # The front panel: a darker band across the bottom with the four ports.
    front = Image.new("L", img.size, 0)
    ImageDraw.Draw(front).rounded_rectangle(box(1, 22, 31, 29), radius=4 * S, fill=255)
    ImageDraw.Draw(front).rectangle(box(1, 22, 31, 25), fill=255)
    vgradient(img, (1, 22, 31, 29), (184, 186, 192), (150, 152, 158), front)
    seam = box(2, 22, 30, 22)
    d.line([seam[0], seam[1], seam[2], seam[1]], fill=(120, 122, 128, 255), width=S // 2)
    for x in (4.5, 10.5, 17.5, 23.5):
        d.rounded_rectangle(box(x, 24.5, x + 4, 27), radius=S // 2, fill=(54, 56, 62, 255))
        d.rectangle(box(x + 1, 25.5, x + 3, 26), fill=(30, 31, 35, 255))
    # The lid: a large disc, lighter, with a soft groove around it.
    d.ellipse(box(5.6, 4.2, 26.4, 21.8), fill=(132, 134, 142, 255))
    lid = Image.new("L", img.size, 0)
    ImageDraw.Draw(lid).ellipse(box(6.8, 5.2, 25.2, 20.8), fill=255)
    vgradient(img, (6.8, 5.2, 25.2, 20.8), (248, 248, 250), (206, 208, 214), lid)
    # Power and open buttons at the back corners.
    for x in (2.6, 26.4):
        d.ellipse(box(x, 6, x + 3, 9), fill=(150, 152, 158, 255))
        d.ellipse(box(x + 0.5, 6.3, x + 2.5, 8.3), fill=(226, 228, 232, 255))
    # The power LED.
    d.ellipse(box(4, 23, 5.2, 23.8), fill=(255, 140, 30, 255))
    return shrink(img)


def place(img, pattern, at):
    """Paint a swirl pattern on img pixel by pixel. O = orange, o = its soft
    edge, . = leave the pixel."""
    px = img.load()
    for dy, row in enumerate(pattern):
        for dx, c in enumerate(row):
            if c != ".":
                px[at[0] + dx, at[1] + dy] = SWIRL_COLORS[c]
    return img


def dreamcast_art():
    """The Dreamcast at 32 px, before its outline. The orange swirl is placed
    pixel by pixel: drawn large and shrunk it turned into a blot."""
    return place(dreamcast_body(), SWIRL, SWIRL_AT)


def dreamcast_art_16():
    """The same drawing at 16 px, before its outline: the body reduced, and a
    smaller swirl placed pixel by pixel for the same reason."""
    return place(shrink(dreamcast_body(), SIZE // 2), SWIRL_16, SWIRL_16_AT)


SWIRL = (
    "..oOOo..",
    ".O....O.",
    "O..OO..O",
    "O.O..O.O",
    "O.O.oO.O",
    "o.O....o",
    ".O.O..O.",
    "..o.OO..",
)
SWIRL_AT = (12, 9)
SWIRL_16 = (
    ".oO.",
    "O..O",
    "O.OO",
    ".OO.",
)
SWIRL_16_AT = (6, 5)
SWIRL_COLORS = {"O": (232, 88, 22, 255), "o": (240, 150, 110, 255)}


def arcade_art():
    """OpenEmu's 16-px arcade cabinet, redrawn at 32 px with the same palette,
    before its outline."""
    img = canvas()
    d = ImageDraw.Draw(img)
    # Side panels, olive gold, darker in the middle like the original.
    sides = Image.new("L", img.size, 0)
    ImageDraw.Draw(sides).rectangle(box(1, 1, 31, 31), fill=255)
    vgradient(img, (1, 1, 31, 31), (157, 150, 0), (146, 137, 0), sides)
    for x0 in (1, 28):
        vgradient(img, (x0, 6, x0 + 3, 20), (66, 71, 26), (155, 152, 17))
        vgradient(img, (x0, 20, x0 + 3, 26), (54, 52, 20), (93, 88, 0))
    # The cabinet's inner frame.
    d.rectangle(box(4, 1, 28, 31), fill=(0, 0, 0, 255))
    # Marquee.
    d.rectangle(box(5, 2, 27, 4), fill=(41, 41, 41, 255))
    vgradient(img, (5, 4, 27, 6), (0, 60, 95), (0, 34, 54))
    d.rectangle(box(5, 6, 27, 7), fill=(0, 17, 28, 255))
    # Screen bezel and the screen, blue and brighter toward the bottom.
    d.rectangle(box(5, 7, 27, 18), fill=(29, 50, 62, 255))
    vgradient(img, (7, 8, 25, 17.5), (0, 86, 136), (0, 149, 235))
    d.rectangle(box(7, 8, 25, 8.6), fill=(11, 99, 149, 255))
    # A sprite on the screen: a little ship and two dots, as the original hints.
    d.rectangle(box(9, 14, 11, 16), fill=(129, 56, 88, 255))
    d.rectangle(box(9.5, 14.5, 10.5, 15.5), fill=(255, 0, 0, 255))
    d.rectangle(box(19, 13, 20, 14), fill=(0, 162, 255, 255))
    d.rectangle(box(22, 10, 23, 11), fill=(19, 169, 255, 255))
    # Control panel: black, a joystick and three buttons.
    d.rectangle(box(5, 18, 27, 21), fill=(9, 0, 0, 255))
    d.rectangle(box(8.5, 17, 9.5, 19), fill=(114, 113, 113, 255))
    d.ellipse(box(7.8, 16.2, 10.2, 18.4), fill=(255, 0, 0, 255))
    for x, color in ((14, (242, 200, 34)), (18, (0, 205, 0)), (22, (255, 0, 0))):
        d.ellipse(box(x, 18.6, x + 2, 20.4), fill=color + (255,))
    d.rectangle(box(5, 21, 27, 22), fill=(0, 0, 0, 255))
    # Coin door and kick panel.
    vgradient(img, (5, 22, 27, 26), (54, 54, 54), (25, 25, 25))
    d.rectangle(box(13, 23, 15, 25), fill=(242, 120, 20, 255))
    d.rectangle(box(17, 23, 19, 25), fill=(242, 120, 20, 255))
    vgradient(img, (5, 26, 27, 31), (86, 74, 0), (151, 142, 0))
    d.rectangle(box(5, 26, 27, 27), fill=(51, 45, 0, 255))
    return shrink(img)


def arcade_art_16():
    """The cabinet at 16 px, before its outline: the 32 px art reduced."""
    return shrink(arcade_art(), SIZE // 2)


def n3ds_art():
    """The open Nintendo 3DS from the front, in its launch color, before its outline."""
    shell = ((92, 178, 222), (40, 112, 168))
    bezel, control = (24, 26, 32, 255), (34, 36, 42, 255)
    screen = ((86, 92, 104), (52, 56, 66))

    def mask(*rect, radius, **kwargs):
        m = Image.new("L", (SIZE * S, SIZE * S), 0)
        ImageDraw.Draw(m).rounded_rectangle(box(*rect), radius=radius * S, **kwargs)
        return m

    img = canvas()
    d = ImageDraw.Draw(img)
    # The lid over the base, the hinge between them.
    halves = ((1, 1, 31, 15.5), (1, 16.5, 31, 31))
    for half in halves:
        vgradient(img, half, *shell, mask(*half, radius=3, fill=255))
    vgradient(img, (3, 15, 29, 17), (30, 84, 130), (22, 62, 98))
    for half in halves:
        # A light rim around each half.
        vgradient(img, half, (170, 220, 244), (60, 130, 180), mask(*half, radius=3, outline=255, width=S // 2))
    # The wide top screen.
    d.rounded_rectangle(box(4.5, 2.6, 27.5, 14), radius=S, fill=bezel)
    vgradient(img, (6, 3.8, 26, 12.8), *screen)
    # The base's inner panel and the touch screen.
    panel = (2.4, 17.6, 29.6, 30)
    vgradient(img, panel, (58, 136, 190), (30, 88, 140), mask(*panel, radius=2, fill=255))
    d.rounded_rectangle(box(9.5, 18.2, 22.5, 28.4), radius=S, fill=bezel)
    vgradient(img, (10.6, 19.2, 21.4, 27.4), *screen)
    # The Circle Pad over the D-pad.
    d.ellipse(box(3.2, 18.4, 8.4, 23.6), fill=control)
    d.ellipse(box(4.2, 19.4, 7.4, 22.6), fill=(96, 100, 110, 255))
    d.rectangle(box(5.1, 24.2, 6.5, 29), fill=control)
    d.rectangle(box(3.4, 25.9, 8.2, 27.3), fill=control)
    # The four face buttons, Start and Select, the power light.
    for cx, cy in ((26.2, 20.2), (28.1, 22.2), (26.2, 24.2), (24.3, 22.2)):
        d.ellipse(box(cx - 0.95, cy - 0.95, cx + 0.95, cy + 0.95), fill=control)
    for x in (24, 26.6):
        d.rounded_rectangle(box(x, 27.2, x + 1.8, 28.2), radius=S // 2, fill=control)
    d.ellipse(box(27.6, 15.4, 28.6, 16.4), fill=(70, 200, 255, 255))
    return shrink(img)


def n3ds_art_16():
    """The 3DS at 16 px, before its outline: the 32 px art reduced."""
    return shrink(n3ds_art(), SIZE // 2)


def quad(img, pts, top, bottom):
    """A polygon (32-px units) filled with a vertical gradient."""
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).polygon([(x * S, y * S) for x, y in pts], fill=255)
    xs, ys = zip(*pts)
    vgradient(img, (min(xs), min(ys), max(xs), max(ys)), top, bottom, mask)


def paint(img, pattern, at):
    """Paint rows of RGB colours on img pixel by pixel; None leaves the pixel."""
    px = img.load()
    for dy, row in enumerate(pattern):
        for dx, colour in enumerate(row):
            if colour:
                px[at[0] + dx, at[1] + dy] = colour + (255,)
    return img


def ps2_body():
    """The slim PlayStation 2 lying flat, from the front and a little above, 32 px,
    without its coloured detail or outline (issue 1515)."""
    img = canvas()
    d = ImageDraw.Draw(img)

    def line(*pts, **kwargs):
        d.line([(x * S, y * S) for x, y in pts], **kwargs)

    # The lid, lit from above, and the light along its back edge.
    quad(img, [(4, 7), (28, 7), (31, 20), (1, 20)], (92, 95, 108), (58, 60, 70))
    line((4, 7.5), (28, 7.5), fill=(118, 122, 135, 255), width=S)
    # The glossy band across the lid.
    quad(img, [(12, 7), (15, 7), (14, 20), (11, 20)], (38, 40, 48), (22, 23, 28))
    line((15.4, 7), (14.4, 20), fill=(126, 130, 144, 255), width=S // 2)
    line((12.9, 7.5), (12.4, 13), fill=(120, 126, 146, 255), width=S // 2)
    # The front: lip, groove and rib, with the eject and power lights.
    d.rectangle(box(1, 20, 31, 21), fill=(128, 132, 146, 255))
    d.rectangle(box(1, 21, 31, 22), fill=(20, 21, 25, 255))
    d.rectangle(box(1, 22, 31, 23), fill=(92, 95, 107, 255))
    d.rectangle(box(16, 21, 17, 22), fill=(84, 160, 255, 255))
    d.rectangle(box(28, 21, 29, 22), fill=(60, 205, 150, 255))
    # The recessed base: controller ports, USB ports, vents.
    contact = (120, 123, 134, 255)
    vgradient(img, (2, 23, 30, 27), (44, 46, 54), (28, 29, 34))
    for x in (3, 9):
        d.rectangle(box(x, 23.5, x + 5, 26), fill=(14, 14, 18, 255))
        for k in (0.5, 2, 3.5):
            d.rectangle(box(x + k, 24, x + k + 1, 25), fill=contact)
    for x in (15, 18):
        d.rectangle(box(x, 24, x + 2, 25), fill=contact)
    for x in range(22, 29, 2):
        d.rectangle(box(x, 24, x + 1, 26), fill=(12, 12, 15, 255))
    return shrink(img)


def ps2_art():
    """The PS2 at 32 px, before its outline. Its eight coloured pixels are
    placed after the reduction, as the Android drawing does."""
    return paint(ps2_body(), PS2_MARK, PS2_MARK_AT)


def ps2_art_16():
    """The PS2 at 16 px, before its outline: the body reduced, and a smaller
    detail placed pixel by pixel so it does not blur, as the Dreamcast's swirl."""
    return paint(shrink(ps2_body(), SIZE // 2), PS2_MARK_16, PS2_MARK_16_AT)


PS2_MARK = (
    (None, (236, 72, 98), (244, 44, 78), None),
    (None, (206, 66, 92), (232, 48, 82), None),
    ((246, 212, 64), (236, 120, 72), (56, 190, 140), (72, 150, 240)),
)
PS2_MARK_AT = (22, 20)
PS2_MARK_16 = (
    ((240, 66, 88), (96, 120, 200)),
    ((244, 196, 64), (64, 190, 150)),
)
PS2_MARK_16_AT = (11, 10)


def shape(draw_shape):
    """A supersampled mask drawn by ``draw_shape(ImageDraw)``."""
    m = Image.new("L", (SIZE * S, SIZE * S), 0)
    draw_shape(ImageDraw.Draw(m))
    return m


def wii_art():
    """The Wii standing on its stand, from the front and a little to the left,
    32 px, before its outline (issue 1513, ``gen-console-wii.py``)."""
    seam, slot = (160, 164, 172, 255), (52, 56, 64, 255)
    img = canvas()
    d = ImageDraw.Draw(img)
    # The oval stand, under everything.
    vgradient(img, (7, 24.6, 25, 30), (196, 200, 207), (134, 139, 148),
              shape(lambda m: m.ellipse(box(7, 24.6, 25, 30), fill=255)))
    # The narrow left side, then the white front face over it.
    vgradient(img, (9.6, 2.4, 14, 27.4), (206, 209, 215), (168, 172, 180),
              shape(lambda m: m.rounded_rectangle(box(9.6, 2.4, 14, 27.4), radius=1.6 * S, fill=255)))
    vgradient(img, (12.4, 2, 22.4, 27), (250, 251, 252), (214, 217, 222),
              shape(lambda m: m.rounded_rectangle(box(12.4, 2, 22.4, 27), radius=1.6 * S, fill=255)))
    d.rectangle(box(12.4, 3.4, 12.9, 25.6), fill=seam)
    # The disc slot down the front, its blue glow beside it.
    d.rounded_rectangle(box(16.6, 4.2, 17.4, 21.6), radius=S // 3, fill=slot)
    d.rectangle(box(17.4, 4.6, 18.0, 21.2), fill=(96, 196, 240, 255))
    d.rectangle(box(18.0, 5.2, 18.4, 20.6), fill=(168, 222, 246, 255))
    # Power and reset at the top, eject under the slot, the SD flap below.
    d.rounded_rectangle(box(19.6, 3.6, 21.0, 4.6), radius=S // 3, fill=seam)
    d.rounded_rectangle(box(19.6, 5.4, 21.0, 6.2), radius=S // 3, fill=seam)
    d.rounded_rectangle(box(16.4, 22.4, 17.6, 23.4), radius=S // 3, fill=seam)
    d.rounded_rectangle(box(13.6, 24.0, 21.4, 25.8), radius=S // 2, fill=(226, 229, 233, 255), outline=seam, width=S // 4)
    return shrink(img)


def wii_art_16():
    """The Wii at 16 px, before its outline: the 32 px art reduced."""
    return shrink(wii_art(), SIZE // 2)


def pokemini_art():
    """The Pokémon Mini in its blue shell, from the front, 32 px, before its
    outline (issue 1513, ``gen-console-pokemini.py``)."""
    button_face, button_light = (38, 48, 72, 255), (120, 136, 170, 255)
    dpad, dpad_light = (34, 42, 62, 255), (84, 98, 128, 255)
    img = canvas()
    d = ImageDraw.Draw(img)
    # The Power key on the top edge, behind the shell.
    d.rounded_rectangle(box(21.0, 4.2, 25.6, 6.4), radius=S // 2, fill=(40, 54, 86, 255))
    vgradient(img, (1.5, 5.2, 30.5, 28.0), (112, 158, 226), (46, 88, 160),
              shape(lambda m: m.rounded_rectangle(box(1.5, 5.2, 30.5, 28.0), radius=9 * S, fill=255)))
    vgradient(img, (1.5, 5.2, 30.5, 28.0), (176, 204, 244), (70, 112, 182),
              shape(lambda m: m.rounded_rectangle(box(1.5, 5.2, 30.5, 28.0), radius=9 * S, outline=255, width=S // 2)))
    # The bezel and the 96 x 64 screen in it.
    d.rounded_rectangle(box(8.0, 7.6, 24.0, 17.2), radius=S, fill=(30, 36, 52, 255))
    vgradient(img, (10.0, 9.2, 22.0, 15.6), (176, 188, 164), (138, 150, 128),
              shape(lambda m: m.rectangle(box(10.0, 9.2, 22.0, 15.6), fill=255)))
    # The D-pad, a lit top edge on each arm.
    d.rectangle(box(6.0, 18.0, 8.4, 25.2), fill=dpad)
    d.rectangle(box(3.6, 20.4, 10.8, 22.8), fill=dpad)
    d.rectangle(box(6.0, 18.0, 8.4, 18.5), fill=dpad_light)
    d.rectangle(box(3.6, 20.4, 10.8, 20.9), fill=dpad_light)
    # B and A on the diagonal, the smaller C above A.
    for x, y, r in ((20.8, 23.4, 1.9), (25.0, 20.8, 1.9), (27.4, 17.0, 1.3)):
        d.ellipse(box(x - r, y - r, x + r, y + r), fill=button_face)
        d.chord(box(x - r * 0.7, y - r * 0.8, x + r * 0.7, y + r * 0.2), 200, 340, fill=button_light)
    return shrink(img)


def pokemini_art_16():
    """The Pokémon Mini at 16 px, before its outline: the 32 px art reduced."""
    return shrink(pokemini_art(), SIZE // 2)


#: console id -> (icon file slug, its art at 32 px and at 16 px, unoutlined).
ICONS = {
    "DC": ("dreamcast__dreamcast_library", dreamcast_art, dreamcast_art_16),
    "ARCADE": ("arcade__arcade_library", arcade_art, arcade_art_16),
    "N3DS": ("nintendo_3ds__n3ds_library", n3ds_art, n3ds_art_16),
    "PS2": ("playstation_2__ps2_library", ps2_art, ps2_art_16),
    "WII": ("nintendo_wii__wii_library", wii_art, wii_art_16),
    "POKEMINI": ("pokemon_mini__pokemini_library", pokemini_art, pokemini_art_16),
}


def wanted_files(source=CONSOLE_ICONS):
    """The icon files ``CONSOLE_ICON_FILES`` names, parsed (no GTK import)."""
    tree = ast.parse(Path(source).read_text(encoding="utf-8"))
    for node in tree.body:
        target = node.target if isinstance(node, ast.AnnAssign) else (
            node.targets[0] if isinstance(node, ast.Assign) else None)
        if isinstance(target, ast.Name) and target.id == "CONSOLE_ICON_FILES":
            return set(ast.literal_eval(node.value).values())
    raise SystemExit(f"{source}: no CONSOLE_ICON_FILES")


def main(argv=None, source=CONSOLE_ICONS):
    argv = sys.argv if argv is None else argv
    out = Path(argv[1]) if len(argv) > 1 else SYSTEMS
    wanted = wanted_files(source)
    written = 0
    for console, (slug, draw, draw_16) in ICONS.items():
        if f"{slug}@2x.png" not in wanted:
            print(f"skipped {console}: CONSOLE_ICON_FILES does not name {slug}@2x.png")
            continue
        outline(draw()).save(out / f"{slug}@2x.png", optimize=True)
        outline(draw_16()).save(out / f"{slug}.png", optimize=True)
        print(f"wrote {console}: {slug}@2x.png, {slug}.png")
        written += 1
    return 0 if written else 1


if __name__ == "__main__":
    sys.exit(main())
