"""Merging a library backup into the library here: the rules (issue 1479)."""

import unittest

from openemux.core import library_merge as lm
from openemux.core import library_stores

A, B, C = "/roms/SFC/A.sfc", "/roms/SFC/B.sfc", "/roms/SFC/C.sfc"


def stores(**given):
    """Empty stores of every kind, with ``given`` in them."""
    return {name: layout.empty() for name, layout in library_stores.BACKED_UP.items()} | given


def lists(favorites=(), *collections):
    return {"favorites": list(favorites), "collections": list(collections)}


def collection(slug, name, *games):
    return {"slug": slug, "name": name, "kind": "list", "games": list(games)}


def smart(slug, name, rules=None):
    return {"slug": slug, "name": name, "kind": "smart", "rules": rules or {"match": "all", "rules": []}}


class RulesTests(unittest.TestCase):
    def test_every_store_of_a_backup_has_a_rule(self):
        self.assertEqual(
            set(library_stores.BACKED_UP), set(lm.MERGE_RULES) | set(lm.MERGED_AFTER)
        )

    def test_a_store_the_backup_does_not_hold_stays(self):
        here = stores(cheats={A: ["mine"]})
        self.assertEqual(lm.merge_stores(here, {}), here)

    def test_a_store_missing_here_is_the_backups(self):
        merged = lm.merge_stores({}, {"cheats": {A: ["theirs"]}, "playlists": lists([A])})
        self.assertEqual(merged, {"cheats": {A: ["theirs"]}, "playlists": lists([A])})


class PlaylistTests(unittest.TestCase):
    def merge(self, here, backup):
        return lm.merge_stores(stores(playlists=here), {"playlists": backup})["playlists"]

    def test_a_favorite_in_either_is_a_favorite(self):
        self.assertEqual(self.merge(lists([A, B]), lists([B, C]))["favorites"], [A, B, C])

    def test_a_collection_of_the_same_name_holds_the_games_of_both(self):
        merged = self.merge(
            lists((), collection("rpg", "RPGs", A, B)), lists((), collection("role", " rpgs ", C, A))
        )
        self.assertEqual(merged["collections"], [collection("rpg", "RPGs", A, B, C)])

    def test_other_collections_are_added_with_a_free_slug(self):
        merged = self.merge(
            lists((), collection("best", "Best", A), collection("best-2", "Best Two")),
            lists((), collection("best", "Best of all", B), collection("", "!!!", C)),
        )
        self.assertEqual(
            [(entry["slug"], entry["name"]) for entry in merged["collections"]],
            [("best", "Best"), ("best-2", "Best Two"), ("best-3", "Best of all"), ("collection", "!!!")],
        )
        self.assertEqual(merged["collections"][2]["games"], [B])

    def test_a_smart_playlist_of_the_same_name_is_the_one_here(self):
        mine = smart("played", "Played", {"match": "all", "rules": [{"field": "rating", "op": "is", "value": "5"}]})
        merged = self.merge(lists((), mine), lists((), smart("played", "Played")))
        self.assertEqual(merged["collections"], [mine])

    def test_a_list_and_a_smart_playlist_of_the_same_name_stay_apart(self):
        mine = smart("best", "Best")
        merged = self.merge(lists((), mine), lists((), collection("best", "Best", A)))
        self.assertEqual(merged["collections"], [mine, collection("best-2", "Best", A)])
        merged = self.merge(lists((), collection("best", "Best", A)), lists((), smart("best", "Best")))
        self.assertEqual(merged["collections"], [collection("best", "Best", A), smart("best-2", "Best")])

    def test_an_added_smart_playlist_names_the_collections_where_they_landed(self):
        rules = {
            "match": "any",
            "rules": [
                {"field": "collection", "op": "any_of", "value": ["faves", "unknown", 3]},
                {"field": "collection", "op": "none_of", "value": ["other"]},
                {"field": "collection", "op": "is", "value": "faves"},
                {"field": "collection", "op": "is", "value": None},
                {"field": "rating", "op": "is", "value": "faves"},
                "not a rule",
            ],
        }
        merged = self.merge(
            lists((), collection("my-faves", "Faves", A), collection("other", "Mine")),
            lists((), collection("faves", "faves", B), collection("other", "Other", C), smart("in", "In", rules)),
        )
        added = merged["collections"][-1]
        self.assertEqual(
            [rule["value"] if isinstance(rule, dict) else rule for rule in added["rules"]["rules"]],
            [["my-faves", "unknown", 3], ["other-2"], "my-faves", None, "faves", "not a rule"],
        )

    def test_a_smart_playlist_without_rules_is_added_as_it_is(self):
        odd = {"slug": "odd", "name": "Odd", "kind": "smart", "rules": None}
        self.assertEqual(self.merge(lists(), lists((), odd))["collections"], [odd])


class GameDataTests(unittest.TestCase):
    def test_a_value_here_stays_and_an_empty_one_is_filled(self):
        here = {A: {"rating": "5", "notes": "", "genre": "RPG"}, B: {"rating": "2"}}
        theirs = {A: {"rating": "1", "notes": "Theirs", "region": "", "developer": "X"}, C: {"rating": "3"}}
        merged = lm.merge_stores(stores(game_metadata=here), {"game_metadata": theirs})["game_metadata"]
        self.assertEqual(
            merged,
            {
                A: {"rating": "5", "notes": "Theirs", "genre": "RPG", "developer": "X"},
                B: {"rating": "2"},
                C: {"rating": "3"},
            },
        )

    def test_a_game_hidden_in_either_stays_hidden(self):
        merged = lm.merge_stores(
            stores(game_metadata={A: {"rating": "1"}, B: {"hidden": "1"}}),
            {"game_metadata": {A: {"hidden": "1"}, B: {}}},
        )["game_metadata"]
        self.assertEqual(merged, {A: {"rating": "1", "hidden": "1"}, B: {"hidden": "1"}})

    def test_who_set_a_value_comes_along_only_with_the_value(self):
        here = {A: {"genre": "RPG", "_sources": {"genre": "igdb"}, "status": "playing", "_status": {"by": "user"}}}
        theirs = {
            A: {
                "genre": "Action", "developer": "X", "status": "beaten",
                "_sources": {"genre": "screenscraper", "developer": "screenscraper", "gone": "x"},
                "_status": {"by": "play"},
            }
        }
        merged = lm.merge_stores(stores(game_metadata=here), {"game_metadata": theirs})["game_metadata"][A]
        self.assertEqual(merged["_sources"], {"genre": "igdb", "developer": "screenscraper"})
        self.assertEqual((merged["status"], merged["_status"]), ("playing", {"by": "user"}))

    def test_a_status_taken_from_the_backup_brings_who_set_it(self):
        theirs = {A: {"status": "beaten", "_status": {"by": "play"}, "_sources": {"rating": "x"}}}
        merged = lm.merge_stores(stores(game_metadata={A: {}}), {"game_metadata": theirs})["game_metadata"][A]
        self.assertEqual(merged, {"status": "beaten", "_status": {"by": "play"}})

    def test_the_sources_records_are_merged_per_source(self):
        here = {A: {"_ids": {"igdb": "1"}, "_lookup": {"igdb": {"status": "found"}}}}
        theirs = {A: {"_ids": {"igdb": "9", "screenscraper": "2"}, "_lookup": "odd", "_sources": "odd"}}
        merged = lm.merge_stores(stores(game_metadata=here), {"game_metadata": theirs})["game_metadata"][A]
        self.assertEqual(merged, {"_ids": {"igdb": "1", "screenscraper": "2"}, "_lookup": {"igdb": {"status": "found"}}})

    def test_an_entry_that_is_no_mapping_here_stays(self):
        merged = lm.merge_stores(stores(game_metadata={A: "odd"}), {"game_metadata": {A: {"rating": "1"}}})
        self.assertEqual(merged["game_metadata"], {A: "odd"})

    def test_a_choice_here_stays_and_a_game_without_one_takes_the_backups(self):
        for name in ("cheats", "cheat_picks", "cores", "shaders", "cartridge_colors", "rom_patch_bases", "vmu_cards"):
            with self.subTest(name):
                merged = lm.merge_stores(stores(**{name: {A: "mine"}}), {name: {A: "theirs", B: "theirs"}})
                self.assertEqual(merged[name], {A: "mine", B: "theirs"})


class PlayTimeTests(unittest.TestCase):
    def merge(self, history_here, history_theirs, sessions_here=None, sessions_theirs=None):
        return lm.merge_stores(
            stores(play_history=history_here, play_sessions=sessions_here or {}),
            {"play_history": history_theirs, "play_sessions": sessions_theirs or {}},
        )

    def test_the_same_session_counts_once(self):
        merged = self.merge(
            {}, {},
            {A: {"console": "SFC", "sessions": [[100, 60], [300, 10]]}},
            {A: {"console": "", "sessions": [[300, 10], [200, 30], [400], "x", [500, True]]}, B: {"sessions": []}},
        )["play_sessions"]
        self.assertEqual(merged[A], {"console": "SFC", "sessions": [[100, 60], [200, 30], [300, 10]]})
        self.assertEqual(merged[B], {"sessions": []})

    def test_sessions_that_are_no_mapping_here_stay(self):
        merged = self.merge({}, {}, {A: "odd"}, {A: {"sessions": [[1, 2]]}})["play_sessions"]
        self.assertEqual(merged[A], "odd")

    def test_the_higher_time_and_count_and_the_later_date(self):
        merged = self.merge(
            {A: {"last_played": 50.0, "play_count": 2, "play_seconds": 600.0}, B: {"play_count": 1}},
            {A: {"last_played": 70.0, "play_count": 1, "play_seconds": 900.0}, C: {"play_count": 4}},
        )["play_history"]
        self.assertEqual(
            merged,
            {
                A: {"last_played": 70.0, "play_count": 2, "play_seconds": 900.0},
                B: {"play_count": 1},
                C: {"play_count": 4},
            },
        )

    def test_never_less_than_the_merged_sessions(self):
        merged = self.merge(
            {A: {"last_played": 1.0, "play_count": 1, "play_seconds": 60.0}},
            {A: {"last_played": "odd", "play_count": True, "play_seconds": 30.0}},
            {A: {"console": "SFC", "sessions": [[100, 60]]}},
            {A: {"console": "SFC", "sessions": [[200, 30]]}},
        )["play_history"]
        self.assertEqual(merged[A], {"last_played": 1.0, "play_count": 2, "play_seconds": 90})

    def test_a_backup_made_here_raises_no_play_time(self):
        here = {A: {"last_played": 9.0, "play_count": 5, "play_seconds": 5000.0}}
        logged = {A: {"console": "SFC", "sessions": [[100, 60], [200, 60]]}}
        older = {A: {"last_played": 3.0, "play_count": 2, "play_seconds": 4000.0}}
        merged = self.merge(here, older, logged, {A: {"console": "SFC", "sessions": [[100, 60]]}})
        self.assertEqual(merged["play_history"], here)
        self.assertEqual(merged["play_sessions"], logged)

    def test_a_last_played_that_is_no_date_is_none(self):
        for odd in (1e20, -5.0, float("nan"), "x"):
            with self.subTest(odd):
                merged = self.merge({A: {"last_played": 7.0}}, {A: {"last_played": odd}})["play_history"]
                self.assertEqual(merged[A]["last_played"], 7.0)
                here = stores(play_history={})
                theirs = {"play_history": {B: {"last_played": odd}}}
                self.assertEqual(lm.changes_by_game(here, lm.merge_stores(here, theirs)), {})

    def test_a_number_that_makes_no_sense_never_wins(self):
        good = {"last_played": 7.0, "play_count": 2, "play_seconds": 600.0}
        for odd in (float("inf"), float("nan"), 1e20, 10**400, -5):
            damaged = dict.fromkeys(good, odd)
            with self.subTest(str(odd)[:20]):
                for here, theirs in ((good, damaged), (damaged, good)):
                    self.assertEqual(self.merge({A: here}, {A: theirs})["play_history"][A], good)
                here = stores(play_history={A: good})
                theirs = {"play_history": {A: damaged, B: damaged}}
                self.assertEqual(lm.changes_by_game(here, lm.merge_stores(here, theirs)), {})

    def test_a_session_that_makes_no_sense_adds_no_play_time(self):
        good = {"last_played": 7.0, "play_count": 2, "play_seconds": 600.0}
        logged = {A: {"console": "SFC", "sessions": [[100, 60]]}}
        for odd in (float("inf"), float("nan"), 10**400):
            with self.subTest(str(odd)[:20]):
                damaged = {A: {"console": "SFC", "sessions": [[200, odd], [odd, 60]]}}
                merged = self.merge({A: good}, {A: good}, logged, damaged)
                self.assertEqual(merged["play_history"][A], good)
                self.assertEqual(merged["play_sessions"], logged)

    def test_an_entry_that_is_no_mapping(self):
        merged = self.merge({A: "odd"}, {A: {"play_count": 2}})["play_history"]
        self.assertEqual(merged[A], {"last_played": 0, "play_count": 2, "play_seconds": 0})


class TwiceTests(unittest.TestCase):
    def test_merging_twice_changes_nothing_the_second_time(self):
        here = stores(
            playlists=lists([A], collection("best", "Best", A), smart("s", "S")),
            play_history={A: {"last_played": 5.0, "play_count": 1, "play_seconds": 30.0}},
            play_sessions={A: {"console": "SFC", "sessions": [[10, 30]]}},
            game_metadata={A: {"rating": "4"}},
            cheats={A: ["mine"]},
        )
        theirs = {
            "playlists": lists([B], collection("best", "best", B), collection("new", "New", C), smart("s", "S")),
            "play_history": {A: {"last_played": 9.0, "play_count": 3, "play_seconds": 90.0}},
            "play_sessions": {A: {"console": "SFC", "sessions": [[10, 30], [50, 60]]}},
            "game_metadata": {A: {"rating": "1", "notes": "n"}, B: {"hidden": "1"}},
            "cheats": {A: ["theirs"], B: ["theirs"]},
        }
        once = lm.merge_stores(here, theirs)
        self.assertEqual(lm.merge_stores(once, theirs), once)
        self.assertEqual(lm.changes_by_game(once, lm.merge_stores(once, theirs)), {})


class ChangesTests(unittest.TestCase):
    def test_what_a_merge_adds_to_each_game(self):
        here = stores(
            playlists=lists([A], collection("best", "Best", A), smart("s", "S")),
            play_history={A: {"last_played": 5.0, "play_count": 1, "play_seconds": 30.0}, B: "odd"},
            game_metadata={A: {"rating": "4"}, C: "odd"},
            cores={A: "mine"},
        )
        theirs = {
            "playlists": lists([A, B], collection("best", "Best", B), collection("x", "X", B, A)),
            "play_history": {A: {"last_played": 9.0, "play_count": 3, "play_seconds": 90.0}, B: {"play_count": 1}},
            "game_metadata": {A: {"rating": "1"}, B: {"hidden": "1", "genre": "RPG"}, C: {"rating": "2"}},
            "cheats": {B: ["x"]},
            "cheat_picks": {B: "x"},
            "cores": {A: "theirs", B: "theirs"},
            "vmu_cards": {B: {}},
        }
        changes = lm.changes_by_game(here, lm.merge_stores(here, theirs))
        self.assertEqual(
            changes,
            {
                A: [("collections", 1), ("play_time", 30.0, 90.0), ("times_played", 1, 3), ("last_played", 9.0)],
                B: [
                    ("favorite",), ("hidden",), ("collections", 2), ("times_played", 0, 1), ("info",), ("cheats",),
                    ("settings",),
                ],
            },
        )

    def test_nothing_to_compare(self):
        self.assertEqual(lm.changes_by_game({}, {"game_metadata": {A: "odd"}, "play_history": {A: "odd"}}), {})


if __name__ == "__main__":
    unittest.main()
