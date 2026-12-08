"""The starting-point dialogs and menus of the window (issue 1215)."""

import os
import shutil
import unittest
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    from openemux.core import save_states
    from openemux.ui import starting_points as actions_module


class _ActionsCase(WindowCase):
    def setUp(self):
        super().setUp()
        self.game = self.rom()
        self.actions = self.win.starting_point_actions
        self.states_dir = self.config.get_console_states_dir("SFC")
        self.states_dir.mkdir(parents=True, exist_ok=True)
        self.launcher = self.win.runtime_manager.retroarch_launcher
        self.core = mock.patch.object(self.launcher, "resolve_core_path", return_value="/cores/snes9x_libretro.so")
        self.core.start()
        self.addCleanup(self.core.stop)

    def state(self, slot=3, mtime=1_700_000_000):
        stem = save_states.rom_state_stem(self.game["path"])
        path = self.states_dir / (f"{stem}.state{slot}" if slot else f"{stem}.state")
        path.write_bytes(b"state")
        (self.states_dir / f"{path.name}.png").write_bytes(b"png")
        os.utime(path, (mtime, mtime))
        return next(s for s in save_states.list_states(self.states_dir, self.game["path"]) if s.slot == slot)

    def point(self, name="Final level", core="snes9x_libretro.so"):
        return self.win.starting_points.create(self.game["path"], "SFC", self.state().path, name, core=core)


@needs_display
class CreateTests(_ActionsCase):
    def test_the_dialog_offers_a_name_and_make_pins_the_state(self):
        state = self.state()
        with self.caught_dialog() as caught, \
                mock.patch.object(self.win, "on_starting_points_changed") as changed:
            dialog = self.actions.ask_create(self.game, state)
            self.assertIs(caught[0], dialog)
            self.assertEqual(dialog.entry.get_text(), self.said(
                "starting_points.default_name", slot=3, stamp=actions_module.stamp(state.mtime)))
            dialog.entry.set_text("Final level")
            dialog.emit("response", "ok")
        points = self.win.starting_points.list_for(self.game["path"], "SFC")
        self.assertEqual([p.name for p in points], ["Final level"])
        self.assertEqual(points[0].core, "snes9x_libretro.so")
        self.assertIsNotNone(points[0].thumbnail)
        changed.assert_called_once_with(self.game)
        self.assertIn(self.said("starting_points.toast.created", name="Final level"), self.toasts)
        self.pump()

    def test_an_empty_name_or_cancel_makes_nothing(self):
        state = self.state()
        with self.caught_dialog():
            dialog = self.actions.ask_create(self.game, state)
            dialog.entry.set_text("   ")
            dialog.emit("response", "ok")
            self.actions.ask_create(self.game, state).emit("response", "cancel")
        self.assertEqual(self.win.starting_points.list_all(), [])
        self.pump()

    def test_the_automatic_state_gets_its_own_default_name(self):
        state = save_states.SaveState(self.states_dir / "x.state.auto", save_states.AUTO_SLOT, 1_700_000_000)
        self.assertEqual(
            self.actions.default_name(self.game, state),
            self.said("starting_points.default_name.auto", stamp=actions_module.stamp(state.mtime)),
        )

    def test_a_copy_that_fails_says_why(self):
        state = self.state()
        with mock.patch.object(self.win.starting_points, "create", side_effect=OSError("disk full")), \
                self.assertLogs("openemux.ui.starting_points", "WARNING"):
            self.assertIsNone(self.actions.create(self.game, state, "x"))
        self.assertIn(self.said("starting_points.toast.create_failed", error="disk full"), self.toasts)

    def test_no_core_installed_records_none(self):
        self.core.stop()
        with mock.patch.object(self.launcher, "resolve_core_path", return_value=None):
            point = self.actions.create(self.game, self.state(), "x")
        self.core.start()
        self.assertEqual(point.core, "")


@needs_display
class MenuTests(_ActionsCase):
    def test_a_points_menu(self):
        point = self.point()
        entries = self.actions.entries(self.game, point)
        labels = [entry[0] for entry in entries if entry is not None]
        self.assertEqual(labels, [self.said(k) for k in (
            "starting_points.play", "starting_points.rename", "captures.reveal", "starting_points.delete")])
        without = [e[0] for e in self.actions.entries(self.game, point, with_play=False) if e is not None]
        self.assertNotIn(self.said("starting_points.play"), without)
        with mock.patch.object(self.actions, "play") as play, \
                mock.patch.object(self.actions, "ask_rename") as rename, \
                mock.patch.object(self.actions, "confirm_delete") as delete, \
                mock.patch.object(self.win, "_reveal_in_file_manager") as reveal:
            for entry in entries:
                if entry is not None:
                    entry[1]()
        play.assert_called_once()
        rename.assert_called_once()
        delete.assert_called_once()
        reveal.assert_called_once_with([point.state_path])

    def test_play_from_lists_the_points_by_name(self):
        point = self.point()
        rows = self.actions.play_from_entries(self.game)
        self.assertEqual([row[0] for row in rows], ["Final level"])
        with mock.patch.object(self.actions, "play") as play:
            rows[0][1]()
        play.assert_called_once()
        # By id: on Windows the folder read back is spelled with other separators.
        game, played = play.call_args.args
        self.assertEqual((game, played.id), (self.game, point.id))
        self.assertEqual(self.actions.list_for({}), [])


@needs_display
class RenameDeleteTests(_ActionsCase):
    def test_rename(self):
        point = self.point()
        with self.caught_dialog() as caught:
            dialog = self.actions.ask_rename(self.game, point)
        self.assertEqual(caught[0].entry.get_text(), "Final level")
        dialog.entry.set_text("Boss rush")
        dialog.emit("response", "ok")
        self.assertEqual(self.win.starting_points.get("SFC", point.id).name, "Boss rush")
        self.pump()

    def test_a_rename_that_cannot_be_written_changes_nothing(self):
        point = self.point()
        with mock.patch.object(self.win.starting_points, "rename", side_effect=OSError("ro")), \
                self.assertLogs("openemux.ui.starting_points", "WARNING"):
            self.assertIsNone(self.actions.rename(self.game, point, "x"))

    def test_delete_asks_then_trashes(self):
        point = self.point()
        with self.caught_dialog() as caught:
            self.actions.confirm_delete(self.game, point)
        dialog = caught[0]
        self.assertEqual(dialog.get_heading(), self.said("starting_points.delete.heading", name="Final level"))
        with mock.patch.object(actions_module.file_trash, "move_to_trash", return_value=True) as trash:
            dialog.emit("response", "cancel")
            trash.assert_not_called()
            dialog.emit("response", "delete")
        trash.assert_called_once_with(point.folder)

    def test_a_delete_that_fails_says_so(self):
        point = self.point()
        with mock.patch.object(actions_module.file_trash, "move_to_trash", return_value=False):
            self.assertFalse(self.actions.delete(self.game, point))
        self.assertIn(self.said("captures.delete_failed", name="Final level"), self.toasts)


@needs_display
class PlayTests(_ActionsCase):
    def setUp(self):
        super().setUp()
        self.launched = []
        patcher = mock.patch.object(
            self.win.game, "launch_starting_point",
            side_effect=lambda rom, point, **kwargs: self.launched.append(kwargs),
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_same_core_plays_at_once(self):
        self.assertIsNone(self.actions.play(self.game, self.point()))
        self.assertEqual(self.launched, [{"core_filename": None, "hardcore_off": False}])

    def test_another_core_asks_and_can_use_the_one_that_made_it(self):
        point = self.point(core="bsnes_libretro.so")
        with mock.patch.object(self.launcher, "resolve_core_file", return_value="/cores/bsnes_libretro.so"), \
                self.caught_dialog():
            dialog = self.actions.play(self.game, point)
        self.assertEqual(dialog.get_heading(), self.said("starting_points.core.heading"))
        self.assertTrue(dialog.has_response("use"))
        dialog.emit("response", "use")
        dialog.emit("response", "anyway")
        dialog.emit("response", "cancel")
        self.assertEqual(self.launched, [
            {"core_filename": "bsnes_libretro.so", "hardcore_off": False},
            {"core_filename": None, "hardcore_off": False},
        ])

    def test_that_core_gone_leaves_only_play_anyway(self):
        point = self.point(core="bsnes_libretro.so")
        with mock.patch.object(self.launcher, "resolve_core_file", return_value=None), self.caught_dialog():
            dialog = self.actions.play(self.game, point)
        self.assertFalse(dialog.has_response("use"))

    def test_a_point_with_no_core_recorded_just_plays(self):
        self.actions.play(self.game, self.point(core=""))
        self.assertEqual(len(self.launched), 1)


@needs_display
class SaveRunningTests(_ActionsCase):
    def setUp(self):
        super().setUp()
        self.timers = []
        patcher = mock.patch.object(actions_module.GLib, "timeout_add", lambda _ms, cb: self.timers.append(cb))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.runtime = self.win.runtime_manager

    def _drain(self):
        while self.timers:
            callback = self.timers.pop(0)
            if callback():
                self.timers.append(callback)

    def test_the_moment_is_saved_copied_and_the_scratch_state_deleted(self):
        marker = {"states_dir": self.states_dir, "rom": self.game, "slot": actions_module.SCRATCH_SLOT}
        self.state(slot=actions_module.SCRATCH_SLOT)
        done = []
        with mock.patch.object(self.runtime, "snapshot_active", return_value=marker), \
                mock.patch.object(self.runtime, "snapshot_ready", return_value=True), \
                mock.patch.object(self.runtime, "discard_snapshot") as discard:
            self.assertTrue(self.actions.save_running(self.game, done.append))
            self._drain()
        discard.assert_called_once_with(marker)
        self.assertEqual(len(done), 1)
        self.assertEqual(
            done[0].name, self.said("starting_points.default_name.now", stamp=actions_module.stamp(1_700_000_000))
        )

    def test_a_game_that_cannot_save_says_so(self):
        done = []
        with mock.patch.object(self.runtime, "snapshot_active", return_value=None):
            self.assertFalse(self.actions.save_running(self.game, done.append))
        self.assertEqual(done, [None])

    def test_a_state_that_never_comes_gives_up(self):
        done = []
        marker = {"states_dir": self.states_dir}
        with mock.patch.object(self.runtime, "snapshot_active", return_value=marker), \
                mock.patch.object(self.runtime, "snapshot_ready", return_value=False), \
                mock.patch.object(self.runtime, "discard_snapshot") as discard:
            self.actions.save_running(self.game, done.append)
            self._drain()
        self.assertEqual(done, [None])
        # A scratch state written by then is not left behind.
        discard.assert_called_once_with(marker)

    def test_ready_but_gone_makes_nothing(self):
        done = []
        marker = {"states_dir": self.states_dir, "rom": self.game, "slot": actions_module.SCRATCH_SLOT}
        with mock.patch.object(self.runtime, "snapshot_active", return_value=marker), \
                mock.patch.object(self.runtime, "snapshot_ready", return_value=True), \
                mock.patch.object(self.runtime, "discard_snapshot"):
            self.actions.save_running(self.game, done.append)
            self._drain()
        self.assertEqual(done, [None])


@needs_display
class WindowTests(_ActionsCase):
    """The window keeps the starting points with their game, and the views fresh."""

    def test_a_rename_carries_them(self):
        point = self.point()
        new_path = self.game["path"].replace("SFC", "SFC2", 1)
        self.win.repath_rom_everywhere("SFC", self.game["path"], new_path)
        self.assertEqual([p.id for p in self.win.starting_points.list_for(new_path, "SFC")], [point.id])

    def test_deleting_the_game_forgets_them(self):
        self.point()
        trashed = []

        def _trash(path):
            trashed.append(path)
            shutil.rmtree(path)
            return True

        with mock.patch("openemux.ui.window.delete_rom"), \
                mock.patch("openemux.ui.window.file_trash.move_to_trash", side_effect=_trash):
            self.win._delete_roms([self.game])
        self.assertEqual(self.win.starting_points.list_all(), [])
        # To the trash, like the game: restoring it brings them back.
        self.assertEqual(len(trashed), 1)

    def test_a_change_reaches_game_details_and_big_picture(self):
        details, shell = mock.Mock(), mock.Mock()
        with mock.patch.object(self.win, "game_details", details, create=True), \
                mock.patch.object(self.win, "big_picture_shell", shell, create=True):
            self.win.on_starting_points_changed(self.game)
        details.refresh_starting_points.assert_called_once_with()
        shell.refresh_starting_points.assert_called_once_with(self.game)
        with mock.patch.object(self.win, "game_details", None, create=True), \
                mock.patch.object(self.win, "big_picture_shell", None, create=True):
            self.win.on_starting_points_changed(self.game)


if __name__ == "__main__":
    unittest.main()
