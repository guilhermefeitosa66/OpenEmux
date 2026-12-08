"""Guessing the RetroAchievements game of an unrecognized file (issue 1172)."""

import unittest
from unittest import mock

from openemux.core import achievements_match as match


class CleanTitleTests(unittest.TestCase):
    def test_two_spellings_of_one_title_meet(self):
        self.assertEqual(
            match.clean_title("Legend of Zelda, The - A Link to the Past (USA) [!]"),
            match.clean_title("The Legend of Zelda: A Link to the Past"),
        )
        self.assertEqual(match.clean_title("Pokémon_Blue  Version (UE) [S]"), "pokemon blue version")
        self.assertEqual(match.clean_title("Legend of Zelda, The"), "the legend of zelda")

    def test_the_inside_a_word_stays(self):
        self.assertEqual(match.clean_title("Hello, Theodore"), "hello theodore")

    def test_plain_title(self):
        self.assertEqual(match.plain_title("Sonic_The Hedgehog (USA) [!]"), "Sonic The Hedgehog")
        self.assertEqual(match.plain_title(None), "")

    def test_nothing(self):
        self.assertEqual(match.clean_title(None), "")
        self.assertEqual(match.clean_title("(USA)"), "")


class CandidateTests(unittest.TestCase):
    TITLES = {
        1: "Sonic the Hedgehog",
        2: "~Hack~ Sonic the Hedgehog",
        3: "Pokémon Red Version | Pokémon Blue Version",
        4: "Sonic the Hedgehog [Subset - Bonus]",
        5: "~Prototype~ Sonic the Hedgehog",
        6: "Tetris",
        7: "Tetris",
    }

    def test_one_match(self):
        self.assertEqual(match.candidates(["Sonic The Hedgehog (Europe) (Rev 1)"], self.TITLES), [1])

    def test_a_title_naming_several_versions(self):
        self.assertEqual(match.candidates(["Pokemon - Blue Version (UE) [S][!]"], self.TITLES), [3])

    def test_a_tagged_title_needs_the_file_to_say_so(self):
        self.assertEqual(match.candidates(["Sonic the Hedgehog (Hack)"], self.TITLES), [1, 2])
        self.assertEqual(match.candidates(["Sonic the Hedgehog (Proto)"], self.TITLES), [1, 5])

    def test_several_matches_are_for_the_user_to_pick(self):
        self.assertEqual(match.candidates(["Tetris (World)"], self.TITLES), [6, 7])

    def test_the_first_name_that_matches_wins(self):
        self.assertEqual(match.candidates(["", "Unknown thing", "Tetris"], self.TITLES), [6, 7])
        self.assertEqual(match.candidates(["Sonic", "Nothing"], self.TITLES), [])

    def test_matching_can_be_switched_off(self):
        with mock.patch.object(match, "MATCH_BY_TITLE", False):
            self.assertEqual(match.candidates(["Tetris"], self.TITLES), [])


class SearchTests(unittest.TestCase):
    TITLES = {1: "Sonic the Hedgehog", 2: "~Hack~ Sonic Chaos", 3: "Tetris", 4: "Sonic 3D Blast"}

    def test_every_word(self):
        self.assertEqual(match.search(self.TITLES, "sonic"), [(2, "~Hack~ Sonic Chaos"), (4, "Sonic 3D Blast"),
                                                               (1, "Sonic the Hedgehog")])
        self.assertEqual(match.search(self.TITLES, "hack sonic"), [(2, "~Hack~ Sonic Chaos")])
        self.assertEqual(match.search(self.TITLES, "zelda"), [])

    def test_empty_lists_the_first(self):
        self.assertEqual(len(match.search(self.TITLES, "", limit=2)), 2)


class VersionTests(unittest.TestCase):
    def test_file_tags(self):
        self.assertEqual(match.file_tags("Sonic (USA, Europe) (Rev 1) [!]"), {"usa", "europe", "rev 1", "!"})
        self.assertEqual(match.file_tags("Sonic () (Japan)"), {"japan"})
        self.assertEqual(match.file_tags(None), set())

    def test_the_closest_first(self):
        versions = [
            {"name": "Sonic (Japan).md"},
            {"name": "Sonic (USA, Europe).md"},
            {"name": "Sonic (USA, Europe) (Ru) (NewGame).md"},
            {"name": "Sonic (Europe) (Rev 1).md"},
            {},
        ]
        ranked = match.rank_versions("Sonic (Europe) (Rev 1) [h].md", versions)
        self.assertEqual([v.get("name") for v in ranked][:3], [
            "Sonic (Europe) (Rev 1).md",
            "Sonic (USA, Europe).md",
            "Sonic (USA, Europe) (Ru) (NewGame).md",
        ])


class TimeTests(unittest.TestCase):
    def test_parts(self):
        self.assertEqual(match.time_parts(17878), ("hours", 5))
        self.assertEqual(match.time_parts(3600), ("hours", 1))
        self.assertEqual(match.time_parts(2700), ("minutes", 45))
        # Rounded to the minute first: never "60 min".
        self.assertEqual(match.time_parts(3590), ("hours", 1))
        self.assertEqual(match.time_parts(3569), ("minutes", 59))
        self.assertEqual(match.time_parts(10), ("minutes", 1))
        self.assertIsNone(match.time_parts(0))
        self.assertIsNone(match.time_parts(None))
        self.assertIsNone(match.time_parts("x"))


if __name__ == "__main__":
    unittest.main()
