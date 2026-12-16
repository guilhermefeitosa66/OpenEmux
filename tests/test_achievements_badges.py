"""Which badges the game details show side by side (issues 1040, 1072)."""

import unittest

from openemux.core.achievements_order import unlocked_at
from openemux.ui.library_achievements import compact_badges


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


class BadgeSlotsTests(unittest.TestCase):
    """Issue 1072: the details' badge row fills its width with whole badges."""

    def setUp(self):
        from openemux.ui.achievements_section import badge_slots

        self.slots = badge_slots

    def test_a_full_row_runs_edge_to_edge(self):
        # 524 px: ten 44 px badges with at least 6 px between them.
        slots = self.slots(524, 14, size=44, gap=6)
        self.assertEqual(len(slots), 10)
        self.assertEqual(slots[0], 0)
        self.assertEqual(slots[-1] + 44, 524)
        gaps = [b - a - 44 for a, b in zip(slots, slots[1:])]
        self.assertGreaterEqual(min(gaps), 6)
        self.assertLessEqual(max(gaps) - min(gaps), 1)

    def test_a_narrower_row_holds_fewer(self):
        slots = self.slots(300, 10, size=44, gap=6)
        self.assertEqual(len(slots), 6)
        self.assertEqual(slots[-1] + 44, 300)

    def test_fewer_badges_than_room_stay_side_by_side(self):
        self.assertEqual(self.slots(524, 3, size=44, gap=6), [0, 50, 100])

    def test_room_for_one(self):
        self.assertEqual(self.slots(60, 5, size=44, gap=6), [0])

    def test_no_room_or_no_badges_shows_none(self):
        self.assertEqual(self.slots(40, 5, size=44, gap=6), [])
        self.assertEqual(self.slots(524, 0, size=44, gap=6), [])
