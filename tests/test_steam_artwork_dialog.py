""""Steam artwork…": the picker for a game's Steam images (issue 1164).

SteamGridDB is a fake client and every worker runs inline. No real key.
"""

import threading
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
        #: Slots whose first page has nothing, with more after it.
        self.empty_first = set()
        self.searches = []
        #: Pages each slot has; ``failing`` slots raise on their list.
        self.pages = 1
        self.failing = {}
        self.thumbs = []

    def search(self, term):
        self.searches.append(term)
        if self.search_error:
            raise self.search_error
        return self.results

    def image_page(self, slot, game_id, page=0):
        if self.images_error:
            raise self.images_error
        if slot in self.failing:
            raise self.failing[slot]
        if slot in self.empty:
            return [], False
        if slot in self.empty_first and page == 0:
            return [], True
        base = 10 + 2 * page
        return ([sgdb.Image(base, f"https://cdn/{slot}{base}.png", width=600, height=900),
                 sgdb.Image(base + 1, f"https://cdn/{slot}{base + 1}.png")],
                page + 1 < self.pages)

    def thumbnail(self, image):
        self.thumbs.append(image.thumb)
        if image.id % 2:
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
            # Inline too: on the real pool, the inline idle_add below would
            # touch GTK from a thread and corrupt the heap now and then.
            mock.patch.object(dialog_module, "_run_in_pool", lambda target: target()),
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

    def strip_items(self, dialog, slot):
        out, child = [], dialog.strips[slot].strip.get_first_child()
        while child is not None:
            out.append(child)
            child = child.get_next_sibling()
        return out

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

    def test_a_long_list_of_games_scrolls_on_its_own(self):
        # Many games of one name must not push the image rows out of view.
        self.client.results = [sgdb.Result(n, f"Chrono Trigger {n}") for n in range(20)]
        self.client.results.append(sgdb.Result(99, "Chrono Trigger"))
        dialog = self.dialog()
        scroller = dialog.results_scroller
        self.assertIs(dialog.results.get_parent().get_parent(), scroller)
        self.assertEqual(scroller.get_max_content_height(), dialog_module.RESULTS_MAX_HEIGHT)
        self.assertTrue(scroller.get_propagate_natural_height())
        self.assertEqual(dialog.game.id, 99)
        # Not laid out yet: it waits; laid out, the chosen row is scrolled into view.
        row = self.rows(dialog)[-1]
        self.assertIs(dialog._reveal, row)
        adjustment = scroller.get_vadjustment()
        adjustment.configure(0, 0, 0, 1, 10, 0)
        adjustment.configure(0, 0, 200, 1, 10, 200)
        self.assertIs(dialog._reveal, row)
        later = []
        with mock.patch.object(dialog_module.GLib, "idle_add", lambda cb, *args: later.append((cb, args))):
            adjustment.configure(0, 0, 21 * 56, 1, 10, 200)
            self.assertIsNone(dialog._reveal)
            adjustment.configure(0, 0, 21 * 56, 1, 20, 200)  # nothing left to reveal
        self.assertEqual(len(later), 1)
        callback, args = later[0]
        callback(*args)
        self.assertEqual(adjustment.get_value(), 21 * 56 - 200)
        # No results: nothing to place.
        dialog._reveal, dialog._results = row, []
        dialog._on_results_laid_out(adjustment)
        self.assertIs(dialog._reveal, row)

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

    def test_an_image_list_that_fails_says_so_with_a_retry(self):
        # Only that slot: the others are shown and can be picked (issue 1294).
        dialog = self.dialog()
        self.client.failing = {"logo": sgdb.Unavailable("no"), "icon": sgdb.AuthError("no")}
        dialog.pick_game(self.client.results[0])
        logo = dialog.strips["logo"]
        self.assertEqual(logo.tail.get_first_child().get_next_sibling().get_text(),
                         self.said("steam.art.unreachable"))
        self.assertEqual(dialog.strips["icon"].tail.get_first_child().get_next_sibling().get_text(),
                         self.said("steam.art.key_refused"))
        self.assertIn("hero", dialog.picked)
        self.assertNotIn("logo", dialog.picked)
        self.assertFalse(dialog.save_button.get_sensitive())
        self.client.failing = {}
        logo.tail.retry_button.emit("clicked")
        dialog.strips["icon"].retry()
        self.assertIsNone(logo.tail)
        self.assertEqual(dialog.picked["logo"].id, 10)
        self.assertTrue(dialog.save_button.get_sensitive())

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

    def test_closing_while_it_saves_still_saves(self):
        dialog = self.dialog()
        dialog.pick_game(self.client.results[0])
        dialog.emit("closed")
        with mock.patch.object(self.flow, "artwork_saved") as saved:
            dialog._on_save(None)
        dialog.close.assert_not_called()
        saved.assert_called_once_with(self.rom_)
        self.assertEqual(self.flow.store.art_choice(self.rom_["path"])["game"], 1)

    def test_a_save_that_fails_says_why(self):
        dialog = self.dialog()
        dialog.pick_game(self.client.results[0])
        self.client.download_error = sgdb.Unavailable("no")
        with mock.patch.object(self.flow, "artwork_changed") as changed:
            dialog._on_save(None)
        self.assertEqual(dialog.status.get_text(), self.said("steam.art.unreachable"))
        self.assertTrue(dialog.save_button.get_sensitive())
        # It may have removed images before failing: Game details looks again (issue 1298).
        changed.assert_called_once_with(self.rom_)
        self.client.download_error = OSError("disk")
        dialog._on_save(None)
        self.assertEqual(dialog.status.get_text(), self.said("steam.art.save_failed"))

    def test_a_strip_shows_its_placeholders_before_the_thumbnails(self):
        queued = []
        with mock.patch.object(dialog_module, "_run_in_pool", queued.append):
            dialog = self.dialog()
            dialog.pick_game(self.client.results[0])
        first, second = dialog.strips["hero"].buttons
        self.assertEqual(first.get_child().get_visible_child_name(), "placeholder")
        # Save needs only the lists, not the previews.
        self.assertTrue(dialog.save_button.get_sensitive())
        self.assertTrue(dialog.hint.get_visible())
        self.assertEqual(self.client.thumbs, [])
        for job in queued:
            job()
        self.assertEqual(first.get_child().get_visible_child_name(), "image")
        self.assertEqual(first.get_tooltip_text(), "600×900")
        self.assertEqual(second.get_child().get_visible_child_name(), "missing")
        self.assertEqual(second.get_tooltip_text(), self.said("steam.art.no_preview"))
        # A failed preview is still a choice.
        second.set_active(True)
        self.assertEqual(dialog.picked["hero"].id, 11)

    def test_every_image_has_an_accessible_name(self):
        # Even one with no size, which has no tooltip.
        labels = []
        real = dialog_module.Gtk.ToggleButton.update_property

        def spy(button, props, values):
            if props == [dialog_module.Gtk.AccessibleProperty.LABEL]:
                labels.extend(values)
            return real(button, props, values)

        with mock.patch.object(dialog_module.Gtk.ToggleButton, "update_property", spy):
            dialog = self.dialog()
            dialog.pick_game(self.client.results[0])
        hero = self.said("steam.art.slot.hero")
        self.assertIn(f"{hero}, 600×900", labels)
        self.assertIn(hero, labels)

    def test_a_failed_preview_with_a_size_names_it(self):
        dialog = self.dialog()
        dialog.pick_game(self.client.results[0])
        strip = dialog.strips["wide"]
        button = strip.buttons[0]
        strip._show_thumb(button, b"not an image")
        self.assertEqual(button.get_child().get_visible_child_name(), "missing")
        self.assertEqual(button.get_tooltip_text(), self.said("steam.art.no_preview_size", size="600×900"))

    def test_the_old_games_thumbnails_never_reach_the_new_strips(self):
        queued = []
        with mock.patch.object(dialog_module, "_run_in_pool", queued.append):
            dialog = self.dialog()
            dialog.pick_game(self.client.results[0])
            old = dialog.strips["hero"]
            dialog.pick_game(self.client.results[1])
        old_jobs, queued[:] = queued[:len(queued) // 2], []
        for job in old_jobs:
            job()
        # Queued for the old game: skipped, nothing downloaded.
        self.assertEqual(self.client.thumbs, [])
        # An answer in flight for it is dropped.
        old._show_thumb(old.buttons[0], PNG)
        old._arrived([], False)
        old._failed(sgdb.Unavailable("x"))
        self.assertEqual(old.buttons[0].get_child().get_visible_child_name(), "placeholder")
        self.assertIsNot(dialog.strips["hero"], old)
        self.assertEqual(len(dialog.strips["hero"].buttons), 2)

    def test_closing_the_picker_skips_what_is_still_queued(self):
        queued = []
        with mock.patch.object(dialog_module, "_run_in_pool", queued.append):
            dialog = self.dialog()
            dialog.pick_game(self.client.results[0])
        dialog.emit("closed")
        for job in queued:
            job()
        self.assertEqual(self.client.thumbs, [])

    def test_a_spinner_ends_the_strip_while_its_page_loads(self):
        pending = []
        dialog = self.dialog()
        with mock.patch.object(dialog_module, "_run_in_worker", pending.append):
            dialog.pick_game(self.client.results[0])
        strip = dialog.strips["logo"]
        self.assertIsInstance(strip.tail, dialog_module.Gtk.Spinner)
        self.assertEqual(self.strip_items(dialog, "logo"), [strip.tail])
        self.assertFalse(dialog.save_button.get_sensitive())
        strip.load_next()  # already loading: nothing more asked
        self.assertEqual(len(pending), len(dialog_module.SLOT_ORDER))
        for job in pending:
            job()
        self.assertIsNone(strip.tail)
        self.assertTrue(dialog.save_button.get_sensitive())

    def test_scrolling_to_the_end_loads_the_next_page_and_keeps_the_choice(self):
        self.client.pages = 2
        dialog = self.dialog()
        dialog.pick_game(self.client.results[0])
        strip = dialog.strips["hero"]
        strip.buttons[1].set_active(True)
        adjustment = strip.scroller.get_hadjustment()
        # Not laid out yet, then far from the end: nothing asked.
        adjustment.configure(0, 0, 0, 1, 10, 0)
        adjustment.configure(0, 0, 2000, 1, 10, 500)
        self.assertEqual(len(strip.buttons), 2)
        adjustment.set_value(1500 - dialog_module.LOAD_MORE_MARGIN)
        self.assertEqual([b.choice.id for b in strip.buttons], [10, 11, 12, 13])
        self.assertEqual(dialog.picked["hero"].id, 11)
        self.assertTrue(strip.buttons[1].get_active())
        # The last page is in: the end asks for nothing more.
        self.assertFalse(strip.more)
        strip.load_next()
        self.assertEqual(len(strip.buttons), 4)

    def test_a_failed_row_keeps_its_retry_until_it_is_pressed(self):
        # Scrolling, or a relayout, must not start the list again by itself.
        self.client.failing = {"logo": sgdb.Unavailable("no")}
        dialog = self.dialog()
        dialog.pick_game(self.client.results[0])
        strip = dialog.strips["logo"]
        error = strip.tail
        strip.scroller.get_hadjustment().configure(0, 0, 100, 1, 10, 100)
        strip.load_next()
        self.assertIs(strip.tail, error)
        self.assertTrue(strip.failed)
        self.client.failing = {}
        strip.retry()
        self.assertFalse(strip.failed)
        self.assertEqual(dialog.picked["logo"].id, 10)

    def test_a_remembered_image_on_a_later_page_is_kept(self):
        # Saved from page 3: reopening must not swap it for the first image.
        self.client.pages = 3
        self.flow.store.set_art_choice(self.rom_["path"], {"game": 1, "images": {"hero": 14, "logo": 99}})
        dialog = self.dialog()
        self.assertEqual(dialog.game.id, 1)
        self.assertEqual(dialog.picked["hero"].id, 14)
        self.assertTrue(dialog.strips["hero"].buttons[4].get_active())
        # Gone from SteamGridDB: every page looked at, then the first image.
        self.assertEqual(dialog.picked["logo"].id, 10)
        self.assertEqual(len(dialog.strips["logo"].buttons), 6)
        # Nothing remembered: the first page is enough.
        self.assertEqual(len(dialog.strips["icon"].buttons), 2)
        self.assertTrue(dialog.save_button.get_sensitive())

    def test_an_empty_first_page_with_more_goes_on_to_the_next(self):
        self.client.pages = 2
        self.client.empty_first = {"wide"}
        dialog = self.dialog()
        dialog.pick_game(self.client.results[0])
        strip = dialog.strips["wide"]
        self.assertEqual([b.choice.id for b in strip.buttons], [12, 13])
        self.assertEqual(dialog.picked["wide"].id, 12)
        self.assertNotIn(self.said("steam.art.slot_empty"),
                         [w.get_text() for w in self.strip_items(dialog, "wide")
                          if isinstance(w, dialog_module.Gtk.Label)])

    def test_save_stays_off_while_it_saves(self):
        dialog = self.dialog()
        dialog.pick_game(self.client.results[0])
        pending = []
        with mock.patch.object(dialog_module, "_run_in_worker", pending.append):
            dialog._on_save(None)
        # A page arriving meanwhile does not turn it back on.
        dialog._update_save()
        self.assertFalse(dialog.save_button.get_sensitive())
        with mock.patch.object(self.flow, "artwork_saved"):
            pending.pop()()
        self.assertFalse(dialog._saving)

    def test_a_new_search_drops_the_rows_of_the_last_game(self):
        dialog = self.dialog()
        dialog.pick_game(self.client.results[0])
        with mock.patch.object(dialog_module, "_run_in_worker", lambda target: None):
            dialog.run_search("something else")
        self.assertEqual(dialog.strips, {})
        self.assertEqual(dialog.picked, {})
        self.assertIsNone(dialog.slots_box.get_first_child())
        self.assertFalse(dialog.hint.get_visible())
        self.assertFalse(dialog.save_button.get_sensitive())

    def test_new_results_forget_the_row_the_last_ones_were_to_reveal(self):
        dialog = self.dialog()
        dialog._reveal = object()
        dialog._show_results(dialog._generation, "zzz", [])
        self.assertIsNone(dialog._reveal)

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

    def test_the_thumbnail_pool_runs_jobs_on_a_few_threads(self):
        pool = dialog_module._Pool(2)
        done = [threading.Event() for _ in range(3)]
        for event in done:
            pool.submit(event.set)
        for event in done:
            self.assertTrue(event.wait(5))
        self.assertEqual(pool._started, 2)

    def test_a_job_that_breaks_does_not_stop_the_pool(self):
        pool = dialog_module._Pool(1)
        done = threading.Event()

        def broken():
            raise RuntimeError("boom")

        with self.assertLogs(dialog_module.logger, "ERROR"):
            pool.submit(broken)
            pool.submit(done.set)
            self.assertTrue(done.wait(5))
        self.assertEqual(pool._started, 1)

    def test_the_picker_queues_thumbnails_on_the_shared_pool(self):
        with mock.patch.object(dialog_module._THUMBS, "submit") as submit:
            dialog_module._run_in_pool(print)
        submit.assert_called_once_with(print)


if __name__ == "__main__":
    unittest.main()
