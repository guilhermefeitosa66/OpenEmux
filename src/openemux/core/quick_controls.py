"""What the quick controller setup shows under the drawing (issue 1578).

The quick setup is a small dialog for one console: its controller drawing and,
under it, the in-game control bar as the player sees it in game, each button
with the key or pad combo that triggers it. This module is the part of that
which needs no widget: the bar's buttons in their in-game order, which of them
a console has, and the text under each.

The order follows ``ITEMS`` in ``scripts/build_overlay.py``, the bar itself.
Two of its buttons have no binding OpenEmux owns: Exit is RetroArch's own
``input_exit_emulator`` (left at its stock key by ``input_baseline``), and
Hide controls is a swap of overlay pages with no hotkey at all. They are shown
all the same, so the row is the bar, but nothing can be bound to them here.
"""

from collections import namedtuple

from openemux.core.gamepad_reader import describe_token
from openemux.core.input_actions import (
    GAMEPLAY_ACTIONS_FULL,
    GLOBAL_HOTKEY_ACTIONS,
    OPTIONAL_ACTIONS,
    get_actions_for_console,
)
from openemux.core.retroarch_input_defaults import GLOBAL_DEFAULTS

#: One button of the bar. ``action`` is the profile action it is bound
#: through, or None for a button with a fixed binding; ``label_key`` is the
#: i18n key of its name; ``fixed`` is the stock key of a button RetroArch
#: binds itself ("" when it has none).
BarItem = namedtuple("BarItem", "id action icon label_key fixed")

#: Exit's key: RetroArch's own, which OpenEmux leaves alone.
EXIT_KEY = GLOBAL_DEFAULTS.get("input_exit_emulator", "")


def _bound(action, icon):
    return BarItem(action, action, icon, f"input.action.{action}", "")


#: The bar, left to right, as ``scripts/build_overlay.py`` lays it out. The
#: screen layout switch is the DS and 3DS's (issue 1574); it is kept only where
#: the console lists the action.
BAR_ITEMS = (
    BarItem("exit", None, "openemux-bar-exit-symbolic", "quick_controller.bar.exit", EXIT_KEY),
    _bound("menu_toggle", "open-menu-symbolic"),
    _bound("pause_toggle", "media-playback-pause-symbolic"),
    _bound("reset_game", "view-refresh-symbolic"),
    _bound("slowmotion_toggle", "openemux-bar-slow-symbolic"),
    _bound("fast_forward_toggle", "media-seek-forward-symbolic"),
    _bound("turbo", "openemux-bar-turbo-symbolic"),
    _bound("save_state", "openemux-bar-save-symbolic"),
    _bound("load_state", "openemux-bar-load-symbolic"),
    _bound("audio_mute", "audio-volume-muted-symbolic"),
    _bound("volume_down", "list-remove-symbolic"),
    _bound("volume_up", "list-add-symbolic"),
    _bound("fullscreen_toggle", "view-fullscreen-symbolic"),
    _bound("screen_layout_next", "openemux-bar-layout-symbolic"),
    BarItem("hide", None, "view-conceal-symbolic", "quick_controller.bar.hide", ""),
)

#: The action that makes every hotkey need a button held (issue 124).
HOTKEY_ACTION = "enable_hotkey"


def bar_items_for(console):
    """The bar's buttons this console's dialog shows, in the bar's order.

    A bound button whose action the console does not list is left out: the
    console's game has no such action (only the DS and 3DS switch screens).
    """
    actions = set(get_actions_for_console(console))
    return [item for item in BAR_ITEMS if item.action is None or item.action in actions]


def map_all_actions(console, drawn):
    """What Map All walks: the drawn controls, in the Input page's order.

    The hotkeys are set one by one on the bar, and the optional actions
    (turbo, the right stick) are never forced on anyone, as on the Input page.
    """
    drawn = set(drawn)
    return [
        action
        for action in get_actions_for_console(console)
        if action in drawn
        and action not in OPTIONAL_ACTIONS
        and action not in GLOBAL_HOTKEY_ACTIONS
    ]


def gamepad_button_name(token, bindings, label_for):
    """The controller button a pad token is, by what it is bound to.

    A pad's tokens are numbers ("5"); the button the user knows is the one of
    the console's controller bound to the same token on this pad ("R1"), named
    through ``label_for(action)``. None when no control of the pad holds it.
    """
    if not token:
        return None
    for action in GAMEPLAY_ACTIONS_FULL:
        if bindings.get(action) == token:
            return label_for(action)
    return None


def binding_text(action, bindings, keyboard, label_for, t):
    """The text under a bar button: its key or pad combo, hotkey included.

    ``bindings`` is the device's action -> token; ``keyboard`` says which
    vocabulary they are in. ``label_for(action)`` names a control of the
    console, ``t(key, **kwargs)`` translates. A hotkey action reads
    "Hotkey + X" while the device has the hotkey bound, since RetroArch then
    fires it only with that button held; turbo is a control, never a hotkey.
    """
    value = bindings.get(action, "")
    if not value:
        return t("input.binding.empty")
    # A bar action's pad button is named after the control it shares
    # ("R1"); a control's own binding is the raw button ("Button 5"), as
    # naming it after itself would say nothing.
    names = bindings if action in GLOBAL_HOTKEY_ACTIONS or action == "turbo" else {}
    text = token_text(value, names, keyboard, label_for, t)
    if action in GLOBAL_HOTKEY_ACTIONS and action != HOTKEY_ACTION:
        hotkey = bindings.get(HOTKEY_ACTION, "")
        if hotkey:
            return t(
                "quick_controller.hotkey_combo",
                hotkey=token_text(hotkey, bindings, keyboard, label_for, t),
                binding=text,
            )
    return text


def token_text(value, bindings, keyboard, label_for, t):
    """One token as a person reads it: a key, a pad button by name, or raw."""
    if keyboard:
        return value
    name = gamepad_button_name(value, bindings, label_for)
    if name:
        return name
    kind, detail = describe_token(value)
    if kind == "button":
        return t("input.binding.button", index=detail)
    if kind == "axis":
        return t("input.binding.axis", axis=detail)
    if kind == "hat":
        arrows = {"up": "↑", "down": "↓", "left": "←", "right": "→"}
        return t("input.binding.hat", direction=arrows[detail])
    return value


def fixed_text(item, keyboard, t):
    """The text under a button OpenEmux does not bind: its stock key, or a dash."""
    if keyboard and item.fixed:
        return item.fixed
    return t("input.binding.empty")
