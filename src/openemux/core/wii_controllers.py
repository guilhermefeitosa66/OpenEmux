"""The Wii controller dolphin is given, game by game (issue 1513).

The Wii has no one controller: a game reads the Wii Remote alone (upright or
on its side), with a Nunchuk, with a Classic Controller, or a GameCube
controller. The ids below are the port devices dolphin publishes for a Wii
disc (``RETRO_ENVIRONMENT_SET_CONTROLLER_INFO``, libretro/dolphin's
``Source/Core/DolphinLibretro/Input.cpp``) and the labels are the core's own.

**Automatic** is the default, as on Android (issues 1511 and 1519): each game
gets the first controller ``data/wii/controllers.txt`` lists for it, by the
first three letters of its game id, and a game the table does not list (or
whose header cannot be read) gets the Wii Remote and Nunchuk, the scheme most
of the library uses.

A game reads the Wii Remote alone the way it is played. dolphin turns the
D-pad for its sideways device only, so the upright remote in a game played on
its side reads Up as Left (the maintainer's QA on Android): :func:`dpad_turn`
says by how much the launch turns player 1's D-pad back.

Widget-free, one test file: the repo's core-module convention.
"""

import logging
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger(__name__)

NUNCHUK = 769
SIDEWAYS = 513
REMOTE = 1
CLASSIC = 1025
#: A GameCube controller in the Wii's GameCube port, the remote unplugged.
GAMECUBE = 1537

#: The devices offered, with the core's labels, in the order the pickers list
#: them after Automatic.
DEVICES = (
    (NUNCHUK, "WiiMote + Nunchuk"),
    (SIDEWAYS, "WiiMote (sideways)"),
    (REMOTE, "WiiMote (upright)"),
    (CLASSIC, "WiiMote + Classic Controller"),
    (GAMECUBE, "GameCube Controller"),
)
DEVICE_IDS = frozenset(ident for ident, _label in DEVICES)

#: What a game not in the table plays with.
FALLBACK = NUNCHUK

#: dolphin's own name (``retro_get_system_info``): the folder RetroArch looks
#: for its remap file in, which is where the device has to be (``port_remap``).
LIBRARY_NAME = "dolphin-emu"

#: The table's names for the devices.
NAMES = {
    "classic": CLASSIC,
    "gamecube": GAMECUBE,
    "nunchuk": NUNCHUK,
    "sideways": SIDEWAYS,
    "remote": REMOTE,
}

TABLE_PATH = Path(__file__).resolve().parents[1] / "data" / "wii" / "controllers.txt"

_PREFIX = 3


def _is_prefix(word):
    return len(word) == _PREFIX and all(char.isascii() and (char.isupper() or char.isdigit()) for char in word)


def parse(text):
    """``{prefix: (device, ...)}`` from the table's text, Automatic's first.

    ``#`` starts a comment. A line whose prefix is not three capitals or
    digits, or that names a device this module does not know, is left out
    whole, so a mistake never gives a game a controller it does not take.
    """
    table = {}
    for raw in text.splitlines():
        words = raw.split("#", 1)[0].split()
        if len(words) < 2 or not _is_prefix(words[0]):
            continue
        if any(name not in NAMES for name in words[1:]):
            continue
        devices = []
        for name in words[1:]:
            if NAMES[name] not in devices:
                devices.append(NAMES[name])
        table[words[0]] = tuple(devices)
    return table


@lru_cache(maxsize=1)
def table():
    """The shipped table; empty (every game on the fallback) when unreadable."""
    try:
        return parse(TABLE_PATH.read_text(encoding="utf-8"))
    except OSError as exc:
        logger.warning("wii_controllers: cannot read %s: %s", TABLE_PATH, exc)
        return {}


def _entry(game_id, games):
    if not game_id or len(game_id) < _PREFIX:
        return None
    return (table() if games is None else games).get(game_id[:_PREFIX])


def automatic(game_id, games=None):
    """The device Automatic gives the game ``game_id``: the table's first,
    :data:`FALLBACK` for a game it does not list."""
    devices = _entry(game_id, games)
    return devices[0] if devices else FALLBACK


def device(choice, game_id, games=None):
    """The device for a profile's ``choice``: itself when it is one of
    :data:`DEVICE_IDS`, Automatic's (:func:`automatic`) for anything else."""
    try:
        picked = int(choice)
    except (TypeError, ValueError):
        picked = None
    return picked if picked in DEVICE_IDS else automatic(game_id, games)


def held(game_id, games=None):
    """How the game reads the Wii Remote alone: :data:`SIDEWAYS` or
    :data:`REMOTE` when the table says one of them only, else ``None``."""
    devices = _entry(game_id, games) or ()
    sideways = SIDEWAYS in devices
    upright = REMOTE in devices
    if sideways and not upright:
        return SIDEWAYS
    if upright and not sideways:
        return REMOTE
    return None


def dpad_turn(picked, game_id, games=None):
    """Quarter turns, clockwise, player 1's D-pad needs for ``picked`` in the
    game ``game_id``: 1 for the upright remote in a game played on its side
    (Up goes to the remote's Right, the game's Up), 3 for the sideways remote
    in a game played upright, 0 otherwise."""
    way = held(game_id, games)
    if picked == REMOTE and way == SIDEWAYS:
        return 1
    if picked == SIDEWAYS and way == REMOTE:
        return 3
    return 0


#: The D-pad's directions clockwise, as RetroArch names player keys.
_CLOCKWISE = ("up", "right", "down", "left")
#: The suffixes one direction is bound under: keyboard, pad button, pad axis,
#: mouse button.
_BIND_SUFFIXES = ("", "_btn", "_axis", "_mbtn")


def turned_dpad(overrides, quarters, player=1):
    """The D-pad keys of ``overrides`` turned ``quarters`` clockwise.

    The control pressed for a direction is bound to the direction that many
    quarters on: with 1, what the player presses as Up reaches the core as
    Right. A kind of bind (keyboard, pad button...) ``overrides`` has none of
    is left out; one it has is rewritten in all four directions, a direction
    it leaves unbound turning into an unbound one (``"nul"``), so no control
    is left on two directions. Nothing is returned for 0.
    """
    turned = {}
    if quarters % 4 == 0:
        return turned
    for suffix in _BIND_SUFFIXES:
        keys = [f"input_player{player}_{direction}{suffix}" for direction in _CLOCKWISE]
        if not any(key in overrides for key in keys):
            continue
        for index, source in enumerate(keys):
            target = keys[(index + quarters) % 4]
            turned[target] = overrides.get(source, '"nul"')
    return turned
