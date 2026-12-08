""""Steam artwork…": the picker for a game's Steam images (issue 1164).

SteamGridDB is a fake client and every worker runs inline. No real key.
"""

import unittest
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.test_steam_flow import PNG
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    from openemux.core import steamgriddb as sgdb
    from openemux.ui import steam_artwork_dialog as dialog_module
    from openemux.ui.steam_artwork_dialog import COVER, SteamArtworkDialog

FAKE_KEY = "test-key-not-real"


class _Client:
    def __init__(self):
        self.results = [sgdb.Result(1, "Chrono Trigger", 1995), sgdb.Result(2, "Chrono Trigger", 2008)]
        self.search_error = None
        self.images_error = None
        self.download_error = None
        self.empty = set()
        self.searches = []

    def search(self, term):
        self.searches.append(term)
        if self.search_error:
            raise self.search_error
        return self.results

    def images(self, slot, game_id):
        if self.images_error:
            raise self.images_error
        if slot in self.empty:
            return []
        return [sgdb.Image(10, f"https://cdn/{slot}10.png", width=600, height=900),
                sgdb.Image(11, f"https://cdn/{slot}11.png")]

    def fetch(self, url):
        if "11" in url:
            raise sgdb.Unavailable("gone")
        return PNG

    def download(self, url, target_stem):
        if self.download_error:
            raise self.download_error
        target = target_stem.with_name(target_stem.name + ".png")
        target.write_bytes(PNG)
        return target


@needs_display
class _DialogCase(WindowCase):
    def setUp(self):
        super().setUp()
        self.client = _Client()
        patches = [
            mock.patch.object(dialog_module.sgdb, "Client", lambda key: self.client),
            mock.patch.object(dialog_module, "_run_in_worker", lambda target: target()),
            mock.patch.object(dialog_module.GLib, "idle_add", lambda cb, *args: cb(*args)),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.flow = self.win.steam
        self.flow.keys.set(FAKE_KEY)
        self.rom_ = self.rom()

    def dialog(self):
        dialog = SteamArtworkDialog(self.win, self.flow, self.rom_)
        # Never presented here, so nothing to close.
        dialog.close = mock.Mock()
        return dialog

    def rows(self, dialog):
        out, row = [], dialog.results.get_row_at_index(0)
        while row is not None:
            out.append(row)
            row = dialog.results.get_row_at_index(len(out))
        return out


class PickerTests(_DialogCase):
    def test_without_a_key_it_points_at_settings(self):
        self.flow.keys.set("")
        dialog = self.dialog()
        self.assertFalse(dialog.save_button.get_visible())
        with mock.patch.object(self.win, "_open_preferences") as open_prefs:
            dialog._on_open_settings(None)
        open_prefs.assert_called_once_with(page="accounts")

    def test_the_title_and_year_match_is_chosen_and_its_images_shown(self):
        self.win.game_metadata.set_fields(self.rom_["path"], {"release_date": "1995-03-11"})
        dialog = self.dialog()
        self.assertEqual(self.client.searches, ["Chrono Trigger"])
        self.assertEqual([r.get_subtitle() for r in self.rows(dialog)], ["1995", "2008"])
        self.assertEqual(dialog.game.id, 1)
        self.assertEqual(set(dialog.picked), set(dialog_module.SLOT_ORDER))
        self.assertTrue(dialog.save_button.get_sensitive())

    def test_without_a_year_a_shared_name_waits_for_the_user(self):
        dialog = self.dialog()
        self.assertIsNone(dialog.game)
        self.assertEqual(dialog.status.get_text(), self.said("steam.art.pick_game"))
        dialog.results.select_row(self.rows(dialog)[1])
        self.assertEqual(dialog.game.id, 2)
        dialog._on_result_selected(dialog.results, None)
        self.assertEqual(dialog.game.id, 2)

    def test_escape_in_the_search_closes_the_picker(self):
        dialog = self.dialog()
        dialog.search.emit("stop-search")
        dialog.close.assert_called_once()

    def test_a_remembered_choice_comes_back(self):
        self.flow.store.set_art_choice(self.rom_["path"], {"game": 2, "images": {"hero": 11}})
        dialog = self.dialog()
        self.assertEqual(dialog.game.id, 2)
        self.assertEqual(dialog.picked["hero"].id, 11)

    def test_a_search_with_no_result_or_an_error_says_so(self):
        self.client.results = []
        dialog = self.dialog()
        self.assertEqual(dialog.status.get_text(), self.said("steam.art.no_results"))
        self.client.search_error = sgdb.AuthError("no")
        dialog.run_search("x")
        self.assertEqual(dialog.status.get_text(), self.said("steam.art.key_refused"))
        self.client.search_error = sgdb.Unavailable("no")
        dialog.search.set_text("y")
        dialog.search.emit("activate")
        self.assertEqual(dialog.status.get_text(), self.said("steam.art.unreachable"))

    def test_answers_for_an_older_request_are_dropped(self):
        dialog = self.dialog()
        old = dialog._generation - 1
        dialog._show_results(old, "x", [])
        dialog._show_slots(old, {})
        dialog._show_error(old, sgdb.AuthError("x"))
        self.assertEqual(len(self.rows(dialog)), 2)

    def test_picking_another_game_replaces_the_rows(self):
        dialog = self.dialog()
        dialog.pick_game(self.client.results[0])
        dialog.pick_game(self.client.results[1])
        count, child = 0, dialog.slots_box.get_first_child()
        while child is not None:
            count, child = count + 1, child.get_next_sibling()
        self.assertEqual(count, len(dialog_module.SLOT_ORDER))
        self.assertEqual(dialog.game.id, 2)

    def test_an_image_list_that_fails_says_so(self):
        dialog = self.dialog()
        self.client.images_error = sgdb.Unavailable("no")
        dialog.pick_game(self.client.results[0])
        self.assertEqual(dialog.status.get_text(), self.said("steam.art.unreachable"))
        self.assertFalse(dialog.save_button.get_sensitive())

    def test_a_slot_with_nothing_says_so_and_the_cover_is_offered(self):
        covers = self.home.console_dir("SFC") / "covers"
        covers.mkdir()
        (covers / f"{self.rom_['name']}.png").write_bytes(PNG)
        self.client.empty = {"logo"}
        dialog = self.dialog()
        dialog.pick_game(self.client.results[0])
        self.assertEqual(dialog.picked["portrait"], COVER)
        self.assertNotIn("logo", dialog.picked)

    def test_toggling_picks_and_saving_keeps_and_remembers(self):
        dialog = self.dialog()
        dialog.pick_game(self.client.results[0])
        strip = dialog.slots_box.get_first_child().get_last_child().get_child()
        if hasattr(strip, "get_child"):
            strip = strip.get_child()
        second = strip.get_first_child().get_next_sibling()
        second.set_active(True)
        self.assertEqual(dialog.picked["portrait"].id, 11)
        second.set_active(False)
        with mock.patch.object(self.flow, "artwork_saved") as saved:
            dialog._on_save(None)
        saved.assert_called_once_with(self.rom_)
        choice = self.flow.store.art_choice(self.rom_["path"])
        self.assertEqual(choice["game"], 1)
        _t, _y, directory, stem = self.flow.art_target(self.rom_)
        self.assertEqual(set(sgdb.cached_art(directory, stem)), set(dialog_module.SLOT_ORDER))

    def test_a_slot_the_new_game_has_nothing_for_drops_the_old_games_image(self):
        # The wrong game's icon must not stay behind and go to Steam.
        _t, _y, directory, stem = self.flow.art_target(self.rom_)
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{stem}_icon.png").write_bytes(PNG)
        self.client.empty = {"icon"}
        dialog = self.dialog()
        dialog.pick_game(self.client.results[1])
        with mock.patch.object(self.flow, "artwork_saved"):
            dialog._on_save(None)
        kept = sgdb.cached_art(directory, stem)
        self.assertNotIn("icon", kept)
        self.assertIn("logo", kept)

    def test_choosing_the_cover_clears_a_kept_portrait(self):
        dialog = self.dialog()
        dialog.pick_game(self.client.results[0])
        dialog.picked["portrait"] = COVER
        _t, _y, directory, stem = self.flow.art_target(self.rom_)
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{stem}_portrait.png").write_bytes(PNG)
        with mock.patch.object(self.flow, "artwork_saved"):
            dialog._on_save(None)
        self.assertNotIn("portrait", sgdb.cached_art(directory, stem))
        self.assertNotIn("portrait", self.flow.store.art_choice(self.rom_["path"])["images"])

    def test_a_save_that_fails_says_why(self):
        dialog = self.dialog()
        dialog.pick_game(self.client.results[0])
        self.client.download_error = sgdb.Unavailable("no")
        dialog._on_save(None)
        self.assertEqual(dialog.status.get_text(), self.said("steam.art.unreachable"))
        self.assertTrue(dialog.save_button.get_sensitive())
        self.client.download_error = OSError("disk")
        dialog._on_save(None)
        self.assertEqual(dialog.status.get_text(), self.said("steam.art.save_failed"))

    def test_bytes_that_are_not_an_image_show_nothing(self):
        self.assertIsNone(dialog_module._texture(None))
        self.assertIsNone(dialog_module._texture(b"nope"))
        self.assertIsNotNone(dialog_module._texture(PNG))




@needs_display
class WorkerSeamTests(unittest.TestCase):
    def test_the_real_worker_runs_on_a_thread(self):
        with mock.patch.object(dialog_module.threading, "Thread") as thread:
            dialog_module._run_in_worker(lambda: None)
        thread.return_value.start.assert_called_once()


if __name__ == "__main__":
    unittest.main()
