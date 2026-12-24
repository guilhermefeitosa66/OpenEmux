"""The Trophy Case's list (issue 1476)."""

import unittest
from datetime import date

from openemux.core import trophy_case
from openemux.core.trophy_case import COMPLETED, MASTERED, Trophy, collect, parse_date, trophy_for


def rom(name, console="SFC"):
    return {"name": name, "path": f"/roms/{console}/{name}.sfc", "console": console}


class ParseDateTests(unittest.TestCase):
    def test_both_spellings(self):
        self.assertEqual(parse_date("2026-12-03"), date(2026, 12, 3))
        self.assertEqual(parse_date("2026-12-03T10:20:30+00:00"), date(2026, 12, 3))
        self.assertEqual(parse_date("2026-12-03T10:20:30Z"), date(2026, 12, 3))
        self.assertEqual(parse_date("2026-12-03 bogus"), date(2026, 12, 3))

    def test_nothing_usable(self):
        self.assertIsNone(parse_date(""))
        self.assertIsNone(parse_date(None))
        self.assertIsNone(parse_date("yesterday"))


class TrophyForTests(unittest.TestCase):
    def setUp(self):
        self.rom = rom("Game")

    def test_no_trophy(self):
        self.assertIsNone(trophy_for(self.rom, "", None, None))
        self.assertIsNone(trophy_for(self.rom, "playing", {"by": "user", "at": "2026-01-01"}, None))
        self.assertIsNone(trophy_for(self.rom, "beaten", None, ("beaten-hardcore", "2026-01-01")))

    def test_from_the_status(self):
        trophy = trophy_for(self.rom, "completed", {"by": "user", "at": "2026-02-03"}, None)
        self.assertEqual(trophy, Trophy(self.rom, COMPLETED, False, date(2026, 2, 3)))
        # No record: no date.
        self.assertEqual(trophy_for(self.rom, "mastered", None, None).date, None)

    def test_a_status_set_by_retroachievements_is_marked(self):
        trophy = trophy_for(self.rom, "mastered", {"by": "retroachievements", "at": "2026-02-03T01:00:00+00:00"}, None)
        self.assertTrue(trophy.retroachievements)
        self.assertEqual(trophy.date, date(2026, 2, 3))

    def test_the_award_over_a_status_the_user_chose(self):
        # Playing stays the status; the award puts it in the case.
        trophy = trophy_for(self.rom, "playing", {"by": "user", "at": "2026-01-01"}, ("mastered", "2026-05-06T00:00:00+00:00"))
        self.assertEqual(trophy, Trophy(self.rom, MASTERED, True, date(2026, 5, 6)))
        # The same tier: the award's mark and date.
        trophy = trophy_for(self.rom, "completed", {"by": "user", "at": "2026-01-01"}, ("completed", "2026-05-06"))
        self.assertEqual(trophy, Trophy(self.rom, COMPLETED, True, date(2026, 5, 6)))

    def test_mastered_wins(self):
        trophy = trophy_for(self.rom, "completed", {"by": "user", "at": "2026-01-01"}, ("mastered", "2026-05-06"))
        self.assertEqual(trophy.tier, MASTERED)
        # A Mastered status over a Completed award: the status, unmarked.
        trophy = trophy_for(self.rom, "mastered", {"by": "user", "at": "2026-01-01"}, ("completed", "2026-05-06"))
        self.assertEqual(trophy, Trophy(self.rom, MASTERED, False, date(2026, 1, 1)))


class CollectTests(unittest.TestCase):
    def run_collect(self, roms, statuses=None, records=None, awards=None, games=None):
        statuses, records, awards, games = statuses or {}, records or {}, awards or {}, games or {}
        return collect(
            roms,
            lambda p: statuses.get(p, ""),
            lambda p: records.get(p),
            lambda p: awards.get(p),
            lambda p: games.get(p),
        )

    def test_two_groups_newest_first(self):
        a, b, c, d, e = rom("A"), rom("B"), rom("C"), rom("D"), rom("E", "MD")
        groups = self.run_collect(
            [a, b, c, d, e, rom("F")],
            statuses={a["path"]: "mastered", b["path"]: "mastered", c["path"]: "completed", d["path"]: "completed"},
            records={
                a["path"]: {"by": "user", "at": "2026-01-01"},
                b["path"]: {"by": "user", "at": "2026-03-01"},
                c["path"]: {"by": "user", "at": "2026-02-01"},
            },
            awards={e["path"]: ("completed", "2026-04-01T00:00:00+00:00")},
        )
        self.assertEqual(list(groups), [MASTERED, COMPLETED])
        self.assertEqual([t.rom["name"] for t in groups[MASTERED]], ["B", "A"])
        # D has no date: last.
        self.assertEqual([t.rom["name"] for t in groups[COMPLETED]], ["E", "C", "D"])

    def test_no_date_by_title(self):
        groups = self.run_collect(
            [rom("b"), rom("A"), {"path": "/roms/z.sfc"}],
            statuses={"/roms/SFC/b.sfc": "mastered", "/roms/SFC/A.sfc": "mastered", "/roms/z.sfc": "mastered"},
        )
        self.assertEqual([t.rom.get("name") for t in groups[MASTERED]], ["A", "b", None])
        self.assertEqual(groups[COMPLETED], [])

    def test_two_files_of_one_game_show_once(self):
        usa, eur, jpn = rom("Game (USA)"), rom("Game (Europe)"), rom("Game (Japan)")
        award = ("mastered", "2026-05-06")
        groups = self.run_collect(
            [usa, eur, jpn],
            statuses={jpn["path"]: "completed"},
            awards={usa["path"]: award, eur["path"]: award},
            games={usa["path"]: 9, eur["path"]: 9, jpn["path"]: 9},
        )
        # Same tier and date: the first by title.
        self.assertEqual([t.rom["name"] for t in groups[MASTERED]], ["Game (Europe)"])
        self.assertEqual(groups[COMPLETED], [])

    def test_the_better_file_is_kept(self):
        one, two = rom("One"), rom("Two")
        groups = self.run_collect(
            [one, two],
            statuses={one["path"]: "completed", two["path"]: "completed"},
            records={one["path"]: {"by": "user", "at": "2026-01-01"}, two["path"]: {"by": "user", "at": "2026-02-01"}},
            games={one["path"]: 4, two["path"]: 4},
        )
        self.assertEqual([t.rom["name"] for t in groups[COMPLETED]], ["Two"])
        # In the other order too.
        groups = self.run_collect(
            [two, one],
            statuses={one["path"]: "completed", two["path"]: "completed"},
            records={one["path"]: {"by": "user", "at": "2026-01-01"}, two["path"]: {"by": "user", "at": "2026-02-01"}},
            games={one["path"]: 4, two["path"]: 4},
        )
        self.assertEqual([t.rom["name"] for t in groups[COMPLETED]], ["Two"])

    def test_nothing(self):
        self.assertEqual(self.run_collect(None), {MASTERED: [], COMPLETED: []})
        self.assertEqual(trophy_case.TIERS, (MASTERED, COMPLETED))


if __name__ == "__main__":
    unittest.main()
