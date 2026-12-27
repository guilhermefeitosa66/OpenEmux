"""The order of a game's achievements and how rare each is (issue 1380)."""

import unittest

from openemux.core import achievements_order as order
from openemux.core.achievements_order import RAREST, RECENT, SET


def _item(title, earned="", hardcore="", by=None, by_hardcore=None):
    item = {"title": title, "earned": earned, "earned_hardcore": hardcore}
    if by is not None:
        item["awarded_by"] = by
    if by_hardcore is not None:
        item["awarded_by_hardcore"] = by_hardcore
    return item


def _titles(items):
    return [item["title"] for item in items]


DETAIL = {"players": 200, "players_hardcore": 50}


class OrderTests(unittest.TestCase):
    def setUp(self):
        self.items = [
            _item("Locked A", by=100, by_hardcore=10),
            _item("Old", earned="2026-01-01 10:00:00", by=150, by_hardcore=40),
            _item("Locked B", by=2, by_hardcore=30),
            _item("New", earned="2026-03-01 10:00:00", by=60, by_hardcore=5),
        ]

    def test_recent_puts_the_newest_unlock_first_then_locked_in_set_order(self):
        self.assertEqual(_titles(order.ordered(self.items, RECENT)), ["New", "Old", "Locked A", "Locked B"])

    def test_set_order_is_the_lists_own(self):
        self.assertEqual(_titles(order.ordered(self.items, SET)), _titles(self.items))

    def test_rarest_first_counts_every_player(self):
        self.assertEqual(
            _titles(order.ordered(self.items, RAREST, DETAIL)), ["Locked B", "New", "Locked A", "Old"]
        )

    def test_rarest_first_in_hardcore_counts_hardcore_players(self):
        self.assertEqual(
            _titles(order.ordered(self.items, RAREST, DETAIL, hardcore=True)),
            ["New", "Locked A", "Locked B", "Old"],
        )

    def test_rarest_first_without_counts_keeps_the_set_order(self):
        items = [_item("A"), _item("B", by=1), _item("C")]
        self.assertEqual(_titles(order.ordered(items, RAREST, DETAIL)), ["B", "A", "C"])
        self.assertEqual(_titles(order.ordered(items, RAREST)), ["A", "B", "C"])

    def test_an_unknown_order_is_the_default(self):
        self.assertEqual(order.ordered(self.items, "nope"), order.ordered(self.items, RECENT))
        self.assertEqual(order.normalize_order("nope"), RECENT)
        self.assertEqual(order.normalize_order(None), RECENT)
        for name in order.ORDERS:
            self.assertEqual(order.normalize_order(name), name)

    def test_the_input_is_left_alone(self):
        before = list(self.items)
        order.ordered(self.items, RAREST, DETAIL)
        self.assertEqual(self.items, before)


class RateTests(unittest.TestCase):
    def test_the_share_of_players(self):
        self.assertEqual(order.unlock_rate(_item("x", by=50, by_hardcore=5), DETAIL), 0.25)
        self.assertEqual(order.unlock_rate(_item("x", by=50, by_hardcore=5), DETAIL, hardcore=True), 0.1)

    def test_never_above_everyone(self):
        self.assertEqual(order.unlock_rate(_item("x", by=500), DETAIL), 1.0)

    def test_no_rate_without_the_counts(self):
        self.assertIsNone(order.unlock_rate(_item("x"), DETAIL))
        self.assertIsNone(order.unlock_rate(_item("x", by=5), {}))
        self.assertIsNone(order.unlock_rate(_item("x", by=5), None))
        self.assertIsNone(order.unlock_rate(_item("x", by=5), {"players": "junk"}))
        self.assertIsNone(order.unlock_rate(_item("x", by=5), {"players": -3}))
        self.assertIsNone(order.unlock_rate(None, DETAIL))

    def test_an_odd_count_is_nobody(self):
        self.assertEqual(order.unlock_rate(_item("x", by="junk"), DETAIL), 0.0)

    def test_the_percent_a_row_shows(self):
        self.assertEqual(order.rate_percent(0.0), "0")
        self.assertEqual(order.rate_percent(0.0001), "0.1")
        self.assertEqual(order.rate_percent(0.004), "0.4")
        self.assertEqual(order.rate_percent(0.01), "1")
        self.assertEqual(order.rate_percent(0.256), "26")
        self.assertEqual(order.rate_percent(1.0), "100")


class RareTests(unittest.TestCase):
    """Below 10% of players, as the row shows it (issue 1480)."""

    def test_below_the_limit_is_rare(self):
        self.assertTrue(order.is_rare(0.094))
        self.assertTrue(order.is_rare(0.004))
        self.assertTrue(order.is_rare(0.0))

    def test_a_row_that_shows_ten_is_not_rare(self):
        self.assertFalse(order.is_rare(0.096))
        self.assertFalse(order.is_rare(0.10))
        self.assertFalse(order.is_rare(0.84))

    def test_no_rate_is_not_rare(self):
        self.assertFalse(order.is_rare(None))


if __name__ == "__main__":
    unittest.main()
