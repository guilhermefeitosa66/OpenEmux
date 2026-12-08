"""The play status rules (issue 1171)."""

import unittest

from openemux.core import play_status as ps


class StatusSetTests(unittest.TestCase):
    def test_the_set_and_its_order(self):
        self.assertEqual(
            ps.STATUSES,
            ("want_to_play", "playing", "beaten", "completed", "mastered", "dropped"),
        )
        self.assertEqual(set(ps.ICONS), set(ps.STATUSES))
        self.assertTrue(set(ps.BADGED) <= set(ps.STATUSES))
        self.assertNotIn(ps.WANT_TO_PLAY, ps.BADGED)

    def test_clean_keeps_known_ids_only(self):
        self.assertEqual(ps.clean(" Beaten "), "beaten")
        self.assertEqual(ps.clean("finished"), "")
        self.assertEqual(ps.clean(None), "")
        self.assertEqual(ps.clean(3), "")

    def test_label_key(self):
        self.assertEqual(ps.label_key("dropped"), "play_status.dropped")
        self.assertEqual(ps.label_key(""), "play_status.none")
        self.assertEqual(ps.label_key("nonsense"), "play_status.none")

    def test_sort_key_puts_playing_first_and_dropped_last(self):
        keys = {status: ps.sort_key(status) for status in ps.STATUSES + ("",)}
        self.assertEqual(min(keys, key=keys.get), "playing")
        self.assertEqual(max(keys, key=keys.get), "dropped")
        self.assertLess(keys["want_to_play"], keys[""])
        self.assertLess(keys[""], keys["beaten"])
        self.assertEqual(ps.sort_key("junk"), keys[""])


class AwardTests(unittest.TestCase):
    def test_every_award_kind_maps_to_a_status(self):
        self.assertEqual(ps.award_status("beaten-softcore"), "beaten")
        self.assertEqual(ps.award_status("beaten-hardcore"), "beaten")
        self.assertEqual(ps.award_status("completed"), "completed")
        self.assertEqual(ps.award_status("mastered"), "mastered")
        self.assertEqual(ps.award_status(None), "")
        self.assertEqual(ps.award_status("event"), "")


class SessionTests(unittest.TestCase):
    def test_a_minute_counts(self):
        self.assertTrue(ps.session_counts(60))
        self.assertTrue(ps.session_counts(3600.5))
        self.assertFalse(ps.session_counts(59.9))
        self.assertFalse(ps.session_counts(None))
        self.assertFalse(ps.session_counts("soon"))


class SuggestionTests(unittest.TestCase):
    def test_an_empty_status_takes_any_step_of_the_progress(self):
        for status in ps.PROGRESS:
            self.assertTrue(ps.may_suggest("", None, status))

    def test_only_progress_statuses_are_suggested(self):
        self.assertFalse(ps.may_suggest("", None, "dropped"))
        self.assertFalse(ps.may_suggest("", None, "want_to_play"))
        self.assertFalse(ps.may_suggest("", None, ""))

    def test_a_suggested_status_moves_forward_only(self):
        self.assertTrue(ps.may_suggest("playing", ps.BY_PLAY, "beaten"))
        self.assertTrue(ps.may_suggest("beaten", ps.BY_ACHIEVEMENTS, "mastered"))
        self.assertFalse(ps.may_suggest("mastered", ps.BY_ACHIEVEMENTS, "beaten"))
        self.assertFalse(ps.may_suggest("beaten", ps.BY_ACHIEVEMENTS, "beaten"))

    def test_a_status_the_user_chose_is_never_replaced(self):
        self.assertFalse(ps.may_suggest("playing", ps.BY_USER, "mastered"))
        self.assertFalse(ps.may_suggest("dropped", ps.BY_USER, "beaten"))
        # No record at all (a hand-edited file): treated as the user's.
        self.assertFalse(ps.may_suggest("playing", None, "beaten"))


class OfferTests(unittest.TestCase):
    def test_offered_when_the_award_is_ahead(self):
        self.assertTrue(ps.offers("", "beaten"))
        self.assertTrue(ps.offers("playing", "completed"))
        self.assertTrue(ps.offers("dropped", "beaten"))
        self.assertTrue(ps.offers("want_to_play", "mastered"))

    def test_not_offered_when_the_status_is_there_or_beyond(self):
        self.assertFalse(ps.offers("beaten", "beaten"))
        self.assertFalse(ps.offers("mastered", "completed"))
        self.assertFalse(ps.offers("playing", ""))
        self.assertFalse(ps.offers("playing", "dropped"))


if __name__ == "__main__":
    unittest.main()
