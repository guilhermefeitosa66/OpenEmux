"""Per-console core options for the cores that can look better (issue #296).

Core options are *not* config keys: RetroArch keeps them in their own file and
``--appendconfig`` cannot carry them. What it can carry is
``core_options_path``, which points RetroArch at one options file for the
launch -- so a launch writes its own file and names it.

The catalog below is deliberately small and deliberately verified. Every key,
every value and every default was read back from the cores themselves: each
core was run once so RetroArch wrote its ``.opt`` file, and the value lists
were confirmed against the strings the core ships. An option written with a
vocabulary the core does not know is silently ignored, which is the one
failure mode this feature must not have -- so an unknown value is refused
here rather than written.

Widget-free, one test file: the repo's core-module convention.
"""

import json
import logging
import os
from pathlib import Path

from openemux.core import dreamcast_vmu
from openemux.core.atomic_write import atomic_write_text
from openemux.core.state_recovery import quarantine_state_file
from openemux.core.systems import resolve_system_id

logger = logging.getLogger(__name__)


class CoreOption:
    """An option the user can pick, with the values its core actually accepts.

    ``consoles`` limits the option to some of the consoles its core serves,
    for a core that runs more than one: Gambatte runs Game Boy and Game Boy
    Color, and colorizing only means something for the first. ``None`` is
    every console the core serves.

    ``value_label_keys`` maps a value to the i18n key of what the picker shows
    for it, for values that need translating ("disabled" -> "Off"). A value
    with no key falls back to ``VALUE_LABELS``, then to itself.

    ``writes`` maps a value to the core's own options it stands for, for a
    choice the core splits over several keys (Azahar's "one screen" and
    "which one"). Such a value is a name of ours: ``expand`` replaces it
    before anything reaches the core. A value not there is the core's own.
    """

    def __init__(self, key, label_key, values, default, consoles=None, value_label_keys=None, writes=None):
        self.key = key
        self.label_key = label_key
        self.values = list(values)
        self.default = default
        self.consoles = None if consoles is None else frozenset(consoles)
        self.value_label_keys = dict(value_label_keys or {})
        self.writes = {value: dict(options) for value, options in (writes or {}).items()}

    def is_valid(self, value):
        return value in self.values

    def applies_to(self, console):
        return self.consoles is None or resolve_system_id(console) in self.consoles


#: Keyed on the core's filename stem, the way ``cores.config`` keys its
#: per-console choices. Only cores whose options were verified are here: a
#: core absent from this table simply has no Advanced group.
CORE_OPTIONS = {
    "mednafen_psx_hw": [
        CoreOption(
            "beetle_psx_hw_internal_resolution",
            "core_options.internal_resolution",
            ["1x(native)", "2x", "4x", "8x", "16x"],
            "1x(native)",
        ),
        CoreOption(
            "beetle_psx_hw_renderer",
            "core_options.renderer",
            ["hardware", "hardware_gl", "hardware_vk"],
            "hardware",
        ),
        CoreOption(
            "beetle_psx_hw_filter",
            "core_options.texture_filter",
            ["nearest", "bilinear", "3-point", "SABR", "xBR", "JINC2"],
            "nearest",
        ),
    ],
    "ppsspp": [
        CoreOption(
            "ppsspp_internal_resolution",
            "core_options.internal_resolution",
            [
                "480x272",
                "960x544",
                "1440x816",
                "1920x1088",
                "2400x1360",
                "2880x1632",
                "3360x1904",
                "3840x2176",
                "4320x2448",
                "4800x2720",
            ],
            "480x272",
        ),
        CoreOption(
            "ppsspp_texture_filtering",
            "core_options.texture_filter",
            ["Auto", "Auto max quality"],
            "Auto",
        ),
    ],
    "gambatte": [
        # Original Game Boy games only: under GBC the core already shows the
        # game's own colors, so the option would do nothing there. Key, values
        # and default read from the option table in the buildbot's
        # gambatte_libretro.so, which also lists "internal" and "custom";
        # both need a second setting (a palette list, a palette file) this
        # catalog does not have.
        CoreOption(
            "gambatte_gb_colorization",
            "core_options.gb_colors",
            ["disabled", "auto", "GBC", "SGB"],
            "disabled",
            consoles=("GB",),
            value_label_keys={
                "disabled": "core_options.gb_colors.off",
                "auto": "core_options.gb_colors.auto",
                "GBC": "core_options.gb_colors.gbc",
                "SGB": "core_options.gb_colors.sgb",
            },
        ),
    ],
    "flycast": [
        # On by default and faster, but RetroAchievements' docs advise turning
        # it off for reliable save states; the choice is the player's. Flycast
        # still names its options "reicast_*" (CORE_OPTION_NAME in
        # libretro_core_option_defines.h), whatever the libretro docs say: the
        # key, values and default were read from the buildbot's
        # flycast_libretro.so.
        CoreOption(
            "reicast_threaded_rendering",
            "core_options.threaded_rendering",
            ["enabled", "disabled"],
            "enabled",
            value_label_keys={
                "enabled": "core_options.threaded_rendering.on",
                "disabled": "core_options.threaded_rendering.off",
            },
        ),
    ],
    # Nintendo DS: how the two screens are laid out (issue 1306), with the
    # four layouts the Android app offers and their names. Keys, values and
    # defaults read from the buildbot's desmume_libretro.so and
    # melonds_libretro.so and from each core's libretro_core_options.h; the
    # cores also offer the reversed and hybrid layouts, left out.
    "desmume": [
        CoreOption(
            "desmume_screens_layout",
            "core_options.ds_layout",
            ["top/bottom", "left/right", "top only", "bottom only"],
            "top/bottom",
            value_label_keys={
                "top/bottom": "core_options.ds_layout.top_bottom",
                "left/right": "core_options.ds_layout.side_by_side",
                "top only": "core_options.ds_layout.top_only",
                "bottom only": "core_options.ds_layout.bottom_only",
            },
        ),
    ],
    "melonds": [
        CoreOption(
            "melonds_screen_layout",
            "core_options.ds_layout",
            ["Top/Bottom", "Left/Right", "Top Only", "Bottom Only"],
            "Top/Bottom",
            value_label_keys={
                "Top/Bottom": "core_options.ds_layout.top_bottom",
                "Left/Right": "core_options.ds_layout.side_by_side",
                "Top Only": "core_options.ds_layout.top_only",
                "Bottom Only": "core_options.ds_layout.bottom_only",
            },
        ),
    ],
    # Nintendo 3DS (issue 1392): the DS's four choices. Azahar has one option
    # for the layout and another for which screen a single one shows, so the
    # two "only" choices write both. Keys, values and defaults read from the
    # buildbot's azahar_libretro.so; its "large_screen" is left out.
    "azahar": [
        CoreOption(
            "citra_layout_option",
            "core_options.ds_layout",
            ["default", "side_by_side", "top_only", "bottom_only"],
            "default",
            value_label_keys={
                "default": "core_options.ds_layout.top_bottom",
                "side_by_side": "core_options.ds_layout.side_by_side",
                "top_only": "core_options.ds_layout.top_only",
                "bottom_only": "core_options.ds_layout.bottom_only",
            },
            writes={
                "top_only": {"citra_layout_option": "single_screen", "citra_swap_screen": "Top"},
                "bottom_only": {"citra_layout_option": "single_screen", "citra_swap_screen": "Bottom"},
            },
        ),
    ],
    # The Wii Remote's pointer (issue 1513): the right stick, absolute (the
    # core's default), or the mouse. dolphin takes one or the other, never
    # both. Key and values read from the buildbot's dolphin_libretro.so
    # ("Right Stick controls pointer (absolute)", "Mouse controls pointer");
    # its relative stick mode is left out. The GameCube has no pointer.
    "dolphin": [
        CoreOption(
            "dolphin_ir_mode",
            "core_options.wii_pointer",
            ["1", "2"],
            "1",
            consoles=("WII",),
            value_label_keys={
                "1": "core_options.wii_pointer.stick",
                "2": "core_options.wii_pointer.mouse",
            },
        ),
    ],
}


#: Options OpenEmux sets on every launch unless the user picked another value
#: inside RetroArch, as ``{key: (value, core's own default)}`` per core stem,
#: then console. RetroArch writes every option a core declares into its
#: ``.opt``, the defaults included, so a value equal to the core's default
#: says nothing about the user's wish and is replaced; any other value was a
#: choice and is kept.
#:
#: The DS cores' touchscreen (issue 1306): both default to a *relative*
#: mouse, which moves the core's own crosshair by mouse motion and only works
#: once the mouse is grabbed; their touch mode puts a touch under the pointer.
#: DeSmuME has only the two modes; melonDS also has a stick-driven cursor,
#: kept for whoever chose it. Azahar's mouse touch is on by default and reads
#: the pointer's position (issue 1392); written anyway, so a launch always
#: says it, unless the user turned it off.
POINTER_DEFAULTS = {
    "desmume": {"NDS": {"desmume_pointer_type": ("touch", "mouse")}},
    "melonds": {"NDS": {"melonds_touch_mode": ("Touch", "Mouse")}},
    "azahar": {"N3DS": {"citra_enable_mouse_touchscreen": ("enabled", "enabled")}},
}


#: The folder RetroArch keeps a core's own ``.opt`` in, for cores that share
#: their option keys with a sibling core: DeSmuME 2015 declares DeSmuME's
#: ``desmume_screens_layout``, and melonDS DS names its options ``melonds_*``
#: too; Azahar keeps Citra's ``citra_*``, which every fork of it declares.
#: The DS pair sort before the core they shadow (``"DeSmuME 2015/"`` <
#: ``"DeSmuME/"``), so recognising the file by its keys alone would take the
#: sibling's settings for the launched core's. Values are the cores' display
#: names, which RetroArch uses for the folder.
OPTIONS_FOLDERS = {
    "desmume": "DeSmuME",
    "melonds": "melonDS",
    "azahar": "Azahar",
    # Every Wii and GameCube launch writes an options file (issue 1513), so
    # dolphin's own must always be found: its one option here, the pointer,
    # is not in a file an older dolphin wrote. "dolphin-emu" is the core's
    # library name.
    "dolphin": "dolphin-emu",
}


def options_folder(core_filename):
    """The folder of this core's own ``.opt``, or ``None`` to go by its keys."""
    return OPTIONS_FOLDERS.get(core_stem(core_filename))


def launch_defaults(core_filename, console, inherited):
    """The ``POINTER_DEFAULTS`` this launch writes, given the user's ``.opt``."""
    by_console = POINTER_DEFAULTS.get(core_stem(core_filename), {})
    defaults = by_console.get(resolve_system_id(console), {})
    return {
        key: value
        for key, (value, core_default) in defaults.items()
        if inherited.get(key, core_default) == core_default
    }


def has_launch_defaults(core_filename, console):
    """Whether this core has ``POINTER_DEFAULTS`` for this console."""
    by_console = POINTER_DEFAULTS.get(core_stem(core_filename), {})
    return bool(by_console.get(resolve_system_id(console)))


#: Options OpenEmux sets on every launch of a console, whatever the user
#: chose: they are how a feature works, not a preference. Per core stem, then
#: console. Flycast gives each Dreamcast game a memory card of its own in
#: slot A1 (issue 1213, ``core/dreamcast_vmu.py``); the value was read from
#: Flycast's ``libretro_core_options.h``. Azahar draws with OpenGL (issue
#: 1392): its "Auto" follows RetroArch's driver, and a Vulkan pick would switch
#: away from the ``glcore`` the launch starts on (``hw_driver``), where the
#: in-game bar's shader would not load.
FIXED_OPTIONS = {
    "flycast": {
        "DC": {dreamcast_vmu.PER_GAME_OPTION: dreamcast_vmu.PER_GAME_VALUE},
    },
    "azahar": {
        "N3DS": {"citra_graphics_api": "OpenGL"},
    },
    # The same for pcsx2 (issue 1415): its "Auto" renderer follows RetroArch's
    # preferred context, and Vulkan or paraLLEl-GS would leave glcore.
    "pcsx2": {
        "PS2": {"pcsx2_renderer": "OpenGL"},
    },
    # Dolphin runs on one thread (issue 1513). In its dual-core mode the
    # frontend's thread is the GPU thread, and the core's
    # ``retro_serialize_size`` waits for a job on the CPU thread without
    # declaring itself as that thread, as ``retro_serialize`` does: the CPU
    # thread then waits for the GPU, which is the waiting thread, and saving
    # a state (or the auto-save when a game closes) froze RetroArch for good.
    # On one thread the frontend's thread is the CPU thread and the state is
    # written in place. Fixed, not a default: a freeze on closing costs the
    # player the progress since the last save.
    "dolphin": {
        "GC": {"dolphin_main_cpu_thread": "disabled"},
        "WII": {"dolphin_main_cpu_thread": "disabled"},
    },
}


def fixed_options(core_filename, console):
    """The options every launch of ``console`` on this core carries, or ``{}``."""
    by_console = FIXED_OPTIONS.get(core_stem(core_filename), {})
    return dict(by_console.get(resolve_system_id(console), {}))


#: Values whose stored spelling is not what a person should be shown. Only
#: where the two genuinely differ: a resolution reads fine as "960x544" and a
#: filter as "bilinear", but "hardware_vk" names an API, not a setting.
VALUE_LABELS = {
    "hardware": "Hardware",
    "hardware_gl": "OpenGL",
    "hardware_vk": "Vulkan",
}


def value_label(value, option=None, translate=None):
    """What the picker shows for a stored value.

    ``translate`` turns an i18n key into the user's language (the UI's
    ``self.t``); it is needed only for an option with ``value_label_keys``.
    """
    key = option.value_label_keys.get(value) if option is not None else None
    if key and translate is not None:
        return translate(key)
    return VALUE_LABELS.get(value, value)


def core_stem(core_filename):
    """``mednafen_psx_hw_libretro.so`` -> ``mednafen_psx_hw``."""
    if not core_filename:
        return ""
    name = Path(str(core_filename)).name
    for suffix in ("_libretro.so", "_libretro.dll", "_libretro.dylib", ".so", ".dylib"):
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def _all_options(core_filename):
    return list(CORE_OPTIONS.get(core_stem(core_filename), []))


def options_for_core(core_filename, console):
    """The options this core exposes for this console, or ``[]`` when none."""
    return [option for option in _all_options(core_filename) if option.applies_to(console)]


def option_prefix(core_filename):
    """The prefix a core's own option keys share, or ``""``.

    Not the same thing as the file name: Beetle PSX HW ships as
    ``mednafen_psx_hw_libretro.so`` and names its options ``beetle_psx_hw_*``.
    The launcher recognises the core's existing options file by this prefix,
    so it has to come from the options themselves. A core with one option
    here gets that whole key, which still finds its file: RetroArch writes
    every option the core declares into it.
    """
    options = _all_options(core_filename)
    if not options:
        return ""
    return os.path.commonprefix([option.key for option in options])


def option_for_key(core_filename, key, console):
    for option in options_for_core(core_filename, console):
        if option.key == key:
            return option
    return None


def sanitize(core_filename, chosen, console):
    """Drop anything this core would not understand, or not for this console.

    A value the core does not know is silently ignored by RetroArch, which
    looks exactly like the setting doing nothing -- so it never gets written.
    The default is dropped too: it is what the core does anyway, and leaving
    it out keeps the file to what the user actually changed.
    """
    clean = {}
    for key, value in (chosen or {}).items():
        option = option_for_key(core_filename, key, console)
        if option is None:
            logger.info("core_options: %s has no option %s for %s", core_filename, key, console)
            continue
        if not option.is_valid(value):
            logger.warning("core_options: %r is not a value %s accepts", value, key)
            continue
        if value == option.default:
            continue
        clean[key] = value
    return clean


def expand(core_filename, chosen, console):
    """``chosen`` in the core's own keys and values (``CoreOption.writes``)."""
    expanded = {}
    for key, value in chosen.items():
        option = option_for_key(core_filename, key, console)
        writes = option.writes.get(value) if option is not None else None
        expanded.update(writes or {key: value})
    return expanded


def render_options_file(chosen, inherited=None):
    """The text RetroArch reads: ``key = "value"``, one per line.

    ``inherited`` is whatever the user already configured for this core inside
    RetroArch itself; ours are applied on top rather than replacing it, so
    pointing RetroArch at our file for one launch does not quietly discard
    everything else they set.
    """
    merged = dict(inherited or {})
    merged.update(chosen or {})
    lines = [f'{key} = "{value}"' for key, value in sorted(merged.items())]
    return "\n".join(lines) + ("\n" if lines else "")


def read_options_file(path):
    """Parse a RetroArch options file into a dict. Missing file -> ``{}``."""
    path = Path(path)
    if not path.is_file():
        return {}
    values = {}
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if not sep:
                continue
            values[key.strip()] = value.strip().strip('"')
    except OSError as exc:
        logger.warning("core_options: cannot read %s: %s", path, exc)
        return {}
    return values


def update_options_file(path, values):
    """Set ``values`` in the options file at ``path``, leaving every other line.

    A key already in the file is changed where it stands; a new one goes at
    the end. A file that does not exist yet is created, folder and all.
    Errors propagate: the caller says what could not be kept.
    """
    path = Path(path)
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    seen = set()
    kept = []
    for line in lines:
        key, sep, _value = line.partition("=")
        key = key.strip()
        if sep and key in values:
            seen.add(key)
            kept.append(f'{key} = "{values[key]}"')
        else:
            kept.append(line)
    kept.extend(f'{key} = "{value}"' for key, value in sorted(values.items()) if key not in seen)
    atomic_write_text(path, "\n".join(kept) + "\n")


class LaunchOptionsFile:
    """The options file one launch pointed RetroArch at (issue 1434).

    With ``global_core_options`` on, RetroArch saves the options to the file
    ``core_options_path`` names -- ours -- when the game unloads and when the
    Quick Menu saves them, never to the core's own ``.opt``. What the user
    changed there during the game is carried to ``opt_path`` when it ends.

    ``written`` is what the launch wrote, ``owned`` the keys OpenEmux set
    itself (``fixed_options``, a launch's ``extra``, the user's choices in
    OpenEmux): those stay OpenEmux's, the next launch writes them again.
    ``opt_path`` is the core's own ``.opt``, or ``None`` when it has none and
    its folder is not known.
    """

    def __init__(self, path, written, owned, opt_path):
        self.path = path
        self.written = dict(written)
        self.owned = frozenset(owned)
        self.opt_path = opt_path

    def changes(self):
        """What the file says now that differs from what the launch wrote."""
        ended = read_options_file(self.path)
        return {
            key: value
            for key, value in ended.items()
            if key not in self.owned and self.written.get(key) != value
        }

    def write_back(self):
        """Keep the in-game changes in the core's ``.opt``; returns them."""
        try:
            changes = self.changes()
        except ValueError as exc:  # the file RetroArch saved is not UTF-8
            logger.warning("core options: cannot read the game's options in %s: %s", self.path, exc)
            return {}
        if not changes:
            return {}
        if self.opt_path is None:
            logger.info("core options: no options file to keep %d in-game change(s) in", len(changes))
            return {}
        try:
            update_options_file(self.opt_path, changes)
        except (OSError, ValueError) as exc:
            # ValueError: a ``.opt`` that is not UTF-8 is left as it is.
            logger.warning("core options: cannot keep in-game changes in %s: %s", self.opt_path, exc)
            return {}
        logger.info(
            "core options kept from the game: keys=%s path=%s", ",".join(sorted(changes)), self.opt_path
        )
        return changes


class CoreOptionsStore:
    """Per-console core-option choices, in ``~/.openemux/core_options.config``.

    Keyed by console and then by option key, so the same core serving two
    consoles keeps a setting per console -- the way the shader and core
    stores already work.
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
            # The next set_for_console would write "{}" over every tuned
            # option in the file. Keep it instead (issue #209).
            quarantine_state_file(self.config_file, exc)
            return {}

    def save(self, data):
        atomic_write_text(self.config_file, json.dumps(data, indent=2, sort_keys=True))
        return data

    def get_for_console(self, console, core_filename):
        chosen = self.load().get(str(console), {})
        return sanitize(core_filename, chosen, console)

    def set_for_console(self, console, core_filename, key, value):
        """Set (or with ``value=None`` clear) one option for a console."""
        option = option_for_key(core_filename, key, console)
        if option is None:
            return self.get_for_console(console, core_filename)
        data = self.load()
        console_options = dict(data.get(str(console), {}))
        if value is None or value == option.default or not option.is_valid(value):
            console_options.pop(key, None)
        else:
            console_options[key] = value
        if console_options:
            data[str(console)] = console_options
        else:
            data.pop(str(console), None)
        self.save(data)
        return self.get_for_console(console, core_filename)
