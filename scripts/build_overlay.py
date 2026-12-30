#!/usr/bin/env python3
"""Render the in-game control bar: RetroArch overlay pages and their PNGs.

The bar is drawn by RetroArch itself, as an input overlay, so the game no
longer has to be captured into a GTK window to carry its controls. This
script turns the design (dock "A" on the design canvas) into what RetroArch
reads: one PNG per button, rendered from the same SVG paths, and
``openemux-bar.cfg`` with one overlay page per combination of the toggles
(pause, mute, fast-forward, slow motion, turbo) and shown/hidden: 64 pages.

Overlays have no state of their own, so a toggle is a page swap: the pause
button sends ``pause_toggle|overlay_next`` with a ``next_target`` naming the
page that shows the other icon. The state is only what the bar was told: a
toggle flipped from the keyboard or the menu leaves its icon behind. Hiding the bar is a jump to a page holding
only the small "show" button, one per state, so showing it again comes back
to the state it left.

Geometry is authored in pixels of a 960x720 (4:3) reference and normalized
at the end, and the overlay runs with ``input_overlay_auto_scale``. 4:3 on
purpose: narrower than any landscape window, so auto-scaling always fits the
overlay to the window's full *height* -- the bar sits on the bottom edge at
any shape, and its height is always the same fraction of the screen as the
margin the ``margin`` shader keeps clear (STRIP / H). The bar's background is
a flat strip drawn far wider than the overlay, so it spans the whole window
whatever is left and right of the 4:3 box.

Semi-transparent, the bar is drawn see-through (issue #477): the launch sets
RetroArch's global overlay opacity to ``TRANSLUCENT_OPACITY``. It keeps the
margin pass like the opaque bar, so the game still sits above it (issue
1546) and the bar is seen over the black strip or the bezel. ``openemux-bar-translucent.cfg`` is the same pages
with the "show" button swapped for one that carries more alpha of its own,
so it ends up exactly as visible as on the opaque bar.

Hiding the bar frees that strip for the game: the hide and show buttons also
send ``shader_next``, and the launcher points RetroArch's shader directory
at a folder holding exactly two presets, with and without the margin pass.

On RetroArch with OpenEmux patches (issue 1557) no shader does that: every
page carries ``overlayN_viewport_reserve_bottom``, the strip's share of the
height on the ``b...`` pages and 0 on the ``h...`` ones, and RetroArch fits the
picture above it -- the pointer and the DS/3DS touchscreen included. The page
swap the hide button already does is what changes it.

DS and 3DS games get a variant with one more button, "Screen layout" (issue
1574): ``openemux-bar-dual.cfg`` (and its semi-transparent twin) adds, per
shown state, a picker page (``l...``) where the bar's buttons give way to a
back button and the six screen layouts. Each layout button carries
``core_options = "@layout:<name>@"``, which the launcher replaces with the
running core's own ``key=value`` pairs (``overlay_bar.write_layout_overlay``),
and goes back to the page it came from. Only RetroArch with OpenEmux patches
reads that key; the launcher uses this variant only there.

Output is committed (``src/openemux/data/overlay``): building it needs
GdkPixbuf's SVG loader, which the app does not. Run it again after changing
anything here:

    /usr/bin/python3 scripts/build_overlay.py
"""
import itertools
from pathlib import Path

import gi

gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf  # noqa: E402

OUT = Path(__file__).resolve().parent.parent / "src" / "openemux" / "data" / "overlay"
W, H = 960.0, 720.0
#: The bottom margin kept for the bar, in reference pixels. Must agree with
#: ``MARGIN`` in the margin shaders and ``overlay_bar.MARGIN`` (STRIP / H),
#: which is also each shown page's ``viewport_reserve_bottom``.
STRIP = 60.0
CY = H - STRIP / 2
SCALE = 2

#: The overlay opacity of the semi-transparent bar. Must agree with
#: ``TRANSLUCENT_OPACITY`` in ``core/overlay_bar.py``.
TRANSLUCENT_OPACITY = 0.6
#: How faded the "show" button is, as seen on screen, in either mode.
SHOW_OPACITY = 0.45

TILE_BG = "#383838"
ICON = {
    # A door with an arrow walking out of it: quit the game.
    "close": '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9"/>',
    "menu": '<path d="M4 7h16M4 12h16M4 17h16"/>',
    "pause": '<path d="M9 5v14M15 5v14" stroke-width="2.6"/>',
    "play": '<path d="M7 4.5v15l13-7.5z" fill="currentColor" stroke="none"/>',
    "reset": '<path d="M20 12a8 8 0 1 1-2.3-5.6M20 4v5h-5"/>',
    "ff": '<path d="M3 6v12l9-6zM12 6v12l9-6z" fill="currentColor" stroke="none"/>',
    # A lightning bolt: turbo, the button that fires by itself.
    "turbo": '<path d="M13 2L4 14h7l-1 8 9-12h-7z"/>',
    # A dashed ring around a play triangle: slow motion.
    "slow": ('<path d="M13.17 3.08A9 9 0 0 1 17.48 4.86M19.14 6.52A9 9 0 0 1 20.92 10.83M20.92 13.17A9 9 0 0 1 19.14 17.48'
             'M17.48 19.14A9 9 0 0 1 13.17 20.92M10.83 20.92A9 9 0 0 1 6.52 19.14M4.86 17.48A9 9 0 0 1 3.08 13.17'
             'M3.08 10.83A9 9 0 0 1 4.86 6.52M6.52 4.86A9 9 0 0 1 10.83 3.08M10 8.5v7l5.5-3.5z"/>'),
    # The floppy, with an arrow beside it: down to save, up to load.
    "save": ('<path d="M16 13V5.5L12.5 2H3.5A1.5 1.5 0 0 0 2 3.5V15a1.5 1.5 0 0 0 1.5 1.5H12.8M6 2v4h6V2'
             'M5.5 16.5V12h7v4.5M18.5 15v6.5M15.5 18.5l3 3 3-3" stroke-width="1.8"/>'),
    "load": ('<path d="M16 13V5.5L12.5 2H3.5A1.5 1.5 0 0 0 2 3.5V15a1.5 1.5 0 0 0 1.5 1.5H12.8M6 2v4h6V2'
             'M5.5 16.5V12h7v4.5M18.5 21.5V15M15.5 18l3-3 3 3" stroke-width="1.8"/>'),
    "sound": '<path d="M4 9v6h4l5 4V5L8 9zM16.5 8.5a5 5 0 0 1 0 7"/>',
    "muted": '<path d="M4 9v6h4l5 4V5L8 9zM17 9l4 6M21 9l-4 6"/>',
    "minus": '<path d="M6 12h12" stroke-width="2.4"/>',
    "plus": '<path d="M12 6v12M6 12h12" stroke-width="2.4"/>',
    "fullscreen": '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>',
    # The Android app's eye (Icons.Eye / Icons.EyeOff in openemux-android's
    # ui/Components.kt), so both platforms draw it alike: the eye-slash hides
    # the shown bar, the plain eye brings the hidden one back (issue 938).
    "hide": '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12zM12 9a3 3 0 1 0 0 6a3 3 0 1 0 0-6M4 4l16 16"/>',
    # Two screens, one above the other: the DS and 3DS screen layout picker.
    "layout": '<rect x="6" y="2.5" width="12" height="8.5" rx="1.5"/><rect x="6" y="13" width="12" height="8.5" rx="1.5"/>',
    "back": '<path d="M15 5l-7 7 7 7"/>',
    "show": '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12zM12 9a3 3 0 1 0 0 6a3 3 0 1 0 0-6"/>',
}

#: The screen layouts' pictures (issue 1574), in ``core_options.SCREEN_LAYOUTS``
#: order: the screens shown are filled, a hidden one is dashed, and the bottom
#: one -- the touchscreen -- has a dot, so "top large" and "bottom large" read
#: apart. Rectangles as (x, y, w, h, kind) in a 24x24 box.
SCREEN_LAYOUTS = ("top_bottom", "side_by_side", "top_only", "bottom_only", "large_top", "large_bottom")
_LAYOUT_SCREENS = {
    "top_bottom": [(6, 2.5, 12, 8.5, "top"), (6, 13, 12, 8.5, "bottom")],
    "side_by_side": [(1.5, 7.5, 10, 8, "top"), (12.5, 7.5, 10, 8, "bottom")],
    "top_only": [(6, 2.5, 12, 8.5, "top"), (6, 13, 12, 8.5, "hidden")],
    "bottom_only": [(6, 2.5, 12, 8.5, "hidden"), (6, 13, 12, 8.5, "bottom")],
    "large_top": [(1.5, 4, 15, 12, "top"), (17.5, 12.5, 5, 3.5, "bottom")],
    "large_bottom": [(1.5, 4, 15, 12, "bottom"), (17.5, 12.5, 5, 3.5, "top")],
}


def _layout_icon(name):
    parts = []
    for x, y, w, h, kind in _LAYOUT_SCREENS[name]:
        if kind == "hidden":
            parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="1.5" stroke-dasharray="2 2" '
                         f'stroke-opacity="0.6"/>')
            continue
        parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="1.5" fill="currentColor" '
                     f'fill-opacity="0.3"/>')
        if kind == "bottom":
            r = 1.6 if w > 6 else 0.9
            parts.append(f'<circle cx="{x + w / 2}" cy="{y + h / 2}" r="{r}" fill="currentColor" stroke="none"/>')
    return "".join(parts)


for _name in SCREEN_LAYOUTS:
    ICON[f"layout_{_name}"] = _layout_icon(_name)

#: RetroArch hotkey per stateless button. The toggles are wired below.
ACTION = {"close": "exit_emulator", "menu": "menu_toggle", "reset": "reset",
          "save": "save_state", "load": "load_state",
          "vdown": "volume_down", "vup": "volume_up", "fullscreen": "toggle_fullscreen"}

# Dock layout, the artboard's measurements: 44px buttons, 6px gaps, 8px
# padding, dividers 1px wide with 4px either side.
GAP, PAD, DIV = 6, 8, 9
ITEMS = [("btn", "close"), ("div",), ("btn", "menu"), ("div",),
         ("btn", "pause"), ("btn", "reset"), ("btn", "slow"), ("btn", "ff"), ("btn", "turbo"), ("div",),
         ("btn", "save"), ("btn", "load"), ("div",), ("vol",), ("div",),
         ("btn", "fullscreen"), ("btn", "hide")]
#: The DS and 3DS bar: "Screen layout" between fullscreen and hide (issue 1574).
DUAL_ITEMS = ITEMS[:-1] + [("btn", "layout"), ITEMS[-1]]
#: The picker page: back, then the layouts.
PICKER_ITEMS = [("btn", "back"), ("div",)] + [("btn", f"layout_{name}") for name in SCREEN_LAYOUTS]
#: The volume pill: mute first, then - and + (volume option A).
VOL = [("mute", 48), ("sep", 1), ("vdown", 40), ("vup", 40)]
VOL_W = sum(w for _, w in VOL)


def render(svg, path):
    loader = GdkPixbuf.PixbufLoader.new_with_type("svg")
    loader.write(svg.encode())
    loader.close()
    loader.get_pixbuf().savev(str(path), "png", [], [])


def tile_png(name, icon, w=44, h=44, bg=TILE_BG, fg="#ffffff", radius=12,
             icon_px=22, opacity=1.0, border=None):
    """One button: a rounded tile (or none) with its icon centered."""
    body = ICON[icon]
    rect = ""
    if bg != "none":
        stroke = f' stroke="{border}" stroke-width="1"' if border else ""
        rect = f'<rect x="0.5" y="0.5" width="{w-1}" height="{h-1}" rx="{radius}" fill="{bg}"{stroke}/>'
    ix, iy = (w - icon_px) / 2, (h - icon_px) / 2
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w*SCALE}" height="{h*SCALE}" viewBox="0 0 {w} {h}">'
           f'<g opacity="{opacity}">{rect}'
           f'<svg x="{ix}" y="{iy}" width="{icon_px}" height="{icon_px}" viewBox="0 0 24 24" fill="none" '
           f'stroke="{fg}" color="{fg}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">{body}</svg>'
           f'</g></svg>')
    fname = f"btn_{name}.png"
    render(svg, OUT / fname)
    return fname


def item_width(item):
    return {"btn": 44, "div": DIV, "vol": VOL_W}[item[0]]


def layout(items=ITEMS):
    """Where every button sits: ({name: (center_x, width)}, divider xs, volume x)."""
    row = sum(item_width(i) for i in items) + GAP * (len(items) - 1)
    assert row <= W, f"the bar is {row}px wide, more than the {W:.0f}px box"
    slots, dividers, vol_x = {}, [], None
    x = (W - row) / 2
    for item in items:
        w = item_width(item)
        if item[0] == "btn":
            slots[item[1]] = (x + w / 2, w)
        elif item[0] == "div":
            dividers.append(x + DIV / 2)
        else:
            vol_x = x
            vx = x
            for name, vw in VOL:
                if name != "sep":
                    slots[name] = (vx + vw / 2, vw)
                vx += vw
        x += w + GAP
    return slots, dividers, vol_x


def render_pieces():
    """The bar's background strip, a divider, and the volume segment.

    Separate images rather than one, because the strip is stretched across
    the whole window and anything drawn on it would stretch with it.
    """
    render(f'<svg xmlns="http://www.w3.org/2000/svg" width="{16*SCALE}" height="{STRIP*SCALE:.0f}" '
           f'viewBox="0 0 16 {STRIP}"><rect width="16" height="{STRIP}" fill="#1e1e1e"/>'
           f'<rect width="16" height="1" fill="#ffffff" fill-opacity="0.10"/></svg>',
           OUT / "btn_bar.png")
    render(f'<svg xmlns="http://www.w3.org/2000/svg" width="{2*SCALE}" height="{24*SCALE}" viewBox="0 0 2 24">'
           f'<rect x="0.5" width="1" height="24" fill="#ffffff" fill-opacity="0.12"/></svg>',
           OUT / "btn_div.png")
    render(f'<svg xmlns="http://www.w3.org/2000/svg" width="{VOL_W*SCALE}" height="{44*SCALE}" '
           f'viewBox="0 0 {VOL_W} 44"><rect width="{VOL_W}" height="44" rx="12" fill="{TILE_BG}"/>'
           f'<rect x="48" y="11" width="1" height="22" fill="#ffffff" fill-opacity="0.14"/></svg>',
           OUT / "btn_volbg.png")
    return "btn_bar.png", "btn_div.png", "btn_volbg.png"


#: How far past the 4:3 box the background strip reaches, in overlay widths
#: either side: enough for a 32:9 screen.
BAR_REACH = 3.0


def desc(action, cx, cy, w, h):
    return (f'"{action},{cx / W:.5f},{cy / H:.5f},rect,'
            f'{w / 2 / W:.5f},{h / 2 / H:.5f}"')


#: The toggles, in page-name order: button -> (hotkey, image off, image on).
#: A page's state is one bit per toggle.
TOGGLES = {
    "pause": ("pause_toggle", "pause", "play"),
    "mute": ("audio_mute", "sound", "muted"),
    "ff": ("toggle_fast_forward", "ff", "ff_on"),
    "slow": ("toggle_slowmotion", "slow", "slow_on"),
    # RetroArch's own turbo bind. With input_turbo_mode at "Single Button
    # (Toggle)" (overlay_bar.runtime_overrides) one press starts the turbo
    # button firing by itself and the next stops it.
    "turbo": ("turbo", "turbo", "turbo_on"),
}


#: The third kind of page, beside shown and hidden: the layout picker.
PICKER = "picker"


def page_name(state, hidden):
    """``b``/``h``/``l`` (bar shown/hidden/layout picker), then one letter per toggle, upper when on."""
    letters = "".join(name[0].upper() if on else name[0]
                      for name, on in zip(TOGGLES, state))
    prefix = "l" if hidden is PICKER else ("h" if hidden else "b")
    return prefix + letters


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    slots, dividers, vol_x = layout()
    bar, div, volbg = render_pieces()
    img = {
        "close": tile_png("close", "close", fg="#ff8a80"),
        "menu": tile_png("menu", "menu"),
        "pause": tile_png("pause", "pause"),
        "play": tile_png("play", "play", bg="#3584e4"),
        "reset": tile_png("reset", "reset"),
        "ff": tile_png("ff", "ff"),
        "ff_on": tile_png("ff_on", "ff", bg="#3584e4"),
        "slow": tile_png("slow", "slow"),
        "slow_on": tile_png("slow_on", "slow", bg="#3584e4"),
        "turbo": tile_png("turbo", "turbo"),
        "turbo_on": tile_png("turbo_on", "turbo", bg="#3584e4"),
        "save": tile_png("save", "save"),
        "load": tile_png("load", "load"),
        "sound": tile_png("sound", "sound", w=48, bg="none"),
        "muted": tile_png("muted", "muted", w=48, bg="#c01c28"),
        "vdown": tile_png("vdown", "minus", w=40, bg="none", icon_px=18),
        "vup": tile_png("vup", "plus", w=40, bg="none", icon_px=18),
        "fullscreen": tile_png("fullscreen", "fullscreen"),
        "hide": tile_png("hide", "hide"),
        # Overlay opacity is global, so the faded "show" button carries its
        # 45% in the image itself.
        "show": tile_png("show", "show", w=40, h=40, bg="#2a2a2a", icon_px=20,
                         opacity=SHOW_OPACITY, border="#ffffff30"),
        # The same button for the semi-transparent bar, which RetroArch draws
        # at TRANSLUCENT_OPACITY: the image makes up the difference.
        "show_translucent": tile_png("show_translucent", "show", w=40, h=40, bg="#2a2a2a",
                                     icon_px=20, opacity=SHOW_OPACITY / TRANSLUCENT_OPACITY,
                                     border="#ffffff30"),
    }

    for name in ("layout", "back", *(f"layout_{n}" for n in SCREEN_LAYOUTS)):
        img[name] = tile_png(name, name)

    _write(OUT / "openemux-bar.cfg", bar_lines(img, bar, div, volbg, dual=False), img)
    _write(OUT / "openemux-bar-dual.cfg", bar_lines(img, bar, div, volbg, dual=True), img)


def _write(path, lines, img):
    """The bar at ``path`` and its semi-transparent twin beside it."""
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    translucent = [line.replace(f"= {img['show']}", f"= {img['show_translucent']}")
                   for line in lines]
    twin = path.with_name(path.stem.replace("openemux-bar", "openemux-bar-translucent", 1)
                          if path.stem == "openemux-bar" else path.stem + "-translucent").with_suffix(".cfg")
    twin.write_text("\n".join(translucent) + "\n", encoding="utf-8")
    pages = sum(1 for line in lines if line.endswith("_full_screen = true"))
    print(f"{path.name}: {pages} pages, margin {STRIP:.0f}px = {STRIP / H:.4f} of the height")


def bar_lines(img, bar, div, volbg, dual):
    """The cfg's lines: every state shown and hidden, and the pickers when ``dual``."""
    slots, dividers, vol_x = layout(DUAL_ITEMS if dual else ITEMS)
    states = list(itertools.product((False, True), repeat=len(TOGGLES)))
    pages = [(state, hidden) for hidden in (False, True) for state in states]
    if dual:
        pages += [(state, PICKER) for state in states]
    lines = [
        "# Generated by scripts/build_overlay.py -- edit that, not this.",
        f"overlays = {len(pages)}",
    ]
    for i, (state, hidden) in enumerate(pages):
        o = f"overlay{i}"
        lines += [f'{o}_name = "{page_name(state, hidden)}"',
                  f"{o}_full_screen = true", f"{o}_normalized = true",
                  f"{o}_aspect_ratio = {W / H:.4f}",
                  f"{o}_block_y_separation = true",
                  # In a window narrower than 4:3, auto_scale fits the box to
                  # the width and centres it, which lifts the bar off the
                  # bottom edge and over the game. Y separation moves every
                  # descriptor below the middle down by exactly the height
                  # left over: the bar sits on the edge again (issue 1557).
                  f"{o}_auto_y_separation = true",
                  # RetroArch with OpenEmux patches keeps this share of the
                  # window clear below the picture while the page is up, so
                  # the pointer maps to the picture where it is drawn (issue
                  # 1557). Stock RetroArch ignores the key and the launcher
                  # keeps the margin pass there instead.
                  f"{o}_viewport_reserve_bottom = {0.0 if hidden is True else STRIP / H:.6f}"]
        if hidden is True:
            # The lone "show" button rides the right half's separation out to
            # the window's right edge, wherever that is.
            lines.append(f"{o}_auto_x_separation = true")
        else:
            # auto_scale treats a window wider than the overlay like a gamepad
            # layout and pushes the halves of the buttons apart. The dock is
            # one block: keep it centered and whole.
            lines.append(f"{o}_block_x_separation = true")
        descs = []  # (spec, image, next_target, core_options)
        if hidden is True:
            descs.append((desc("overlay_next|shader_next", W - 40, CY, 40, 40), img["show"],
                          page_name(state, False)))
        elif hidden is PICKER:
            # The picker (issue 1574): every button goes back to the bar in
            # the state it left, the layouts setting the core's options on
            # the way.
            p_slots, p_dividers, _vol = layout(PICKER_ITEMS)
            descs.append((desc("nul", W / 2, CY, W * (1 + 2 * BAR_REACH), STRIP), bar, None))
            for x in p_dividers:
                descs.append((desc("nul", x, CY, 1, 24), div, None))
            back = page_name(state, False)
            for name, (cx, w) in p_slots.items():
                options = f"@layout:{name[len('layout_'):]}@" if name.startswith("layout_") else None
                descs.append((desc("overlay_next", cx, CY, w, 44), img[name], back, options))
        else:
            descs.append((desc("nul", W / 2, CY, W * (1 + 2 * BAR_REACH), STRIP), bar, None))
            for x in dividers:
                descs.append((desc("nul", x, CY, 1, 24), div, None))
            descs.append((desc("nul", vol_x + VOL_W / 2, CY, VOL_W, 44), volbg, None))
            for name, (cx, w) in slots.items():
                if name in TOGGLES:
                    index = list(TOGGLES).index(name)
                    action, off, on = TOGGLES[name]
                    flipped = tuple(not v if k == index else v for k, v in enumerate(state))
                    descs.append((desc(f"{action}|overlay_next", cx, CY, w, 44),
                                  img[on if state[index] else off],
                                  page_name(flipped, False)))
                elif name == "hide":
                    descs.append((desc("overlay_next|shader_next", cx, CY, w, 44), img["hide"],
                                  page_name(state, True)))
                elif name == "layout":
                    descs.append((desc("overlay_next", cx, CY, w, 44), img["layout"],
                                  page_name(state, PICKER)))
                else:
                    descs.append((desc(ACTION[name], cx, CY, w, 44), img[name], None))
        lines.append(f"{o}_descs = {len(descs)}")
        for j, (spec, image, target, *options) in enumerate(descs):
            lines.append(f"{o}_desc{j} = {spec}")
            lines.append(f"{o}_desc{j}_overlay = {image}")
            if target:
                lines.append(f'{o}_desc{j}_next_target = "{target}"')
            if options and options[0]:
                lines.append(f'{o}_desc{j}_core_options = "{options[0]}"')
    return lines


if __name__ == "__main__":
    main()
