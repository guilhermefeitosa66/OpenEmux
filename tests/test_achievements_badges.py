"""Which badges the game details show side by side (issue 1040)."""

import unittest

from openemux.ui.library_achievements import compact_badges, unlocked_at


def _item(title, earned="", hardcore=""):
    return {"title": title, "earned": earned, "earned_hardcore": hardcore}


class CompactBadgesTests(unittest.TestCase):
    def test_latest_unlocks_first_then_locked_in_the_sets_order(self):
        items = [
            _item("Locked A"),
            _item("Old", earned="2026-01-01 10:00:00"),
            _item("Locked B"),
            _item("New", earned="2026-03-01 10:00:00"),
            _item("Hardcore", earned="2026-01-01 09:00:00", hardcore="2026-02-01 10:00:00"),
        ]
        self.assertEqual(
            [item["title"] for item in compact_badges(items, 10)],
            ["New", "Hardcore", "Old", "Locked A", "Locked B"],
        )

    def test_the_limit_cuts_the_row(self):
        items = [_item(str(n)) for n in range(9)]
        self.assertEqual([item["title"] for item in compact_badges(items, 6)], list("012345"))
        self.assertEqual(compact_badges(items, -1), [])

    def test_unlocks_of_the_same_moment_keep_the_sets_order(self):
        items = [_item("A", earned="2026-01-01"), _item("B", earned="2026-01-01")]
        self.assertEqual([item["title"] for item in compact_badges(items, 6)], ["A", "B"])

    def test_unlocked_at_prefers_the_hardcore_date(self):
        self.assertEqual(unlocked_at(_item("x", earned="1", hardcore="2")), "2")
        self.assertEqual(unlocked_at(_item("x", earned="1")), "1")
        self.assertIsNone(unlocked_at(_item("x")))
        self.assertIsNone(unlocked_at({}))


if __name__ == "__main__":
    unittest.main()
