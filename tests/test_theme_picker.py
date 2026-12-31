"""Preferences' theme picker and the user's themes (issue 1011)."""

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display

if HAVE_DISPLAY:
    from gi.repository import Adw, Gdk, Gtk

    from openemux.ui import captures as captures_module

    from openemux.core.config import ConfigManager
    from openemux.ui import theme_picker as picker_module
    from openemux.ui.theme_picker import ThemePicker, copy_name, theme_choices, theme_label


class _Fade:
    """The window's crossfade, run at once: what the picker fades is the change."""

    def __init__(self):
        self.runs = 0

    def run(self, change):
        self.runs += 1
        change()


class _Window:
    theme_fade = None

    def __init__(self):
        self.synced = 0

    def t(self, key, **kwargs):
        return key + ("|" + kwargs["name"] if "name" in kwargs else "")

    def _sync_theme_button(self):
        self.synced += 1


class _Prefs:
    def __init__(self, config):
        self.win = _Window()
        self.win.theme_fade = _Fade()
        self.config = config
        self.t = self.win.t
        self.toasts = []

    def _toast(self, text):
        self.toasts.append(text)


@needs_display
class _PickerCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.config = ConfigManager(self.tmp / "config.yaml")
        # An existing config: System, plain slots (a new install starts on
        # OpenEmux, issue 1597, covered on its own).
        self.config.set_theme("system")
        self.config.set_theme_slot("dark", "dark")
        self.store = self.config.themes
        self.night = self.store.create("Night", "dark", {"card_bg": "#101010"})
        self.paper = self.store.create("Paper", "light")
        self.prefs = _Prefs(self.config)
        apply = mock.patch.object(picker_module.theming, "apply_theme")
        self.apply = apply.start()
        self.addCleanup(apply.stop)
        editor = mock.patch.object(picker_module, "open_theme_editor")
        self.open_editor = editor.start()
        self.addCleanup(editor.stop)
        self.dialogs = []
        present = mock.patch.object(
            Adw.AlertDialog, "present", lambda dialog, *a: self.dialogs.append(dialog)
        )
        present.start()
        self.addCleanup(present.stop)

    def picker(self):
        return ThemePicker(self.prefs)

    def select(self, picker, theme_id):
        picker.combo.set_selected(picker.ids.index(theme_id))


@needs_display
class ListTests(_PickerCase):
    def test_built_ins_first_then_the_users_themes_by_name(self):
        picker = self.picker()
        ready = ["openemux", "pastel", "dracula", "kitty", "neon", "tokyo-night", "rose-pine",
                 "rose-pine-dawn", "nord", "nord-light", "gruvbox", "gruvbox-light",
                 "solarized", "solarized-light",
                 "everforest", "everforest-light"]
        self.assertEqual(picker.ids, ["system", "light", "dark", *ready, "night", "paper"])
        model = picker.combo.get_model()
        self.assertEqual(model.get_string(19), "Night")
        self.assertEqual(picker.selected_id(), "system")

    def test_a_new_install_has_openemux_selected(self):
        self.config.set_theme("openemux")
        picker = self.picker()
        self.assertEqual(picker.selected_id(), "openemux")
        self.assertEqual(picker.combo.get_model().get_string(3), "theme.ready.openemux")
        # Read-only like every ready-made theme: no Edit.
        self.assertFalse(picker.edit_button.get_visible())

    def test_the_stored_theme_is_selected(self):
        self.config.set_theme("paper")
        self.assertEqual(self.picker().selected_id(), "paper")

    def test_a_missing_stored_theme_shows_system_without_rewriting_it(self):
        self.config.set_theme("gone")
        picker = self.picker()
        self.assertEqual(picker.selected_id(), "system")
        self.assertEqual(self.config.get_ui_settings()["theme"], "gone")
        self.apply.assert_not_called()

    def test_edit_and_the_menu_show_only_for_the_users_themes(self):
        picker = self.picker()
        self.assertFalse(picker.edit_button.get_visible())
        self.assertFalse(picker.menu_button.get_visible())
        self.select(picker, "night")
        self.assertTrue(picker.edit_button.get_visible())
        self.assertTrue(picker.menu_button.get_visible())

    def test_picking_a_theme_stores_and_applies_it(self):
        picker = self.picker()
        self.select(picker, "night")
        self.assertEqual(self.config.get_ui_settings()["theme"], "night")
        self.apply.assert_called_once_with("night", store=self.store, slots=("light", "dark"))
        self.assertEqual(self.prefs.win.theme_fade.runs, 1)  # faded into, not snapped
        self.assertEqual(self.prefs.win.synced, 1)

    def test_an_impossible_index_changes_nothing(self):
        picker = self.picker()
        row = mock.Mock()
        row.get_selected.return_value = 99
        picker.on_selected(row)
        self.apply.assert_not_called()
        with mock.patch.object(picker.combo, "get_selected", return_value=99):
            self.assertIsNone(picker.selected_id())

    def test_the_menu_actions_are_wired(self):
        picker = self.picker()
        self.select(picker, "night")
        group = picker.actions
        group.activate_action("rename", None)
        group.activate_action("delete", None)
        self.assertEqual(len(self.dialogs), 2)
        group.activate_action("duplicate", None)
        self.assertEqual(len(self.store.list()), 3)

    def test_the_new_row_and_edit_button_open_their_dialogs(self):
        picker = self.picker()
        picker.new_row.emit("activated")
        self.assertEqual(len(self.dialogs), 1)
        self.select(picker, "night")
        picker.edit_button.emit("clicked")
        self.open_editor.assert_called_once()


@needs_display
class HelperTests(_PickerCase):
    def test_choices_and_labels(self):
        t = self.prefs.t
        self.assertEqual(
            theme_choices(t, self.store),
            [("system", "theme.system"), ("light", "theme.light"), ("dark", "theme.dark"),
             ("openemux", "theme.ready.openemux"),
             ("pastel", "theme.ready.pastel"), ("dracula", "theme.ready.dracula"),
             ("kitty", "theme.ready.kitty"), ("neon", "theme.ready.neon"),
             ("tokyo-night", "theme.ready.tokyo-night"), ("rose-pine", "theme.ready.rose-pine"),
             ("rose-pine-dawn", "theme.ready.rose-pine-dawn"),
             ("nord", "theme.ready.nord"), ("nord-light", "theme.ready.nord-light"),
             ("gruvbox", "theme.ready.gruvbox"), ("gruvbox-light", "theme.ready.gruvbox-light"),
             ("solarized", "theme.ready.solarized"), ("solarized-light", "theme.ready.solarized-light"),
             ("everforest", "theme.ready.everforest"), ("everforest-light", "theme.ready.everforest-light"),
             ("night", "Night"), ("paper", "Paper")],
        )
        self.assertEqual(theme_label(t, self.store, "dark"), "theme.dark")
        self.assertEqual(theme_label(t, self.store, "night"), "Night")
        self.assertEqual(theme_label(t, self.store, "gone"), "theme.system")

    def test_a_copys_suffix_always_fits(self):
        def t(key, name):
            return f"{name} (copy)"
        self.assertEqual(copy_name(t, "Night"), "Night (copy)")
        long_name = "x" * 64
        made = copy_name(t, long_name)
        self.assertEqual(len(made), 64)
        self.assertTrue(made.endswith(" (copy)"))


@needs_display
class NewThemeTests(_PickerCase):
    def test_create_is_enabled_by_a_name(self):
        picker = self.picker()
        dialog = picker.ask_new()
        self.assertFalse(dialog.get_response_enabled("create"))
        dialog.entry.set_text("Midnight")
        self.assertTrue(dialog.get_response_enabled("create"))
        dialog.entry.set_text("   ")
        self.assertFalse(dialog.get_response_enabled("create"))

    def test_the_base_starts_from_what_is_on_screen(self):
        picker = self.picker()
        with mock.patch.object(picker_module.theming, "is_dark", return_value=True):
            dialog = picker.ask_new()
        self.assertTrue(dialog.dark.get_active())
        with mock.patch.object(picker_module.theming, "is_dark", return_value=False):
            dialog = picker.ask_new()
        self.assertTrue(dialog.light.get_active())

    def test_create_opens_the_editor_on_an_unsaved_draft(self):
        picker = self.picker()
        with mock.patch.object(picker_module.theming, "is_dark", return_value=False):
            dialog = picker.ask_new()
        dialog.entry.set_text(" Midnight ")
        dialog.dark.set_active(True)
        dialog.emit("response", "create")
        args = self.open_editor.call_args
        draft = args.args[3]
        self.assertEqual((draft.name, draft.base, draft.id), ("Midnight", "dark", ""))
        self.assertTrue(args.args[4])
        self.assertEqual([t.id for t in self.store.list()], ["night", "paper"])

    def test_cancel_or_an_empty_name_opens_nothing(self):
        picker = self.picker()
        dialog = picker.ask_new()
        dialog.emit("response", "cancel")
        dialog.emit("response", "create")
        self.open_editor.assert_not_called()

    def test_a_saved_new_theme_becomes_the_apps_theme(self):
        picker = self.picker()
        picker.open_editor(picker_module.Theme("", "Midnight", "dark"), is_new=True)
        on_saved = self.open_editor.call_args.kwargs["on_saved"]
        made = self.store.create("Midnight", "dark")
        on_saved(made)
        self.assertEqual(self.config.get_ui_settings()["theme"], "midnight")
        self.assertEqual(picker.selected_id(), "midnight")
        self.apply.assert_called_with("midnight", store=self.store, slots=("light", "dark"))


@needs_display
class EditTests(_PickerCase):
    def test_edit_opens_the_picked_theme(self):
        picker = self.picker()
        self.select(picker, "night")
        picker.edit()
        args = self.open_editor.call_args.args
        self.assertEqual((args[3].id, args[4]), ("night", False))

    def test_a_saved_edit_repaints_the_theme_in_use(self):
        self.config.set_theme("paper")
        picker = self.picker()
        self.select(picker, "night")
        self.apply.reset_mock()
        picker.edit()
        self.open_editor.call_args.kwargs["on_saved"](self.night)
        self.assertEqual(self.config.get_ui_settings()["theme"], "night")
        self.apply.assert_called_with("night", store=self.store, slots=("light", "dark"))

    def test_a_theme_that_vanished_is_reported_and_the_list_reloaded(self):
        picker = self.picker()
        self.select(picker, "night")
        self.store.delete("night")
        with self.assertLogs("openemux.ui.theme_picker", level="WARNING"):
            self.assertIsNone(picker.edit())
        self.assertEqual(self.prefs.toasts, ["theme.custom.failed"])
        self.assertNotIn("night", picker.ids)


@needs_display
class DuplicateRenameDeleteTests(_PickerCase):
    def test_duplicate_makes_a_picked_copy(self):
        picker = self.picker()
        self.select(picker, "night")
        copy = picker.duplicate()
        self.assertEqual(copy.name, "theme.custom.copy_name|Night")
        self.assertEqual(copy.values, {"card_bg": "#101010"})
        self.assertEqual(picker.selected_id(), copy.id)
        self.assertEqual(self.config.get_ui_settings()["theme"], copy.id)

    def test_duplicate_of_a_vanished_theme_or_a_failing_disk(self):
        picker = self.picker()
        self.select(picker, "night")
        with mock.patch.object(self.store, "duplicate", side_effect=OSError("full")), \
                self.assertLogs("openemux.ui.theme_picker", level="WARNING"):
            self.assertIsNone(picker.duplicate())
        self.assertEqual(self.prefs.toasts, ["theme.custom.failed"])
        self.store.delete("night")
        self.assertIsNone(picker.duplicate())

    def test_duplicating_a_ready_made_theme_carries_its_wallpaper(self):
        # Issue 1235: the copy is how a wallpaper becomes editable and shareable.
        from openemux.core import wallpapers
        from tests.test_theme_images_store import write_png

        folder = self.config.store_path("wallpapers")
        folder.mkdir(parents=True)
        write_png(folder / "dracula.png")
        self.config.set_wallpaper_dim("dracula", 25)
        picker = self.picker()
        self.select(picker, "dracula")
        copy = picker.duplicate()
        self.assertEqual(copy.values["library_image"], wallpapers.THEME_PICTURE)
        self.assertEqual(copy.values["library_image_fit"], "cover")
        self.assertEqual(wallpapers.theme_dim(copy), 25)
        self.assertIsNotNone(copy.image_path("library"))
        # The ready-made theme keeps its wallpaper.
        self.assertIsNotNone(self.config.wallpaper("dracula"))

    def test_a_wallpaper_that_cannot_be_copied_gets_a_toast(self):
        from openemux.core import theme_images, wallpapers

        folder = self.config.store_path("wallpapers")
        folder.mkdir(parents=True)
        (folder / "nord.png").write_bytes(b"x")
        self.config.set_wallpaper_dim("nord", 25)
        picker = self.picker()
        self.select(picker, "nord")
        before = [theme.id for theme in self.store.list()]
        with mock.patch.object(wallpapers, "copy_into",
                               side_effect=theme_images.ThemeImageError("bad")), \
                self.assertLogs("openemux.ui.theme_picker", level="WARNING"):
            self.assertIsNone(picker.duplicate())
        self.assertEqual(self.prefs.toasts, ["theme.custom.failed"])
        # The toast says Duplicate failed, so no copy is left behind.
        self.assertEqual([theme.id for theme in self.store.list()], before)

    def test_a_copy_that_cannot_be_removed_after_a_failed_wallpaper_is_logged(self):
        from openemux.core import theme_images, wallpapers

        folder = self.config.store_path("wallpapers")
        folder.mkdir(parents=True)
        (folder / "nord.png").write_bytes(b"x")
        self.config.set_wallpaper_dim("nord", 25)
        picker = self.picker()
        self.select(picker, "nord")
        with mock.patch.object(wallpapers, "copy_into",
                               side_effect=theme_images.ThemeImageError("bad")), \
                mock.patch.object(self.store, "delete", side_effect=OSError("busy")), \
                self.assertLogs("openemux.ui.theme_picker", level="WARNING") as logs:
            self.assertIsNone(picker.duplicate())
        self.assertTrue(any("failed copy" in line for line in logs.output))
        self.assertEqual(self.prefs.toasts, ["theme.custom.failed"])

    def test_rename(self):
        picker = self.picker()
        self.select(picker, "night")
        dialog = picker.ask_rename()
        self.assertEqual(dialog.entry.get_text(), "Night")
        dialog.entry.set_text("")
        self.assertFalse(dialog.get_response_enabled("rename"))
        dialog.entry.set_text("Late Night")
        self.assertTrue(dialog.get_response_enabled("rename"))
        dialog.emit("response", "cancel")
        self.assertEqual(self.store.get("night").name, "Night")
        dialog.emit("response", "rename")
        self.assertEqual(self.store.get("night").name, "Late Night")
        self.assertEqual(picker.combo.get_model().get_string(picker.ids.index("night")),
                         "Late Night")
        self.assertEqual(picker.selected_id(), "night")

    def test_a_failed_rename_is_reported(self):
        picker = self.picker()
        self.select(picker, "night")
        dialog = picker.ask_rename()
        dialog.entry.set_text("   ")
        with self.assertLogs("openemux.ui.theme_picker", level="WARNING"):
            dialog.emit("response", "rename")
        self.assertEqual(self.prefs.toasts, ["theme.custom.failed"])

    def test_rename_or_delete_a_vanished_theme(self):
        picker = self.picker()
        self.select(picker, "night")
        self.store.delete("night")
        self.assertIsNone(picker.ask_rename())
        self.select(picker, "paper")
        self.store.delete("paper")
        self.assertIsNone(picker.ask_delete())

    def test_deleting_the_theme_in_use_falls_back_to_system(self):
        picker = self.picker()
        self.select(picker, "night")
        dialog = picker.ask_delete()
        dialog.emit("response", "cancel")
        self.assertIsNotNone(self.store.get("night"))
        dialog.emit("response", "delete")
        self.assertIsNone(self.store.get("night"))
        self.assertEqual(self.config.get_ui_settings()["theme"], "system")
        self.assertEqual(picker.selected_id(), "system")
        self.apply.assert_called_with("system", store=self.store, slots=("light", "dark"))

    def test_deleting_another_theme_keeps_the_one_in_use(self):
        picker = self.picker()
        self.select(picker, "night")
        dialog = picker.ask_delete()
        self.config.set_theme("paper")
        dialog.emit("response", "delete")
        self.assertEqual(self.config.get_ui_settings()["theme"], "paper")
        self.assertNotIn("night", picker.ids)

    def test_a_failed_delete_is_reported(self):
        picker = self.picker()
        self.select(picker, "night")
        dialog = picker.ask_delete()
        with mock.patch.object(self.store, "delete", side_effect=OSError("busy")), \
                self.assertLogs("openemux.ui.theme_picker", level="WARNING"):
            dialog.emit("response", "delete")
        self.assertEqual(self.prefs.toasts, ["theme.custom.failed"])


@needs_display
class SlotTests(_PickerCase):
    """System mode's "Light theme" and "Dark theme" rows."""

    def slot_select(self, picker, slot, theme_id):
        picker.slot_rows[slot].set_selected(picker.slot_ids[slot].index(theme_id))

    def test_each_slot_lists_only_themes_of_its_base(self):
        picker = self.picker()
        self.assertEqual(picker.slot_ids["light"], ["light", "pastel", "rose-pine-dawn", "nord-light", "gruvbox-light",
                                                     "solarized-light", "everforest-light", "paper"])
        dark = picker.slot_ids["dark"]
        self.assertEqual((dark[0], dark[-1]), ("dark", "night"))
        self.assertIn("dracula", dark)
        self.assertNotIn("pastel", dark)
        self.assertNotIn("paper", dark)
        self.assertEqual(picker.slot_rows["dark"].get_model().get_string(len(dark) - 1), "Night")

    def test_the_rows_show_only_while_system_is_picked(self):
        picker = self.picker()
        self.assertTrue(all(row.get_visible() for row in picker.slot_rows.values()))
        self.select(picker, "night")
        self.assertFalse(any(row.get_visible() for row in picker.slot_rows.values()))
        self.select(picker, "system")
        self.assertTrue(all(row.get_visible() for row in picker.slot_rows.values()))

    def test_the_stored_slots_are_selected(self):
        self.config.set_theme_slot("light", "paper")
        self.config.set_theme_slot("dark", "dracula")
        picker = self.picker()
        self.assertEqual(picker.slot_ids["light"][picker.slot_rows["light"].get_selected()], "paper")
        self.assertEqual(picker.slot_ids["dark"][picker.slot_rows["dark"].get_selected()], "dracula")

    def test_a_missing_or_wrong_base_slot_theme_shows_the_default(self):
        self.config.set_theme_slot("light", "night")  # dark: not a light slot's
        self.config.set_theme_slot("dark", "gone")
        picker = self.picker()
        self.assertEqual(picker.slot_rows["light"].get_selected(), 0)
        self.assertEqual(picker.slot_rows["dark"].get_selected(), 0)

    def test_picking_a_slot_under_system_stores_and_applies_it(self):
        picker = self.picker()
        self.slot_select(picker, "dark", "night")
        self.assertEqual(self.config.get_ui_settings()["theme_dark"], "night")
        self.apply.assert_called_once_with("system", store=self.store, slots=("light", "night"))
        self.assertEqual(self.prefs.win.synced, 1)

    def test_picking_a_slot_under_a_pinned_theme_only_stores_it(self):
        self.config.set_theme("paper")
        picker = self.picker()
        self.slot_select(picker, "light", "pastel")
        self.assertEqual(self.config.get_ui_settings()["theme_light"], "pastel")
        self.apply.assert_not_called()

    def test_an_impossible_slot_index_changes_nothing(self):
        picker = self.picker()
        row = mock.Mock()
        row.get_selected.return_value = 99
        picker.on_slot_selected(row, None, "dark")
        self.assertEqual(self.config.get_ui_settings()["theme_dark"], "dark")
        self.apply.assert_not_called()

    def test_deleting_a_slot_theme_under_system_repaints_the_default(self):
        self.config.set_theme_slot("dark", "night")
        picker = self.picker()
        self.select(picker, "night")
        dialog = picker.ask_delete()
        self.config.set_theme("system")
        dialog.emit("response", "delete")
        self.assertEqual(self.config.get_ui_settings()["theme_dark"], "dark")
        self.apply.assert_called_with("system", store=self.store, slots=("light", "dark"))
        self.assertEqual(picker.selected_id(), "system")

    def test_deleting_a_slot_theme_under_a_pinned_theme_only_resets_the_slot(self):
        self.config.set_theme_slot("light", "paper")
        picker = self.picker()
        self.select(picker, "paper")
        dialog = picker.ask_delete()
        self.config.set_theme("night")
        self.apply.reset_mock()
        dialog.emit("response", "delete")
        self.assertEqual(self.config.get_ui_settings()["theme_light"], "light")
        self.assertEqual(self.config.get_ui_settings()["theme"], "night")
        self.apply.assert_not_called()
        self.assertNotIn("paper", picker.slot_ids["light"])


@needs_display
class CardMenuTests(_PickerCase):
    """The menu on a theme's card acts on that theme (issue 1300)."""

    def menu_of(self, picker, theme_id, keyval=None, state=0):
        """Open a card's menu from the keyboard (Menu by default); the entries it would show."""
        if keyval is None:  # resolved here: Gdk is only imported with a display
            keyval = Gdk.KEY_Menu
        button = picker.card_buttons[theme_id]
        keys = [c for c in button.observe_controllers() if isinstance(c, Gtk.EventControllerKey)]
        if not keys:
            return None
        with mock.patch.object(captures_module, "show_menu") as shown:
            keys[0].emit("key-pressed", keyval, 0, state)
        if not shown.called:
            return None
        self.assertIs(shown.call_args[0][0], button)
        return shown.call_args[0][1]

    @staticmethod
    def labels(entries):
        return [entry and entry[0] for entry in entries]

    def run_entry(self, entries, label):
        callback = next(entry[1] for entry in entries if entry and entry[0] == label)
        return callback()

    def test_built_in_cards_have_no_menu(self):
        picker = self.picker()
        for theme_id in ("system", "light", "dark"):
            self.assertIsNone(self.menu_of(picker, theme_id))

    def test_a_ready_made_card_only_duplicates_and_exports(self):
        picker = self.picker()
        self.assertEqual(self.labels(self.menu_of(picker, "nord")),
                         ["theme.custom.duplicate", "theme.custom.export"])

    def test_your_cards_offer_every_action_with_delete_last(self):
        picker = self.picker()
        entries = self.menu_of(picker, "paper")
        self.assertEqual(self.labels(entries), ["theme.custom.duplicate", "theme.custom.rename",
                                                "theme.custom.export", None, "theme.custom.delete"])
        self.assertEqual(entries[-1][2], "user-trash-symbolic")

    def test_shift_f10_opens_it_too_and_other_keys_do_not(self):
        picker = self.picker()
        self.assertIsNotNone(self.menu_of(picker, "paper", Gdk.KEY_F10, Gdk.ModifierType.SHIFT_MASK))
        self.assertIsNone(self.menu_of(picker, "paper", Gdk.KEY_F10))

    def test_the_card_still_applies_its_theme_on_click(self):
        picker = self.picker()
        picker.card_buttons["paper"].emit("clicked")
        self.assertEqual(self.config.get_ui_settings()["theme"], "paper")

    def test_deleting_a_theme_not_in_use_keeps_the_one_in_use(self):
        self.config.set_theme("night")
        picker = self.picker()
        self.run_entry(self.menu_of(picker, "paper"), "theme.custom.delete")
        dialog = self.dialogs[-1]
        self.assertEqual(dialog.get_heading(), "theme.custom.delete_dialog.title|Paper")
        dialog.emit("response", "cancel")
        self.assertIsNotNone(self.store.get("paper"))
        self.assertIn("paper", picker.card_buttons)
        self.apply.reset_mock()
        dialog.emit("response", "delete")
        self.assertIsNone(self.store.get("paper"))
        self.assertEqual(self.config.get_ui_settings()["theme"], "night")
        self.assertEqual(picker.selected_id(), "night")
        self.assertNotIn("paper", picker.ids)
        self.assertNotIn("paper", picker.card_buttons)
        self.assertTrue(picker.mine_box.get_visible())
        self.apply.assert_not_called()

    def test_deleting_the_theme_in_use_from_its_card_falls_back_to_system(self):
        self.config.set_theme("night")
        picker = self.picker()
        self.run_entry(self.menu_of(picker, "night"), "theme.custom.delete")
        self.dialogs[-1].emit("response", "delete")
        self.assertEqual(self.config.get_ui_settings()["theme"], "system")
        self.assertEqual(picker.selected_id(), "system")
        self.assertTrue(picker.card_buttons["system"].has_css_class("ready-theme-current"))
        self.assertTrue(all(row.get_visible() for row in picker.slot_rows.values()))

    def test_deleting_a_slot_theme_from_its_card_resets_the_slot(self):
        self.config.set_theme_slot("dark", "night")
        picker = self.picker()
        self.run_entry(self.menu_of(picker, "night"), "theme.custom.delete")
        self.dialogs[-1].emit("response", "delete")
        self.assertEqual(self.config.get_ui_settings()["theme_dark"], "dark")
        self.assertNotIn("night", picker.slot_ids["dark"])
        self.assertEqual(picker.slot_rows["dark"].get_selected(), 0)

    def test_the_last_of_your_themes_takes_your_themes_away(self):
        picker = self.picker()
        for theme_id in ("night", "paper"):
            self.run_entry(self.menu_of(picker, theme_id), "theme.custom.delete")
            self.dialogs[-1].emit("response", "delete")
        self.assertFalse(picker.mine_box.get_visible())
        self.assertEqual(picker.selected_id(), "system")

    def test_rename_export_and_duplicate_act_on_the_cards_theme(self):
        self.config.set_theme("night")
        picker = self.picker()
        entries = self.menu_of(picker, "paper")
        dialog = self.run_entry(entries, "theme.custom.rename")
        self.assertEqual(dialog.entry.get_text(), "Paper")
        with mock.patch.object(picker_module.Gtk, "FileDialog") as files, \
                mock.patch.object(picker, "_parent_window", return_value=None):
            self.run_entry(entries, "theme.custom.export")
        files.return_value.set_initial_name.assert_called_once_with(picker_module.export_name("Paper"))
        self.assertEqual(files.return_value.save.call_args[0][-1], "paper")
        copy = self.run_entry(entries, "theme.custom.duplicate")
        self.assertEqual(copy.name, "theme.custom.copy_name|Paper")
        self.assertEqual(self.config.get_ui_settings()["theme"], copy.id)
        self.assertEqual(self.store.get("paper").name, "Paper")

    def test_a_ready_made_cards_duplicate_copies_it(self):
        picker = self.picker()
        copy = self.run_entry(self.menu_of(picker, "nord"), "theme.custom.duplicate")
        self.assertIsNotNone(self.store.get(copy.id))
        self.assertIn(copy.id, picker.card_buttons)


if __name__ == "__main__":
    unittest.main()
