"""Short rotating hints shown in the main window's status bar.

The tip texts live in the i18n catalogs; this module owns the canonical list of
tips and the (GTK-free) helpers that render and rotate them, so the rotation
logic can be unit tested without a display.

A tip may carry an action (the place it names, which the bar's "Show me" link
opens) and a condition (a name the window answers when the tip comes up, so
the bar never suggests what is impossible or already done). Both are plain
data here; the window owns what they mean (issue 1299).

Key names are derived from ``DEFAULT_KEYBOARD_BINDINGS`` instead of being
hardcoded in the translations: if a default binding ever changes, the tip
follows it automatically.
"""

import random
from dataclasses import dataclass

from openemux.core.input_actions import DEFAULT_KEYBOARD_BINDINGS

#: Icon shown before every tip: OpenEmux's own bulb, bundled with the
#: symbolic icons (Adwaita ships none).
TIP_ICON = "openemux-tip-symbolic"

#: What a tip's action opens. ``("settings", place)`` is a named place of
#: Settings (``preferences.PLACES``); ``("details", tab)`` is a tab of the
#: focused game's details; ``("game_menu",)`` is the focused game's context
#: menu. The first game of the page stands in when none has the focus.
ACTION_SETTINGS = "settings"
ACTION_DETAILS = "details"
ACTION_GAME_MENU = "game_menu"

#: The conditions a tip can carry; the window answers each by name.
HAS_GAMES = "has_games"
COVERS_MISSING = "covers_missing"
NO_ACHIEVEMENTS_KEY = "no_achievements_key"
STEAM_AVAILABLE = "steam_available"
CARTRIDGE_VIEW = "cartridge_view"
CONDITIONS = (HAS_GAMES, COVERS_MISSING, NO_ACHIEVEMENTS_KEY, STEAM_AVAILABLE, CARTRIDGE_VIEW)


@dataclass(frozen=True)
class Tip:
    """One tip: its catalog key, what "Show me" opens, and when it applies."""

    key: str
    action: tuple = None
    condition: str = None
    #: For a tip worded around the hotkey modifier ("Hold {hotkey} and
    #: press ..."): the key of its wording with no modifier bound, the default.
    direct: str = None


_GAME_MENU = (ACTION_GAME_MENU,)

# Single source of truth: adding a tip is one entry here plus one string per
# locale catalog.
TIPS = (
    Tip("tips.save_state", direct="tips.save_state.direct"),
    Tip("tips.load_state", direct="tips.load_state.direct"),
    Tip("tips.fast_forward", direct="tips.fast_forward.direct"),
    Tip("tips.fullscreen", direct="tips.fullscreen.direct"),
    Tip("tips.menu_toggle", direct="tips.menu_toggle.direct"),
    Tip("tips.drag_drop"),
    Tip("tips.sync_covers", condition=COVERS_MISSING),
    Tip("tips.shaders", action=(ACTION_SETTINGS, "shaders")),
    Tip("tips.search", condition=HAS_GAMES),
    Tip("tips.big_picture"),
    Tip("tips.netplay", action=_GAME_MENU, condition=HAS_GAMES),
    Tip("tips.starting_points", action=(ACTION_DETAILS, "summary"), condition=HAS_GAMES),
    Tip("tips.play_status", action=(ACTION_DETAILS, "personal"), condition=HAS_GAMES),
    Tip("tips.cheats", action=(ACTION_DETAILS, "summary"), condition=HAS_GAMES),
    Tip("tips.steam", action=_GAME_MENU, condition=STEAM_AVAILABLE),
    Tip("tips.cartridge_color", action=_GAME_MENU, condition=CARTRIDGE_VIEW),
    Tip("tips.wallpaper", action=(ACTION_SETTINGS, "wallpaper")),
    Tip("tips.achievements_key", action=(ACTION_SETTINGS, "achievements"), condition=NO_ACHIEVEMENTS_KEY),
    Tip("tips.agents", action=(ACTION_SETTINGS, "agents")),
)

TIP_KEYS = [tip.key for tip in TIPS]
TIPS_BY_KEY = {tip.key: tip for tip in TIPS}

# Bindings are stored as RetroArch tokens ("rshift", "num1", "f2"); these
# render them the way a user reads them off the keyboard. The spellings this
# app used before issue #144 are kept so an unmigrated profile still reads
# sensibly in the hint bar.
_KEY_LABEL_OVERRIDES = {
    "enter": "Enter",
    "space": "Space",
    "escape": "Esc",
    "shift": "Shift",
    "rshift": "Right Shift",
    "ctrl": "Ctrl",
    "rctrl": "Right Ctrl",
    "alt": "Alt",
    "ralt": "Right Alt",
    "pageup": "Page Up",
    "pagedown": "Page Down",
    "equals": "=",
    "minus": "-",
    "del": "Delete",
    "backquote": "`",
    "leftbracket": "[",
    "rightbracket": "]",
    "quote": "'",
    "kp_plus": "Keypad +",
    "kp_minus": "Keypad -",
    "capslock": "Caps Lock",
    "numlock": "Num Lock",
    # Pre-#144 spellings.
    "right shift": "Right Shift",
    "left shift": "Left Shift",
    "right ctrl": "Right Ctrl",
    "left ctrl": "Left Ctrl",
}


def format_key_label(binding):
    """Render a RetroArch binding token as a human-readable key name."""
    value = (binding or "").strip().lower()
    if not value:
        return ""
    if value in _KEY_LABEL_OVERRIDES:
        return _KEY_LABEL_OVERRIDES[value]
    # RetroArch files the top-row digits as num0-num9 and the keypad ones as
    # keypad0-keypad9; neither reads as a key name on its own.
    if value.startswith("num") and value[3:].isdigit():
        return value[3:]
    if value.startswith("keypad") and value[6:].isdigit():
        return f"Keypad {value[6:]}"
    if len(value) > 1 and value[0] == "f" and value[1:].isdigit():
        return value.upper()
    if len(value) == 1:
        return value.upper()
    return " ".join(part.capitalize() for part in value.split())


def tip_key_labels(bindings=None):
    """Placeholder values used to format every tip string."""
    bindings = bindings or DEFAULT_KEYBOARD_BINDINGS
    return {
        "hotkey": format_key_label(bindings.get("enable_hotkey")),
        "save_key": format_key_label(bindings.get("save_state")),
        "load_key": format_key_label(bindings.get("load_state")),
        "fast_forward_key": format_key_label(bindings.get("fast_forward_toggle")),
        "menu_key": format_key_label(bindings.get("menu_toggle")),
        "fullscreen_key": format_key_label(bindings.get("fullscreen_toggle")),
    }


class TipDeck:
    """A shuffled walk through the tips: none repeats until all have shown.

    Each round is the whole list in a fresh order. ``next_tip`` skips the
    tips whose condition does not hold right now, asking ``applies`` only
    about the tip it is about to show; a skipped tip is out of this round.
    A new round never starts with the tip that ended the last one.
    """

    def __init__(self, tips=TIPS, rng=None):
        self._tips = list(tips)
        self._rng = rng or random
        self._round = []
        self.current = None

    def _deal(self):
        order = list(self._tips)
        self._rng.shuffle(order)
        if len(order) > 1 and order[-1] == self.current:
            # Popped from the end: keep the tip on screen out of first place.
            order[0], order[-1] = order[-1], order[0]
        self._round = order

    def next_tip(self, applies=None):
        """The next tip that applies, or None when none does."""
        dealt = False
        # The tip on screen, met first in a new round: shown again only when
        # no other tip of that round applies. The swap in ``_deal`` is not
        # enough, since the tip dealt last may be skipped for its condition.
        held = None
        while True:
            if not self._round:
                if held is not None:
                    return held
                if dealt or not self._tips:
                    return None
                self._deal()
                dealt = True
            tip = self._round.pop()
            if tip.condition is None or applies is None or applies(tip.condition):
                if dealt and held is None and tip == self.current:
                    held = tip
                    continue
                self.current = tip
                return tip


def render_tip(translate, tip_key, bindings=None):
    """Render ``tip_key`` using ``translate(key, **kwargs)`` (usually ``tr``)."""
    if not tip_key:
        return ""
    labels = tip_key_labels(bindings)
    tip = TIPS_BY_KEY.get(tip_key)
    if tip is not None and tip.direct and not labels["hotkey"]:
        # No modifier to hold: "Hold  and press F2" read as broken.
        tip_key = tip.direct
    return translate(tip_key, **labels)
