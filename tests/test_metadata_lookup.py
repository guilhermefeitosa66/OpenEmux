"""Filling game metadata from its sources (issues 1024 and 1217). No network:
ScreenScraper's client is patched, and the offline database is a stand-in."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from openemux.core import metadata_lookup, metadata_sources, screenscraper
from openemux.core.game_metadata import MetadataStore
from openemux.core.metadata_sources import (
    SOURCE_LIBRETRO,
    SOURCE_RETROACHIEVEMENTS,
    SOURCE_SCREENSCRAPER,
    UNAVAILABLE_NO_ACCOUNT,
    UNAVAILABLE_NO_DATA,
    UNAVAILABLE_OFF,
    UNAVAILABLE_SIGNED_OUT,
    Answer,
)
from openemux.core.metadata_sources.retroachievements import RetroAchievementsSource
from tests.test_metadata_sources import SONIC, _Cache, _Client, _Library
from openemux.core.metadata_sources.screenscraper import ScreenScraperSource

CREDENTIALS = {"screenscraper_devid": "dev", "screenscraper_devpassword": "pw", "region_priority": ["USA"]}


def settings(*order, off=()):
    """Settings with the sources in ``order``, those in ``off`` switched off.
    RetroAchievements is off unless named (its own tests turn it on)."""
    entries = [{"id": source_id, "enabled": source_id not in off} for source_id in order]
    if SOURCE_RETROACHIEVEMENTS not in order:
        entries.append({"id": SOURCE_RETROACHIEVEMENTS, "enabled": False})
    return {**CREDENTIALS, "metadata_sources": entries}


ON = settings(SOURCE_SCREENSCRAPER, SOURCE_LIBRETRO)
SS_ONLY = settings(SOURCE_SCREENSCRAPER, SOURCE_LIBRETRO, off=(SOURCE_LIBRETRO,))
OFFLINE_ONLY = settings(SOURCE_SCREENSCRAPER, SOURCE_LIBRETRO, off=(SOURCE_SCREENSCRAPER,))
OFFLINE_FIRST = settings(SOURCE_LIBRETRO, SOURCE_SCREENSCRAPER)


def rom(name, added=0.0):
    return {"path": f"/roms/GBA/{name}.gba", "console": "GBA", "name": name, "added": added}


class FakeOffline:
    """The offline database, answering from a dict by game name."""

    id = SOURCE_LIBRETRO
    fields = ("developer", "genre")

    def __init__(self, answers=None, missing=False):
        self.answers = answers or {}
        self.missing = missing
        self.asked = []

    def unavailable(self, settings):
        return UNAVAILABLE_NO_DATA if self.missing else None

    def new_run(self):
        return None

    def problem(self, run):
        return None

    def lookup(self, game, ids, run, settings=None, opener=None):
        self.asked.append(game.name)
        fields = self.answers.get(game.name)
        if fields:
            return Answer(dict(fields), {}, "checksum", "found")
        return Answer({}, {}, None, "not_found")


class SourcesTestCase(unittest.TestCase):
    """The real ScreenScraper source (its client patched) and a fake offline
    database, in a store of its own."""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.store = MetadataStore(Path(self._tmp.name) / "game_metadata.json")
        self.offline = FakeOffline()
        patcher = patch.dict(
            metadata_sources._instances,
            {SOURCE_SCREENSCRAPER: ScreenScraperSource(), SOURCE_LIBRETRO: self.offline},
            clear=True,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def screenscraper(self, *answers, side_effect=None):
        """Patch ScreenScraper's client: ``answers`` are ``(fields, by,
        status[, id])``, one per request."""
        if side_effect is None:
            queue = [answer + ("",) * (4 - len(answer)) for answer in answers]
            side_effect = lambda *a, **k: queue.pop(0)  # noqa: E731
        return patch.object(screenscraper, "lookup_game", side_effect=side_effect)


class GateTests(SourcesTestCase):
    def test_available_when_any_source_can_run(self):
        self.assertTrue(metadata_lookup.lookup_available(ON))
        self.assertTrue(metadata_lookup.lookup_available(OFFLINE_ONLY))
        self.assertIsNone(metadata_lookup.unavailable_reason(SS_ONLY))

    def test_every_source_off(self):
        both_off = settings(SOURCE_SCREENSCRAPER, SOURCE_LIBRETRO, off=(SOURCE_SCREENSCRAPER, SOURCE_LIBRETRO))
        self.assertEqual(metadata_lookup.unavailable_reason(both_off), UNAVAILABLE_OFF)
        self.assertFalse(metadata_lookup.lookup_available(both_off))

    def test_screenscraper_without_a_credential(self):
        no_dev = {"metadata_sources": SS_ONLY["metadata_sources"]}
        with patch("openemux.core.cover_sync.embedded_credentials.get_embedded_dev_credentials",
                   return_value=("", "")):
            self.assertEqual(metadata_lookup.unavailable_reason(no_dev), UNAVAILABLE_NO_ACCOUNT)
            # With the offline database on as well, the lookup still runs.
            self.assertIsNone(metadata_lookup.unavailable_reason({"metadata_sources": ON["metadata_sources"]}))
            self.offline.missing = True
            self.assertEqual(
                metadata_lookup.unavailable_reason({"metadata_sources": ON["metadata_sources"]}),
                UNAVAILABLE_NO_ACCOUNT,
            )

    def test_the_offline_file_missing(self):
        self.offline.missing = True
        self.assertEqual(metadata_lookup.unavailable_reason(OFFLINE_ONLY), UNAVAILABLE_NO_DATA)
        self.assertEqual([s.id for s in metadata_lookup.usable_sources(ON)], [SOURCE_SCREENSCRAPER])


class RetroAchievementsGateTests(SourcesTestCase):
    """Issue 1217, phase 3: RetroAchievements needs someone signed in."""

    def test_signed_out_is_said_when_nothing_else_can_run(self):
        ra_only = settings(SOURCE_RETROACHIEVEMENTS, SOURCE_SCREENSCRAPER, SOURCE_LIBRETRO,
                           off=(SOURCE_SCREENSCRAPER, SOURCE_LIBRETRO))
        with patch.dict(metadata_sources._instances, {SOURCE_RETROACHIEVEMENTS: RetroAchievementsSource()}):
            self.assertEqual(metadata_lookup.unavailable_reason(ra_only), UNAVAILABLE_SIGNED_OUT)
            # With the offline database missing as well, signing in is the fix.
            self.offline.missing = True
            ra_and_offline = settings(SOURCE_RETROACHIEVEMENTS, SOURCE_LIBRETRO, SOURCE_SCREENSCRAPER,
                                      off=(SOURCE_SCREENSCRAPER,))
            self.assertEqual(metadata_lookup.unavailable_reason(ra_and_offline), UNAVAILABLE_SIGNED_OUT)


class RetroAchievementsLookupTests(SourcesTestCase):
    def test_it_fills_what_the_sources_above_left_empty(self):
        library = _Library(cache=_Cache(hashes={rom("Game")["path"]: 5}))
        source = RetroAchievementsSource()
        source.attach(library)
        client = _Client(SONIC)
        every = settings(SOURCE_SCREENSCRAPER, SOURCE_LIBRETRO, SOURCE_RETROACHIEVEMENTS)
        self.offline.answers = {"Game": {"genre": "Action"}}
        with patch.dict(metadata_sources._instances, {SOURCE_RETROACHIEVEMENTS: source}), \
                patch.object(RetroAchievementsSource, "new_run", return_value=client), \
                self.screenscraper(({"developer": "Sega AM7"}, "checksum", "ok")):
            fields, record = metadata_lookup.fetch_fields(rom("Game"), every)
        self.assertEqual(fields, {"developer": "Sega AM7", "genre": "Action", "publisher": "Sega",
                                  "release_date": "1991-06-23"})
        self.assertEqual(record["fields"]["publisher"], SOURCE_RETROACHIEVEMENTS)
        self.assertEqual(record["sources"][SOURCE_RETROACHIEVEMENTS]["by"], "checksum")
        self.assertEqual(client.asked, [5])


class PendingTests(SourcesTestCase):
    def test_only_new_games_never_looked_up(self):
        old, new, done = rom("Old", 10.0), rom("New", 200.0), rom("Done", 300.0)
        self.store.merge_lookup(done["path"], {}, lookup={"status": "not_found"})
        self.assertEqual(metadata_lookup.pending_automatic([old, new, done], self.store, 100.0), [new])
        self.assertEqual(metadata_lookup.pending_automatic([new], self.store, 0), [])
        self.assertEqual(metadata_lookup.pending_automatic([{"path": "/x", "added": None}], self.store, 1.0), [])
        # A game the library already held is not new, whatever its ctime says.
        self.assertEqual(metadata_lookup.pending_automatic([new], self.store, 100.0, {new["path"]}), [])


class LookupOneTests(SourcesTestCase):
    def lookup(self, *answers, settings_=SS_ONLY, **kwargs):
        with self.screenscraper(*answers) as call:
            result = metadata_lookup.lookup_one(rom("Game"), self.store, settings_, **kwargs)
        return result, call

    def test_found_fills_and_records(self):
        (changed, record), call = self.lookup(({"title": "Other", "developer": "Square"}, "checksum", "ok", "9"))
        self.assertEqual(changed, ["developer"])
        outcome = record["sources"][SOURCE_SCREENSCRAPER]
        self.assertEqual((outcome["status"], outcome["by"]), ("found", "checksum"))
        self.assertEqual(record["ids"], {SOURCE_SCREENSCRAPER: "9"})
        self.assertEqual(record["fields"], {"developer": SOURCE_SCREENSCRAPER})
        path = rom("Game")["path"]
        self.assertEqual(self.store.get(path), {"developer": "Square"})
        self.assertEqual(self.store.ids(path), {SOURCE_SCREENSCRAPER: "9"})
        self.assertEqual(self.store.sources(path), {"developer": SOURCE_SCREENSCRAPER})
        self.assertEqual(call.call_args.kwargs["region_priority"], ["USA"])

    def test_not_found_and_error_are_recorded(self):
        (_changed, record), _ = self.lookup(({}, None, screenscraper.STATUS_NOT_FOUND))
        self.assertEqual(record["sources"][SOURCE_SCREENSCRAPER]["status"], "not_found")
        self.assertNotIn("by", record["sources"][SOURCE_SCREENSCRAPER])
        (_changed, record), _ = self.lookup(({}, None, screenscraper.STATUS_QUOTA))
        self.assertEqual(record["sources"][SOURCE_SCREENSCRAPER]["status"], "error")

    def test_fetch_fields_writes_nothing(self):
        with self.screenscraper(({"title": "T", "developer": "Square"}, "name", "ok")):
            fields, record = metadata_lookup.fetch_fields(rom("Game"), SS_ONLY)
        self.assertEqual(fields, {"developer": "Square"})
        self.assertEqual(record["sources"][SOURCE_SCREENSCRAPER]["by"], "name")
        self.assertEqual(record["ids"], {})
        self.assertNotIn(rom("Game")["path"], self.store)

    def test_a_hack_version_goes_to_hack_version(self):
        # The stored switch (issue 1086): the version found is the hack's.
        self.store.set_fields(rom("Game")["path"], {"rom_hack": "1"})
        (changed, record), _ = self.lookup(({"version": "v1.2", "region": "USA"}, "name", "ok"))
        self.assertEqual(sorted(changed), ["hack_version", "region"])
        self.assertEqual(self.store.value(rom("Game")["path"], "hack_version"), "v1.2")
        self.assertEqual(self.store.value(rom("Game")["path"], "version"), "")
        self.assertEqual(record["fields"]["hack_version"], SOURCE_SCREENSCRAPER)

    def test_fetch_fields_routes_a_hack_version(self):
        answer = ({"version": "1.2"}, "name", "ok")
        with self.screenscraper(answer, answer, answer):
            plain, _ = metadata_lookup.fetch_fields(rom("Game"), SS_ONLY)
            asked, _ = metadata_lookup.fetch_fields(rom("Game"), SS_ONLY, hack=True)
            tagged, record = metadata_lookup.fetch_fields(rom("Game (Hack)"), SS_ONLY)
        self.assertEqual(plain, {"version": "1.2"})
        self.assertEqual(asked, {"hack_version": "1.2"})
        # A hack tag in the file name turns the switch on too.
        self.assertEqual(tagged, {"hack_version": "1.2", "rom_hack": "1"})
        self.assertEqual(record["fields"]["rom_hack"], SOURCE_SCREENSCRAPER)
        # Only when ScreenScraper answered: a failed lookup sets nothing.
        with self.screenscraper(({}, None, "error")):
            failed, _ = metadata_lookup.fetch_fields(rom("Game (Hack)"), SS_ONLY)
        self.assertEqual(failed, {})

    def test_a_source_with_nothing_left_to_give_is_not_asked(self):
        # Issue 1217: everything the offline database knows, ScreenScraper gave.
        with self.screenscraper(({"developer": "Square", "genre": "RPG"}, "checksum", "ok")):
            fields, record = metadata_lookup.fetch_fields(rom("Game"), ON)
        self.assertEqual(self.offline.asked, [])
        self.assertNotIn(SOURCE_LIBRETRO, record["sources"])
        self.assertEqual(fields, {"developer": "Square", "genre": "RPG"})
        with self.screenscraper(({"developer": "Square"}, "checksum", "ok")):
            metadata_lookup.fetch_fields(rom("Game"), ON)
        self.assertEqual(self.offline.asked, ["Game"])

    def test_a_rom_patch_is_a_hack_looked_up_by_name(self):
        # Issue 1169: the patch file's own checksum identifies nothing.
        patched = dict(rom("Game (Translation)"), path="/roms/GBA/Game (Translation).ips",
                       patch={"format": "ips", "base": "/roms/GBA/Game.gba"})
        self.offline.lookup = lambda game, *a, **k: self.offline.asked.append(game.path) or Answer({}, {}, None, "not_found")
        with self.screenscraper(({"version": "1.2"}, "name", "ok")) as lookup:
            fields, _ = metadata_lookup.fetch_fields(patched, ON)
        self.assertIsNone(lookup.call_args.kwargs["rom_path"])
        # The offline database, which only matches by checksum, gets no file either.
        self.assertEqual(self.offline.asked, [None])
        self.assertEqual(fields, {"hack_version": "1.2", "rom_hack": "1"})

    def test_overwrite_is_passed_on(self):
        self.store.set_fields(rom("Game")["path"], {"developer": "Mine"})
        (changed, _record), _ = self.lookup(({"developer": "Square"}, "name", "ok"), overwrite=True)
        self.assertEqual(changed, ["developer"])

    def test_the_quota_is_screenscrapers_run(self):
        run = screenscraper.ScreenScraperRun()
        with self.screenscraper(({}, None, "not_found")) as call:
            metadata_lookup.fetch_fields(rom("Game"), SS_ONLY, quota=run)
        self.assertIs(call.call_args.kwargs["quota"], run)


class StoredIdTests(SourcesTestCase):
    def test_a_known_id_is_sent_and_kept(self):
        path = rom("Game")["path"]
        with self.screenscraper(({"developer": "A"}, "checksum", "ok", "42")):
            metadata_lookup.lookup_one(rom("Game"), self.store, SS_ONLY)
        self.store.repath(path, "/roms/GBA/Renamed.gba")
        renamed = dict(rom("Game"), path="/roms/GBA/Renamed.gba")
        with self.screenscraper(({"developer": "A"}, "id", "ok", "42")) as call:
            metadata_lookup.lookup_one(renamed, self.store, SS_ONLY)
        self.assertEqual(call.call_args.kwargs["game_id"], "42")
        self.assertEqual(self.store.ids(renamed["path"]), {SOURCE_SCREENSCRAPER: "42"})
        self.assertEqual(self.store.lookup(renamed["path"])[SOURCE_SCREENSCRAPER]["by"], "id")

    def test_a_stale_id_is_dropped(self):
        # Review of issue 1217: an id ScreenScraper no longer knows is not
        # sent again on every lookup.
        path = rom("Game")["path"]
        self.store.merge_lookup(path, {}, lookup={"sources": {}, "ids": {SOURCE_SCREENSCRAPER: "42"}})
        with self.screenscraper(({"developer": "A"}, "name", "ok", "99")):
            metadata_lookup.lookup_one(rom("Game"), self.store, SS_ONLY)
        self.assertEqual(self.store.ids(path), {})
        self.assertEqual(self.store.value(path, "developer"), "A")

    def test_a_stale_id_dropped_on_not_found_and_kept_on_error(self):
        path = rom("Game")["path"]
        self.store.merge_lookup(path, {}, lookup={"sources": {}, "ids": {SOURCE_SCREENSCRAPER: "42"}})
        with self.screenscraper(({}, None, screenscraper.STATUS_QUOTA)):
            metadata_lookup.lookup_one(rom("Game"), self.store, SS_ONLY)
        self.assertEqual(self.store.ids(path), {SOURCE_SCREENSCRAPER: "42"})
        with self.screenscraper(({}, None, screenscraper.STATUS_NOT_FOUND)):
            metadata_lookup.lookup_one(rom("Game"), self.store, SS_ONLY)
        self.assertEqual(self.store.ids(path), {})

    def test_fetch_many_reads_the_ids_from_the_store(self):
        self.store.merge_lookup(rom("A")["path"], {}, lookup={"sources": {}, "ids": {SOURCE_SCREENSCRAPER: "7"}})
        with self.screenscraper(({}, None, "not_found")) as call:
            metadata_lookup.fetch_many([rom("A")], SS_ONLY, store=self.store)
        self.assertEqual(call.call_args.kwargs["game_id"], "7")


class SourceOrderTests(SourcesTestCase):
    def test_the_first_source_with_a_value_wins_field_by_field(self):
        self.offline.answers = {"Game": {"developer": "Offline Dev", "genre": "Puzzle"}}
        with self.screenscraper(({"developer": "SS Dev", "region": "USA"}, "checksum", "ok", "1")):
            fields, record = metadata_lookup.fetch_fields(rom("Game"), ON)
        self.assertEqual(fields, {"developer": "SS Dev", "region": "USA", "genre": "Puzzle"})
        self.assertEqual(
            record["fields"],
            {"developer": SOURCE_SCREENSCRAPER, "region": SOURCE_SCREENSCRAPER, "genre": SOURCE_LIBRETRO},
        )
        self.assertEqual(set(record["sources"]), {SOURCE_SCREENSCRAPER, SOURCE_LIBRETRO})

    def test_offline_first(self):
        self.offline.answers = {"Game": {"developer": "Offline Dev"}}
        with self.screenscraper(({"developer": "SS Dev", "region": "USA"}, "checksum", "ok")):
            fields, record = metadata_lookup.fetch_fields(rom("Game"), OFFLINE_FIRST)
        self.assertEqual(fields, {"developer": "Offline Dev", "region": "USA"})
        self.assertEqual(record["fields"]["developer"], SOURCE_LIBRETRO)

    def test_screenscraper_off_asks_only_offline(self):
        self.offline.answers = {"Game": {"genre": "Puzzle"}}
        with self.screenscraper() as call:
            fields, record = metadata_lookup.fetch_fields(rom("Game"), OFFLINE_ONLY)
        call.assert_not_called()
        self.assertEqual(fields, {"genre": "Puzzle"})
        self.assertEqual(list(record["sources"]), [SOURCE_LIBRETRO])

    def test_the_title_is_never_taken(self):
        self.offline.answers = {"Game": {"title": "Theirs", "genre": "Puzzle"}}
        fields, _record = metadata_lookup.fetch_fields(rom("Game"), OFFLINE_ONLY)
        self.assertEqual(fields, {"genre": "Puzzle"})


class RunTests(SourcesTestCase):
    def test_every_game_is_asked_and_counted(self):
        progress = []
        with self.screenscraper(({"developer": "A"}, "checksum", "ok"), ({}, None, "not_found")):
            summary = metadata_lookup.run_lookup(
                [rom("A"), rom("B")], self.store, SS_ONLY, progress=lambda done, total: progress.append((done, total))
            )
        self.assertEqual(progress, [(1, 2), (2, 2)])
        self.assertEqual(
            summary,
            {"done": 2, "total": 2, "found": 1, "filled": 1, "offline": 0, "cancelled": False, "problem": None},
        )

    def test_cancel_stops_before_the_next_game(self):
        with self.screenscraper() as call:
            summary = metadata_lookup.run_lookup([rom("A")], self.store, ON, should_cancel=lambda: True)
        call.assert_not_called()
        self.assertTrue(summary["cancelled"])

    def test_a_closed_latch_stops_a_screenscraper_only_run(self):
        def answer(*args, quota=None, **kwargs):
            quota.note_status(430)
            return {}, None, screenscraper.STATUS_QUOTA, ""

        with self.screenscraper(side_effect=answer) as call:
            summary = metadata_lookup.run_lookup([rom("A"), rom("B")], self.store, SS_ONLY)
        self.assertEqual(call.call_count, 1)
        self.assertEqual((summary["done"], summary["problem"]), (1, screenscraper.PROBLEM_QUOTA))

    def test_out_of_quota_the_run_goes_on_offline(self):
        self.offline.answers = {"A": {"genre": "Puzzle"}, "B": {"genre": "Racing"}}

        def answer(*args, quota=None, **kwargs):
            quota.note_status(430)
            return {}, None, screenscraper.STATUS_QUOTA, ""

        with self.screenscraper(side_effect=answer):
            summary = metadata_lookup.run_lookup([rom("A"), rom("B")], self.store, ON)
        self.assertEqual(self.offline.asked, ["A", "B"])
        self.assertEqual((summary["done"], summary["filled"], summary["offline"]), (2, 2, 2))
        self.assertEqual(summary["problem"], screenscraper.PROBLEM_QUOTA)
        self.assertEqual(self.store.value(rom("B")["path"], "genre"), "Racing")

    def test_after_the_quota_closes_screenscraper_is_not_asked_nor_recorded(self):
        # Review of issue 1217: a game ScreenScraper was never asked about
        # keeps no ScreenScraper record, so a later pass still asks it.
        self.offline.answers = {"A": {"genre": "Puzzle"}, "B": {"genre": "Racing"}}

        def answer(*args, quota=None, **kwargs):
            quota.note_status(430)
            return {}, None, screenscraper.STATUS_QUOTA, ""

        with self.screenscraper(side_effect=answer) as call:
            metadata_lookup.run_lookup([rom("A"), rom("B")], self.store, ON)
        self.assertEqual(call.call_count, 1)
        self.assertIn(SOURCE_SCREENSCRAPER, self.store.lookup(rom("A")["path"]))
        self.assertEqual(list(self.store.lookup(rom("B")["path"])), [SOURCE_LIBRETRO])

    def test_worst_problem_of_no_runs(self):
        self.assertIsNone(metadata_lookup.worst_problem(None))
        self.assertIsNone(metadata_lookup.worst_problem({SOURCE_LIBRETRO: None}))


class FetchManyTests(SourcesTestCase):
    def test_answers_come_back_and_only_records_are_kept(self):
        progress = []
        with self.screenscraper(({"title": "T", "developer": "A"}, "checksum", "ok"), ({}, None, "not_found")):
            found, records, summary = metadata_lookup.fetch_many(
                [rom("A"), rom("B")], SS_ONLY, progress=lambda done, total: progress.append((done, total))
            )
        self.assertEqual(found, {rom("A")["path"]: {"developer": "A"}})
        self.assertEqual(progress, [(1, 2), (2, 2)])
        self.assertEqual(
            summary,
            {"done": 2, "total": 2, "found": 1, "filled": 1, "offline": 0, "cancelled": False, "problem": None},
        )
        self.assertEqual(records[rom("A")["path"]]["sources"][SOURCE_SCREENSCRAPER]["status"], "found")
        self.assertEqual(records[rom("B")["path"]]["sources"][SOURCE_SCREENSCRAPER]["status"], "not_found")
        # Nothing written, not even the records: the editor keeps them on Apply.
        self.assertNotIn(rom("A")["path"], self.store)

    def test_cancel_and_latch_stop_it(self):
        with self.screenscraper() as call:
            found, _records, summary = metadata_lookup.fetch_many([rom("A")], SS_ONLY, should_cancel=lambda: True)
        call.assert_not_called()
        self.assertEqual(found, {})
        self.assertTrue(summary["cancelled"])

        def answer(*args, quota=None, **kwargs):
            quota.note_status(430)
            return {}, None, screenscraper.STATUS_QUOTA, ""

        with self.screenscraper(side_effect=answer) as call:
            _found, _records, summary = metadata_lookup.fetch_many([rom("A"), rom("B")], SS_ONLY)
        self.assertEqual(call.call_count, 1)
        self.assertEqual(summary["problem"], screenscraper.PROBLEM_QUOTA)

    def test_offline_answers_count(self):
        self.offline.answers = {"A": {"genre": "Puzzle"}}
        found, _records, summary = metadata_lookup.fetch_many([rom("A")], OFFLINE_ONLY)
        self.assertEqual(found, {rom("A")["path"]: {"genre": "Puzzle"}})
        self.assertEqual(summary["offline"], 1)

    def test_only_the_offline_database_alone_counts_as_offline(self):
        # Issue 1217: a game RetroAchievements filled, online, is not one
        # "from the offline database only".
        def counted(*sources):
            summary = metadata_lookup._new_summary(1)
            record = {"sources": {source: {"status": "found"} for source in sources}}
            metadata_lookup._count(summary, record, ["genre"])
            return summary["offline"]

        self.assertEqual(counted(SOURCE_LIBRETRO), 1)
        self.assertEqual(counted(SOURCE_RETROACHIEVEMENTS), 0)
        self.assertEqual(counted(SOURCE_LIBRETRO, SOURCE_RETROACHIEVEMENTS), 0)
        self.assertEqual(counted(SOURCE_SCREENSCRAPER, SOURCE_LIBRETRO), 0)


if __name__ == "__main__":
    unittest.main()
