"""What the user changed inside RetroArch, kept per game (issue 1567).

RetroArch's settings reach a game in three layers: RetroArch's own defaults
and the user's ``retroarch.cfg``, then what OpenEmux writes for the launch
(the ``--appendconfig`` file and the core-options file), then this one: the
values the user changed in RetroArch's own menu while playing that game. The
last layer wins, so a change made in RetroArch survives the next launch
instead of being written over by OpenEmux.

How a change is seen: the launch hands RetroArch a copy of the user's
``retroarch.cfg`` (``-c``) with ``config_save_on_exit`` on, so RetroArch
writes its whole configuration into the copy when the game ends, and never
into the user's real file. What the copy says then, against what the launch
expected it to say, is what the user changed. Core options go through the
file OpenEmux already points ``core_options_path`` at (issue 1434).

OpenEmux keeps what makes it work (:func:`is_owned_key`): input, shaders, the
in-game bar, paths, drivers, the command channel, volume, netplay and the
rest. A change to one of those is not kept, as before.
"""

import json
import logging
from pathlib import Path

from openemux.core.atomic_write import atomic_write_text
from openemux.core.core_options import read_options_file
from openemux.core.state_recovery import quarantine_state_file

logger = logging.getLogger(__name__)

#: The two kinds of values a game's layer holds.
CONFIG = "config"
CORE_OPTIONS = "core_options"

#: Keys OpenEmux owns outright: whatever RetroArch says of them at exit is
#: not the user's choice for this game.
OWNED_KEYS = frozenset({
    "audio_volume",
    "audio_mute_enable",
    "audio_mixer_volume",
    "audio_mixer_mute_enable",
    "config_save_on_exit",
    "core_options_path",
    "global_core_options",
    "game_specific_options",
    "auto_overrides_enable",
    "auto_remaps_enable",
    "auto_shaders_enable",
    "state_slot",
    "replay_slot",
    "stdin_cmd_enable",
    "quit_press_twice",
    "load_dummy_on_core_shutdown",
    "pause_nonactive",
    "ui_companion_enable",
    "ui_companion_start_on_boot",
    "video_fullscreen",
    "video_windowed_fullscreen",
    "video_monitor_index",
    # What RetroArch updates by itself, with nobody touching its menu.
    "video_refresh_rate",
    "gamemode_enable",
    "frontend_log_level",
})

#: Key prefixes OpenEmux owns: input, shaders, overlays (the in-game bar),
#: window geometry, the command channel, netplay, achievements, logging.
OWNED_PREFIXES = (
    "input_",
    "video_shader",
    "video_window",
    "video_viewport",
    "custom_viewport_",
    "window_position",
    "overlay",
    "network_",
    "netplay_",
    "cheevos_",
    "log_",
    "libretro_",
    "savestate_",
    "savefile_",
    "screenshot",
    "notification_",
    "content_",
    "video_fullscreen",
    "bundle_assets_",
    "core_updater_",
)

#: Key suffixes OpenEmux owns: every path, folder and driver.
OWNED_SUFFIXES = ("_directory", "_path", "_dir", "_driver")


def is_owned_key(key):
    """Whether ``key`` stays OpenEmux's whatever the user does in RetroArch."""
    return (
        key in OWNED_KEYS
        or key.startswith(OWNED_PREFIXES)
        or key.endswith(OWNED_SUFFIXES)
    )


def unquote(value):
    """``'"true"'`` -> ``'true'``: the launcher's values against a parsed file's."""
    value = str(value).strip()
    if len(value) >= 2 and value[0] == value[-1] == '"':
        return value[1:-1]
    return value


def same_value(a, b):
    """Whether two values say the same: ``"1.0"`` and RetroArch's ``"1.000000"`` do."""
    if a == b:
        return True
    try:
        return float(a) == float(b)
    except (TypeError, ValueError):
        return False


def config_changes(expected, ended, owned=()):
    """The keys whose value at exit differs from what the launch expected.

    A key the launch did not expect at all is left out: without knowing its
    value before, a default cannot be told from a change, and a badge saying
    the game was changed when it was not is worse than one change missed.
    """
    owned = frozenset(owned)
    return {
        key: value
        for key, value in ended.items()
        if key in expected
        and not same_value(expected[key], value)
        and key not in owned
        and not is_owned_key(key)
    }


class UserLayerStore:
    """Every game's layer, in ``~/.openemux/retroarch_user.config``.

    Keyed by the game's path: ``{"console": ..., "config": {...},
    "core_options": {...}}``.
    """

    def __init__(self, config_file):
        self.config_file = Path(config_file).expanduser()

    def load(self):
        if not self.config_file.exists():
            return {}
        try:
            data = json.loads(self.config_file.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError(f"not an object: {type(data).__name__}")
            return data
        except (OSError, ValueError) as exc:
            # The next merge would write "{}" over every game's changes.
            quarantine_state_file(self.config_file, exc)
            return {}

    def save(self, data):
        atomic_write_text(self.config_file, json.dumps(data, indent=2, sort_keys=True))

    def get(self, rom_path, kind):
        """The game's values of one kind (``CONFIG`` or ``CORE_OPTIONS``)."""
        entry = self.load().get(str(rom_path))
        values = entry.get(kind) if isinstance(entry, dict) else None
        if not isinstance(values, dict):
            return {}
        return {str(key): str(value) for key, value in values.items()}

    def has_changes(self, rom_path):
        """Whether the game has anything the user changed in RetroArch."""
        if not rom_path:
            return False
        return bool(self.get(rom_path, CONFIG) or self.get(rom_path, CORE_OPTIONS))

    def merge(self, rom_path, console, kind, changed, reverted=()):
        """Keep ``changed`` and drop ``reverted`` for the game; returns whether it moved.

        ``reverted`` are keys the user put back to OpenEmux's value: nothing
        of theirs is left to keep.
        """
        changed = {str(key): str(value) for key, value in (changed or {}).items()}
        reverted = set(reverted)
        if not changed and not reverted:
            return False
        data = self.load()
        entry = data.get(str(rom_path))
        entry = dict(entry) if isinstance(entry, dict) else {}
        values = entry.get(kind)
        values = dict(values) if isinstance(values, dict) else {}
        before = dict(values)
        for key in reverted:
            values.pop(key, None)
        values.update(changed)
        if values == before:
            return False
        if values:
            entry[kind] = values
        else:
            entry.pop(kind, None)
        entry["console"] = str(console)
        if entry.get(CONFIG) or entry.get(CORE_OPTIONS):
            data[str(rom_path)] = entry
        else:
            data.pop(str(rom_path), None)
        self.save(data)
        logger.info(
            "retroarch changes kept: rom=%s kind=%s keys=%s dropped=%s",
            rom_path, kind, ",".join(sorted(changed)) or "-", ",".join(sorted(reverted)) or "-",
        )
        return True

    def drop_core_options(self, keys, console=None, rom_path=None):
        """A choice made in OpenEmux beats the user's earlier RetroArch change.

        ``keys`` leave the layer of the game ``rom_path``, or of every game
        of ``console`` when the choice was the console's.
        """
        keys = set(keys)
        data = self.load()
        moved = False
        for path, entry in list(data.items()):
            if not isinstance(entry, dict):
                continue
            if rom_path is not None and path != str(rom_path):
                continue
            if rom_path is None and entry.get("console") != str(console):
                continue
            values = entry.get(CORE_OPTIONS)
            if not isinstance(values, dict) or not keys & set(values):
                continue
            values = {key: value for key, value in values.items() if key not in keys}
            entry = dict(entry)
            if values:
                entry[CORE_OPTIONS] = values
            else:
                entry.pop(CORE_OPTIONS, None)
            if entry.get(CONFIG) or entry.get(CORE_OPTIONS):
                data[path] = entry
            else:
                data.pop(path)
            moved = True
        if moved:
            self.save(data)
        return moved

    def discard(self, rom_path):
        """Throw the game's layer away; returns whether there was one."""
        data = self.load()
        if data.pop(str(rom_path), None) is None:
            return False
        self.save(data)
        logger.info("retroarch changes discarded: rom=%s", rom_path)
        return True

    # -- following the game (game_data.PathStore) ---------------------------
    def rom_override_paths(self):
        """Every game with a layer."""
        return list(self.load())

    def repath_rom(self, old_path, new_path):
        """Follow a renamed or moved game."""
        data = self.load()
        entry = data.pop(str(old_path), None)
        if entry is None:
            return
        data[str(new_path)] = entry
        self.save(data)

    def forget_rom(self, rom_path):
        """Drop a deleted game's layer."""
        self.discard(rom_path)


def split_changes(changed, baseline):
    """``(changed, reverted)``: a value back at OpenEmux's own leaves the layer."""
    kept = {key: value for key, value in changed.items() if not same_value(baseline.get(key), value)}
    return kept, [key for key in changed if key not in kept]


class ConfigCapture:
    """One launch's copy of ``retroarch.cfg``, read back when the game ends.

    ``expected`` is what the copy should say at exit if nothing changed (the
    user's file with the launch's own values over it), ``baseline`` the same
    without the game's layer: a key the user put back to it leaves the layer.
    ``owned`` are the keys the launch wrote and keeps.
    """

    def __init__(self, path, expected, baseline, owned, rom_path, console):
        self.path = str(path)
        self.expected = dict(expected)
        self.baseline = dict(baseline)
        self.owned = frozenset(owned)
        self.rom_path = rom_path
        self.console = console

    def changes(self):
        """What RetroArch saved that differs from what the launch expected."""
        try:
            ended = read_options_file(self.path)
        except ValueError as exc:  # not UTF-8
            logger.warning("retroarch changes: cannot read %s: %s", self.path, exc)
            return {}
        return config_changes(self.expected, ended, self.owned)

    def collect(self, store):
        """Keep the game's changes in ``store``; returns whether the layer moved.

        The copy goes once read: it may hold the user's account tokens.
        """
        changes = self.changes()
        try:
            Path(self.path).unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("retroarch changes: cannot remove %s: %s", self.path, exc)
        if store is None:
            return False
        changed, reverted = split_changes(changes, self.baseline)
        try:
            return store.merge(self.rom_path, self.console, CONFIG, changed, reverted)
        except (OSError, ValueError) as exc:
            logger.warning("retroarch changes: cannot keep them for %s: %s", self.rom_path, exc)
            return False
