from copy import deepcopy
from openemux.core.input_baseline import stock_keyboard_hotkeys
from openemux.core.systems import resolve_system_id

ACTION_ORDER = [
    "up",
    "down",
    "left",
    "right",
    "a",
    "b",
    "x",
    "y",
    "start",
    "select",
    "l1",
    "l2",
    "l3",
    "r1",
    "r2",
    "r3",
    "l_up",
    "l_down",
    "l_left",
    "l_right",
    "r_up",
    "r_down",
    "r_left",
    "r_right",
    "turbo",
    "enable_hotkey",
    "menu_toggle",
    "save_state",
    "load_state",
    "state_slot_increase",
    "state_slot_decrease",
    "volume_up",
    "volume_down",
    "audio_mute",
    "fast_forward_toggle",
    "fullscreen_toggle",
    "reset_game",
    "rewind",
    "pause_toggle",
    "slowmotion_toggle",
    "fast_forward_hold",
    "screenshot",
    "game_focus_toggle",
    "disk_eject_toggle",
    "disk_next",
    "disk_prev",
    "screen_layout_next",
]

#: Actions that stay unbound unless the user binds them: never auto-filled
#: with a default or a fallback key. Turbo is opt-in by nature -- an
#: accidental turbo modifier would corrupt normal play (issue #72) -- and the
#: newer hotkeys (slot stepping, volume) must not grab a fallback letter on
#: profiles that predate them.
OPTIONAL_ACTIONS = {
    "turbo",
    # The right stick's directions (the N64's C buttons among them) came after
    # the profiles that are out there: handing each a fallback letter would
    # rebind keys behind the user's back, so they wait to be bound.
    "r_up",
    "r_down",
    "r_left",
    "r_right",
    "state_slot_increase",
    "state_slot_decrease",
    "volume_up",
    "volume_down",
    "audio_mute",
    # Resetting throws away everything since the last save, so it is never
    # handed out by default -- and on a pad every reachable Select combo is
    # already taken, so any default would fire two hotkeys at once (#130).
    "reset_game",
    # The rest of the frontend hotkeys (issue #153). The keyboard gets a
    # default for each; a pad has no Select combo left, and none of these is
    # worth displacing save or load state for.
    "rewind",
    "pause_toggle",
    "slowmotion_toggle",
    "fast_forward_hold",
    "screenshot",
    "game_focus_toggle",
    "disk_eject_toggle",
    "disk_next",
    "disk_prev",
    # The DS and 3DS screen layout (issue 1574): a key on the keyboard, a
    # pad has no Select combo left.
    "screen_layout_next",
}

FALLBACK_KEYS = ["g", "h", "j", "k", "l", "v", "b", "n", "m", "r", "t", "u", "i", "o", "p"]
GLOBAL_HOTKEY_ACTIONS = [
    "enable_hotkey",
    "menu_toggle",
    "save_state",
    "load_state",
    "state_slot_increase",
    "state_slot_decrease",
    "volume_up",
    "volume_down",
    "audio_mute",
    "fast_forward_toggle",
    "fullscreen_toggle",
    "reset_game",
    "rewind",
    "pause_toggle",
    "slowmotion_toggle",
    "fast_forward_hold",
    "screenshot",
    "game_focus_toggle",
    "disk_eject_toggle",
    "disk_next",
    "disk_prev",
    "screen_layout_next",
]

#: Consoles with two screens to lay out: the only ones that get
#: ``screen_layout_next`` (issue 1574).
SCREEN_LAYOUT_CONSOLES = {"NDS", "N3DS"}
#: The left stick as four bindable directions (issue #158).
#:
#: On a pad the stick is declared as axes (ANALOG_STICK_BINDINGS) and needs no
#: rows. On a keyboard there is nothing to declare -- RetroArch takes a plain
#: key for an analog direction, ``input_player1_l_x_minus = "j"`` -- and
#: without these an N64 or PlayStation game that needs the stick simply cannot
#: be played without a pad.
ANALOG_STICK_DIRECTION_ACTIONS = ["l_up", "l_down", "l_left", "l_right"]

#: Consoles whose core actually reads an analog stick. Elsewhere the rows
#: would be a dead end: the core has no analog input for them to reach.
ANALOG_STICK_CONSOLES = {"N64", "PS", "PS2", "PSP", "GC", "WII", "SATURN", "DC", "N3DS"}

#: The right stick, the same way (issue 816). Never auto-filled: see
#: OPTIONAL_ACTIONS.
RIGHT_STICK_DIRECTION_ACTIONS = ["r_up", "r_down", "r_left", "r_right"]

#: Consoles whose core reads a right stick: the PlayStation's DualShock, the
#: GameCube's C stick, the New 3DS's C-stick (which also moves Azahar's touch
#: pointer), and the Nintendo 64, whose four C buttons Mupen64Plus reads from
#: it. Without these a keyboard cannot press a C button at all.
RIGHT_STICK_CONSOLES = {"N64", "PS", "PS2", "GC", "WII", "N3DS"}

GAMEPLAY_ACTIONS_FULL = [
    "up",
    "down",
    "left",
    "right",
    "a",
    "b",
    "x",
    "y",
    "l1",
    "l2",
    "l3",
    "r1",
    "r2",
    "r3",
    "start",
    "select",
]


def _gameplay(*buttons):
    """The D-pad, Start and Select plus `buttons`, in GAMEPLAY_ACTIONS_FULL's order."""
    wanted = {"up", "down", "left", "right", "start", "select", *buttons}
    return [action for action in GAMEPLAY_ACTIONS_FULL if action in wanted]


GAMEPLAY_ACTIONS_2BTN = _gameplay("a", "b")
GAMEPLAY_ACTIONS_2BTN_SHOULDER = _gameplay("a", "b", "l1", "r1")
GAMEPLAY_ACTIONS_4BTN = _gameplay("a", "b", "x", "y")
GAMEPLAY_ACTIONS_4BTN_SHOULDER = _gameplay("a", "b", "x", "y", "l1", "r1")
GAMEPLAY_ACTIONS_4BTN_TRIGGERS = _gameplay("a", "b", "x", "y", "l1", "r1", "l2", "r2")

#: The RetroPad buttons each console's core reads, as desktop actions.
#:
#: This is not only what Preferences lists. ``to_retroarch_overrides`` writes
#: every RetroPad button a console does NOT name here as unbound (issue #281),
#: so a button missing from its console's row is dead in game, on a keyboard
#: and on a pad alike. That was the case of the Mega Drive's A and Y, the
#: Nintendo 64's Z, the PlayStation's L2 and R2 and the PSP's triangle and
#: square until issue 816, when the controller drawings (issue 760) put every
#: control of every console on screen and showed which ones had no action.
#: ``core/controller_layouts.py`` holds the table of where each control sits on
#: the RetroPad; a control it names has to be listed here.
CONSOLE_GAMEPLAY_ACTIONS = {
    "FC": GAMEPLAY_ACTIONS_2BTN,
    # Nestopia and FCEUmm turn the disk over on L.
    "FDS": _gameplay("a", "b", "l1"),
    "GB": GAMEPLAY_ACTIONS_2BTN,
    "GBC": GAMEPLAY_ACTIONS_2BTN,
    "GG": GAMEPLAY_ACTIONS_2BTN,
    "SMS": GAMEPLAY_ACTIONS_2BTN,
    "SG1000": GAMEPLAY_ACTIONS_2BTN,
    "WS": GAMEPLAY_ACTIONS_2BTN,
    "NGP": GAMEPLAY_ACTIONS_2BTN,
    "CV": GAMEPLAY_ACTIONS_2BTN,
    "O2": GAMEPLAY_ACTIONS_2BTN,
    # Four buttons in a row: 1 and 2 on A and B, 3 and 4 on X and Y.
    "VECTREX": GAMEPLAY_ACTIONS_4BTN,
    # Beetle VB reads L and R, and the right D-pad from L2, L3, R2 and R3.
    "VB": _gameplay("a", "b", "l1", "r1", "l2", "l3", "r2", "r3"),
    "GBA": GAMEPLAY_ACTIONS_2BTN_SHOULDER,
    # PokeMini: C on R, the shock sensor (a shake) on L, Power on Select.
    "POKEMINI": GAMEPLAY_ACTIONS_2BTN_SHOULDER,
    "LYNX": GAMEPLAY_ACTIONS_2BTN_SHOULDER,
    # The six-button pad (Genesis Plus GX, PicoDrive): A on Y, B on B, C on A,
    # X on L, Y on X, Z on R. The 32X and the Mega-CD play with the same pad.
    "MD": GAMEPLAY_ACTIONS_4BTN_SHOULDER,
    "MCD": GAMEPLAY_ACTIONS_4BTN_SHOULDER,
    "S32X": GAMEPLAY_ACTIONS_4BTN_SHOULDER,
    "PCE": GAMEPLAY_ACTIONS_2BTN_SHOULDER,
    "PCECD": GAMEPLAY_ACTIONS_2BTN_SHOULDER,
    # Cross, circle, square and triangle, and the two shoulders.
    "PSP": GAMEPLAY_ACTIONS_4BTN_SHOULDER,
    "SFC": GAMEPLAY_ACTIONS_4BTN_SHOULDER,
    # Beetle Saturn has the pad's L and R on L2 and R2 (C and Z take R and L).
    "SATURN": GAMEPLAY_ACTIONS_4BTN_TRIGGERS,
    # Flycast: the Dreamcast pad has no shoulder buttons; its two analog
    # triggers are on L2 and R2.
    "DC": _gameplay("a", "b", "x", "y", "l2", "r2"),
    "PS": GAMEPLAY_ACTIONS_4BTN_TRIGGERS,
    # The DualShock 2: the PS1 pad, and both sticks press in (issue 1415).
    "PS2": _gameplay("a", "b", "x", "y", "l1", "r1", "l2", "r2", "l3", "r3"),
    # Dolphin: Z on R, the analog L and R on L2 and R2.
    "GC": GAMEPLAY_ACTIONS_4BTN_TRIGGERS,
    # Dolphin's Wii controllers (issue 1513), all of them on one row since the
    # controller is picked per game: the Wii Remote and Nunchuk reads C on X,
    # Z on Y, - and + on L and R, 1 and 2 on Start and Select; the Classic
    # Controller its own a b x y, L R, ZL ZR on L2 R2; a shake is R2 and HOME
    # is R3 on every Wii Remote.
    "WII": _gameplay("a", "b", "x", "y", "l1", "r1", "l2", "r2", "r3"),
    # Mupen64Plus: the Z trigger on L2.
    "N64": _gameplay("a", "b", "x", "y", "l1", "r1", "l2"),
    "NDS": GAMEPLAY_ACTIONS_4BTN_SHOULDER,
    # Azahar: ZL and ZR on L2 and R2; R3 touches the bottom screen at the
    # pointer the right stick moves, the only way to touch from a pad. Its L3
    # (Home, or swap the screens) is left out: the layout is a setting here.
    "N3DS": _gameplay("a", "b", "x", "y", "l1", "r1", "l2", "r2", "r3"),
    "A2600": GAMEPLAY_ACTIONS_2BTN,
    "A5200": GAMEPLAY_ACTIONS_2BTN,
    # ProSystem pauses the console on X.
    "A7800": _gameplay("a", "b", "x"),
    # FreeIntv's third action button is on Y.
    "INTV": _gameplay("a", "b", "y"),
    # FinalBurn Neo: up to six buttons on Y, X, L, B, A and R (its "Classic"
    # layout: punches on Y X L, kicks on B A R), Coin on Select (issue 1142).
    # Listed in the cabinet's order, so the input page reads Button 1 to 6.
    "ARCADE": ["up", "down", "left", "right", "y", "x", "l1", "b", "a", "r1", "start", "select"],
}

#: The arcade rows' names on the input page (issue 1142): a cabinet has
#: Button 1 to 6 and a Coin slot, not a pad's letters. Keyed by the RetroPad
#: button FinalBurn Neo reads each one from; the D-pad and Start keep theirs.
ARCADE_ACTION_LABELS = {
    "y": "button_1",
    "x": "button_2",
    "l1": "button_3",
    "b": "button_4",
    "a": "button_5",
    "r1": "button_6",
    "select": "coin",
}


def action_label_key(console, action):
    """The i18n key of an action's row name on the input page."""
    if resolve_system_id(console) == "ARCADE" and action in ARCADE_ACTION_LABELS:
        return f"input.action.arcade.{ARCADE_ACTION_LABELS[action]}"
    return f"input.action.{action}"

DEFAULT_KEYBOARD_BINDINGS = {
    "up": "up",
    "down": "down",
    "left": "left",
    "right": "right",
    "a": "z",
    "b": "x",
    "x": "s",
    "y": "c",
    "start": "enter",
    "select": "space",
    "r1": "a",
    "r2": "q",
    "r3": "1",
    "l1": "d",
    "l2": "e",
    "l3": "3",
    # The left stick, WASD-shaped but on the right hand so the left one stays
    # on the D-pad arrows (issue #158).
    "l_up": "i",
    "l_left": "j",
    "l_down": "k",
    "l_right": "l",
    # No modifier on a keyboard. It exists for pads, where Select has to do
    # double duty because there are only ~10 buttons; a keyboard has plenty of
    # free keys and none of the hotkey defaults below collide with a gameplay
    # key, so a modifier would only add a keypress.
    #
    # This is also what already happened in practice: the previous default,
    # "right shift", is not a name RetroArch resolves, so input_enable_hotkey
    # was effectively unbound and the hotkeys fired directly. Fixing the key
    # translation (issue #144) would otherwise have silently turned that into
    # "hold Right Shift for every hotkey".
    "enable_hotkey": "",
    "menu_toggle": "f1",
    "save_state": "f2",
    "load_state": "f4",
    # RetroArch's own defaults for the volume hotkeys. The save-slot pair uses
    # the page keys rather than RetroArch's F6/F7, which would collide with
    # fast_forward_toggle below (issue #146).
    "volume_up": "kp_plus",
    "volume_down": "kp_minus",
    "state_slot_increase": "pageup",
    "state_slot_decrease": "pagedown",
    "audio_mute": "m",
    "fast_forward_toggle": "f6",
    "fullscreen_toggle": "f",
    # Not `r` (issue 1106): RetroArch restarts the game the instant reset is
    # pressed, with no confirmation, and `r` sits among the shoulder keys
    # (`e`, `d`, `q`). F10 is out of the way of the gameplay keys and of
    # F2/F4; F12 was the other candidate, but drop-down terminals take it.
    "reset_game": "f10",
    # Issue #153, the initial letter wherever one was free. `s` is the X
    # button and `j`/`l` are the analog stick (#158), so screenshot and eject
    # fall back to the F-key block the other frontend hotkeys already use.
    "rewind": "w",             # reWind
    "pause_toggle": "p",       # Pause
    "slowmotion_toggle": "o",  # slOw
    "fast_forward_hold": "h",  # Hold
    "screenshot": "f8",        # RetroArch's own default
    "game_focus_toggle": "g",  # Game focus
    "disk_eject_toggle": "f9",
    "disk_next": "n",          # Next
    "disk_prev": "b",          # Back
    # The DS and 3DS screen layout (issue 1574): the free F key between
    # fast forward and screenshot.
    "screen_layout_next": "f7",
    # Turbo stays unbound on a pad -- an accidental modifier there would
    # corrupt normal play (issue #72) -- but a dedicated key is safe.
    "turbo": "t",
}

DEFAULT_GAMEPAD_BINDINGS = {
    "up": "h0up",
    "down": "h0down",
    "left": "h0left",
    "right": "h0right",
    "a": "0",
    "b": "1",
    "x": "2",
    "y": "3",
    "start": "7",
    "select": "6",
    "l1": "4",
    "r1": "5",
    "l2": "+2",
    "r2": "+5",
    # On an Xbox-style pad button 8 is Guide; the thumbsticks are 9 and 10.
    "l3": "9",
    "r3": "10",
    # Hotkeys follow the Select-as-modifier convention, so every index stays
    # within the 0-10 range a common controller actually exposes (issue #124).
    # Anything above that made enable_hotkey unreachable, and because it gates
    # every other hotkey in RetroArch, all of them died with it.
    "enable_hotkey": "6",  # Select -- the modifier, deliberately also `select`
    "menu_toggle": "7",  # Select + Start
    "save_state": "2",  # Select + X
    "load_state": "3",  # Select + Y
    "fullscreen_toggle": "4",  # Select + L1
    "fast_forward_toggle": "5",  # Select + R1
}

#: Analog stick axes. Deliberately *not* user-facing actions: they stay out
#: of ACTION_ORDER and get_actions_for_console(), so Preferences rows, input
#: capture and normalize_bindings never see them.
#:
#: RetroArch's input_playerN_analog_dpad_mode cannot fold a stick onto the
#: D-pad without first knowing which axes that stick is, and nothing else in
#: a profile expresses that. Without these keys mode 1 has nothing to read and
#: silently does nothing under any configuration (issue #126).
#:
#: Numbering matches what the codebase already assumes for udev pads in
#: ui_gamepad.py: axes 0/1 are the left stick, 3/4 the right one. Axes 2 and 5
#: are the analog triggers and are bound as l2/r2 instead.
ANALOG_STICK_BINDINGS = {
    "l_x_minus": "-0",
    "l_x_plus": "+0",
    "l_y_minus": "-1",
    "l_y_plus": "+1",
    "r_x_minus": "-3",
    "r_x_plus": "+3",
    "r_y_minus": "-4",
    "r_y_plus": "+4",
}

#: Highest RetroArch port OpenEmux exposes in the UI.
MAX_PLAYERS = 4

#: Gameplay action -> RetroArch key suffix. These keys ARE per-player, so the
#: emitted key is ``input_player<N>_<suffix>``.
PLAYER_ACTION_SUFFIXES = {
    "up": "up",
    "down": "down",
    "left": "left",
    "right": "right",
    "a": "a",
    "b": "b",
    "x": "x",
    "y": "y",
    "start": "start",
    "select": "select",
    "l1": "l",
    "l2": "l2",
    "l3": "l3",
    "r1": "r",
    "r2": "r2",
    "r3": "r3",
    # The left stick's four directions. RetroArch takes a key here directly
    # (input_player1_l_x_minus = "j"); the pad's physical stick is declared
    # separately as axes (issue #158).
    "l_up": "l_y_minus",
    "l_down": "l_y_plus",
    "l_left": "l_x_minus",
    "l_right": "l_x_plus",
    # The right stick's, the same way (issue 816): the N64's C buttons, the
    # DualShock's right stick, the GameCube's C stick.
    "r_up": "r_y_minus",
    "r_down": "r_y_plus",
    "r_left": "r_x_minus",
    "r_right": "r_x_plus",
    # The turbo modifier: hold it (or use single-button modes) to auto-fire.
    "turbo": "turbo",
}

#: Hotkeys are global in RetroArch: they are NOT numbered per player and must
#: stay exactly as-is regardless of which port is being written.
RETROARCH_GLOBAL_HOTKEY_KEYS = {
    "enable_hotkey": "input_enable_hotkey",
    "menu_toggle": "input_menu_toggle",
    "save_state": "input_save_state",
    "load_state": "input_load_state",
    "state_slot_increase": "input_state_slot_increase",
    "state_slot_decrease": "input_state_slot_decrease",
    "volume_up": "input_volume_up",
    "volume_down": "input_volume_down",
    "audio_mute": "input_audio_mute",
    "fast_forward_toggle": "input_toggle_fast_forward",
    "fullscreen_toggle": "input_toggle_fullscreen",
    # RetroArch's own soft reset. Handled by RetroArch while the game has
    # focus, which is the point: a button in the OpenEmux window needed an
    # alt-tab away from the game to reach it (issue #130).
    "reset_game": "input_reset",
    # Issue #153. Names taken from a real retroarch.cfg -- the slow-motion
    # toggle is input_toggle_slowmotion, not input_slowmotion.
    "rewind": "input_rewind",
    "pause_toggle": "input_pause_toggle",
    "slowmotion_toggle": "input_toggle_slowmotion",
    "fast_forward_hold": "input_hold_fast_forward",
    "screenshot": "input_screenshot",
    "game_focus_toggle": "input_game_focus_toggle",
    # Without these a 2+ disc PlayStation, Saturn or Mega CD game cannot be
    # finished from inside OpenEmux at all.
    "disk_eject_toggle": "input_disk_eject_toggle",
    "disk_next": "input_disk_next",
    "disk_prev": "input_disk_prev",
    # The next DS or 3DS screen layout (issue 1574): a hotkey of RetroArch
    # with OpenEmux patches, which steps through ``openemux_screen_layouts``
    # (``overlay_bar.screen_layouts_override``). Stock RetroArch ignores it.
    "screen_layout_next": "input_screen_layout_next",
}

#: Kept for backwards compatibility: the player-1 view of the key table.
RETROARCH_BASE_KEYS = {
    **{action: f"input_player1_{suffix}" for action, suffix in PLAYER_ACTION_SUFFIXES.items()},
    **RETROARCH_GLOBAL_HOTKEY_KEYS,
}


def retroarch_key_for(action, player=1):
    """Return the RetroArch config key for ``action`` on port ``player``.

    Global hotkeys ignore ``player`` entirely (RetroArch has a single set).
    """
    if action in RETROARCH_GLOBAL_HOTKEY_KEYS:
        return RETROARCH_GLOBAL_HOTKEY_KEYS[action]
    return f"input_player{int(player)}_{PLAYER_ACTION_SUFFIXES[action]}"


def default_keyboard_bindings():
    return deepcopy(DEFAULT_KEYBOARD_BINDINGS)


def default_gamepad_bindings():
    return deepcopy(DEFAULT_GAMEPAD_BINDINGS)


def get_actions_for_console(console):
    system_id = resolve_system_id(console)
    gameplay = CONSOLE_GAMEPLAY_ACTIONS.get(system_id, GAMEPLAY_ACTIONS_FULL)
    actions = list(gameplay)
    # Only where the core reads a stick at all (issue #158).
    if system_id in ANALOG_STICK_CONSOLES:
        actions += list(ANALOG_STICK_DIRECTION_ACTIONS)
    if system_id in RIGHT_STICK_CONSOLES:
        actions += list(RIGHT_STICK_DIRECTION_ACTIONS)
    # Turbo rides along for every console: RetroArch implements it at the
    # frontend level, so it is not a per-console capability.
    hotkeys = [
        action for action in GLOBAL_HOTKEY_ACTIONS
        if action != "screen_layout_next" or system_id in SCREEN_LAYOUT_CONSOLES
    ]
    return actions + ["turbo"] + hotkeys


def default_bindings_for_device(device_type, console=None):
    allowed_actions = set(get_actions_for_console(console))
    if device_type == "gamepad":
        defaults = default_gamepad_bindings()
    else:
        defaults = default_keyboard_bindings()
    return {action: defaults.get(action, "") for action in ACTION_ORDER if action in allowed_actions}


def normalize_bindings(bindings, device_type, console=None):
    normalized = {}
    bindings = bindings or {}
    defaults = default_bindings_for_device(device_type, console=console)
    allowed_actions = get_actions_for_console(console)

    # Preserve user-provided values first. An action that is *present* with an
    # empty value is one the user cleared on purpose -- remapping a button onto
    # a token something else held releases the other one -- while an *absent*
    # action is one nobody has ever set. Only the second kind is filled from
    # the defaults: "" used to mean both, so a released binding came straight
    # back and the button ended up firing two commands (issue #281).
    provided = set()
    for action in allowed_actions:
        value = bindings.get(action, "")
        if action in bindings and value is not None:
            provided.add(action)
        normalized[action] = str(value).strip().lower() if value is not None else ""

    # Fill missing values from defaults and then fallback letters.
    #
    # Hotkeys are exempt from the dedup on purpose: they only fire while
    # enable_hotkey is held, so sharing a token with a gameplay button is
    # what a modifier *is* (Select + X), not a conflict. Without this the
    # enable_hotkey default is rejected for colliding with `select` and
    # the whole hotkey set stays dead (issue #124).
    #
    # On a pad that holds in the other direction too: a token a hotkey has is
    # still free for a gameplay button. A profile saved before its console
    # gained X and Y (the Mega Drive, issue 816) already carries Select + X on
    # button 2, and counting that as taken left X unbound -- which is written
    # as dead in game. A keyboard has no modifier, so there a hotkey's key
    # stays taken.
    hotkeys_share = device_type == "gamepad"
    used_keys = {
        value for action, value in normalized.items()
        if value and not (hotkeys_share and action in GLOBAL_HOTKEY_ACTIONS)
    }
    fallback_index = 0
    for action in allowed_actions:
        if normalized[action]:
            continue
        if action in provided:
            continue
        if action in OPTIONAL_ACTIONS:
            continue
        default_value = defaults.get(action, "")
        is_hotkey = action in GLOBAL_HOTKEY_ACTIONS
        if default_value and (is_hotkey or default_value not in used_keys):
            normalized[action] = default_value
            if not (hotkeys_share and is_hotkey):
                used_keys.add(default_value)
            continue
        # A gamepad has no letters. Handing a pad profile a keyboard fallback
        # key produces a binding that can never fire, which reads in the UI as
        # "bound" while doing nothing at all.
        #
        # A hotkey never takes a fallback either: it has a considered default
        # or it stays unbound. Handing enable_hotkey an arbitrary letter would
        # gate every other hotkey behind a key nobody chose.
        if device_type == "gamepad" or is_hotkey:
            continue
        while fallback_index < len(FALLBACK_KEYS) and FALLBACK_KEYS[fallback_index] in used_keys:
            fallback_index += 1
        if fallback_index < len(FALLBACK_KEYS):
            normalized[action] = FALLBACK_KEYS[fallback_index]
            used_keys.add(FALLBACK_KEYS[fallback_index])
            fallback_index += 1
    return {action: normalized.get(action, "") for action in allowed_actions}


#: GTK key name -> RetroArch key name, for the keys where the two vocabularies
#: disagree (issue #144). ``Gdk.keyval_name()`` is what input capture reads, and
#: RetroArch resolves config tokens through its own table; a name that is not in
#: that table resolves to nothing, so the binding reads as bound in Preferences
#: and can never fire.
#:
#: Names on the right were taken from RetroArch's own key table and from the
#: tokens RetroArch writes into retroarch.cfg (``num1``, ``rshift``, ``pageup``,
#: ``kp_equals``, ``backquote``, ``leftbracket``…). Anything not listed here is
#: already identical in both vocabularies -- letters, ``f1``-``f12``, ``minus``,
#: ``comma``, the arrow keys -- and passes through untouched.
#:
#: Legacy spellings this app itself produced are included so a profile saved
#: before the fix is healed on the next launch rather than needing a reset.
RETROARCH_KEY_NAMES = {
    # Top-row digits. RetroArch reserves the bare digits for nothing and files
    # these under num*, while the keypad ones are keypad*.
    **{str(digit): f"num{digit}" for digit in range(10)},
    **{f"kp_{digit}": f"keypad{digit}" for digit in range(10)},
    "equal": "equals",
    "kp_equal": "kp_equals",
    "kp_add": "kp_plus",
    "kp_subtract": "kp_minus",
    "kp_decimal": "kp_period",
    "page_up": "pageup",
    "page_down": "pagedown",
    "prior": "pageup",
    "next": "pagedown",
    "delete": "del",
    "return": "enter",
    "grave": "backquote",
    "bracketleft": "leftbracket",
    "bracketright": "rightbracket",
    "apostrophe": "quote",
    "caps_lock": "capslock",
    "num_lock": "numlock",
    "print": "print_screen",
    # Modifiers. RetroArch names the left-hand one bare and prefixes the right.
    "shift_l": "shift",
    "shift_r": "rshift",
    "control_l": "ctrl",
    "control_r": "rctrl",
    "alt_l": "alt",
    "alt_r": "ralt",
    "super_l": "lsuper",
    "super_r": "rsuper",
    "meta_l": "lmeta",
    "meta_r": "rmeta",
    # Spellings written by earlier versions of this app's own capture table.
    "left shift": "shift",
    "right shift": "rshift",
    "left ctrl": "ctrl",
    "right ctrl": "rctrl",
    "left alt": "alt",
    "right alt": "ralt",
    "left super": "lsuper",
    "right super": "rsuper",
}


#: RetroArch's own stock keyboard hotkeys and the key each one takes.
#:
#: Every launch starts from RetroArch's stock input defaults (issue #759), so a
#: stock hotkey sitting on a key we also bind would still fire alongside ours:
#: pressing `m` would mute *and* cycle the shader (issue #146). Anything here
#: that collides with an OpenEmux binding is explicitly unbound. Read from the
#: same generated table as the baseline rather than typed: the typed copy had
#: fast-forward on `f6`, which is slot-decrease, and missed its real `space`.
RETROARCH_STOCK_KEYBOARD_HOTKEYS = stock_keyboard_hotkeys()


def conflicting_stock_hotkeys(overrides):
    """RetroArch hotkeys to unbind because an OpenEmux binding took their key.

    ``overrides`` is the dict from :func:`to_retroarch_overrides`, which only
    ever holds binding keys. Gamepad entries carry a ``_btn``/``_axis`` suffix
    and are skipped: a pad token like ``"6"`` is a button, not a key.

    A hotkey we write ourselves is never cleared -- our value already wins.
    """
    claimed = set()
    for key, value in overrides.items():
        if key.endswith(("_btn", "_axis", "_mbtn")):
            continue
        claimed.add(str(value).strip('"').strip().lower())
    claimed.discard("")

    cleared = {}
    for key, stock_value in RETROARCH_STOCK_KEYBOARD_HOTKEYS.items():
        if key in overrides:
            continue
        if stock_value in claimed:
            cleared[key] = '"nul"'
    return cleared


#: D-pad action -> the left-stick direction it stands in for (issue #156).
DPAD_TO_ANALOG_ACTIONS = {
    "up": "l_up",
    "down": "l_down",
    "left": "l_left",
    "right": "l_right",
}


def with_dpad_as_analog(bindings):
    """Point the D-pad at the left stick as well as at the D-pad.

    Handheld frontends offer this as a live toggle that swaps one for the
    other. RetroArch has no command for that -- its full command list has
    nothing for remaps or analog mode -- so this does the thing that *is*
    possible and is arguably better: the same press reaches both, because
    RetroArch accepts a hat token for an analog direction just as it does for
    a D-pad one.

    A direction the user bound by hand is left alone; only unbound ones are
    filled, so this never overwrites a deliberate mapping.
    """
    augmented = dict(bindings or {})
    for dpad_action, stick_action in DPAD_TO_ANALOG_ACTIONS.items():
        token = str(augmented.get(dpad_action, "") or "").strip()
        if token and not str(augmented.get(stick_action, "") or "").strip():
            augmented[stick_action] = token
    return augmented


def retroarch_key_token(value):
    """Translate one keyboard binding into the token RetroArch understands.

    Idempotent: a value already in RetroArch's vocabulary passes through, so
    this is safe to apply both at capture time and again when the runtime
    override is written.
    """
    if not value:
        return value
    return RETROARCH_KEY_NAMES.get(str(value).strip().lower(), value)


def _quote(value):
    escaped = str(value).replace('"', '\\"')
    return f'"{escaped}"'


def _is_axis_binding(value):
    if not value:
        return False
    if value[0] not in ("+", "-"):
        return False
    return value[1:].isdigit()


def _unbind(overrides, base_key, device_type):
    """Write the bind id as explicitly unbound.

    Leaving it out is not the same thing: RetroArch falls back to the pad's
    autoconfig profile for any bind id the config does not set, so an omitted
    key keeps the stock mapping alive. ``"nul"`` is how RetroArch spells "this
    is bound to nothing".
    """
    if device_type == "keyboard":
        overrides[base_key] = _quote("nul")
        return
    for suffix in ("_btn", "_axis"):
        overrides[f"{base_key}{suffix}"] = _quote("nul")


def to_retroarch_overrides(bindings, device_type, console=None, player=1):
    """Translate a binding map into RetroArch config keys for one port.

    ``player`` defaults to 1 so existing callers keep their behaviour. Ports
    other than 1 emit only the gameplay keys: the hotkeys are global, so
    writing them again from port 2+ would just clobber port 1's hotkeys.
    """
    player = int(player)
    bindings = normalize_bindings(bindings, device_type, console=console)
    allowed_actions = get_actions_for_console(console)
    overrides = {}
    for action in allowed_actions:
        if player != 1 and action in RETROARCH_GLOBAL_HOTKEY_KEYS:
            continue
        base_key = retroarch_key_for(action, player)
        bind_value = bindings.get(action, "")
        if not bind_value:
            continue

        if device_type == "keyboard":
            # Translated here as well as at capture time, so a profile saved
            # with a GTK spelling is healed without a reset (issue #144).
            overrides[base_key] = _quote(retroarch_key_token(bind_value))
            continue

        # Gamepad: infer axis or button token.
        suffix = "_axis" if _is_axis_binding(bind_value) else "_btn"
        overrides[f"{base_key}{suffix}"] = _quote(bind_value)

    # Every libretro button this port did not claim: one the console has no
    # action for (a GBA has no x/y), or one the user released by binding its
    # token to something else. RetroArch resolves a bind id as "config bind if
    # set, else autoconfig bind", so a bind id we never write keeps the pad's
    # stock mapping alive -- and one press then fires two libretro buttons
    # (issue #281). Only the gameplay ids: the hotkeys and the analog stick
    # are ours alone, and nothing autoconfigures them behind our back.
    for action in GAMEPLAY_ACTIONS_FULL:
        if bindings.get(action):
            continue
        _unbind(overrides, retroarch_key_for(action, player), device_type)

    if device_type == "gamepad":
        # The sticks are not bindable actions, but analog_dpad_mode is dead
        # without them and an analog-native console needs them to read the
        # stick at all (issue #126).
        for suffix, token in ANALOG_STICK_BINDINGS.items():
            overrides[f"input_player{player}_{suffix}_axis"] = _quote(token)

    return overrides
