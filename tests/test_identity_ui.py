"""Dump identification in the library window and in Game details (issue 1211).

A tiny dump list is built from synthetic files for each test: nothing is
downloaded, no real DAT is read, and the worker threads run inline.
"""

import unittest
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.test_identity import BODY, build_index
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    from openemux.core import hasher, identity
    from openemux.core.library_view import DUMP_COLUMN, VIEW_MODE_LIST, metadata_sort_order
    from openemux.ui import library_identity as module
    from openemux.ui import library_pages
    from openemux.ui.game_details import GameDetailsDialog
    from openemux.ui.grid import _cell_value
    from openemux.ui.library_identity import LibraryIdentity
    from openemux.ui.window import OpenEmuxWindow

#: Metroid as No-Intro lists it: the body without the iNES header.
METROID = ("FC", "Metroid (USA)", "no-intro", [BODY], ("USA", "En", "Rev 1", "metroid"))
INES = b"NES\x1a" + bytes(12)


def inline(target, *args):
    target(*args)


def idle(_target, *_args):
    """A runner that never runs."""


def answer(status, name="", source=""):
    return identity.Identification(status, name, "", "", "", source, "")


class _IdentityCase(WindowCase):
    def setUp(self):
        super().setUp()
        hasher.forget_rom_digests()
        self.addCleanup(hasher.forget_rom_digests)
        self.metroid = self.rom("FC")
        self.chrono = self.rom("SFC", 0)
        # The verified one carries its iNES header, as every NES file does.
        with open(self.metroid["path"], "wb") as handle:
            handle.write(INES + BODY)
        with open(self.chrono["path"], "wb") as handle:
            handle.write(b"\x07" * 4096)
        self.library = self.win.identity
        self.library._start_thread = lambda target: target()

    def install_list(self):
        build_index(self.config.store_path("identity_index") / identity.DB_FILENAME, [METROID])
        self.library.identifier.index.reload()

    def run_pass(self):
        started = self.library.start_refresh()
        self.pump()
        return started

    def drain(self, workers):
        """Run the queued workers, and what each queues, until none is left."""
        ran = 0
        while workers:
            workers.pop(0)()
            self.pump()
            ran += 1
        return ran


@needs_display
class WithoutAListTests(_IdentityCase):
    def test_nothing_is_checked_and_no_column_is_offered(self):
        self.assertFalse(self.library.available())
        with mock.patch.object(self.win.tasks, "begin") as banner:
            self.assertTrue(self.run_pass())
        banner.assert_not_called()
        self.assertFalse(self.library.running)
        self.assertFalse(self.library.available())
        self.assertEqual(self.library.status(self.metroid).status, identity.NOT_CHECKED)
        self.assertEqual(self.library.cell_text(self.metroid["path"]), "")
        self.config.set_table_columns(["region", DUMP_COLUMN])
        self.assertNotIn(DUMP_COLUMN, self.win.metadata.columns_for({"view_mode": VIEW_MODE_LIST}))
        self.assertNotIn(DUMP_COLUMN, self.win.metadata.column_choices())
        self.assertIsNone(library_pages._identity_for(self.win))

    def test_a_corrupt_list_is_no_list(self):
        path = self.config.store_path("identity_index") / identity.DB_FILENAME
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"not a database")
        self.library.identifier.index.reload()
        self.run_pass()
        self.assertFalse(self.library.available())
        self.assertEqual(self.library.status(self.metroid).status, identity.NOT_CHECKED)

    def test_a_list_that_fails_to_load_is_no_list(self):
        with mock.patch.object(self.library.identifier.index, "version", side_effect=RuntimeError("bug")):
            with self.assertLogs(module.logger, "ERROR"):
                self.run_pass()
        self.assertFalse(self.library.running)


@needs_display
class ThePassTests(_IdentityCase):
    def setUp(self):
        super().setUp()
        self.install_list()

    def test_the_pass_reads_and_fills_the_empty_fields(self):
        # Not loaded until a pass loads it, on its worker (issue 1272).
        self.assertFalse(self.library.available())
        self.assertEqual(self.library.status(self.metroid).status, identity.PENDING)
        self.assertTrue(self.run_pass())
        self.assertFalse(self.library.running)
        self.assertTrue(self.library.available())
        self.assertEqual(self.library.cell_text(self.metroid["path"]), self.said("identity.cell.verified"))
        self.assertEqual(self.library.cell_text(self.chrono["path"]), self.said("identity.cell.unknown"))
        store = self.win.game_metadata
        self.assertEqual(store.value(self.metroid["path"], "region"), "USA")
        self.assertEqual(store.value(self.metroid["path"], "version"), "Rev 1")
        self.assertEqual(store.value(self.metroid["path"], "languages"), "En")
        self.assertIn(DUMP_COLUMN, self.win.metadata.column_choices())
        self.assertIs(library_pages._identity_for(self.win), self.library)

    def test_a_value_the_user_typed_is_kept_and_the_fill_happens_once(self):
        store = self.win.game_metadata
        store.set_fields(self.metroid["path"], {"region": "Japan"})
        self.run_pass()
        self.assertEqual(store.value(self.metroid["path"], "region"), "Japan")
        self.assertEqual(store.value(self.metroid["path"], "version"), "Rev 1")
        store.set_fields(self.metroid["path"], {"region": "Japan", "version": "", "languages": ""})
        self.run_pass()
        self.assertEqual(store.value(self.metroid["path"], "version"), "")
        self.assertEqual(self.library.fill_metadata({self.metroid["path"]: {"region": "USA"}}), [])

    def test_a_game_the_store_skipped_is_not_marked_filled(self):
        # Renamed or deleted while the pass ran: its new path must still be
        # filled later, so the old one is not marked.
        self.run_pass()
        path = self.chrono["path"]
        self.library.identifier.cache.put(path, {"stamp": "1", "kind": "none"})
        with mock.patch.object(self.win.game_metadata, "update_many", return_value=[]):
            self.assertEqual(self.library.fill_metadata({path: {"region": "USA"}}), [])
        self.assertFalse(self.library.identifier.is_filled(path))

    def test_a_rom_hack_says_so(self):
        self.win.game_metadata.set_fields(self.chrono["path"], {"rom_hack": "1"})
        self.run_pass()
        self.assertTrue(self.library.is_rom_hack(self.chrono["path"]))
        self.assertEqual(self.library.cell_text(self.chrono["path"]), self.said("identity.cell.rom_hack"))

    def test_every_cell(self):
        path = self.metroid["path"]
        with mock.patch.object(self.library.identifier, "known_answer") as cached:
            for status, key in (
                (identity.NOT_CHECKED, "identity.cell.not_checked"),
                (identity.VERIFIED, "identity.cell.verified"),
            ):
                cached.return_value = answer(status)
                self.assertEqual(self.library.cell_text(path), self.said(key))
            cached.return_value = answer(identity.PENDING)
            self.assertEqual(self.library.cell_text(path), "")

    def test_asked_again_while_running_runs_once_more(self):
        workers = []
        self.library._start_thread = workers.append
        self.assertTrue(self.library.start_refresh())
        self.assertTrue(self.library.running)
        self.assertFalse(self.library.start_refresh())
        # Load and pass, then once more: load and pass again.
        self.assertEqual(self.drain(workers), 4)
        self.assertFalse(self.library.running)

    def test_a_cancelled_pass_does_not_run_again(self):
        workers = []
        self.library._start_thread = workers.append
        self.library.start_refresh()
        self.library.start_refresh()
        self.library._cancel.set()
        self.assertEqual(self.drain(workers), 2)
        self.assertFalse(self.library.running)
        self.assertEqual(self.library.cell_text(self.metroid["path"]), "")

    def test_a_failing_pass_still_finishes(self):
        with mock.patch.object(self.library, "_run", side_effect=RuntimeError("bug")):
            with self.assertLogs(module.logger, "ERROR"):
                self.run_pass()
        self.assertFalse(self.library.running)
        self.assertEqual(self.win.game_metadata.value(self.metroid["path"], "region"), "")

    def test_the_cache_is_saved_as_it_goes(self):
        with mock.patch.object(module, "SAVE_EVERY", 1), \
                mock.patch.object(self.library.identifier.cache, "save") as save:
            self.run_pass()
        self.assertGreaterEqual(save.call_count, 2)

    def test_the_page_redraws_only_when_it_shows_the_change(self):
        self.run_pass()
        self.config.set_table_columns(["region", DUMP_COLUMN])
        self.assertIn(DUMP_COLUMN, self.win.metadata.columns_for({"view_mode": VIEW_MODE_LIST}))
        with mock.patch.object(self.win, "_reload_current_page") as reload, \
                mock.patch.object(self.win.metadata, "columns_for", return_value=["region"]) as columns:
            self.library._redraw(False)
            reload.assert_not_called()
            self.library._redraw(True)
            self.assertEqual(reload.call_count, 1)
            columns.return_value = ["region", DUMP_COLUMN]
            self.library._redraw(False)
            self.assertEqual(reload.call_count, 2)
            columns.return_value = ["region"]
            with mock.patch.object(
                OpenEmuxWindow, "_sort_order",
                mock.PropertyMock(return_value=metadata_sort_order(DUMP_COLUMN)),
            ):
                self.library._redraw(False)
            self.assertEqual(reload.call_count, 3)

    def test_the_dump_column_comes_back_when_the_list_loads(self):
        # Not only when the whole pass ends (issue 1272 review).
        workers = []
        self.library._start_thread = workers.append
        with mock.patch.object(self.win, "_reload_current_page") as reload, \
                mock.patch.object(self.win.metadata, "columns_for", return_value=["region", DUMP_COLUMN]):
            self.assertTrue(self.library.start_refresh())
            workers.pop(0)()  # the list loads
            self.pump()
            self.assertTrue(self.library.available())
            self.assertEqual(reload.call_count, 1)
            self.assertEqual(len(workers), 1)  # the pass has not run yet
            self.drain(workers)
        self.assertEqual(reload.call_count, 2)

    def test_one_game_checked_on_demand(self):
        got = []
        self.library.check(self.metroid, got.append)
        self.pump()
        self.assertEqual(got[0].status, identity.VERIFIED)
        self.assertEqual(got[0].name, "Metroid (USA)")
        with mock.patch.object(self.library.identifier, "identify", side_effect=OSError("gone")):
            with self.assertLogs(module.logger, "ERROR"):
                self.library.check(self.metroid, got.append)
                self.pump()
        self.assertEqual(got[1].status, identity.NOT_CHECKED)

    def test_a_smart_playlist_on_screen_follows_each_pass(self):
        with mock.patch.object(self.win.smart_playlists, "refresh") as refresh:
            self.run_pass()
        refresh.assert_called_once_with()

    def test_the_main_thread_never_opens_the_list(self):
        # After the pass, everything the window asks comes from its answers.
        self.run_pass()
        index = self.library.identifier.index
        with mock.patch.object(index, "version", side_effect=AssertionError("loaded")), \
                mock.patch.object(index, "query", side_effect=AssertionError("queried")), \
                mock.patch.object(identity, "read_entry", side_effect=AssertionError("read")):
            self.assertTrue(self.library.available())
            self.assertEqual(self.library.status(self.metroid).status, identity.VERIFIED)
            self.assertEqual(self.library.cell_text(self.chrono["path"]), self.said("identity.cell.unknown"))
            self.assertEqual(self.library.dump_status(self.metroid["path"]), "verified")
            self.assertEqual(self.library.dump_status(self.chrono["path"]), "unknown")
            self.assertEqual(self.library.dump_status("/nowhere.nes"), "not_checked")

    def test_a_game_changed_since_the_pass_waits_for_the_next(self):
        self.run_pass()
        with open(self.metroid["path"], "ab") as handle:
            handle.write(b"!")
        self.library.identifier.entry(self.metroid["path"], "FC")
        self.assertEqual(self.library.status(self.metroid).status, identity.PENDING)
        self.assertEqual(self.library.dump_status(self.metroid["path"]), "not_checked")

    def test_a_compressed_image_is_not_checked_without_a_read(self):
        self.run_pass()
        chd = dict(self.metroid, path=self.metroid["path"] + ".chd")
        self.assertEqual(self.library.status(chd).status, identity.NOT_CHECKED)

    def test_renames_and_deletions_are_followed(self):
        self.run_pass()
        moved = self.metroid["path"] + ".moved"
        self.library.repath(self.metroid["path"], moved)
        self.assertEqual(self.library.cell_text(moved), self.said("identity.cell.verified"))
        self.library.forget(moved)
        self.assertEqual(self.library.cell_text(moved), "")

    def test_the_window_moves_and_drops_the_checksums_with_the_game(self):
        # Through the window's one list of per-game stores (issue 1209).
        self.run_pass()
        moved = self.metroid["path"] + ".moved"
        with mock.patch.object(self.library, "repath") as repath, \
                mock.patch.object(self.library, "forget") as forget:
            data = self.win.game_data
            store = next(store for store in data.stores if store.name == "identity")
            store.repath(self.metroid["console"], self.metroid["path"], moved)
            store.forget(self.metroid["console"], moved)
        repath.assert_called_once_with(self.metroid["path"], moved)
        forget.assert_called_once_with(moved)

    def test_the_default_runner_starts_a_thread(self):
        fresh = LibraryIdentity(self.win, identifier=self.library.identifier)
        with mock.patch.object(module.threading, "Thread") as thread:
            fresh._start_thread(lambda: None)
        thread.return_value.start.assert_called_once()

    def test_the_dump_column_sorts_and_draws(self):
        self.run_pass()
        path = self.metroid["path"]
        self.assertEqual(self.win._sort_value(path, DUMP_COLUMN), self.said("identity.cell.verified"))
        self.assertEqual(self.win._sort_value(path, "region"), "USA")
        value = _cell_value(None, None, self.library)
        self.assertEqual(value(path, DUMP_COLUMN), self.said("identity.cell.verified"))
        self.assertEqual(value(path, "region"), "")
        value = _cell_value(self.win.game_metadata, None, self.library)
        self.assertEqual(value(path, "achievements"), "")
        self.assertEqual(value(path, "region"), "USA")


@needs_display
class GameDetailsTests(_IdentityCase):
    def dialog(self, rom, tab="file"):
        dialog = GameDetailsDialog(self.win, rom, tab=tab, lookup_runner=idle, render_runner=idle)
        self.addCleanup(dialog.force_close)
        return dialog

    def test_a_verified_dump(self):
        self.install_list()
        self.run_pass()
        dialog = self.dialog(self.metroid)
        self.assertTrue(dialog.dump_row.get_visible())
        self.assertEqual(
            dialog.dump_row.get_subtitle(),
            self.said("identity.status.verified", source=self.said("identity.source.no-intro")),
        )
        self.assertTrue(dialog.identified_row.get_visible())
        self.assertEqual(dialog.identified_row.get_subtitle(), "Metroid (USA)")
        self.assertFalse(dialog._start_identity_check())

    def test_not_recognized_and_rom_hack(self):
        self.install_list()
        self.run_pass()
        dialog = self.dialog(self.chrono)
        self.assertEqual(dialog.dump_row.get_subtitle(), self.said("identity.status.unknown"))
        self.assertFalse(dialog.identified_row.get_visible())
        self.win.game_metadata.set_fields(self.chrono["path"], {"rom_hack": "1"})
        dialog = self.dialog(self.chrono)
        self.assertEqual(dialog.dump_row.get_subtitle(), self.said("identity.status.rom_hack"))

    def test_not_checked_without_a_list(self):
        self.run_pass()
        dialog = self.dialog(self.metroid)
        self.assertEqual(dialog.dump_row.get_subtitle(), self.said("identity.status.not_checked"))
        self.assertFalse(dialog._start_identity_check())

    def test_before_any_pass_the_details_ask_on_a_worker(self):
        dialog = self.dialog(self.metroid, tab="summary")
        self.assertEqual(dialog.dump_row.get_subtitle(), self.said("identity.status.checking"))
        dialog.show_tab("file")
        self.pump()
        self.assertEqual(dialog.dump_row.get_subtitle(), self.said("identity.status.not_checked"))

    def test_an_unread_game_is_checked_when_the_file_tab_opens(self):
        self.install_list()
        dialog = self.dialog(self.metroid, tab="summary")
        self.assertEqual(dialog.dump_row.get_subtitle(), self.said("identity.status.checking"))
        dialog.show_tab("file")
        self.pump()
        self.assertEqual(dialog.identified_row.get_subtitle(), "Metroid (USA)")

    def test_the_sha1_row(self):
        dialog = self.dialog(self.metroid)
        dialog._run = inline
        dialog._hashes_started = False
        dialog.start_hashes()
        self.pump()
        self.assertEqual(len(dialog.sha1_row.get_subtitle()), 40)
        dialog._show_hashes(None, None)
        self.assertEqual(dialog.sha1_row.get_subtitle(), self.said("metadata.fact.unknown"))

    def test_a_game_not_identified_has_no_rows(self):
        with mock.patch.object(self.library, "status", return_value=None):
            dialog = self.dialog(self.metroid)
        self.assertFalse(dialog.dump_row.get_visible())
        self.assertFalse(dialog.identified_row.get_visible())
        self.assertFalse(dialog._start_identity_check())

    def test_a_window_without_the_check(self):
        with mock.patch.object(self.win, "identity", None):
            dialog = self.dialog(self.metroid)
            self.assertFalse(dialog.dump_row.get_visible())
            self.assertFalse(dialog._start_identity_check())

    def test_a_closed_dialog_ignores_a_late_answer(self):
        dialog = self.dialog(self.metroid)
        dialog._closed = True
        dialog._show_identity(answer(identity.VERIFIED, "X"))
        self.assertNotEqual(dialog.identified_row.get_subtitle(), "X")


if __name__ == "__main__":
    unittest.main()
