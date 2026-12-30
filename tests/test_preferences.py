"""The preferences dialog, driven the way the settings actually get changed.

`ui/preferences.py` is the largest module in the app and sat at 11%: 1225
statements, of which the suite executed a single module-level helper and
little else. Everything a user changes about OpenEmux passes through here,
and every one of those changes is a signal handler that reads a widget and
writes the config -- so a stub cannot stand in for it. The dialog is built
against a real `ConfigManager` on a throwaway directory and a stand-in window
that only records what it was asked to do.

Nothing here reaches the network, the gamepad devices or a file picker: the
three collaborators that would (`retroachievements.login`, `make_capture_reader`
and `Gtk.FileDialog`) are replaced per test.
"""

import shutil
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display

if HAVE_DISPLAY:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gdk, GLib, Gtk

    Adw.init()

    from openemux.core import retroachievements, rom_importer, save_backup
    from openemux.core.core_options import CoreOption
    from openemux.core.cores import CoreCatalog
    from openemux.core.config import ConfigManager
    from openemux.core.input_actions import GLOBAL_HOTKEY_ACTIONS
    from openemux.core.shaders import ShaderCatalog
    from openemux.ui import preferences as prefs_module
    from openemux.ui.console_folders import ConsoleFolderActions
    from openemux.ui.library_backup import LibraryBackupFlow
    from openemux.ui.preferences import OpenEmuxPreferences


def _built_preferences(window, **kwargs):
    """The dialog with every page built, as these tests read the widgets.

    The dialog builds its pages lazily (issue 1047); the tests of that are
    `LazyPagesTests`, everything else checks what a built page does.
    """
    dialog = OpenEmuxPreferences(window, **kwargs)
    dialog.ensure_all_pages()
    return dialog


class _Core:
    def __init__(self, filename, display_name, version=""):
        self.filename = filename
        self.display_name = display_name
        self.version = version
        self.installed = True


class _CoreCatalog:
    """A catalog with one core for the SNES and nothing anywhere else.

    The empty consoles are the interesting half: the cores page has to say
    "none installed" rather than offer a picker with nothing in it.
    """

    def __init__(self, cores_by_console=None):
        self.cores_by_console = cores_by_console or {
            "SFC": [_Core("snes9x_libretro.so", "Snes9x")]
        }

    def cores_for_console(self, console_id):
        return list(self.cores_by_console.get(console_id, []))

    # Optional cores not downloaded yet (issue 1025): none unless a test adds some.
    downloadable = {}
    names = {}

    def downloadable_for_console(self, console_id):
        return list(self.downloadable.get(console_id, []))

    def display_name_for(self, filename):
        return self.names.get(filename, filename)

    # The real labels (issue 1405), over these cores.
    version_label = staticmethod(lambda name, version: f"{name} {version}")

    def label(self, core):
        return CoreCatalog.label(self, core)

    def label_for(self, filename):
        for cores in self.cores_by_console.values():
            for core in cores:
                if core.filename == filename:
                    return self.label(core)
        return self.display_name_for(filename)


class _RuntimeManager:
    def __init__(self, running=False, active_rom=None):
        self.running = running
        self.active_rom = active_rom

    def is_running(self):
        return self.running


class _Achievements:
    """The window's achievements (issue 1026), recorded."""

    def __init__(self):
        self.on = False
        self.changes = 0

    def enabled(self):
        return self.on

    def account_changed(self):
        self.changes += 1
        return self.on


class _Window:
    """Everything the dialog calls back into, recorded rather than done."""

    def __init__(self, config):
        self.config_manager = config
        self.locale = "en"
        self.current_console = "SFC"
        self.visible_consoles = ["SFC", "FC"]
        self.core_catalog = _CoreCatalog()
        self.shader_catalog = ShaderCatalog(runtime_dir=config.get_runtime_dir())
        self.runtime_manager = _RuntimeManager()
        self.calls = []
        self.capture_active = None
        self._core_repair_running = False
        self.achievements = _Achievements()
        self.theme_fade = _ImmediateFade()
        # The console folders group (issue 1147) asks what is running.
        self.imports = SimpleNamespace(running=False)
        self._cover_sync_running = False
        self._scan_running = False
        self._share_coordinator = None
        self.folder_actions = ConsoleFolderActions(self)
        self.library_backup = LibraryBackupFlow(self)

    def t(self, key, **kwargs):
        return key

    def set_input_capture_active(self, active):
        self.capture_active = active

    # Held: a test sets this to keep an optional core's "download" pending.
    hold_core_downloads = False

    def set_console_core(self, console, core_filename, on_done=None):
        def _apply(applied=True):
            if applied:
                self.config_manager.set_console_core_override(console, core_filename)
            if on_done is not None:
                on_done(applied)

        if self.hold_core_downloads:
            self.held_core_download = _apply
            return
        _apply()

    def __getattr__(self, name):
        # Every remaining collaborator is a notification the dialog sends and
        # never reads back, so one recorder covers all of them.
        if name.startswith("__"):
            raise AttributeError(name)

        def _record(*args, **kwargs):
            self.calls.append((name, args, kwargs))

        return _record


class _ImmediateFade:
    """The window's theme crossfade, applying the change at once."""

    def run(self, change):
        change()


def _group_titles(root):
    """The titles of the preferences groups under ``root``, in order."""
    groups = []
    stack = [root.get_first_child()]
    while stack:
        widget = stack.pop()
        while widget is not None:
            if isinstance(widget, Adw.PreferencesGroup):
                groups.append(widget.get_title())
            elif widget.get_first_child() is not None:
                stack.append(widget.get_first_child())
            widget = widget.get_next_sibling()
    return groups


class _PreferencesCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.config = ConfigManager(self.tmp / "config.yaml")
        self.config.set_roms_path(str(self.tmp / "roms"))
        self.win = _Window(self.config)
        self.prefs = _built_preferences(self.win)

    def called(self, name):
        return [call for call in self.win.calls if call[0] == name]

    def toasts(self):
        """What the dialog said, in order."""
        return self.shown_toasts

    def setUpToastCapture(self):
        self.shown_toasts = []
        patcher = mock.patch.object(
            self.prefs, "_toast", lambda text, timeout=3: self.shown_toasts.append(text)
        )
        patcher.start()
        self.addCleanup(patcher.stop)


@needs_display
class TheDialogOpensOnEverythingItOwnsTests(_PreferencesCase):
    def test_all_eight_pages_are_built(self):
        # AI Agents (issue 1031), and Accounts for every sign-in.
        self.assertEqual(
            sorted(self.prefs._pages),
            ["accounts", "agents", "bios", "cores", "input", "library", "system", "video"],
        )

    def test_a_named_page_can_be_opened_straight_away(self):
        self.prefs.show_page("input")
        self.assertIs(self.prefs.get_visible_page(), self.prefs._pages["input"])

    def test_an_unknown_page_name_leaves_the_dialog_where_it_was(self):
        before = self.prefs.get_visible_page()
        self.prefs.show_page("nonsense")
        self.assertIs(self.prefs.get_visible_page(), before)

    def test_closing_releases_the_gamepad_and_the_exclusive_capture(self):
        reader = mock.Mock()
        self.prefs._gamepad_reader = reader
        self.prefs._on_closed()
        reader.stop.assert_called_once()
        self.assertIsNone(self.prefs._gamepad_reader)
        self.assertFalse(self.win.capture_active)

    def test_a_portable_install_gets_the_import_group_on_the_system_page(self):
        # Issue #768. Off a portable install (this run) there is none.
        group = Adw.PreferencesGroup(title="Portable")
        with mock.patch.object(prefs_module.PortableImportGroup, "build", return_value=group):
            prefs = _built_preferences(self.win)
        self.assertIs(group.get_ancestor(Adw.PreferencesPage), prefs._pages["system"])

    def test_a_toast_reaches_the_dialog(self):
        # The dialog carries its own toast overlay, so this is the one place
        # a message does not go through the window.
        self.prefs._toast("hello", timeout=1)


@needs_display
class TheLibraryPageTests(_PreferencesCase):
    def test_the_roms_row_shows_the_configured_folder(self):
        self.assertEqual(
            self.prefs._roms_path_row.get_subtitle(), str(self.config.get_roms_path())
        )

    def test_a_new_roms_folder_is_reflected_on_demand(self):
        self.config.set_roms_path(str(self.tmp / "elsewhere"))
        self.prefs.refresh_roms_path()
        self.assertEqual(
            self.prefs._roms_path_row.get_subtitle(), str(self.tmp / "elsewhere")
        )

    def test_switching_the_import_mode_to_link_is_stored(self):
        row = self.prefs._import_mode_row
        row.set_selected(self.prefs._import_modes.index(rom_importer.IMPORT_LINK))
        self.assertEqual(self.config.get_import_mode(), rom_importer.IMPORT_LINK)

    def test_an_out_of_range_import_selection_stores_nothing(self):
        before = self.config.get_import_mode()
        row = mock.Mock()
        row.get_selected.return_value = 99
        self.prefs._on_import_mode_changed(row)
        self.assertEqual(self.config.get_import_mode(), before)


@needs_display
class TheConsoleOrderRowsTests(_PreferencesCase):
    """Issue #386: the arrangement has to be reachable without dragging."""

    def rows(self):
        return [row.get_title() for row in self.prefs._console_order_rows]

    def test_the_consoles_with_games_are_listed(self):
        titles = self.rows()
        self.assertTrue(any(title.startswith("SFC") for title in titles))
        self.assertTrue(any(title.startswith("FC") for title in titles))

    def test_a_console_with_no_games_says_so_but_keeps_its_slot(self):
        self.config.set_console_order(["MD", "SFC", "FC"])
        self.prefs._rebuild_console_order_rows()
        by_console = {
            row.get_title().split(" - ")[0]: row for row in self.prefs._console_order_rows
        }
        self.assertIn("MD", by_console)
        self.assertEqual(
            by_console["MD"].get_subtitle(), "prefs.console_order.no_games"
        )
        self.assertEqual(by_console["SFC"].get_subtitle(), "")

    def test_moving_a_console_down_tells_the_window_the_new_order(self):
        before, _ = self.prefs._console_order_list()
        self.prefs._console_reorderer.move(before[0], "down")
        order = self.called("reorder_consoles")[-1][1][0]
        self.assertEqual(order[:2], [before[1], before[0]])

    def test_moving_the_first_console_up_changes_nothing(self):
        first = self.prefs._console_order_list()[0][0]
        self.prefs._console_reorderer.move(first, "up")
        self.assertEqual(self.called("reorder_consoles"), [])

    def test_a_drag_keeps_the_consoles_with_no_games_in_the_stored_order(self):
        # Issue 1048: the list is the whole arrangement, so a drop stores it all.
        self.config.set_console_order(["MD", "SFC", "FC"])
        self.prefs._rebuild_console_order_rows()
        consoles, _ = self.prefs._console_order_list()
        reorderer = self.prefs._console_reorderer
        target = consoles[0]
        with mock.patch.object(Adw.ActionRow, "get_height", return_value=50):
            reorderer._on_drop(
                "console:" + consoles[-1], reorderer.row_for(target), target, 5
            )
        order = self.called("reorder_consoles")[-1][1][0]
        self.assertEqual(order[0], consoles[-1])
        self.assertIn("MD", order)

    def test_no_row_has_arrow_buttons(self):
        for row in self.prefs._console_order_rows + self.prefs._provider_rows:
            icons = [
                w.get_icon_name() for w in _descendants(row) if isinstance(w, Gtk.Button)
            ]
            self.assertNotIn("go-up-symbolic", icons)
            self.assertNotIn("go-down-symbolic", icons)

    def test_restoring_clears_the_stored_order(self):
        self.config.set_console_order(["MD", "SFC"])
        self.prefs._restore_console_order()
        self.assertEqual(self.config.get_console_order(), [])
        self.assertEqual(self.called("reorder_consoles")[-1][1][0], [])

    def test_an_empty_library_with_no_stored_order_says_there_is_nothing(self):
        self.win.visible_consoles = []
        self.config.set_console_order([])
        self.prefs._rebuild_console_order_rows()
        self.assertEqual(len(self.prefs._console_order_rows), 1)
        self.assertEqual(
            self.prefs._console_order_rows[0].get_title(), "prefs.console_order.empty"
        )


@needs_display
class GameInfoSourcesTests(_PreferencesCase):
    """Settings > Library > "Game info" (issue 1217): the sources in order,
    each with a switch."""

    def _ids(self):
        return [entry["id"] for entry in self.config.get_metadata_sources()]

    def test_every_source_gets_a_row(self):
        self.assertEqual(len(self.prefs._game_info_rows), len(self.config.get_metadata_sources()))
        self.assertIs(self.prefs._game_info_focus_row, self.prefs._game_info_rows[0])
        self.assertIs(self.prefs._game_info_reorderer.autoscroll, self.prefs._library_autoscroll)

    def test_moving_a_source_reorders_the_list(self):
        before = self._ids()
        self.prefs._game_info_reorderer.move(before[1], "up")
        self.assertEqual(self._ids(), [before[1], before[0], *before[2:]])
        self.assertEqual(len(self.prefs._game_info_rows), len(before))

    def test_a_switch_turns_a_source_off_and_keeps_it_on_a_move(self):
        first, second, *rest = self._ids()
        self.prefs._set_game_info_enabled(second, False)
        self.prefs._apply_game_info_order([second, first, *rest], second)
        self.assertEqual(self.config.get_metadata_sources()[0], {"id": second, "enabled": False})
        switch = next(w for w in _walk(self.prefs._game_info_rows[0]) if isinstance(w, Gtk.Switch))
        self.assertFalse(switch.get_active())
        switch.set_active(True)
        self.assertTrue(self.config.get_metadata_sources()[0]["enabled"])

    def test_an_order_missing_a_source_keeps_it(self):
        first, second, third = self._ids()
        self.prefs._apply_game_info_order([second], second)
        self.assertEqual(self._ids(), [second, first, third])


@needs_display
class TheArtworkProviderRowsTests(_PreferencesCase):
    def test_every_configured_provider_gets_a_row(self):
        self.assertEqual(
            len(self.prefs._provider_rows), len(self.config.get_artwork_providers())
        )

    def test_moving_a_provider_up_reorders_the_stored_chain(self):
        before = [p["id"] for p in self.config.get_artwork_providers()]
        self.prefs._provider_reorderer.move(before[1], "up")
        after = [p["id"] for p in self.config.get_artwork_providers()]
        self.assertEqual(after[:2], [before[1], before[0]])

    def test_moving_the_first_provider_up_is_a_no_op(self):
        before = [p["id"] for p in self.config.get_artwork_providers()]
        self.prefs._provider_reorderer.move(before[0], "up")
        self.assertEqual([p["id"] for p in self.config.get_artwork_providers()], before)

    def test_moving_the_last_provider_down_is_a_no_op(self):
        providers = self.config.get_artwork_providers()
        self.prefs._provider_reorderer.move(providers[-1]["id"], "down")
        self.assertEqual(
            [p["id"] for p in self.config.get_artwork_providers()],
            [p["id"] for p in providers],
        )

    def test_a_provider_dragged_to_the_top_keeps_its_switch(self):
        # Issue 1048: the switch travels with its provider.
        providers = self.config.get_artwork_providers()
        last = providers[-1]["id"]
        self.prefs._set_provider_enabled(last, False)
        reorderer = self.prefs._provider_reorderer
        first = providers[0]["id"]
        with mock.patch.object(Adw.ActionRow, "get_height", return_value=50):
            reorderer._on_drop("provider:" + last, reorderer.row_for(first), first, 5)
        after = self.config.get_artwork_providers()
        self.assertEqual(after[0]["id"], last)
        self.assertFalse(after[0]["enabled"])
        self.assertEqual(len(after), len(providers))

    def test_an_order_missing_a_provider_keeps_it_at_the_end(self):
        providers = [p["id"] for p in self.config.get_artwork_providers()]
        self.prefs._apply_provider_order([providers[1]], providers[1])
        after = [p["id"] for p in self.config.get_artwork_providers()]
        self.assertEqual(after[0], providers[1])
        self.assertEqual(sorted(after), sorted(providers))

    def test_the_library_page_scrolls_while_dragging(self):
        self.assertIsNotNone(self.prefs._library_autoscroll)
        self.assertIs(self.prefs._console_reorderer.autoscroll, self.prefs._library_autoscroll)
        self.assertIs(self.prefs._provider_reorderer.autoscroll, self.prefs._library_autoscroll)

    def _suffix_kinds(self, row):
        """The row's switch, account button and menu, in the order shown."""
        kinds = []
        for widget in _walk(row):
            if isinstance(widget, Gtk.Switch):
                kinds.append("switch")
            elif isinstance(widget, Gtk.MenuButton):
                kinds.append("menu")
            elif (
                isinstance(widget, Gtk.Button)
                and widget.get_icon_name() == "system-users-symbolic"
            ):
                kinds.append("account")
        return kinds

    def _assert_switches_line_up(self):
        # Issue 1139: every row ends with switch + menu, so the switches form
        # one column; ScreenScraper's account button goes before its switch.
        rows = self.prefs._provider_rows
        self.assertGreater(len(rows), 1)
        ids = [p["id"] for p in self.config.get_artwork_providers()]
        self.assertIn("screenscraper", ids)
        self.assertEqual(len(ids), len(rows))
        for provider_id, row in zip(ids, rows):
            expected = ["switch", "menu"]
            if provider_id == "screenscraper":
                expected = ["account"] + expected
            self.assertEqual(self._suffix_kinds(row), expected, provider_id)

    def test_every_provider_row_ends_with_its_switch_and_menu(self):
        self._assert_switches_line_up()

    def test_the_switches_still_line_up_after_a_reorder(self):
        ids = [p["id"] for p in self.config.get_artwork_providers()]
        self.prefs._apply_provider_order(list(reversed(ids)), ids[-1])
        self.assertEqual(
            [p["id"] for p in self.config.get_artwork_providers()], list(reversed(ids))
        )
        self._assert_switches_line_up()

    def test_disabling_a_provider_is_stored(self):
        provider_id = self.config.get_artwork_providers()[0]["id"]
        self.prefs._set_provider_enabled(provider_id, False)
        stored = {p["id"]: p for p in self.config.get_artwork_providers()}
        self.assertFalse(stored[provider_id]["enabled"])


@needs_display
class TheScreenScraperAccountTests(_PreferencesCase):
    def _set_screenscraper(self, enabled):
        providers = self.config.get_artwork_providers()
        for entry in providers:
            if entry["id"] == "screenscraper":
                entry["enabled"] = enabled
        self.config.set_artwork_providers(providers)
        self.prefs._update_screenscraper_rows_visibility()

    def test_typing_a_username_stores_it_as_it_is_typed(self):
        self.prefs._ss_user_row.set_text("player1")
        self.assertEqual(
            self.config.get_cover_sync_settings()["screenscraper_user"], "player1"
        )

    def test_the_password_is_stored_too(self):
        self.prefs._ss_password_row.set_text("hunter2")
        self.assertEqual(
            self.config.get_cover_sync_settings()["screenscraper_password"], "hunter2"
        )

    def test_the_developer_credential_lives_behind_the_advanced_expander(self):
        self.assertFalse(self.prefs._ss_advanced_row.get_expanded())
        self.prefs._ss_devid_row.set_text("devid")
        self.prefs._ss_devpassword_row.set_text("devpass")
        settings = self.config.get_cover_sync_settings()
        self.assertEqual(settings["screenscraper_devid"], "devid")
        self.assertEqual(settings["screenscraper_devpassword"], "devpass")

    def test_the_account_rows_stay_when_the_provider_is_off_and_a_row_says_so(self):
        self._set_screenscraper(False)
        self.assertTrue(self.prefs._ss_user_row.get_visible())
        self.assertTrue(self.prefs._ss_advanced_row.get_visible())
        self.assertTrue(self.prefs._ss_off_row.get_visible())
        self._set_screenscraper(True)
        self.assertFalse(self.prefs._ss_off_row.get_visible())

    def test_switching_the_provider_off_on_the_library_page_reaches_the_accounts_page(self):
        self.prefs._set_provider_enabled("screenscraper", False)
        self.assertTrue(self.prefs._ss_off_row.get_visible())

    def test_a_build_with_no_embedded_credential_asks_for_one(self):
        self.prefs._ss_embedded = False
        self._set_screenscraper(True)
        self.assertTrue(self.prefs._ss_hint_row.get_visible())
        self.assertFalse(self.prefs._ss_embedded_hint_row.get_visible())

    def test_an_official_build_says_it_is_ready_to_use_instead(self):
        self.prefs._ss_embedded = True
        self._set_screenscraper(True)
        self.assertFalse(self.prefs._ss_hint_row.get_visible())
        self.assertTrue(self.prefs._ss_embedded_hint_row.get_visible())


@needs_display
class TheAccountsPageTests(_PreferencesCase):
    def test_it_holds_screenscraper_then_retroachievements(self):
        self.assertEqual(
            _group_titles(self.prefs._pages["accounts"]),
            ["prefs.group.screenscraper", "prefs.group.achievements"],
        )

    def test_no_other_page_holds_an_account(self):
        for name, page in self.prefs._pages.items():
            if name == "accounts":
                continue
            titles = _group_titles(page)
            self.assertNotIn("prefs.group.screenscraper", titles, name)
            self.assertNotIn("prefs.group.achievements", titles, name)

    def test_the_system_page_ends_with_troubleshooting(self):
        self.assertEqual(
            _group_titles(self.prefs._pages["system"])[-1], "prefs.group.troubleshooting"
        )

    def test_the_focus_row_is_the_username_signed_out_and_the_key_signed_in(self):
        self.assertIs(self.prefs._achievements_focus_row, self.prefs._cheevos_user_row)
        self.config.achievements.set_account("player1", "token")
        self.prefs._refresh_achievements()
        self.assertIs(self.prefs._achievements_focus_row, self.prefs._cheevos_key_row)
        self.assertIsNotNone(self.prefs._cheevos_hardcore_row)


@needs_display
class TheLibraryPageLayoutTests(_PreferencesCase):
    def test_the_groups_in_order(self):
        self.assertEqual(
            _group_titles(self.prefs._pages["library"]),
            [
                "prefs.group.roms_folder",
                "prefs.group.games",
                "prefs.group.console_order",
                "prefs.group.artwork",
                "prefs.group.game_info",
                "prefs.group.maintenance",
                "setup_import.group",
                "prefs.group.share",
            ],
        )

    def test_view_mode_and_sort_order_sit_in_the_games_group(self):
        games = self.prefs._click_opens_details_row.get_ancestor(Adw.PreferencesGroup)
        self.assertIs(self.prefs._view_mode_combo.get_ancestor(Adw.PreferencesGroup), games)
        self.assertIs(self.prefs._sort_combo.get_ancestor(Adw.PreferencesGroup), games)

    def test_sync_covers_heads_the_artwork_group_and_stays_first(self):
        group = self.prefs._providers_group
        self.assertIs(self.prefs._sync_covers_row.get_ancestor(Adw.PreferencesGroup), group)
        # A reorder rebuilds the provider rows; the sync row stays above them.
        order = [entry["id"] for entry in self.config.get_artwork_providers()]
        self.prefs._apply_provider_order(list(reversed(order)), order[-1])
        rows = [row for row in _walk(group) if isinstance(row, Adw.ActionRow)]
        self.assertIs(rows[0], self.prefs._sync_covers_row)

    def test_sync_covers_opens_the_sync_dialog(self):
        self.prefs._sync_covers_row.emit("activated")
        self.assertEqual(len(self.called("_show_sync_covers_dialog")), 1)


@needs_display
class PlacesTests(_PreferencesCase):
    def setUp(self):
        super().setUp()
        self.focused = []
        patcher = mock.patch.object(Gtk.Widget, "grab_focus", lambda w: self.focused.append(w))
        patcher.start()
        self.addCleanup(patcher.stop)

    def _drain(self):
        context = GLib.MainContext.default()
        while context.pending():
            context.iteration(False)

    def test_each_place_opens_its_page_and_focuses_its_row(self):
        expected = {
            "artwork": ("library", lambda: self.prefs._sync_covers_row),
            "screenscraper": ("accounts", lambda: self.prefs._ss_user_row),
            "achievements": ("accounts", lambda: self.prefs._cheevos_user_row),
            # The tip bar's "Show me" (issue 1299).
            "shaders": ("video", lambda: self.prefs._shaders_nav_row),
            "wallpaper": ("system", lambda: self.prefs.wallpaper_rows.row),
            "agents": ("agents", lambda: self.prefs._agents_row),
        }
        for place, (page, row) in expected.items():
            self.focused.clear()
            self.prefs.show_place(place)
            self._drain()
            self.assertIs(self.prefs.get_visible_page(), self.prefs._pages[page], place)
            self.assertIn(row(), self.focused, place)

    def test_hardcore_focuses_the_switch_once_signed_in(self):
        self.config.achievements.set_account("player1", "token")
        self.prefs._refresh_achievements()
        self.prefs.show_place("hardcore")
        self._drain()
        self.assertIn(self.prefs._cheevos_hardcore_row, self.focused)

    def test_a_place_whose_row_is_not_there_only_opens_the_page(self):
        # Signed out, there is no hardcore switch to focus.
        self.prefs.show_place("hardcore")
        self._drain()
        self.assertIs(self.prefs.get_visible_page(), self.prefs._pages["accounts"])
        self.assertEqual(self.focused, [])

    def test_the_wallpaper_place_has_no_row_before_the_system_page_is_built(self):
        self.prefs.wallpaper_rows = None
        self.assertIsNone(self.prefs._wallpaper_focus_row)

    def test_an_unknown_place_leaves_the_dialog_as_it_is(self):
        before = self.prefs.get_visible_page()
        self.prefs.show_place("nowhere")
        self.assertIs(self.prefs.get_visible_page(), before)

    def test_the_off_row_leads_to_the_provider_switch(self):
        self.prefs._ss_off_row.emit("activated")
        self._drain()
        self.assertIs(self.prefs.get_visible_page(), self.prefs._pages["library"])
        self.assertIn(self.prefs._sync_covers_row, self.focused)

    def test_the_screenscraper_provider_row_leads_to_its_account(self):
        buttons = [
            widget
            for row in self.prefs._provider_rows
            for widget in _walk(row)
            if isinstance(widget, Gtk.Button)
            and widget.get_icon_name() == "system-users-symbolic"
        ]
        self.assertEqual(len(buttons), 1)
        self.assertEqual(buttons[0].get_tooltip_text(), "prefs.screenscraper.account_button")
        buttons[0].emit("clicked")
        self._drain()
        self.assertIs(self.prefs.get_visible_page(), self.prefs._pages["accounts"])
        self.assertIn(self.prefs._ss_user_row, self.focused)


@needs_display
class TheBiosPageTests(_PreferencesCase):
    def test_a_console_with_requirements_gets_an_expander_with_a_tally(self):
        rows = self.prefs._bios_rows
        self.assertTrue(rows)
        titles = [row.get_title() for row in rows]
        self.assertTrue(any("—" in title for title in titles))
        self.assertRegex(rows[0].get_subtitle(), r"^\d+/\d+$")

    def test_the_consoles_are_in_the_canonical_order(self):
        # Grouped by maker (issue 1420), not by the ids' spelling.
        from openemux.core.systems import console_sort_key

        consoles = [row._bios_console for row in self.prefs._bios_rows]
        self.assertGreater(len(consoles), 1)
        self.assertEqual(consoles, sorted(consoles, key=console_sort_key))
        self.assertNotEqual(consoles, sorted(consoles))

    def test_reloading_says_so_when_the_user_asked_for_it(self):
        self.setUpToastCapture()
        self.prefs._reload_bios(show_toast=True)
        self.assertEqual(self.toasts(), ["bios.reloaded"])

    def test_reloading_on_open_says_nothing(self):
        self.setUpToastCapture()
        self.prefs._reload_bios(show_toast=False)
        self.assertEqual(self.toasts(), [])

    def test_a_library_with_no_bios_requirements_says_so(self):
        with mock.patch.object(prefs_module, "scan_all_bios_status", return_value={}):
            self.prefs._reload_bios()
        self.assertEqual(len(self.prefs._bios_rows), 1)
        self.assertEqual(self.prefs._bios_rows[0].get_title(), "bios.no_requirements")

    def test_the_bios_page_can_open_on_a_console(self):
        # Issue 911: the console page's banner lands on the right row.
        row = self.prefs._bios_rows[0]
        console = row._bios_console
        self.assertFalse(row.get_expanded())
        self.assertTrue(self.prefs.show_bios_console(console))
        self.assertTrue(row.get_expanded())
        self.assertFalse(self.prefs.show_bios_console("NOPE"))

    def test_an_import_re_checks_the_window_warnings(self):
        summary = {"console": "PS", "imported": [], "rejected": []}
        self.prefs._set_bios_import_running(True)
        with mock.patch.object(self.prefs, "_build_bios_import_summary") as build:
            self.prefs._on_bios_import_done(summary)
        build.return_value.present.assert_called_once()
        self.assertFalse(self.prefs._bios_import_running)
        self.assertEqual(self.called("sync_bios_warnings"), [("sync_bios_warnings", (["PS"],), {})])


def _descendants(root):
    stack = [root]
    while stack:
        widget = stack.pop()
        yield widget
        children = []
        child = widget.get_first_child()
        while child is not None:
            children.append(child)
            child = child.get_next_sibling()
        stack.extend(reversed(children))  # depth first, in on-screen order


@needs_display
class BiosImportTests(_PreferencesCase):
    """Issue 667: one Import button per console, a summary, the rows refreshed."""

    def setUp(self):
        super().setUp()
        self.dialogs = []
        patcher = mock.patch.object(prefs_module.Gtk, "FileDialog", self._dialog_factory)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _dialog_factory(self):
        dialog = mock.Mock()
        self.dialogs.append(dialog)
        return dialog

    def expander(self, console_id):
        return next(r for r in self.prefs._bios_rows if r.get_title().startswith(f"{console_id} "))

    def chosen(self, paths):
        dialog = mock.Mock()
        files = mock.Mock()
        files.get_n_items.return_value = len(paths)
        items = []
        for path in paths:
            item = mock.Mock()
            item.get_path.return_value = path
            items.append(item)
        files.get_item.side_effect = lambda i: items[i]
        dialog.open_multiple_finish.return_value = files
        return dialog

    def summary(self, imported=(), rejected=()):
        return {"console": "PS", "imported": list(imported), "rejected": list(rejected)}

    def rows_of(self, dialog):
        return [w for w in _descendants(dialog.get_extra_child()) if isinstance(w, Adw.ActionRow)]

    def section_labels(self, dialog):
        return [
            w.get_label() for w in _descendants(dialog.get_extra_child())
            if isinstance(w, Gtk.Label) and w.has_css_class("heading")
        ]

    def test_the_header_keeps_only_the_reload_button(self):
        suffix = self.prefs._bios_group.get_header_suffix()
        self.assertIs(suffix, self.prefs._bios_reload_btn)
        self.assertEqual(suffix.get_icon_name(), "view-refresh-symbolic")

    def test_every_console_row_has_an_import_button(self):
        consoles = {r.get_title().split(" ")[0] for r in self.prefs._bios_rows}
        self.assertEqual(set(self.prefs._bios_import_buttons), consoles)
        button = self.prefs._bios_import_buttons["PS"]
        self.assertEqual(button.get_label(), "bios.import.button")
        self.assertIn(button, list(_descendants(self.expander("PS"))))

    def test_import_opens_a_multi_file_chooser_for_that_console(self):
        self.prefs._bios_import_buttons["LYNX"].emit("clicked")
        dialog = self.dialogs[-1]
        dialog.set_title.assert_called_once_with("bios.import.dialog_title")
        args = dialog.open_multiple.call_args.args
        self.assertEqual(args[2], self.prefs._on_bios_files_chosen)
        self.assertEqual(args[3], "LYNX")

    def test_show_folder_is_the_last_row_of_each_console_and_opens_it(self):
        rows = [
            w for w in _descendants(self.expander("PS"))
            if isinstance(w, Adw.ActionRow) and w.get_title() == "bios.show_folder"
        ]
        self.assertEqual(len(rows), 1)
        rows[0].emit("activated")
        self.assertEqual(self.called("_open_console_bios_folder"), [("_open_console_bios_folder", ("PS",), {})])

    def test_a_dismissed_chooser_does_nothing(self):
        dialog = mock.Mock()
        dialog.open_multiple_finish.side_effect = GLib.Error("dismissed")
        with mock.patch.object(prefs_module, "import_bios_files_async") as run:
            self.prefs._on_bios_files_chosen(dialog, None, "PS")
        run.assert_not_called()

    def test_no_files_or_no_local_paths_do_nothing(self):
        dialog = mock.Mock()
        dialog.open_multiple_finish.return_value = None
        with mock.patch.object(prefs_module, "import_bios_files_async") as run:
            self.prefs._on_bios_files_chosen(dialog, None, "PS")
            self.prefs._on_bios_files_chosen(self.chosen([None]), None, "PS")
        run.assert_not_called()

    def test_chosen_files_import_with_the_buttons_held_until_done(self):
        with mock.patch.object(prefs_module, "import_bios_files_async") as run, \
                mock.patch.object(prefs_module.GLib, "idle_add") as idle:
            self.prefs._on_bios_files_chosen(self.chosen(["/x/scph5501.bin"]), None, "PS")
            paths, config, console, on_done = run.call_args.args
            self.assertEqual((paths, config, console), (["/x/scph5501.bin"], self.config, "PS"))
            self.assertFalse(self.prefs._bios_import_buttons["PS"].get_sensitive())
            # A reload meanwhile builds the new buttons held too.
            self.prefs._reload_bios()
            self.assertFalse(self.prefs._bios_import_buttons["LYNX"].get_sensitive())
            on_done("summary")
        idle.assert_called_once_with(self.prefs._on_bios_import_done, "summary")

    def test_the_import_refreshes_the_rows_and_presents_the_summary(self):
        bios_dir = self.config.get_console_bios_dir("LYNX")
        self.assertTrue(self.expander("LYNX").get_subtitle().startswith("0/"))
        self.prefs._set_bios_import_running(True)
        bios_dir.mkdir(parents=True, exist_ok=True)
        (bios_dir / "lynxboot.img").write_bytes(b"x")
        built = mock.Mock()
        with mock.patch.object(self.prefs, "_build_bios_import_summary", return_value=built), \
                mock.patch.object(self.prefs, "get_root", return_value=mock.Mock()):
            result = self.prefs._on_bios_import_done(self.summary())
        self.assertEqual(result, GLib.SOURCE_REMOVE)
        self.assertTrue(self.expander("LYNX").get_subtitle().startswith("1/"))
        self.assertTrue(self.prefs._bios_import_buttons["LYNX"].get_sensitive())
        built.present.assert_called_once_with(self.prefs)

    def test_a_summary_after_settings_closed_goes_to_the_main_window(self):
        built = mock.Mock()
        with mock.patch.object(self.prefs, "_build_bios_import_summary", return_value=built), \
                mock.patch.object(self.prefs, "get_root", return_value=None):
            self.prefs._on_bios_import_done(self.summary())
        built.present.assert_called_once_with(self.prefs.win)

    def test_headings_follow_the_outcome(self):
        heading = self.prefs._bios_import_heading
        self.assertEqual(heading(1, 1), "bios.import.heading_one")
        self.assertEqual(heading(2, 2), "bios.import.heading_all")
        self.assertEqual(heading(1, 3), "bios.import.heading_some")
        self.assertEqual(heading(0, 2), "bios.import.heading_none")

    def test_all_imported_has_no_body_and_no_rejected_section(self):
        dialog = self.prefs._build_bios_import_summary(self.summary(imported=[
            {"source": "/x/a", "name": "scph5501.bin", "replaced": False},
            {"source": "/x/b", "name": "scph1001.bin", "replaced": True},
        ]))
        self.assertEqual(dialog.get_body(), "")
        self.assertEqual(self.section_labels(dialog), ["bios.import.section_imported"])
        rows = self.rows_of(dialog)
        self.assertEqual([r.get_title() for r in rows], ["scph5501.bin", "scph1001.bin"])
        self.assertIn(rows[0].get_subtitle(), (None, ""))
        self.assertEqual(rows[1].get_subtitle(), "bios.import.replaced")
        self.assertEqual(dialog.get_close_response(), "ok")

    def test_rejections_carry_their_reason_and_the_expected_names(self):
        dialog = self.prefs._build_bios_import_summary(self.summary(rejected=[
            {"source": "/x/1", "name": "readme.txt", "reason": "unknown", "consoles": [], "error": None},
            {"source": "/x/2", "name": "lynxboot.img", "reason": "other_console",
             "consoles": ["LYNX"], "error": None},
            {"source": "/x/3", "name": "scph5501.bin", "reason": "error", "consoles": [],
             "error": "Permission denied"},
        ]))
        self.assertEqual(dialog.get_heading(), "bios.import.heading_none")
        self.assertEqual(dialog.get_body(), "bios.import.body")
        self.assertEqual(self.section_labels(dialog), ["bios.import.section_rejected"])
        self.assertEqual(
            [r.get_subtitle() for r in self.rows_of(dialog)],
            ["bios.import.reason_unknown", "bios.import.reason_other_console",
             "bios.import.reason_error"],
        )

    def test_the_reasons_are_filled_in_with_real_text(self):
        self.prefs.t = lambda key, **kw: f"{key}:{sorted(kw.items())}"
        reason = self.prefs._bios_rejection_reason
        self.assertIn("Permission denied", reason(
            {"reason": "error", "error": "Permission denied"}, "PS"))
        self.assertIn("Atari Lynx", reason(
            {"reason": "other_console", "consoles": ["LYNX"]}, "PS"))
        self.assertIn("PlayStation", reason({"reason": "unknown"}, "PS"))
        not_bios = reason({"reason": "not_bios"}, "PS2")
        self.assertTrue(not_bios.startswith("bios.import.reason_not_bios:"))
        self.assertIn("PlayStation 2", not_bios)


def _console_box(root):
    """The box the console factory built, wherever GTK parented it."""
    stack = [root]
    while stack:
        widget = stack.pop()
        child = widget.get_first_child()
        while child is not None:
            if isinstance(child, Gtk.Label) and " — " in child.get_label():
                return child.get_parent()
            stack.append(child)
            child = child.get_next_sibling()
    raise AssertionError("the console factory never ran")


@needs_display
class TheComboIconFactoriesTests(_PreferencesCase):
    """The list factories only run when GTK binds a real `Gtk.ListItem`.

    There is no way to build one by hand, so the factory is driven through a
    live `Gtk.ListView` -- which is what caught the closed-state factory
    resolving a device by list position in the first place.
    """

    def _bound_rows(self, combo_row, strings):
        view = Gtk.ListView(
            model=Gtk.SingleSelection(model=Gtk.StringList.new(strings)),
            factory=combo_row.get_factory(),
        )
        window = Gtk.Window()
        self.addCleanup(window.destroy)
        scroller = Gtk.ScrolledWindow()
        scroller.set_child(view)
        window.set_child(scroller)
        window.set_default_size(320, 320)
        window.present()
        context = GLib.MainContext.default()
        while context.pending():
            context.iteration(False)
        rows = []
        row = view.get_first_child()
        while row is not None:
            rows.append(row.get_first_child())
            row = row.get_next_sibling()
        return rows

    def test_a_console_row_shows_its_icon_and_its_full_name(self):
        boxes = self._bound_rows(self.prefs._console_combo, ["SFC", "FC"])
        labels = [box.get_last_child().get_label() for box in boxes]
        self.assertTrue(labels[0].startswith("SFC — "))
        self.assertTrue(labels[1].startswith("FC — "))

    def test_the_device_rows_are_resolved_by_label_not_by_position(self):
        # Issue behind the comment in _apply_device_icon_factory: the
        # closed-state factory has no valid list position to read.
        boxes = self._bound_rows(
            self.prefs._device_combo,
            ["input.device.gamepad_p1", "input.device.keyboard"],
        )
        icons = [box.get_first_child().get_icon_name() for box in boxes]
        self.assertEqual(
            icons, ["input-gaming-symbolic", "input-keyboard-symbolic"]
        )

    def _closed_state_box(self, combo_row, strings, selections):
        """The widget the closed row shows, after each of ``selections``.

        A `Gtk.DropDown` binds one list item for its closed state and rebinds
        that same widget whenever the selection changes, which is the only way
        to reach the rebind from a test.
        """
        drop = Gtk.DropDown(
            model=Gtk.StringList.new(strings), factory=combo_row.get_factory()
        )
        window = Gtk.Window()
        self.addCleanup(window.destroy)
        window.set_child(drop)
        window.present()
        context = GLib.MainContext.default()
        for index in selections:
            drop.set_selected(index)
            while context.pending():
                context.iteration(False)
        return _console_box(drop)

    def test_the_closed_row_is_rebuilt_on_every_change_not_appended_to(self):
        # GTK rebinds the same widget, so without the clear the row would grow
        # an icon and a label for every console ever selected.
        box = self._closed_state_box(
            self.prefs._console_combo, ["SFC", "FC", "MD"], [0, 1, 2]
        )
        children = []
        child = box.get_first_child()
        while child is not None:
            children.append(child)
            child = child.get_next_sibling()
        self.assertEqual(len(children), 2)
        self.assertTrue(children[-1].get_label().startswith("MD — "))

    def test_a_label_no_device_claims_falls_back_to_the_keyboard(self):
        boxes = self._bound_rows(self.prefs._device_combo, ["something else"])
        self.assertEqual(
            boxes[0].get_first_child().get_icon_name(), "input-keyboard-symbolic"
        )


@needs_display
class TheInputPageSelectorsTests(_PreferencesCase):
    def test_the_page_opens_on_the_console_the_library_is_showing(self):
        self.assertEqual(self.prefs._current_console(), "SFC")

    def test_the_page_can_be_pointed_at_another_console(self):
        self.prefs.select_input_console("FC")
        self.assertEqual(self.prefs._current_console(), "FC")

    def test_a_console_the_app_does_not_know_is_ignored(self):
        self.prefs.select_input_console("NOT-A-CONSOLE")
        self.assertEqual(self.prefs._current_console(), "SFC")

    def test_a_window_showing_no_console_falls_back_to_the_first(self):
        self.win.current_console = None
        prefs = _built_preferences(self.win)
        self.assertEqual(prefs._current_console(), prefs._console_ids[0])

    def test_an_impossible_combo_index_falls_back_rather_than_raising(self):
        with mock.patch.object(
            self.prefs._console_combo, "get_selected", return_value=9999
        ):
            self.assertEqual(self.prefs._current_console(), self.prefs._console_ids[0])
        with mock.patch.object(
            self.prefs._device_combo, "get_selected", return_value=9999
        ):
            self.assertEqual(self.prefs._current_device(), "keyboard")

    def test_the_keyboard_is_the_device_being_edited_by_default(self):
        self.assertEqual(self.prefs._current_device(), "keyboard")

    def test_switching_console_rebuilds_the_binding_rows(self):
        self.prefs._console_combo.set_selected(self.prefs._console_ids.index("GB"))
        self.assertEqual(self.prefs._current_console(), "GB")
        self.assertTrue(self.prefs._input_rows)

    def test_the_extra_port_switch_only_appears_for_ports_two_to_four(self):
        self.assertFalse(self.prefs._port_enabled_switch.get_visible())
        self.prefs._device_combo.set_selected(
            self.prefs._device_ids.index("gamepad_p2")
        )
        self.assertTrue(self.prefs._port_enabled_switch.get_visible())

    def test_ports_two_to_four_map_no_global_hotkeys(self):
        # RetroArch treats the hotkeys as global, so offering them per port
        # would promise something the launcher cannot deliver.
        self.prefs._device_combo.set_selected(
            self.prefs._device_ids.index("gamepad_p2")
        )
        self.assertFalse(
            set(self.prefs._input_rows) & set(GLOBAL_HOTKEY_ACTIONS)
        )
        self.assertFalse(self.prefs._system_bindings_group.get_visible())

    def test_a_device_missing_from_the_profile_falls_back_to_the_keyboard(self):
        # A profile written before ports 2-4 existed has no pad entry at all,
        # and the page must not then offer to edit a device that is not there.
        stripped = self.config.get_input_profile("SFC")
        stripped["devices"].pop("gamepad_p1", None)
        with mock.patch.object(
            self.config, "get_input_profile", return_value=stripped
        ), mock.patch.object(
            self.prefs, "_current_device", return_value="gamepad_p1"
        ), mock.patch.object(
            self.prefs._device_combo, "set_selected"
        ) as set_selected:
            self.prefs._refresh_bindings()
        set_selected.assert_called_once_with(0)


@needs_display
class TheTuningAndTurboRowsTests(_PreferencesCase):
    def test_a_deadzone_change_is_stored(self):
        self.prefs._tuning_rows["analog_deadzone"].set_value(0.35)
        self.assertAlmostEqual(
            self.config.get_input_tuning_value("analog_deadzone"), 0.35, places=2
        )

    def test_the_rows_do_not_write_while_they_are_being_populated(self):
        # _tuning_guard is up during the build; without it, setting each row's
        # initial value would write the defaults straight back to disk.
        before = self.config.get_input_tuning_value("analog_deadzone")
        self.prefs._tuning_guard = True
        self.prefs._tuning_rows["analog_deadzone"].set_value(0.9)
        self.prefs._tuning_guard = False
        self.assertEqual(
            self.config.get_input_tuning_value("analog_deadzone"), before
        )

    def test_the_poll_behaviour_is_stored_by_index(self):
        other = (self.prefs._poll_row.get_selected() + 1) % 3
        self.prefs._poll_row.set_selected(other)
        self.assertEqual(
            self.config.get_input_tuning_value("poll_type_behavior"), other
        )

    def test_the_auto_focus_choice_is_stored_by_index(self):
        self.prefs._focus_row.set_selected(1)
        self.assertEqual(self.config.get_input_tuning_value("auto_game_focus"), 1)

    def test_the_descriptor_switch_is_stored(self):
        row = self.prefs._descriptor_row
        row.set_active(not row.get_active())
        self.assertEqual(
            bool(self.config.get_input_tuning_value("descriptor_label_show")),
            row.get_active(),
        )

    def test_the_guarded_rows_write_nothing_while_the_guard_is_up(self):
        self.prefs._tuning_guard = True
        before = dict(
            poll=self.config.get_input_tuning_value("poll_type_behavior"),
            focus=self.config.get_input_tuning_value("auto_game_focus"),
            descriptor=self.config.get_input_tuning_value("descriptor_label_show"),
        )
        self.prefs._on_poll_type_changed()
        self.prefs._on_auto_focus_changed()
        self.prefs._on_descriptor_changed()
        self.assertEqual(
            self.config.get_input_tuning_value("poll_type_behavior"), before["poll"]
        )
        self.assertEqual(
            self.config.get_input_tuning_value("auto_game_focus"), before["focus"]
        )

    def test_a_turbo_period_change_is_stored_for_the_shown_console(self):
        self.prefs._turbo_period_row.set_value(12)
        stored = self.config.input_profiles.get_turbo_settings("SFC")
        self.assertEqual(stored["period"], 12)

    def test_the_turbo_mode_is_stored_by_id_not_by_position(self):
        mode = self.prefs._turbo_mode_ids[-1]
        self.prefs._turbo_mode_row.set_selected(len(self.prefs._turbo_mode_ids) - 1)
        self.assertEqual(
            self.config.input_profiles.get_turbo_settings("SFC")["mode"], mode
        )

    def test_the_turbo_rows_write_nothing_while_they_are_being_synced(self):
        self.prefs._turbo_guard = True
        before = self.config.input_profiles.get_turbo_settings("SFC")
        self.prefs._turbo_period_row.set_value(30)
        self.prefs._turbo_guard = False
        self.assertEqual(
            self.config.input_profiles.get_turbo_settings("SFC"), before
        )


@needs_display
class TheAnalogRowsTests(_PreferencesCase):
    def test_the_analog_dpad_mode_is_stored_by_id(self):
        mode = self.prefs._analog_dpad_ids[-1]
        self.prefs._analog_dpad_row.set_selected(len(self.prefs._analog_dpad_ids) - 1)
        self.assertEqual(
            self.config.input_profiles.get_analog_dpad_mode("SFC"), mode
        )

    def test_the_analog_row_writes_nothing_while_it_is_being_synced(self):
        before = self.config.input_profiles.get_analog_dpad_mode("SFC")
        self.prefs._analog_dpad_guard = True
        self.prefs._analog_dpad_row.set_selected(1)
        self.prefs._analog_dpad_guard = False
        self.assertEqual(
            self.config.input_profiles.get_analog_dpad_mode("SFC"), before
        )

    def test_a_console_whose_core_reads_a_stick_offers_the_dpad_row(self):
        self.prefs.select_input_console("PS")
        self.assertTrue(self.prefs._dpad_analog_row.get_visible())

    def test_a_console_with_no_stick_hides_it(self):
        # Nothing for the D-pad to stand in for on a Famicom.
        self.prefs.select_input_console("FC")
        self.assertFalse(self.prefs._dpad_analog_row.get_visible())

    def test_turning_the_dpad_into_a_stick_is_stored(self):
        self.prefs.select_input_console("PS")
        self.prefs._dpad_analog_row.set_active(True)
        self.assertTrue(self.config.input_profiles.get_dpad_drives_analog("PS"))

    def test_the_dpad_row_writes_nothing_while_it_is_being_synced(self):
        self.prefs.select_input_console("PS")
        before = self.config.input_profiles.get_dpad_drives_analog("PS")
        self.prefs._dpad_analog_guard = True
        self.prefs._dpad_analog_row.set_active(not before)
        self.prefs._dpad_analog_guard = False
        self.assertEqual(
            self.config.input_profiles.get_dpad_drives_analog("PS"), before
        )


@needs_display
class TheControllerTypeRowTests(_PreferencesCase):
    def _console_with_types(self):
        from openemux.core.input_profiles import controller_types_for
        from openemux.core.systems import SYSTEM_IDS

        for console_id in SYSTEM_IDS:
            if controller_types_for(console_id):
                return console_id
        return None

    def test_a_console_whose_core_publishes_one_type_hides_the_row(self):
        from openemux.core.input_profiles import controller_types_for

        for console_id in self.prefs._console_ids:
            if not controller_types_for(console_id):
                self.prefs.select_input_console(console_id)
                self.assertFalse(self.prefs._controller_type_row.get_visible())
                self.assertEqual(self.prefs._controller_type_ids, [])
                return
        self.skipTest("every console publishes more than one controller type")

    def test_a_console_with_several_types_offers_core_default_first(self):
        console_id = self._console_with_types()
        if console_id is None:
            self.skipTest("no console publishes more than one controller type")
        self.prefs.select_input_console(console_id)
        self.assertTrue(self.prefs._controller_type_row.get_visible())
        self.assertIsNone(self.prefs._controller_type_ids[0])

    def test_the_wii_offers_automatic_first(self):
        # Issue 1513: the Wii's "no choice" is Automatic, with its own subtitle.
        self.prefs.select_input_console("WII")
        row = self.prefs._controller_type_row
        self.assertTrue(row.get_visible())
        self.assertEqual(self.prefs._controller_type_ids, [None, 769, 513, 1, 1025, 1537])
        self.assertEqual(row.get_model().get_string(0), self.prefs.t("input.controller_type.automatic"))
        self.assertEqual(row.get_subtitle(), self.prefs.t("input.controller_type.subtitle.wii"))
        self.prefs.select_input_console("PS")
        self.assertEqual(row.get_model().get_string(0), self.prefs.t("input.controller_type.core_default"))
        self.assertEqual(row.get_subtitle(), self.prefs.t("input.controller_type.subtitle"))

    def test_choosing_a_type_is_stored(self):
        console_id = self._console_with_types()
        if console_id is None:
            self.skipTest("no console publishes more than one controller type")
        self.prefs.select_input_console(console_id)
        self.prefs._controller_type_row.set_selected(1)
        self.assertEqual(
            self.config.input_profiles.get_controller_type(console_id),
            self.prefs._controller_type_ids[1],
        )

    def test_the_row_writes_nothing_while_it_is_being_synced(self):
        console_id = self._console_with_types()
        if console_id is None:
            self.skipTest("no console publishes more than one controller type")
        self.prefs.select_input_console(console_id)
        before = self.config.input_profiles.get_controller_type(console_id)
        self.prefs._controller_type_guard = True
        self.prefs._on_controller_type_changed()
        self.prefs._controller_type_guard = False
        self.assertEqual(
            self.config.input_profiles.get_controller_type(console_id), before
        )

    def test_an_impossible_index_stores_nothing(self):
        console_id = self._console_with_types()
        if console_id is None:
            self.skipTest("no console publishes more than one controller type")
        self.prefs.select_input_console(console_id)
        before = self.config.input_profiles.get_controller_type(console_id)
        with mock.patch.object(
            self.prefs._controller_type_row, "get_selected", return_value=999
        ):
            self.prefs._on_controller_type_changed()
        self.assertEqual(
            self.config.input_profiles.get_controller_type(console_id), before
        )


@needs_display
class BindingLabelsTests(_PreferencesCase):
    def test_an_unbound_action_reads_as_empty(self):
        self.assertEqual(self.prefs._binding_display(""), "input.binding.empty")

    def test_a_keyboard_binding_is_shown_as_typed(self):
        self.assertEqual(self.prefs._binding_display("x"), "x")

    def test_a_gamepad_button_token_is_translated(self):
        self.prefs._device_combo.set_selected(self.prefs._device_ids.index("gamepad_p1"))
        self.assertEqual(self.prefs._binding_display("3"), "input.binding.button")

    def test_a_gamepad_axis_token_is_translated(self):
        self.prefs._device_combo.set_selected(self.prefs._device_ids.index("gamepad_p1"))
        self.assertEqual(self.prefs._binding_display("+2"), "input.binding.axis")

    def test_a_gamepad_hat_token_is_translated(self):
        self.prefs._device_combo.set_selected(self.prefs._device_ids.index("gamepad_p1"))
        self.assertEqual(self.prefs._binding_display("h0up"), "input.binding.hat")

    def test_a_token_nothing_recognises_is_shown_raw(self):
        self.prefs._device_combo.set_selected(self.prefs._device_ids.index("gamepad_p1"))
        self.assertEqual(self.prefs._binding_display("weird"), "weird")

    def test_only_the_hotkey_gate_carries_an_extra_explanation(self):
        self.assertEqual(
            self.prefs._input_action_subtitle("enable_hotkey"),
            "input.action.enable_hotkey.subtitle",
        )
        self.assertIsNone(self.prefs._input_action_subtitle("a"))

    def test_an_arcade_row_is_named_after_the_cabinet(self):
        # Issue 1142: Button 1 to 6 and Coin, not the pad's letters.
        self.assertEqual(self.prefs._input_action_label("y"), "input.action.y")
        self.prefs.select_input_console("ARCADE")
        self.assertEqual(self.prefs._input_action_label("y"), "input.action.arcade.button_1")
        self.assertEqual(self.prefs._input_action_label("select"), "input.action.arcade.coin")
        self.assertEqual(self.prefs._input_action_label("start"), "input.action.start")

    def test_hotkeys_land_in_the_system_group_and_controls_in_the_game_one(self):
        self.assertIs(
            self.prefs._group_for_action("save_state"),
            self.prefs._system_bindings_group,
        )
        self.assertIs(self.prefs._group_for_action("a"), self.prefs._bindings_group)


@needs_display
class TheCapturePromptTests(_PreferencesCase):
    def system_default(self):
        return "prefs.group.bindings.system.description"

    def test_capturing_a_control_prompts_on_the_game_group(self):
        self.prefs._set_capture_prompt("press a key", "a")
        self.assertEqual(self.prefs._bindings_group.get_description(), "press a key")
        self.assertEqual(
            self.prefs._system_bindings_group.get_description(), self.system_default()
        )

    def test_capturing_a_hotkey_prompts_on_the_system_group(self):
        self.prefs._set_capture_prompt("press a key", "save_state")
        self.assertFalse(self.prefs._bindings_group.get_description())
        self.assertEqual(
            self.prefs._system_bindings_group.get_description(), "press a key"
        )

    def test_clearing_the_prompt_restores_the_standing_description(self):
        self.prefs._set_capture_prompt("press a key", "a")
        self.prefs._set_capture_prompt(None)
        self.assertFalse(self.prefs._bindings_group.get_description())
        self.assertEqual(
            self.prefs._system_bindings_group.get_description(), self.system_default()
        )

    def test_the_row_being_captured_is_the_only_one_marked(self):
        self.prefs._set_active_row("a")
        self.assertTrue(
            self.prefs._input_rows["a"].has_css_class("input-mapping-current")
        )
        self.assertFalse(
            self.prefs._input_rows["b"].has_css_class("input-mapping-current")
        )
        self.prefs._set_active_row(None)
        self.assertFalse(
            self.prefs._input_rows["a"].has_css_class("input-mapping-current")
        )


@needs_display
class KeyboardCaptureTests(_PreferencesCase):
    def setUp(self):
        super().setUp()
        self.setUpToastCapture()

    def press(self, keyval):
        return self.prefs._on_key_pressed(None, keyval, 0, 0)

    def test_a_keystroke_outside_a_capture_is_left_to_the_dialog(self):
        self.assertFalse(self.press(Gdk.KEY_x))

    def test_clicking_a_row_starts_listening_and_says_so(self):
        self.prefs._on_binding_clicked(None, "a")
        self.assertTrue(self.prefs._capture.capturing)
        self.assertEqual(
            self.prefs._input_buttons["a"].get_label(), "input.capture.waiting"
        )
        self.assertTrue(self.win.capture_active)

    def test_clicking_a_row_that_is_not_shown_starts_nothing(self):
        self.prefs._start_capture("not-an-action", sequence_mode=False)
        self.assertFalse(self.prefs._capture.capturing)

    def test_a_captured_key_is_stored_as_a_retroarch_token(self):
        self.prefs._on_binding_clicked(None, "a")
        self.assertTrue(self.press(Gdk.KEY_equal))
        self.assertEqual(self.prefs._capture.binding_for("a"), "equals")
        self.assertFalse(self.prefs._capture.capturing)

    def test_escape_clears_the_binding_being_captured(self):
        self.prefs._set_binding("a", "x")
        self.prefs._on_binding_clicked(None, "a")
        self.assertTrue(self.press(Gdk.KEY_Escape))
        self.assertEqual(self.prefs._capture.binding_for("a"), "")
        self.assertFalse(self.prefs._capture.capturing)

    def test_a_value_arriving_with_no_capture_running_is_dropped(self):
        # The gamepad reader can report a press after the capture ended; the
        # session says so by returning no outcome at all.
        before = dict(self.prefs._capture.bindings)
        self.prefs._commit_capture("q")
        self.assertEqual(self.prefs._capture.bindings, before)

    def test_a_key_with_no_name_is_swallowed_rather_than_stored(self):
        self.prefs._on_binding_clicked(None, "a")
        with mock.patch.object(Gdk, "keyval_name", return_value=None):
            self.assertTrue(self.press(0))
        self.assertTrue(self.prefs._capture.capturing)

    def test_a_key_pressed_during_a_gamepad_capture_is_swallowed(self):
        # A stray keystroke must never be stored as a controller token.
        self.prefs._device_combo.set_selected(self.prefs._device_ids.index("gamepad_p1"))
        with mock.patch.object(self.prefs, "_start_gamepad_reader"):
            self.prefs._on_binding_clicked(None, "a")
        before = self.prefs._capture.binding_for("a")
        self.assertTrue(self.press(Gdk.KEY_x))
        self.assertEqual(self.prefs._capture.binding_for("a"), before)
        self.assertTrue(self.prefs._capture.capturing)

    def test_taking_a_key_from_another_action_says_what_it_took(self):
        self.prefs._set_binding("a", "z")
        self.prefs._on_binding_clicked(None, "b")
        self.press(Gdk.KEY_z)
        self.assertEqual(self.prefs._capture.binding_for("a"), "")
        self.assertEqual(
            self.prefs._input_buttons["a"].get_label(), "input.binding.empty"
        )
        self.assertIn("toast.input_released", self.toasts())

    def test_cancelling_puts_the_previous_label_back(self):
        self.prefs._set_binding("a", "z")
        self.prefs._on_binding_clicked(None, "a")
        self.prefs._cancel_capture()
        self.assertEqual(self.prefs._input_buttons["a"].get_label(), "z")
        self.assertFalse(self.win.capture_active)


@needs_display
class MapAllTests(_PreferencesCase):
    def setUp(self):
        super().setUp()
        self.setUpToastCapture()

    def test_map_all_starts_on_the_first_required_action(self):
        self.prefs._start_map_all()
        self.assertTrue(self.prefs._capture.sequence_mode)
        self.assertIsNotNone(self.prefs._capture.active_action)

    def test_each_press_advances_to_the_next_action(self):
        self.prefs._start_map_all()
        first = self.prefs._capture.active_action
        self.prefs._on_key_pressed(None, Gdk.KEY_q, 0, 0)
        self.assertEqual(self.prefs._capture.binding_for(first), "q")
        self.assertNotEqual(self.prefs._capture.active_action, first)

    def test_escape_abandons_the_whole_sequence_and_says_so(self):
        self.prefs._start_map_all()
        self.prefs._on_key_pressed(None, Gdk.KEY_Escape, 0, 0)
        self.assertFalse(self.prefs._capture.capturing)
        self.assertEqual(self.toasts(), ["input.capture.cancelled"])

    def test_a_sequence_that_runs_to_the_end_reports_completion(self):
        self.prefs._start_map_all()
        keys = iter(
            [Gdk.KEY_a, Gdk.KEY_b, Gdk.KEY_c, Gdk.KEY_d, Gdk.KEY_e, Gdk.KEY_f]
        )
        guard = 0
        while self.prefs._capture.capturing and guard < 200:
            guard += 1
            try:
                keyval = next(keys)
            except StopIteration:
                keys = iter(
                    [Gdk.KEY_a, Gdk.KEY_b, Gdk.KEY_c, Gdk.KEY_d, Gdk.KEY_e, Gdk.KEY_f]
                )
                keyval = next(keys)
            self.prefs._on_key_pressed(None, keyval, 0, 0)
        self.assertIn("input.capture.completed", self.toasts())

    def test_a_release_during_map_all_is_not_announced_one_toast_at_a_time(self):
        # One toast per button would be noise; the sequence says its piece at
        # the end instead.
        self.prefs._start_map_all()
        self.prefs._on_key_pressed(None, Gdk.KEY_q, 0, 0)
        self.prefs._on_key_pressed(None, Gdk.KEY_q, 0, 0)
        self.assertNotIn("toast.input_released", self.toasts())

    def test_map_all_with_nothing_to_map_starts_no_capture(self):
        with mock.patch.object(
            self.prefs._capture, "begin_sequence", return_value=None
        ):
            self.prefs._start_map_all()
        self.assertFalse(self.prefs._capture.capturing)


@needs_display
class TheDrawingLightsWhatIsPressedTests(_PreferencesCase):
    """Issue 816: the button being captured is lit, and so is any held input's.

    The dialog is not shown in these tests, so "the input page is live" is
    answered for it; the question itself has its own tests further down.
    """

    Z, X = 52, 53  # hardware keycodes, as the key controller reports them

    def setUp(self):
        super().setUp()
        self.setUpToastCapture()
        self.prefs.show_page("input")
        self.readers = []

        def make(on_change, device=None):
            reader = mock.Mock(on_change=on_change, device=device)
            self.readers.append(reader)
            return reader

        patcher = mock.patch.object(prefs_module, "make_held_reader", side_effect=make)
        self.make_held = patcher.start()
        self.addCleanup(patcher.stop)
        self.live = True
        live = mock.patch.object(self.prefs, "_input_page_is_live", side_effect=lambda: self.live)
        live.start()
        self.addCleanup(live.stop)

    def lit(self):
        return set(self.prefs._drawing.lit)

    def key_down(self, keyval, keycode):
        return self.prefs._on_key_pressed(None, keyval, keycode, 0)

    def key_up(self, keyval, keycode):
        return self.prefs._on_key_released(None, keyval, keycode, 0)

    def use_pad(self, device_id="gamepad_p1"):
        self.prefs._device_combo.set_selected(self.prefs._device_ids.index(device_id))

    # -- while capturing ---------------------------------------------------
    def test_the_button_being_captured_is_lit(self):
        self.prefs._drawing.buttons["b"][0].emit("clicked")
        self.assertEqual(self.lit(), {"b"})
        self.assertTrue(self.prefs._drawing.buttons["b"][0].has_css_class("lit"))
        self.key_down(Gdk.KEY_k, 45)
        self.assertEqual(self.lit(), set())

    def test_a_key_held_when_the_capture_starts_stops_lighting(self):
        self.key_down(Gdk.KEY_z, self.Z)
        self.assertEqual(self.lit(), {"a"})
        self.prefs._drawing.buttons["b"][0].emit("clicked")
        self.assertEqual(self.lit(), {"b"})
        # Its release arrives during the capture and changes nothing.
        self.key_up(Gdk.KEY_z, self.Z)
        self.assertEqual(self.lit(), {"b"})

    # -- the keyboard --------------------------------------------------------
    def test_a_held_key_lights_its_button_until_it_is_let_go(self):
        self.key_down(Gdk.KEY_z, self.Z)
        self.assertEqual(self.lit(), {"a"})
        self.key_down(Gdk.KEY_x, self.X)
        self.assertEqual(self.lit(), {"a", "b"})
        self.key_up(Gdk.KEY_z, self.Z)
        self.assertEqual(self.lit(), {"b"})
        self.key_up(Gdk.KEY_x, self.X)
        self.assertEqual(self.lit(), set())

    def test_a_mapped_letter_is_kept_from_the_dialogs_search(self):
        # Left to the dialog, "z" would start its type-to-search and take the
        # page away from under the button it just lit.
        self.assertTrue(self.key_down(Gdk.KEY_z, self.Z))
        # Its autorepeat is the same press again: the same answer, no change.
        self.assertTrue(self.key_down(Gdk.KEY_z, self.Z))
        self.assertEqual(self.lit(), {"a"})

    def test_a_letter_bound_to_nothing_is_left_to_the_search(self):
        self.assertFalse(self.key_down(Gdk.KEY_v, 55))
        self.assertEqual(self.lit(), set())

    def test_a_letter_on_a_hotkey_with_no_drawn_button_is_left_to_the_search(self):
        # "m" mutes: bound, but nothing on the drawing to show for it.
        self.assertEqual(self.prefs._capture.binding_for("audio_mute"), "m")
        self.assertFalse(self.key_down(Gdk.KEY_m, 58))

    def test_a_key_that_moves_or_activates_still_does_lit_or_not(self):
        # The arrows are the D-pad and Space is Select: each lights its
        # button, and each still does its job in the dialog.
        self.assertFalse(self.key_down(Gdk.KEY_Up, 111))
        self.assertEqual(self.lit(), {"up"})
        self.assertFalse(self.key_down(Gdk.KEY_space, 65))
        self.assertEqual(self.lit(), {"up", "select"})
        self.assertFalse(self.key_down(Gdk.KEY_Return, 36))
        self.assertEqual(self.lit(), {"up", "select", "start"})

    def test_a_shortcut_is_never_taken(self):
        # Ctrl+Z is somebody's shortcut, not a way of typing "z".
        taken = self.prefs._on_key_pressed(None, Gdk.KEY_z, self.Z, Gdk.ModifierType.CONTROL_MASK)
        self.assertFalse(taken)
        self.assertFalse(
            self.prefs._on_key_pressed(None, Gdk.KEY_x, self.X, Gdk.ModifierType.ALT_MASK)
        )

    def test_typing_in_a_text_field_lights_nothing_and_takes_nothing(self):
        # The search itself, once it is open: "z" there is a letter.
        with mock.patch.object(self.prefs, "get_focus", return_value=Gtk.Text()):
            self.assertFalse(self.key_down(Gdk.KEY_z, self.Z))
        self.assertEqual(self.lit(), set())

    def test_with_no_drawing_no_key_is_taken(self):
        with mock.patch.object(prefs_module, "layout_for", return_value=None):
            self.prefs.select_input_console("GB")
        self.assertFalse(self.key_down(Gdk.KEY_z, self.Z))

    def test_a_key_bound_to_nothing_lights_nothing(self):
        self.key_down(Gdk.KEY_9, 18)
        self.assertEqual(self.lit(), set())
        self.key_up(Gdk.KEY_9, 18)
        # And a release of a key that never went down here is ignored.
        self.key_up(Gdk.KEY_z, self.Z)
        self.assertEqual(self.lit(), set())

    def test_a_binding_spelled_the_gtk_way_still_matches_its_key(self):
        # "1" as a default spells it, "num1" as a capture stores it.
        self.prefs._set_binding("a", "1")
        self.key_down(Gdk.KEY_1, 10)
        self.assertEqual(self.lit(), {"a"})

    def test_a_binding_changed_on_screen_lights_by_its_new_key(self):
        self.prefs._set_binding("a", "q")
        self.key_down(Gdk.KEY_z, self.Z)
        self.assertEqual(self.lit(), set())
        self.key_down(Gdk.KEY_q, 24)
        self.assertEqual(self.lit(), {"a"})

    def test_on_another_page_keys_light_nothing(self):
        self.prefs.show_page("video")
        self.key_down(Gdk.KEY_z, self.Z)
        self.assertEqual(self.lit(), set())

    def test_the_keyboard_lights_nothing_while_a_pad_is_the_device(self):
        self.use_pad()
        self.key_down(Gdk.KEY_z, self.Z)
        self.assertEqual(self.lit(), set())

    def test_losing_the_keyboard_forgets_what_was_held(self):
        self.key_down(Gdk.KEY_z, self.Z)
        self.prefs._forget_held_keys()
        self.assertEqual(self.lit(), set())
        self.prefs._forget_held_keys()  # nothing held: nothing to do
        self.assertEqual(self.lit(), set())

    def test_changing_console_forgets_what_was_held(self):
        self.key_down(Gdk.KEY_z, self.Z)
        self.prefs.select_input_console("FC")
        self.assertEqual(self.lit(), set())

    # -- the pad ---------------------------------------------------------------
    def test_a_pad_as_the_device_is_read_and_lights_what_it_holds(self):
        self.assertEqual(self.readers, [])  # the keyboard needs no reader
        self.use_pad()
        (reader,) = self.readers
        reader.start.assert_called_once()
        self.assertIsNone(reader.device)  # port 1: the reader picks the pad
        self.prefs._on_pad_held(reader, frozenset({"0"}))
        self.assertEqual(self.lit(), {"a"})
        self.prefs._on_pad_held(reader, frozenset({"0", "h0up"}))
        self.assertEqual(self.lit(), {"a", "up"})
        self.prefs._on_pad_held(reader, frozenset())
        self.assertEqual(self.lit(), set())

    def test_the_readers_callback_comes_through_the_main_loop(self):
        self.use_pad()
        with mock.patch.object(prefs_module.GLib, "idle_add") as idle_add:
            self.readers[0].on_change(frozenset({"0"}))
        idle_add.assert_called_once_with(self.prefs._on_pad_held, self.readers[0], frozenset({"0"}))

    def test_a_hotkey_lights_only_with_its_modifier(self):
        self.use_pad()
        (reader,) = self.readers
        self.prefs._on_pad_held(reader, frozenset({"7"}))  # Start
        self.assertEqual(self.lit(), {"start"})
        self.prefs._on_pad_held(reader, frozenset({"6", "7"}))  # Select + Start
        self.assertEqual(self.lit(), {"select", "start", "menu_toggle"})

    def test_what_a_stopped_reader_saw_is_ignored(self):
        self.use_pad()
        (reader,) = self.readers
        self.prefs._stop_held_reader()
        self.assertFalse(self.prefs._on_pad_held(reader, frozenset({"0"})))
        self.assertEqual(self.lit(), set())

    def test_a_capture_takes_the_pad_and_gives_it_back(self):
        self.use_pad()
        (first,) = self.readers
        self.prefs._on_pad_held(first, frozenset({"0"}))
        with mock.patch.object(prefs_module, "make_capture_reader", return_value=mock.Mock()):
            self.prefs._on_binding_clicked(None, "b")
            # Not waited for, so the click does not stall on the reader's poll.
            first.stop.assert_called_once_with(join_timeout=0)
            self.assertIsNone(self.prefs._held_reader)
            self.assertEqual(self.lit(), {"b"})
            self.prefs._cancel_capture()
        self.assertEqual(len(self.readers), 2)
        self.readers[1].start.assert_called_once()
        self.assertEqual(self.lit(), set())

    def test_going_back_to_the_keyboard_stops_the_reader(self):
        self.use_pad()
        (reader,) = self.readers
        self.prefs._device_combo.set_selected(self.prefs._device_ids.index("keyboard"))
        reader.stop.assert_called_once()
        self.assertIsNone(self.prefs._held_reader)
        self.assertEqual(len(self.readers), 1)

    def test_another_port_gets_a_reader_on_its_own_pad(self):
        self.use_pad()
        with mock.patch.object(prefs_module, "list_gamepads", return_value=["pad0", "pad1"]):
            self.use_pad("gamepad_p2")
        first, second = self.readers
        first.stop.assert_called_once()
        self.assertEqual(second.device, "pad1")
        self.assertIs(self.prefs._held_reader, second)

    def test_a_port_with_no_pad_is_simply_not_read(self):
        with mock.patch.object(prefs_module, "list_gamepads", return_value=["pad0"]):
            self.use_pad("gamepad_p2")
        self.assertEqual(self.readers, [])
        self.assertEqual(self.toasts(), [])

    def test_changing_console_keeps_the_reader_and_lights_the_new_drawing(self):
        # Same pad, same port: nothing to restart. What is held lights the
        # other console's drawing by that console's bindings.
        self.use_pad()
        (reader,) = self.readers
        self.prefs._on_pad_held(reader, frozenset({"2"}))  # the pad's X
        self.assertEqual(self.lit(), {"x"})
        self.prefs.select_input_console("FC")  # two buttons: no X to light
        reader.stop.assert_not_called()
        self.assertEqual(len(self.readers), 1)
        self.assertEqual(self.lit(), set())
        self.prefs._on_pad_held(reader, frozenset({"0"}))
        self.assertEqual(self.lit(), {"a"})

    def test_leaving_the_page_stops_the_reader_and_coming_back_restarts_it(self):
        self.use_pad()
        (first,) = self.readers
        self.live = False
        self.prefs.show_page("video")  # notify::visible-page
        first.stop.assert_called_once()
        self.assertIsNone(self.prefs._held_reader)
        self.live = True
        self.prefs.show_page("input")
        self.assertEqual(len(self.readers), 2)
        # Asking again while it runs starts no second one.
        self.prefs._sync_held_reader()
        self.assertEqual(len(self.readers), 2)

    def test_closing_the_dialog_stops_the_reader(self):
        self.use_pad()
        (reader,) = self.readers
        self.prefs._on_closed()
        reader.stop.assert_called_once()
        self.assertIsNone(self.prefs._held_reader)

    def test_a_console_with_no_drawing_is_not_read_either(self):
        with mock.patch.object(prefs_module, "layout_for", return_value=None):
            self.prefs.select_input_console("GB")
            self.use_pad()
        self.assertEqual(self.readers, [])
        # And with nothing to light, lighting is a no-op.
        self.prefs._sync_lit()


@needs_display
class WhetherTheInputPageIsLiveTests(_PreferencesCase):
    """The pad is read for the drawing only while the user is on the input page."""

    def mapped(self, value=True):
        patcher = mock.patch.object(self.prefs, "get_mapped", return_value=value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_dialog_that_is_not_shown_is_not_live(self):
        self.prefs.show_page("input")
        self.assertFalse(self.prefs._input_page_is_live())

    def test_shown_on_the_input_page_it_is_live(self):
        self.mapped()
        self.prefs.show_page("input")
        self.assertTrue(self.prefs._input_page_is_live())

    def test_shown_on_another_page_it_is_not(self):
        self.mapped()
        self.prefs.show_page("video")
        self.assertFalse(self.prefs._input_page_is_live())

    def test_in_a_window_that_lost_the_focus_it_is_not(self):
        self.mapped()
        self.prefs.show_page("input")
        window = Gtk.Window()
        self.addCleanup(window.destroy)
        with mock.patch.object(self.prefs, "get_root", return_value=window):
            self.prefs._on_mapped()
            self.assertIs(self.prefs._active_root, window)
            with mock.patch.object(window, "is_active", return_value=False):
                self.assertFalse(self.prefs._input_page_is_live())
            with mock.patch.object(window, "is_active", return_value=True):
                self.assertTrue(self.prefs._input_page_is_live())
            # The window gaining or losing the focus re-asks the question.
            with mock.patch.object(self.prefs, "_sync_held_reader") as sync:
                window.notify("is-active")
                sync.assert_called_once()
            self.prefs._on_unmapped()
        self.assertIsNone(self.prefs._active_root)
        with mock.patch.object(self.prefs, "_sync_held_reader") as sync:
            window.notify("is-active")
            sync.assert_not_called()

    def test_a_dialog_shown_outside_a_window_has_no_focus_to_follow(self):
        with mock.patch.object(self.prefs, "get_root", return_value=None):
            self.prefs._on_mapped()
        self.assertIsNone(self.prefs._active_root)
        self.prefs._on_unmapped()  # nothing to disconnect

    def test_hiding_the_dialog_forgets_the_keys_and_stops_the_reader(self):
        self.prefs.show_page("input")
        self.prefs._on_key_pressed(None, Gdk.KEY_z, 52, 0)
        self.assertEqual(set(self.prefs._drawing.lit), {"a"})
        self.prefs._held_reader = reader = mock.Mock()
        self.prefs._on_unmapped()
        reader.stop.assert_called_once()
        self.assertEqual(set(self.prefs._drawing.lit), set())

    def test_the_focus_leaving_the_dialog_forgets_the_keys(self):
        self.prefs.show_page("input")
        self.prefs._on_key_pressed(None, Gdk.KEY_z, 52, 0)
        self.prefs._focus_controller.emit("leave")
        self.assertEqual(set(self.prefs._drawing.lit), set())


@needs_display
class TheGamepadReaderTests(_PreferencesCase):
    def setUp(self):
        super().setUp()
        self.setUpToastCapture()
        self.prefs._device_combo.set_selected(self.prefs._device_ids.index("gamepad_p1"))
        self.reader = mock.Mock()
        patcher = mock.patch.object(
            prefs_module, "make_capture_reader", return_value=self.reader
        )
        self.make_reader = patcher.start()
        self.addCleanup(patcher.stop)

    def test_capturing_a_pad_binding_starts_a_reader(self):
        self.prefs._on_binding_clicked(None, "a")
        self.reader.start.assert_called_once()
        self.assertEqual(
            self.prefs._input_buttons["a"].get_label(), "input.capture.waiting_gamepad"
        )

    def test_port_one_lets_the_reader_pick_the_device(self):
        self.prefs._on_binding_clicked(None, "a")
        self.assertIsNone(self.make_reader.call_args.kwargs["device"])

    def test_a_later_port_listens_on_its_own_pad(self):
        self.prefs._device_combo.set_selected(
            self.prefs._device_ids.index("gamepad_p2")
        )
        with mock.patch.object(
            prefs_module, "list_gamepads", return_value=["pad0", "pad1"]
        ):
            self.prefs._on_binding_clicked(None, "a")
        self.assertEqual(self.make_reader.call_args.kwargs["device"], "pad1")

    def test_a_port_with_no_pad_plugged_in_says_so_and_captures_nothing(self):
        self.prefs._device_combo.set_selected(
            self.prefs._device_ids.index("gamepad_p2")
        )
        with mock.patch.object(prefs_module, "list_gamepads", return_value=["pad0"]):
            self.prefs._on_binding_clicked(None, "a")
        self.assertEqual(self.toasts(), ["input.capture.port_unavailable"])
        self.assertFalse(self.prefs._capture.capturing)

    def test_a_token_from_the_pad_is_stored(self):
        self.prefs._on_binding_clicked(None, "a")
        self.assertFalse(self.prefs._on_gamepad_token("3"))
        self.assertEqual(self.prefs._capture.binding_for("a"), "3")

    def test_a_token_arriving_after_the_capture_ended_is_dropped(self):
        before = self.prefs._capture.binding_for("a")
        self.assertFalse(self.prefs._on_gamepad_token("99"))
        self.assertEqual(self.prefs._capture.binding_for("a"), before)

    def test_a_token_arriving_after_a_switch_to_the_keyboard_is_dropped(self):
        self.prefs._on_binding_clicked(None, "a")
        self.prefs._device_combo.set_selected(0)
        self.assertFalse(self.prefs._on_gamepad_token("3"))

    def test_a_reader_that_cannot_open_the_device_says_which_problem_it_hit(self):
        self.prefs._on_binding_clicked(None, "a")
        self.assertFalse(self.prefs._on_gamepad_error("permission_denied"))
        self.assertEqual(self.toasts(), ["input.capture.permission_denied"])
        self.assertFalse(self.prefs._capture.capturing)

    def test_a_flatpak_without_the_input_devices_says_so(self):
        self.prefs._on_binding_clicked(None, "a")
        self.assertFalse(self.prefs._on_gamepad_error("sandbox_no_input"))
        self.assertEqual(self.toasts(), ["input.capture.sandbox_no_input"])

    def test_any_other_reader_failure_reports_no_gamepad(self):
        self.prefs._on_binding_clicked(None, "a")
        self.assertFalse(self.prefs._on_gamepad_error("gone"))
        self.assertEqual(self.toasts(), ["input.capture.no_gamepad"])

    def test_an_error_arriving_after_the_capture_ended_is_dropped(self):
        self.assertFalse(self.prefs._on_gamepad_error("gone"))
        self.assertEqual(self.toasts(), [])

    def test_stopping_the_reader_twice_is_harmless(self):
        self.prefs._on_binding_clicked(None, "a")
        self.prefs._stop_gamepad_reader()
        self.prefs._stop_gamepad_reader()
        self.reader.stop.assert_called_once()


@needs_display
class TheControllerDrawingTests(_PreferencesCase):
    """The controller drawn above the bindings, as a way in to remapping (issue 815)."""

    def setUp(self):
        super().setUp()
        self.setUpToastCapture()

    def press(self, keyval):
        return self.prefs._on_key_pressed(None, keyval, 0, 0)

    def target(self, action):
        return self.prefs._drawing.buttons[action][0]

    def test_a_console_with_art_shows_its_drawing(self):
        self.assertTrue(self.prefs._drawing_group.get_visible())
        self.assertEqual(self.prefs._drawing_console, "SFC")
        self.assertIn("a", self.prefs._drawing.buttons)

    def test_the_card_is_the_controller_and_the_caption_sits_under_it(self):
        # The drawing fills its card edge to edge (it paints the console's
        # body beside the art), the card clips it to its rounded corners, and
        # the caption is on the page under the card, not on the body's colour.
        card, drawing, caption = self.prefs._drawing_card, self.prefs._drawing, self.prefs._drawing_caption
        self.assertIs(drawing.get_parent(), card)
        self.assertIs(card.get_first_child(), drawing)
        self.assertIs(card.get_last_child(), drawing)
        self.assertEqual(drawing.get_halign(), Gtk.Align.FILL)
        self.assertEqual(card.get_overflow(), Gtk.Overflow.HIDDEN)
        self.assertTrue(card.has_css_class("card"))
        self.assertIsNot(caption.get_parent(), card)
        self.assertIs(caption.get_parent(), card.get_parent())
        self.assertIs(card.get_next_sibling(), caption)

    def test_a_console_without_art_shows_only_the_list(self):
        # Every console ships art today; a layout that cannot be read is the
        # case left, and layout_for answers None for it.
        with mock.patch.object(prefs_module, "layout_for", return_value=None):
            self.prefs.select_input_console("GB")
        self.assertFalse(self.prefs._drawing_group.get_visible())
        self.assertIsNone(self.prefs._drawing)
        self.assertEqual(self.prefs._drawing_caption.get_text(), "")
        # A device change on it keeps the group hidden.
        self.prefs._device_combo.set_selected(self.prefs._device_ids.index("gamepad_p1"))
        self.assertFalse(self.prefs._drawing_group.get_visible())

    def test_switching_console_swaps_the_drawing_and_layouts_are_read_once(self):
        first = self.prefs._drawing
        self.prefs.select_input_console("GB")
        self.assertIsNot(self.prefs._drawing, first)
        self.assertIsNone(first.get_parent())
        with mock.patch.object(prefs_module, "layout_for") as layout_for:
            self.prefs.select_input_console("SFC")
            self.prefs.select_input_console("GB")
        # Both were read when first shown, so neither is read again.
        layout_for.assert_not_called()

    def test_arcade_and_the_dreamcast_have_a_drawing(self):
        # Issue 1576: both fell back to the list alone.
        self.prefs.select_input_console("ARCADE")
        self.assertTrue(self.prefs._drawing_group.get_visible())
        self.assertIn("l1", self.prefs._drawing.buttons)
        self.prefs.select_input_console("DC")
        self.assertTrue(self.prefs._drawing_group.get_visible())
        self.assertIn("r2", self.prefs._drawing.buttons)

    def test_the_wii_draws_the_controller_picked(self):
        # Issue 1576: Automatic and the Nunchuk show the Wii's own drawing;
        # each other controller its own, and picking one swaps it at once.
        self.prefs.select_input_console("WII")
        nunchuk = self.prefs._drawing
        self.assertEqual(self.prefs._drawing_shown, "WII")
        self.assertIn("l_up", nunchuk.buttons)
        row = self.prefs._controller_type_row
        row.set_selected(self.prefs._controller_type_ids.index(769))
        self.assertIs(self.prefs._drawing, nunchuk)
        row.set_selected(self.prefs._controller_type_ids.index(1025))
        self.assertIsNot(self.prefs._drawing, nunchuk)
        self.assertIsNone(nunchuk.get_parent())
        self.assertEqual(self.prefs._drawing_shown, "WII_CLASSIC")
        self.assertIn("r_up", self.prefs._drawing.buttons)
        row.set_selected(self.prefs._controller_type_ids.index(1))
        self.assertEqual(self.prefs._drawing_shown, "WII_REMOTE")
        self.assertNotIn("l_up", self.prefs._drawing.buttons)
        # The choice is the profile's: back on the Wii, its drawing is the one shown.
        self.prefs.select_input_console("SFC")
        self.prefs.select_input_console("WII")
        self.assertEqual(self.prefs._drawing_shown, "WII_REMOTE")

    def test_the_drawing_reads_no_profile_where_it_does_not_vary(self):
        # Reading the controller type loads the profile from disk; only the
        # Wii's drawing needs it, so other consoles never pay for it (these
        # three have no "Controller" row, which reads it for its own sake).
        with mock.patch.object(self.config.input_profiles, "get_controller_type") as read:
            for console in ("GB", "N64", "DC"):
                self.prefs.select_input_console(console)
                self.assertIsNotNone(self.prefs._drawing)
        read.assert_not_called()

    def test_a_device_change_keeps_the_drawing(self):
        drawing = self.prefs._drawing
        self.prefs._device_combo.set_selected(self.prefs._device_ids.index("gamepad_p1"))
        self.assertIs(self.prefs._drawing, drawing)

    def test_each_target_says_its_action_and_binding(self):
        self.prefs._set_binding("a", "x")
        self.assertEqual(self.target("a").get_tooltip_text(), "input.drawing.target")
        with mock.patch.object(self.prefs, "t", side_effect=lambda key, **kw: f"{key}{kw}") as t:
            self.prefs._sync_drawing()
        t.assert_any_call("input.drawing.target", action="input.action.a{}", binding="x")

    def test_clicking_a_target_starts_the_rows_capture(self):
        self.target("b").emit("clicked")
        self.assertTrue(self.prefs._capture.capturing)
        self.assertEqual(self.prefs._capture.active_action, "b")
        self.assertEqual(self.prefs._input_buttons["b"].get_label(), "input.capture.waiting")
        self.assertTrue(self.win.capture_active)
        self.assertTrue(self.target("b").has_css_class("current"))
        self.assertTrue(self.prefs._input_rows["b"].has_css_class("input-mapping-current"))
        self.assertEqual(self.prefs._drawing_group.get_description(), "input.capture.waiting_for")
        self.assertTrue(self.prefs._drawing_caption.has_css_class("accent"))

    def test_a_key_commits_and_the_drawing_follows(self):
        self.target("a").emit("clicked")
        self.press(Gdk.KEY_k)
        self.assertEqual(self.prefs._capture.binding_for("a"), "k")
        self.assertFalse(self.target("a").has_css_class("current"))
        self.assertFalse(self.prefs._drawing_caption.has_css_class("accent"))
        self.assertEqual(
            self.prefs._drawing_group.get_description(), "prefs.group.controller_drawing.description"
        )

    def test_a_gamepad_capture_from_the_drawing_listens_on_the_pad(self):
        self.prefs._device_combo.set_selected(self.prefs._device_ids.index("gamepad_p1"))
        with mock.patch.object(self.prefs, "_start_gamepad_reader") as start_reader:
            self.target("b").emit("clicked")
        start_reader.assert_called_once()
        self.assertEqual(self.prefs._drawing_caption.get_text(), "input.drawing.target")
        self.prefs._on_gamepad_token("3")
        self.assertEqual(self.prefs._capture.binding_for("b"), "3")

    def test_cancelling_clears_the_marking(self):
        self.target("a").emit("clicked")
        self.prefs._cancel_capture()
        self.assertFalse(self.target("a").has_css_class("current"))

    def test_a_capture_started_from_the_list_for_a_hotkey_leaves_the_drawing_quiet(self):
        self.prefs._on_binding_clicked(None, "save_state")
        self.assertEqual(
            self.prefs._drawing_group.get_description(), "prefs.group.controller_drawing.description"
        )
        self.assertFalse(self.prefs._drawing_caption.has_css_class("accent"))

    def test_hovering_a_target_fills_the_caption(self):
        self.prefs._on_drawing_highlight("a")
        self.assertEqual(self.prefs._drawing_caption.get_text(), "input.drawing.target")
        self.prefs._on_drawing_highlight(None)
        self.assertEqual(self.prefs._drawing_caption.get_text(), "")

    def test_the_menu_button_is_not_remappable_on_a_later_port(self):
        self.assertTrue(self.target("menu_toggle").get_sensitive())
        self.prefs._device_combo.set_selected(self.prefs._device_ids.index("gamepad_p2"))
        menu = self.target("menu_toggle")
        self.assertFalse(menu.get_sensitive())
        self.assertEqual(menu.get_tooltip_text(), "input.drawing.not_remappable")
        # Hovering it says nothing in the caption: it maps nothing here.
        self.prefs._on_drawing_highlight("menu_toggle")
        self.assertEqual(self.prefs._drawing_caption.get_text(), "")

    def test_taking_a_key_from_another_action_refreshes_its_target(self):
        self.prefs._set_binding("a", "z")
        with mock.patch.object(self.prefs._drawing, "set_action_state") as set_state:
            self.target("b").emit("clicked")
            self.press(Gdk.KEY_z)
        self.assertIn(mock.call("a", "input.drawing.target", True), set_state.call_args_list)
        self.assertEqual(self.prefs._capture.binding_for("a"), "")


@needs_display
class SavingAndResettingInputTests(_PreferencesCase):
    def setUp(self):
        super().setUp()
        self.setUpToastCapture()

    def test_saving_writes_the_edited_bindings_to_the_profile(self):
        self.prefs._set_binding("a", "j")
        self.prefs._save_input()
        stored = self.config.get_input_profile("SFC")
        self.assertEqual(stored["devices"]["keyboard"]["bindings"]["a"], "j")
        self.assertEqual(self.toasts(), ["toast.input_saved"])

    def test_saving_the_keyboard_makes_it_the_active_device(self):
        self.prefs._save_input()
        self.assertEqual(self.config.get_input_profile("SFC")["active_device"], "keyboard")

    def test_saving_a_later_port_records_whether_it_is_switched_on(self):
        self.prefs._device_combo.set_selected(
            self.prefs._device_ids.index("gamepad_p2")
        )
        self.prefs._port_enabled_switch.set_active(True)
        self.prefs._save_input()
        device = self.config.get_input_profile("SFC")["devices"]["gamepad_p2"]
        self.assertTrue(device["enabled"])
        self.assertNotEqual(
            self.config.get_input_profile("SFC").get("active_device"), "gamepad_p2"
        )

    def test_saving_reads_the_profile_back_rather_than_a_stale_snapshot(self):
        # Issue #126: the analog and turbo rows write straight to disk, so a
        # save from the snapshot taken at build time reverted them.
        mode = self.prefs._analog_dpad_ids[-1]
        self.config.input_profiles.set_analog_dpad_mode("SFC", mode)
        self.prefs._save_input()
        self.assertEqual(self.config.input_profiles.get_analog_dpad_mode("SFC"), mode)

    def test_resetting_restores_the_defaults_and_says_so(self):
        self.prefs._set_binding("a", "j")
        self.prefs._save_input()
        self.prefs._reset_defaults()
        stored = self.config.get_input_profile("SFC")
        self.assertNotEqual(stored["devices"]["keyboard"]["bindings"]["a"], "j")
        self.assertIn("toast.input_reset", self.toasts())

    def test_a_save_with_no_game_running_relaunches_nothing(self):
        self.prefs._save_input()
        self.assertEqual(self.called("apply_input_changes_to_running_game"), [])

    def test_a_save_for_the_running_console_reaches_the_running_game(self):
        self.win.runtime_manager = _RuntimeManager(
            running=True, active_rom={"console": "SFC"}
        )
        self.prefs._save_input()
        self.assertEqual(len(self.called("apply_input_changes_to_running_game")), 1)

    def test_a_save_for_another_console_leaves_the_running_game_alone(self):
        self.win.runtime_manager = _RuntimeManager(
            running=True, active_rom={"console": "GB"}
        )
        self.prefs._save_input()
        self.assertEqual(self.called("apply_input_changes_to_running_game"), [])

    def test_a_running_game_with_no_rom_on_record_is_left_alone(self):
        self.win.runtime_manager = _RuntimeManager(running=True, active_rom=None)
        self.prefs._save_input()
        self.assertEqual(self.called("apply_input_changes_to_running_game"), [])


@needs_display
class TheRelaunchBannerTests(_PreferencesCase):
    def test_the_banner_stays_down_while_nothing_is_running(self):
        self.assertFalse(self.prefs._relaunch_banner.get_revealed())

    def test_the_banner_comes_up_once_a_game_is_running(self):
        self.win.runtime_manager.running = True
        self.prefs._sync_relaunch_banner()
        self.assertTrue(self.prefs._relaunch_banner.get_revealed())

    def test_the_apply_button_relaunches_and_schedules_a_recheck(self):
        with mock.patch.object(prefs_module.GLib, "timeout_add_seconds") as timeout:
            self.prefs._on_relaunch_clicked(None)
        self.assertEqual(len(self.called("apply_input_changes_to_running_game")), 1)
        timeout.assert_called_once()

    def test_the_scheduled_recheck_runs_once_and_stops(self):
        self.assertFalse(self.prefs._sync_relaunch_banner_once())

    def test_a_dialog_with_no_banner_yet_is_not_asked_about_it(self):
        del self.prefs._relaunch_banner
        self.prefs._sync_relaunch_banner()


@needs_display
class TheVideoPageTests(_PreferencesCase):
    def setUp(self):
        super().setUp()
        self.setUpToastCapture()

    def test_changing_the_view_mode_tells_the_window(self):
        other = (self.prefs._view_mode_combo.get_selected() + 1) % len(
            self.prefs._view_modes
        )
        self.prefs._view_mode_combo.set_selected(other)
        applied = self.called("_apply_view_mode")[-1][1][0]
        self.assertEqual(applied, self.prefs._view_modes[other])

    def test_an_impossible_view_mode_index_tells_the_window_nothing(self):
        with mock.patch.object(
            self.prefs._view_mode_combo, "get_selected", return_value=99
        ):
            self.prefs._on_view_mode_changed()
        self.assertEqual(self.called("_apply_view_mode"), [])

    def test_changing_the_sort_order_tells_the_window(self):
        other = (self.prefs._sort_combo.get_selected() + 1) % len(
            self.prefs._sort_orders
        )
        self.prefs._sort_combo.set_selected(other)
        self.assertEqual(
            self.called("_apply_sort_order")[-1][1][0], self.prefs._sort_orders[other]
        )

    def test_an_impossible_sort_index_tells_the_window_nothing(self):
        with mock.patch.object(self.prefs._sort_combo, "get_selected", return_value=99):
            self.prefs._on_sort_order_changed()
        self.assertEqual(self.called("_apply_sort_order"), [])

    def test_showing_every_shader_is_stored_and_rebuilds_the_rows(self):
        self.prefs._show_all_switch.set_active(True)
        self.assertTrue(self.config.get_shader_settings()["show_all_shaders"])
        self.assertTrue(self.prefs._shader_rows)

    def test_every_console_gets_a_shader_row(self):
        from openemux.core.systems import SYSTEM_IDS

        self.assertEqual(len(self.prefs._shader_rows), len(SYSTEM_IDS))

    def test_choosing_a_shader_is_stored_for_that_console_only(self):
        row = self.prefs._shader_rows[0]
        console_id = row.get_title().split(" — ")[0]
        row.set_selected(1)
        self.assertEqual(
            self.config.get_shader_for_console(console_id), row._shader_ids[1]
        )

    def test_an_impossible_shader_index_stores_nothing(self):
        row = self.prefs._shader_rows[0]
        console_id = row.get_title().split(" — ")[0]
        before = self.config.get_shader_for_console(console_id)
        with mock.patch.object(row, "get_selected", return_value=99):
            self.prefs._on_shader_changed(row, None, console_id)
        self.assertEqual(self.config.get_shader_for_console(console_id), before)

    def test_a_stored_shader_the_catalog_no_longer_offers_keeps_its_row(self):
        # Otherwise the row would silently show a different shader than the
        # one the launch is going to apply.
        self.config.set_shader_for_console("SFC", "not-in-the-catalog")
        options, selected = self.prefs._shader_options_for_console("SFC")
        self.assertEqual(selected, "not-in-the-catalog")
        self.assertIn(selected, [sid for sid, _label in options])

    def test_restoring_the_shader_defaults_says_so(self):
        self.config.set_shader_for_console("SFC", "crt")
        self.prefs._restore_shader_defaults()
        self.assertEqual(self.toasts(), ["toast.shaders.defaults_restored"])


@needs_display
class TheConsoleFoldersSubpageTests(_PreferencesCase):
    """Issue 1544: the console folders list sits on a subpage of Library."""

    def setUp(self):
        super().setUp()
        self.pushed = []
        patcher = mock.patch.object(self.prefs, "push_subpage", self.pushed.append)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_row_ends_the_roms_folder_group_and_opens_the_subpage(self):
        row = self.prefs._console_folders_row
        group = row.get_ancestor(Adw.PreferencesGroup)
        self.assertEqual(group.get_title(), "prefs.group.roms_folder")
        self.assertEqual(row.get_title(), "prefs.group.console_folders")
        self.assertTrue(row.get_activatable())
        subpage = self.prefs._console_folders_subpage
        self.assertEqual(subpage.get_title(), "prefs.group.console_folders")
        self.assertIs(
            self.prefs._console_folders.group.get_ancestor(Adw.NavigationPage), subpage
        )
        self.assertEqual(_group_titles(subpage), [""])
        row.emit("activated")
        self.assertEqual(self.pushed, [subpage])
        with mock.patch.object(subpage, "get_parent", return_value=object()):
            row.emit("activated")
        self.assertEqual(self.pushed, [subpage])

    def test_the_subtitle_follows_the_folders(self):
        row = self.prefs._console_folders_row
        self.assertEqual(row.get_subtitle(), "prefs.console_folders.summary")
        with mock.patch.object(
            self.prefs._console_folders, "summary", return_value="changed"
        ):
            self.prefs._console_folders.rebuild()
        self.assertEqual(row.get_subtitle(), "changed")

    def test_closing_the_dialog_stops_following_the_folders(self):
        listeners = self.win.folder_actions.listeners
        self.assertIn(self.prefs._console_folders.queue_rebuild, listeners)
        self.prefs._on_closed()
        self.assertNotIn(self.prefs._console_folders.queue_rebuild, listeners)

    def test_closing_before_the_library_page_was_built(self):
        prefs = OpenEmuxPreferences(self.win, page="system")
        self.assertIsNone(prefs._console_folders)
        prefs._on_closed()


@needs_display
class TheVideoSubpagesTests(_PreferencesCase):
    """Issue 1046: the per-console lists sit on subpages of their own."""

    def setUp(self):
        super().setUp()
        self.setUpToastCapture()
        self.pushed = []
        patcher = mock.patch.object(self.prefs, "push_subpage", self.pushed.append)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_video_keeps_the_general_groups_and_one_per_console_group(self):
        self.assertEqual(
            _group_titles(self.prefs._pages["video"]),
            [
                "prefs.group.launch_mode",
                "prefs.group.game_bar",
                "prefs.group.per_console",
            ],
        )

    def test_the_shaders_subpage_puts_its_options_above_the_list(self):
        self.assertEqual(
            _group_titles(self.prefs._shaders_subpage), ["", "prefs.group.shaders"]
        )
        self.assertIs(
            self.prefs._show_all_switch.get_ancestor(Adw.NavigationPage),
            self.prefs._shaders_subpage,
        )
        self.assertEqual(self.prefs._shaders_subpage.get_title(), "prefs.nav.shaders")
        self.assertEqual(self.prefs._bezels_subpage.get_title(), "prefs.nav.bezels")

    def test_each_row_pushes_its_subpage(self):
        self.prefs._bezels_nav_row.emit("activated")
        self.prefs._shaders_nav_row.emit("activated")
        self.assertEqual(
            self.pushed, [self.prefs._bezels_subpage, self.prefs._shaders_subpage]
        )

    def test_a_subpage_still_on_the_stack_is_not_pushed_again(self):
        with mock.patch.object(
            self.prefs._bezels_subpage, "get_parent", return_value=object()
        ):
            self.prefs._bezels_nav_row.emit("activated")
        self.assertEqual(self.pushed, [])

    def test_the_real_dialog_takes_the_subpage(self):
        prefs = _built_preferences(self.win)
        prefs._shaders_nav_row.emit("activated")
        self.assertIsNotNone(prefs._shaders_subpage.get_parent())
        self.assertTrue(prefs.pop_subpage())

    def test_nothing_changed_reads_as_such(self):
        self.assertEqual(
            self.prefs._bezels_nav_row.get_subtitle(), "settings.bezels.summary.none"
        )
        self.assertEqual(
            self.prefs._shaders_nav_row.get_subtitle(), "settings.shaders.summary.default"
        )

    def test_the_bezel_summary_counts_the_consoles_with_a_bezel(self):
        rows = self.prefs._bezel_rows
        rows["MD"].set_selected(1)
        self.assertEqual(
            self.prefs._bezels_nav_row.get_subtitle(), "settings.bezels.summary.one"
        )
        rows["FC"].set_selected(1)
        self.assertEqual(
            self.prefs._bezels_nav_row.get_subtitle(), "settings.bezels.summary.many"
        )

    def test_the_bezel_summary_follows_a_custom_image(self):
        import gi
        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import GdkPixbuf
        path = self.tmp / "frame.png"
        pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 960, 540)
        pixbuf.fill(0x204060FF)
        pixbuf.savev(str(path), "png", [], [])
        dialog = mock.Mock()
        dialog.open_finish.return_value.get_path.return_value = str(path)
        self.prefs._on_bezel_image_chosen(dialog, None, "PS")
        self.assertEqual(
            self.prefs._bezels_nav_row.get_subtitle(), "settings.bezels.summary.one"
        )

    def test_the_shader_summary_counts_the_consoles_off_their_default(self):
        first, second = self.prefs._shader_rows[0], self.prefs._shader_rows[1]
        first.set_selected(len(first._shader_ids) - 1 if first.get_selected() == 0 else 0)
        self.assertEqual(
            self.prefs._shaders_nav_row.get_subtitle(), "settings.shaders.summary.one"
        )
        second.set_selected(len(second._shader_ids) - 1 if second.get_selected() == 0 else 0)
        self.assertEqual(
            self.prefs._shaders_nav_row.get_subtitle(), "settings.shaders.summary.many"
        )

    def test_restoring_the_defaults_resets_the_summary(self):
        self.config.set_shader_for_console("SFC", "not-in-the-catalog")
        prefs = _built_preferences(self.win)
        self.assertEqual(
            prefs._shaders_nav_row.get_subtitle(), "settings.shaders.summary.one"
        )
        with mock.patch.object(prefs, "_toast"):
            prefs._restore_shaders_row.emit("activated")
        self.assertEqual(
            prefs._shaders_nav_row.get_subtitle(), "settings.shaders.summary.default"
        )


@needs_display
class TheCoresPageTests(_PreferencesCase):
    def test_a_console_with_a_core_offers_automatic_first(self):
        row = self._core_row("SFC")
        self.assertIsNotNone(row)
        self.assertIsNone(row._core_filenames[0])

    def _core_row(self, console_id):
        for page in [self.prefs._pages["cores"]]:
            for row in _walk(page):
                if getattr(row, "_core_filenames", None) is not None and row.get_title(
                ).startswith(f"{console_id} "):
                    return row
        return None

    def test_choosing_a_core_stores_the_override_and_checks_the_bios(self):
        row = self._core_row("SFC")
        row.set_selected(1)
        self.assertEqual(
            self.config.get_console_core_override("SFC"), "snes9x_libretro.so"
        )
        self.assertEqual(len(self.called("_warn_missing_bios_for_core")), 1)

    def test_the_download_every_core_switch_stores_the_choice_and_starts_the_sweep(self):
        # Issue 908: the sweep after the first boot fetches only the cores a
        # picker would list; this switch fetches the rest.
        row = self.prefs._download_all_cores_row
        self.assertFalse(row.get_active())
        row.set_active(True)
        self.assertTrue(self.config.get_retroarch_updater_settings()["download_all_cores"])
        self.assertTrue(self.config.deferred_assets_pending())
        self.assertEqual(len(self.called("_start_deferred_asset_download")), 1)
        row.set_active(False)
        self.assertFalse(self.config.get_retroarch_updater_settings()["download_all_cores"])
        self.assertEqual(len(self.called("_start_deferred_asset_download")), 1)

    def test_going_back_to_automatic_clears_the_override_without_a_bios_check(self):
        row = self._core_row("SFC")
        row.set_selected(1)
        self.win.calls.clear()
        row.set_selected(0)
        self.assertFalse(self.config.get_console_core_override("SFC"))
        self.assertEqual(self.called("_warn_missing_bios_for_core"), [])

    # -- the version beside each core (issue 1405) ---------------------------
    def _labels(self, row):
        model = row.get_model()
        return [model.get_string(i) for i in range(model.get_n_items())]

    def _snes_cores(self, *cores):
        self.win.core_catalog.cores_by_console["SFC"] = list(cores)

    def test_each_core_is_named_with_its_version(self):
        self._snes_cores(_Core("snes9x_libretro.so", "Snes9x", "1.61"), _Core("bsnes_libretro.so", "bsnes", "Git"))
        self.prefs.relabel_core_rows()
        row = self._core_row("SFC")
        self.assertEqual(
            self._labels(row),
            [self.prefs.t("settings.cores.automatic", core="Snes9x v1.61"), "Snes9x v1.61", "bsnes"],
        )
        self.assertEqual(row.get_subtitle(), self.prefs.t("settings.cores.auto_resolves", core="Snes9x v1.61"))

    def test_a_rescan_relabels_the_rows_and_keeps_the_choice_without_saving(self):
        self._snes_cores(_Core("snes9x_libretro.so", "Snes9x", "1.61"), _Core("bsnes_libretro.so", "bsnes", "115"))
        self.prefs.relabel_core_rows()
        row = self._core_row("SFC")
        row.set_selected(2)
        self.assertEqual(self.config.get_console_core_override("SFC"), "bsnes_libretro.so")
        self.win.calls.clear()
        # "Update cores" brought a newer bsnes (and the list order moved).
        self._snes_cores(_Core("bsnes_libretro.so", "bsnes", "116"), _Core("snes9x_libretro.so", "Snes9x", "1.61"))
        with mock.patch.object(self.config, "set_console_core_override") as save:
            self.prefs.relabel_core_rows()
        save.assert_not_called()
        self.assertEqual(self._labels(row)[1:], ["bsnes v116", "Snes9x v1.61"])
        self.assertEqual(row._core_filenames[row.get_selected()], "bsnes_libretro.so")
        # The handler is back: a choice made afterwards is saved again.
        row.set_selected(2)
        self.assertEqual(self.config.get_console_core_override("SFC"), "snes9x_libretro.so")

    def test_a_chosen_core_that_is_gone_after_the_rescan_shows_automatic(self):
        self._snes_cores(_Core("snes9x_libretro.so", "Snes9x", "1.61"), _Core("bsnes_libretro.so", "bsnes", "115"))
        self.prefs.relabel_core_rows()
        row = self._core_row("SFC")
        row.set_selected(2)
        self._snes_cores(_Core("snes9x_libretro.so", "Snes9x", "1.62"))
        self.prefs.relabel_core_rows()
        self.assertEqual(row.get_selected(), 0)

    def test_a_console_left_with_no_core_says_so_again(self):
        row = self._core_row("SFC")
        self._snes_cores()
        self.prefs.relabel_core_rows()
        self.assertFalse(row.get_visible())
        self.assertIsNone(row._core_filenames)
        self.assertTrue(self.prefs._no_core_rows["SFC"].get_visible())

    def test_a_console_that_gets_its_first_core_offers_the_picker(self):
        # Code review of PR 1409: the deferred download or a repair lands the
        # first core of a console while the dialog is open.
        self.assertTrue(self.prefs._no_core_rows["GB"].get_visible())
        self.assertFalse(self.prefs._core_rows["GB"].get_visible())
        self.win.core_catalog.cores_by_console["GB"] = [_Core("gambatte_libretro.so", "Gambatte", "v0.5.0")]
        self.prefs.relabel_core_rows()
        row = self._core_row("GB")
        self.assertTrue(row.get_visible())
        self.assertFalse(self.prefs._no_core_rows["GB"].get_visible())
        self.assertEqual(self._labels(row)[1:], ["Gambatte v0.5.0"])
        self.assertEqual(row.get_selected(), 0)
        self.assertFalse(self.config.get_console_core_override("GB"))

    def test_relabelling_before_the_cores_page_exists_does_nothing(self):
        # The page is built lazily, the first time it is shown.
        del self.prefs._core_rows
        with mock.patch.object(self.prefs, "_core_row_choices") as choices:
            self.prefs.relabel_core_rows()
        choices.assert_not_called()

    def test_an_opt_in_core_once_downloaded_names_automatic_again(self):
        # Code review of PR 1409: the whole row follows the catalog, not
        # only the chosen entry.
        catalog = self.win.core_catalog
        catalog.downloadable = {"ARCADE": [_Core("fbneo_libretro.so", "FinalBurn Neo · download")]}
        catalog.names = {"fbneo_libretro.so": "FinalBurn Neo"}
        self.prefs = _built_preferences(self.win)
        row = self._core_row("ARCADE")
        self.win.hold_core_downloads = True
        row.set_selected(1)
        catalog.downloadable = {}
        catalog.cores_by_console["ARCADE"] = [_Core("fbneo_libretro.so", "FinalBurn Neo", "1.0.0.03")]
        self.win.held_core_download(True)
        auto = self.prefs.t("settings.cores.automatic", core="FinalBurn Neo v1.0.0.03")
        self.assertEqual(self._labels(row), [auto, "FinalBurn Neo v1.0.0.03"])
        self.assertEqual(row.get_subtitle(), self.prefs.t("settings.cores.auto_resolves", core="FinalBurn Neo v1.0.0.03"))
        self.assertEqual(row._core_filenames[row.get_selected()], "fbneo_libretro.so")

    def _with_pokedaisy(self):
        catalog = self.win.core_catalog
        catalog.downloadable = {"SFC": [_Core("pokedaisy_libretro.so", "PokeDaisy · download")]}
        catalog.names = {"pokedaisy_libretro.so": "PokeDaisy"}
        self.prefs = _built_preferences(self.win)
        return self._core_row("SFC")

    def test_a_core_fetched_only_on_purpose_says_why_and_offers_itself(self):
        # Issue 1142: FinalBurn Neo is never downloaded unasked.
        catalog = self.win.core_catalog
        catalog.downloadable = {"ARCADE": [_Core("fbneo_libretro.so", "FinalBurn Neo · download")]}
        self.prefs = _built_preferences(self.win)
        row = self._core_row("ARCADE")
        self.assertEqual(row._core_filenames, [None, "fbneo_libretro.so"])
        self.assertEqual(row.get_model().get_string(0), self.prefs.t("settings.cores.none"))
        self.assertEqual(row.get_subtitle(), self.prefs.t("settings.cores.opt_in", core="FinalBurn Neo"))
        # A console whose only offer is an optional core says just "none".
        catalog.downloadable = {"ARCADE": [_Core("pokedaisy_libretro.so", "PokeDaisy · download")]}
        self.prefs = _built_preferences(self.win)
        self.assertEqual(self._core_row("ARCADE").get_subtitle(), self.prefs.t("settings.cores.none"))

    def test_an_optional_core_is_offered_after_the_installed_ones(self):
        # Issue 1025.
        row = self._with_pokedaisy()
        self.assertEqual(row._core_filenames, [None, "snes9x_libretro.so", "pokedaisy_libretro.so"])
        self.assertEqual(row.get_model().get_string(2), "PokeDaisy · download")

    def test_an_optional_core_is_saved_and_relabelled_once_downloaded(self):
        row = self._with_pokedaisy()
        self.win.hold_core_downloads = True
        row.set_selected(2)
        self.assertFalse(self.config.get_console_core_override("SFC"))
        # Installed: the catalog lists it with the others now.
        catalog = self.win.core_catalog
        catalog.downloadable = {}
        catalog.cores_by_console["SFC"].append(_Core("pokedaisy_libretro.so", "PokeDaisy", "1.0"))
        self.win.held_core_download(True)
        self.assertEqual(self.config.get_console_core_override("SFC"), "pokedaisy_libretro.so")
        self.assertEqual(row.get_model().get_string(2), "PokeDaisy v1.0")
        self.assertEqual(row.get_selected(), 2)
        self.assertEqual(len(self.called("_warn_missing_bios_for_core")), 1)

    def test_a_failed_download_puts_the_row_back(self):
        row = self._with_pokedaisy()
        row.set_selected(1)
        self.win.hold_core_downloads = True
        row.set_selected(2)
        self.win.held_core_download(False)
        self.assertEqual(row.get_selected(), 1)
        self.assertEqual(self.config.get_console_core_override("SFC"), "snes9x_libretro.so")

    def test_a_failed_download_with_no_previous_choice_goes_back_to_automatic(self):
        row = self._with_pokedaisy()
        self.win.hold_core_downloads = True
        row.set_selected(2)
        self.win.held_core_download(False)
        self.assertEqual(row.get_selected(), 0)

    def test_an_impossible_core_index_stores_nothing(self):
        row = self._core_row("SFC")
        before = self.config.get_console_core_override("SFC")
        with mock.patch.object(row, "get_selected", return_value=99):
            self.prefs._on_core_changed(row, None, "SFC")
        self.assertEqual(self.config.get_console_core_override("SFC"), before)

    def test_a_console_with_no_core_installed_resolves_to_nothing(self):
        self.assertIsNone(self.prefs._resolved_core_for("GB"))

    def test_an_override_wins_over_the_catalog_when_resolving(self):
        self.config.set_console_core_override("GB", "gambatte_libretro.so")
        self.assertEqual(self.prefs._resolved_core_for("GB"), "gambatte_libretro.so")

    def test_the_advanced_group_is_hidden_when_no_core_publishes_options(self):
        with mock.patch.object(
            prefs_module.core_options, "options_for_core", return_value=[]
        ):
            self.prefs._refresh_core_options()
        self.assertFalse(self.prefs._core_options_group.get_visible())
        self.assertEqual(self.prefs._core_options_rows, [])


@needs_display
class TheConsoleGraphicsRowsTests(_PreferencesCase):
    """Issue 1530: one "Graphics" row per console whose core has them."""

    def test_a_graphics_console_gets_one_row_and_its_options_stay_advanced(self):
        self.config.set_console_core_override("SFC", "bsnes_libretro.so")
        self.prefs._refresh_core_options()
        [row] = [row for row in self.prefs._graphics_rows if row.console_id == "SFC"]
        self.assertEqual(row.get_title(), self.prefs.t("graphics.title"))
        self.assertTrue(self.prefs._core_options_group.get_visible())
        self.assertFalse(any(r._core_option[0] == "SFC" for r in self.prefs._core_options_rows))
        with mock.patch("openemux.ui.graphics_dialog.GraphicsDialog") as dialog:
            row.emit("activated")
        dialog.assert_called_once_with(self.win, console="SFC")
        dialog.return_value.present.assert_called_once_with(self.prefs)
        # A refresh takes the rows away before building them again.
        self.prefs._refresh_core_options()
        self.assertEqual(len([r for r in self.prefs._graphics_rows if r.console_id == "SFC"]), 1)


def _walk(widget):
    """Every descendant of a widget, depth first."""
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from _walk(child)
        child = child.get_next_sibling()


@needs_display
class TheCoreOptionRowsTests(_PreferencesCase):
    """Issue #296: settings the core understands, which the config cannot carry."""

    def setUp(self):
        super().setUp()
        self.option = CoreOption(
            "test_option", "core_options.test", ["a", "b"], "a"
        )
        patcher = mock.patch.object(
            prefs_module.core_options,
            "options_for_core",
            lambda filename, console: [self.option] if filename else [],
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        label_patch = mock.patch.object(
            prefs_module.core_options, "value_label", lambda value, *_: f"label:{value}"
        )
        label_patch.start()
        self.addCleanup(label_patch.stop)
        self.prefs._refresh_core_options()

    def test_a_core_with_options_gets_a_row_and_the_group_appears(self):
        self.assertTrue(self.prefs._core_options_rows)
        self.assertTrue(self.prefs._core_options_group.get_visible())

    def test_changing_an_option_stores_it_against_that_console_and_core(self):
        row = self.prefs._core_options_rows[0]
        console_id, core_filename, option = row._core_option
        row.set_selected(1)
        stored = self.config.core_options.get_for_console(console_id, core_filename)
        self.assertEqual(stored[option.key], option.values[1])

    def test_an_impossible_option_index_stores_nothing(self):
        row = self.prefs._core_options_rows[0]
        console_id, core_filename, option = row._core_option
        with mock.patch.object(row, "get_selected", return_value=99):
            self.prefs._on_core_option_changed(row, None)
        self.assertEqual(
            self.config.core_options.get_for_console(console_id, core_filename), {}
        )

    def test_a_stored_value_the_core_no_longer_offers_falls_back_to_the_default(self):
        row = self.prefs._core_options_rows[0]
        console_id, core_filename, option = row._core_option
        # The store refuses a value the option does not list, so the row can
        # only ever land on something the core accepts.
        self.config.core_options.set_for_console(
            console_id, core_filename, option.key, "gone"
        )
        self.prefs._refresh_core_options()
        self.assertEqual(self.prefs._core_options_rows[0].get_selected(), 0)


@needs_display
class TheGameBoyColorsRowTests(_PreferencesCase):
    """Issue #1134: "Colors" under Game Boy with Gambatte, and nowhere else."""

    def _rows_for(self, console_id):
        return [row for row in self.prefs._core_options_rows if row._core_option[0] == console_id]

    def _labels(self, row):
        model = row.get_model()
        return [model.get_string(i) for i in range(model.get_n_items())]

    def test_game_boy_with_gambatte_gets_a_translated_colors_row(self):
        self.config.set_console_core_override("GB", "gambatte_libretro.so")
        self.prefs._refresh_core_options()
        [row] = self._rows_for("GB")
        self.assertEqual(row.get_title(), self.prefs.t("core_options.gb_colors"))
        self.assertEqual(self._labels(row), [
            self.prefs.t("core_options.gb_colors.off"),
            self.prefs.t("core_options.gb_colors.auto"),
            self.prefs.t("core_options.gb_colors.gbc"),
            self.prefs.t("core_options.gb_colors.sgb"),
        ])
        self.assertEqual(row.get_selected(), 0)
        self.assertTrue(self.prefs._core_options_group.get_visible())

    def test_picking_a_color_stores_it_for_game_boy(self):
        self.config.set_console_core_override("GB", "gambatte_libretro.so")
        self.prefs._refresh_core_options()
        [row] = self._rows_for("GB")
        row.set_selected(2)
        self.assertEqual(
            self.config.core_options.get_for_console("GB", "gambatte_libretro.so"),
            {"gambatte_gb_colorization": "GBC"},
        )

    def test_game_boy_color_with_gambatte_has_no_colors_row(self):
        self.config.set_console_core_override("GBC", "gambatte_libretro.so")
        self.prefs._refresh_core_options()
        self.assertEqual(self._rows_for("GBC"), [])

    def test_game_boy_with_mgba_has_no_colors_row(self):
        self.config.set_console_core_override("GB", "mgba_libretro.so")
        self.prefs._refresh_core_options()
        self.assertEqual(self._rows_for("GB"), [])


@needs_display
class TheDsScreenLayoutRowTests(TheGameBoyColorsRowTests):
    """Issue 1574: "Screen layout" is a Graphics setting now (per game, and
    the console's in its Graphics row), no longer an Advanced row."""

    def test_the_ds_and_3ds_get_a_graphics_row_and_no_layout_row(self):
        for console_id, core in (("NDS", "desmume_libretro.so"), ("NDS", "melonds_libretro.so"),
                                 ("N3DS", "azahar_libretro.so")):
            with self.subTest(core):
                self.config.set_console_core_override(console_id, core)
                self.prefs._refresh_core_options()
                self.assertEqual(self._rows_for(console_id), [])
                self.assertIn(console_id, [row.console_id for row in self.prefs._graphics_rows])


@needs_display
class TheSystemPageTests(_PreferencesCase):
    def setUp(self):
        super().setUp()
        self.setUpToastCapture()

    def test_the_language_row_opens_on_the_running_locale(self):
        self.assertEqual(
            self.prefs._locale_ids[self.prefs._language_combo.get_selected()], "en"
        )

    def test_choosing_another_language_applies_it_and_reopens_the_dialog(self):
        index = self.prefs._locale_ids.index("pt_BR")
        with mock.patch.object(prefs_module.GLib, "idle_add") as idle_add:
            self.prefs._language_combo.set_selected(index)
        self.assertEqual(self.called("_apply_language_change")[-1][1][0], "pt_BR")
        idle_add.assert_called_once_with(self.prefs._reopen_after_language)

    def test_choosing_the_language_already_running_changes_nothing(self):
        self.prefs._on_language_changed()
        self.assertEqual(self.called("_apply_language_change"), [])

    def test_an_impossible_language_index_changes_nothing(self):
        with mock.patch.object(
            self.prefs._language_combo, "get_selected", return_value=999
        ):
            self.prefs._on_language_changed()
        self.assertEqual(self.called("_apply_language_change"), [])

    def test_reopening_after_a_language_change_closes_and_asks_for_a_new_dialog(self):
        self.assertFalse(self.prefs._reopen_after_language())
        # Back on the page the language was picked on (issue 1047).
        self.assertEqual(self.called("_open_preferences"), [("_open_preferences", (), {"page": "system"})])

    def test_choosing_a_theme_stores_it_and_repaints_the_header_button(self):
        with mock.patch("openemux.ui.theming.apply_theme") as apply_theme:
            self.prefs._theme_combo.set_selected(self.prefs._themes.index("dark"))
        apply_theme.assert_called_once()
        self.assertEqual(self.config.get_ui_settings()["theme"], "dark")
        self.assertEqual(len(self.called("_sync_theme_button")), 1)

    def test_an_impossible_theme_index_changes_nothing(self):
        before = self.config.get_ui_settings()["theme"]
        row = mock.Mock()
        row.get_selected.return_value = 99
        self.prefs._on_theme_changed(row)
        self.assertEqual(self.config.get_ui_settings()["theme"], before)

    def test_the_background_picture_switch_is_stored_and_applied(self):
        self.assertTrue(self.prefs._background_picture_row.get_active())
        self.assertTrue(self.prefs._background_strength_row.get_sensitive())
        with mock.patch("openemux.ui.theming.set_background_picture") as applied:
            self.prefs._background_picture_row.set_active(False)
        applied.assert_called_once_with(False, 100)
        self.assertFalse(self.config.get_ui_settings()["background_picture"])
        self.assertFalse(self.prefs._background_strength_row.get_sensitive())
        prefs = _built_preferences(self.win)
        self.assertFalse(prefs._background_picture_row.get_active())
        self.assertFalse(prefs._background_strength_row.get_sensitive())

    def test_the_wallpaper_rows_sit_above_the_picture_switch_and_close_with_it(self):
        # Issue 1235.
        rows = self.prefs.wallpaper_rows
        group = rows.row.get_ancestor(Adw.PreferencesGroup)
        self.assertIs(group, self.prefs._background_picture_row.get_ancestor(Adw.PreferencesGroup))
        self.assertIsNotNone(rows.transparency_row.get_parent())
        with mock.patch.object(rows, "close") as close:
            self.prefs._on_closed()
        close.assert_called_once()

    def test_the_wheel_over_the_strength_slider_scrolls_the_page_instead(self):
        scale = self.prefs._background_strength_scale
        self.prefs.present()
        scrolled = scale.get_ancestor(Gtk.ScrolledWindow)
        self.assertIsNotNone(scrolled)
        adjustment = scrolled.get_vadjustment()
        adjustment.set_upper(10000)
        adjustment.set_page_size(100)
        adjustment.set_value(0)
        wheel = mock.Mock()
        wheel.get_unit.return_value = Gdk.ScrollUnit.WHEEL
        self.assertTrue(self.prefs._scroll_page_not_strength(wheel, 0, 2))
        moved = adjustment.get_value()
        self.assertGreaterEqual(moved, 96)
        touchpad = mock.Mock()
        touchpad.get_unit.return_value = Gdk.ScrollUnit.SURFACE
        self.prefs._scroll_page_not_strength(touchpad, 0, 10)
        self.assertEqual(adjustment.get_value(), moved + 10)
        self.assertEqual(scale.get_value(), 100)  # the slider never moved
        old_gtk = mock.Mock(spec=[])  # no get_unit before GTK 4.8: a notch
        self.prefs._scroll_page_not_strength(old_gtk, 0, 1)
        self.assertGreaterEqual(adjustment.get_value(), moved + 10 + 48)
        with mock.patch.object(scale, "get_ancestor", return_value=None):
            self.assertTrue(self.prefs._scroll_page_not_strength(wheel, 0, 1))

    def test_the_strength_slider_applies_once_it_rests(self):
        scale = self.prefs._background_strength_scale
        self.assertEqual(scale.get_value(), 100)
        timeouts = []
        removed = []
        with mock.patch("openemux.ui.preferences.GLib.timeout_add",
                        lambda delay, fn: timeouts.append((delay, fn)) or len(timeouts)), \
             mock.patch("openemux.ui.preferences.GLib.source_remove", removed.append), \
             mock.patch("openemux.ui.theming.set_background_picture") as applied:
            scale.set_value(70)
            scale.set_value(40)
            self.assertEqual(removed, [1])
            applied.assert_not_called()
            delay, fn = timeouts[-1]
            self.assertEqual(delay, prefs_module.BACKGROUND_STRENGTH_DELAY_MS)
            self.assertFalse(fn())
        applied.assert_called_once_with(True, 40)
        self.assertEqual(self.config.get_ui_settings()["background_strength"], 40)
        self.assertEqual(self.prefs._format_strength(scale, 39.6), "40%")
        self.assertEqual(_built_preferences(self.win)._background_strength_scale.get_value(), 40)

    def test_turning_the_tips_off_is_stored_and_applied(self):
        self.prefs._tips_row.set_active(False)
        self.assertFalse(self.config.get_ui_settings()["show_tips"])
        self.assertEqual(self.called("_apply_tips_visibility")[-1][1][0], False)

    def test_the_semi_transparent_bar_switch_is_stored(self):
        # Issue #477: off by default, read again at the next launch.
        self.assertFalse(self.prefs._translucent_bar_row.get_active())
        self.prefs._translucent_bar_row.set_active(True)
        self.assertTrue(self.config.get_ui_settings()["translucent_game_bar"])
        prefs = _built_preferences(self.win)
        self.assertTrue(prefs._translucent_bar_row.get_active())

    def test_the_controller_label_family_and_the_swap_are_stored(self):
        # Issue 914: the hint bar's letters and a Nintendo-style confirm.
        self.assertEqual(self.prefs._glyph_family_row.get_selected(), 0)
        self.prefs._glyph_family_row.set_selected(2)
        self.assertEqual(self.config.get_controller_glyph_family(), "playstation")
        self.prefs._swap_confirm_row.set_active(True)
        self.assertTrue(self.config.get_swap_confirm_cancel())
        self.assertEqual(len(self.called("apply_controller_preferences")), 2)
        prefs = _built_preferences(self.win)
        self.assertEqual(prefs._glyph_family_row.get_selected(), 2)
        self.assertTrue(prefs._swap_confirm_row.get_active())

    def test_the_resume_switch_is_stored_and_the_page_re_read(self):
        # Issue 910: off by default; the resume badges follow the setting, so
        # the page on screen is re-read when it flips.
        self.assertFalse(self.prefs._auto_resume_row.get_active())
        self.prefs._auto_resume_row.set_active(True)
        self.assertTrue(self.config.get_auto_resume())
        self.assertTrue(self.called("_reload_current_page"))
        prefs = _built_preferences(self.win)
        self.assertTrue(prefs._auto_resume_row.get_active())

    def test_the_click_opens_details_switch_is_stored(self):
        # Issue 1072: on by default; the grid asks for it at every click.
        self.assertTrue(self.prefs._click_opens_details_row.get_active())
        self.prefs._click_opens_details_row.set_active(False)
        self.assertFalse(self.config.get_click_opens_details())
        prefs = _built_preferences(self.win)
        self.assertFalse(prefs._click_opens_details_row.get_active())

    def test_the_status_suggestions_switch_is_stored(self):
        # Issue 1171: on by default, in the Games group.
        row = self.prefs._status_suggestions_row
        games = self.prefs._click_opens_details_row.get_ancestor(Adw.PreferencesGroup)
        self.assertIs(row.get_ancestor(Adw.PreferencesGroup), games)
        self.assertTrue(row.get_active())
        row.set_active(False)
        self.assertFalse(self.config.get_play_status_suggestions())
        prefs = _built_preferences(self.win)
        self.assertFalse(prefs._status_suggestions_row.get_active())

    def test_the_start_fullscreen_switch_is_stored(self):
        # Issue #505: windowed by default, read again at the next launch.
        self.assertFalse(self.prefs._start_fullscreen_row.get_active())
        self.prefs._start_fullscreen_row.set_active(True)
        self.assertTrue(self.config.get_ui_settings()["start_games_fullscreen"])
        prefs = _built_preferences(self.win)
        self.assertTrue(prefs._start_fullscreen_row.get_active())

    def test_the_log_panel_switch_is_applied_by_the_window(self):
        # The window owns the setting, the panel and the bar button, and keeps
        # all three in step (issue #461).
        self.prefs._log_panel_row.set_active(True)
        self.assertEqual(self.called("set_log_panel_visible")[-1][1][0], True)

    def test_the_log_panel_switch_starts_where_the_setting_is(self):
        self.config.set_show_log_panel(True)
        prefs = _built_preferences(self.win)
        self.assertTrue(prefs._log_panel_row.get_active())

    def test_report_a_bug_opens_the_dialog(self):
        self.prefs._report_row.emit("activated")
        self.assertEqual(len(self.called("show_bug_report")), 1)

    def test_gamepad_navigation_is_applied_by_the_window_which_owns_it(self):
        row = self.prefs._gamepad_nav_row
        row.set_active(not row.get_active())
        self.assertEqual(len(self.called("_apply_gamepad_navigation")), 1)

    def test_the_welcome_on_startup_switch_is_stored(self):
        self.prefs._welcome_startup_row.set_active(False)
        self.assertFalse(self.config.get_show_welcome_on_startup())

    def test_opening_the_welcome_tour_closes_preferences_first(self):
        with mock.patch.object(self.prefs, "close") as close:
            self.prefs._on_open_welcome(None)
        close.assert_called_once()
        self.assertEqual(len(self.called("_open_welcome")), 1)

    def _bootstrap_subtitle(self):
        prefs = _built_preferences(self.win)
        subtitles = [
            row.get_subtitle()
            for row in _walk(prefs._pages["system"])
            if isinstance(row, Adw.ActionRow)
            and row.get_title() == "settings.system.bootstrap.title"
        ]
        self.assertEqual(len(subtitles), 1)
        return subtitles[0]

    def test_a_library_that_never_finished_setup_says_it_is_pending(self):
        self.assertEqual(
            self._bootstrap_subtitle(), "settings.system.bootstrap.pending"
        )

    def test_a_finished_setup_says_so(self):
        self.config.start_bootstrap_run()
        self.config.finish_bootstrap_success()
        self.assertEqual(self._bootstrap_subtitle(), "settings.system.bootstrap.ok")

    def test_a_failed_setup_names_the_step_that_broke(self):
        self.config.start_bootstrap_run()
        self.config.finish_bootstrap_failure("cores_download", "no network")
        self.assertEqual(
            self._bootstrap_subtitle(), "settings.system.bootstrap.failed"
        )

    # -- Verify cores (issue #512) -------------------------------------------
    def test_the_verify_cores_row_is_followed_by_update_cores(self):
        row = self.prefs._verify_cores_row
        self.assertEqual(row.get_title(), "settings.system.cores.verify.title")
        self.assertEqual(row.get_subtitle(), "settings.system.cores.verify.subtitle")
        self.assertTrue(row.get_visible())
        self.assertTrue(row.get_activatable())
        self.assertIs(row.get_next_sibling(), self.prefs._update_cores_row)

    # -- Update cores (issue 1360) ---------------------------------------------
    def test_the_update_cores_row_closes_the_setup_group(self):
        row = self.prefs._update_cores_row
        self.assertEqual(row.get_title(), "settings.system.cores.update.title")
        self.assertEqual(row.get_subtitle(), "settings.system.cores.update.subtitle")
        self.assertTrue(row.get_visible())
        self.assertTrue(row.get_activatable())
        self.assertIsNone(row.get_next_sibling())

    def test_activating_update_cores_asks_the_window_for_the_update(self):
        self.prefs._update_cores_row.emit("activated")
        self.assertEqual(self.called("_start_core_update"), [("_start_core_update", (), {})])

    def test_update_cores_is_offered_on_every_package(self):
        # The Flatpak too, since it bundles RetroArch (issue 1558).
        self.assertTrue(self.prefs._update_cores_row.get_visible())

    def test_a_running_core_job_turns_update_cores_busy_and_back(self):
        row = self.prefs._update_cores_row
        self.prefs.set_core_job_running(True)
        self.assertFalse(row.get_sensitive())
        self.assertEqual(row.get_subtitle(), "settings.system.cores.verify.running")
        self.assertTrue(self.prefs._update_cores_spinner.get_visible())
        self.assertFalse(self.prefs._update_cores_chevron.get_visible())
        self.prefs.set_core_job_running(False)
        self.assertTrue(row.get_sensitive())
        self.assertEqual(row.get_subtitle(), "settings.system.cores.update.subtitle")
        self.assertFalse(self.prefs._update_cores_spinner.get_visible())

    def test_activating_it_asks_the_window_for_a_manual_check(self):
        self.prefs._verify_cores_row.emit("activated")
        self.assertEqual(
            self.called("_start_core_repair"), [("_start_core_repair", (), {"manual": True})]
        )

    def test_it_is_offered_on_every_package(self):
        self.assertTrue(self.prefs._verify_cores_row.get_visible())

    def test_a_running_check_turns_the_row_busy_and_back(self):
        row = self.prefs._verify_cores_row
        self.prefs.set_core_job_running(True)
        self.assertFalse(row.get_sensitive())
        self.assertEqual(row.get_subtitle(), "settings.system.cores.verify.running")
        self.assertTrue(self.prefs._verify_cores_spinner.get_visible())
        self.assertFalse(self.prefs._verify_cores_chevron.get_visible())
        self.prefs.set_core_job_running(False)
        self.assertTrue(row.get_sensitive())
        self.assertEqual(row.get_subtitle(), "settings.system.cores.verify.subtitle")
        self.assertFalse(self.prefs._verify_cores_spinner.get_visible())

    def test_reopened_mid_check_it_opens_busy(self):
        self.win._core_repair_running = True
        prefs = _built_preferences(self.win)
        self.assertFalse(prefs._verify_cores_row.get_sensitive())


@needs_display
class TheBigPictureGroupTests(_PreferencesCase):
    """The couch layout's two settings, reachable from the desk as well."""

    def test_the_rows_open_on_the_stored_settings(self):
        self.assertFalse(self.prefs._big_picture_start_row.get_active())
        self.assertEqual(self.prefs._big_picture_text_size_row.get_value(), 100)
        self.config.set_big_picture_start(True)
        self.config.set_big_picture_text_size(120)
        prefs = _built_preferences(self.win)
        self.assertTrue(prefs._big_picture_start_row.get_active())
        self.assertEqual(prefs._big_picture_text_size_row.get_value(), 120)
        self.assertIs(
            prefs._big_picture_start_row.get_ancestor(Adw.PreferencesPage), prefs._pages["system"]
        )

    def test_the_switch_stores_whether_to_start_in_big_picture(self):
        self.prefs._big_picture_start_row.set_active(True)
        self.assertTrue(self.config.get_big_picture_settings()["start"])
        self.prefs._big_picture_start_row.set_active(False)
        self.assertFalse(self.config.get_big_picture_settings()["start"])

    def test_the_text_size_is_stored_and_reaches_a_running_shell(self):
        # No shell (the mode was never entered): the value is only stored.
        self.win.big_picture_shell = None
        self.prefs._big_picture_text_size_row.set_value(130)
        self.assertEqual(self.config.get_big_picture_settings()["text_size"], 130)
        shell = mock.Mock()
        self.win.big_picture_shell = shell
        self.prefs._big_picture_text_size_row.set_value(140)
        self.assertEqual(self.config.get_big_picture_settings()["text_size"], 140)
        shell.apply_scale.assert_called_once()
        # The spin row steps by ten, between 80 and 150.
        adjustment = self.prefs._big_picture_text_size_row.get_adjustment()
        self.assertEqual((adjustment.get_lower(), adjustment.get_upper(), adjustment.get_step_increment()), (80, 150, 10))


@needs_display
class TheAchievementsAccountTests(_PreferencesCase):
    def setUp(self):
        super().setUp()
        self.setUpToastCapture()

    def test_a_signed_out_account_asks_for_one(self):
        self.assertIsNotNone(self.prefs._cheevos_user_row)
        self.assertIsNotNone(self.prefs._cheevos_sign_in)

    def test_a_successful_sign_in_stores_the_token_and_turns_them_on(self):
        self.assertFalse(self.prefs._on_achievements_login_ok("player1", "tok"))
        store = self.config.achievements
        self.assertTrue(store.is_signed_in())
        self.assertEqual(store.get_username(), "player1")
        self.assertTrue(store.get_enabled())
        self.assertEqual(self.toasts(), ["toast.achievements.signed_in"])

    def test_a_signed_in_account_offers_the_two_switches_and_a_way_out(self):
        self.config.achievements.set_account("player1", "tok")
        self.prefs._refresh_achievements()
        switches = [
            row for row in self.prefs._achievements_rows if isinstance(row, Adw.SwitchRow)
        ]
        self.assertEqual(len(switches), 2)

    def test_the_enable_switch_writes_straight_to_the_store(self):
        self.config.achievements.set_account("player1", "tok")
        self.prefs._refresh_achievements()
        enable, hardcore = [
            row for row in self.prefs._achievements_rows if isinstance(row, Adw.SwitchRow)
        ]
        enable.set_active(False)
        hardcore.set_active(True)
        self.assertFalse(self.config.achievements.get_enabled())
        self.assertTrue(self.config.achievements.get_hardcore())

    def test_signing_out_forgets_the_account(self):
        self.config.achievements.set_account("player1", "tok")
        self.prefs._refresh_achievements()
        self.prefs._on_achievements_sign_out(None)
        self.assertFalse(self.config.achievements.is_signed_in())
        self.assertEqual(self.toasts(), ["toast.achievements.signed_out"])

    def test_the_web_api_key_row(self):
        # Issue 1026: the library's progress needs the user's Web API key.
        self.config.achievements.set_account("player1", "tok")
        self.prefs._refresh_achievements()
        self.assertEqual(self.prefs._cheevos_key_row.get_text(), "")
        self.prefs._cheevos_key_row.set_text("key123")
        self.win.achievements.on = True
        self.prefs._cheevos_key_row.emit("apply")
        self.assertEqual(self.config.achievements.get_web_api_key(), "key123")
        self.assertEqual(self.win.achievements.changes, 1)
        self.prefs._cheevos_key_row.set_text("")
        self.win.achievements.on = False
        self.prefs._cheevos_key_row.emit("apply")
        self.assertEqual(self.config.achievements.get_web_api_key(), "")
        self.assertEqual(self.toasts(), ["toast.achievements.key_saved", "toast.achievements.key_removed"])

    def _key_focus(self):
        controllers = self.prefs._cheevos_key_row.observe_controllers()
        return [
            controllers.get_item(i) for i in range(controllers.get_n_items())
            if isinstance(controllers.get_item(i), Gtk.EventControllerFocus)
        ][-1]

    def test_the_key_is_kept_when_the_field_loses_the_focus(self):
        # Issue 1227: a pasted key kept without pressing the check mark.
        self.config.achievements.set_account("player1", "tok")
        self.prefs._refresh_achievements()
        self.prefs._cheevos_key_row.set_text(" key123 ")
        self.win.achievements.on = True
        self._leave_key_field()
        self.assertEqual(self.config.achievements.get_web_api_key(), "key123")
        self.assertEqual(self.toasts(), ["toast.achievements.key_saved"])
        # Leaving it again unchanged saves nothing more.
        self._leave_key_field()
        self.assertEqual(self.win.achievements.changes, 1)
        self.assertEqual(self.toasts(), ["toast.achievements.key_saved"])

    def _leave_key_field(self, focus=None, root=False):
        """Emit the field's "leave" with the focus landing on ``focus``."""
        fake_root = mock.Mock()
        fake_root.get_focus.return_value = focus
        with mock.patch.object(
            self.prefs, "get_root", return_value=fake_root if root else None
        ), mock.patch.object(GLib, "idle_add", side_effect=lambda fn, *a: fn(*a)):
            self._key_focus().emit("leave")

    def test_the_key_waits_while_the_window_is_inactive(self):
        # Switching to the browser mid-paste leaves the focus in the field:
        # a half-typed key is not saved.
        self.config.achievements.set_account("player1", "tok")
        self.prefs._refresh_achievements()
        row = self.prefs._cheevos_key_row
        row.set_text("key1")
        self._leave_key_field(focus=row, root=True)
        self._leave_key_field(focus=row.get_delegate() or row.get_first_child(), root=True)
        self.assertEqual(self.config.achievements.get_web_api_key(), "")
        self.assertEqual(self.win.achievements.changes, 0)

    def test_the_key_toast_follows_where_the_focus_went(self):
        self.config.achievements.set_account("player1", "tok")
        self.prefs._refresh_achievements()
        row = self.prefs._cheevos_key_row
        self.win.achievements.on = True
        # Another row of Settings: the dialog says it.
        row.set_text("key1")
        inside = mock.Mock()
        inside.is_ancestor.side_effect = lambda widget: widget is self.prefs
        self._leave_key_field(focus=inside, root=True)
        self.assertEqual(self.toasts(), ["toast.achievements.key_saved"])
        self.assertEqual(self.called("_toast"), [])
        # Settings closing (the focus back in the window): the window says it.
        row.set_text("key2")
        self._leave_key_field(focus=Gtk.Button(), root=True)
        self.assertEqual(self.config.achievements.get_web_api_key(), "key2")
        self.assertEqual(self.toasts(), ["toast.achievements.key_saved"])
        self.assertEqual(
            [call[1] for call in self.called("_toast")], [("toast.achievements.key_saved",)]
        )
        # ...and when nothing there takes the focus.
        row.set_text("key3")
        self._leave_key_field(focus=None, root=True)
        self.assertEqual(len(self.called("_toast")), 2)
        # Not in a window at all: the dialog.
        row.set_text("key4")
        self._leave_key_field()
        self.assertEqual(len(self.toasts()), 2)

    def test_signing_out_does_not_take_the_focus_from_the_key(self):
        self.config.achievements.set_account("player1", "tok")
        self.prefs._refresh_achievements()
        sign_out = self.prefs._achievements_rows[0]
        buttons = []
        child = sign_out.get_first_child()
        stack = [child] if child else []
        while stack:
            widget = stack.pop()
            if isinstance(widget, Gtk.Button):
                buttons.append(widget)
            nxt = widget.get_first_child()
            while nxt is not None:
                stack.append(nxt)
                nxt = nxt.get_next_sibling()
        flat = [b for b in buttons if b.has_css_class("flat")]
        self.assertTrue(flat)
        self.assertFalse(any(b.get_focus_on_click() for b in flat))

    def test_the_key_is_kept_when_settings_closes(self):
        self.config.achievements.set_account("player1", "tok")
        self.prefs._refresh_achievements()
        self.prefs._cheevos_key_row.set_text("key123")
        self.win.achievements.on = True
        self.prefs._on_closed()
        self.assertEqual(self.config.achievements.get_web_api_key(), "key123")
        self.assertEqual(self.win.achievements.changes, 1)
        # The dialog is going away: the window says it.
        self.assertEqual(self.toasts(), [])
        self.assertEqual(
            [call[1] for call in self.called("_toast")], [("toast.achievements.key_saved",)]
        )

    def test_closing_with_no_key_field_saves_nothing(self):
        # Signed out: no field at all.
        self.prefs._on_closed()
        # A field left from before a sign-out is not the account's any more.
        self.config.achievements.set_account("player1", "tok")
        self.prefs._refresh_achievements()
        stale = self.prefs._cheevos_key_row
        self.prefs._on_achievements_sign_out(None)
        stale.set_text("key123")
        self.prefs._commit_achievements_key()
        self.assertEqual(self.config.achievements.get_web_api_key(), "")
        self.assertEqual(self.win.achievements.changes, 1)

    def test_signing_in_and_out_tells_the_library(self):
        self.prefs._on_achievements_login_ok("player1", "tok")
        self.prefs._on_achievements_sign_out(None)
        self.assertEqual(self.win.achievements.changes, 2)

    def test_the_sort_order_combo_offers_progress_only_while_on(self):
        from openemux.core.library_view import SORT_ACHIEVEMENTS

        self.assertNotIn(SORT_ACHIEVEMENTS, self.prefs._sort_orders)
        self.win.achievements.on = True
        self.assertIn(SORT_ACHIEVEMENTS, _built_preferences(self.win)._sort_orders)

    def test_a_rejected_sign_in_reports_the_reason_and_re_arms_the_button(self):
        self.prefs._cheevos_sign_in.set_sensitive(False)
        self.assertFalse(self.prefs._on_achievements_login_failed("bad credentials"))
        self.assertTrue(self.prefs._cheevos_sign_in.get_sensitive())
        self.assertEqual(self.toasts(), ["toast.achievements.failed"])

    def test_the_sign_in_runs_off_the_main_thread_and_reports_back(self):
        self.prefs._cheevos_user_row.set_text("  player1  ")
        self.prefs._cheevos_password_row.set_text("secret")
        with mock.patch.object(
            prefs_module.retroachievements, "login", return_value="tok"
        ) as login, mock.patch.object(prefs_module.GLib, "idle_add") as idle_add:
            self.prefs._on_achievements_sign_in(None)
            _wait_for(lambda: idle_add.call_count == 1)
        login.assert_called_once_with("player1", "secret")
        self.assertEqual(
            idle_add.call_args[0], (self.prefs._on_achievements_login_ok, "player1", "tok")
        )
        self.assertFalse(self.prefs._cheevos_sign_in.get_sensitive())

    def test_a_login_the_server_refuses_comes_back_as_a_failure(self):
        with mock.patch.object(
            prefs_module.retroachievements,
            "login",
            side_effect=retroachievements.LoginError("nope"),
        ), mock.patch.object(prefs_module.GLib, "idle_add") as idle_add:
            self.prefs._on_achievements_sign_in(None)
            _wait_for(lambda: idle_add.call_count == 1)
        self.assertEqual(
            idle_add.call_args[0][0], self.prefs._on_achievements_login_failed
        )


@needs_display
class BezelRowsTests(_PreferencesCase):
    """Issue #507: one bezel row per 4:3 console, without a real picker."""

    def setUp(self):
        super().setUp()
        self.setUpToastCapture()
        self.dialogs = []
        patcher = mock.patch.object(prefs_module.Gtk, "FileDialog", self._dialog_factory)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _dialog_factory(self):
        dialog = mock.Mock()
        self.dialogs.append(dialog)
        return dialog

    def png(self, name="Frame.png", width=960, height=540):
        # Decodable: the import decodes it, not only its header.
        import gi
        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import GdkPixbuf
        path = self.tmp / name
        pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, width, height)
        pixbuf.fill(0x204060FF)
        pixbuf.savev(str(path), "png", [], [])
        return path

    def chosen(self, path):
        dialog = mock.Mock()
        source = mock.Mock()
        source.get_path.return_value = str(path) if path else ""
        dialog.open_finish.return_value = source
        return dialog

    def select(self, console, mode):
        self.prefs._bezel_rows[console].set_selected(prefs_module.bezels.BEZEL_MODES.index(mode))

    def test_the_group_lives_on_the_bezels_subpage(self):
        # Issue 1046: no longer inline on Video, between the bar and shaders.
        self.assertEqual(
            _group_titles(self.prefs._bezels_subpage), ["prefs.group.bezels"]
        )
        self.assertNotIn("prefs.group.bezels", _group_titles(self.prefs._pages["video"]))

    def test_only_the_4_3_consoles_have_a_row_and_all_read_none(self):
        self.assertEqual(set(self.prefs._bezel_rows), prefs_module.bezels.BEZEL_CONSOLES)
        for row in self.prefs._bezel_rows.values():
            self.assertEqual(row.get_selected(), 0)
            self.assertFalse(row._bezel_button.get_visible())

    def test_picking_simple_is_stored_and_none_clears_it(self):
        self.select("MD", "simple")
        self.assertEqual(self.config.get_bezel_for_console("MD"), "simple")
        self.assertEqual(
            _built_preferences(self.win)._bezel_rows["MD"].get_selected(), 1)
        self.select("MD", "none")
        self.assertEqual(self.config.get_bezel_for_console("MD"), "none")

    def test_an_impossible_selection_stores_nothing(self):
        row = mock.Mock()
        row.get_selected.return_value = 99
        self.prefs._on_bezel_changed(row, None, "MD")
        self.assertEqual(self.config.get_bezel_for_console("MD"), "none")

    def test_custom_with_no_image_yet_opens_the_picker(self):
        self.select("PS", "custom")
        self.dialogs[0].open.assert_called_once()
        self.assertEqual(self.config.get_bezel_for_console("PS"), "none")

    def test_the_picker_never_gets_the_dialog_itself_as_its_parent(self):
        # Gtk.FileDialog.open() raises TypeError for an Adw.Dialog parent.
        self.select("PS", "custom")
        self.assertIsNone(self.dialogs[0].open.call_args[0][0])

    def test_the_picker_belongs_to_the_window_the_dialog_is_shown_in(self):
        window = Gtk.Window()
        self.addCleanup(window.destroy)
        with mock.patch.object(self.prefs, "get_root", return_value=window):
            self.select("PS", "custom")
        self.assertIs(self.dialogs[0].open.call_args[0][0], window)

    def test_a_chosen_image_is_imported_and_shown(self):
        self.select("PS", "custom")
        self.prefs._on_bezel_image_chosen(self.chosen(self.png()), None, "PS")
        row = self.prefs._bezel_rows["PS"]
        self.assertEqual(self.config.get_bezel_for_console("PS"), "custom")
        self.assertEqual(row.get_subtitle(), "Frame.png")
        self.assertTrue(row._bezel_button.get_visible())
        self.assertEqual(row.get_selected(), 2)

    def test_custom_again_reuses_the_stored_image_without_asking(self):
        self.config.set_custom_bezel("PS", self.png())
        self.config.set_bezel_for_console("PS", "none")
        prefs = _built_preferences(self.win)
        prefs._bezel_rows["PS"].set_selected(2)
        self.assertEqual(self.dialogs, [])
        self.assertEqual(self.config.get_bezel_for_console("PS"), "custom")

    def test_the_button_opens_the_picker_for_another_image(self):
        self.config.set_custom_bezel("PS", self.png())
        prefs = _built_preferences(self.win)
        prefs._bezel_rows["PS"]._bezel_button.emit("clicked")
        self.dialogs[0].open.assert_called_once()

    def test_a_dismissed_picker_goes_back_to_the_previous_choice(self):
        self.select("FC", "simple")
        self.select("FC", "custom")
        dialog = mock.Mock()
        dialog.open_finish.side_effect = GLib.Error("dismissed")
        self.prefs._on_bezel_image_chosen(dialog, None, "FC")
        self.assertEqual(self.prefs._bezel_rows["FC"].get_selected(), 1)
        self.assertEqual(self.config.get_bezel_for_console("FC"), "simple")

    def test_a_pick_with_no_local_path_goes_back_too(self):
        self.select("FC", "custom")
        self.prefs._on_bezel_image_chosen(self.chosen(None), None, "FC")
        self.assertEqual(self.prefs._bezel_rows["FC"].get_selected(), 0)

    def test_a_bad_image_is_refused_with_a_toast(self):
        bad = self.tmp / "photo.png"
        bad.write_bytes(b"\xff\xd8\xff" * 20)
        self.select("SFC", "custom")
        self.prefs._on_bezel_image_chosen(self.chosen(bad), None, "SFC")
        self.prefs._on_bezel_image_chosen(self.chosen(self.png("s.png", 64, 64)), None, "SFC")
        self.assertEqual(self.toasts(), ["toast.bezels.not_png", "toast.bezels.too_small"])
        self.assertEqual(self.prefs._bezel_rows["SFC"].get_selected(), 0)
        self.assertEqual(self.config.get_bezel_for_console("SFC"), "none")


@needs_display
class SaveBackupTests(_PreferencesCase):
    """Issue #293: export and import, without ever opening a real picker."""

    def setUp(self):
        super().setUp()
        self.setUpToastCapture()
        self.dialogs = []
        patcher = mock.patch.object(
            prefs_module.Gtk, "FileDialog", self._dialog_factory
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def _dialog_factory(self):
        dialog = mock.Mock()
        self.dialogs.append(dialog)
        return dialog

    def test_the_export_picker_offers_a_default_filename(self):
        self.prefs._on_export_saves(None)
        dialog = self.dialogs[0]
        dialog.set_initial_name.assert_called_once_with(
            save_backup.default_backup_name()
        )
        dialog.save.assert_called_once()
        self.assertIsNone(dialog.save.call_args[0][0])  # not the Adw.Dialog

    def test_a_chosen_export_target_starts_the_backup(self):
        target = mock.Mock()
        target.get_path.return_value = str(self.tmp / "backup.zip")
        dialog = mock.Mock()
        dialog.save_finish.return_value = target
        with mock.patch.object(save_backup, "export_saves_async") as export:
            self.prefs._on_export_target_chosen(dialog, None)
        self.assertEqual(export.call_args[0][0], str(self.tmp / "backup.zip"))

    def test_a_dismissed_export_picker_starts_nothing(self):
        dialog = mock.Mock()
        dialog.save_finish.side_effect = GLib.Error("dismissed")
        with mock.patch.object(save_backup, "export_saves_async") as export:
            self.prefs._on_export_target_chosen(dialog, None)
        export.assert_not_called()

    def test_an_export_target_with_no_local_path_starts_nothing(self):
        target = mock.Mock()
        target.get_path.return_value = ""
        dialog = mock.Mock()
        dialog.save_finish.return_value = target
        with mock.patch.object(save_backup, "export_saves_async") as export:
            self.prefs._on_export_target_chosen(dialog, None)
        export.assert_not_called()

    def test_a_finished_export_reports_what_it_wrote(self):
        self.assertFalse(self.prefs._on_export_done({"states": 3, "saves": 4}))
        self.assertEqual(self.toasts(), ["toast.saves.exported"])

    def test_a_failed_export_reports_the_error_instead(self):
        self.assertFalse(self.prefs._on_export_done({"error": "disk full"}))
        self.assertEqual(self.toasts(), ["toast.saves.failed"])

    def test_the_import_picker_opens_for_reading(self):
        self.prefs._on_import_saves(None)
        self.dialogs[0].open.assert_called_once()
        self.assertIsNone(self.dialogs[0].open.call_args[0][0])

    def test_a_chosen_archive_starts_the_restore(self):
        source = mock.Mock()
        source.get_path.return_value = str(self.tmp / "backup.zip")
        dialog = mock.Mock()
        dialog.open_finish.return_value = source
        with mock.patch.object(save_backup, "import_saves_async") as restore:
            self.prefs._on_import_source_chosen(dialog, None)
        self.assertEqual(restore.call_args[0][0], str(self.tmp / "backup.zip"))

    def test_an_import_keeps_what_it_replaces_in_the_save_history(self):
        # Issue 1168: on by default, so the import gets a hook...
        source = mock.Mock()
        source.get_path.return_value = str(self.tmp / "backup.zip")
        dialog = mock.Mock()
        dialog.open_finish.return_value = source
        self.win.save_history = mock.Mock()
        with mock.patch.object(save_backup, "import_saves_async") as restore:
            self.prefs._on_import_source_chosen(dialog, None)
        self.assertTrue(callable(restore.call_args.kwargs["before_overwrite"]))
        # ...and none with the history off.
        self.config.set_save_history_enabled(False)
        with mock.patch.object(save_backup, "import_saves_async") as restore:
            self.prefs._on_import_source_chosen(dialog, None)
        self.assertIsNone(restore.call_args.kwargs["before_overwrite"])

    def test_the_save_history_switch_is_stored(self):
        # Issue 1168: on by default; off keeps the copies already made.
        self.assertTrue(self.prefs._save_history_row.get_active())
        self.prefs._save_history_row.set_active(False)
        self.assertFalse(self.config.get_save_history_enabled())
        prefs = _built_preferences(self.win)
        self.assertFalse(prefs._save_history_row.get_active())

    def test_a_dismissed_import_picker_starts_nothing(self):
        dialog = mock.Mock()
        dialog.open_finish.side_effect = GLib.Error("dismissed")
        with mock.patch.object(save_backup, "import_saves_async") as restore:
            self.prefs._on_import_source_chosen(dialog, None)
        restore.assert_not_called()

    def test_an_import_source_with_no_local_path_starts_nothing(self):
        source = mock.Mock()
        source.get_path.return_value = ""
        dialog = mock.Mock()
        dialog.open_finish.return_value = source
        with mock.patch.object(save_backup, "import_saves_async") as restore:
            self.prefs._on_import_source_chosen(dialog, None)
        restore.assert_not_called()

    def test_a_finished_import_reports_what_it_restored(self):
        self.assertFalse(
            self.prefs._on_import_done({"restored": 5, "skipped": 1, "errors": []})
        )
        self.assertEqual(self.toasts(), ["toast.saves.imported"])

    def test_an_import_that_restored_nothing_reports_the_first_error(self):
        self.assertFalse(
            self.prefs._on_import_done(
                {"restored": 0, "errors": [{"error": "not a backup"}]}
            )
        )
        self.assertEqual(self.toasts(), ["toast.saves.failed"])

    def test_an_import_that_hit_errors_but_still_restored_reports_the_tally(self):
        self.assertFalse(
            self.prefs._on_import_done(
                {"restored": 2, "skipped": 0, "errors": [{"error": "one bad entry"}]}
            )
        )
        self.assertEqual(self.toasts(), ["toast.saves.imported"])


@needs_display
class LazyPagesTests(_PreferencesCase):
    """Only the page the dialog opens on is built up front (issue 1047)."""

    def setUp(self):
        super().setUp()
        self.prefs = OpenEmuxPreferences(self.win)

    def built(self):
        return set(self.prefs._built)

    def pump(self, seconds=0.2):
        context = GLib.MainContext.default()
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            context.iteration(False)

    def test_only_the_library_is_built_and_every_page_is_in_the_sidebar(self):
        self.assertEqual(self.built(), {"library"})
        self.assertEqual(list(self.prefs._pages), [name for name, _t, _i in prefs_module.PAGES])
        for name, title_key, icon in prefs_module.PAGES:
            shell = self.prefs._pages[name]
            self.assertEqual(shell.get_title(), title_key)
            self.assertEqual(shell.get_icon_name(), icon)
        self.assertIs(self.prefs.get_visible_page(), self.prefs._pages["library"])

    def test_opening_on_a_page_builds_that_page_alone(self):
        prefs = OpenEmuxPreferences(self.win, page="input")
        self.assertEqual(prefs._built, {"input"})
        self.assertIs(prefs.get_visible_page(), prefs._pages["input"])

    def test_an_unknown_page_opens_on_the_library(self):
        prefs = OpenEmuxPreferences(self.win, page="nowhere")
        self.assertEqual(prefs._built, {"library"})
        self.assertIs(prefs.get_visible_page(), prefs._pages["library"])

    def test_showing_a_page_builds_it_once(self):
        with mock.patch.object(
            OpenEmuxPreferences, "_build_cores_page", autospec=True
        ) as build:
            self.prefs.set_visible_page(self.prefs._pages["cores"])
            self.prefs.show_page("cores")
            self.prefs._ensure_page("cores")
        build.assert_called_once_with(self.prefs)
        self.assertIn("cores", self.built())

    def test_show_page_builds_the_page_and_ignores_unknown_names(self):
        self.prefs.show_page("video")
        self.assertIn("video", self.built())
        self.assertIs(self.prefs.get_visible_page(), self.prefs._pages["video"])
        self.prefs.show_page("nowhere")
        self.assertIs(self.prefs.get_visible_page(), self.prefs._pages["video"])

    def test_a_visible_page_that_is_no_shell_builds_nothing(self):
        with mock.patch.object(self.prefs, "get_visible_page", return_value=None):
            self.prefs._ensure_visible_page()
        self.assertEqual(self.built(), {"library"})

    def test_pointing_the_input_page_at_a_console_builds_it_first(self):
        self.prefs.select_input_console("FC")
        self.assertIn("input", self.built())
        self.assertEqual(self.prefs._current_console(), "FC")

    def test_opening_a_bios_row_builds_the_bios_page_first(self):
        self.prefs.show_bios_console("PS")
        self.assertIn("bios", self.built())

    def test_the_core_job_state_waits_for_the_system_page(self):
        self.prefs.set_core_job_running(True)
        self.assertFalse(hasattr(self.prefs, "_verify_cores_row"))
        self.win._core_repair_running = True
        self.prefs.show_page("system")
        self.assertFalse(self.prefs._verify_cores_row.get_sensitive())

    def test_a_key_on_another_page_never_reads_the_unbuilt_input_page(self):
        self.assertFalse(self.prefs._lights_keys())
        self.assertFalse(self.prefs._light_key(Gdk.KEY_a, 38, 0))
        self.assertNotIn("input", self.built())

    def test_the_rest_is_built_in_the_background_once_the_dialog_is_up(self):
        with mock.patch.object(prefs_module.GLib, "timeout_add", return_value=41) as later:
            self.prefs._on_mapped()
            self.prefs._on_mapped()  # mapped again: still one timer
        later.assert_called_once_with(
            prefs_module.BACKGROUND_BUILD_DELAY_MS, self.prefs._start_background_build
        )
        self.prefs._background_source = 0
        self.assertFalse(self.prefs._start_background_build())
        self.assertTrue(self.prefs._background_source)
        deadline = time.monotonic() + 10
        while self.prefs._background_source and time.monotonic() < deadline:
            GLib.MainContext.default().iteration(False)
        self.assertEqual(self.built(), {name for name, _t, _i in prefs_module.PAGES})
        self.assertEqual(self.prefs._background_source, 0)

    def test_a_page_that_fails_to_build_is_logged_and_never_retried(self):
        with mock.patch.object(
            OpenEmuxPreferences, "_build_system_page", autospec=True, side_effect=RuntimeError("boom")
        ) as build, self.assertLogs("openemux.ui.preferences", "ERROR"):
            self.prefs.show_page("system")
            self.prefs._ensure_page("system")
        build.assert_called_once_with(self.prefs)
        self.assertIs(self.prefs.get_visible_page(), self.prefs._pages["system"])
        # The page never got its row: the window's repair state is ignored.
        self.prefs.set_core_job_running(True)

    def test_a_failed_page_does_not_stop_the_background_build(self):
        with mock.patch.object(
            OpenEmuxPreferences, "_build_bios_page", autospec=True, side_effect=RuntimeError("boom")
        ), self.assertLogs("openemux.ui.preferences", "ERROR"):
            while self.prefs._build_next_page():
                pass
        self.assertEqual(self.built(), {name for name, _t, _i in prefs_module.PAGES})
        self.assertEqual(self.prefs._background_source, 0)

    def test_a_dialog_with_every_page_built_schedules_nothing(self):
        self.prefs.ensure_all_pages()
        with mock.patch.object(prefs_module.GLib, "timeout_add") as later:
            self.prefs._on_mapped()
        later.assert_not_called()

    def test_closing_mid_build_stops_the_background_build(self):
        self.prefs._start_background_build()
        self.prefs._on_closed()
        self.assertEqual(self.prefs._background_source, 0)
        self.pump()
        self.assertEqual(self.built(), {"library"})
        self.prefs._stop_background_build()  # nothing left to stop

    def test_hiding_the_dialog_stops_the_background_build(self):
        self.prefs._start_background_build()
        self.prefs._on_unmapped()
        self.assertEqual(self.prefs._background_source, 0)

    def test_the_search_finds_rows_of_a_page_built_after_the_dialog(self):
        # The dialog's search is over the rows the pages hold: a page built
        # later has to show up in it, or the background build is pointless.
        window = Gtk.Window()
        self.addCleanup(window.destroy)
        self.prefs.present(window)
        self.pump()
        self.prefs.ensure_all_pages()
        search = [
            button
            for button in _find_widgets(self.prefs, Gtk.ToggleButton)
            if button.get_icon_name() == "edit-find-symbolic"
        ]
        search[0].set_active(True)
        self.pump()
        entry = [e for e in _find_widgets(self.prefs, Gtk.SearchEntry) if e.get_mapped()][0]
        # A title only the Agents page has, by its (untranslated) key.
        entry.set_text("settings.agents.allow.title")
        self.pump(0.5)
        shown = [
            label.get_label()
            for label in _find_widgets(self.prefs, Gtk.Label)
            if label.get_mapped()
        ]
        self.assertIn("settings.agents.allow.title", shown)
        self.prefs.close()


def _find_widgets(root, kind):
    found = []
    child = root.get_first_child()
    while child is not None:
        if isinstance(child, kind):
            found.append(child)
        found.extend(_find_widgets(child, kind))
        child = child.get_next_sibling()
    return found

def _wait_for(predicate, timeout=5.0):
    """Block until a worker thread has reported back, or give up.

    The sign-in runs on a thread the dialog starts itself; polling is what
    keeps the assertion from racing it.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    raise AssertionError("the worker never reported back")


if __name__ == "__main__":
    unittest.main()
