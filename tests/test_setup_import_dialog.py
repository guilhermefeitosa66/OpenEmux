"""Import from your old setup: the dialog, Settings group and tour slide (issue 1173).

Built against the real window over a throwaway home; the old setups are made
up in the test's own folder (``setup_import_fixtures``), never the user's.
"""

import time
import unittest
from pathlib import Path
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.setup_import_fixtures import PNG, gamelist, playlist, runtime_log, write
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import GLib

    from openemux.core.setup_import import plan as import_plan
    from openemux.core.setup_import import sources
    from openemux.ui import setup_import_dialog as module
    from openemux.ui.preferences import OpenEmuxPreferences
    from openemux.ui.setup_import_dialog import (
        SetupImportDialog,
        SetupImportGroup,
        journal_path,
        undo_last_import,
    )
    from openemux.ui.welcome import OLD_SETUP_SLIDE, SLIDES, WelcomeAssistant, slides_for

SNES_DB = "Nintendo - Super Nintendo Entertainment System.lpl"


def sync_runner(work, done):
    done(work())


def pump(until=lambda: False, seconds=2.0):
    context = GLib.MainContext.default()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and not until():
        context.iteration(False)


class _FakeFileDialog:
    """What a ``Gtk.FileDialog`` answer looks like to the callbacks."""

    def __init__(self, path=None, error=False):
        self.path = path
        self.error = error

    def _finish(self, _result):
        if self.error:
            raise GLib.Error("dismissed")
        if self.path is None:
            return None
        return mock.Mock(get_path=lambda: self.path)

    select_folder_finish = _finish
    save_finish = _finish


class _ImportCase(WindowCase):
    library = {"SFC": ["Chrono Trigger.sfc", "Super Metroid.sfc"], "FC": ["Metroid.nes"]}

    def setUp(self):
        super().setUp()
        self.roms = Path(self.config.get_roms_path())
        self.chrono = str(self.roms / "SFC" / "Chrono Trigger.sfc")
        self.metroid = str(self.roms / "SFC" / "Super Metroid.sfc")
        self.old = self.tmp / "old"
        self.retroarch = self._retroarch()
        self.esde = self._esde()

    def _retroarch(self):
        root = self.old / "retroarch"
        lists = root / "playlists"
        playlist(lists / SNES_DB, [self.chrono])
        runtime_log(lists / "logs" / "Snes9x" / "Chrono Trigger.lrtl", "10:00:00", "2024-01-02 03:04:05", 5)
        runtime_log(lists / "logs" / "Snes9x" / "Earthbound.lrtl", "1:00:00")
        playlist(lists / "builtin" / "content_favorites.lpl", [{"path": self.metroid, "db_name": SNES_DB}])
        return sources.retroarch_setup(root)

    def _esde(self):
        root = self.old / "ES-DE"
        media = root / "downloaded_media"
        write(media / "snes" / "covers" / "Super Metroid.png", "x").write_bytes(PNG)
        gamelist(
            root / "gamelists" / "snes" / "gamelist.xml",
            [
                {"path": "./Super Metroid.sfc", "rating": "1", "developer": "Nintendo", "favorite": "true"},
                {"path": "./Tetris.sfc", "favorite": "true"},
            ],
        )
        return sources.EsdeSetup(root, root / "gamelists", None, media)

    def dialog(self, setups=None, **kwargs):
        kwargs.setdefault("runner", sync_runner)
        dialog = SetupImportDialog(
            self.win, setups=[self.retroarch, self.esde] if setups is None else setups, **kwargs
        )
        self.addCleanup(dialog.force_close)
        return dialog


@needs_display
class SourcesPageTests(_ImportCase):
    def test_each_setup_found_is_a_switch(self):
        dialog = self.dialog()
        titles = [row.get_title() for row in dialog.setup_rows]
        self.assertEqual(titles, ["RetroArch", "ES-DE"])
        self.assertFalse(dialog.nothing_row.get_visible())
        self.assertTrue(dialog.look_button.get_sensitive())
        for row in dialog.setup_rows:
            row.set_active(False)
        self.assertEqual(dialog.chosen_setups(), [])
        self.assertFalse(dialog.look_button.get_sensitive())
        dialog.start_preview()
        self.assertIsNone(dialog.plan)

    def test_nothing_found_says_so_and_finds_the_usual_places_itself(self):
        dialog = self.dialog(setups=[])
        self.assertTrue(dialog.nothing_row.get_visible())
        self.assertFalse(dialog.look_button.get_sensitive())
        # Without setups handed in, the usual places are looked in: here the
        # throwaway home, which has none.
        found = SetupImportDialog(self.win)
        self.addCleanup(found.force_close)
        self.assertEqual(found.setups, [])

    def test_a_folder_picked_by_hand(self):
        dialog = self.dialog(setups=[])
        with mock.patch.object(dialog, "_toast") as toast:
            self.assertIsNone(dialog.add_folder(self.tmp / "nothing-here"))
        toast.assert_called_once_with("No RetroArch or ES-DE data in that folder")
        dialog.add_folder(self.tmp / "nothing-here")  # the real toast, once
        row = dialog.add_folder(self.esde.root)
        self.assertEqual(row.get_title(), "ES-DE")
        self.assertIsNone(dialog.add_folder(self.esde.root))
        self.assertTrue(dialog.look_button.get_sensitive())

    def test_the_folder_dialog_answers(self):
        dialog = self.dialog(setups=[])
        with mock.patch.object(module.Gtk, "FileDialog") as file_dialog:
            dialog._choose_folder()
        file_dialog.return_value.select_folder.assert_called_once()
        with mock.patch.object(dialog, "add_folder") as add:
            dialog._on_folder_chosen(_FakeFileDialog(error=True), None)
            dialog._on_folder_chosen(_FakeFileDialog(None), None)
            dialog._on_folder_chosen(_FakeFileDialog(str(self.esde.root)), None)
        add.assert_called_once_with(str(self.esde.root))


@needs_display
class PreviewTests(_ImportCase):
    def test_the_preview_counts_each_kind_and_writes_nothing(self):
        dialog = self.dialog()
        dialog.start_preview()
        plan = dialog.plan
        self.assertEqual((plan.found, plan.matched), (4, 2))
        rows = dialog.kind_rows
        self.assertEqual(rows["play"].get_subtitle(), "1 game")
        self.assertEqual(rows["favorites"].get_subtitle(), "1 game")
        self.assertEqual(rows["info"].get_subtitle(), "1 game")
        self.assertEqual(rows["covers"].get_subtitle(), "1 game")
        self.assertTrue(all(row.get_active() for row in rows.values()))
        self.assertTrue(dialog.import_button.get_sensitive())
        self.assertEqual(dialog.unmatched_row.get_title(), "2 not imported")
        self.assertEqual(self.win.play_history.play_seconds(self.chrono), 0.0)
        self.assertEqual(dialog.nav.get_visible_page().get_tag(), "preview")
        for row in rows.values():
            row.set_active(False)
        self.assertFalse(dialog.import_button.get_sensitive())

    def test_a_kind_with_nothing_to_bring_is_off(self):
        dialog = self.dialog(setups=[self.retroarch])
        dialog.start_preview()
        self.assertFalse(dialog.kind_rows["covers"].get_sensitive())
        self.assertFalse(dialog.kind_rows["covers"].get_active())

    def test_the_not_imported_list_and_saving_it(self):
        dialog = self.dialog()
        dialog.start_preview()
        dialog.unmatched_row.emit("activated")
        self.assertEqual(dialog.nav.get_visible_page().get_tag(), "unmatched")
        report = self.tmp / "report.txt"
        with mock.patch.object(dialog, "_toast") as toast:
            self.assertTrue(dialog.save_report(report))
            self.assertFalse(dialog.save_report(self.tmp))
        lines = sorted(report.read_text(encoding="utf-8").splitlines())
        self.assertEqual(lines, ["Earthbound\tSuper Nintendo\tNot in your library", "Tetris.sfc\tSuper Nintendo\tNot in your library"])
        self.assertEqual(toast.call_args_list[0].args, ("List saved",))
        self.assertIn("Could not save the list", toast.call_args_list[1].args[0])

    def test_the_save_dialog_answers(self):
        dialog = self.dialog()
        dialog.start_preview()
        with mock.patch.object(module.Gtk, "FileDialog") as file_dialog:
            dialog._choose_report_file()
        file_dialog.return_value.save.assert_called_once()
        with mock.patch.object(dialog, "save_report") as save:
            dialog._on_report_file(_FakeFileDialog(error=True), None)
            dialog._on_report_file(_FakeFileDialog(None), None)
            dialog._on_report_file(_FakeFileDialog("/tmp/x.txt"), None)
        save.assert_called_once_with("/tmp/x.txt")

    def test_a_preview_that_failed_goes_back_with_a_toast(self):
        dialog = self.dialog(runner=lambda work, done: done(RuntimeError("boom")))
        with mock.patch.object(dialog, "_toast") as toast:
            dialog.start_preview()
        self.assertIsNone(dialog.plan)
        self.assertIn("boom", toast.call_args.args[0])
        self.assertEqual(dialog.nav.get_visible_page().get_tag(), "sources")

    def test_the_preview_runs_on_a_worker_thread(self):
        results = []
        module.run_in_thread(lambda: 42, results.append)
        module.run_in_thread(lambda: 1 / 0, results.append)
        pump(until=lambda: len(results) == 2)
        self.assertIn(42, results)
        self.assertTrue(any(isinstance(r, ZeroDivisionError) for r in results))


@needs_display
class ApplyAndUndoTests(_ImportCase):
    def test_import_writes_refreshes_and_undo_puts_it_back(self):
        finished = []
        dialog = self.dialog(on_finished=lambda: finished.append(True))
        dialog.start_preview()
        with mock.patch.object(self.win, "refresh_library") as refresh, \
                mock.patch.object(self.win, "refresh_rom_artwork") as artwork:
            journal = dialog.apply()
        refresh.assert_called_once()
        self.assertEqual([c.args[0]["path"] for c in artwork.call_args_list], [self.metroid])
        self.assertEqual(self.win.play_history.play_seconds(self.chrono), 36000)
        self.assertEqual(self.win.play_history.play_count(self.chrono), 5)
        # An imported total has no session dates (issue 1457).
        self.assertEqual(self.win.play_sessions.paths(), [])
        self.assertTrue(self.win.playlist_manager.is_favorite(self.metroid))
        self.assertEqual(self.win.game_metadata.value(self.metroid, "rating"), "5")
        self.assertEqual(self.win.game_metadata.value(self.metroid, "developer"), "Nintendo")
        cover = Path(journal["covers"][0])
        self.assertEqual(cover, self.roms / "SFC" / "covers" / "Super Metroid.png")
        self.assertEqual(import_plan.load_journal(journal_path(self.config)), journal)
        self.assertEqual(dialog.nav.get_visible_page().get_tag(), "result")
        self.assertEqual(finished, [True])

        with mock.patch.object(dialog, "_toast") as toast, \
                mock.patch.object(self.win, "refresh_rom_artwork") as artwork:
            dialog.undo()
        toast.assert_called_once_with("Import undone")
        self.assertEqual([c.args[0]["path"] for c in artwork.call_args_list], [self.metroid])
        self.assertEqual(self.win.play_history.play_seconds(self.chrono), 0.0)
        self.assertFalse(self.win.playlist_manager.is_favorite(self.metroid))
        self.assertEqual(self.win.game_metadata.value(self.metroid, "rating"), "")
        self.assertFalse(cover.exists())
        self.assertIsNone(import_plan.load_journal(journal_path(self.config)))
        self.assertFalse(dialog.undo_button.get_sensitive())
        self.assertEqual(finished, [True, True])
        dialog.undo()
        self.assertFalse(undo_last_import(self.win))

    def test_undo_still_works_when_the_journal_file_was_not_saved(self):
        dialog = self.dialog()
        dialog.start_preview()
        with mock.patch.object(import_plan, "save_journal"):
            dialog.apply()
        self.assertIsNone(import_plan.load_journal(journal_path(self.config)))
        self.assertTrue(self.win.playlist_manager.is_favorite(self.metroid))
        dialog.undo()
        self.assertFalse(self.win.playlist_manager.is_favorite(self.metroid))
        self.assertEqual(self.win.play_history.play_seconds(self.chrono), 0.0)

    def test_a_rating_typed_by_hand_survives_the_import(self):
        self.win.game_metadata.set_fields(self.metroid, {"rating": "2"})
        dialog = self.dialog()
        dialog.start_preview()
        dialog.apply()
        self.assertEqual(self.win.game_metadata.value(self.metroid, "rating"), "2")
        self.assertEqual(self.win.game_metadata.value(self.metroid, "developer"), "Nintendo")

    def test_running_it_twice_changes_nothing_the_second_time(self):
        first = self.dialog()
        first.start_preview()
        first.apply()
        second = self.dialog()
        second.start_preview()
        self.assertEqual(second.plan.changes, [])
        self.assertFalse(second.import_button.get_sensitive())
        self.assertEqual(self.win.play_history.play_seconds(self.chrono), 36000)

    def test_apply_without_a_plan_does_nothing(self):
        dialog = self.dialog()
        self.assertIsNone(dialog.apply())


@needs_display
class SettingsGroupTests(_ImportCase):
    def test_the_group_is_on_the_library_page(self):
        prefs = OpenEmuxPreferences(self.win)
        self.addCleanup(prefs.force_close)
        prefs._ensure_page("library")
        self.assertIsInstance(prefs._setup_import_group, SetupImportGroup)

    def test_undo_shows_only_after_an_import(self):
        toasts = []
        group = SetupImportGroup(self.win, lambda text: toasts.append(text))
        self.assertFalse(group.undo_row.get_visible())
        dialog = group.open_dialog(setups=[self.esde])
        self.addCleanup(dialog.force_close)
        dialog._runner = sync_runner
        dialog.start_preview()
        dialog.apply()
        self.assertTrue(group.undo_row.get_visible())
        self.assertRegex(group.undo_row.get_subtitle(), r"^Imported on \d{4}-\d\d-\d\d \d\d:\d\d$")
        group.undo()
        self.assertEqual(toasts, ["Import undone"])
        self.assertFalse(group.undo_row.get_visible())
        group.undo()
        self.assertEqual(toasts, ["Import undone"])


@needs_display
class WelcomeSlideTests(_ImportCase):
    def test_the_slide_comes_after_import_only_with_a_setup(self):
        self.assertEqual(slides_for([]), list(SLIDES))
        with_setup = slides_for([self.esde])
        ids = [slide[0] for slide in with_setup]
        self.assertEqual(ids[ids.index("import") + 1], OLD_SETUP_SLIDE[0])
        self.assertEqual(len(with_setup), len(SLIDES) + 1)

    def test_the_tour_without_a_setup_has_no_slide(self):
        assistant = WelcomeAssistant(self.win)
        self.addCleanup(assistant.force_close)
        self.assertEqual(len(assistant.slides), len(SLIDES))

    def test_the_button_opens_the_import_with_the_setups_found(self):
        with mock.patch.object(sources, "find_setups", return_value=[self.esde]):
            assistant = WelcomeAssistant(self.win)
        self.addCleanup(assistant.force_close)
        self.assertEqual(assistant.carousel.get_n_pages(), len(SLIDES) + 1)
        self.assertEqual(assistant.old_setup_button.get_label(), "Bring over what you had…")
        self.assertEqual(assistant.old_setup_icon.get_icon_name(), OLD_SETUP_SLIDE[1])
        self.assertEqual(assistant.old_setup_icon.get_pixel_size(), 128)
        assistant._select_index(len(assistant.slides) - 1)
        self.assertEqual(assistant.next_button.get_label(), "Get started")
        with mock.patch.object(SetupImportDialog, "present") as present:
            dialog = assistant.open_old_setup_import()
        self.addCleanup(dialog.force_close)
        present.assert_called_once_with(self.win)
        self.assertEqual([row.setup for row in dialog.setup_rows], [self.esde])


@needs_display
class LabelTests(unittest.TestCase):
    def test_an_entry_is_named_by_its_console(self):
        from openemux.core.setup_import.model import Entry

        def where(consoles=(), system=None):
            return module.entry_where(Entry(source="x", name="n", label="n", consoles=consoles, system=system))

        self.assertEqual(where(consoles=("SFC",), system="snes"), "Super Nintendo")
        self.assertEqual(where(consoles=("FC", "FDS", "FC")), "Nintendo (NES), Famicom Disk System")
        self.assertEqual(where(system="snes"), "Super Nintendo")
        self.assertEqual(where(system="toaster"), "toaster")
        self.assertEqual(where(consoles=("ZZZ",)), "ZZZ")
        self.assertEqual(where(), "")

    def test_no_cover_copied_touches_no_card(self):
        win = mock.Mock()
        module.refresh_covers(win, [])
        win.playlist_manager.playlist_exists.assert_not_called()
        win.refresh_rom_artwork.assert_not_called()

    def test_game_counts(self):
        t = lambda key, **kw: {"setup_import.preview.games.one": "1 game"}.get(key, "{count} games").format(**kw)
        self.assertEqual(module.games_text(t, 1), "1 game")
        self.assertEqual(module.games_text(t, 3), "3 games")


if __name__ == "__main__":
    unittest.main()
