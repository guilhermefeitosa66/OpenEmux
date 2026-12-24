"""The library's RetroAchievements cache (issue 1026)."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from openemux.core import achievements_cache
from openemux.core.achievements_cache import KNOWN, PENDING, UNKNOWN, AchievementsCache, Lookup, Progress


class CacheTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.file = Path(self._tmp.name) / "achievements.json"
        self.cache = AchievementsCache(self.file)

    def tearDown(self):
        self._tmp.cleanup()

    def known(self, path="/roms/a.nes", console=7, value="aa", stamp=(1, 2)):
        self.cache.remember_hash(path, console, stamp, value)

    def test_empty(self):
        self.assertIsNone(self.cache.progress_for("/roms/a.nes"))
        self.assertIsNone(self.cache.game_id_for("/roms/a.nes"))
        self.assertIsNone(self.cache.index_age(7, 100))
        self.assertIsNone(self.cache.progress_age(100))
        self.assertIsNone(self.cache.details(1))

    def test_hashes_follow_the_stamp(self):
        self.known(stamp=(1, 2))
        self.assertEqual(self.cache.hash_for("/roms/a.nes", (1, 2)), (True, "aa"))
        self.assertEqual(self.cache.hash_for("/roms/a.nes", [1, 2]), (True, "aa"))
        self.assertEqual(self.cache.hash_for("/roms/a.nes", (1, 3)), (False, None))
        self.cache.remember_hash("/roms/b.nes", 7, (1, 2), None)
        self.assertEqual(self.cache.hash_for("/roms/b.nes", (1, 2)), (True, None))

    def test_a_patch_stamp_covers_the_patch_and_its_base(self):
        self.cache.remember_hash("/roms/h.bps", 7, (1, 2, 3, 4, "/roms/a.sfc"), "bb")
        self.assertEqual(self.cache.hash_for("/roms/h.bps", (1, 2, 3, 4, "/roms/a.sfc")), (True, "bb"))
        self.assertEqual(self.cache.hash_for("/roms/h.bps", (1, 2, 3, 5, "/roms/a.sfc")), (False, None))
        # Another base of the same size and mtime is another game.
        self.assertEqual(self.cache.hash_for("/roms/h.bps", (1, 2, 3, 4, "/roms/b.sfc")), (False, None))
        self.assertEqual(self.cache.hash_for("/roms/h.bps", (1, 2, 3, 4)), (False, None))

    def test_a_game_with_a_set_and_no_progress_shows_zero(self):
        self.known()
        self.cache.set_index(7, {"aa": 10}, {10: 24}, now=50)
        self.assertEqual(self.cache.index_age(7, 80), 30)
        self.assertEqual(self.cache.progress_for("/roms/a.nes"), Progress(10, 24, 0, 0))

    def test_unknown_hash_or_console(self):
        self.known(value="zz")
        self.cache.set_index(7, {"aa": 10}, {10: 24}, now=50)
        self.assertIsNone(self.cache.progress_for("/roms/a.nes"))
        self.known(path="/roms/b.sfc", console=3)
        self.assertIsNone(self.cache.game_id_for("/roms/b.sfc"))
        self.known(path="/roms/c.nes", value=None)
        self.assertIsNone(self.cache.game_id_for("/roms/c.nes"))

    def test_a_set_with_no_count_is_not_shown(self):
        self.known()
        self.cache.set_index(7, {"aa": 10}, {}, now=50)
        self.assertIsNone(self.cache.progress_for("/roms/a.nes"))

    def test_the_award_of_a_game(self):
        # Issue 1171: the highest award follows the progress and the details.
        self.known()
        self.cache.set_index(7, {"aa": 10}, {10: 24}, now=50)
        self.assertIsNone(self.cache.award_for("/roms/a.nes"))
        self.assertIsNone(self.cache.award_for("/roms/unknown.nes"))
        self.cache.set_progress(
            {10: {"total": 24, "awarded": 24, "award": "mastered", "award_date": "2026-01-02T03:04:05+00:00"}},
            now=60,
        )
        self.assertEqual(self.cache.award_for("/roms/a.nes"), ("mastered", "2026-01-02T03:04:05+00:00"))
        # Details that carry no award keep the one the library knew.
        self.cache.set_details(10, {"total": 24, "awarded": 24}, now=70)
        self.assertEqual(self.cache.award_for("/roms/a.nes")[0], "mastered")
        self.cache.set_details(10, {"total": 24, "awarded": 24, "award": "completed", "award_date": 5}, now=80)
        self.assertEqual(self.cache.award_for("/roms/a.nes"), ("completed", ""))
        # Kept on disk.
        self.cache.save()
        again = AchievementsCache(self.file)
        self.assertEqual(again.award_for("/roms/a.nes"), ("completed", ""))
        # Issue 1476: the games with a given award, by ROM.
        self.known(path="/roms/b.nes", value="bb")
        self.known(path="/roms/c.nes", value="zz")
        self.cache.set_index(7, {"aa": 10, "bb": 11}, {10: 24, 11: 5}, now=50)
        self.cache.set_progress(
            {10: {"total": 24, "awarded": 24, "award": "completed"}, 11: {"total": 5, "awarded": 5, "award": "beaten-softcore"}},
            now=85,
        )
        self.assertEqual(self.cache.awarded_paths(("completed", "mastered")), {"/roms/a.nes": ("completed", "")})
        self.assertEqual(self.cache.awarded_paths(()), {})
        # An answer that carries no award any more (a reset progress) clears it.
        self.cache.set_details(10, {"total": 24, "awarded": 0, "award": ""}, now=90)
        self.assertIsNone(self.cache.award_for("/roms/a.nes"))

    def test_a_row_without_a_date_reads_empty(self):
        self.known()
        self.cache.set_index(7, {"aa": 10}, {10: 24}, now=50)
        self.cache.set_progress({10: {"total": 24, "awarded": 3, "award": "beaten-softcore"}}, now=60)
        self.assertEqual(self.cache.award_for("/roms/a.nes"), ("beaten-softcore", ""))
        # A hand-edited file with a date that is not text.
        self.cache._games["10"]["award_date"] = 7
        self.assertEqual(self.cache.award_for("/roms/a.nes"), ("beaten-softcore", ""))

    def test_progress_then_details_win(self):
        self.known()
        self.cache.set_index(7, {"aa": 10}, {10: 24}, now=50)
        self.cache.set_progress({10: {"total": 0, "awarded": 3, "awarded_hardcore": 1}}, now=60)
        self.assertEqual(self.cache.progress_age(70), 10)
        # No total in the row: the console's count stands in.
        self.assertEqual(self.cache.progress_for("/roms/a.nes"), Progress(10, 24, 3, 1))
        self.cache.set_details(10, {"total": 25, "awarded": 5, "awarded_hardcore": 2, "achievements": []}, now=80)
        self.assertEqual(self.cache.progress_for("/roms/a.nes"), Progress(10, 25, 5, 2))
        self.assertEqual(self.cache.details(10)["fetched_at"], 80)

    def test_the_newer_of_the_two_answers_wins(self):
        # Review of PR 1035: an old dialog copy must not hide a newer refresh.
        self.known()
        self.cache.set_index(7, {"aa": 10}, {10: 24}, now=50)
        self.cache.set_details(10, {"total": 24, "awarded": 5}, now=60)
        self.cache.set_progress({10: {"total": 24, "awarded": 20}}, now=70)
        self.assertEqual(self.cache.progress_for("/roms/a.nes"), Progress(10, 24, 20, 0))
        self.cache.set_details(10, {"total": 24, "awarded": 21}, now=80)
        self.assertEqual(self.cache.progress_for("/roms/a.nes"), Progress(10, 24, 21, 0))
        self.cache._details["10"]["fetched_at"] = "garbage"
        self.assertEqual(self.cache.progress_for("/roms/a.nes"), Progress(10, 24, 21, 0))
        del self.cache._games["10"]
        self.assertEqual(self.cache.progress_for("/roms/a.nes").awarded, 21)

    def test_saved_and_read_back(self):
        self.known()
        self.cache.set_index(7, {"aa": 10}, {10: 24}, now=50)
        self.cache.set_progress({10: {"total": 24, "awarded": 3}}, now=60)
        self.cache.save()
        again = AchievementsCache(self.file)
        self.assertEqual(again.progress_for("/roms/a.nes"), Progress(10, 24, 3, 0))
        self.assertEqual(again.progress_age(60), 0)

    def test_clear_progress_keeps_the_index(self):
        self.known()
        self.cache.set_index(7, {"aa": 10}, {10: 24}, now=50)
        self.cache.set_progress({10: {"total": 24, "awarded": 3}}, now=60)
        self.cache.set_details(10, {"total": 24, "awarded": 3}, now=60)
        revision = self.cache.revision
        self.cache.clear_progress()
        self.assertEqual(self.cache.progress_for("/roms/a.nes"), Progress(10, 24, 0, 0))
        self.assertIsNone(self.cache.details(10))
        self.assertIsNone(self.cache.progress_age(100))
        self.assertGreater(self.cache.revision, revision)
        revision = self.cache.revision
        self.cache.clear_progress()
        self.assertEqual(self.cache.revision, revision)

    def test_repath_and_forget(self):
        self.known()
        self.cache.set_index(7, {"aa": 10}, {10: 24}, now=50)
        self.cache.repath("/roms/a.nes", "/roms/b.nes")
        self.assertIsNone(self.cache.progress_for("/roms/a.nes"))
        self.assertIsNotNone(self.cache.progress_for("/roms/b.nes"))
        revision = self.cache.revision
        self.cache.repath("/roms/missing", "/roms/x")
        self.cache.forget("/roms/missing")
        self.assertEqual(self.cache.revision, revision)
        self.cache.forget("/roms/b.nes")
        self.assertIsNone(self.cache.progress_for("/roms/b.nes"))

    def test_a_corrupt_file_is_set_aside(self):
        self.file.write_text("{oops", encoding="utf-8")
        with self.assertLogs("openemux.core.state_recovery", "ERROR"):
            cache = AchievementsCache(self.file)
        self.assertIsNone(cache.progress_for("/x"))
        self.file.write_text("[]", encoding="utf-8")
        with self.assertLogs("openemux.core.state_recovery", "ERROR"):
            AchievementsCache(self.file)

    def test_odd_values_in_the_file_are_ignored(self):
        self.file.write_text(json.dumps({
            "roms": {"/r/a.nes": {"console": 7, "stamp": "bad", "hash": "aa"}, "/r/b": "junk"},
            "index": {"7": {"fetched_at": "never", "hashes": {"aa": 1}}, "8": "junk"},
            "games": {"1": "junk"},
            "details": {"1": "junk"},
            "progress_at": True,
        }), encoding="utf-8")
        cache = AchievementsCache(self.file)
        self.assertIsNone(cache.index_age(7, 10))
        self.assertIsNone(cache.progress_age(10))
        self.assertEqual(cache.hash_for("/r/a.nes", (1, 2)), (False, None))
        self.assertIsNone(cache.details(1))
        self.assertIsNone(cache.progress_for("/r/a.nes"))

    def test_a_refresh_writes_once_at_its_end(self):
        # Issue 1050: every change used to rewrite the whole file.
        self.known()
        self.cache.set_index(7, {"aa": 10}, {10: 24}, now=50)
        with mock.patch.object(self.cache, "save", wraps=self.cache.save) as save:
            self.cache.set_progress({10: {"total": 24, "awarded": 3}}, now=60)
            self.cache.set_details(10, {"total": 24, "awarded": 3}, now=60)
            save.assert_not_called()
            self.cache.save_if_dirty()
            self.cache.save_if_dirty()
        save.assert_called_once()
        self.assertEqual(AchievementsCache(self.file).progress_for("/roms/a.nes").awarded, 3)

    def test_a_consoles_game_list_is_written_as_it_arrives(self):
        # Slow to fetch and rare: closing mid-refresh must not lose it.
        self.cache.set_index(7, {"aa": 10}, {10: 24}, now=50)
        self.assertIsNotNone(AchievementsCache(self.file).index_age(7, 60))

    def test_a_new_hash_alone_is_worth_a_write(self):
        self.cache.remember_hash("/roms/z.nes", 7, (1, 2), "zz")
        self.cache.save_if_dirty()
        self.assertEqual(AchievementsCache(self.file).hash_for("/roms/z.nes", (1, 2)), (True, "zz"))

    def test_the_file_is_compact_and_written_outside_the_lock(self):
        # A card reading its progress must never wait on the JSON being built.
        self.known()
        held = []
        real_dumps = achievements_cache.json.dumps

        def dumps(*args, **kwargs):
            held.append(self.cache._lock._is_owned())
            return real_dumps(*args, **kwargs)

        with mock.patch.object(achievements_cache.json, "dumps", side_effect=dumps):
            self.cache.save()
        self.assertEqual(held, [False])
        self.assertNotIn("\n", self.file.read_text(encoding="utf-8"))

    def test_a_failed_write_is_logged(self):
        with mock.patch.object(achievements_cache, "atomic_write_text", side_effect=OSError("full")), \
                self.assertLogs("openemux.core.achievements_cache", "INFO"):
            self.cache.save()
        # Not written: the end of the next refresh tries again.
        self.assertTrue(self.cache._dirty)

    def test_bad_numbers(self):
        self.assertEqual(achievements_cache._as_int("x"), 0)
        self.assertIsNone(achievements_cache._stamp("x"))



class DumpCheckCacheTests(unittest.TestCase):
    """Issue 1172: what the cache keeps for the dump check and time to beat."""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.file = Path(self._tmp.name) / "achievements.json"
        self.cache = AchievementsCache(self.file)

    def tearDown(self):
        self._tmp.cleanup()

    def test_lookup_tells_the_cases_apart(self):
        self.assertEqual(self.cache.lookup("/roms/a.nes"), Lookup(PENDING, None, "", None))
        self.cache.remember_hash("/roms/a.nes", 7, (1, 2), "aa")
        self.cache.remember_hash("/roms/b.nes", 7, (1, 2), "bb")
        self.cache.remember_hash("/roms/c.nes", 7, (1, 2), None)
        # Hashed, but the console's list is not here yet.
        self.assertEqual(self.cache.lookup("/roms/a.nes"), Lookup(PENDING, None, "", 7))
        self.cache.set_index(7, {"aa": 10}, {10: 24}, now=50, titles={10: "Ten"})
        self.assertEqual(self.cache.lookup("/roms/a.nes"), Lookup(KNOWN, 10, "aa", 7))
        self.assertEqual(self.cache.lookup("/roms/b.nes"), Lookup(UNKNOWN, None, "bb", 7))
        self.assertEqual(self.cache.lookup("/roms/c.nes"), Lookup(UNKNOWN, None, "", 7))
        self.assertEqual(self.cache.game_id_for("/roms/a.nes"), 10)
        # A list kept before the titles were still knows its games, but an
        # unknown file waits for the list fetched again (issue 1172 review).
        del self.cache._index["7"]["titles"]
        self.assertEqual(self.cache.lookup("/roms/a.nes"), Lookup(KNOWN, 10, "aa", 7))
        self.assertEqual(self.cache.lookup("/roms/b.nes"), Lookup(PENDING, None, "bb", 7))

    def test_titles_and_a_list_kept_without_them(self):
        self.assertEqual(self.cache.titles(7), {})
        self.cache.set_index(7, {"aa": 10}, {10: 24}, now=50, titles={10: "Ten", 11: "Eleven"})
        self.assertEqual(self.cache.titles(7), {10: "Ten", 11: "Eleven"})
        self.assertEqual(self.cache.index_age(7, 60), 10)
        # A list from before the titles were kept is fetched again.
        self.cache.set_index(3, {}, {}, now=50)
        self.assertEqual(self.cache.titles(3), {})
        del self.cache._index["3"]["titles"]
        self.assertIsNone(self.cache.index_age(3, 60))
        self.cache._index["3"]["titles"] = {"x": "junk", "4": 5, "5": "Five"}
        self.assertEqual(self.cache.titles(3), {5: "Five"})

    def test_versions_and_times(self):
        self.assertIsNone(self.cache.versions(10))
        self.assertIsNone(self.cache.times(10))
        rows = [{"md5": "aa", "name": "A (USA).nes", "labels": [], "patch_url": ""}]
        self.cache.set_versions(10, rows, now=5)
        self.cache.set_times(10, {"beat": 3600, "complete": None, "master": "x"}, now=6)
        self.assertEqual(self.cache.versions(10), (rows, 5))
        self.assertEqual(self.cache.times(10), ({"beat": 3600, "complete": None, "master": None}, 6))
        self.cache.save()
        again = AchievementsCache(self.file)
        self.assertEqual(again.versions(10), (rows, 5))
        self.assertEqual(again.times(10)[0]["beat"], 3600)
        # Sign-out keeps public data.
        again.clear_progress()
        self.assertEqual(again.versions(10), (rows, 5))

    def test_facts_are_kept_and_survive_a_reload(self):
        # Issue 1217: the game summary the game info lookup reads.
        self.assertIsNone(self.cache.facts(10))
        facts = {"developer": "Sonic Team", "genre": "Platformer"}
        self.cache.set_facts(10, facts, now=7)
        self.assertEqual(self.cache.facts(10), (facts, 7))
        self.cache.save()
        again = AchievementsCache(self.file)
        self.assertEqual(again.facts(10), (facts, 7))
        again.clear_progress()
        self.assertEqual(again.facts(10), (facts, 7))
        # Odd entries read as what can be read.
        again._facts["2"] = {"facts": {"developer": 3, "genre": "Puzzle"}, "fetched_at": "x"}
        again._facts["3"] = {"facts": "junk"}
        self.assertEqual(again.facts(2), ({"genre": "Puzzle"}, 0))
        self.assertEqual(again.facts(3), ({}, 0))

    def test_odd_entries_read_as_empty(self):
        self.cache._versions["1"] = {"rows": ["junk", {"md5": "aa"}], "fetched_at": "x"}
        self.cache._times["1"] = {"times": "junk"}
        self.assertEqual(self.cache.versions(1), ([{"md5": "aa"}], 0))
        self.assertEqual(self.cache.times(1), ({}, 0))

    def test_links_are_saved_and_follow_the_file(self):
        self.assertIsNone(self.cache.link_for("/roms/a.nes"))
        self.cache.set_link("/roms/a.nes", 10)
        self.cache.set_link("/roms/b.nes", -3)
        self.assertEqual(self.cache.link_for("/roms/a.nes"), 10)
        # Anything below one is "not this game".
        self.assertEqual(self.cache.link_for("/roms/b.nes"), 0)
        # Not written at once: the caller saves off the main thread.
        self.assertIsNone(AchievementsCache(self.file).link_for("/roms/a.nes"))
        self.cache.save_if_dirty()
        again = AchievementsCache(self.file)
        self.assertEqual(again.link_for("/roms/a.nes"), 10)
        again.repath("/roms/a.nes", "/roms/z.nes")
        self.assertIsNone(again.link_for("/roms/a.nes"))
        self.assertEqual(again.link_for("/roms/z.nes"), 10)
        again.forget("/roms/z.nes")
        self.assertIsNone(again.link_for("/roms/z.nes"))
        again.clear_link("/roms/b.nes")
        self.assertIsNone(again.link_for("/roms/b.nes"))
        revision = again.revision
        again.clear_link("/roms/b.nes")
        again.repath("/roms/none", "/roms/other")
        again.forget("/roms/none")
        self.assertEqual(again.revision, revision)

    def test_a_hash_and_a_link_move_together(self):
        self.cache.remember_hash("/roms/a.nes", 7, (1, 2), "aa")
        self.cache.set_link("/roms/a.nes", 10)
        self.cache.repath("/roms/a.nes", "/roms/b.nes")
        self.assertEqual(self.cache.hash_for("/roms/b.nes", (1, 2)), (True, "aa"))
        self.assertEqual(self.cache.link_for("/roms/b.nes"), 10)
        self.cache.remember_hash("/roms/c.nes", 7, (1, 2), "cc")
        self.cache.repath("/roms/c.nes", "/roms/d.nes")
        self.assertIsNone(self.cache.link_for("/roms/d.nes"))

    def test_odd_links_in_the_file_are_ignored(self):
        self.file.write_text(json.dumps({"links": {"/roms/a.nes": 4, "/roms/b.nes": "x", "/roms/c.nes": -1}}))
        cache = AchievementsCache(self.file)
        self.assertEqual(cache.link_for("/roms/a.nes"), 4)
        self.assertIsNone(cache.link_for("/roms/b.nes"))
        self.assertIsNone(cache.link_for("/roms/c.nes"))


if __name__ == "__main__":
    unittest.main()
