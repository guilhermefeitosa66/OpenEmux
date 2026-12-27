"""The restore's preview, Replace or Merge, in both layouts (issue 1479)."""

import unittest
import zipfile
from datetime import datetime
from pathlib import Path
from unittest import mock

from tests.bigpicture_harness import BigPictureCase
from tests.gtk_display import needs_display
from tests.test_library_backup_ui import FlowCase
from tests.window_harness import WindowCase

try:
    from openemux.core import library_backup as backup_core
    from openemux.core import library_preview as lp
    from openemux.core import library_restore
    from openemux.core.library_restore import MODE_MERGE, MODE_REPLACE
    from openemux.i18n.dates import full_date
    from openemux.ui import library_restore_dialog as dialog_module
    from openemux.ui.bigpicture.restore_games import RestoreGamesPage
except ImportError:  # pragma: no cover - only without the GTK stack
    pass


def listed(games):
    """``[(group, title or None for a group's title)]`` of a ``GameList``."""
    return [
        (item.group, item.game.title if item.game else None)
        for item in (games.store.get_item(index) for index in range(games.store.get_n_items()))
    ]


class PreviewCase(FlowCase):
    def prepared(self):
        """A backup of this library, after which one game was played, one
        added and one removed."""
        played = self.rom("SFC", 0)
        usb = self.tmp / "usb"
        usb.mkdir(exist_ok=True)
        index = self.win.playlist_manager.indexed_roms()
        written = backup_core.write_backup(backup_core.plan_backup(self.config.get_roms_path()), usb, self.config, index)
        archive = Path(written["path"])
        self.win.play_history.record_play_time(str(played["path"]), 600)
        added = Path(played["path"]).with_name("Added since.sfc")
        added.write_bytes(b"added since")
        self.win.playlist_manager.toggle_favorite({**played, "path": str(added), "name": "Added since"})
        self.win.playlist_manager.scan_and_rebuild_all_playlists()
        Path(self.rom("FC", 0)["path"]).unlink()
        return archive


@needs_display
class DesktopPreviewTests(PreviewCase, WindowCase):
    def setUp(self):
        super().setUp()
        self.set_up_flow()

    def open_preview(self):
        self.choose_backup(self.prepared())
        return self.previews.pop()

    def test_replace_is_chosen_and_lists_what_loses_its_data(self):
        preview = self.open_preview()
        self.assertEqual(preview.mode, MODE_REPLACE)
        self.assertTrue(preview.mode_rows[MODE_REPLACE].check.get_active())
        self.assertEqual(preview.confirm_button.get_label(), self.said("library_backup.mode.replace.confirm"))
        self.assertTrue(preview.confirm_button.has_css_class("destructive-action"))
        groups = [group for group, title in listed(preview.games) if title is None]
        self.assertEqual(groups, ["cleared", "here", "new"])
        self.assertIn(("cleared", "Added since"), listed(preview.games))
        self.assertIn(self.said("library_backup.mode.replace.body"), preview.counts_label.get_label())
        preview.close()

    def test_merge_lists_what_it_adds_and_stages_a_merge(self):
        preview = self.open_preview()
        preview.mode_rows[MODE_MERGE].check.set_active(True)
        self.assertEqual(preview.mode, MODE_MERGE)
        self.assertEqual(preview.confirm_button.get_label(), self.said("library_backup.mode.merge.confirm"))
        self.assertTrue(preview.confirm_button.has_css_class("suggested-action"))
        self.assertNotIn("destructive-action", preview.confirm_button.get_css_classes())
        self.assertNotIn("cleared", [group for group, _title in listed(preview.games)])
        self.assertNotIn(self.said("library_backup.count.cleared", count=1), preview.counts_label.get_label())
        # Toggling the other row off says nothing new.
        preview._on_mode_toggled(preview.mode_rows[MODE_REPLACE].check, MODE_REPLACE)
        self.assertEqual(preview.mode, MODE_MERGE)
        preview.confirm_button.emit("clicked")
        self.wait()
        self.assertTrue(self.flow.has_pending())
        pending = library_restore._read_json(library_restore._pending_file(self.config))
        self.assertEqual(pending["mode"], MODE_MERGE)

    def test_the_search_and_its_empty_state(self):
        preview = self.open_preview()
        self.assertFalse(preview.search.get_visible())
        self.assertTrue(preview._focus_search())
        preview.search.set_text("chrono")
        preview._on_search(preview.search)
        titles = [title for _group, title in listed(preview.games) if title]
        self.assertTrue(titles and all("Chrono" in title for title in titles))
        self.assertEqual(preview.games.games_shown, len(titles))
        self.assertEqual(preview.stack.get_visible_child_name(), "games")
        preview.search.set_text("no such game anywhere")
        preview._on_search(preview.search)
        self.assertEqual(preview.stack.get_visible_child_name(), "empty")
        preview.close()

    def test_a_long_list_gets_a_search_field(self):
        backup, plan = mock.Mock(created="2026-12-23T10:00:00Z"), library_restore.RestorePlan()
        games = [lp.PreviewGame(f"Game {number}", "SFC", f"/x/{number}.sfc", {}) for number in range(30)]
        preview = dialog_module.RestorePreviewDialog(
            self.win, backup, plan, lp.Preview(Path("/x.zip"), {"new": games}), mock.Mock()
        )
        self.assertTrue(preview.search.get_visible())


@needs_display
class WordsTests(WindowCase):
    def t(self, key, **kwargs):
        return self.said(key, **kwargs)

    def test_every_change_in_words(self):
        day = datetime(2026, 12, 1, 12).timestamp()
        self.assertEqual(
            [dialog_module.change_text(self.t, change) for change in [
                ("favorite",), ("collections", 2), ("play_time", 60, 7200), ("times_played", 1, 3),
                ("last_played", day), ("cover",),
            ]],
            [
                self.said("library_backup.change.favorite"),
                self.said("library_backup.change.collections", count=2),
                self.said(
                    "library_backup.change.play_time",
                    before=self.said("duration.minutes", minutes=1),
                    after=self.said("duration.hours", hours=2, minutes=0),
                ),
                self.said("library_backup.change.times_played", before=1, after=3),
                self.said("library_backup.change.last_played", date=full_date(self.t, datetime.fromtimestamp(day).date())),
                self.said("library_backup.change.cover"),
            ],
        )

    def test_the_line_of_each_group(self):
        game = lp.PreviewGame("A", "SFC", "/a", {}, changes=[("favorite",)])
        bare = lp.PreviewGame("B", "", "/b", {})
        line = dialog_module.game_line
        self.assertEqual(line(self.t, "here", game, MODE_MERGE), f"Super Nintendo · {self.said('library_backup.change.favorite')}")
        self.assertIn(self.said("library_backup.change.nothing"), line(self.t, "here", bare, MODE_MERGE))
        self.assertIn(self.said("library_backup.change.replaced"), line(self.t, "here", game, MODE_REPLACE))
        self.assertEqual(line(self.t, "waiting", bare, MODE_MERGE), self.said("library_backup.change.waits"))


@needs_display
class CoverTests(WindowCase):
    def test_covers_here_from_the_backup_and_none(self):
        archive = self.tmp / "backup.zip"
        with zipfile.ZipFile(archive, "w") as opened:
            opened.writestr("roms/SFC/covers/New.png", _png())
            opened.writestr("roms/SFC/covers/Broken.png", b"no picture")
        here = self.rom("SFC", 0)
        cover = self.home.console_dir("SFC") / "covers" / f"{here['name']}.png"
        cover.parent.mkdir(exist_ok=True)
        cover.write_bytes(_png())
        games = [
            lp.PreviewGame("Here", "SFC", here["path"], {"path": here["path"], "console": "SFC", "name": here["name"]}),
            lp.PreviewGame("New", "SFC", "/n", {}, cover_member="roms/SFC/covers/New.png"),
            lp.PreviewGame("Broken", "SFC", "/b", {}, cover_member="roms/SFC/covers/Broken.png"),
            lp.PreviewGame("Gone", "SFC", "/g", {}, cover_member="roms/SFC/covers/Gone.png"),
            lp.PreviewGame("None", "SFC", "/z", {}),
        ]
        game_list = dialog_module.GameList(self.win.t, lp.Preview(archive, {"new": games}), self.win.roms_path)
        window = self.win
        scroller = dialog_module.Gtk.ScrolledWindow(child=game_list.view, vexpand=True)
        holder = dialog_module.Adw.Dialog(child=scroller, content_width=400, content_height=600)
        holder.present(window)
        self.addCleanup(holder.force_close)
        self.assertTrue(self.pump_until(lambda: len([key for key, value in game_list.covers.items() if value]) == 2))
        self.pump()
        drawn = [
            box.parts[1].get_paintable()
            for box in _boxes(game_list.view) if box.parts[1].get_visible()
        ]
        self.assertEqual(sum(1 for paintable in drawn if paintable is not None), 2)


def _boxes(view):
    child = view.get_first_child()
    while child is not None:
        box = child.get_first_child()
        if hasattr(box, "parts"):
            yield box
        child = child.get_next_sibling()


def _png():
    from gi.repository import GdkPixbuf

    pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 4, 6)
    pixbuf.fill(0x3366CCFF)
    return pixbuf.save_to_bufferv("png", [], [])[1]


@needs_display
class BigPicturePreviewTests(PreviewCase, BigPictureCase):
    def setUp(self):
        super().setUp()
        self.set_up_flow()

    def choose_in_browser(self, archive):
        page = self.shell.open_settings("system")
        self.pump()
        page.sections["system"].rows["library_restore"].emit("clicked")
        browser = self.visible_page()
        browser.load(archive.parent)
        browser.rows[0].emit("clicked")
        self.wait()

    def test_merge_with_the_games_on_a_page_of_their_own(self):
        archive = self.prepared()
        self.choose_in_browser(archive)
        chooser = self.visible_page()
        self.assertEqual(chooser.current, MODE_REPLACE)
        chooser.rows[1].emit("clicked")
        self.pump()
        dialog = self.asked[-1]
        self.assertTrue(dialog.has_css_class("bp-dialog"))
        self.assertEqual(dialog.get_heading(), self.said("library_backup.mode.merge.heading"))
        self.assertIn(self.said("library_backup.mode.merge.body"), dialog.get_body())
        self.answer("show")
        games = self.visible_page()
        self.assertIsInstance(games, RestoreGamesPage)
        self.assertEqual(games.games.mode, MODE_MERGE)
        self.assertTrue(games.games.big)
        self.assertEqual([text for _glyph, text in games.hints(mock.MagicMock(), self.win.t)], [self.said("hints.back")])
        games.focus_default()
        self.shell.pop()
        self.pump()
        self.assertEqual(self.asked[-1].get_heading(), self.said("library_backup.mode.merge.heading"))
        self.answer()
        self.wait()
        pending = library_restore._read_json(library_restore._pending_file(self.config))
        self.assertEqual(pending["mode"], MODE_MERGE)

    def test_another_page_over_the_games_asks_nothing(self):
        archive = self.prepared()
        self.choose_in_browser(archive)
        self.visible_page().rows[0].emit("clicked")
        self.pump()
        self.assertTrue(self.asked[-1].get_body())
        self.answer("show")
        games = self.visible_page()
        asked = len(self.asked)
        games._on_popped(self.shell.nav, object())
        self.assertEqual(len(self.asked), asked)
        self.shell.pop()
        self.pump()
        self.answer("cancel")
        self.assertFalse(self.flow.has_pending())


if __name__ == "__main__":
    unittest.main()
