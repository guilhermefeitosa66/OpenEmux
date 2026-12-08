"""The save history in Game details (issue 1168), against the real window.

The Summary row says when the newest copy was taken; its page lists every
copy of the game's save and of a console's shared memory card; Restore asks,
keeps the current save, puts the old one back and offers Undo; and nothing
is restored while a game runs.
"""

import unittest
from pathlib import Path
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display

if HAVE_DISPLAY:
    from gi.repository import Adw

    from openemux.core import save_history
    from openemux.core.save_history import SaveCopy, SaveSet
    from openemux.ui import save_history_ui
    from openemux.ui.save_history_ui import (
        describe,
        duration_text,
        reason_text,
        set_title,
        stamp,
    )
    from tests.test_game_details import _DetailsCase, _children_of_type
else:  # skipped without a display: only the base class has to exist
    _DetailsCase = unittest.TestCase


def _copy(reason, seconds=None, label="", size=2048):
    return SaveCopy(
        id="c", path=Path("/x.zip"), created=0.0, reason=reason, label=label,
        session_seconds=seconds, files=({"name": ".srm", "size": size},),
    )


@needs_display
class WordsTests(_DetailsCase):
    def test_each_reason_reads_as_the_player_would_say_it(self):
        t = self.win.t
        self.assertEqual(
            reason_text(t, _copy("after_session", 4320)),
            t("save_history.reason.after_session", time=t("duration.hours", hours=1, minutes=12)),
        )
        self.assertEqual(reason_text(t, _copy("after_session")), t("save_history.reason.after_session.untimed"))
        self.assertEqual(
            reason_text(t, _copy("after_netplay", 300)),
            t("save_history.reason.after_netplay", time=t("duration.minutes", minutes=5)),
        )
        self.assertEqual(reason_text(t, _copy("before_launch")), t("save_history.reason.before_launch"))
        self.assertEqual(reason_text(t, _copy("before_restore")), t("save_history.reason.before_restore"))
        self.assertEqual(reason_text(t, _copy("before_import")), t("save_history.reason.before_import"))
        self.assertEqual(
            reason_text(t, _copy("before_receive", label="Deck")),
            t("save_history.reason.before_receive", device="Deck"),
        )
        self.assertEqual(reason_text(t, _copy("from_the_future")), t("save_history.reason.unknown"))
        self.assertEqual(duration_text(t, 10), t("duration.under_minute"))

    def test_a_copy_says_why_and_how_big(self):
        line = describe(self.win.t, _copy("before_launch", size=2048))
        self.assertTrue(line.startswith(self.win.t("save_history.reason.before_launch") + " · "))
        self.assertIn("2", line)

    def test_a_set_is_named_for_whose_save_it_is(self):
        t = self.win.t
        self.assertEqual(set_title(t, SaveSet("SFC", "game", Path("/r"), "G")), t("save_history.group.game"))
        self.assertIn("GameCube", set_title(t, SaveSet("GC", "shared", Path("/r/User/GC"))))
        self.assertEqual(stamp(0), save_history_ui.datetime.fromtimestamp(0).strftime("%d/%m/%Y %H:%M"))


class _SavesCase(_DetailsCase):
    def setUp(self):
        super().setUp()
        self.save = Path(self.rom["path"]).with_suffix(".srm")
        self.set = save_history.game_save_set(self.rom["path"], self.rom["console"])
        self.history = self.win.save_history

    def keep(self, data, reason="after_session", seconds=60):
        self.save.write_bytes(data)
        return self.history.snapshot(self.set, reason, session_seconds=seconds)

    def section_toasts(self, dialog):
        toasts = []
        patcher = mock.patch.object(dialog.toast_overlay, "add_toast", side_effect=toasts.append)
        patcher.start()
        self.addCleanup(patcher.stop)
        return toasts


@needs_display
class ActionsTests(_SavesCase):
    def test_the_sets_and_the_newest_copy_of_a_game(self):
        actions = self.win.save_history_actions
        self.assertIsNone(actions.newest(self.rom))
        first = self.keep(b"one")
        second = self.keep(b"two")
        sets = actions.sets(self.rom)
        self.assertEqual([copy.id for copy in sets[0][1]], [second.id, first.id])
        self.assertEqual(actions.newest(self.rom).id, second.id)

    def test_the_newest_of_several_sets_wins(self):
        self.keep(b"one")
        later = SaveCopy(id="later", path=Path("/l.zip"), created=9e12, reason="after_session")
        shared = SaveSet("SFC", "shared", Path("/s"))
        with mock.patch.object(
            self.win.save_history_actions, "sets",
            return_value=[(self.set, self.history.copies(self.set)), (shared, [later])],
        ):
            self.assertEqual(self.win.save_history_actions.newest(self.rom).id, "later")

    def test_no_restore_while_any_game_runs(self):
        copy = self.keep(b"one")
        with mock.patch.object(self.win.runtime_manager, "is_running", return_value=True):
            outcome = self.win.save_history_actions.restore(self.rom, self.set, copy.id)
        self.assertEqual(outcome, {"error": self.win.t("save_history.running")})

    def test_no_restore_while_a_launch_or_the_session_copy_reads_the_saves(self):
        copy = self.keep(b"one")
        with mock.patch.object(self.win.game, "saves_busy", return_value=True):
            self.assertFalse(self.win.save_history_actions.can_restore())
            outcome = self.win.save_history_actions.restore(self.rom, self.set, copy.id)
        self.assertEqual(outcome, {"error": self.win.t("save_history.running")})

    def test_a_restore_tells_every_view(self):
        copy = self.keep(b"one")
        self.save.write_bytes(b"ruined")
        with mock.patch.object(self.win, "on_save_history_changed") as changed:
            outcome = self.win.save_history_actions.restore(self.rom, self.set, copy.id)
        self.assertEqual(self.save.read_bytes(), b"one")
        self.assertEqual(outcome["restored"].id, copy.id)
        changed.assert_called_once_with(self.rom)

    def test_failures_come_back_as_messages(self):
        actions = self.win.save_history_actions
        self.assertEqual(actions.restore(self.rom, self.set, "gone"), {"error": self.win.t("save_history.missing")})
        copy = self.keep(b"one")
        with mock.patch.object(self.history, "restore", side_effect=OSError("disk full")):
            self.assertEqual(actions.restore(self.rom, self.set, copy.id), {"error": "disk full"})


@needs_display
class TheSummaryRowTests(_SavesCase):
    def test_no_copy_yet_says_so(self):
        dialog = self.dialog()
        self.assertEqual(dialog.save_history_group.row.get_subtitle(), self.said("details.save_history.none"))

    def test_history_off_says_where_to_turn_it_on(self):
        self.config.set_save_history_enabled(False)
        dialog = self.dialog()
        self.assertEqual(dialog.save_history_group.row.get_subtitle(), self.said("details.save_history.off"))

    def test_the_newest_copy_is_named_and_follows_a_new_one(self):
        dialog = self.dialog()
        copy = self.keep(b"one")
        self.win.on_save_history_changed(self.rom)
        self.win.game_details = dialog
        self.win.on_save_history_changed(self.rom)
        self.assertEqual(
            dialog.save_history_group.row.get_subtitle(),
            self.said("details.save_history.last", date=stamp(copy.created)),
        )


@needs_display
class ThePageTests(_SavesCase):
    def open_page(self):
        dialog = self.dialog()
        section = dialog.save_history_group
        section.row.emit("activated")
        return dialog, section

    def test_the_row_opens_a_page_listing_every_copy(self):
        self.keep(b"one")
        self.keep(b"two", reason="before_launch")
        dialog, section = self.open_page()
        self.assertIs(dialog.navigation.get_visible_page(), section.page)
        self.assertEqual(section.page.get_tag(), "save-history")
        rows = [row for row in _children_of_type(section.page_box, Adw.ActionRow)]
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].get_subtitle().split(" · ")[0], self.said("save_history.reason.before_launch"))
        self.assertTrue(all(button.get_sensitive() for button in section.restore_buttons))

    def test_a_game_with_no_copy_says_so_and_a_shared_set_with_none_is_hidden(self):
        dialog, section = self.open_page()
        shared = SaveSet("SFC", "shared", Path("/nowhere"))
        with mock.patch.object(
            self.win.save_history_actions, "sets", return_value=[(self.set, []), (shared, [])]
        ):
            self.assertFalse(section._fill_page())
        groups = _children_of_type(section.page_box, Adw.PreferencesGroup)
        self.assertEqual(len(groups), 1)

    def test_while_a_game_runs_the_page_says_why_restore_is_off(self):
        self.keep(b"one")
        with mock.patch.object(self.win.runtime_manager, "is_running", return_value=True):
            _dialog, section = self.open_page()
        self.assertTrue(_children_of_type(section.page_box, Adw.Banner))
        self.assertFalse(any(button.get_sensitive() for button in section.restore_buttons))

    def test_leaving_the_page_lets_it_go_and_a_refresh_after_is_harmless(self):
        self.keep(b"one")
        dialog, section = self.open_page()
        dialog.navigation.pop()
        self.pump()
        self.assertIsNone(section.page_box)
        section.refresh()

    def test_a_refresh_with_the_page_open_rebuilds_it(self):
        self.keep(b"one")
        dialog, section = self.open_page()
        self.keep(b"two")
        dialog.refresh_save_history(self.rom)
        self.assertEqual(len(section.restore_buttons), 2)


@needs_display
class RestoringTests(_SavesCase):
    def test_restore_asks_then_puts_the_save_back_with_undo(self):
        good = self.keep(b"good")
        self.save.write_bytes(b"ruined")
        dialog = self.dialog()
        section = dialog.save_history_group
        section.row.emit("activated")
        toasts = self.section_toasts(dialog)
        with self.caught_dialog() as caught:
            section.restore_buttons[0].emit("clicked")
        question = caught[0]
        self.assertEqual(question.get_heading(), self.said("save_history.confirm.heading"))
        self.assertEqual(question.get_body(), self.said("save_history.confirm.body", date=stamp(good.created)))
        question.emit("response", "cancel")
        self.assertEqual(self.save.read_bytes(), b"ruined")
        self.assertIsNone(section.confirm)
        with self.caught_dialog() as caught:
            section.restore_buttons[0].emit("clicked")
        caught[0].emit("response", "restore")
        self.assertEqual(self.save.read_bytes(), b"good")
        toast = toasts[-1]
        self.assertEqual(toast.get_title(), self.said("toast.save_history.restored", date=stamp(good.created)))
        self.assertEqual(toast.get_button_label(), self.said("toast.save_history.undo"))
        toast.emit("button-clicked")
        self.assertEqual(self.save.read_bytes(), b"ruined")
        self.assertEqual(toasts[-1].get_title(), self.said("toast.save_history.undone"))

    def test_a_restore_over_the_same_save_offers_no_undo(self):
        copy = self.keep(b"same")
        dialog = self.dialog()
        toasts = self.section_toasts(dialog)
        toast = dialog.save_history_group.restore(self.set, copy)
        self.assertIsNone(toast.get_button_label())
        self.assertIs(toasts[-1], toast)

    def test_a_shared_card_warns_that_every_game_changes(self):
        dialog = self.dialog()
        shared = SaveSet("GC", "shared", Path("/r/User/GC"))
        copy = SaveCopy(id="c", path=Path("/c.zip"), created=0.0, reason="after_session")
        with self.caught_dialog() as caught:
            dialog.save_history_group.ask_restore(shared, copy)
        self.assertIn("GameCube", caught[0].get_body())

    def test_a_failed_restore_or_undo_is_said(self):
        copy = self.keep(b"one")
        dialog = self.dialog()
        toasts = self.section_toasts(dialog)
        section = dialog.save_history_group
        with mock.patch.object(self.win.runtime_manager, "is_running", return_value=True):
            self.assertIsNone(section.restore(self.set, copy))
            self.assertFalse(section.undo(self.set, copy))
        failed = self.said("toast.save_history.failed", error=self.said("save_history.running"))
        self.assertEqual([toast.get_title() for toast in toasts], [failed, failed])


@needs_display
class TheWindowTests(_SavesCase):
    def test_a_change_reaches_big_picture_too(self):
        shell = mock.Mock()
        with mock.patch.object(self.win, "big_picture_shell", shell, create=True):
            self.assertFalse(self.win.on_save_history_changed(self.rom))
        shell.refresh_save_history.assert_called_once_with(self.rom)

    def test_a_rename_carries_the_history(self):
        copy = self.keep(b"one")
        new_path = str(Path(self.rom["path"]).with_name("Renamed.sfc"))
        self.win.repath_rom_everywhere("SFC", self.rom["path"], new_path)
        moved = self.history.copies(save_history.game_save_set(new_path, "SFC"))
        self.assertEqual([c.id for c in moved], [copy.id])

    def test_a_rename_and_a_delete_carry_the_dreamcast_card_link(self):
        # Issue 1213: the store follows the game, and lets a deleted one go.
        cards = self.win.config_manager.vmu_cards
        self.assertIs(self.history.cards, cards)
        cards.link(self.rom["path"], Path(self.rom["path"]).with_name("T-1.A1.bin"))
        new_path = str(Path(self.rom["path"]).with_name("Renamed.sfc"))
        self.win.repath_rom_everywhere("SFC", self.rom["path"], new_path)
        self.assertEqual(cards.card_name(new_path), "T-1.A1.bin")
        with mock.patch("openemux.ui.window.delete_rom"):
            self.win._delete_roms([{**self.rom, "path": new_path, "name": "Renamed"}])
        self.assertEqual(cards.card_name(new_path), "")

    def test_a_rename_the_history_cannot_follow_is_logged(self):
        with mock.patch.object(self.history, "move_rom", side_effect=OSError("read-only")):
            with self.assertLogs("openemux.core.game_data", "WARNING"):
                self.win.repath_rom_everywhere("SFC", self.rom["path"], "/elsewhere/X.sfc")


if __name__ == "__main__":
    unittest.main()
