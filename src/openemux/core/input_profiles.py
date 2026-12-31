import json
from copy import deepcopy
from pathlib import Path

from openemux.core.atomic_write import atomic_write_text
from openemux.core.state_recovery import quarantine_state_file
from openemux.core.input_actions import (
    default_gamepad_bindings,
    default_keyboard_bindings,
    get_actions_for_console,
    normalize_bindings,
)
from openemux.core import wii_controllers
from openemux.core.platform import core_stem
from openemux.core.systems import resolve_system_id

PROFILE_VERSION = 8

#: Lowest pad button index that no common controller exposes. An Xbox-style
#: pad stops at 10, so anything from here up can never be pressed.
FIRST_UNREACHABLE_GAMEPAD_BUTTON = 11

#: Every device slot a profile can hold, in UI order.
DEVICE_IDS = ["keyboard", "gamepad_p1", "gamepad_p2", "gamepad_p3", "gamepad_p4"]

#: Ports 2-4. Port 1 is chosen through ``active_device`` (keyboard or pad),
#: these are opt-in and carry an ``enabled`` flag instead.
EXTRA_PORT_DEVICE_IDS = ["gamepad_p2", "gamepad_p3", "gamepad_p4"]

#: Devices eligible to drive player 1.
PLAYER1_DEVICE_IDS = ["keyboard", "gamepad_p1"]

#: RetroArch's input_playerN_analog_dpad_mode values (issue #71).
ANALOG_DPAD_OFF = 0
ANALOG_DPAD_LEFT_STICK = 1
ANALOG_DPAD_RIGHT_STICK = 2
#: RetroArch ignores the plain modes when the core natively reads analog --
#: which is exactly the analog-native consoles, the ones where someone might
#: want the stick to *also* work as a D-pad. The Forced variants are the only
#: ones that do anything there (issue #152).
ANALOG_DPAD_LEFT_STICK_FORCED = 3
ANALOG_DPAD_RIGHT_STICK_FORCED = 4
ANALOG_DPAD_MODES = (
    ANALOG_DPAD_OFF,
    ANALOG_DPAD_LEFT_STICK,
    ANALOG_DPAD_RIGHT_STICK,
    ANALOG_DPAD_LEFT_STICK_FORCED,
    ANALOG_DPAD_RIGHT_STICK_FORCED,
)

#: Consoles whose pads use the analog stick natively: folding it onto the
#: D-pad there would steal the stick from the game, so they default to off.
#: Everything else defaults to the left stick -- a digital-only console has
#: no analog input to lose, and "the stick also moves" is what players expect.
ANALOG_NATIVE_CONSOLES = {"N64", "PS", "PS2", "PSP", "GC", "WII", "SATURN", "DC", "N3DS"}

#: The controller types a console's core actually publishes, and the labels it
#: publishes them under (issue #151).
#:
#: Taken by loading each core and reading RETRO_ENVIRONMENT_SET_CONTROLLER_INFO
#: rather than deriving ids from libretro's subclass formula -- the formula is
#: right in principle and wrong often enough in practice. The labels are the
#: cores' own, so what OpenEmux shows matches what RetroArch shows.
#:
#: Only consoles with a choice worth making are listed. Everything else stays
#: on the core's own default, which is what writing no key means. Notably N64
#: publishes exactly one type, so there is nothing to offer there.
CONSOLE_CONTROLLER_TYPES = {
    # pcsx_rearmed. The core boots as "standard", which is digital only, so an
    # analog game needs DualShock picked by hand -- in RetroArch too.
    "PS": (
        (1, "Standard"),
        (517, "DualShock"),
        (261, "Analog"),
        (258, "Mouse"),
        (260, "GunCon"),
    ),
    # genesis_plus_gx. A lot of Mega Drive games want the six-button pad.
    "MD": (
        (1, "Joypad Auto"),
        (257, "MD Joypad 3 Button"),
        (513, "MD Joypad 6 Button"),
    ),
    # snes9x.
    "SFC": (
        (1, "SNES Joypad"),
        (2, "SNES Mouse"),
        (257, "Multitap"),
    ),
    # dolphin on a Wii disc (issue 1513). The one console whose device is
    # written even when none is chosen: no choice is "Automatic", the device
    # the game table gives each game (core/wii_controllers.py), never the
    # core's own upright remote.
    "WII": wii_controllers.DEVICES,
}

#: The cores a console's controller types reach, by core stem (issue 1526).
#:
#: RetroArch reads a port's device from a remap file only (``port_remap``),
#: filed under the core's ``library_name`` -- the name
#: ``retro_get_system_info`` gives, which the ``.info`` ``corename`` does not
#: always match (dolphin's is "Dolphin", its folder ``dolphin-emu``). And the
#: ids are each core's own: SwanStation publishes 261 as its DualShock and 517
#: as an analog joystick, Mesen-S 257 as its plain pad, bsnes no multitap and
#: PicoDrive no controller list at all. So a device is handed only to a core
#: listed here, with the ids it published when it was loaded and asked
#: (``retro_get_system_info`` and ``RETRO_ENVIRONMENT_SET_CONTROLLER_INFO``);
#: any other core keeps its own default, as it would with no choice. A core
#: added here is probed the same way first.
CONTROLLER_TYPE_CORES = {
    "PS": {
        "mednafen_psx": ("Beetle PSX", frozenset({1, 517, 261, 258, 260})),
        "mednafen_psx_hw": ("Beetle PSX HW", frozenset({1, 517, 261, 258, 260})),
        "pcsx_rearmed": ("PCSX-ReARMed", frozenset({1, 517, 261, 258, 260})),
    },
    "MD": {
        "genesis_plus_gx": ("Genesis Plus GX", frozenset({1, 257, 513})),
    },
    "SFC": {
        "snes9x": ("Snes9x", frozenset({1, 2, 257})),
        "bsnes": ("bsnes", frozenset({1, 2})),
    },
}


def controller_type_core(console, core_filename, device):
    """The ``library_name`` of the core that takes ``device`` for ``console``.

    ``None`` when the core is not one :data:`CONTROLLER_TYPE_CORES` lists for
    the console, or does not publish that device: the launch then leaves the
    port on the core's own default rather than hand it an id that may mean
    another controller to it.
    """
    cores = CONTROLLER_TYPE_CORES.get(resolve_system_id(console), {})
    stem = core_stem(Path(str(core_filename or "")).name)
    entry = cores.get(stem[: -len("_libretro")] if stem.endswith("_libretro") else stem)
    if entry is None or device not in entry[1]:
        return None
    return entry[0]


#: Consoles whose "no choice" is not the core's default but a pick of the
#: app's own, per game; the pickers name it "Automatic".
AUTOMATIC_CONTROLLER_CONSOLES = frozenset({"WII"})


def controller_default_is_automatic(console):
    """Whether no controller choice means "Automatic" for ``console``."""
    return resolve_system_id(console) in AUTOMATIC_CONTROLLER_CONSOLES


def controller_type_text_keys(console):
    """The i18n keys of the controller row's "no choice" entry and subtitle."""
    if controller_default_is_automatic(console):
        return "input.controller_type.automatic", "input.controller_type.subtitle.wii"
    return "input.controller_type.core_default", "input.controller_type.subtitle"


def controller_types_for(console):
    """The selectable controller types for ``console``; empty when it has none."""
    return CONSOLE_CONTROLLER_TYPES.get(resolve_system_id(console), ())


def normalize_controller_type(value, console):
    """A valid device id for ``console``, or None meaning "the core's default"."""
    types = controller_types_for(console)
    if not types:
        return None
    try:
        device = int(value)
    except (TypeError, ValueError):
        return None
    return device if any(device == ident for ident, _label in types) else None


#: RetroArch turbo timing/behavior (issue #72). Period and duty cycle are in
#: frames; the mode is RetroArch's ``input_turbo_mode`` as numbered since 1.17:
#: 0 = Classic (hold the turbo modifier + a button), 1 = Classic Toggle,
#: 2 = Single Button Toggle, 3 = Single Button Hold.
DEFAULT_TURBO_SETTINGS = {"period": 6, "duty_cycle": 3, "mode": 0}
TURBO_MODES = (0, 1, 2, 3)
TURBO_PERIOD_RANGE = (2, 120)
TURBO_DUTY_RANGE = (1, 119)


def normalize_turbo_settings(value):
    raw = value if isinstance(value, dict) else {}

    def _int(key, default, low, high):
        try:
            number = int(raw.get(key, default))
        except (TypeError, ValueError):
            return default
        return min(high, max(low, number))

    period = _int("period", DEFAULT_TURBO_SETTINGS["period"], *TURBO_PERIOD_RANGE)
    duty = _int("duty_cycle", DEFAULT_TURBO_SETTINGS["duty_cycle"], *TURBO_DUTY_RANGE)
    mode = _int("mode", DEFAULT_TURBO_SETTINGS["mode"], TURBO_MODES[0], TURBO_MODES[-1])
    # The button must release within the period or it never re-fires.
    duty = min(duty, period - 1)
    return {"period": period, "duty_cycle": duty, "mode": mode}


#: Profiles before version 7 numbered the modes without RetroArch's Classic
#: Toggle: their 1 meant single-button toggle and their 2 single-button hold,
#: which RetroArch numbers 2 and 3 (issue 1437).
V7_TURBO_MODE_MOVES = {1: 2, 2: 3}


def apply_v7_turbo_mode(turbo):
    """Renumber a pre-version-7 turbo mode to RetroArch's numbering."""
    if not isinstance(turbo, dict):
        return turbo
    try:
        mode = int(turbo.get("mode"))
    except (TypeError, ValueError):
        return turbo
    if mode not in V7_TURBO_MODE_MOVES:
        return turbo
    return {**turbo, "mode": V7_TURBO_MODE_MOVES[mode]}


def clear_unreachable_gamepad_buttons(bindings):
    """Drop pad bindings pointing at a button the hardware does not have.

    Profiles written before version 3 bound the hotkeys to buttons 11-15
    (issue #124). Since ``enable_hotkey`` gates every other hotkey in
    RetroArch, one unreachable modifier silently disabled the whole set.
    Dropping the action is enough: ``normalize_bindings`` refills anything
    *absent* from the current defaults on the same pass, so the repair needs
    no manual reset. It has to be a drop rather than a blank -- an action
    left present with an empty value now means "the user released this"
    (issue #281), which is exactly what must not be assumed here.

    Only bare button indices are considered -- axis (``+2``) and hat
    (``h0up``) tokens are a different namespace and never out of range.
    """
    if not isinstance(bindings, dict):
        return {}
    cleaned = {}
    for action, value in bindings.items():
        token = str(value).strip()
        if token.isdigit() and int(token) >= FIRST_UNREACHABLE_GAMEPAD_BUTTON:
            continue
        cleaned[action] = value
    return cleaned


#: Keyboard bindings introduced in profile version 4 (issue #146), and the
#: value each one replaces when it is still whatever the app put there.
#:
#: These actions are all in OPTIONAL_ACTIONS, which normalize_bindings skips by
#: design so a profile that predates an action never has one auto-filled. That
#: protection also means a new default reaches nobody who has already run the
#: app -- first_boot writes a .config for every console on first launch -- so
#: they are filled once, here.
V4_KEYBOARD_DEFAULTS = {
    "reset_game": ("",),
    "turbo": ("",),
    "state_slot_increase": ("",),
    "state_slot_decrease": ("",),
    # f9 was the old shipped default rather than a choice anyone made.
    "audio_mute": ("", "f9"),
}

#: Bindings version 4 *blanks* when they still hold a superseded default.
#:
#: ``enable_hotkey`` shipped as "right shift", which is not a name RetroArch
#: resolves -- so input_enable_hotkey was effectively unbound and keyboard
#: hotkeys have always fired directly. Once issue #144 translates it to
#: `rshift` it starts working, silently demanding a modifier for every hotkey
#: on profiles that already exist. Clearing the value nobody chose keeps the
#: behaviour people actually have.
V4_KEYBOARD_CLEARED = {"enable_hotkey": ("right shift", "rshift")}

#: Keyboard bindings introduced in profile version 5 (issue #153). Same rule
#: as version 4: fill only what is still empty, so nothing a user chose is
#: touched. They are all in OPTIONAL_ACTIONS, which normalize_bindings skips
#: by design, so without this they would reach only fresh installs.
V5_KEYBOARD_ACTIONS = (
    "rewind",
    "pause_toggle",
    "slowmotion_toggle",
    "fast_forward_hold",
    "screenshot",
    "game_focus_toggle",
    "disk_eject_toggle",
    "disk_next",
    "disk_prev",
    # Not a hotkey, but introduced alongside them and equally invisible to
    # normalize_bindings on an existing profile (issue #158).
    "l_up",
    "l_down",
    "l_left",
    "l_right",
)


#: Keyboard defaults changed in profile version 6, and the value each one
#: replaces: the previous default, which nobody can tell apart from a choice
#: (issue 1106). Reset moved off `r`, a slip away from the shoulder keys, and
#: RetroArch restarts the game the moment it fires.
V6_KEYBOARD_DEFAULTS = {"reset_game": ("r",)}


def apply_v6_keyboard_defaults(bindings, defaults):
    """Move the version-6 keyboard defaults off their old keys.

    Only a value that is still the old default changes, so a key the user
    picked (or a binding they released) stays. A keyboard has no hotkey
    modifier, so the new key is taken only while no other action holds it:
    two actions on one key would both fire.
    """
    if not isinstance(bindings, dict):
        bindings = {}
    updated = dict(bindings)
    for action, replaceable in V6_KEYBOARD_DEFAULTS.items():
        new_value = defaults.get(action, "")
        current = str(updated.get(action, "")).strip().lower()
        if current not in replaceable or _held_by_another(updated, action, new_value):
            continue
        updated[action] = new_value
    return updated


def _held_by_another(bindings, action, key):
    """Whether a keyboard action other than ``action`` is bound to ``key``."""
    return any(
        other != action and value is not None and str(value).strip().lower() == key
        for other, value in bindings.items()
    )


#: Keyboard bindings introduced in profile version 8 (issue 1574): filled where
#: still unset and the key is free, like version 5's.
V8_KEYBOARD_ACTIONS = ("screen_layout_next",)


def apply_v8_keyboard_defaults(bindings, defaults):
    """Fill the version-8 keyboard bindings that are still unset and free."""
    if not isinstance(bindings, dict):
        bindings = {}
    updated = dict(bindings)
    for action in V8_KEYBOARD_ACTIONS:
        new_value = defaults.get(action, "")
        if (new_value and not str(updated.get(action, "")).strip()
                and not _held_by_another(updated, action, new_value)):
            updated[action] = new_value
    return updated


def apply_v5_keyboard_defaults(bindings, defaults):
    """Fill the version-5 keyboard bindings that are still unset."""
    if not isinstance(bindings, dict):
        bindings = {}
    updated = dict(bindings)
    for action in V5_KEYBOARD_ACTIONS:
        new_value = defaults.get(action, "")
        if new_value and not str(updated.get(action, "")).strip():
            updated[action] = new_value
    return updated


def apply_v4_keyboard_defaults(bindings, defaults):
    """Bring a keyboard profile up to version 4 (issue #146).

    Only touches a value that is empty or still a superseded default, so a
    deliberate binding is always left alone.
    """
    if not isinstance(bindings, dict):
        bindings = {}
    updated = dict(bindings)
    for action, replaceable in V4_KEYBOARD_DEFAULTS.items():
        new_value = defaults.get(action, "")
        if not new_value:
            continue
        current = str(updated.get(action, "")).strip().lower()
        # Reset's default is F10 since issue 1106, and a pre-4 profile may
        # have put F10 on something else: no modifier on a keyboard, so one
        # key would fire both.
        if current in replaceable and not _held_by_another(updated, action, new_value):
            updated[action] = new_value
    for action, superseded in V4_KEYBOARD_CLEARED.items():
        current = str(updated.get(action, "")).strip().lower()
        if current in superseded:
            updated[action] = ""
    return updated


def default_analog_dpad_mode(console):
    canonical = resolve_system_id(console)
    if canonical in ANALOG_NATIVE_CONSOLES:
        return ANALOG_DPAD_OFF
    return ANALOG_DPAD_LEFT_STICK


def normalize_analog_dpad_mode(value, console):
    try:
        mode = int(value)
    except (TypeError, ValueError):
        return default_analog_dpad_mode(console)
    return mode if mode in ANALOG_DPAD_MODES else default_analog_dpad_mode(console)


def player_for_device(device_id):
    """Return the RetroArch port a device slot maps to (1-based)."""
    if device_id in ("keyboard", "gamepad_p1"):
        return 1
    if isinstance(device_id, str) and device_id.startswith("gamepad_p"):
        suffix = device_id[len("gamepad_p"):]
        if suffix.isdigit():
            return int(suffix)
    return 1


def device_type_for(device_id):
    return "keyboard" if device_id == "keyboard" else "gamepad"


class InputProfileManager:
    def __init__(self, input_dir):
        self.input_dir = Path(input_dir).expanduser()

    def ensure_dir(self):
        self.input_dir.mkdir(parents=True, exist_ok=True)

    def profile_path(self, console):
        system_id = resolve_system_id(console)
        return self.input_dir / f"{system_id}.config"

    def default_profile(self, console):
        system_id = resolve_system_id(console)
        allowed_actions = set(get_actions_for_console(system_id))
        keyboard_defaults = default_keyboard_bindings()
        gamepad_defaults = default_gamepad_bindings()
        devices = {}
        for device_id in DEVICE_IDS:
            device_type = device_type_for(device_id)
            defaults = keyboard_defaults if device_type == "keyboard" else gamepad_defaults
            entry = {
                "type": device_type,
                "bindings": {action: defaults.get(action, "") for action in allowed_actions},
            }
            # Ports 2-4 are opt-in; port 1 is selected through active_device.
            entry["enabled"] = device_id not in EXTRA_PORT_DEVICE_IDS
            devices[device_id] = entry
        return {
            "version": PROFILE_VERSION,
            "console": system_id,
            "active_device": "keyboard",
            # The stick folded onto the D-pad (issue #71) is a per-console
            # choice, not per-device: RetroArch applies it per port and every
            # pad on the console should behave the same way.
            "analog_dpad_mode": default_analog_dpad_mode(system_id),
            # Turbo timing (issue #72). Turbo itself is on iff a turbo
            # modifier is bound on a device; these only tune how it fires.
            "turbo": dict(DEFAULT_TURBO_SETTINGS),
            # Which controller the core is told is plugged in (issue #151).
            # None means "leave it to the core", so nothing changes for the
            # consoles where there is nothing worth choosing.
            "controller_type": None,
            # Whether a pad's D-pad also drives the left stick (issue #156).
            "dpad_drives_analog": False,
            "devices": devices,
        }

    def _normalize_profile(self, console, profile):
        system_id = resolve_system_id(console)
        base = self.default_profile(system_id)
        loaded = profile or {}

        try:
            loaded_version = int(loaded.get("version", 0)) if isinstance(loaded, dict) else 0
        except (TypeError, ValueError):
            loaded_version = 0
        keyboard_defaults = default_keyboard_bindings()

        devices = loaded.get("devices", {}) if isinstance(loaded, dict) else {}
        # Devices absent from the file (e.g. a 1.2.x profile that only knew
        # keyboard + gamepad_p1) fall back to defaults, with ports 2-4 disabled.
        for device_id in DEVICE_IDS:
            default_device = deepcopy(base["devices"][device_id])
            loaded_device = devices.get(device_id, {}) if isinstance(devices, dict) else {}
            if not isinstance(loaded_device, dict):
                loaded_device = {}
            bindings = loaded_device.get("bindings", {})
            if loaded_version < 3 and default_device["type"] == "gamepad":
                bindings = clear_unreachable_gamepad_buttons(bindings)
            if loaded_version < 4 and default_device["type"] == "keyboard":
                bindings = apply_v4_keyboard_defaults(bindings, keyboard_defaults)
            if loaded_version < 5 and default_device["type"] == "keyboard":
                bindings = apply_v5_keyboard_defaults(bindings, keyboard_defaults)
            if loaded_version < 6 and default_device["type"] == "keyboard":
                bindings = apply_v6_keyboard_defaults(bindings, keyboard_defaults)
            if loaded_version < 8 and default_device["type"] == "keyboard":
                bindings = apply_v8_keyboard_defaults(bindings, keyboard_defaults)
            default_device["bindings"] = normalize_bindings(bindings, default_device["type"], console=system_id)
            if device_id in EXTRA_PORT_DEVICE_IDS:
                default_device["enabled"] = bool(loaded_device.get("enabled", False))
            else:
                default_device["enabled"] = True
            base["devices"][device_id] = default_device

        active_device = loaded.get("active_device", "keyboard") if isinstance(loaded, dict) else "keyboard"
        # Only keyboard / gamepad_p1 can drive player 1.
        if active_device not in PLAYER1_DEVICE_IDS:
            active_device = "keyboard"

        base["version"] = PROFILE_VERSION
        base["console"] = system_id
        base["active_device"] = active_device
        base["analog_dpad_mode"] = normalize_analog_dpad_mode(
            loaded.get("analog_dpad_mode") if isinstance(loaded, dict) else None,
            system_id,
        )
        turbo = loaded.get("turbo") if isinstance(loaded, dict) else None
        if loaded_version < 7:
            turbo = apply_v7_turbo_mode(turbo)
        base["turbo"] = normalize_turbo_settings(turbo)
        base["controller_type"] = normalize_controller_type(
            loaded.get("controller_type") if isinstance(loaded, dict) else None,
            system_id,
        )
        base["dpad_drives_analog"] = bool(
            loaded.get("dpad_drives_analog") if isinstance(loaded, dict) else False
        )
        return base

    def load_profile(self, console):
        self.ensure_dir()
        system_id = resolve_system_id(console)
        path = self.profile_path(system_id)
        if not path.exists():
            profile = self.default_profile(system_id)
            self.save_profile(system_id, profile)
            return profile

        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError(f"not an object: {type(data).__name__}")
        except Exception as exc:
            # _normalize_profile fills the defaults and save_profile writes
            # them back: the console's whole custom binding set, replaced by
            # a parse error nobody was told about (issue #209).
            quarantine_state_file(path, exc)
            data = {}

        profile = self._normalize_profile(system_id, data)
        if profile != data:
            self.save_profile(system_id, profile)
        return profile

    def save_profile(self, console, profile):
        self.ensure_dir()
        system_id = resolve_system_id(console)
        normalized = self._normalize_profile(system_id, profile)
        path = self.profile_path(system_id)
        atomic_write_text(path, json.dumps(normalized, indent=2, sort_keys=True))
        return normalized

    def reset_console(self, console):
        profile = self.default_profile(console)
        return self.save_profile(console, profile)

    def ensure_default_profiles(self, consoles):
        self.ensure_dir()
        for console in consoles:
            self.load_profile(console)

    def get_analog_dpad_mode(self, console):
        return self.load_profile(console).get(
            "analog_dpad_mode", default_analog_dpad_mode(console)
        )

    def set_analog_dpad_mode(self, console, mode):
        profile = self.load_profile(console)
        profile["analog_dpad_mode"] = normalize_analog_dpad_mode(mode, console)
        return self.save_profile(console, profile)

    def get_controller_type(self, console):
        return normalize_controller_type(
            self.load_profile(console).get("controller_type"), console
        )

    def set_controller_type(self, console, device):
        profile = self.load_profile(console)
        profile["controller_type"] = normalize_controller_type(device, console)
        return self.save_profile(console, profile)

    def get_dpad_drives_analog(self, console):
        return bool(self.load_profile(console).get("dpad_drives_analog"))

    def set_dpad_drives_analog(self, console, enabled):
        profile = self.load_profile(console)
        profile["dpad_drives_analog"] = bool(enabled)
        return self.save_profile(console, profile)

    def get_turbo_settings(self, console):
        return normalize_turbo_settings(self.load_profile(console).get("turbo"))

    def set_turbo_settings(self, console, settings):
        profile = self.load_profile(console)
        profile["turbo"] = normalize_turbo_settings(settings)
        return self.save_profile(console, profile)

    def get_device_profile(self, console, device_id=None):
        profile = self.load_profile(console)
        selected = device_id or profile.get("active_device", "keyboard")
        if selected not in profile["devices"]:
            selected = "keyboard"
        return profile, selected, profile["devices"][selected]
