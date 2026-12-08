"""Applying the chosen theme to libadwaita (issue #198, custom themes issue 1011).

The only place that talks to ``Adw.StyleManager``. Kept apart from the window
so the app can set the scheme before any window exists -- switching it after
the first one is drawn is a visible flash.

A custom theme is its base's color scheme plus one app-wide
``Gtk.CssProvider`` holding the stylesheet generated from its values
(``theme_css``). Switching themes swaps that provider's text; a built-in
theme empties it. Nothing needs a restart.

A theme's background images (issue 1012) are painted from processed copies
(``theme_images``): one is used at once when it is already in the cache, and
otherwise rendered on a worker thread while the area shows its plain color;
the stylesheet is reloaded when it is ready, unless something else was
painted meanwhile. The sizes the widgets read themselves (grid gap, card
size, sidebar width) and Big Picture's palette are not CSS here: whoever
needs them registers with ``add_listener`` and reads ``current_paint()``.

Under ``system`` the color scheme stays at the desktop's (``DEFAULT``) and the
slot matching it (``ui.theme_light`` / ``ui.theme_dark``) is painted over it;
``notify::dark`` repaints the other slot when the desktop flips. Each slot
holds a theme of its own base, so the scheme the desktop picks is always the
one the slot's colors were made for. A forced scheme (a live preview, Big
Picture) is never taken for the desktop's: the slot only follows while the
scheme is ``DEFAULT`` and nothing is suspended.

A ready-made theme's library picture is drawn live by the window
(``ui/scene_background``) from its SVG, laid out for whatever shape the
library has as it is resized; :func:`library_scene` says what to draw. The
PNG's processed copy is still painted under it by CSS: what shows until the
scene is drawn, and what Big Picture paints.

The person's "Background picture" setting applies over every theme
(``set_background_picture``): off paints no picture at all, and a strength
under 100% fades the picture further toward the area's color than the
theme's own dim -- never less, so the theme's contrast check still holds.
The strength is folded into the dim the render is keyed by, and the theme
editor, which checks the theme as it is, is not affected.

The person's own wallpaper (issue 1235) takes the place of a built-in or
ready-made theme's library picture as that theme is painted
(:func:`set_wallpapers`, :func:`with_wallpaper`): whichever way the theme
reaches the screen -- picked, a System slot, put back after a preview -- it
goes through :func:`_paint_theme` or :func:`_paint_builtin`, which look the
wallpaper up by the theme's id. Built-in Light and Dark are then painted as
a custom paint with no colors of their own (``Paint.stock``), so the picture
has somewhere to go and everything else stays libadwaita's.
"""

import logging
import threading
import weakref
from dataclasses import dataclass, field
from pathlib import Path

import gi

gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gdk, GLib, Gtk

from openemux.core import ready_themes, theme_images, wallpapers
from openemux.core.custom_themes import IMAGE_AREAS, IMAGE_SURFACES, KEYS_BY_NAME
from openemux.core.theme import (
    THEME_DARK, THEME_LIGHT, THEME_SYSTEM, normalize_slot, normalize_theme, resolve_slot,
)
from openemux.ui import theme_css

logger = logging.getLogger(__name__)

_COLOR_SCHEMES = {
    THEME_LIGHT: Adw.ColorScheme.FORCE_LIGHT,
    THEME_DARK: Adw.ColorScheme.FORCE_DARK,
}

#: Above the app's ``style.css`` (APPLICATION) so a theme's rules win over
#: it. Big Picture's dress sits at the same level, and its rules, all under
#: ``.big-picture``, are the more specific ones, so it keeps its own palette
#: (theming it is a later part of issue 1010).
PROVIDER_PRIORITY = Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1

_provider = None
#: Big Picture is on screen: it paints itself from the theme (issue 1012),
#: so the desktop's provider is emptied until it closes.
_suspended = False
#: What is on screen: (theme id, base, values, image dir), for ``restore``.
_applied = (THEME_SYSTEM, None, {}, None)
#: Where processed backgrounds are cached; set by the app at start-up.
_cache_dir = None
#: Bumped on every paint, so a background finishing late for an earlier
#: paint does not reload over a newer one.
_generation = 0
_listeners = []
#: System mode's slots and where their themes come from: (store, light, dark).
_slots = (None, THEME_LIGHT, THEME_DARK)
#: The slot theme painted under ``system`` (None outside it), so a
#: ``notify::dark`` that changes nothing repaints nothing.
_system_shown = None
_dark_handler = None
#: Processed backgrounds being rendered, and who waits for each one.
_rendering = set()
_waiting = {}
#: The "Background picture" setting: shown at all, and how strongly (0-100).
_picture_shown = True
_picture_strength = 100
#: Where the person's wallpapers come from: ``lookup(theme_id)`` gives
#: (picture path, dim percent) or None. The app hands in the config's.
_wallpapers = None


@dataclass
class Paint:
    """What a custom theme put on screen; ``base`` is None for a built-in."""

    base: str = None
    values: dict = field(default_factory=dict)
    folder: Path = None
    #: area -> {"uri", "fit", "path", "source"} for the backgrounds ready to
    #: show; "source" is the picture (or drawing) it was made from.
    backgrounds: dict = field(default_factory=dict)
    #: Built-in Light or Dark carrying a wallpaper: the colors are
    #: libadwaita's own, so whatever themes itself from the paint's colors
    #: (Big Picture) treats it as the built-in it is.
    stock: bool = False

    def effective(self, key):
        if key in self.values:
            return self.values[key]
        return KEYS_BY_NAME[key].default(self.base or THEME_DARK)


_paint = Paint()


def _spawn(target):
    threading.Thread(target=target, daemon=True).start()


def set_cache_dir(path):
    global _cache_dir
    _cache_dir = Path(path) if path is not None else None


def _ref(callback):
    # A window's method is held weakly: a window that went away without
    # saying so must not be kept alive, nor called, by the theme.
    if hasattr(callback, "__self__"):
        return weakref.WeakMethod(callback)
    return lambda: callback


def add_listener(callback):
    """Call ``callback()`` after every change of what is painted."""
    remove_listener(callback)
    _listeners.append(_ref(callback))


def remove_listener(callback):
    _listeners[:] = [ref for ref in _listeners if ref() not in (None, callback)]


def _notify():
    for ref in list(_listeners):
        callback = ref()
        if callback is None:
            continue
        try:
            callback()
        except Exception:  # noqa: BLE001 - one listener must not stop the rest
            logger.exception("Theme listener failed")


def current_paint():
    """The custom theme on screen (``base`` None when it is a built-in)."""
    return _paint


def background_settings(base, values, area):
    """(dim, blur, surface color, fit) of ``area``'s image under ``values``."""
    def effective(key):
        return values[key] if key in values else KEYS_BY_NAME[key].default(base)

    return (
        effective(f"{area}_image_dim"),
        effective(f"{area}_image_blur"),
        effective(IMAGE_SURFACES[area]),
        effective(f"{area}_image_fit"),
    )


def drawing_for(folder, area, name):
    """The SVG a ready-made theme's ``area`` picture is drawn from, or None.

    Only the shipped themes have one, beside their PNG; a picture a person
    imported (or a copy of a ready-made theme) is painted as it is.
    """
    if folder is None or name != f"images/{area}.png":
        return None
    folder = Path(folder)
    if folder.parent != ready_themes.ASSETS_DIR:
        return None
    drawing = folder / f"{area}.svg"
    return drawing if drawing.is_file() else None


def set_wallpapers(lookup):
    """Where the person's wallpapers come from (issue 1235); None for none.

    Takes effect from the next paint; the caller repaints when it changes
    one (``apply_settings``).
    """
    global _wallpapers
    _wallpapers = lookup


def wallpaper_for(theme_id):
    """(picture path, dim percent) of ``theme_id``'s wallpaper, or None."""
    if _wallpapers is None or not wallpapers.holds_override(theme_id):
        return None
    return _wallpapers(theme_id)


def with_wallpaper(values, wallpaper):
    """``values`` with the library picture swapped for ``wallpaper``.

    The picture is named by its absolute path: ``prepare_backgrounds`` joins
    a picture's name onto the theme's folder, and joining an absolute path
    gives that path, so the theme's other picture (its sidebar's) still
    comes from the theme's folder. ``drawing_for`` sees no shipped name, so
    a ready-made theme's live scene steps aside for it.
    """
    path, dim = wallpaper
    values = dict(values)
    values["library_image"] = str(path)
    values["library_image_dim"] = dim / 100
    values["library_image_fit"] = "cover"
    return values


def shown_theme_id():
    """The id of the theme on screen: under System, the slot's theme."""
    if _applied[0] == THEME_SYSTEM and _system_shown is not None:
        return _system_shown
    return _applied[0]


def faded_dim(dim, strength):
    """``dim`` (percent) with the picture shown at ``strength`` percent of it.

    At 100 the theme's own dim; at 0 the picture is all surface color.
    """
    return int(round(100 - (100 - dim) * strength / 100))


def set_background_picture(shown, strength=100):
    """The person's "Background picture" setting, applied to what is on screen.

    Big Picture included: it paints from ``current_paint()`` and hears the
    change through the listeners.
    """
    global _picture_shown, _picture_strength
    strength = max(0, min(100, int(strength)))
    if (shown, strength) == (_picture_shown, _picture_strength):
        return
    _picture_shown, _picture_strength = bool(shown), strength
    if _paint.base is None:
        return
    _repaint_backgrounds()


@dataclass(frozen=True)
class LibraryScene:
    """What the window draws live behind the library (``ui/scene_background``)."""

    drawing: Path
    #: Percent of the area's color laid over the picture.
    dim: int
    surface: str


def library_scene():
    """The ready-made scene to draw behind the library right now, or None.

    None under a theme with no drawing, with the picture off (or at 0%),
    while Big Picture is up, and for a blurred picture, which only its
    processed copy can show.
    """
    if _suspended or _paint.base is None or not picture_shown():
        return None
    drawing = drawing_for(_paint.folder, "library", _paint.values.get("library_image"))
    if drawing is None:
        return None
    dim, blur, surface, _fit = background_settings(_paint.base, _paint.values, "library")
    if blur > 0:
        return None
    return LibraryScene(drawing, faded_dim(int(round(dim * 100)), _picture_strength), surface)


def picture_shown():
    """Whether the setting lets any picture show (off or 0% shows none)."""
    return _picture_shown and _picture_strength > 0


def prepare_backgrounds(base, values, folder, on_ready=None, on_screen=False):
    """The processed backgrounds of a theme that are ready now, by area.

    Each one not yet in the cache is rendered on a worker thread, and
    ``on_ready()`` runs on the main loop when it lands. Returns
    ``{area: {"path", "uri", "fit", "source"}}``.

    ``on_screen`` is for what the window paints: the person's "Background
    picture" setting applies, and while a picture renders the one on screen
    from the same source stays. Without it (the theme editor) the theme is
    taken as it is.
    """
    ready = {}
    if folder is None or _cache_dir is None:
        return ready
    if on_screen and not picture_shown():
        return ready
    for area in IMAGE_AREAS:
        name = values.get(f"{area}_image")
        source = Path(folder) / name if name else None
        if source is None or not source.is_file():
            continue
        dim, blur, surface, fit = background_settings(base, values, area)
        # The format stores the dim as a fraction; the renderer takes percent.
        dim = int(round(dim * 100))
        if on_screen:
            dim = faded_dim(dim, _picture_strength)
        target = theme_images.processed_path(source, dim, blur, surface, _cache_dir)
        if target.is_file():
            ready[area] = {"path": target, "uri": target.as_uri(), "fit": fit, "source": source}
            continue

        shown = _paint.backgrounds.get(area)
        if on_screen and shown is not None and shown.get("source") == source:
            ready[area] = shown  # the same picture at the old strength, until then
        if not _queue(target, on_ready):
            continue
        # What is on screen must survive the pruning this render does.
        protect = [background["path"] for background in _paint.backgrounds.values()]

        def work(source=source, dim=dim, blur=blur, surface=surface, target=target,
                 protect=protect):
            done = theme_images.render(source, dim, blur, surface, _cache_dir, protect)
            GLib.idle_add(_landed, target, done is not None)

        _spawn(work)
    return ready


def rendering():
    """Whether a background is still being rendered (a crossfade waits for it)."""
    return bool(_rendering)


def _queue(target, on_ready):
    """Note who waits for ``target``; True when its render must be started."""
    if on_ready is not None:
        _waiting.setdefault(target, []).append(on_ready)
    if target in _rendering:
        return False  # one render per picture: it calls every waiter back
    _rendering.add(target)
    return True


def _repaint_backgrounds():
    """Prepare the backgrounds of what is on screen again, and paint them."""
    paint = _paint
    _paint.backgrounds = prepare_backgrounds(
        paint.base, paint.values, paint.folder,
        on_ready=_repaint_when_ready(_generation, paint.base, paint.values, paint.folder),
        on_screen=True,
    )
    _refresh()


def _repaint_when_ready(generation, base, values, folder):
    def landed():
        # A background finished: paint again, unless something newer did.
        if generation == _generation:
            _paint.backgrounds = prepare_backgrounds(base, values, folder, on_screen=True)
            _refresh()

    return landed


def _landed(target, ok):
    """A render finished (on the main loop): call back whoever waited for it."""
    _rendering.discard(target)
    waiters = _waiting.pop(target, [])
    if ok:
        for callback in waiters:
            callback()
    return GLib.SOURCE_REMOVE


def uses_css_variables():
    """libadwaita 1.6 paints from CSS variables; 1.5 rejects their syntax."""
    return (Adw.get_major_version(), Adw.get_minor_version()) >= (1, 6)


def _custom_provider():
    global _provider
    if _provider is None:
        display = Gdk.Display.get_default()
        if display is None:
            return None
        _provider = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(display, _provider, PROVIDER_PRIORITY)
    return _provider


def _load_css(text):
    provider = _custom_provider()
    if provider is not None:
        # load_from_string is GTK 4.12+; load_from_data is what 4.10 had.
        if hasattr(provider, "load_from_string"):
            provider.load_from_string(text)
        else:  # pragma: no cover - GTK older than 4.12, never in CI or the devbox
            provider.load_from_data(text, -1)


def _stylesheet():
    return theme_css.stylesheet(
        _paint.values, css_variables=uses_css_variables(), base=_paint.base,
        backgrounds=_paint.backgrounds,
    )


def paint(base, values, folder=None, scheme=None, stock=False):
    """Paint ``values`` over ``base`` (light or dark) right now.

    ``scheme`` is the ``Adw.ColorScheme`` to set; by default the base's.
    ``stock`` marks built-in Light or Dark carrying a wallpaper.
    """
    global _paint, _generation
    _generation += 1
    generation = _generation
    values = dict(values)
    landed = _repaint_when_ready(generation, base, values, folder)
    _paint = Paint(base, values, folder,
                   prepare_backgrounds(base, values, folder, on_ready=landed, on_screen=True),
                   stock=stock)
    Adw.StyleManager.get_default().set_color_scheme(
        _COLOR_SCHEMES[base] if scheme is None else scheme
    )
    _refresh()


def _refresh():
    if not _suspended:
        _load_css(_stylesheet())
    _notify()


def apply_settings(config):
    """Put the theme ``config`` stores on screen, System's slots included."""
    ui = config.get_ui_settings()
    return apply_theme(ui["theme"], store=config.themes,
                       slots=(ui["theme_light"], ui["theme_dark"]))


def apply_theme(theme, store=None, slots=None):
    """Put ``theme`` on screen: a built-in one, or a custom id from ``store``.

    A custom id with no readable theme behind it paints ``system``.
    ``slots`` is System mode's (light, dark) pair; left out, it is plain
    Light and Dark. Returns the theme id that was actually applied.
    """
    global _applied, _slots, _system_shown
    theme = normalize_theme(theme)
    light, dark = slots if slots is not None else (THEME_LIGHT, THEME_DARK)
    _slots = (store, normalize_slot(light, THEME_LIGHT), normalize_slot(dark, THEME_DARK))
    _system_shown = None
    custom = None
    if theme not in (THEME_SYSTEM, THEME_LIGHT, THEME_DARK):
        custom = store.get(theme) if store is not None else None
        if custom is None:
            logger.info("Theme %s is not available; using System", theme)
            theme = THEME_SYSTEM
    if custom is not None:
        _applied = (theme, custom.base, dict(custom.values), custom.folder)
        _paint_theme(theme, custom.base, custom.values, custom.folder)
        return theme
    _applied = (theme, None, {}, None)
    if theme == THEME_SYSTEM:
        _paint_system()
    else:
        _paint_builtin(theme)
    return theme


def _paint_system():
    """The slot the desktop asks for, over the desktop's own scheme."""
    global _system_shown
    _watch_dark()
    style = Adw.StyleManager.get_default()
    # Back to DEFAULT first: get_dark() is the desktop's only from there.
    style.set_color_scheme(Adw.ColorScheme.DEFAULT)
    _system_shown, theme = _system_choice(style)
    if theme is None:
        _paint_builtin(THEME_SYSTEM, wallpaper_id=_system_shown)
    else:
        _paint_theme(theme.id, theme.base, theme.values, theme.folder,
                     scheme=Adw.ColorScheme.DEFAULT)


def _system_choice(style):
    """(what it is called, the theme or None) of the slot the desktop asks for."""
    store, light, dark = _slots
    slot = THEME_DARK if style.get_dark() else THEME_LIGHT
    theme = resolve_slot(dark if slot == THEME_DARK else light, slot, store)
    return (theme.id if theme is not None else slot), theme


def _watch_dark():
    global _dark_handler
    if _dark_handler is None:
        _dark_handler = Adw.StyleManager.get_default().connect(
            "notify::dark", lambda *_args: _on_dark_changed()
        )


def _on_dark_changed():
    """The desktop flipped: paint System's other slot, if that is what shows."""
    if _applied[0] != THEME_SYSTEM or _suspended or _system_shown is None:
        return
    style = Adw.StyleManager.get_default()
    if style.get_color_scheme() != Adw.ColorScheme.DEFAULT:
        return  # a preview or Big Picture forced it: not the desktop talking
    if _system_choice(style)[0] != _system_shown:
        _paint_system()


def _paint_theme(theme_id, base, values, folder, scheme=None):
    """Paint a ready-made or custom theme, with its wallpaper if it has one."""
    wallpaper = wallpaper_for(theme_id)
    if wallpaper is not None:
        values = with_wallpaper(values, wallpaper)
    paint(base, values, folder, scheme=scheme)


def _paint_builtin(theme, wallpaper_id=None):
    """Put a built-in theme on screen: libadwaita's colors, nothing custom.

    ``wallpaper_id`` is the theme whose wallpaper applies (System names its
    slot, ``light`` or ``dark``); with one, the picture is painted over the
    stock colors (``Paint.stock``).
    """
    global _paint, _generation
    wallpaper = wallpaper_for(wallpaper_id or theme)
    if wallpaper is not None:
        base = wallpaper_id or theme
        paint(base, with_wallpaper({}, wallpaper), wallpaper[0].parent,
              scheme=_COLOR_SCHEMES.get(theme, Adw.ColorScheme.DEFAULT), stock=True)
        return
    _generation += 1
    _paint = Paint()
    scheme = _COLOR_SCHEMES.get(theme, Adw.ColorScheme.DEFAULT)
    Adw.StyleManager.get_default().set_color_scheme(scheme)
    if _provider is not None:
        _load_css("")
    _notify()


def restore():
    """Put back what the last ``apply_theme`` painted (after a live preview)."""
    theme, base, values, folder = _applied
    if theme == THEME_SYSTEM:
        _paint_system()
    elif base is None:
        _paint_builtin(theme)
    else:
        _paint_theme(theme, base, values, folder)


def set_suspended(suspended):
    """Take the custom colors off while Big Picture is shown, and back after."""
    global _suspended
    if suspended == _suspended:
        return
    _suspended = suspended
    if suspended:
        if _provider is not None:
            _load_css("")
    else:
        # The scheme is Big Picture's to give back; only the colors return here.
        if _paint.base is not None:
            _load_css(_stylesheet())
        # The desktop may have flipped while Big Picture held the scheme.
        _on_dark_changed()
    _notify()  # the live scene hides under Big Picture, and comes back after


def applied_theme():
    """The id ``apply_theme`` last put on screen."""
    return _applied[0]


def is_dark():
    """Whether the interface is being painted dark *right now*.

    Not the same question as the stored setting: under ``system`` the answer
    is the desktop's, and it can change while the app is open.
    """
    return bool(Adw.StyleManager.get_default().get_dark())


def system_accent():
    """The desktop's accent color as ``#rrggbb``, or None before libadwaita 1.6.

    What ``@accent_bg_color`` is under a theme that leaves "Accent buttons"
    alone, for what is painted by hand rather than by CSS (the rubber band,
    issue 1060). libadwaita 1.5, which CI runs, has no accent colors: there
    it is the default blue the caller falls back to.
    """
    getter = getattr(Adw.StyleManager.get_default(), "get_accent_color_rgba", None)
    if getter is None:
        return None
    rgba = getter()
    return "#" + "".join(
        f"{int(round(max(0.0, min(1.0, channel)) * 255)):02x}"
        for channel in (rgba.red, rgba.green, rgba.blue)
    )
