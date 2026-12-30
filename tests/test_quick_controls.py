"""The quick controller setup's model of the in-game bar (issue 1578)."""

import unittest
from unittest import mock

from openemux.core import quick_controls
from openemux.core.input_actions import default_bindings_for_device
from openemux.core.quick_controls import (
    BAR_ITEMS,
    EXIT_KEY,
    bar_items_for,
    binding_text,
    fixed_text,
    gamepad_button_name,
    map_all_actions,
    token_text,
)


def t(key, **kwargs):
    """A translator that shows what it was asked, so a test can read it."""
    if kwargs:
        return f"{key}({', '.join(f'{k}={v}' for k, v in sorted(kwargs.items()))})"
    return key


def label(action):
    return action.upper()


class BarTests(unittest.TestCase):
    def test_the_bar_is_in_its_in_game_order(self):
        self.assertEqual(
            [item.id for item in BAR_ITEMS],
            [
                "exit", "menu_toggle", "pause_toggle", "reset_game", "slowmotion_toggle",
                "fast_forward_toggle", "turbo", "save_state", "load_state", "audio_mute",
                "volume_down", "volume_up", "fullscreen_toggle", "screen_layout_next", "hide",
            ],
        )

    def test_exit_keeps_retroarchs_own_key_and_hide_has_none(self):
        items = {item.id: item for item in BAR_ITEMS}
        self.assertEqual(EXIT_KEY, "escape")
        self.assertIsNone(items["exit"].action)
        self.assertEqual(items["exit"].fixed, "escape")
        self.assertIsNone(items["hide"].action)
        self.assertEqual(items["hide"].fixed, "")

    def test_a_console_shows_the_bar_without_actions_it_does_not_list(self):
        ids = [item.id for item in bar_items_for("SFC")]
        self.assertNotIn("screen_layout_next", ids)
        self.assertEqual(ids[0], "exit")
        self.assertEqual(ids[-1], "hide")
        self.assertIn("turbo", ids)

    def test_the_screen_layout_switch_shows_where_the_console_lists_it(self):
        # Issue 1574 adds the action to the DS and 3DS; the bar follows it.
        listed = quick_controls.get_actions_for_console("NDS") + ["screen_layout_next"]
        with mock.patch.object(quick_controls, "get_actions_for_console", return_value=listed):
            ids = [item.id for item in bar_items_for("NDS")]
        self.assertEqual(ids[-2:], ["screen_layout_next", "hide"])

    def test_map_all_walks_the_drawn_controls_never_the_optional_ones(self):
        drawn = ["a", "b", "up", "r_up", "turbo", "save_state", "not-an-action"]
        self.assertEqual(map_all_actions("N64", drawn), ["up", "a", "b"])


class TextTests(unittest.TestCase):
    def setUp(self):
        self.pad = default_bindings_for_device("gamepad", "SFC")
        self.keys = default_bindings_for_device("keyboard", "SFC")

    def test_a_key_is_shown_as_it_is_bound(self):
        self.assertEqual(binding_text("save_state", self.keys, True, label, t), self.keys["save_state"])

    def test_nothing_bound_says_so(self):
        self.assertEqual(binding_text("turbo", {"turbo": ""}, True, label, t), "input.binding.empty")

    def test_a_hotkey_with_the_hotkey_set_names_both(self):
        self.assertEqual(
            binding_text("save_state", self.pad, False, label, t),
            "quick_controller.hotkey_combo(binding=X, hotkey=SELECT)",
        )

    def test_the_keyboard_gets_the_combo_too_once_it_has_a_hotkey(self):
        keys = dict(self.keys, enable_hotkey="tab")
        self.assertEqual(
            binding_text("save_state", keys, True, label, t),
            f"quick_controller.hotkey_combo(binding={keys['save_state']}, hotkey=tab)",
        )

    def test_turbo_and_the_hotkey_itself_never_get_the_combo(self):
        pad = dict(self.pad, turbo="9")
        self.assertEqual(binding_text("turbo", pad, False, label, t), "input.binding.button(index=9)")
        self.assertEqual(binding_text("enable_hotkey", pad, False, label, t), "SELECT")

    def test_a_controls_own_pad_binding_is_the_raw_button(self):
        self.assertEqual(binding_text("a", self.pad, False, label, t), "input.binding.button(index=0)")

    def test_a_pad_token_no_control_holds_reads_as_the_input_page_writes_it(self):
        self.assertEqual(token_text("+2", {}, False, label, t), "input.binding.axis(axis=+2)")
        self.assertEqual(token_text("h0up", {}, False, label, t), "input.binding.hat(direction=↑)")
        self.assertEqual(token_text("weird", {}, False, label, t), "weird")

    def test_a_pad_button_is_named_after_the_control_it_drives(self):
        self.assertEqual(gamepad_button_name("5", self.pad, label), "R1")
        self.assertIsNone(gamepad_button_name("", self.pad, label))
        self.assertIsNone(gamepad_button_name("15", self.pad, label))

    def test_a_fixed_button_shows_its_stock_key_on_the_keyboard_only(self):
        items = {item.id: item for item in BAR_ITEMS}
        self.assertEqual(fixed_text(items["exit"], True, t), "escape")
        self.assertEqual(fixed_text(items["exit"], False, t), "input.binding.empty")
        self.assertEqual(fixed_text(items["hide"], True, t), "input.binding.empty")


if __name__ == "__main__":
    unittest.main()
