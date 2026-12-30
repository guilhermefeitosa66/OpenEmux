"""The quick controller setup dialog (issue 1578), against the real window."""

import unittest
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    from gi.repository import Gdk

    from openemux.ui import quick_controller as dialog_module
    from openemux.ui.quick_controller import QuickControllerDialog
    from openemux.ui.scopes import ALL_CONSOLES_ID


class FakeReader:
    def __init__(self, on_token, on_error, device):
        self.on_token = on_token
        self.on_error = on_error
        self.device = device
        self.started = False
        self.stopped = False

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True


@needs_display
class _Case(WindowCase):
    def setUp(self):
        super().setUp()
        self.readers = []

        def make_reader(on_token, on_error, device):
            reader = FakeReader(on_token, on_error, device)
            self.readers.append(reader)
            return reader

        patch = mock.patch.object(dialog_module, "make_capture_reader", side_effect=make_reader)
        patch.start()
        self.addCleanup(patch.stop)
        self.dialog_toasts = []

    def open(self, console="SFC", device=None):
        if device is not None:
            profile = self.config.get_input_profile(console)
            profile["active_device"] = device
            self.config.save_input_profile(console, profile)
        dialog = self.win.open_quick_controller(console)
        self.addCleanup(dialog.force_close)
        dialog.toasts.add_toast = lambda toast: self.dialog_toasts.append(toast.get_title())
        self.pump()
        return dialog

    def stored(self, console="SFC", device="keyboard"):
        profile = self.config.get_input_profile(console)
        return profile["devices"][device]["bindings"]

    @staticmethod
    def press(dialog, keyval):
        return dialog._on_key_pressed(None, keyval, 0, 0)


@needs_display
class OpeningTests(_Case):
    def test_the_header_button_opens_it_for_the_console_on_screen(self):
        self.win.sidebar.select("SFC")
        with mock.patch.object(self.win, "open_quick_controller") as opened:
            self.win.console_input_btn.emit("clicked")
        opened.assert_called_once_with("SFC")

    def test_the_header_button_does_nothing_off_a_console_page(self):
        self.win.current_console = ALL_CONSOLES_ID
        with mock.patch.object(self.win, "open_quick_controller") as opened:
            self.win._on_console_input_clicked()
        opened.assert_not_called()

    def test_it_is_titled_for_its_console_and_lists_the_bar(self):
        dialog = self.open("SFC")
        self.assertEqual(dialog.get_title(), self.said("quick_controller.title", console="Super Nintendo"))
        self.assertIn("save_state", dialog._bar_items)
        self.assertNotIn("screen_layout_next", dialog._bar_items)
        self.assertEqual([item.id for item, _label in dialog._fixed], ["exit", "hide"])
        self.assertIsNotNone(dialog.drawing)
        self.assertIsNone(dialog.list_group)

    def test_big_picture_goes_to_its_own_settings(self):
        self.win._big_picture = True
        self.addCleanup(setattr, self.win, "_big_picture", False)
        with mock.patch.object(self.win, "_open_preferences") as prefs:
            self.assertIsNone(self.win.open_quick_controller("SFC"))
        prefs.assert_called_once_with(page="input", console="SFC")

    def test_it_opens_on_the_device_player_one_uses(self):
        dialog = self.open("SFC", device="gamepad_p1")
        self.assertTrue(dialog.device_buttons["gamepad_p1"].get_active())
        self.assertEqual(dialog._device, "gamepad_p1")

    def test_a_device_it_does_not_edit_falls_back_to_the_keyboard(self):
        dialog = self.open("SFC", device="gamepad_p3")
        self.assertEqual(dialog._device, "keyboard")

    def test_the_wii_draws_the_controller_its_input_page_picked(self):
        # Issue 1576: the Classic Controller's drawing, with its right stick.
        self.config.input_profiles.set_controller_type("WII", 1025)
        dialog = self.open("WII")
        self.assertIn("r_up", dialog.drawing.buttons)
        self.assertEqual(dialog._layout.background.parent.name, "WII_CLASSIC")

    def test_a_console_with_no_drawing_lists_its_controls(self):
        # Every console has a drawing since issue 1576; one whose layout
        # cannot be read still falls back to the list.
        with mock.patch.object(dialog_module, "layout_for", return_value=None):
            dialog = self.open("DC")
        self.assertIsNone(dialog.drawing)
        self.assertIn("a", dialog._list_buttons)
        self.assertNotIn("save_state", dialog._list_buttons)
        dialog._list_buttons["a"].emit("clicked")
        self.assertEqual(dialog._capture.active_action, "a")
        self.press(dialog, Gdk.KEY_k)
        self.assertEqual(self.stored("DC")["a"], "k")
        self.assertEqual(dialog._list_buttons["a"].get_label(), "k")
        # Switching device rebuilds the rows for the other map.
        dialog.device_buttons["gamepad_p1"].set_active(True)
        self.assertEqual(dialog._list_buttons["a"].get_label(), "Button 0")


@needs_display
class KeyboardTests(_Case):
    def test_a_drawn_control_then_a_key_binds_and_saves_it(self):
        dialog = self.open("SFC")
        button = dialog.drawing.buttons["a"][0]
        button.emit("clicked")
        self.assertEqual(dialog._capture.active_action, "a")
        self.assertTrue(dialog.caption.has_css_class("accent"))
        self.assertTrue(self.press(dialog, Gdk.KEY_k))
        self.assertEqual(self.stored()["a"], "k")
        self.assertIsNone(dialog._capture.active_action)
        self.assertFalse(dialog.caption.has_css_class("accent"))
        self.assertIn("k", button.get_tooltip_text())

    def test_the_window_gives_up_the_pad_only_while_capturing(self):
        dialog = self.open("SFC")
        dialog._start_capture("a", False)
        self.assertTrue(self.win.input_capture_active)
        self.press(dialog, Gdk.KEY_k)
        self.assertFalse(self.win.input_capture_active)

    def test_a_key_with_nothing_armed_is_the_dialogs(self):
        dialog = self.open("SFC")
        self.assertFalse(self.press(dialog, Gdk.KEY_k))

    def test_escape_on_one_control_clears_it(self):
        dialog = self.open("SFC")
        dialog._start_capture("a", False)
        self.assertTrue(self.press(dialog, Gdk.KEY_Escape))
        self.assertEqual(self.stored()["a"], "")
        self.assertIsNone(dialog._capture.active_action)

    def test_a_key_another_action_holds_is_taken_from_it(self):
        dialog = self.open("SFC")
        holder = self.stored()["b"]
        dialog._start_capture("a", False)
        dialog._on_key_pressed(None, Gdk.keyval_from_name(holder), 0, 0)
        self.assertEqual(self.stored()["a"], holder)
        self.assertEqual(self.stored()["b"], "")
        self.assertEqual(len(self.dialog_toasts), 1)

    def test_a_key_with_no_name_is_swallowed(self):
        dialog = self.open("SFC")
        dialog._start_capture("a", False)
        self.assertTrue(dialog._on_key_pressed(None, 0, 0, 0))
        self.assertEqual(dialog._capture.active_action, "a")

    def test_map_all_walks_every_drawn_control_and_says_when_done(self):
        dialog = self.open("SFC")
        walk = list(dialog._capture.sequence_actions)
        self.assertNotIn("save_state", walk)
        dialog.map_all_button.emit("clicked")
        keys = "abcdefghijklmnopqrstuvwxyz"
        for index, action in enumerate(walk):
            self.assertEqual(dialog._capture.active_action, action)
            self.press(dialog, Gdk.keyval_from_name(keys[index]))
        self.assertIsNone(dialog._capture.active_action)
        self.assertEqual(self.dialog_toasts, [self.said("input.capture.completed")])
        self.assertEqual(self.stored()[walk[-1]], keys[len(walk) - 1])

    def test_escape_in_map_all_stops_it_and_says_so(self):
        dialog = self.open("SFC")
        dialog._start_map_all()
        self.press(dialog, Gdk.KEY_Escape)
        self.assertIsNone(dialog._capture.active_action)
        self.assertEqual(self.dialog_toasts, [self.said("input.capture.cancelled")])

    def test_map_all_with_nothing_to_walk_does_nothing(self):
        dialog = self.open("SFC")
        dialog._capture.sequence_actions = []
        dialog._start_map_all()
        self.assertIsNone(dialog._capture.active_action)

    def test_an_action_the_console_lacks_is_never_armed(self):
        dialog = self.open("SFC")
        dialog._start_capture("r_up", False)
        self.assertIsNone(dialog._capture.active_action)


@needs_display
class BarTests(_Case):
    def test_each_bar_action_shows_its_key_and_rebinds(self):
        dialog = self.open("SFC")
        button, label, box = dialog._bar_items["save_state"]
        self.assertEqual(label.get_text(), self.stored()["save_state"])
        button.emit("clicked")
        self.assertEqual(label.get_text(), self.said("input.capture.waiting"))
        self.assertTrue(box.has_css_class("input-mapping-current"))
        self.press(dialog, Gdk.KEY_F6)
        self.assertEqual(self.stored()["save_state"], "f6")
        self.assertEqual(label.get_text(), "f6")
        self.assertFalse(box.has_css_class("input-mapping-current"))

    def test_the_fixed_buttons_cannot_be_rebound(self):
        dialog = self.open("SFC")
        (exit_item, exit_label), (_hide, hide_label) = dialog._fixed
        self.assertEqual(exit_label.get_text(), "escape")
        self.assertEqual(hide_label.get_text(), self.said("input.binding.empty"))

    def test_the_pad_shows_hotkey_combos_and_the_hotkey_sets_them(self):
        dialog = self.open("SFC", device="gamepad_p1")
        _button, label, _box = dialog._bar_items["save_state"]
        self.assertEqual(
            label.get_text(),
            self.said("quick_controller.hotkey_combo", hotkey="Select", binding="X"),
        )
        self.assertEqual(
            dialog.hotkey_button.get_label(), self.said("quick_controller.hotkey", binding="Select")
        )
        self.assertEqual(dialog._fixed[0][1].get_text(), self.said("input.binding.empty"))
        dialog.hotkey_button.emit("clicked")
        self.assertEqual(
            dialog.hotkey_button.get_label(),
            self.said("quick_controller.hotkey", binding=self.said("input.capture.waiting_gamepad")),
        )
        self.readers[-1].on_token("4")
        self.pump()
        self.assertEqual(self.stored(device="gamepad_p1")["enable_hotkey"], "4")
        self.assertEqual(
            label.get_text(),
            self.said("quick_controller.hotkey_combo", hotkey="L1", binding="X"),
        )

    def test_no_hotkey_reads_as_unset(self):
        dialog = self.open("SFC")
        self.assertEqual(
            dialog.hotkey_button.get_label(),
            self.said("quick_controller.hotkey", binding=self.said("input.binding.empty")),
        )


@needs_display
class GamepadTests(_Case):
    def test_a_pad_button_binds_through_the_reader(self):
        dialog = self.open("SFC", device="gamepad_p1")
        dialog._start_capture("a", False)
        reader = self.readers[-1]
        self.assertTrue(reader.started)
        self.assertIsNone(reader.device)
        # A stray key while the pad is read is never stored.
        self.assertTrue(self.press(dialog, Gdk.KEY_k))
        reader.on_token("9")
        self.pump()
        self.assertEqual(self.stored(device="gamepad_p1")["a"], "9")
        self.assertIsNone(dialog._reader)

    def test_a_token_after_the_capture_ended_is_dropped(self):
        dialog = self.open("SFC", device="gamepad_p1")
        dialog._start_capture("a", False)
        reader = self.readers[-1]
        dialog._cancel_capture()
        self.assertTrue(reader.stopped)
        reader.on_token("9")
        self.pump()
        self.assertEqual(self.stored(device="gamepad_p1")["a"], "0")

    def test_a_reader_error_ends_the_capture_and_says_why(self):
        dialog = self.open("SFC", device="gamepad_p1")
        dialog._start_capture("a", False)
        self.readers[-1].on_error("no_gamepad")
        self.pump()
        self.assertIsNone(dialog._capture.active_action)
        self.assertEqual(len(self.dialog_toasts), 1)
        self.assertFalse(dialog._on_reader_error("no_gamepad", self.readers[-1]))

    def test_a_press_queued_by_a_replaced_reader_lands_nowhere(self):
        dialog = self.open("SFC", device="gamepad_p1")
        dialog._start_capture("save_state", False)
        first = self.readers[-1]
        dialog._start_capture("load_state", False)
        first.on_token("9")
        first.on_error("no_gamepad")
        self.pump()
        self.assertEqual(dialog._capture.active_action, "load_state")
        self.assertEqual(self.stored(device="gamepad_p1")["load_state"], "3")
        self.assertEqual(self.dialog_toasts, [])

    def test_a_hotkey_shares_its_button_with_a_control_while_the_hotkey_is_set(self):
        dialog = self.open("SFC", device="gamepad_p1")
        dialog._start_capture("save_state", False)
        self.readers[-1].on_token("1")
        self.pump()
        stored = self.stored(device="gamepad_p1")
        self.assertEqual((stored["save_state"], stored["b"]), ("1", "1"))
        self.assertEqual(self.dialog_toasts, [])

    def test_with_no_hotkey_a_shared_button_is_taken(self):
        profile = self.config.get_input_profile("SFC")
        profile["devices"]["gamepad_p1"]["bindings"]["enable_hotkey"] = ""
        self.config.save_input_profile("SFC", profile)
        dialog = self.open("SFC", device="gamepad_p1")
        dialog._start_capture("save_state", False)
        self.readers[-1].on_token("1")
        self.pump()
        self.assertEqual(self.stored(device="gamepad_p1")["b"], "")
        self.assertEqual(len(self.dialog_toasts), 1)

    def test_switching_device_shows_the_other_map(self):
        dialog = self.open("SFC")
        dialog._start_capture("a", False)
        dialog.device_buttons["gamepad_p1"].set_active(True)
        self.assertIsNone(dialog._capture.active_action)
        self.assertEqual(dialog._device, "gamepad_p1")
        self.assertEqual(dialog._capture.binding_for("a"), "0")
        # Toggling the same device again changes nothing.
        dialog._on_device_toggled(dialog.device_buttons["gamepad_p1"], "gamepad_p1")
        dialog._on_device_toggled(dialog.device_buttons["keyboard"], "keyboard")
        self.assertEqual(dialog._device, "gamepad_p1")


@needs_display
class StoringTests(_Case):
    def test_what_preferences_wrote_meanwhile_is_kept(self):
        dialog = self.open("SFC")
        profile = self.config.get_input_profile("SFC")
        profile["devices"]["gamepad_p1"]["bindings"]["a"] = "11"
        self.config.save_input_profile("SFC", profile)
        dialog._start_capture("b", False)
        self.press(dialog, Gdk.KEY_k)
        self.assertEqual(self.stored(device="gamepad_p1")["a"], "11")

    def test_a_change_to_the_same_device_made_elsewhere_is_kept(self):
        dialog = self.open("SFC")
        profile = self.config.get_input_profile("SFC")
        profile["devices"]["keyboard"]["bindings"]["b"] = "q"
        self.config.save_input_profile("SFC", profile)
        dialog._start_capture("a", False)
        self.assertEqual(dialog._capture.binding_for("b"), "q")
        self.press(dialog, Gdk.KEY_k)
        self.assertEqual((self.stored()["a"], self.stored()["b"]), ("k", "q"))

    def test_a_device_missing_from_the_profile_is_created(self):
        dialog = self.open("SFC")
        real = self.config.get_input_profile

        def without_keyboard(console):
            profile = real(console)
            profile["devices"].pop("keyboard", None)
            return profile

        with mock.patch.object(self.config, "get_input_profile", side_effect=without_keyboard), \
                mock.patch.object(self.config, "save_input_profile") as save:
            dialog._start_capture("a", False)
            self.press(dialog, Gdk.KEY_k)
        saved = save.call_args[0][1]["devices"]["keyboard"]
        self.assertEqual(saved["type"], "keyboard")
        self.assertEqual(saved["bindings"]["a"], "k")


@needs_display
class ClosingTests(_Case):
    def _running(self, console):
        manager = self.win.runtime_manager
        patches = [
            mock.patch.object(manager, "is_running", return_value=console is not None),
            mock.patch.object(manager, "active_rom", {"console": console} if console else None),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def _bind_and_close(self, dialog):
        dialog._start_capture("a", False)
        self.press(dialog, Gdk.KEY_k)
        dialog.force_close()
        self.pump()

    def test_a_running_game_of_this_console_gets_the_bindings_once(self):
        dialog = self.open("SFC")
        self._running("SFC")
        with mock.patch.object(self.win, "apply_input_changes_to_running_game") as apply:
            self._bind_and_close(dialog)
        apply.assert_called_once_with()

    def test_another_consoles_game_is_left_alone(self):
        dialog = self.open("SFC")
        self._running("GBA")
        with mock.patch.object(self.win, "apply_input_changes_to_running_game") as apply:
            self._bind_and_close(dialog)
        apply.assert_not_called()

    def test_no_game_running_applies_nothing(self):
        dialog = self.open("SFC")
        self._running(None)
        with mock.patch.object(self.win, "apply_input_changes_to_running_game") as apply:
            self._bind_and_close(dialog)
        apply.assert_not_called()

    def test_nothing_changed_applies_nothing(self):
        dialog = self.open("SFC")
        self._running("SFC")
        with mock.patch.object(self.win, "apply_input_changes_to_running_game") as apply:
            dialog.force_close()
            self.pump()
        apply.assert_not_called()

    def test_closing_mid_capture_stops_the_reader_and_frees_the_pad(self):
        dialog = self.open("SFC", device="gamepad_p1")
        dialog._start_capture("a", False)
        dialog.force_close()
        self.pump()
        self.assertTrue(self.readers[-1].stopped)
        self.assertFalse(self.win.input_capture_active)

    def test_advanced_opens_preferences_on_this_console(self):
        dialog = self.open("PS")
        with mock.patch.object(self.win, "_open_preferences") as prefs:
            dialog._open_advanced()
        prefs.assert_called_once_with(page="input", console="PS")

    def test_hovering_a_control_names_it_in_the_caption(self):
        dialog = self.open("SFC")
        dialog._on_highlight("a")
        self.assertIn(self.stored()["a"], dialog.caption.get_text())
        dialog._on_highlight(None)
        self.assertEqual(dialog.caption.get_text(), self.said("quick_controller.caption"))

    def test_the_pad_prompt_says_how_to_cancel(self):
        dialog = self.open("SFC", device="gamepad_p1")
        dialog._start_capture("a", False)
        self.assertIn(self.said("input.capture.cancel_hint"), dialog.caption.get_text())


@needs_display
class SidebarTests(_Case):
    def test_the_sidebar_entry_opens_it(self):
        self.win.sidebar._menu_console = "GBA"
        with mock.patch.object(self.win, "open_quick_controller") as opened:
            self.win.sidebar._act_controller(None, None)
        opened.assert_called_once_with("GBA")

    def test_the_dialog_class_is_the_one_opened(self):
        dialog = self.open("GBA")
        self.assertIsInstance(dialog, QuickControllerDialog)
        self.assertEqual(dialog.console, "GBA")


if __name__ == "__main__":
    unittest.main()
