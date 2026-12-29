"""Settings -> Library -> Console folders, against a real window (issue 1147)."""

import json
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    from gi.repository import Adw, GLib, Gtk

    from openemux.core import folder_ops, library_layout
    from openemux.ui import console_folders
    from openemux.ui.console_folders import ConsoleFoldersGroup


PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 96


class _Case(WindowCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(library_layout.forget)
        self.actions = self.win.folder_actions
        self.roms = Path(self.config.get_roms_path())
        self.dialogs = []
        patcher = mock.patch.object(
            Adw.AlertDialog, "present", lambda dialog, *args: self.dialogs.append(dialog)
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        # Rescans run on a thread of their own; the folder work is what is tested.
        rescan = mock.patch.object(self.win, "_rescan_all_consoles")
        self.rescan = rescan.start()
        self.addCleanup(rescan.stop)

    def wait(self, predicate, timeout=5.0):
        deadline = time.monotonic() + timeout
        context = GLib.MainContext.default()
        while time.monotonic() < deadline:
            while context.pending():
                context.iteration(False)
            if predicate():
                return True
            time.sleep(0.01)
        raise AssertionError("never happened")

    def respond(self, dialog, response):
        dialog.emit("response", response)


@needs_display
class TheBlockerTests(_Case):
    def test_each_reason(self):
        self.assertIsNone(self.actions.blocker())
        running = mock.patch.object(self.win.runtime_manager, "is_running", return_value=True)
        cases = [
            ("busy", lambda: setattr(self.actions, "busy", True)),
            ("game", running.start),
            ("share", lambda: setattr(self.win, "_share_coordinator", SimpleNamespace(busy=True))),
            ("import", lambda: setattr(self.win.imports, "running", True)),
            ("sync", lambda: setattr(self.win, "_cover_sync_running", True)),
            ("scan", lambda: setattr(self.win, "_scan_running", True)),
        ]
        try:
            for reason, make in reversed(cases):
                make()
                self.assertEqual(self.actions.blocker(), f"folders.blocked.{reason}")
        finally:
            running.stop()
            self.actions.busy = False
            self.win._share_coordinator = None
            self.win.imports.running = False
            self.win._cover_sync_running = False
            self.win._scan_running = False

    def test_a_blocked_action_says_why(self):
        self.actions.busy = True
        self.addCleanup(setattr, self.actions, "busy", False)
        self.assertIsNone(self.actions.rename_dialog("SFC", "SFC", self.win))
        self.actions.plan_and_confirm("SFC", "SFC", "x", self.win)
        self.actions.apply(None)
        self.actions.undo({})
        self.actions.remove_empty_dialog(self.win)
        self.assertEqual(self.toasts, [self.said("folders.blocked.busy")] * 5)


@needs_display
class RenameTests(_Case):
    def test_the_dialog_checks_the_name_as_it_is_typed(self):
        dialog = self.actions.rename_dialog("SFC", "SFC", self.win)
        entry = dialog.get_extra_child().get_first_child()
        status = entry.get_next_sibling()
        self.assertFalse(dialog.get_response_enabled("continue"))
        self.assertEqual(status.get_text(), self.said("folders.invalid.same"))
        entry.set_text("FC")
        self.assertEqual(status.get_text(), self.said("folders.invalid.other_console"))
        self.home.console_dir("snes")
        dialog = self.actions.rename_dialog("SFC", "SFC", self.win)
        entry = dialog.get_extra_child().get_first_child()
        entry.set_text("snes")
        self.assertEqual(entry.get_next_sibling().get_text(), self.said("folders.rename.will_merge", new="snes"))
        entry.set_text("Mine")
        self.assertTrue(dialog.get_response_enabled("continue"))
        with mock.patch.object(self.actions, "plan_and_confirm") as plan:
            self.respond(dialog, "cancel")
            self.respond(dialog, "continue")
        plan.assert_called_once_with("SFC", "SFC", "Mine", self.win)

    def test_rename_moves_the_folder_and_everything_follows_then_undo(self):
        rom = self.rom("SFC")
        self.win.playlist_manager.toggle_favorite(rom)
        self.home.add_rom("SFC", "Game.srm")
        toasts = []
        self.win.add_toast = toasts.append
        self.actions.plan_and_confirm("SFC", "SFC", "snes", self.win)
        self.wait(lambda: self.dialogs)
        confirm = self.dialogs[-1]
        self.assertEqual(confirm.get_heading(), self.said("folders.confirm.rename_heading", old="SFC", new="snes"))
        self.respond(confirm, "cancel")
        self.assertTrue((self.roms / "SFC").is_dir())
        self.respond(confirm, "rename")
        self.wait(lambda: toasts and not self.actions.busy)
        self.assertEqual(toasts[-1].get_title(), self.said("folders.done", name="snes"))
        new_path = str(self.roms / "snes" / Path(rom["path"]).name)
        self.assertTrue(Path(new_path).is_file())
        self.assertTrue(self.win.playlist_manager.is_favorite(new_path))
        self.assertEqual(self.config.get_console_dir("SFC"), self.roms / "snes")
        self.rescan.assert_called()
        toasts[-1].emit("button-clicked")
        self.wait(lambda: not self.actions.busy and len(toasts) == 2)
        self.assertEqual(toasts[-1].get_title(), self.said("folders.undone"))
        self.assertTrue(Path(rom["path"]).is_file())
        self.assertTrue(self.win.playlist_manager.is_favorite(rom["path"]))
        self.assertEqual(self.config.get_console_dir("SFC"), self.roms / "SFC")

    def test_a_merge_that_leaves_clashing_files(self):
        self.home.add_rom("snes", "Chrono Trigger.sfc", contents=b"other")
        self.home.add_rom("snes", "Mine.sfc")
        toasts = []
        self.win.add_toast = lambda toast: toasts.append(toast.get_title())
        self.actions.plan_and_confirm("SFC", "SFC", "snes", self.win)
        self.wait(lambda: self.dialogs)
        confirm = self.dialogs[-1]
        self.assertIn(self.said("folders.confirm.conflicts", count=1, old="SFC", new="snes"), confirm.get_body())
        self.respond(confirm, "merge")
        self.wait(lambda: toasts and not self.actions.busy)
        self.assertEqual(toasts[-1], self.said("folders.done_left", name="snes", old="SFC", count=1))
        self.assertTrue((self.roms / "SFC" / "Chrono Trigger.sfc").is_file())
        self.assertTrue((self.roms / "snes" / "Super Metroid.sfc").is_file())

    def test_failures_are_toasted(self):
        self.actions.plan_and_confirm("SFC", "Nope", "x", self.win)
        self.wait(lambda: self.toasts)
        self.assertTrue(self.toasts[-1].startswith(self.said("folders.failed", error="")[:10]))
        plan = folder_ops.plan_folder_move(self.roms, "SFC", "SFC", "snes")
        with mock.patch.object(folder_ops, "apply_folder_move", side_effect=OSError("disk")):
            self.actions.apply(plan)
            self.wait(lambda: not self.actions.busy and len(self.toasts) == 2)
        with mock.patch.object(folder_ops, "undo_folder_move", side_effect=OSError("disk")):
            self.actions.undo({"id": "x"})
            self.wait(lambda: not self.actions.busy and len(self.toasts) == 3)
        self.assertEqual(self.toasts[-1], self.said("folders.failed", error="disk"))


@needs_display
class RecoveryTests(_Case):
    def test_a_crashed_rename_is_finished_at_start(self):
        plan = folder_ops.plan_folder_move(self.roms, "SFC", "SFC", "snes")
        with mock.patch.object(folder_ops, "_run", side_effect=RuntimeError("crash")):
            with self.assertRaises(RuntimeError):
                folder_ops.apply_folder_move(plan, self.actions.journal_dir)
        self.assertEqual(self.actions.recover(), 1)
        self.assertTrue(self.actions.busy)
        self.wait(lambda: not self.actions.busy)
        self.assertTrue((self.roms / "snes").is_dir())
        self.assertEqual(self.toasts, [self.said("folders.recovered")])
        self.assertEqual(self.actions.recover(), 0)

    def test_one_that_cannot_be_finished_is_left(self):
        journal_dir = Path(self.actions.journal_dir)
        journal_dir.mkdir(parents=True)
        (journal_dir / "x.json").write_text(json.dumps({"id": "x", "state": "running"}), encoding="utf-8")
        with mock.patch.object(folder_ops, "finish_folder_move", side_effect=OSError("no")):
            self.assertEqual(self.actions.recover(), 1)
            self.wait(lambda: not self.actions.busy)
        self.assertEqual(self.toasts, [])

    def test_a_big_folder_is_followed_in_batches(self):
        for number in range(console_folders.REPATH_BATCH + 3):
            self.home.add_rom("SFC", f"Extra {number}.sfc")
        plan = folder_ops.plan_folder_move(self.roms, "SFC", "SFC", "snes")
        result = folder_ops.apply_folder_move(plan, self.actions.journal_dir)
        done = []
        with mock.patch.object(self.win, "repath_rom_everywhere") as repath:
            self.actions._follow(result, False, lambda: done.append(True))
            self.assertEqual(repath.call_count, console_folders.REPATH_BATCH)
            self.assertEqual(done, [])
            self.wait(lambda: done)
        self.assertEqual(repath.call_count, console_folders.REPATH_BATCH + 5)

    def test_the_startup_scan_recovers_first_and_survives_a_failure(self):
        from tests.window_harness import REAL_STARTUP_SCAN

        with mock.patch.object(self.actions, "recover", side_effect=RuntimeError("x")) as recover:
            REAL_STARTUP_SCAN(self.win)
        recover.assert_called_once()
        self.rescan.assert_called_with(show_toast=False, only_changed=True)


@needs_display
class AssignAndRemoveTests(_Case):
    def test_assign(self):
        self.home.console_dir("Discs")
        self.actions.assign("Discs", "PS")
        self.assertEqual(self.config.library_layout().console_of_name("Discs"), "PS")

    def test_remove_empty_folders(self):
        self.home.console_dir("GBA")
        (self.home.console_dir("MD") / "covers").mkdir()
        (self.roms / "MD" / "covers" / "Old.png").write_bytes(PNG)
        self.actions.remove_empty_dialog(self.win)
        self.wait(lambda: self.dialogs)
        dialog = self.dialogs[-1]
        self.assertIn("• GBA", dialog.get_body())
        self.assertIn(self.said("folders.keep.artwork", name="MD", count=1), dialog.get_body())
        self.respond(dialog, "cancel")
        self.assertTrue((self.roms / "GBA").is_dir())
        with mock.patch.object(console_folders, "_trash", return_value=False):
            self.respond(dialog, "remove")
        self.assertFalse((self.roms / "GBA").exists())
        self.assertEqual(self.toasts[-1], self.said("folders.removed", count=1))

    def test_nothing_to_remove(self):
        self.actions.remove_empty_dialog(self.win)
        self.wait(lambda: self.toasts)
        self.assertEqual(self.toasts, [self.said("folders.remove_empty.none")])

    def test_a_folder_that_fails_to_go_is_counted_out(self):
        entry = SimpleNamespace(path=self.roms / "GBA", console="GBA")
        with mock.patch.object(folder_ops, "remove_empty_folder", side_effect=OSError("busy")):
            self.assertEqual(self.actions.remove([entry]), 0)

    def test_the_trash(self):
        file = mock.Mock()
        with mock.patch.object(console_folders.Gio.File, "new_for_path", return_value=file):
            file.trash.return_value = True
            self.assertTrue(console_folders._trash(self.roms))
            file.trash.side_effect = GLib.Error("no trash")
            self.assertFalse(console_folders._trash(self.roms))


@needs_display
class TheGroupTests(_Case):
    def group(self):
        prefs = SimpleNamespace(t=self.win.t)
        return ConsoleFoldersGroup(prefs, self.actions), prefs

    def rows(self, group):
        return list(group._rows)

    def test_rows_per_console_unassigned_and_remove(self):
        self.home.console_dir("snes")
        self.home.add_rom("Random", "a.gba")
        self.home.add_rom("Discs", "a.cue")
        self.home.console_dir("Junk")
        self.config.assign_console_folder("Junk", None)
        self.config.refresh_library_layout()
        group, _prefs = self.group()
        titles = [row.get_title() for row in self.rows(group)]
        self.assertEqual(
            titles[-2:],
            [self.said("folders.unassigned.title"), self.said("folders.remove_empty.title")],
        )
        console_rows = self.rows(group)[:-2]
        subtitles = {row.get_title(): row.get_subtitle() for row in console_rows}
        self.assertIn("SFC, snes", subtitles.values())
        self.assertTrue(any(self.said("folders.detected") in s for s in subtitles.values()))
        expander = self.rows(group)[-2]
        self.assertIsInstance(expander, Adw.ExpanderRow)
        self.assertTrue(expander.get_expanded())

    def test_menu_actions_reach_the_actions(self):
        self.home.console_dir("snes")
        group, prefs = self.group()
        row = next(r for r in self.rows(group) if r.get_subtitle() == "SFC, snes")
        with mock.patch.object(self.actions, "rename_dialog") as rename, \
             mock.patch.object(self.actions, "plan_and_confirm") as merge, \
             mock.patch.object(self.win, "_open_path_in_file_manager") as open_path:
            row.activate_action("folder.rename", GLib.Variant.new_string("snes"))
            row.activate_action("folder.merge", GLib.Variant.new_string("snes"))
            row.activate_action("folder.open", GLib.Variant.new_string("SFC"))
        rename.assert_called_once_with("SFC", "snes", prefs)
        merge.assert_called_once_with("SFC", "snes", "SFC", prefs)
        open_path.assert_called_once_with(self.roms / "SFC")

    def test_assigning_from_the_dropdown(self):
        self.home.add_rom("Discs", "a.cue")
        self.home.console_dir("Junk")
        self.config.assign_console_folder("Junk", None)
        group, _prefs = self.group()
        expander = self.rows(group)[-2]
        combos = []
        child = expander.get_first_child()
        stack = [child]
        while stack:
            widget = stack.pop()
            if widget is None:
                continue
            if isinstance(widget, Adw.ComboRow):
                combos.append(widget)
            stack.append(widget.get_first_child())
            stack.append(widget.get_next_sibling())
        by_title = {combo.get_title(): combo for combo in combos}
        with mock.patch.object(self.actions, "assign") as assign:
            junk = by_title["Junk"]
            junk.set_selected(junk.get_selected())  # no change
            junk.set_selected(0)  # "Choose a console": nothing
            discs = by_title["Discs"]
            discs.set_selected(1)  # the most likely console
            discs.set_selected(1)
            discs.set_selected(discs.get_model().get_n_items() - 1)
        self.assertEqual(assign.call_args_list[0].args[0], "Discs")
        self.assertIsNotNone(assign.call_args_list[0].args[1])
        self.assertEqual(assign.call_args_list[1].args, ("Discs", None))
        self.assertEqual(assign.call_count, 2)

    def test_a_blocked_group_and_a_rebuild(self):
        self.actions.busy = True
        self.addCleanup(setattr, self.actions, "busy", False)
        group, _prefs = self.group()
        remove_row = self.rows(group)[-1]
        self.assertFalse(remove_row.get_sensitive())
        self.assertEqual(remove_row.get_tooltip_text(), self.said("folders.blocked.busy"))
        with mock.patch.object(self.actions, "remove_empty_dialog") as remove:
            remove_row.emit("activated")
        remove.assert_called_once()
        self.actions.busy = False
        self.actions._changed()
        self.actions._changed()
        self.wait(lambda: group._pending is None)
        self.assertTrue(self.rows(group)[-1].get_sensitive())
        group.group.emit("destroy")
        self.assertNotIn(group.queue_rebuild, self.actions.listeners)
        group.detach()

    def test_every_console_row_leads_with_its_icon(self):
        # The sidebar's icon on each console row (issue 1544).
        from openemux.ui.console_icons import ConsolePixelArt

        self.home.console_dir("snes")
        group, _prefs = self.group()
        console_rows = self.rows(group)[:-1]
        self.assertTrue(console_rows)
        prefixes = {row.get_title(): self._prefix(row) for row in console_rows}
        for title, prefix in prefixes.items():
            self.assertIsInstance(prefix, (ConsolePixelArt, Gtk.Image), title)
        self.assertIsInstance(prefixes["Super Nintendo"], ConsolePixelArt)

    def _prefix(self, row):
        """The widget in the row's prefix box: the first child of its header."""
        stack = [row.get_first_child()]
        while stack:
            widget = stack.pop()
            if widget is None:
                continue
            if widget.has_css_class("prefixes"):
                return widget.get_first_child()
            stack.append(widget.get_first_child())
            stack.append(widget.get_next_sibling())
        return None

    def test_the_group_has_the_description_and_no_title(self):
        group, _prefs = self.group()
        self.assertEqual(group.group.get_title(), "")
        self.assertEqual(
            group.group.get_description(), self.said("prefs.console_folders.description")
        )

    def test_the_summary_counts_the_unassigned_folders(self):
        group, _prefs = self.group()
        base = self.said("prefs.console_folders.summary")
        self.assertEqual(group.summary(), base)
        self.home.add_rom("Discs", "a.cue")
        self.config.refresh_library_layout()
        group.rebuild()
        self.assertEqual(
            group.summary(),
            f"{base} · {self.said('prefs.console_folders.summary_unassigned.one')}",
        )
        self.home.add_rom("Other", "b.cue")
        self.config.refresh_library_layout()
        group.rebuild()
        self.assertEqual(
            group.summary(),
            f"{base} · {self.win.t('prefs.console_folders.summary_unassigned.many', count=2)}",
        )
        group.detach()

    def test_on_change_runs_after_each_rebuild_and_detach_drops_a_queued_one(self):
        calls = []
        prefs = SimpleNamespace(t=self.win.t)
        group = ConsoleFoldersGroup(prefs, self.actions, on_change=lambda: calls.append(1))
        self.assertEqual(calls, [1])
        group.rebuild()
        self.assertEqual(calls, [1, 1])
        group.queue_rebuild()
        self.assertIsNotNone(group._pending)
        group.detach()
        self.assertIsNone(group._pending)
        self.assertNotIn(group.queue_rebuild, self.actions.listeners)
        context = GLib.MainContext.default()
        while context.pending():
            context.iteration(False)
        self.assertEqual(calls, [1, 1])


if __name__ == "__main__":
    unittest.main()
