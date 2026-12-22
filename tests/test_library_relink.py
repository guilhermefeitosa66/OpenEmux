"""A game moved in the file manager keeps its data after a scan (issue 1209)."""

import unittest
from pathlib import Path
from unittest import mock

from tests.gtk_display import needs_display
from tests.window_harness import WindowCase

try:
    from openemux.core.game_relink import Move, RelinkPlan
    from openemux.ui import window as window_module
except ImportError:  # pragma: no cover - only without the GTK stack
    pass


class _Thread:
    """Runs the scan worker in place, so the scan is over when it returns."""

    def __init__(self, target=None, daemon=None):
        self.target = target

    def start(self):
        self.target()


@needs_display
class AGameMovedOnDiskTests(WindowCase):
    def setUp(self):
        super().setUp()
        # Three different files: the throwaway library writes the same bytes
        # into each, and identical files are never told apart.
        for console in ("SFC", "FC"):
            for index, rom in enumerate(self.win.playlist_manager.load_playlist(console)):
                Path(rom["path"]).write_bytes(f"{console} game {index}".encode())
        patch = mock.patch.object(window_module, "Thread", _Thread)
        patch.start()
        self.addCleanup(patch.stop)

    def scan(self, single=None):
        if single:
            self.win._rescan_single_console(single)
        else:
            self.win._rescan_all_consoles()
        self.assertTrue(self.pump_until(lambda: not self.win._scan_running))
        self.pump()

    def test_a_renamed_game_keeps_its_play_time_favorite_and_save(self):
        rom = self.rom("SFC", 0)
        old = Path(rom["path"])
        self.win.play_history.record_play_time(old, 3600)
        self.win.play_sessions.record(old, "SFC", 1798000000, 3600)
        self.win.playlist_manager.toggle_favorite(rom)
        self.scan()  # the fingerprint is taken
        self.assertIsNotNone(self.win.relink.store.get(old))

        sorted_dir = old.parent / "RPG"
        sorted_dir.mkdir()
        new = sorted_dir / "Chrono Trigger (USA).sfc"
        old.rename(new)
        (sorted_dir / "Chrono Trigger.srm").write_bytes(b"save")
        self.scan()

        self.assertEqual(self.win.play_history.play_seconds(new), 3600)
        self.assertEqual(self.win.play_history.play_seconds(old), 0)
        self.assertEqual(self.win.play_sessions.sessions(new), [(1798000000, 3600)])
        self.assertEqual(self.win.play_sessions.sessions(old), [])
        self.assertTrue(self.win.playlist_manager.is_favorite(str(new)))
        self.assertIn(self.said("toast.relinked.one", count=1), self.toasts)
        self.assertEqual((sorted_dir / "Chrono Trigger (USA).srm").read_bytes(), b"save")
        self.assertIsNotNone(self.win.relink.store.get(new))
        self.assertIsNone(self.win.relink.store.get(old))

    def test_a_batch_of_moves_saves_the_store_once(self):
        # The store holds every game's checksums too (issue 1272): one save
        # for the batch, not one per moved game.
        roms = [self.rom("SFC", 0), self.rom("SFC", 1)]
        for rom in roms:  # only games with the user's data are followed
            self.win.play_history.record_play_time(Path(rom["path"]), 60)
        self.scan()
        moved = Path(roms[0]["path"]).parent / "Moved"
        moved.mkdir()
        for rom in roms:
            Path(rom["path"]).rename(moved / Path(rom["path"]).name)
        store = self.win.relink.store
        with mock.patch.object(store, "save", wraps=store.save) as save, \
                mock.patch.object(store, "move", wraps=store.move) as move:
            self.scan()
        self.assertEqual(move.call_count, 2)
        self.assertTrue(all(call.kwargs.get("save") is False for call in move.call_args_list))
        save.assert_called_once_with()
        for rom in roms:
            self.assertIsNotNone(store.get(moved / Path(rom["path"]).name))

    def test_a_single_console_rescan_finds_it_too_and_counts_several(self):
        moved = []
        for index in (0, 1):
            rom = self.rom("SFC", index)
            self.win.play_history.record_launch(rom["path"])
            moved.append(Path(rom["path"]))
        self.scan(single="SFC")
        for path in moved:
            path.rename(path.with_name(f"Renamed {path.name}"))
        self.scan(single="SFC")
        self.assertIn(self.said("toast.relinked", count=2), self.toasts)

    def test_a_deleted_favorite_is_pruned_after_the_scan(self):
        rom = self.rom("FC", 0)
        self.win.playlist_manager.toggle_favorite(rom)
        Path(rom["path"]).unlink()
        with mock.patch.object(self.win.sidebar, "sync_favorites_row") as sync:
            self.scan()
        self.assertFalse(self.win.playlist_manager.has_favorites())
        sync.assert_called()
        self.assertEqual(
            [toast for toast in self.toasts if "moved" in toast.lower()], []
        )

    def test_nothing_moved_says_nothing(self):
        self.scan()
        self.assertEqual(self.toasts, [])


@needs_display
class WhenSomethingFailsTests(WindowCase):
    def test_a_store_that_cannot_be_read_skips_the_relink(self):
        with mock.patch.object(
            window_module.OpenEmuxWindow, "game_data", new_callable=mock.PropertyMock,
            side_effect=RuntimeError("broken"),
        ):
            with self.assertLogs("openemux.ui.library_relink", "ERROR"):
                known = self.win.relink.known_paths()
        self.assertIsNone(known)
        self.assertIsNone(self.win.relink.plan(None))

    def test_matching_that_fails_never_fails_the_scan(self):
        with mock.patch(
            "openemux.ui.library_relink.plan_relink", side_effect=RuntimeError("bug")
        ):
            with self.assertLogs("openemux.ui.library_relink", "ERROR"):
                self.assertIsNone(self.win.relink.plan(set()))

    def test_no_plan_prunes_nothing(self):
        with mock.patch.object(
            self.win.playlist_manager, "remove_missing_favorites"
        ) as prune:
            self.assertEqual(self.win.relink.apply(None), 0)
        prune.assert_not_called()

    def test_companions_that_cannot_follow_are_logged_and_the_data_still_moves(self):
        rom = self.rom("SFC", 0)
        new = str(Path(rom["path"]).with_name("Elsewhere.sfc"))
        self.win.play_history.record_launch(rom["path"])
        plan = RelinkPlan(moves=[Move(rom["path"], new, "SFC", "SFC", rom["name"], "Elsewhere")])
        with mock.patch(
            "openemux.ui.library_relink.follow_moved_rom", side_effect=OSError("read-only")
        ), self.assertLogs("openemux.ui.library_relink", "WARNING"):
            self.assertEqual(self.win.relink.apply(plan), 1)
        self.assertEqual(self.win.play_history.play_count(new), 1)


    def test_one_unreadable_store_skips_the_relink_instead_of_forgetting(self):
        with mock.patch.object(
            self.win.play_history, "paths", side_effect=OSError("unreadable")
        ), self.assertLogs("openemux.ui.library_relink", "ERROR"):
            self.assertIsNone(self.win.relink.known_paths())

    def test_moves_that_fail_to_apply_never_fail_the_scan(self):
        rom = self.rom("SFC", 0)
        plan = RelinkPlan(moves=[Move(rom["path"], rom["path"] + "x", "SFC", "SFC", "", "")])
        with mock.patch.object(
            self.win.relink.store, "move", side_effect=RuntimeError("bug")
        ), self.assertLogs("openemux.ui.library_relink", "ERROR"):
            self.assertEqual(self.win.relink.apply(plan), 0)

if __name__ == "__main__":
    unittest.main()
