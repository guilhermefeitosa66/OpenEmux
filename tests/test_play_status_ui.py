"""The play status in the window (issue 1171): suggestions, the menu, the
cards, the Table, Game details and the bulk editor."""

import unittest
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    from openemux.core import achievements_sync
    from openemux.core.library_view import SORT_STATUS, VIEW_MODE_LIST
    from openemux.ui.bulk_metadata_dialog import BulkMetadataDialog
    from openemux.ui.game_details import GameDetailsDialog
    from tests.test_achievements_ui import _Case as _AchievementsCase
else:  # pragma: no cover - every test here needs a display
    _AchievementsCase = unittest.TestCase


def idle(_target, *_args):
    """A runner that never runs."""


class _StatusCase(WindowCase):
    def setUp(self):
        super().setUp()
        self.meta = self.win.metadata
        self.store = self.win.game_metadata
        self.sfc = self.rom("SFC", 0)
        self.sfc2 = self.rom("SFC", 1)

    def status(self, rom):
        return self.store.value(rom["path"], "status")

    def cards(self, grid):
        return {card.rom["path"]: card for card in grid._bound.values()}


@needs_display
class SettingTheStatusTests(_StatusCase):
    def test_a_menu_pick_sets_every_game_in_one_go(self):
        with mock.patch.object(self.win, "_notify_big_picture_library") as notify:
            changed = self.win.set_play_status([self.sfc, self.sfc2], "beaten")
        self.assertEqual(sorted(changed), sorted([self.sfc["path"], self.sfc2["path"]]))
        self.assertEqual((self.status(self.sfc), self.status(self.sfc2)), ("beaten", "beaten"))
        self.assertEqual(self.store.status_record(self.sfc["path"])["by"], "user")
        notify.assert_called_once()
        # Nothing to change: nothing redrawn.
        with mock.patch.object(self.meta, "status_changed") as redraw:
            self.assertEqual(self.win.set_play_status([self.sfc], "beaten"), [])
        redraw.assert_not_called()
        self.win.set_play_status([self.sfc], "")
        self.assertEqual(self.status(self.sfc), "")

    def test_an_open_details_window_follows(self):
        with mock.patch.object(self.win, "refresh_game_details") as details:
            self.win.set_play_status([self.sfc, self.sfc2], "dropped")
        self.assertEqual(
            sorted(c.args[0] for c in details.call_args_list), sorted([self.sfc["path"], self.sfc2["path"]])
        )

    def test_a_page_sorted_by_status_is_sorted_again(self):
        self.win._apply_sort_order(SORT_STATUS)
        with mock.patch.object(self.win, "_reload_current_page") as reload:
            self.win.set_play_status([self.sfc], "playing")
        reload.assert_called_once()


@needs_display
class SuggestionTests(_StatusCase):
    def test_the_first_real_session_makes_a_game_playing(self):
        self.assertFalse(self.meta.suggest_playing(self.sfc, 30))
        self.assertTrue(self.meta.suggest_playing(self.sfc, 600))
        self.assertEqual(self.status(self.sfc), "playing")
        self.assertEqual(self.store.status_record(self.sfc["path"])["by"], "play")
        # Already Playing: nothing more.
        self.assertFalse(self.meta.suggest_playing(self.sfc, 600))
        self.assertFalse(self.meta.suggest_playing({}, 600))

    def test_never_over_a_status_the_user_chose(self):
        self.win.set_play_status([self.sfc], "dropped")
        self.assertFalse(self.meta.suggest_playing(self.sfc, 600))
        self.assertEqual(self.status(self.sfc), "dropped")

    def test_off_in_settings_nothing_is_suggested(self):
        self.config.set_play_status_suggestions(False)
        self.assertFalse(self.meta.suggest_playing(self.sfc, 600))
        awards = {self.sfc["path"]: ("mastered", "2026-01-01")}
        self.assertEqual(self.meta.apply_awards([self.sfc["path"]], awards.get), [])
        self.assertEqual(self.status(self.sfc), "")

    def test_awards_set_the_finished_statuses(self):
        awards = {
            self.sfc["path"]: ("beaten-softcore", "2026-03-03T10:00:00+00:00"),
            self.sfc2["path"]: ("event", ""),
        }
        changed = self.meta.apply_awards([self.sfc["path"], self.sfc2["path"], "/none"], awards.get)
        self.assertEqual(changed, [self.sfc["path"]])
        self.assertEqual(self.status(self.sfc), "beaten")
        self.assertEqual(self.store.status_record(self.sfc["path"])["at"], "2026-03-03T10:00:00+00:00")
        self.assertEqual(self.status(self.sfc2), "")
        # Nothing new: no redraw.
        with mock.patch.object(self.meta, "status_changed") as redraw:
            self.assertEqual(self.meta.apply_awards([self.sfc["path"]], awards.get), [])
        redraw.assert_not_called()


@needs_display
class AchievementsSuggestTests(_AchievementsCase):
    def test_a_refresh_sets_the_status_from_the_award(self):
        self.progress = {100: {"total": 3, "awarded": 3, "awarded_hardcore": 3,
                               "award": "mastered", "award_date": "2026-02-02T00:00:00+00:00"}}
        self.sign_in()
        self.assertEqual(self.ach.award_for(self.sfc["path"]), ("mastered", "2026-02-02T00:00:00+00:00"))
        self.assertEqual(self.win.game_metadata.value(self.sfc["path"], "status"), "mastered")
        self.assertEqual(self.win.game_metadata.value(self.sfc2["path"], "status"), "")

    def test_one_game_s_refresh_too_and_not_when_signed_out(self):
        self.sign_in()
        self.ach.cache.set_details(
            100, {"total": 3, "awarded": 2, "award": "beaten-hardcore", "award_date": "2026-01-01"}, now=1
        )
        self.ach._on_game_done(self.sfc["path"], True, None)
        self.assertEqual(self.win.game_metadata.value(self.sfc["path"], "status"), "beaten")
        self.store.sign_out()
        self.ach.account_changed()
        self.assertIsNone(self.ach.award_for(self.sfc["path"]))
        with mock.patch.object(self.win.metadata, "apply_awards") as apply:
            self.ach._on_refresh_done("x", object(), achievements_sync.DONE, None, False)
            self.ach._on_game_done(self.sfc["path"], False, None)
        apply.assert_not_called()


@needs_display
class CardTests(_StatusCase):
    def test_a_badge_for_the_statuses_that_have_one(self):
        grid = self.show_with_cards("SFC")
        card = self.cards(grid)[self.sfc["path"]]
        self.assertFalse(card.status_badge.get_visible())
        self.win.set_play_status([self.sfc], "playing")
        self.assertTrue(card.status_badge.get_visible())
        self.assertTrue(card.status_badge.has_css_class("status-playing"))
        self.assertEqual(card.status_badge.get_tooltip_text(), self.said("play_status.playing"))
        # Said, not only drawn (issue 915).
        with mock.patch.object(card, "update_property") as said:
            card._sync_accessible_description()
        self.assertIn(self.said("play_status.playing"), said.call_args_list[-1].args[1][0])
        self.win.set_play_status([self.sfc], "mastered")
        self.assertTrue(card.status_badge.has_css_class("status-mastered"))
        self.assertFalse(card.status_badge.has_css_class("status-playing"))
        # The screen reader hears the new status without a rebind.
        with mock.patch.object(card, "update_property") as said:
            self.win.set_play_status([self.sfc], "dropped")
        self.assertIn(self.said("play_status.dropped"), said.call_args_list[-1].args[1][0])
        # Want to play has no badge, so a backlog does not crowd the shelf.
        self.win.set_play_status([self.sfc], "want_to_play")
        self.assertFalse(card.status_badge.get_visible())

    def test_no_badge_without_a_game_or_a_metadata_store(self):
        grid = self.show_with_cards("SFC")
        card = self.cards(grid)[self.sfc["path"]]
        self.win.set_play_status([self.sfc], "playing")
        with mock.patch.object(card.ctx, "metadata_value", None):
            self.assertEqual(card._status_now(), "")
        with mock.patch.object(type(card), "rom", new_callable=mock.PropertyMock, return_value=None):
            card.sync_columns()  # nothing bound: nothing to fill
            self.assertEqual(card._status_now(), "")

    def test_the_badge_steps_aside_for_the_resume_badge(self):
        grid = self.show_with_cards("SFC")
        card = self.cards(grid)[self.sfc["path"]]
        self.win.set_play_status([self.sfc], "beaten")
        self.assertEqual(card.status_badge.get_margin_start(), 6)
        card.resume_badge.set_visible(True)
        card._place_status_badge()
        self.assertEqual(card.status_badge.get_margin_start(), 34)

    def test_the_table_column_names_the_status(self):
        self.store.set_fields(self.sfc["path"], {"status": "completed"})
        self.config.set_table_columns(["status"])
        self.win._apply_view_mode(VIEW_MODE_LIST)
        self.win._reload_current_page()
        grid = self.show_with_cards("SFC")
        cards = self.cards(grid)
        card = cards[self.sfc["path"]]
        self.assertEqual(dict(card.column_labels)["status"].get_label(), self.said("play_status.completed"))
        self.assertEqual(dict(cards[self.sfc2["path"]].column_labels)["status"].get_label(), "")
        # A row has no badge: the column says it.
        self.assertFalse(card.status_badge.get_visible())


@needs_display
class GameDetailsTests(_StatusCase):
    def dialog(self, tab="personal"):
        dialog = GameDetailsDialog(self.win, self.sfc, tab=tab, lookup_runner=idle, render_runner=idle)
        self.addCleanup(dialog.force_close)
        return dialog

    def test_the_status_row_is_an_edit_saved_as_the_user_s(self):
        dialog = self.dialog()
        self.assertEqual(dialog.status_row.status, "")
        self.assertFalse(dialog.status_label.get_visible())
        dialog.status_row.set_status("dropped")
        self.assertTrue(dialog.is_dirty())
        dialog.save()
        self.assertEqual(self.status(self.sfc), "dropped")
        self.assertEqual(self.store.status_record(self.sfc["path"])["by"], "user")
        self.assertTrue(dialog.status_label.get_visible())
        self.assertIn(self.said("play_status.dropped"), dialog.status_label.get_label())
        self.assertRegex(dialog.status_label.get_label(), r"\d\d/\d\d/\d{4}")
        # Revert puts the stored one back.
        dialog.status_row.set_status("playing")
        dialog.revert()
        self.assertEqual(dialog.status_row.status, "dropped")

    def test_the_summary_without_a_date(self):
        self.store.set_fields(self.sfc["path"], {"status": "beaten"})
        self.store._entries[self.sfc["path"]].pop("_status")
        dialog = self.dialog(tab="summary")
        self.assertEqual(dialog.status_label.get_label(), self.said("play_status.beaten"))

    def test_an_award_ahead_of_the_status_is_offered(self):
        self.store.set_fields(self.sfc["path"], {"status": "playing"})
        with mock.patch.object(self.win.achievements, "award_for", return_value=("completed", "2026-04-05T01:02:03")):
            dialog = self.dialog()
            row = dialog.status_offer_row
            self.assertTrue(row.get_visible())
            self.assertEqual(
                row.get_title(), self.said("details.status.offer", status=self.said("play_status.completed"))
            )
            self.assertEqual(row.get_subtitle(), "05/04/2026")
            # The icon is the offered status's, not always the trophy.
            self.assertEqual(row.icon.get_icon_name(), "emblem-ok-symbolic")
            row.use_button.emit("clicked")
            self.assertEqual(dialog.status_row.status, "completed")
            self.assertFalse(row.get_visible())
            self.assertTrue(dialog.is_dirty())

    def test_a_date_that_is_not_one_is_shown_as_it_is(self):
        from openemux.ui.game_details_form import status_date

        self.assertEqual(status_date("2026-03-03T21:28:49+00:00"), "03/03/2026")
        self.assertEqual(status_date("someday"), "someday")
        self.assertEqual(status_date(None), "")

    def test_no_offer_without_an_award_or_behind_the_status(self):
        self.store.set_fields(self.sfc["path"], {"status": "mastered"})
        dialog = self.dialog()
        self.assertFalse(dialog.status_offer_row.get_visible())
        with mock.patch.object(self.win.achievements, "award_for", return_value=("beaten-softcore", "")):
            dialog.sync_status_offer()
        self.assertFalse(dialog.status_offer_row.get_visible())

    def test_an_outside_change_shows_in_the_row(self):
        dialog = self.dialog()
        dialog.rating_row.set_rating("4")  # an edit of the user's pending
        self.store.set_fields(self.sfc["path"], {"status": "beaten"})
        dialog.reload()
        self.assertEqual(dialog.status_row.status, "beaten")


@needs_display
class BulkEditorTests(_StatusCase):
    def test_the_status_row_sets_every_game(self):
        self.store.set_fields(self.sfc["path"], {"status": "playing"})
        dialog = BulkMetadataDialog(self.win, [self.sfc, self.sfc2], lookup_runner=idle)
        self.addCleanup(dialog.force_close)
        row = dialog.rows["status"]
        self.assertEqual(row.get_text(), "")
        row.set_text("beaten")
        self.assertEqual(dialog.edit.field_state("status"), "set")
        self.assertEqual(
            dialog._change_text("status", "playing", "beaten"),
            self.said(
                "bulk_metadata.change",
                field=self.said("metadata.field.status"),
                old=self.said("play_status.playing"),
                new=self.said("play_status.beaten"),
            ),
        )
        self.assertEqual(
            dialog._change_text("status", "", "beaten"),
            self.said(
                "bulk_metadata.change",
                field=self.said("metadata.field.status"),
                old=self.said("bulk_metadata.empty_value"),
                new=self.said("play_status.beaten"),
            ),
        )
        self.meta.apply_bulk(dialog.edit)
        self.assertEqual((self.status(self.sfc), self.status(self.sfc2)), ("beaten", "beaten"))


if __name__ == "__main__":
    unittest.main()
