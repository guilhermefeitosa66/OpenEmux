"""The person's own picture behind the library, on any theme (issue 1235).

Settings ▸ System ▸ Interface ▸ Wallpaper puts a picture of the person's
choosing behind the library of the theme on screen, with a transparency of
its own. Where it is kept depends on whose theme it is:

* **Built-in Light and Dark and the ready-made themes** are never changed.
  Their wallpaper is a copy in the wallpapers folder named after the theme id
  (:func:`picture_path`), and its transparency sits in ``ui.wallpapers``
  (``ConfigManager.wallpaper``). ``theming`` lays it over the theme as it
  paints it, so switching away and back finds it again.
* **The person's own themes** take the picture into the theme itself
  (:func:`into_theme`), the way the theme editor does, so the editor and the
  window never show two different pictures, and Export carries it.

Either way the picture goes through ``theme_images.import_image``: checked,
decoded and stored as a PNG copy, so the person's own file is never
referenced and can be moved or deleted.

The transparency is the picture's *dim*: how much of the library's color is
laid over it, 0-90% in 5% steps (the theme format's own range for
``library_image_dim``). A new wallpaper starts at :func:`readable_dim`, the
lowest dim at which the theme's text still reads at WCAG AA over the
picture's average color; the person may go below it, and Settings then says
the text may be hard to read.

Widget-free: GdkPixbuf only, through ``theme_images``, so it runs off the
main thread and in the host test run. ``theme_images`` is imported where a
picture is read, not at the top: ``config`` imports this module for its
pure helpers, and the MCP server, which imports ``config``, loads no
GdkPixbuf.
"""

from pathlib import Path

from openemux.core.cartridge_colors import parse_hex
from openemux.core.contrast import WCAG_AA, contrast_ratio
from openemux.core.custom_themes import IMAGES_DIR, KEYS_BY_NAME, mix
from openemux.core.theme import THEME_DARK, THEME_LIGHT, is_custom_theme_id, is_ready_made

def _images():
    from openemux.core import theme_images
    return theme_images


#: The long side of a stored wallpaper. A wallpaper never leaves the machine,
#: so it keeps more pixels than a shareable theme file
#: (``theme_images.MAX_SIDE``) and stays sharp on 4K and ultrawide screens
#: (open question 4 of issue 1235).
MAX_SIDE = 3840
#: The transparency slider's step and top, in percent.
DIM_STEP = 5
DIM_MAX = 90
#: The text that must stay readable over the picture, on ``library_bg``: the
#: games' names. Secondary text is left out on purpose: libadwaita's own
#: gray on white sits at 5.1:1 with no picture at all, so on a light theme
#: almost any dark picture would start at the top of the slider.
TEXT_KEYS = ("text_primary",)
#: Where a picture taken into the person's own theme is kept, in the theme.
THEME_PICTURE = f"{IMAGES_DIR}/library.png"


def holds_override(theme_id):
    """Whether ``theme_id``'s wallpaper is kept apart from the theme.

    True for built-in Light and Dark and the ready-made themes, which are
    never changed; False for the person's own themes (:func:`into_theme`)
    and for anything else, System included (it shows a slot's theme).
    """
    return theme_id in (THEME_LIGHT, THEME_DARK) or is_ready_made(theme_id)


def is_own(theme_id):
    """Whether ``theme_id`` is one of the person's own themes."""
    return is_custom_theme_id(theme_id)


def picture_path(folder, theme_id):
    """Where ``theme_id``'s wallpaper is stored in ``folder``.

    Only an id :func:`holds_override` accepts ever becomes a file name, so
    nothing read from the config can point outside the folder.
    """
    if not holds_override(theme_id):
        raise ValueError(f"no wallpaper for {theme_id!r}")
    return Path(folder) / f"{theme_id}.png"


def snap_dim(value, default=None):
    """``value`` as a whole percent on the slider's steps, 0-90.

    Unreadable gives ``default``.
    """
    try:
        value = float(value)
    except (TypeError, ValueError):
        return default
    if value != value:  # NaN
        return default
    value = min(float(DIM_MAX), max(0.0, value))
    return int(round(value / DIM_STEP)) * DIM_STEP


def base_dim(base):
    """The base's own library dim, in percent: what a theme starts from."""
    return int(round(KEYS_BY_NAME["library_image_dim"].default(base) * 100))


def readable_dim(base, values, average):
    """The lowest dim (percent) at which the theme's text reads over a picture.

    ``average`` is the picture's mean color; the dimmed picture is that color
    moved ``dim`` of the way to the library's, which is what
    ``theme_images.render`` lays over it. Every text color in
    :data:`TEXT_KEYS` must reach WCAG AA (4.5:1). A picture nothing can make
    readable gets :data:`DIM_MAX`; an unreadable color, the base's own dim.
    """
    if parse_hex(average) is None:
        return base_dim(base)

    def effective(key):
        return values.get(key, KEYS_BY_NAME[key].default(base))

    surface = effective("library_bg")
    texts = [effective(key) for key in TEXT_KEYS]
    for dim in range(0, DIM_MAX + 1, DIM_STEP):
        shown = mix(average, surface, dim / 100)
        if all(contrast_ratio(text, shown) >= WCAG_AA for text in texts):
            return dim
    return DIM_MAX


def picture_readable_dim(path, base, values):
    """:func:`readable_dim` of the picture at ``path`` under a theme."""
    return readable_dim(base, values, _images().average_color(path))


def store_picture(source, folder, theme_id, base, values):
    """Copy ``source`` as ``theme_id``'s wallpaper; return its readable dim.

    Raises ``theme_images.ThemeImageError`` (nothing written) when it is not
    a picture a background can use, ``OSError`` when it cannot be written.
    """
    target = picture_path(folder, theme_id)
    target.parent.mkdir(parents=True, exist_ok=True)
    _images().import_image(source, target, max_side=MAX_SIDE)
    return picture_readable_dim(target, base, values)


def remove_picture(folder, theme_id):
    """Delete ``theme_id``'s wallpaper file, if there is one."""
    picture_path(folder, theme_id).unlink(missing_ok=True)


def _save_with_picture(store, theme, write, dim=None, extra=None):
    """Save ``theme`` with a library picture ``write(path)`` puts in place.

    The picture goes into a staging copy of the theme's images first
    (``ThemeStore.stage``), so a failure leaves the theme as it was.
    ``dim`` (percent) is the picture's transparency; None measures the
    picture and starts at its readable dim. ``extra`` holds more values to
    set with it.
    """
    staging = store.stage(theme)
    try:
        target = staging / THEME_PICTURE
        write(target)
        if dim is None:
            dim = picture_readable_dim(target, theme.base, theme.values)
        values = dict(theme.values)
        values["library_image"] = THEME_PICTURE
        values["library_image_dim"] = dim / 100
        values.update(extra or {})
        return store.save(theme.copy(values=values), images_from=staging)
    finally:
        store.discard(staging)


def into_theme(store, theme, source):
    """Take ``source`` in as the library picture of the person's own ``theme``.

    Stored at the theme format's size (``theme_images.MAX_SIDE``), since a
    theme can be exported, with its dim set to the picture's readable one.
    Returns the saved theme.
    """
    return _save_with_picture(
        store, theme, lambda target: _images().import_image(source, target)
    )


def copy_into(store, theme, picture, dim):
    """Make the wallpaper ``picture`` (at ``dim`` percent) ``theme``'s own.

    What "Duplicate" does with a ready-made theme's wallpaper: the copy is an
    ordinary theme, so the picture is re-encoded at the theme format's size.
    """
    return _save_with_picture(
        store, theme, lambda target: _images().import_image(picture, target),
        dim=dim, extra={"library_image_fit": "cover"},
    )


def set_theme_dim(store, theme, dim):
    """Save the person's own ``theme`` with its picture at ``dim`` percent."""
    values = dict(theme.values)
    values["library_image_dim"] = dim / 100
    return store.save(theme.copy(values=values))


def without_picture(store, theme):
    """Save the person's own ``theme`` with no library picture."""
    values = {
        key: value for key, value in theme.values.items()
        if key not in ("library_image", "library_image_dim")
    }
    return store.save(theme.copy(values=values))


def theme_dim(theme):
    """The person's own ``theme``'s library dim, in percent."""
    return snap_dim(theme.effective("library_image_dim") * 100, base_dim(theme.base))

