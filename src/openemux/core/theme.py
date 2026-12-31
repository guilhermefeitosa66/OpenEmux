"""The interface theme the user picked (issue #198).

Three built-in values, stored as ``ui.theme``: ``system`` follows the desktop
-- what the app did before there was a setting at all -- while ``light`` and
``dark`` pin it regardless of what GNOME is doing. Besides those, ``ui.theme``
may hold the id of one of the user's own themes (issue 1011,
``openemux.core.custom_themes``). Config cannot know which theme folders
exist, so any well-formed id is kept here; one that has no folder is painted
as ``system`` when it is applied.

Only the vocabulary lives here, never libadwaita: config and its tests must
stay importable without GTK. The mapping onto ``Adw.ColorScheme`` is in
``openemux.ui.theming``.

System mode has two slots (``ui.theme_light`` and ``ui.theme_dark``): the
theme shown while the desktop asks for light, and the one shown while it asks
for dark. Each holds Light/Dark or the id of a ready-made or user theme of
that base. A config from before the slots holds plain Light and Dark, which is
exactly what System did before they existed.

A new install starts on the OpenEmux theme (issue 1597), the project's own
palette, with OpenEmux in the dark slot too, so the header toggle goes from
it to Light and back to it (``NEW_INSTALL_THEMES``). A config that already
exists keeps what it holds, and a key it lacks keeps meaning what it meant
when it was written (``DEFAULT_THEME``, plain Light and Dark): every config
written since issue #198 stores ``ui.theme``, so "never chose" cannot be told
from "chose System", and nobody's look changes on an update.
"""

import re

THEME_SYSTEM = "system"
THEME_LIGHT = "light"
THEME_DARK = "dark"

#: Also the order the Preferences combo lists them in.
THEMES = (THEME_SYSTEM, THEME_LIGHT, THEME_DARK)

#: The theme of a new install (issue 1597): the project's own palette.
THEME_OPENEMUX = "openemux"

#: The ready-made themes the app ships (issue 1012): read-only, like the
#: three above, with the same ids on Android. OpenEmux, the project's own,
#: comes first (issue 1597). Their colors and pictures are in
#: ``openemux.core.ready_themes``; the ids are reserved here so a user theme
#: can never take one.
READY_MADE = (THEME_OPENEMUX, "pastel", "dracula", "kitty", "neon", "tokyo-night", "rose-pine",
              "rose-pine-dawn", "nord", "nord-light",
              "gruvbox", "gruvbox-light",
              "solarized", "solarized-light",
              "everforest", "everforest-light")

#: What a missing or unusable ``ui.theme`` means: System, which is what an
#: older config meant by having none, and what a theme that is gone paints.
DEFAULT_THEME = THEME_SYSTEM

#: The ``ui`` theme keys a new install starts with (issue 1597): OpenEmux,
#: and OpenEmux in System mode's dark slot, so the toggle comes back to it.
#: Only a config created from nothing gets them (``ConfigManager``).
NEW_INSTALL_THEMES = {
    "theme": THEME_OPENEMUX,
    "theme_light": THEME_LIGHT,
    "theme_dark": THEME_OPENEMUX,
}

#: A custom theme's id: its folder name, so lower-case, digits and dashes.
_CUSTOM_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")


def is_custom_theme_id(value):
    """Whether ``value`` can name a user theme (never a built-in one)."""
    return (
        isinstance(value, str)
        and value not in THEMES
        and value not in READY_MADE
        and bool(_CUSTOM_ID.match(value))
    )


def is_ready_made(value):
    return value in READY_MADE


def normalize_theme(value):
    """Anything unknown -- an older config, a hand-edited typo -- is the default."""
    if isinstance(value, str) and value.strip().lower() in THEMES:
        return value.strip().lower()
    if is_custom_theme_id(value) or is_ready_made(value):
        return value
    return DEFAULT_THEME


#: The two slots of System mode, named after the base each one holds.
SLOTS = (THEME_LIGHT, THEME_DARK)


def normalize_slot(value, slot):
    """A slot's stored value: the slot's own built-in when it is unusable.

    ``system`` and the other slot's built-in can never fill a slot. Config
    cannot see a ready-made or user theme's base, so those ids are kept here
    and checked when the slot is painted (``resolve_slot``).
    """
    theme = normalize_theme(value)
    if theme in THEMES and theme != slot:
        return slot
    return theme


def resolve_slot(theme_id, slot, store):
    """The theme a slot paints, or None for the slot's plain built-in.

    A theme that is gone (a deleted user theme) or whose base is not the
    slot's (a hand-edited config) falls back to the built-in: a dark theme
    painted while the desktop asks for light is what the slot exists to avoid.
    """
    if theme_id in THEMES:
        return None
    theme = store.get(theme_id) if store is not None else None
    if theme is None or theme.base != slot:
        return None
    return theme


def toggled_theme(currently_dark, light=THEME_LIGHT, dark=THEME_DARK):
    """What the header toggle switches to, given what is on screen right now.

    Deliberately reads the rendered appearance rather than the stored value:
    from ``system`` there is no "other" theme to flip to, but there is always
    a visible one to flip away from. It goes to the other slot of System
    mode, ``light`` or ``dark``: the person's own light and dark themes, and
    plain Light and Dark until they pick some.
    """
    return light if currently_dark else dark
