"""Smart playlists: rules that pick games from the library (issue 1170)."""

import tempfile
import time
import unittest
from collections import namedtuple
from pathlib import Path
from unittest import mock

from openemux.core import smart_collections as smart

DAY = smart.DAY_SECONDS
NOW = 1_800_000_000.0

Progress = namedtuple("Progress", "game_id total awarded awarded_hardcore")


def rom(name, console="SFC", added=None):
    entry = {"name": name, "console": console, "path": f"/roms/{console}/{name}.rom"}
    if added is not None:
        entry["added"] = added
    return entry


class FakeHistory:
    def __init__(self, entries):
        self.entries = entries

    def last_played(self, path):
        return self.entries.get(path, (0.0, 0, 0.0))[0]

    def play_count(self, path):
        return self.entries.get(path, (0.0, 0, 0.0))[1]

    def play_seconds(self, path):
        return self.entries.get(path, (0.0, 0, 0.0))[2]


class FakeMetadata:
    def __init__(self, fields):
        self.fields = fields

    def get(self, path):
        return dict(self.fields.get(path, {}))

    def value(self, path, field):
        return self.fields.get(path, {}).get(field, "")


ZELDA = rom("Zelda", added=NOW - 2 * DAY)
MARIO = rom("Mario", "FC", added=NOW - 400 * DAY)
POKEMON = rom("Pokemon", "GBA")
HACK = rom("Hack", "SFC", added=NOW - 10 * DAY)
LIBRARY = [ZELDA, MARIO, POKEMON, HACK]


def names(roms):
    return [entry["name"] for entry in roms]


class SmartCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        states = Path(self.tmp.name) / "SFC"
        states.mkdir()
        (states / "Zelda.state1").write_text("x")
        self.history = FakeHistory({
            ZELDA["path"]: (NOW - DAY, 5, 3600.0),
            MARIO["path"]: (NOW - 300 * DAY, 2, 600.0),
        })
        self.metadata = FakeMetadata({
            ZELDA["path"]: {
                "title": "The Legend of Zelda", "genre": "Action RPG", "players": "1",
                "release_date": "1991-11-21", "rating": "5", "region": "USA",
            },
            MARIO["path"]: {"genre": "Platform", "players": "1-2", "release_date": "1985", "rating": "4"},
            POKEMON["path"]: {"genre": "RPG", "players": "1-4", "rating": "3"},
            HACK["path"]: {"genre": "action rpg", "rom_hack": "1"},
        })
        self.progress = {
            ZELDA["path"]: Progress(1, 40, 10, 20),
            MARIO["path"]: Progress(2, 0, 0, 0),
        }
        self.facts = self.make_facts()

    def make_facts(self, achievements=True, **overrides):
        options = dict(
            favorites=[ZELDA["path"], POKEMON["path"]],
            states_dir_for=lambda console: str(Path(self.tmp.name) / console) if console == "SFC" else None,
            has_artwork=lambda entry: entry["name"] != "Hack",
            history=self.history,
            metadata=self.metadata,
            achievement_progress=self.progress.get if achievements else None,
            core_for=lambda path: "snes9x_libretro.so" if path == HACK["path"] else "",
            collections={"best": [ZELDA["path"], MARIO["path"]], "other": [POKEMON["path"]]},
            dump_status={ZELDA["path"]: "verified", HACK["path"]: "unknown", MARIO["path"]: None}.get,
            now=NOW,
        )
        options.update(overrides)
        return smart.SmartFacts(**options)

    def pick(self, *rules, match=smart.MATCH_ALL, facts=None, limit=None):
        definition = {"match": match, "rules": list(rules)}
        if limit is not None:
            definition["limit"] = limit
        return names(smart.evaluate(LIBRARY, definition, facts or self.facts))


class TextRules(SmartCase):
    def test_contains_and_is_fold_case_and_accents(self):
        self.assertEqual(self.pick({"field": "genre", "op": "contains", "value": "RPG"}), ["Zelda", "Pokemon", "Hack"])
        self.assertEqual(self.pick({"field": "genre", "op": "is", "value": "Áction rpg"}), ["Zelda", "Hack"])

    def test_negations_skip_an_empty_field(self):
        self.assertEqual(self.pick({"field": "genre", "op": "not_contains", "value": "rpg"}), ["Mario"])
        self.assertEqual(self.pick({"field": "region", "op": "is_not", "value": "Japan"}), ["Zelda"])

    def test_empty_and_not_empty(self):
        self.assertEqual(self.pick({"field": "region", "op": "empty"}), ["Mario", "Pokemon", "Hack"])
        self.assertEqual(self.pick({"field": "region", "op": "not_empty"}), ["Zelda"])

    def test_title_reads_the_display_title_else_the_file_name(self):
        self.assertEqual(self.pick({"field": "title", "op": "contains", "value": "legend"}), ["Zelda"])
        self.assertEqual(self.pick({"field": "title", "op": "is", "value": "mario"}), ["Mario"])


class NumberRules(SmartCase):
    def test_players_counts_the_highest_number(self):
        self.assertEqual(self.pick({"field": "players", "op": "at_least", "value": 2}), ["Mario", "Pokemon"])
        self.assertEqual(self.pick({"field": "players", "op": "at_most", "value": 2}), ["Zelda", "Mario"])

    def test_year_is_the_first_four_digits(self):
        self.assertEqual(self.pick({"field": "year", "op": "between", "value": [1990, 1980]}), ["Mario"])
        self.assertEqual(self.pick({"field": "year", "op": "is", "value": 1991}), ["Zelda"])
        self.assertEqual(self.pick({"field": "year", "op": "is_not", "value": 1991}), ["Mario"])

    def test_rating_and_unrated(self):
        self.assertEqual(self.pick({"field": "rating", "op": "at_least", "value": 4}), ["Zelda", "Mario"])
        self.assertEqual(self.pick({"field": "rating", "op": "empty"}), ["Hack"])
        self.assertEqual(self.pick({"field": "rating", "op": "not_empty"}), ["Zelda", "Mario", "Pokemon"])

    def test_play_count_and_time(self):
        self.assertEqual(self.pick({"field": "play_count", "op": "is", "value": 0}), ["Pokemon", "Hack"])
        self.assertEqual(self.pick({"field": "play_time", "op": "at_least", "value": 60}), ["Zelda"])

    def test_achievement_progress_takes_the_better_of_the_two_modes(self):
        self.assertEqual(self.pick({"field": "achievement_progress", "op": "is", "value": 50}), ["Zelda"])
        # A set with no achievements counted reads as no progress.
        self.assertEqual(self.pick({"field": "achievement_progress", "op": "empty"}), ["Mario", "Pokemon", "Hack"])


class DateRules(SmartCase):
    def test_last_played_in_and_not_in_the_last(self):
        self.assertEqual(self.pick({"field": "last_played", "op": "in_last", "value": 1, "unit": "weeks"}), ["Zelda"])
        # Never played is "not played in the last six months" too.
        self.assertEqual(
            self.pick({"field": "last_played", "op": "not_in_last", "value": 6, "unit": "months"}),
            ["Mario", "Pokemon", "Hack"],
        )

    def test_never(self):
        self.assertEqual(self.pick({"field": "last_played", "op": "never"}), ["Pokemon", "Hack"])

    def test_before_and_after_a_day(self):
        day = time.strftime("%Y-%m-%d", time.localtime(NOW - 5 * DAY))
        self.assertEqual(self.pick({"field": "date_added", "op": "before", "value": day}), ["Mario", "Hack"])
        self.assertEqual(self.pick({"field": "date_added", "op": "after", "value": day}), ["Zelda"])

    def test_date_added_in_the_last_days(self):
        self.assertEqual(self.pick({"field": "date_added", "op": "in_last", "value": 30, "unit": "days"}), ["Zelda", "Hack"])


class YesNoAndChoiceRules(SmartCase):
    def test_yes_and_no(self):
        self.assertEqual(self.pick({"field": "favorite", "op": "yes"}), ["Zelda", "Pokemon"])
        self.assertEqual(self.pick({"field": "favorite", "op": "no"}), ["Mario", "Hack"])
        self.assertEqual(self.pick({"field": "rom_hack", "op": "yes"}), ["Hack"])
        self.assertEqual(self.pick({"field": "has_state", "op": "yes"}), ["Zelda"])
        self.assertEqual(self.pick({"field": "missing_artwork", "op": "yes"}), ["Hack"])
        self.assertEqual(self.pick({"field": "has_achievements", "op": "yes"}), ["Zelda", "Mario"])

    def test_choices(self):
        self.assertEqual(self.pick({"field": "console", "op": "any_of", "value": ["SFC", "GBA"]}), ["Zelda", "Pokemon", "Hack"])
        self.assertEqual(self.pick({"field": "console", "op": "none_of", "value": ["SFC"]}), ["Mario", "Pokemon"])
        self.assertEqual(self.pick({"field": "collection", "op": "any_of", "value": ["best"]}), ["Zelda", "Mario"])
        self.assertEqual(self.pick({"field": "collection", "op": "none_of", "value": ["best", "other"]}), ["Hack"])
        self.assertEqual(self.pick({"field": "core", "op": "any_of", "value": [""]}), ["Zelda", "Mario", "Pokemon"])
        self.assertEqual(self.pick({"field": "core", "op": "any_of", "value": ["snes9x_libretro.so"]}), ["Hack"])

    def test_the_dump_check(self):
        # Verified, not recognized, and not checked: no answer at all included.
        self.assertEqual(self.pick({"field": "dump", "op": "any_of", "value": ["verified"]}), ["Zelda"])
        self.assertEqual(self.pick({"field": "dump", "op": "any_of", "value": ["unknown"]}), ["Hack"])
        self.assertEqual(self.pick({"field": "dump", "op": "any_of", "value": ["not_checked"]}), ["Mario", "Pokemon"])
        self.assertEqual(self.pick({"field": "dump", "op": "none_of", "value": ["verified", "unknown"]}), ["Mario", "Pokemon"])

    def test_a_dump_value_that_is_not_one_is_dropped(self):
        rule = {"field": "dump", "op": "any_of", "value": ["verified", "great", 3]}
        self.assertEqual(smart.clean_rule(rule)["value"], ["verified"])
        self.assertIsNone(smart.clean_rule(dict(rule, value=["great"])))

    def test_a_console_alias_is_read_as_its_canonical_id(self):
        rule = {"field": "console", "op": "any_of", "value": ["snes", "SFC", "NES"]}
        self.assertEqual(smart.clean_rule(rule)["value"], ["SFC", "FC"])
        self.assertEqual(self.pick(rule), ["Zelda", "Mario", "Hack"])

    def test_achievement_rules_need_achievements_on(self):
        facts = self.make_facts(achievements=False)
        self.assertEqual(self.pick({"field": "has_achievements", "op": "no"}, facts=facts), [])
        self.assertEqual(self.pick({"field": "achievement_progress", "op": "empty"}, facts=facts), [])


class MatchingAndLimits(SmartCase):
    def test_all_and_any(self):
        rules = ({"field": "favorite", "op": "yes"}, {"field": "console", "op": "any_of", "value": ["FC"]})
        self.assertEqual(self.pick(*rules), [])
        self.assertEqual(self.pick(*rules, match=smart.MATCH_ANY), ["Zelda", "Mario", "Pokemon"])

    def test_no_rules_matches_nothing(self):
        self.assertEqual(self.pick(), [])
        self.assertFalse(smart.matches(ZELDA, {"rules": []}, self.facts))

    def test_unknown_and_incomplete_rules_never_match(self):
        self.assertEqual(self.pick({"field": "status", "op": "is", "value": "Beaten"}, match=smart.MATCH_ANY), [])
        self.assertFalse(smart.matches_rule(ZELDA, {"field": "genre", "op": "contains", "value": " "}, self.facts))
        self.assertTrue(smart.matches_rule(ZELDA, {"field": "genre", "op": "contains", "value": "action"}, self.facts))
        self.assertTrue(smart.matches(ZELDA, {"rules": [{"field": "favorite", "op": "yes"}]}, self.facts))

    def test_limits_keep_library_order(self):
        played = {"field": "console", "op": "any_of", "value": ["SFC", "FC", "GBA"]}
        self.assertEqual(self.pick(played, limit={"count": 1, "by": "last_played_desc"}), ["Zelda"])
        self.assertEqual(self.pick(played, limit={"count": 2, "by": "last_played_asc"}), ["Pokemon", "Hack"])
        self.assertEqual(self.pick(played, limit={"count": 2, "by": "play_count_desc"}), ["Zelda", "Mario"])
        self.assertEqual(self.pick(played, limit={"count": 2, "by": "rating_desc"}), ["Zelda", "Mario"])
        self.assertEqual(self.pick(played, limit={"count": 2, "by": "added_desc"}), ["Zelda", "Hack"])
        self.assertEqual(self.pick(played, limit={"count": 10, "by": "added_desc"}), names(LIBRARY))

    def test_random_keeps_the_same_games_all_day(self):
        played = {"field": "console", "op": "any_of", "value": ["SFC", "FC", "GBA"]}
        limit = {"count": 2, "by": "random"}
        first = self.pick(played, limit=limit)
        self.assertEqual(len(first), 2)
        self.assertEqual(self.pick(played, limit=limit, facts=self.make_facts(now=NOW + 60)), first)

    def test_random_follows_the_local_date(self):
        played = {"field": "console", "op": "any_of", "value": ["SFC", "FC", "GBA"]}
        limit = {"count": 2, "by": "random"}
        with mock.patch.object(smart.random, "Random", wraps=smart.random.Random) as seeded:
            self.pick(played, limit=limit)
        day = "%04d-%02d-%02d" % time.localtime(NOW)[:3]
        seeded.assert_called_once_with(f":{day}")


class ParsingAndValidating(unittest.TestCase):
    def test_field_ops_drop_empty_for_a_field_that_is_never_missing(self):
        self.assertIn("empty", smart.field_ops("rating"))
        self.assertNotIn("empty", smart.field_ops("play_count"))
        self.assertIn("never", smart.field_ops("last_played"))
        self.assertNotIn("never", smart.field_ops("date_added"))
        self.assertEqual(smart.field_ops("made-up"), ())

    def test_available_fields_and_templates_follow_achievements(self):
        ids = [field.id for field in smart.available_fields()]
        self.assertNotIn("has_achievements", ids)
        self.assertIn("has_achievements", [field.id for field in smart.available_fields(True)])
        self.assertNotIn("has_achievements", [t.id for t in smart.available_templates()])
        self.assertIn("has_achievements", [t.id for t in smart.available_templates(True)])

    def test_every_field_has_a_reader_and_kind(self):
        for field in smart.FIELDS:
            self.assertIn(field.id, smart._READERS)
            self.assertIn(field.kind, smart.KIND_OPS)

    def test_parse_helpers(self):
        self.assertIsNone(smart.parse_date("2026-13-45x"))
        self.assertIsNone(smart.parse_date(None))
        self.assertIsNotNone(smart.parse_date(" 2026-01-02 "))
        with mock.patch.object(smart.time, "mktime", side_effect=OverflowError):
            self.assertIsNone(smart.parse_date("9999-01-01"))
        self.assertEqual(smart.players_number("1-4 (alternating)"), 4.0)
        self.assertIsNone(smart.players_number(""))
        self.assertIsNone(smart.players_number("9" * 400))
        self.assertIsNone(smart.players_number("1-" + "9" * 5000))
        self.assertEqual(smart.release_year("c. 1994"), 1994.0)
        self.assertIsNone(smart.release_year("unknown"))
        self.assertIsNone(smart._number(True))
        self.assertIsNone(smart._number("x"))
        self.assertIsNone(smart._number(10**400))

    def test_rule_status(self):
        self.assertEqual(smart.rule_status("nope"), "unknown")
        self.assertEqual(smart.rule_status({"field": "genre", "op": "never"}), "unknown")
        self.assertEqual(smart.rule_status({"field": "genre", "op": "is"}), "incomplete")
        self.assertEqual(smart.rule_status({"field": "genre", "op": "is", "value": ["x"]}), "incomplete")
        self.assertEqual(smart.rule_status({"field": "genre", "op": "is", "value": 3}), "ok")
        self.assertEqual(smart.rule_status({"field": "players", "op": "between", "value": [1]}), "incomplete")
        self.assertEqual(smart.rule_status({"field": "players", "op": "between", "value": [1, "x"]}), "incomplete")
        self.assertEqual(smart.rule_status({"field": "last_played", "op": "in_last", "value": 3}), "incomplete")
        self.assertEqual(smart.rule_status({"field": "last_played", "op": "in_last", "value": -1, "unit": "days"}), "incomplete")
        self.assertEqual(smart.rule_status({"field": "last_played", "op": "before", "value": "soon"}), "incomplete")
        self.assertEqual(smart.rule_status({"field": "console", "op": "any_of", "value": "SFC"}), "incomplete")
        self.assertEqual(smart.rule_status({"field": "console", "op": "any_of", "value": [None]}), "incomplete")
        self.assertEqual(smart.rule_status({"field": "favorite", "op": "yes", "value": "ignored"}), "ok")

    def test_clean_rule_stores_whole_numbers_as_ints(self):
        self.assertEqual(
            smart.clean_rule({"field": "players", "op": "between", "value": ["4", 1.5]}),
            {"field": "players", "op": "between", "value": [1.5, 4]},
        )
        self.assertEqual(
            smart.clean_rule({"field": "rating", "op": "at_least", "value": "4"}),
            {"field": "rating", "op": "at_least", "value": 4},
        )
        self.assertEqual(
            smart.clean_rule({"field": "last_played", "op": "in_last", "value": 2.0, "unit": "weeks", "x": 1}),
            {"field": "last_played", "op": "in_last", "value": 2, "unit": "weeks"},
        )
        self.assertEqual(smart.clean_rule({"field": "favorite", "op": "no", "value": 1}), {"field": "favorite", "op": "no"})
        unknown = {"field": "status", "op": "is", "value": "Beaten"}
        self.assertIs(smart.clean_rule(unknown), unknown)
        self.assertIsNone(smart.clean_rule({"field": "genre", "op": "is"}))

    def test_clean_limit(self):
        self.assertIsNone(smart.clean_limit(None))
        self.assertIsNone(smart.clean_limit({"count": 0, "by": "random"}))
        self.assertIsNone(smart.clean_limit({"count": 5, "by": "made-up"}))
        self.assertEqual(smart.clean_limit({"count": 10**9, "by": "random"}), {"count": smart.MAX_LIMIT, "by": "random"})

    def test_a_number_that_is_not_finite_is_no_number(self):
        # A hand-edited ``count: .nan`` used to raise out of clean_limit.
        self.assertIsNone(smart.clean_limit({"count": float("nan"), "by": "random"}))
        self.assertIsNone(smart.clean_limit({"count": float("inf"), "by": "random"}))
        self.assertIsNone(smart.clean_rule({"field": "rating", "op": "at_least", "value": float("nan")}))

    def test_parse_definition_is_tolerant(self):
        self.assertEqual(smart.parse_definition("junk"), {"match": "all", "rules": []})
        parsed = smart.parse_definition({
            "match": "any",
            "rules": ["junk", {"field": "genre", "op": "is"}, {"field": "favorite", "op": "yes"}, {"field": "status", "op": "x"}],
            "limit": {"count": 3, "by": "random"},
        })
        self.assertEqual(parsed, {
            "match": "any",
            "rules": [{"field": "favorite", "op": "yes"}, {"field": "status", "op": "x"}],
            "limit": {"count": 3, "by": "random"},
        })
        self.assertEqual(smart.parse_definition({"match": "most", "rules": "x"}), {"match": "all", "rules": []})

    def test_is_savable(self):
        self.assertFalse(smart.is_savable(None))
        self.assertFalse(smart.is_savable({"rules": [{"field": "status", "op": "x"}]}))
        self.assertFalse(smart.is_savable({"rules": [{"field": "favorite", "op": "yes"}, {"field": "genre", "op": "is"}]}))
        self.assertTrue(smart.is_savable({"rules": [{"field": "favorite", "op": "yes"}, {"field": "status", "op": "x"}]}))


class FactsWithNothing(unittest.TestCase):
    def test_every_source_is_optional(self):
        facts = smart.SmartFacts()
        entry = rom("Bare")
        self.assertEqual(facts.meta(entry["path"], "genre"), "")
        self.assertEqual(facts.last_played(entry["path"]), 0.0)
        self.assertEqual(facts.play_count(entry["path"]), 0)
        self.assertEqual(facts.play_seconds(entry["path"]), 0.0)
        self.assertTrue(facts.requirement_met(None))
        self.assertFalse(facts.requirement_met(smart.ACHIEVEMENTS))
        self.assertFalse(smart.matches_rule(entry, {"field": "rom_hack", "op": "yes"}, facts))
        self.assertTrue(smart.matches_rule(entry, {"field": "has_state", "op": "no"}, facts))
        self.assertTrue(smart.matches_rule(entry, {"field": "missing_artwork", "op": "no"}, facts))
        self.assertTrue(smart.matches_rule(entry, {"field": "core", "op": "any_of", "value": [""]}, facts))
        self.assertTrue(smart.matches_rule(entry, {"field": "dump", "op": "any_of", "value": ["not_checked"]}, facts))
        self.assertFalse(smart.matches_rule(entry, {"field": "date_added", "op": "after", "value": "2000-01-01"}, facts))
        self.assertGreater(facts.now, 0)


class Templates(unittest.TestCase):
    def test_every_template_is_savable_but_the_genre_one_needs_a_genre(self):
        for template in smart.TEMPLATES:
            definition = smart.template_definition(template.id)
            if template.id == smart.TEMPLATE_GENRE:
                self.assertFalse(smart.is_savable(definition))
                self.assertTrue(smart.is_savable(smart.template_definition(template.id, "RPG")))
            else:
                self.assertTrue(smart.is_savable(definition), template.id)
                self.assertEqual(smart.parse_definition(definition), definition, template.id)

    def test_a_template_copy_is_independent(self):
        copy = smart.template_definition("most_played")
        copy["rules"][0]["value"] = 99
        copy["limit"]["count"] = 1
        fresh = smart.template_definition("most_played")
        self.assertEqual(fresh["rules"][0]["value"], 1)
        self.assertEqual(fresh["limit"]["count"], 25)

    def test_genres_group_spellings_and_count(self):
        metadata = FakeMetadata({
            ZELDA["path"]: {"genre": "Action RPG"},
            HACK["path"]: {"genre": "action rpg"},
            MARIO["path"]: {"genre": "Platform"},
            POKEMON["path"]: {"genre": "Action RPG"},
        })
        self.assertEqual(
            smart.genres(LIBRARY + [rom("Bare")], metadata),
            [("Action RPG", 3), ("Platform", 1)],
        )
        self.assertEqual(smart.genres(LIBRARY, None), [])


class LargeLibraries(unittest.TestCase):
    def test_five_thousand_games_evaluate_quickly(self):
        roms = [rom(f"Game {index}", ("SFC", "FC", "GBA")[index % 3], added=NOW - index) for index in range(5000)]
        metadata = FakeMetadata({entry["path"]: {"genre": "RPG" if i % 2 else "Action", "players": "1-2"}
                                 for i, entry in enumerate(roms)})
        history = FakeHistory({entry["path"]: (NOW - i * 60, i % 7, 0.0) for i, entry in enumerate(roms)})
        facts = smart.SmartFacts(favorites=[roms[0]["path"]], history=history, metadata=metadata, now=NOW)
        definition = {"match": "all", "rules": [
            {"field": "console", "op": "any_of", "value": ["SFC", "GBA"]},
            {"field": "genre", "op": "contains", "value": "rpg"},
            {"field": "players", "op": "at_least", "value": 2},
            {"field": "play_count", "op": "at_least", "value": 1},
            {"field": "last_played", "op": "in_last", "value": 30, "unit": "days"},
        ], "limit": {"count": 100, "by": "last_played_desc"}}
        started = time.perf_counter()
        found = smart.evaluate(roms, definition, facts)
        elapsed = time.perf_counter() - started
        self.assertEqual(len(found), 100)
        # Generous for a loaded CI runner; the issue's target is "well under 100 ms".
        self.assertLess(elapsed, 0.5)


if __name__ == "__main__":
    unittest.main()
