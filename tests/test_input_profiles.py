import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from openemux.core.input_profiles import (
    ANALOG_DPAD_LEFT_STICK,
    apply_v4_keyboard_defaults,
    apply_v5_keyboard_defaults,
    apply_v6_keyboard_defaults,
    apply_v8_keyboard_defaults,
    ANALOG_DPAD_OFF,
    ANALOG_DPAD_RIGHT_STICK,
    DEVICE_IDS,
    EXTRA_PORT_DEVICE_IDS,
    PROFILE_VERSION,
    InputProfileManager,
    apply_v7_turbo_mode,
    clear_unreachable_gamepad_buttons,
    controller_type_core,
    controller_types_for,
    normalize_controller_type,
    default_analog_dpad_mode,
    normalize_analog_dpad_mode,
    normalize_turbo_settings,
    TURBO_MODES,
    player_for_device,
)


class InputProfilesTests(unittest.TestCase):
    def test_load_profile_creates_default_when_missing(self):
        with TemporaryDirectory() as tmp_dir:
            manager = InputProfileManager(tmp_dir)
            profile = manager.load_profile("FC")

        self.assertEqual(profile["console"], "FC")
        self.assertIn("keyboard", profile["devices"])
        self.assertIn("gamepad_p1", profile["devices"])

    def test_save_profile_normalizes_and_persists(self):
        with TemporaryDirectory() as tmp_dir:
            manager = InputProfileManager(tmp_dir)
            saved = manager.save_profile(
                "snes",
                {
                    "active_device": "keyboard",
                    "devices": {
                        "keyboard": {
                            "type": "keyboard",
                            "bindings": {"a": "Z", "start": "ENTER"},
                        }
                    },
                },
            )
            loaded = manager.load_profile("SFC")

        self.assertEqual(saved["console"], "SFC")
        self.assertEqual(loaded["devices"]["keyboard"]["bindings"]["a"], "z")
        self.assertEqual(loaded["devices"]["keyboard"]["bindings"]["start"], "enter")

    def test_profile_actions_are_console_specific(self):
        with TemporaryDirectory() as tmp_dir:
            manager = InputProfileManager(tmp_dir)
            gba = manager.load_profile("GBA")
            sfc = manager.load_profile("SFC")

        gba_keys = set(gba["devices"]["keyboard"]["bindings"].keys())
        sfc_keys = set(sfc["devices"]["keyboard"]["bindings"].keys())
        self.assertNotIn("x", gba_keys)
        self.assertNotIn("y", gba_keys)
        self.assertIn("x", sfc_keys)
        self.assertIn("y", sfc_keys)

    # ----- multi-port -------------------------------------------------
    def test_default_profile_has_all_four_ports(self):
        with TemporaryDirectory() as tmp_dir:
            profile = InputProfileManager(tmp_dir).load_profile("SFC")

        self.assertEqual(sorted(profile["devices"]), sorted(DEVICE_IDS))
        self.assertTrue(profile["devices"]["keyboard"]["enabled"])
        self.assertTrue(profile["devices"]["gamepad_p1"]["enabled"])
        for device_id in EXTRA_PORT_DEVICE_IDS:
            self.assertFalse(profile["devices"][device_id]["enabled"])
            self.assertEqual(profile["devices"][device_id]["type"], "gamepad")

    def test_player_for_device(self):
        self.assertEqual(player_for_device("keyboard"), 1)
        self.assertEqual(player_for_device("gamepad_p1"), 1)
        self.assertEqual(player_for_device("gamepad_p2"), 2)
        self.assertEqual(player_for_device("gamepad_p4"), 4)
        self.assertEqual(player_for_device("nonsense"), 1)

    def test_legacy_v1_profile_still_loads(self):
        legacy = {
            "version": 1,
            "console": "SFC",
            "active_device": "gamepad_p1",
            "devices": {
                "keyboard": {"type": "keyboard", "bindings": {"a": "z"}},
                "gamepad_p1": {"type": "gamepad", "bindings": {"a": "4"}},
            },
        }
        with TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "SFC.config"
            path.write_text(json.dumps(legacy), encoding="utf-8")
            profile = InputProfileManager(tmp_dir).load_profile("SFC")

        # Existing choices survive the migration...
        self.assertEqual(profile["active_device"], "gamepad_p1")
        self.assertEqual(profile["devices"]["keyboard"]["bindings"]["a"], "z")
        self.assertEqual(profile["devices"]["gamepad_p1"]["bindings"]["a"], "4")
        # ...and the new ports appear, disabled by default.
        for device_id in EXTRA_PORT_DEVICE_IDS:
            self.assertIn(device_id, profile["devices"])
            self.assertFalse(profile["devices"][device_id]["enabled"])

    def test_extra_ports_round_trip_through_save_and_load(self):
        with TemporaryDirectory() as tmp_dir:
            manager = InputProfileManager(tmp_dir)
            profile = manager.load_profile("SFC")
            for index, device_id in enumerate(EXTRA_PORT_DEVICE_IDS, start=2):
                profile["devices"][device_id]["enabled"] = True
                profile["devices"][device_id]["bindings"]["a"] = str(index)
            manager.save_profile("SFC", profile)
            reloaded = manager.load_profile("SFC")

        for index, device_id in enumerate(EXTRA_PORT_DEVICE_IDS, start=2):
            self.assertTrue(reloaded["devices"][device_id]["enabled"])
            self.assertEqual(reloaded["devices"][device_id]["bindings"]["a"], str(index))

    def test_active_device_cannot_be_an_extra_port(self):
        with TemporaryDirectory() as tmp_dir:
            manager = InputProfileManager(tmp_dir)
            saved = manager.save_profile("SFC", {"active_device": "gamepad_p3", "devices": {}})

        self.assertEqual(saved["active_device"], "keyboard")


class TurboSettingsTests(unittest.TestCase):
    """Turbo timing (issue #72): normalized, clamped, per console."""

    def test_defaults(self):
        self.assertEqual(
            normalize_turbo_settings(None),
            {"period": 6, "duty_cycle": 3, "mode": 0},
        )

    def test_clamping_and_garbage(self):
        settings = normalize_turbo_settings(
            {"period": 999, "duty_cycle": -4, "mode": "x"}
        )
        self.assertEqual(settings["period"], 120)
        self.assertEqual(settings["duty_cycle"], 1)
        self.assertEqual(settings["mode"], 0)

    def test_duty_cycle_never_reaches_the_period(self):
        settings = normalize_turbo_settings({"period": 4, "duty_cycle": 10})
        self.assertEqual(settings["duty_cycle"], 3)

    def test_every_retroarch_mode_is_offered(self):
        # Issue 1437: RetroArch numbers Classic, Classic Toggle, Single Button
        # Toggle and Single Button Hold 0-3; the last could not be picked.
        self.assertEqual(TURBO_MODES, (0, 1, 2, 3))
        self.assertEqual(normalize_turbo_settings({"mode": 3})["mode"], 3)
        self.assertEqual(normalize_turbo_settings({"mode": 9})["mode"], 3)

    def test_round_trip_through_the_profile(self):
        with TemporaryDirectory() as tmp_dir:
            manager = InputProfileManager(tmp_dir)
            manager.set_turbo_settings("FC", {"period": 10, "duty_cycle": 5, "mode": 1})
            again = InputProfileManager(tmp_dir)
            self.assertEqual(
                again.get_turbo_settings("FC"),
                {"period": 10, "duty_cycle": 5, "mode": 1},
            )


class TurboBindingTests(unittest.TestCase):
    """The turbo modifier is an optional binding: never auto-filled."""

    def test_turbo_stays_unbound_on_every_pad(self):
        # Issue #72: an accidental turbo modifier on a pad would corrupt
        # normal play, and there is no spare button for it. The keyboard has
        # a dedicated key since issue #146.
        with TemporaryDirectory() as tmp_dir:
            manager = InputProfileManager(tmp_dir)
            profile = manager.load_profile("FC")
        for device_id, device in profile["devices"].items():
            if device["type"] == "keyboard":
                self.assertEqual(device["bindings"].get("turbo"), "t")
                continue
            self.assertEqual(device["bindings"].get("turbo", ""), "", device_id)

    def test_a_bound_turbo_survives_normalization(self):
        with TemporaryDirectory() as tmp_dir:
            manager = InputProfileManager(tmp_dir)
            profile = manager.load_profile("FC")
            profile["devices"]["gamepad_p1"]["bindings"]["turbo"] = "9"
            saved = manager.save_profile("FC", profile)
        self.assertEqual(saved["devices"]["gamepad_p1"]["bindings"]["turbo"], "9")


class AnalogDpadModeTests(unittest.TestCase):
    """The stick folded onto the D-pad (issue #71), per console."""

    def test_digital_consoles_default_to_the_left_stick(self):
        for console in ("FC", "SFC", "GB", "MD"):
            self.assertEqual(default_analog_dpad_mode(console), ANALOG_DPAD_LEFT_STICK)

    def test_analog_native_consoles_default_off(self):
        # Folding the stick onto the D-pad would steal it from the game.
        for console in ("N64", "PS", "PSP", "GC", "SATURN"):
            self.assertEqual(default_analog_dpad_mode(console), ANALOG_DPAD_OFF)

    def test_normalization_rejects_garbage(self):
        self.assertEqual(normalize_analog_dpad_mode(2, "SFC"), ANALOG_DPAD_RIGHT_STICK)
        self.assertEqual(normalize_analog_dpad_mode("1", "SFC"), ANALOG_DPAD_LEFT_STICK)
        self.assertEqual(normalize_analog_dpad_mode(9, "SFC"), ANALOG_DPAD_LEFT_STICK)
        self.assertEqual(normalize_analog_dpad_mode("x", "N64"), ANALOG_DPAD_OFF)

    def test_mode_round_trips_through_the_profile(self):
        with TemporaryDirectory() as tmp_dir:
            manager = InputProfileManager(tmp_dir)
            self.assertEqual(manager.get_analog_dpad_mode("SFC"), ANALOG_DPAD_LEFT_STICK)
            manager.set_analog_dpad_mode("SFC", ANALOG_DPAD_OFF)
            self.assertEqual(manager.get_analog_dpad_mode("SFC"), ANALOG_DPAD_OFF)
            # And survives a fresh manager (i.e. it is in the file).
            again = InputProfileManager(tmp_dir)
            self.assertEqual(again.get_analog_dpad_mode("SFC"), ANALOG_DPAD_OFF)

    def test_legacy_profile_without_the_key_gets_the_console_default(self):
        with TemporaryDirectory() as tmp_dir:
            manager = InputProfileManager(tmp_dir)
            path = Path(tmp_dir) / "SFC.config"
            path.write_text(json.dumps({"console": "SFC", "devices": {}}), encoding="utf-8")
            self.assertEqual(manager.get_analog_dpad_mode("SFC"), ANALOG_DPAD_LEFT_STICK)


class ProfileSettingsSurviveBindingSavesTests(unittest.TestCase):
    """Issue #126: the settings written by their own rows must not be lost.

    ``analog_dpad_mode`` and ``turbo`` are persisted the moment their row
    changes, while bindings are persisted by the Save button. Saving from a
    snapshot taken before the row changed silently reverted it -- change the
    stick row, press Save, lose the choice. Preferences now re-reads first,
    which is the flow these exercise.
    """

    def test_analog_mode_survives_a_later_binding_save(self):
        with TemporaryDirectory() as tmp_dir:
            manager = InputProfileManager(tmp_dir)
            manager.set_analog_dpad_mode("SFC", ANALOG_DPAD_RIGHT_STICK)

            profile = manager.load_profile("SFC")
            profile["devices"]["gamepad_p1"]["bindings"]["a"] = "1"
            manager.save_profile("SFC", profile)

            reloaded = InputProfileManager(tmp_dir)
            self.assertEqual(
                reloaded.get_analog_dpad_mode("SFC"), ANALOG_DPAD_RIGHT_STICK
            )
            self.assertEqual(
                reloaded.load_profile("SFC")["devices"]["gamepad_p1"]["bindings"]["a"],
                "1",
            )

    def test_turbo_settings_survive_a_later_binding_save(self):
        with TemporaryDirectory() as tmp_dir:
            manager = InputProfileManager(tmp_dir)
            manager.set_turbo_settings("SFC", {"period": 10, "duty_cycle": 4, "mode": 1})

            profile = manager.load_profile("SFC")
            profile["devices"]["gamepad_p1"]["bindings"]["b"] = "0"
            manager.save_profile("SFC", profile)

            self.assertEqual(
                InputProfileManager(tmp_dir).get_turbo_settings("SFC"),
                {"period": 10, "duty_cycle": 4, "mode": 1},
            )


class ControllerTypeTests(unittest.TestCase):
    """Issue #151: what the core is told is plugged into the port.

    The ids come from loading each core and reading the controller info it
    publishes, so they are the core's own, not derived from libretro's
    subclass formula.
    """

    def test_only_consoles_with_a_real_choice_offer_one(self):
        self.assertTrue(controller_types_for("PS"))
        self.assertTrue(controller_types_for("MD"))
        # mupen64plus_next publishes exactly one type, so there is nothing
        # to pick -- which is why this is not the Super Mario 64 fix.
        self.assertEqual(controller_types_for("N64"), ())
        self.assertEqual(controller_types_for("GB"), ())

    def test_playstation_offers_dualshock(self):
        ids = dict(controller_types_for("PS"))
        self.assertEqual(ids[517], "DualShock")
        self.assertEqual(ids[1], "Standard")

    def test_mega_drive_offers_the_six_button_pad(self):
        ids = dict(controller_types_for("MD"))
        self.assertEqual(ids[513], "MD Joypad 6 Button")

    def test_unset_means_the_cores_own_default(self):
        self.assertIsNone(normalize_controller_type(None, "PS"))
        self.assertIsNone(normalize_controller_type("", "PS"))

    def test_an_id_the_console_does_not_offer_is_refused(self):
        self.assertIsNone(normalize_controller_type(513, "PS"))
        self.assertIsNone(normalize_controller_type(517, "N64"))
        self.assertIsNone(normalize_controller_type("nonsense", "PS"))

    def test_a_valid_id_survives_as_an_int(self):
        self.assertEqual(normalize_controller_type("517", "PS"), 517)
        self.assertEqual(normalize_controller_type(517, "PS"), 517)

    def test_it_round_trips_through_the_profile(self):
        with TemporaryDirectory() as tmp_dir:
            manager = InputProfileManager(tmp_dir)
            self.assertIsNone(manager.get_controller_type("PS"))
            manager.set_controller_type("PS", 517)
            self.assertEqual(InputProfileManager(tmp_dir).get_controller_type("PS"), 517)

    def test_a_console_without_choices_never_stores_one(self):
        with TemporaryDirectory() as tmp_dir:
            manager = InputProfileManager(tmp_dir)
            manager.set_controller_type("N64", 517)
            self.assertIsNone(manager.get_controller_type("N64"))


class ControllerTypeCoreTests(unittest.TestCase):
    """Issue 1526: which core a controller type is handed to, and its name.

    The ids are each core's own, so only the cores they were read from get
    one, under the ``library_name`` RetroArch files their remap file under.
    """

    def test_every_console_with_a_choice_but_the_wii_names_its_cores(self):
        from openemux.core.input_profiles import CONSOLE_CONTROLLER_TYPES, CONTROLLER_TYPE_CORES

        self.assertEqual(set(CONTROLLER_TYPE_CORES), set(CONSOLE_CONTROLLER_TYPES) - {"WII"})
        for console, cores in CONTROLLER_TYPE_CORES.items():
            offered = {ident for ident, _label in controller_types_for(console)}
            for _name, ids in cores.values():
                # A core never takes an id the picker does not offer.
                self.assertLessEqual(ids, offered, console)

    def test_the_default_cores_get_their_library_name(self):
        self.assertEqual(controller_type_core("PS", "mednafen_psx_libretro.so", 517), "Beetle PSX")
        self.assertEqual(controller_type_core("PS", "mednafen_psx_hw_libretro.so", 517), "Beetle PSX HW")
        self.assertEqual(controller_type_core("PS", "pcsx_rearmed_libretro.so", 517), "PCSX-ReARMed")
        self.assertEqual(controller_type_core("MD", "genesis_plus_gx_libretro.so", 513), "Genesis Plus GX")
        self.assertEqual(controller_type_core("SFC", "snes9x_libretro.so", 257), "Snes9x")
        self.assertEqual(controller_type_core("SFC", "bsnes_libretro.so", 2), "bsnes")

    def test_a_windows_or_mac_core_or_a_full_path_is_the_same_core(self):
        self.assertEqual(controller_type_core("PS", "mednafen_psx_libretro.dll", 517), "Beetle PSX")
        self.assertEqual(controller_type_core("PS", "mednafen_psx_libretro.dylib", 517), "Beetle PSX")
        self.assertEqual(
            controller_type_core("PS", Path("/cores/pcsx_rearmed_libretro.so"), 261), "PCSX-ReARMed"
        )
        self.assertEqual(controller_type_core("PS", "pcsx_rearmed", 261), "PCSX-ReARMed")

    def test_a_core_whose_ids_were_not_read_gets_none(self):
        # SwanStation's 517 is an analog joystick, not the DualShock.
        self.assertIsNone(controller_type_core("PS", "swanstation_libretro.so", 517))
        # PicoDrive publishes no controller list at all.
        self.assertIsNone(controller_type_core("MD", "picodrive_libretro.so", 513))

    def test_an_id_the_core_does_not_publish_gets_none(self):
        # bsnes has no multitap.
        self.assertIsNone(controller_type_core("SFC", "bsnes_libretro.so", 257))

    def test_no_core_or_a_console_without_choices_gets_none(self):
        self.assertIsNone(controller_type_core("PS", None, 517))
        self.assertIsNone(controller_type_core("PS", "", 517))
        self.assertIsNone(controller_type_core("GBA", "mgba_libretro.so", 1))
        self.assertIsNone(controller_type_core("WII", "dolphin_libretro.so", 769))


class V4KeyboardDefaultsMigrationTests(unittest.TestCase):
    """Issue #146: the new keyboard defaults have to reach existing profiles.

    All five actions are in OPTIONAL_ACTIONS, which normalize_bindings skips
    by design, and first_boot already wrote a .config for every console -- so
    a new default alone reaches nobody who has already run the app.
    """

    def _v3_profile(self, keyboard_bindings):
        return {
            "version": 3,
            "console": "SFC",
            "active_device": "keyboard",
            "devices": {
                "keyboard": {
                    "type": "keyboard",
                    "enabled": True,
                    "bindings": keyboard_bindings,
                }
            },
        }

    def _load(self, tmp_dir, profile):
        path = Path(tmp_dir) / "SFC.config"
        path.write_text(json.dumps(profile), encoding="utf-8")
        return InputProfileManager(tmp_dir).load_profile("SFC"), path

    def test_unbound_actions_are_filled(self):
        with TemporaryDirectory() as tmp_dir:
            profile, _path = self._load(
                tmp_dir, self._v3_profile({"a": "z", "audio_mute": "f9"})
            )
            bindings = profile["devices"]["keyboard"]["bindings"]
            self.assertEqual(bindings["reset_game"], "f10")
            self.assertEqual(bindings["turbo"], "t")
            self.assertEqual(bindings["state_slot_increase"], "pageup")
            self.assertEqual(bindings["state_slot_decrease"], "pagedown")

    def test_the_superseded_mute_default_is_replaced(self):
        # f9 was what the app put there, not a choice anyone made.
        with TemporaryDirectory() as tmp_dir:
            profile, _path = self._load(tmp_dir, self._v3_profile({"audio_mute": "f9"}))
            self.assertEqual(
                profile["devices"]["keyboard"]["bindings"]["audio_mute"], "m"
            )

    def test_an_empty_reset_skips_f10_when_another_action_holds_it(self):
        # No modifier on a keyboard: both would fire on one key (issue 1106).
        with TemporaryDirectory() as tmp_dir:
            profile, _path = self._load(
                tmp_dir, self._v3_profile({"audio_mute": "F10", "reset_game": ""})
            )
            bindings = profile["devices"]["keyboard"]["bindings"]
            self.assertEqual(bindings["audio_mute"], "f10")
            self.assertEqual(bindings["reset_game"], "")

    def test_a_deliberate_binding_is_left_alone(self):
        with TemporaryDirectory() as tmp_dir:
            profile, _path = self._load(
                tmp_dir,
                self._v3_profile({"audio_mute": "f10", "reset_game": "backspace"}),
            )
            bindings = profile["devices"]["keyboard"]["bindings"]
            self.assertEqual(bindings["audio_mute"], "f10")
            self.assertEqual(bindings["reset_game"], "backspace")

    def test_it_is_persisted_at_the_new_version(self):
        with TemporaryDirectory() as tmp_dir:
            _profile, path = self._load(tmp_dir, self._v3_profile({"a": "z"}))
            stored = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(stored["version"], PROFILE_VERSION)
            self.assertEqual(
                stored["devices"]["keyboard"]["bindings"]["reset_game"], "f10"
            )

    def test_it_does_not_run_twice(self):
        # Once migrated, clearing a binding must stick.
        with TemporaryDirectory() as tmp_dir:
            manager = InputProfileManager(tmp_dir)
            profile = manager.load_profile("SFC")
            profile["devices"]["keyboard"]["bindings"]["reset_game"] = ""
            manager.save_profile("SFC", profile)
            again = InputProfileManager(tmp_dir).load_profile("SFC")
            self.assertEqual(
                again["devices"]["keyboard"]["bindings"]["reset_game"], ""
            )

    def test_the_superseded_hotkey_modifier_is_cleared(self):
        # "right shift" is not a name RetroArch resolves, so hotkeys have
        # always fired directly. Translating it (issue #144) would otherwise
        # start demanding a modifier for every hotkey on existing profiles.
        with TemporaryDirectory() as tmp_dir:
            profile, _path = self._load(
                tmp_dir, self._v3_profile({"enable_hotkey": "right shift"})
            )
            self.assertEqual(
                profile["devices"]["keyboard"]["bindings"]["enable_hotkey"], ""
            )

    def test_a_deliberate_hotkey_modifier_survives(self):
        with TemporaryDirectory() as tmp_dir:
            profile, _path = self._load(
                tmp_dir, self._v3_profile({"enable_hotkey": "f12"})
            )
            self.assertEqual(
                profile["devices"]["keyboard"]["bindings"]["enable_hotkey"], "f12"
            )

    def test_the_pad_keeps_its_modifier(self):
        with TemporaryDirectory() as tmp_dir:
            profile, _path = self._load(tmp_dir, self._v3_profile({"a": "z"}))
            self.assertEqual(
                profile["devices"]["gamepad_p1"]["bindings"]["enable_hotkey"], "6"
            )

    def test_the_pad_is_not_touched(self):
        with TemporaryDirectory() as tmp_dir:
            profile, _path = self._load(tmp_dir, self._v3_profile({"a": "z"}))
            pad = profile["devices"]["gamepad_p1"]["bindings"]
            for action in ("reset_game", "turbo", "audio_mute",
                           "state_slot_increase", "state_slot_decrease"):
                self.assertEqual(pad.get(action, ""), "", action)


class V5KeyboardDefaultsMigrationTests(unittest.TestCase):
    """Issue #153/#158: the new hotkeys and stick keys reach old profiles."""

    def _v4_profile(self, keyboard_bindings, console="PS"):
        return {
            "version": 4,
            "console": console,
            "active_device": "keyboard",
            "devices": {
                "keyboard": {
                    "type": "keyboard",
                    "enabled": True,
                    "bindings": keyboard_bindings,
                }
            },
        }

    def _load(self, tmp_dir, profile, console="PS"):
        path = Path(tmp_dir) / f"{console}.config"
        path.write_text(json.dumps(profile), encoding="utf-8")
        return InputProfileManager(tmp_dir).load_profile(console)

    def test_the_new_hotkeys_are_filled(self):
        with TemporaryDirectory() as tmp_dir:
            bindings = self._load(tmp_dir, self._v4_profile({"a": "z"}))[
                "devices"
            ]["keyboard"]["bindings"]
            self.assertEqual(bindings["rewind"], "w")
            self.assertEqual(bindings["pause_toggle"], "p")
            self.assertEqual(bindings["screenshot"], "f8")
            self.assertEqual(bindings["disk_next"], "n")
            self.assertEqual(bindings["disk_prev"], "b")
            self.assertEqual(bindings["disk_eject_toggle"], "f9")

    def test_the_stick_keys_are_filled_on_an_analog_console(self):
        with TemporaryDirectory() as tmp_dir:
            bindings = self._load(tmp_dir, self._v4_profile({"a": "z"}))[
                "devices"
            ]["keyboard"]["bindings"]
            self.assertEqual(bindings["l_up"], "i")
            self.assertEqual(bindings["l_left"], "j")

    def test_a_digital_console_gets_no_stick_keys(self):
        with TemporaryDirectory() as tmp_dir:
            bindings = self._load(
                tmp_dir, self._v4_profile({"a": "z"}, console="SFC"), console="SFC"
            )["devices"]["keyboard"]["bindings"]
            self.assertNotIn("l_up", bindings)

    def test_a_deliberate_binding_is_left_alone(self):
        with TemporaryDirectory() as tmp_dir:
            bindings = self._load(
                tmp_dir, self._v4_profile({"rewind": "f12", "disk_next": "y"})
            )["devices"]["keyboard"]["bindings"]
            self.assertEqual(bindings["rewind"], "f12")
            self.assertEqual(bindings["disk_next"], "y")

    def test_it_does_not_run_twice(self):
        with TemporaryDirectory() as tmp_dir:
            manager = InputProfileManager(tmp_dir)
            profile = manager.load_profile("PS")
            profile["devices"]["keyboard"]["bindings"]["rewind"] = ""
            manager.save_profile("PS", profile)
            again = InputProfileManager(tmp_dir).load_profile("PS")
            self.assertEqual(again["devices"]["keyboard"]["bindings"]["rewind"], "")

    def test_the_pad_gets_none_of_them(self):
        with TemporaryDirectory() as tmp_dir:
            pad = self._load(tmp_dir, self._v4_profile({"a": "z"}))["devices"][
                "gamepad_p1"
            ]["bindings"]
            for action in ("rewind", "pause_toggle", "disk_next", "l_up"):
                self.assertEqual(pad.get(action, ""), "", action)


class V7TurboModeMigrationTests(unittest.TestCase):
    """Issue 1437: saved turbo modes move to RetroArch's numbering."""

    def _load(self, tmp_dir, mode, version=6, console="FC"):
        path = Path(tmp_dir) / f"{console}.config"
        profile = {"version": version, "console": console,
                   "turbo": {"period": 8, "duty_cycle": 4, "mode": mode}}
        path.write_text(json.dumps(profile), encoding="utf-8")
        loaded = InputProfileManager(tmp_dir).load_profile(console)
        return loaded, json.loads(path.read_text(encoding="utf-8"))

    def test_old_single_button_toggle_becomes_2(self):
        with TemporaryDirectory() as tmp_dir:
            loaded, stored = self._load(tmp_dir, 1)
            self.assertEqual(loaded["turbo"], {"period": 8, "duty_cycle": 4, "mode": 2})
            self.assertEqual(stored["turbo"]["mode"], 2)
            self.assertEqual(stored["version"], PROFILE_VERSION)

    def test_old_single_button_hold_becomes_3(self):
        with TemporaryDirectory() as tmp_dir:
            loaded, _stored = self._load(tmp_dir, 2)
            self.assertEqual(loaded["turbo"]["mode"], 3)

    def test_classic_stays_classic(self):
        with TemporaryDirectory() as tmp_dir:
            loaded, _stored = self._load(tmp_dir, 0)
            self.assertEqual(loaded["turbo"]["mode"], 0)

    def test_it_runs_once(self):
        # Loaded again at version 7, a 2 is the user's Single Button Toggle.
        with TemporaryDirectory() as tmp_dir:
            self._load(tmp_dir, 1)
            again = InputProfileManager(tmp_dir).load_profile("FC")
            self.assertEqual(again["turbo"]["mode"], 2)

    def test_a_current_profile_is_left_alone(self):
        with TemporaryDirectory() as tmp_dir:
            loaded, _stored = self._load(tmp_dir, 1, version=PROFILE_VERSION)
            self.assertEqual(loaded["turbo"]["mode"], 1)

    def test_garbage_is_left_to_the_normalizer(self):
        self.assertIsNone(apply_v7_turbo_mode(None))
        self.assertEqual(apply_v7_turbo_mode({"mode": "x"}), {"mode": "x"})
        self.assertEqual(apply_v7_turbo_mode({}), {})
        self.assertEqual(apply_v7_turbo_mode({"mode": 5}), {"mode": 5})
        with TemporaryDirectory() as tmp_dir:
            loaded, _stored = self._load(tmp_dir, "x")
            self.assertEqual(loaded["turbo"]["mode"], 0)


class V6KeyboardDefaultsMigrationTests(unittest.TestCase):
    """Issue 1106: reset moves from `r` to `f10` on existing profiles."""

    def _v5_profile(self, keyboard_bindings, console="SFC"):
        return {
            "version": 5,
            "console": console,
            "active_device": "keyboard",
            "devices": {
                "keyboard": {
                    "type": "keyboard",
                    "enabled": True,
                    "bindings": keyboard_bindings,
                },
                "gamepad_p1": {
                    "type": "gamepad",
                    "enabled": True,
                    "bindings": {"reset_game": "r"},
                },
            },
        }

    def _load(self, tmp_dir, profile, console="SFC"):
        path = Path(tmp_dir) / f"{console}.config"
        path.write_text(json.dumps(profile), encoding="utf-8")
        loaded = InputProfileManager(tmp_dir).load_profile(console)
        return loaded, path

    def _keyboard(self, profile):
        return profile["devices"]["keyboard"]["bindings"]

    def test_the_old_default_moves_to_f10(self):
        with TemporaryDirectory() as tmp_dir:
            profile, _path = self._load(tmp_dir, self._v5_profile({"reset_game": "r"}))
            self.assertEqual(self._keyboard(profile)["reset_game"], "f10")

    def test_the_old_default_matches_whatever_its_case(self):
        with TemporaryDirectory() as tmp_dir:
            profile, _path = self._load(tmp_dir, self._v5_profile({"reset_game": " R "}))
            self.assertEqual(self._keyboard(profile)["reset_game"], "f10")

    def test_it_is_persisted_at_the_current_version(self):
        with TemporaryDirectory() as tmp_dir:
            _profile, path = self._load(tmp_dir, self._v5_profile({"reset_game": "r"}))
            stored = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(stored["version"], PROFILE_VERSION)
            self.assertEqual(
                stored["devices"]["keyboard"]["bindings"]["reset_game"], "f10"
            )

    def test_a_key_the_user_picked_stays(self):
        with TemporaryDirectory() as tmp_dir:
            profile, _path = self._load(
                tmp_dir, self._v5_profile({"reset_game": "backspace"})
            )
            self.assertEqual(self._keyboard(profile)["reset_game"], "backspace")

    def test_a_released_reset_stays_released(self):
        with TemporaryDirectory() as tmp_dir:
            profile, _path = self._load(tmp_dir, self._v5_profile({"reset_game": ""}))
            self.assertEqual(self._keyboard(profile)["reset_game"], "")

    def test_r_stays_when_f10_already_does_something_else(self):
        # No modifier on a keyboard: both actions would fire on one key.
        with TemporaryDirectory() as tmp_dir:
            profile, _path = self._load(
                tmp_dir,
                self._v5_profile({"reset_game": "r", "audio_mute": "F10", "turbo": None}),
            )
            bindings = self._keyboard(profile)
            self.assertEqual(bindings["reset_game"], "r")
            self.assertEqual(bindings["audio_mute"], "f10")

    def test_the_pad_is_not_touched(self):
        with TemporaryDirectory() as tmp_dir:
            profile, _path = self._load(tmp_dir, self._v5_profile({"reset_game": "r"}))
            pad = profile["devices"]["gamepad_p1"]["bindings"]
            # Exactly what the same pad gets with the v6 step already behind it.
            at_v6 = self._v5_profile({"reset_game": "r"})
            at_v6["version"] = 6
            unchanged, _path = self._load(tmp_dir, at_v6)
            self.assertEqual(pad, unchanged["devices"]["gamepad_p1"]["bindings"])

    def test_choosing_r_again_sticks(self):
        with TemporaryDirectory() as tmp_dir:
            manager = InputProfileManager(tmp_dir)
            profile = manager.load_profile("SFC")
            self.assertEqual(self._keyboard(profile)["reset_game"], "f10")
            profile["devices"]["keyboard"]["bindings"]["reset_game"] = "r"
            manager.save_profile("SFC", profile)
            again = InputProfileManager(tmp_dir).load_profile("SFC")
            self.assertEqual(self._keyboard(again)["reset_game"], "r")

    def test_bindings_that_are_not_a_mapping_are_tolerated(self):
        self.assertEqual(apply_v6_keyboard_defaults(None, {"reset_game": "f10"}), {})


class UnreachableGamepadButtonMigrationTests(unittest.TestCase):
    """Issue #124: repair profiles pinned to pad buttons that do not exist."""

    def _v2_profile(self):
        return {
            "version": 2,
            "console": "SFC",
            "active_device": "gamepad_p1",
            "devices": {
                "gamepad_p1": {
                    "type": "gamepad",
                    "enabled": True,
                    "bindings": {
                        "a": "0",
                        "select": "6",
                        "enable_hotkey": "14",
                        "save_state": "11",
                        "load_state": "12",
                        "fast_forward_toggle": "13",
                        "fullscreen_toggle": "15",
                        "l2": "+2",
                        "up": "h0up",
                    },
                }
            },
        }

    def test_v2_hotkeys_are_replaced_by_reachable_defaults(self):
        with TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "SFC.config"
            path.write_text(json.dumps(self._v2_profile()), encoding="utf-8")
            manager = InputProfileManager(tmp_dir)
            profile = manager.load_profile("SFC")

            bindings = profile["devices"]["gamepad_p1"]["bindings"]
            self.assertEqual(bindings["enable_hotkey"], "6")
            self.assertEqual(bindings["save_state"], "2")
            self.assertEqual(bindings["load_state"], "3")
            self.assertEqual(bindings["fullscreen_toggle"], "4")
            self.assertEqual(bindings["fast_forward_toggle"], "5")

    def test_migration_is_persisted_at_the_new_version(self):
        with TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "SFC.config"
            path.write_text(json.dumps(self._v2_profile()), encoding="utf-8")
            InputProfileManager(tmp_dir).load_profile("SFC")

            # load_profile re-saves when normalization changed anything, so the
            # repair survives without the user resetting anything.
            stored = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(stored["version"], PROFILE_VERSION)
            self.assertEqual(
                stored["devices"]["gamepad_p1"]["bindings"]["enable_hotkey"], "6"
            )

    def test_reachable_and_non_button_bindings_are_left_alone(self):
        with TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "SFC.config"
            path.write_text(json.dumps(self._v2_profile()), encoding="utf-8")
            bindings = InputProfileManager(tmp_dir).load_profile("SFC")[
                "devices"
            ]["gamepad_p1"]["bindings"]
            self.assertEqual(bindings["a"], "0")
            self.assertEqual(bindings["select"], "6")
            # SFC has no L2, so the axis token is exercised on the helper
            # directly below; here the hat proves non-button tokens survive.
            self.assertEqual(bindings["up"], "h0up")

    def test_a_current_profile_is_not_migrated_again(self):
        with TemporaryDirectory() as tmp_dir:
            manager = InputProfileManager(tmp_dir)
            manager.load_profile("SFC")
            profile = manager.load_profile("SFC")
            profile["devices"]["gamepad_p1"]["bindings"]["save_state"] = "11"
            saved = manager.save_profile("SFC", profile)
            # Already at PROFILE_VERSION: a deliberate choice is the user's.
            self.assertEqual(
                saved["devices"]["gamepad_p1"]["bindings"]["save_state"], "11"
            )

    def test_helper_only_drops_out_of_range_button_indices(self):
        cleared = clear_unreachable_gamepad_buttons(
            {"a": "10", "b": "11", "l2": "+2", "up": "h0up", "x": ""}
        )
        self.assertEqual(cleared["a"], "10")
        # Dropped, not blanked: an action present with an empty value now
        # means the user released it, and normalize_bindings would leave it
        # unbound instead of repairing it (issue #281).
        self.assertNotIn("b", cleared)
        self.assertEqual(cleared["l2"], "+2")
        self.assertEqual(cleared["up"], "h0up")


class AProfileSavedBeforeItsConsoleGainedButtonsTests(unittest.TestCase):
    """Issue 816: the consoles whose list was short of what their core reads.

    first_boot writes a profile for every console, so everybody who has run
    the app has a Mega Drive profile with no X and no Y in it. Loading it has
    to hand those two their buttons, on the keyboard and on every pad, or the
    fix reaches only fresh installs.
    """

    def _saved_without(self, manager, console, actions):
        profile = manager.default_profile(console)
        for device in profile["devices"].values():
            for action in actions:
                device["bindings"].pop(action, None)
        manager.ensure_dir()
        manager.profile_path(console).write_text(json.dumps(profile), encoding="utf-8")

    def test_the_mega_drive_gains_x_and_y_on_every_device(self):
        with TemporaryDirectory() as tmp_dir:
            manager = InputProfileManager(tmp_dir)
            self._saved_without(manager, "MD", ("x", "y"))
            profile = manager.load_profile("MD")
            on_disk = json.loads(manager.profile_path("MD").read_text(encoding="utf-8"))
        self.assertEqual(profile["devices"]["keyboard"]["bindings"]["x"], "s")
        self.assertEqual(profile["devices"]["keyboard"]["bindings"]["y"], "c")
        for device_id in ("gamepad_p1", "gamepad_p2", "gamepad_p3", "gamepad_p4"):
            bindings = profile["devices"][device_id]["bindings"]
            self.assertEqual((bindings["x"], bindings["y"]), ("2", "3"), device_id)
        # And it is written back, so the next launch reads it filled.
        self.assertEqual(on_disk["devices"]["gamepad_p1"]["bindings"]["x"], "2")

    def test_the_nintendo_64_gains_z_and_its_c_buttons_wait_to_be_bound(self):
        with TemporaryDirectory() as tmp_dir:
            manager = InputProfileManager(tmp_dir)
            self._saved_without(manager, "N64", ("l2", "r_up", "r_down", "r_left", "r_right"))
            profile = manager.load_profile("N64")
        keyboard = profile["devices"]["keyboard"]["bindings"]
        self.assertEqual(keyboard["l2"], "e")
        self.assertEqual(profile["devices"]["gamepad_p1"]["bindings"]["l2"], "+2")
        for action in ("r_up", "r_down", "r_left", "r_right"):
            self.assertEqual(keyboard[action], "")

    def test_a_binding_the_user_made_is_left_alone(self):
        with TemporaryDirectory() as tmp_dir:
            manager = InputProfileManager(tmp_dir)
            profile = manager.default_profile("PS")
            for device in profile["devices"].values():
                device["bindings"].pop("l2", None)
                device["bindings"].pop("r2", None)
            profile["devices"]["keyboard"]["bindings"]["a"] = "e"  # L2's default key
            manager.ensure_dir()
            manager.profile_path("PS").write_text(json.dumps(profile), encoding="utf-8")
            loaded = manager.load_profile("PS")["devices"]["keyboard"]["bindings"]
        self.assertEqual(loaded["a"], "e")
        self.assertNotIn(loaded["l2"], ("", "e"))
        self.assertEqual(loaded["r2"], "q")


class AProfileFileThatIsNotAProfileTests(unittest.TestCase):
    """The file is hand-editable, so every shape of nonsense has to survive."""

    def test_a_file_that_is_not_an_object_is_replaced_by_the_defaults(self):
        with TemporaryDirectory() as tmp_dir:
            manager = InputProfileManager(tmp_dir)
            manager.ensure_dir()
            manager.profile_path("SFC").write_text("[1, 2]", encoding="utf-8")

            profile = manager.load_profile("SFC")

        self.assertEqual(profile["version"], PROFILE_VERSION)
        self.assertIn("keyboard", profile["devices"])

    def test_a_version_that_is_not_a_number_is_read_as_the_oldest(self):
        with TemporaryDirectory() as tmp_dir:
            manager = InputProfileManager(tmp_dir)
            manager.ensure_dir()
            manager.profile_path("SFC").write_text(
                json.dumps({"version": "not a number", "devices": {}}), encoding="utf-8"
            )

            self.assertEqual(manager.load_profile("SFC")["version"], PROFILE_VERSION)

    def test_a_device_entry_that_is_not_an_object_falls_back_to_defaults(self):
        with TemporaryDirectory() as tmp_dir:
            manager = InputProfileManager(tmp_dir)
            manager.ensure_dir()
            manager.profile_path("SFC").write_text(
                json.dumps({"version": PROFILE_VERSION, "devices": {"keyboard": "nope"}}),
                encoding="utf-8",
            )

            keyboard = manager.load_profile("SFC")["devices"]["keyboard"]

        self.assertTrue(keyboard["bindings"])

    def test_bindings_that_are_not_a_mapping_clear_to_nothing(self):
        self.assertEqual(clear_unreachable_gamepad_buttons("not a mapping"), {})

    def test_keyboard_defaults_fill_in_over_a_missing_binding_set(self):
        defaults = {"a": "x", "b": "z"}
        self.assertEqual(
            apply_v5_keyboard_defaults(None, defaults),
            apply_v5_keyboard_defaults({}, defaults),
        )
        self.assertEqual(
            apply_v4_keyboard_defaults(None, defaults),
            apply_v4_keyboard_defaults({}, defaults),
        )

    def test_an_action_with_no_new_default_is_left_where_it_was(self):
        updated = apply_v4_keyboard_defaults({"a": "q"}, {})
        self.assertEqual(updated["a"], "q")


class ReadingOneDevicesProfileTests(unittest.TestCase):
    def test_the_active_device_is_the_one_returned_by_default(self):
        with TemporaryDirectory() as tmp_dir:
            manager = InputProfileManager(tmp_dir)
            profile, selected, device = manager.get_device_profile("SFC")
            self.assertEqual(selected, profile["active_device"])
            self.assertIs(device, profile["devices"][selected])

    def test_a_device_that_does_not_exist_falls_back_to_the_keyboard(self):
        with TemporaryDirectory() as tmp_dir:
            manager = InputProfileManager(tmp_dir)
            _profile, selected, _device = manager.get_device_profile("SFC", "not-a-device")
            self.assertEqual(selected, "keyboard")


if __name__ == "__main__":
    unittest.main()


class ScreenLayoutHotkeyMigrationTests(unittest.TestCase):
    """Issue 1574: a DS profile saved before version 8 gets F7 for the next layout."""

    def _load(self, tmp_dir, bindings, version=7):
        path = Path(tmp_dir) / "NDS.config"
        path.write_text(json.dumps({
            "version": version, "console": "NDS", "active_device": "keyboard",
            "devices": {"keyboard": {"type": "keyboard", "bindings": bindings}},
        }), encoding="utf-8")
        return InputProfileManager(tmp_dir).load_profile("NDS")["devices"]["keyboard"]["bindings"]

    def test_an_older_profile_gets_the_key(self):
        with TemporaryDirectory() as tmp_dir:
            self.assertEqual(self._load(tmp_dir, {"a": "x"})["screen_layout_next"], "f7")

    def test_a_key_another_action_holds_is_not_taken(self):
        with TemporaryDirectory() as tmp_dir:
            self.assertEqual(self._load(tmp_dir, {"screenshot": "f7"}).get("screen_layout_next", ""), "")

    def test_a_current_profile_is_left_as_it_is(self):
        with TemporaryDirectory() as tmp_dir:
            self.assertEqual(self._load(tmp_dir, {"screen_layout_next": ""}, version=8).get(
                "screen_layout_next", ""), "")

    def test_bindings_that_are_not_a_mapping_are_tolerated(self):
        self.assertEqual(apply_v8_keyboard_defaults(None, {"screen_layout_next": "f7"}), {"screen_layout_next": "f7"})
        self.assertEqual(apply_v8_keyboard_defaults({}, {}), {})
