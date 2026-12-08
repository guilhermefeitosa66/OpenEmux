"""The "Codes for this game" page of the Cheats dialog (issue 1214), on the real window.

The cheat database is a small zip built here; downloads go through a fake
opener and threads run inline, so nothing reaches the network.
"""

import threading
import unittest
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.test_cheat_database import SMW_GENIE, SMW_RAW, SNES, FakeResponse, build_zip
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    from gi.repository import GLib

    from openemux.core import cheats
    from openemux.core.cheat_database import CheatDatabase, CheatDatabaseError
    from openemux.core.cheats import make_cheat
    from openemux.ui import cheat_codes
    from openemux.ui.cheat_codes import CheatCodesPage, CodeItem, GamePickerPage
    from openemux.ui.cheats_dialog import CheatsDialog

DS_STYLE = 'cheats = 3\ncheat0_desc = "Group"\ncheat1_desc = "Lives"\ncheat1_code = "AAAA"\n' \
    f'cheat2_desc = "Huge"\ncheat2_code = "{"X" * 1200}"\n'

FILES = {
    f"{SNES}/Chrono Trigger (USA).cht": SMW_RAW,
    f"{SNES}/Chrono Trigger (USA) (Game Genie).cht": SMW_GENIE,
    f"{SNES}/Chrono Trigger (Japan).cht": DS_STYLE,
    f"{SNES}/Super Metroid (Japan, USA).cht": SMW_RAW,
}


def inline(func):
    func()


class FakeListItem:
    """What a list factory touches of a ``Gtk.ListItem``."""

    def __init__(self, item=None):
        self.child = None
        self.item = item
        self.activatable = True

    def set_child(self, child):
        self.child = child

    def get_child(self):
        return self.child

    def get_item(self):
        return self.item

    def set_activatable(self, value):
        self.activatable = value


class _CodesCase(WindowCase):
    def setUp(self):
        super().setUp()
        self.rom = self.rom()  # Chrono Trigger.sfc
        self.store = self.win.config_manager.cheats
        self.zip = self.tmp / "db" / "cheats.zip"
        self.zip.parent.mkdir()
        self.toasts = []

    def database(self, files=FILES, present=True, urlopen=None):
        if present:
            build_zip(self.zip, files)
        return CheatDatabase(self.zip, urlopen=urlopen)

    def dialog(self, rom=None):
        dialog = CheatsDialog(self.win, rom or self.rom)
        self.addCleanup(dialog.force_close)
        mock.patch.object(dialog, "toast", self.toasts.append).start()
        self.addCleanup(mock.patch.stopall)
        return dialog

    def page(self, database=None, rom=None):
        dialog = self.dialog(rom)
        return dialog.open_codes(database=database or self.database(), run_async=inline, dispatch=inline)

    def bound_row(self, page, item):
        list_item = FakeListItem(item)
        page._setup_row(None, list_item)
        page._bind_row(None, list_item)
        self.assertFalse(list_item.activatable)
        return list_item.child

    def names(self):
        return [cheat["name"] for cheat in self.store.get(self.rom["path"])]


@needs_display
class OpeningTests(_CodesCase):
    def test_the_header_and_the_empty_page_open_the_codes(self):
        dialog = self.dialog()
        self.assertEqual(dialog.find_button.get_tooltip_text(), self.said("cheats.find"))
        self.assertEqual(dialog.empty_find_button.get_label(), self.said("cheats.find"))
        with mock.patch.object(dialog, "open_codes") as open_codes:
            dialog.find_button.emit("clicked")
            dialog.empty_find_button.emit("clicked")
        self.assertEqual(open_codes.call_count, 2)

    def test_the_page_is_pushed_over_the_list(self):
        page = self.page()
        self.assertIs(page.owner.nav.get_visible_page(), page)
        self.assertEqual(page.get_title(), self.said("cheats.codes.title"))

    def test_a_real_page_uses_the_apps_database(self):
        dialog = self.dialog()
        with mock.patch.object(CheatCodesPage, "load"):
            page = dialog.open_codes()
        self.assertEqual(page.database.path, self.win.config_manager.get_runtime_dir() / "cheats.zip")
        self.assertEqual(page.stack.get_visible_child_name(), "download")


@needs_display
class FindingTests(_CodesCase):
    def test_the_games_files_are_offered_raw_first(self):
        page = self.page()
        self.assertEqual(page.stack.get_visible_child_name(), "codes")
        self.assertEqual(page.game, "Chrono Trigger (USA)")
        labels = [page.file_model.get_string(i) for i in range(page.file_model.get_n_items())]
        self.assertEqual(labels, [self.said("cheats.codes.raw"), "Game Genie"])
        self.assertEqual(page.file_row.get_subtitle(), "Chrono Trigger (USA)")
        self.assertEqual([item.name for item in page.items], ["Infinite Lives", "Infinite Coins"])
        self.assertFalse(page.check_button.get_visible())
        self.assertIn("CC BY-SA 4.0", page.source_label.get_label())
        self.assertIn(cheat_codes.SOURCE_URL, page.source_label.get_label())

    def test_switching_files_reads_the_other(self):
        page = self.page()
        page.file_row.set_selected(1)
        self.assertEqual([item.name for item in page.items], ["Mario On Ice"])

    def test_an_unreadable_file_says_so(self):
        page = self.page()
        with mock.patch.object(page.database, "read", side_effect=CheatDatabaseError("broken")):
            page.file_row.set_selected(1)
        self.assertEqual(page.items, [])
        self.assertEqual(self.toasts, [self.said("cheats.codes.read_failed", error="broken")])

    def test_an_unreadable_first_file_says_so_too(self):
        database = self.database()
        with mock.patch.object(database, "read", side_effect=CheatDatabaseError("broken")):
            page = self.page(database)
        self.assertEqual(page.stack.get_visible_child_name(), "codes")
        self.assertEqual(len(self.toasts), 1)

    def test_a_selection_outside_the_files_does_nothing(self):
        page = self.page()
        page.files = []
        with mock.patch.object(page.database, "read") as read:
            page._on_file_selected()
        read.assert_not_called()

    def test_a_console_the_database_lacks(self):
        page = self.page(rom=self.rom_of("FC"))
        self.assertEqual(page.stack.get_visible_child_name(), "no_console")

    def test_a_game_without_a_file(self):
        page = self.page(database=self.database({f"{SNES}/Zelda (USA).cht": SMW_RAW}))
        self.assertEqual(page.stack.get_visible_child_name(), "none")

    def test_a_picked_game_wins_over_the_match(self):
        self.store.set_pick(self.rom["path"], "Super Metroid (Japan, USA)")
        page = self.page()
        self.assertEqual(page.game, "Super Metroid (Japan, USA)")

    def test_a_pick_the_database_lost_falls_back_to_the_match(self):
        self.store.set_pick(self.rom["path"], "Gone (USA)")
        self.assertEqual(self.page().game, "Chrono Trigger (USA)")

    def test_hardcore_shows_the_banner_here_too(self):
        with mock.patch.object(cheat_codes.retroachievements, "hardcore_in_effect", return_value=True):
            page = self.page()
        self.assertTrue(page.banner.get_revealed())
        self.assertEqual(page.banner.get_title(), self.said("cheats.hardcore"))

    def rom_of(self, console):
        return self.win.playlist_manager.load_playlist(console)[0]


@needs_display
class ListTests(_CodesCase):
    def japan_page(self):
        self.store.set_pick(self.rom["path"], "Chrono Trigger (Japan)")
        return self.page()

    def test_rows_show_headings_codes_and_long_ones(self):
        page = self.japan_page()
        heading, lives, huge = page.items
        row = self.bound_row(page, heading)
        self.assertTrue(row.name_label.has_css_class("heading"))
        self.assertFalse(row.button.get_visible())
        self.assertFalse(row.codes_label.get_visible())
        row = self.bound_row(page, lives)
        self.assertFalse(row.name_label.has_css_class("heading"))
        self.assertTrue(row.button.get_visible())
        self.assertTrue(row.button.get_sensitive())
        self.assertEqual(row.button.get_tooltip_text(), self.said("cheats.codes.add"))
        row = self.bound_row(page, huge)
        self.assertFalse(row.button.get_visible())
        self.assertTrue(row.note.get_visible())
        self.assertEqual(row.note.get_label(), self.said("cheats.codes.too_long"))

    def test_the_add_button_adds_a_switched_on_cheat(self):
        page = self.japan_page()
        row = self.bound_row(page, page.items[1])
        row.button.emit("clicked")
        self.assertEqual(self.store.get(self.rom["path"]), [make_cheat("Lives", "AAAA", True)])
        self.assertFalse(row.button.get_sensitive())
        self.assertEqual(row.button.get_tooltip_text(), self.said("cheats.codes.added"))
        # The list under the page shows it too.
        self.assertEqual(page.owner.stack.get_visible_child_name(), "list")
        # Added once only; headings and long codes never.
        self.assertFalse(page.add_code(page.items[1]))
        self.assertFalse(page.add_code(page.items[0]))
        self.assertFalse(page.add_code(page.items[2]))
        self.assertFalse(page.add_code(None))
        self.assertEqual(self.names(), ["Lives"])

    def test_a_full_list_says_so(self):
        full = [make_cheat(f"c{i}", str(i)) for i in range(cheats.MAX_CHEATS_PER_GAME)]
        self.store.set(self.rom["path"], full)
        page = self.japan_page()
        self.assertFalse(page.add_code(page.items[1]))
        self.assertEqual(self.toasts, [self.said("cheats.codes.full", limit=cheats.MAX_CHEATS_PER_GAME)])

    def test_search_filters_by_name_and_hides_headings(self):
        page = self.japan_page()
        self.assertEqual(page.filtered.get_n_items(), 3)
        page.search_entry.set_text("LIV")
        page.filter.changed(0)
        self.assertEqual([page.filtered.get_item(i).name for i in range(page.filtered.get_n_items())], ["Lives"])
        page.search_entry.set_text("group")
        page.filter.changed(0)
        self.assertEqual(page.filtered.get_n_items(), 0)

    def test_an_item_knows_its_codes(self):
        item = CodeItem({"name": "A", "codes": "1 + 2", "heading": False, "fits": True})
        self.assertEqual(item.key(), ("1", "2"))


@needs_display
class DownloadTests(_CodesCase):
    def downloading_page(self, urlopen):
        return self.page(database=self.database(present=False, urlopen=urlopen))

    def test_without_the_database_the_page_asks_first(self):
        calls = []
        page = self.downloading_page(lambda *a, **k: calls.append(a))
        self.assertEqual(page.stack.get_visible_child_name(), "download")
        self.assertEqual(calls, [])

    def test_download_then_the_codes(self):
        data = build_zip(self.tmp / "source.zip", FILES)
        response = FakeResponse(data, {"Content-Length": str(len(data))})
        page = self.downloading_page(lambda request, timeout: response)
        page.download_button.emit("clicked")
        self.assertTrue(self.zip.is_file())
        self.assertEqual(page.stack.get_visible_child_name(), "codes")
        self.assertEqual(page.progress.get_fraction(), 1.0)

    def test_a_failed_download_offers_a_retry(self):
        page = self.downloading_page(mock.Mock(side_effect=OSError("offline")))
        page.download_button.emit("clicked")
        self.assertEqual(page.stack.get_visible_child_name(), "failed")
        self.assertIn("offline", page.failed_page.get_description())
        with mock.patch.object(page, "start_download") as again:
            page.retry_button.emit("clicked")
        again.assert_called_once()

    def test_cancel_goes_back_to_the_question(self):
        page = self.downloading_page(None)
        page.cancel_download()  # nothing running: nothing to do

        def download(on_progress, cancel_event):
            page.cancel_button.emit("clicked")
            self.assertTrue(cancel_event.is_set())
            raise cheat_codes.cheat_database.DownloadCancelled("cancelled")

        with mock.patch.object(page.database, "download", side_effect=download):
            page.start_download()
        self.assertEqual(page.stack.get_visible_child_name(), "download")

    def test_a_failed_refresh_keeps_the_codes_kept(self):
        page = self.page()
        with mock.patch.object(page.database, "download", side_effect=CheatDatabaseError("offline")):
            page.start_download()
        self.assertEqual(page.stack.get_visible_child_name(), "codes")
        self.assertEqual(self.toasts, [self.said("cheats.codes.failed.description", error="offline")])

    def test_a_cancelled_refresh_keeps_the_codes_kept(self):
        page = self.page()
        with mock.patch.object(page.database, "download", side_effect=cheat_codes.cheat_database.DownloadCancelled("x")):
            page.start_download()
        self.assertEqual(page.stack.get_visible_child_name(), "codes")
        self.assertEqual(self.toasts, [])

    def test_progress_without_a_size_pulses(self):
        page = self.downloading_page(None)
        page._show_progress(3 * 1024 * 1024, None)
        self.assertEqual(page.progress.get_text(), "3 MB")
        page._show_progress(1024 * 1024, 4 * 1024 * 1024)
        self.assertEqual(page.progress.get_fraction(), 0.25)
        self.assertEqual(page.progress.get_text(), "1 / 4 MB")


@needs_display
class CheckForNewTests(_CodesCase):
    def stale_page(self):
        database = self.database()
        mock.patch.object(database, "stale", return_value=True).start()
        return self.page(database)

    def test_a_stale_copy_offers_the_check(self):
        page = self.stale_page()
        self.assertTrue(page.check_button.get_visible())

    def test_up_to_date(self):
        page = self.stale_page()
        with mock.patch.object(page.database, "newer_available", return_value=False):
            page.check_button.emit("clicked")
        self.assertFalse(page.check_button.get_visible())
        self.assertTrue(page.check_button.get_sensitive())
        self.assertEqual(self.toasts, [self.said("cheats.codes.up_to_date")])

    def test_newer_downloads_again(self):
        page = self.stale_page()
        with mock.patch.object(page.database, "newer_available", return_value=True), \
                mock.patch.object(page, "start_download") as download:
            page.check_for_new()
        download.assert_called_once()

    def test_offline_says_so(self):
        page = self.stale_page()
        with mock.patch.object(page.database, "newer_available", side_effect=CheatDatabaseError("offline")):
            page.check_for_new()
        self.assertEqual(self.toasts, [self.said("cheats.codes.check_failed", error="offline")])
        self.assertTrue(page.check_button.get_visible())


@needs_display
class PickingTests(_CodesCase):
    def test_search_all_games_picks_and_remembers(self):
        page = self.page(database=self.database({
            f"{SNES}/Super Metroid (Japan, USA).cht": SMW_RAW,
            f"{SNES}/Zelda (USA).cht": SMW_RAW,
        }))
        self.assertEqual(page.stack.get_visible_child_name(), "none")
        page.none_search_button.emit("clicked")
        picker = page.owner.nav.get_visible_page()
        self.assertIsInstance(picker, GamePickerPage)
        self.assertEqual(picker.search_entry.get_text(), self.rom["name"])
        self.assertEqual(picker.games.get_n_items(), 0)
        picker.search_entry.set_text("metroid")
        picker.refresh()
        self.assertEqual(picker.games.get_string(0), "Super Metroid (Japan, USA)")
        picker.activate(7)  # past the end: nothing
        picker.activate(0)
        self.assertEqual(self.store.pick(self.rom["path"]), "Super Metroid (Japan, USA)")
        self.assertIs(page.owner.nav.get_visible_page(), page)
        self.assertEqual(page.game, "Super Metroid (Japan, USA)")

    def test_the_codes_page_has_the_search_too(self):
        page = self.page()
        page.search_games_button.emit("clicked")
        self.assertIsInstance(page.owner.nav.get_visible_page(), GamePickerPage)

    def test_picker_rows_show_the_game(self):
        page = self.page()
        picker = page.open_games()
        list_item = FakeListItem(mock.Mock(get_string=lambda: "Chrono Trigger (USA)"))
        GamePickerPage._setup_row(None, list_item)
        GamePickerPage._bind_row(None, list_item)
        self.assertEqual(list_item.child.get_label(), "Chrono Trigger (USA)")
        picker.list_view.emit("activate", 0)  # the search starts from the title
        self.assertEqual(self.store.pick(self.rom["path"]), "Chrono Trigger (Japan)")


@needs_display
class ThreadHelperTests(unittest.TestCase):
    def test_the_worker_runs_off_the_main_thread(self):
        ran = threading.Event()
        cheat_codes._thread(ran.set)
        self.assertTrue(ran.wait(5))

    def test_answers_come_back_on_the_main_loop(self):
        ran = []
        cheat_codes._main_loop(lambda: ran.append(True))
        context = GLib.MainContext.default()
        for _ in range(100):
            if ran:
                break
            context.iteration(False)
        self.assertEqual(ran, [True])


if __name__ == "__main__":
    unittest.main()
