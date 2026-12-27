"""The window with numbers in the play data that make no sense (issue 1490).

JSON holds infinity (``1e999``), NaN and whole numbers of any length. A
damaged backup or a hand-edited file can bring them in, and each one used to
stop the window from opening or a page from drawing.
"""

import json
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    from gi.repository import Adw

    from openemux.core import library_restore
    from openemux.core.game_metadata import MetadataStore
    from openemux.core.library_view import SORT_MOST_PLAYED, SORT_RECENTLY_PLAYED
    from openemux.ui import window as window_module
    from openemux.ui.game_details import GameDetailsDialog
    from openemux.ui.scopes import ALL_CONSOLES_ID, RECENT_ID, STATISTICS_ID, collection_scope
    from tests.bigpicture_harness import BigPictureCase
    from tests.library_backup_case import Computer
    from tests.test_library_restore import rewrite
else:  # pragma: no cover - every case below is skipped without a display
    BigPictureCase = WindowCase

#: As a JSON file spells them.
BAD_NUMBERS = ("1e999", "NaN", "1e300", "9" * 400)
FIELDS = ("last_played", "play_count", "play_seconds")


def idle(_target, *_args):
    """A runner that never runs: no lookup, no render."""


def descendants(widget, kind):
    child = widget.get_first_child()
    while child is not None:
        if isinstance(child, kind):
            yield child
        yield from descendants(child, kind)
        child = child.get_next_sibling()


class _DamagedCase:
    """Alpha has the damaged data, Beta was played for 2 h yesterday."""

    library = {"SFC": ["Alpha.sfc", "Beta.sfc"]}

    def setUp(self):
        super().setUp()
        #: GTK drops an exception raised while it draws; it is only printed.
        self.failures = []
        hook = mock.patch.object(sys, "excepthook", lambda _kind, error, _trace: self.failures.append(error))
        hook.start()
        self.addCleanup(hook.stop)
        self.alpha, self.beta = (str(self.home.console_dir("SFC") / name) for name in self.library["SFC"])
        now = time.time()
        self.good = {"last_played": now - 86400, "play_count": 4, "play_seconds": 7200.0}
        self.played = {"last_played": now - 7200, "play_count": 3, "play_seconds": 3600.0}

    def damaged(self, field, bad):
        """A play history whose Alpha has ``bad`` as its ``field``."""
        text = json.dumps({self.alpha: {**self.played, field: "BAD"}, self.beta: self.good})
        return text.replace('"BAD"', bad)

    def reopen(self):
        """Close the window and start the app again on the files as they are."""
        self._close_window()
        self.pump()
        self.win = window_module.OpenEmuxWindow(self.app)
        self.win.unmaximize()

    def order(self, scope):
        return [Path(entry.rom["path"]).stem for entry in self.win.pages.grid_for(scope).entries()]

    def assert_beta_kept_its_data(self):
        self.assertEqual(self.win.play_history.entry(self.beta), self.good)

    def assert_reads_as_none(self, field):
        self.assertEqual(self.win.play_history.entry(self.alpha), {**self.played, field: 0})


@needs_display
class DamagedHistoryTests(_DamagedCase, WindowCase):
    def facts(self, tab):
        """Every line of Alpha's details that has a value."""
        dialog = GameDetailsDialog(self.win, self.rom(), tab=tab, lookup_runner=idle, render_runner=idle)
        try:
            dialog.present(self.win)
            self.pump()
            return dialog.played_label.get_label(), {
                row.get_title(): row.get_subtitle() for row in descendants(dialog, Adw.ActionRow)
            }
        finally:
            dialog.force_close()
            self.pump()

    def assert_every_page_works(self, field):
        self.assert_reads_as_none(field)
        self.assert_beta_kept_its_data()
        ago = self.said("play.ago.hours", hours=2)
        played = self.said("play.time.hours", hours=1, minutes=0)
        caption = {
            "last_played": None,
            "play_count": self.said("play.caption", ago=ago, played=played),
            "play_seconds": ago,
        }[field]

        grid = self.show_with_cards("SFC")
        self.assertEqual(grid.count(), 2)
        self.assertEqual(self.win.play_caption(self.rom()), caption)

        self.win._apply_sort_order(SORT_RECENTLY_PLAYED)
        self.assertEqual(self.order("SFC"), ["Beta", "Alpha"] if field == "last_played" else ["Alpha", "Beta"])
        self.win._apply_sort_order(SORT_MOST_PLAYED)
        self.assertEqual(self.order("SFC"), ["Beta", "Alpha"])

        self.win.sidebar.select(RECENT_ID)
        self.pump()
        self.assertEqual(self.order(RECENT_ID), ["Beta"] if field == "last_played" else ["Alpha", "Beta"])

        label, _rows = self.facts("summary")
        self.assertEqual(label, caption or self.said("details.never_played"))
        _label, rows = self.facts("file")
        shown = rows[self.said("metadata.fact.last_played")]
        self.assertEqual(shown == self.said("metadata.fact.never"), field == "last_played")
        self.assertEqual(self.failures, [])

    def test_the_window_opens_and_every_page_works(self):
        for field in FIELDS:
            for bad in BAD_NUMBERS:
                with self.subTest(field=field, bad=bad[:20]):
                    self.config.get_play_history_file().write_text(self.damaged(field, bad), encoding="utf-8")
                    self.reopen()
                    self.assert_every_page_works(field)

    def test_a_history_with_nothing_left_has_no_recently_played_page(self):
        self.config.get_play_history_file().write_text(
            json.dumps({self.alpha: {"play_count": float("inf"), "last_played": float("nan")}}), encoding="utf-8"
        )
        self.reopen()
        self.assertIsNone(self.win.sidebar.find_row(RECENT_ID))

    def test_a_session_of_impossible_length_is_not_in_the_statistics(self):
        started = int(time.time()) - 60
        for bad in BAD_NUMBERS:
            with self.subTest(bad[:20]):
                self.config.get_play_sessions_file().write_text(
                    '{%s: {"console": "SFC", "sessions": [[%d, 60], [%d, %s]]}}'
                    % (json.dumps(self.alpha), started, started, bad),
                    encoding="utf-8",
                )
                self.reopen()
                self.win.present()
                self.win.sidebar.select(STATISTICS_ID)
                self.pump()
                self.assertEqual(self.win.statistics.total.get_label(), self.said("duration.minutes", minutes=1))
                self.assertEqual(self.failures, [])

    def test_a_smart_playlist_reads_an_impossible_number_of_players_as_none(self):
        MetadataStore(self.config.get_game_metadata_file()).set_fields(self.alpha, {"players": "9" * 400})
        MetadataStore(self.config.get_game_metadata_file()).set_fields(self.beta, {"players": "1-2"})
        slug = self.win.collection_manager.create_smart(
            "Two players", {"match": "all", "rules": [{"field": "players", "op": "at_least", "value": 2}]}
        )
        self.reopen()
        self.win.present()
        self.win.sidebar.select(ALL_CONSOLES_ID)
        self.win.sidebar.select(collection_scope(slug))
        self.pump()
        self.assertEqual(self.order(collection_scope(slug)), ["Beta"])
        self.assertEqual(self.failures, [])


@needs_display
class DamagedBackupTests(_DamagedCase, WindowCase):
    """The same, brought in by a restore."""

    def restore(self, field, bad, mode):
        """Restore a backup of Alpha and Beta whose Alpha is damaged, and restart."""
        folder = self.tmp / f"{field}-{BAD_NUMBERS.index(bad)}-{mode}"
        old = Computer(folder)
        # The same files as here, so the backup's data belongs to these games.
        games = [old.add(f"SFC/{Path(path).name}", Path(path).read_bytes()) for path in (self.alpha, self.beta)]
        old.set_stores(play_history=dict(zip(games, (self.played, self.good))))

        def damage(document):
            for entry in document["stores"]["play_history"].values():
                if entry["play_count"] == self.played["play_count"]:
                    entry[field] = json.loads(bad)

        archive = rewrite(old.back_up(), folder / "damaged.zip", damage)
        backup = library_restore.open_backup(archive)
        plan = library_restore.plan_restore(backup, self.config, self.win.playlist_manager.indexed_roms())
        library_restore.stage_restore(backup, plan, self.config, mode=mode)
        self.assertIsNone(library_restore.apply_pending(self.config)["error"])
        self.reopen()
        self.show_with_cards("SFC")
        self.win.sidebar.select(RECENT_ID)
        self.pump()

    def test_replace_and_merge_into_a_library_without_play_time(self):
        for mode in library_restore.MODES:
            for field in FIELDS:
                for bad in BAD_NUMBERS:
                    with self.subTest(mode=mode, field=field, bad=bad[:20]):
                        self.config.get_play_history_file().unlink(missing_ok=True)
                        self.restore(field, bad, mode)
                        self.assert_reads_as_none(field)
                        self.assert_beta_kept_its_data()
                        self.assertEqual(self.failures, [])

    def test_a_merge_keeps_the_good_number_that_is_here(self):
        mine = {"last_played": 1000.0, "play_count": 1, "play_seconds": 60.0}
        for field in FIELDS:
            for bad in BAD_NUMBERS:
                with self.subTest(field=field, bad=bad[:20]):
                    self.config.get_play_history_file().write_text(json.dumps({self.alpha: mine}), encoding="utf-8")
                    self.restore(field, bad, library_restore.MODE_MERGE)
                    self.assertEqual(
                        self.win.play_history.entry(self.alpha), {**self.played, field: mine[field]}
                    )
                    self.assertEqual(self.failures, [])


@needs_display
class DamagedBigPictureTests(_DamagedCase, BigPictureCase):
    enter_mode = False

    def test_recent_and_the_games_page_work(self):
        for field in FIELDS:
            for bad in BAD_NUMBERS:
                with self.subTest(field=field, bad=bad[:20]):
                    self.config.get_play_history_file().write_text(self.damaged(field, bad), encoding="utf-8")
                    self.reopen()
                    with mock.patch.object(self.win, "fullscreen"), mock.patch.object(self.win, "unfullscreen"):
                        shell = self.enter()
                        self.assertEqual(len(shell.open_recent().rows), 1 if field == "last_played" else 2)
                        shell.open_library("SFC")
                        self.pump()
                        self.leave()
                    self.assertEqual(self.failures, [])


if __name__ == "__main__":
    unittest.main()
