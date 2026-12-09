"""Game info sources (issue 1217): the list, ScreenScraper, the offline
database. No network: ScreenScraper's client is patched, and the offline
database is a tiny file written here."""

import gc
import unittest
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from openemux.core import metadata_sources, screenscraper
from openemux.core.metadata_sources import (
    DEFAULT_METADATA_SOURCES,
    SOURCE_LIBRETRO,
    SOURCE_RETROACHIEVEMENTS,
    SOURCE_SCREENSCRAPER,
    UNAVAILABLE_NO_ACCOUNT,
    UNAVAILABLE_NO_DATA,
    UNAVAILABLE_SIGNED_OUT,
    GameQuery,
    enabled_ids,
    get_source,
    normalize_metadata_sources,
)
from openemux.core.metadata_sources.libretro import (
    FACTS_FILE,
    LibretroSource,
    facts_fields,
    parse_facts,
)
from openemux.core.metadata_sources.retroachievements import RetroAchievementsSource, release_date
from openemux.core.metadata_sources.retroachievements import facts_fields as ra_fields
from openemux.core.retroachievements_web import WebApi, WebApiError
from openemux.core.metadata_sources.screenscraper import ScreenScraperSource

CREDENTIALS = {"screenscraper_devid": "dev", "screenscraper_devpassword": "pw", "region_priority": ["USA"]}

HEADER = "console\tcrc32\tdeveloper\tpublisher\tgenre\tfranchise\treleaseyear\treleasemonth\tmaxusers\n"


def facts_file(directory, lines):
    path = Path(directory) / "game_facts.tsv"
    path.write_text("# a comment\n" + HEADER + "".join(line + "\n" for line in lines), encoding="utf-8")
    return path


class ListTests(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(normalize_metadata_sources(None), [dict(e) for e in DEFAULT_METADATA_SOURCES])
        self.assertEqual(
            normalize_metadata_sources(None, screenscraper_default=False),
            [{"id": SOURCE_SCREENSCRAPER, "enabled": False}, {"id": SOURCE_LIBRETRO, "enabled": True},
             {"id": SOURCE_RETROACHIEVEMENTS, "enabled": True}],
        )

    def test_order_and_switches_kept_junk_dropped(self):
        stored = [
            "junk",
            {"id": "nope"},
            {"id": SOURCE_LIBRETRO, "enabled": False},
            {"id": SOURCE_LIBRETRO, "enabled": True},
        ]
        self.assertEqual(
            normalize_metadata_sources(stored, screenscraper_default=False),
            [{"id": SOURCE_LIBRETRO, "enabled": False}, {"id": SOURCE_SCREENSCRAPER, "enabled": False},
             {"id": SOURCE_RETROACHIEVEMENTS, "enabled": True}],
        )
        # A stored entry wins over the artwork default.
        self.assertEqual(
            normalize_metadata_sources([{"id": SOURCE_SCREENSCRAPER}], screenscraper_default=False)[0],
            {"id": SOURCE_SCREENSCRAPER, "enabled": True},
        )

    def test_enabled_ids(self):
        self.assertEqual(enabled_ids(None), [SOURCE_SCREENSCRAPER, SOURCE_LIBRETRO, SOURCE_RETROACHIEVEMENTS])
        settings = {"metadata_sources": [{"id": SOURCE_LIBRETRO, "enabled": True},
                                         {"id": SOURCE_SCREENSCRAPER, "enabled": False},
                                         {"id": SOURCE_RETROACHIEVEMENTS, "enabled": False}]}
        self.assertEqual(enabled_ids(settings), [SOURCE_LIBRETRO])

    def test_get_source_is_one_instance(self):
        with patch.dict(metadata_sources._instances, clear=True):
            self.assertIsInstance(get_source(SOURCE_SCREENSCRAPER), ScreenScraperSource)
            self.assertIsInstance(get_source(SOURCE_LIBRETRO), LibretroSource)
            self.assertIsInstance(get_source(SOURCE_RETROACHIEVEMENTS), RetroAchievementsSource)
            self.assertIs(get_source(SOURCE_LIBRETRO), get_source(SOURCE_LIBRETRO))
            with self.assertRaises(KeyError):
                get_source("nope")


class ScreenScraperSourceTests(unittest.TestCase):
    def setUp(self):
        self.source = ScreenScraperSource()
        self.game = GameQuery("GBA", "Game", "/roms/GBA/Game.gba")

    def ask(self, answer, ids=None):
        with patch.object(screenscraper, "lookup_game", return_value=answer) as call:
            result = self.source.lookup(self.game, ids or {}, None, settings=CREDENTIALS)
        return result, call

    def test_unavailable_without_a_developer_credential(self):
        self.assertIsNone(self.source.unavailable(CREDENTIALS))
        with patch("openemux.core.cover_sync.embedded_credentials.get_embedded_dev_credentials",
                   return_value=("", "")):
            self.assertEqual(self.source.unavailable({}), UNAVAILABLE_NO_ACCOUNT)
            self.assertEqual(self.source.unavailable(None), UNAVAILABLE_NO_ACCOUNT)

    def test_run_and_problem(self):
        run = self.source.new_run()
        self.assertIsInstance(run, screenscraper.ScreenScraperRun)
        self.assertIsNone(self.source.problem(run))
        run.note_status(430)
        self.assertEqual(self.source.problem(run), screenscraper.PROBLEM_QUOTA)
        self.assertIsNone(self.source.problem(None))

    def test_a_sure_match_keeps_the_id(self):
        answer, call = self.ask(({"developer": "Square"}, "checksum", "ok", "42"), ids={SOURCE_SCREENSCRAPER: "42"})
        self.assertEqual(answer, ({"developer": "Square"}, {SOURCE_SCREENSCRAPER: "42"}, "checksum", "found"))
        self.assertEqual(call.call_args.kwargs["game_id"], "42")
        self.assertEqual(call.call_args.kwargs["region_priority"], ["USA"])
        answer, _call = self.ask(({}, "id", "ok", "42"))
        self.assertEqual(answer.ids, {SOURCE_SCREENSCRAPER: "42"})

    def test_a_match_by_name_keeps_none(self):
        answer, _call = self.ask(({"developer": "Square"}, "name", "ok", "42"))
        self.assertEqual((answer.ids, answer.by), ({}, "name"))
        answer, _call = self.ask(({}, "checksum", "ok", ""))
        self.assertEqual(answer.ids, {})

    def test_a_kept_id_that_did_not_answer_is_stale(self):
        # Review of issue 1217: an empty id tells the store to drop it.
        known = {SOURCE_SCREENSCRAPER: "42"}
        answer, _call = self.ask(({"developer": "Square"}, "name", "ok", "7"), ids=known)
        self.assertEqual(answer.ids, {SOURCE_SCREENSCRAPER: ""})
        answer, _call = self.ask(({}, None, screenscraper.STATUS_NOT_FOUND, ""), ids=known)
        self.assertEqual(answer.ids, {SOURCE_SCREENSCRAPER: ""})
        answer, _call = self.ask(({"developer": "Square"}, "checksum", "ok", "7"), ids=known)
        self.assertEqual(answer.ids, {SOURCE_SCREENSCRAPER: "7"})
        # No answer at all says nothing about the id.
        answer, _call = self.ask(({}, None, screenscraper.STATUS_QUOTA, ""), ids=known)
        self.assertEqual(answer.ids, {})

    def test_not_found_and_errors(self):
        answer, _call = self.ask(({}, None, screenscraper.STATUS_NOT_FOUND, ""))
        self.assertEqual(answer, ({}, {}, None, "not_found"))
        answer, _call = self.ask(({}, None, screenscraper.STATUS_QUOTA, ""))
        self.assertEqual(answer.status, "error")

    def test_no_settings_and_its_own_opener(self):
        opener = object()
        source = ScreenScraperSource(opener=opener)
        with patch.object(screenscraper, "lookup_game", return_value=({}, None, "not_found", "")) as call:
            source.lookup(GameQuery("GBA", None, None), None, None)
        self.assertIs(call.call_args.kwargs["opener"], opener)
        self.assertIsNone(call.call_args.kwargs["region_priority"])
        self.assertEqual(call.call_args.args[2], "")


class FactsParsingTests(unittest.TestCase):
    def test_fields(self):
        row = {"developer": "Nintendo", "publisher": "Nintendo", "genre": "Platform", "franchise": "Mario",
               "releaseyear": "1990", "releasemonth": "11", "maxusers": "2"}
        self.assertEqual(
            facts_fields(row),
            {"developer": "Nintendo", "publisher": "Nintendo", "genre": "Platform", "series": "Mario",
             "release_date": "1990-11", "players": "1-2"},
        )
        self.assertEqual(facts_fields({"releaseyear": "1990", "releasemonth": "13", "maxusers": "1"}),
                         {"release_date": "1990", "players": "1"})
        self.assertEqual(facts_fields({"releaseyear": "90", "maxusers": "0"}), {})
        self.assertEqual(facts_fields({}), {})

    def test_lines(self):
        table = parse_facts([
            "# header",
            "",
            HEADER,
            "GB\tabcd1234\tA\t\t\t\t\t\t\n",
            "GB\t00000000\t\t\t\t\t\t\t\n",
            "GB\ttoo\tfew\n",
        ])
        self.assertEqual(table, {"GB": {"ABCD1234": {"developer": "A"}}})


class LibretroSourceTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.rom = self.dir / "Game.gb"
        self.rom.write_bytes(b"a game boy rom")
        self.crc = format(zlib.crc32(b"a game boy rom") & 0xFFFFFFFF, "08X")
        self.source = LibretroSource(facts_file(self.dir, [
            f"GB\t{self.crc}\tNintendo\tNintendo\tPuzzle\t\t1989\t6\t2",
            "ARCADE\tDEADBEEF\tCapcom\t\t\t\t\t\t",
        ]))

    def test_the_shipped_file_is_found(self):
        self.assertTrue(FACTS_FILE.is_file())
        self.assertIsNone(LibretroSource().unavailable({}))

    def test_found_by_the_crc(self):
        answer = self.source.lookup(GameQuery("GB", "Game", str(self.rom)), {}, self.source.new_run())
        self.assertEqual(answer.status, "found")
        self.assertEqual(answer.by, "checksum")
        self.assertEqual(answer.ids, {})
        self.assertEqual(answer.fields["release_date"], "1989-06")
        self.assertEqual(answer.fields["players"], "1-2")
        # The table is read once.
        with patch("builtins.open", side_effect=AssertionError("read again")):
            self.assertEqual(self.source.lookup(GameQuery("GB", "", str(self.rom)), {}, None).status, "found")

    def test_not_found(self):
        other = self.dir / "Other.gb"
        other.write_bytes(b"another rom")
        for game in (
            GameQuery("GB", "Other", str(other)),
            GameQuery("GBA", "Game", str(self.rom)),  # no line for the console
            GameQuery("GB", "Game", None),
            GameQuery("ARCADE", "set", str(self.rom)),  # arcade keeps its own list
            GameQuery("GB", "Gone", str(self.dir / "gone.gb")),
        ):
            self.assertEqual(self.source.lookup(game, {}, None).status, "not_found", game)

    def test_a_disc_image_is_never_read(self):
        # Review of issue 1217: a multi-gigabyte .chd is not hashed for a
        # CRC the database could never list.
        disc = self.dir / "Game.CHD"
        disc.write_bytes(b"a game boy rom")
        with patch("openemux.core.metadata_sources.libretro.rom_identity") as identity:
            answer = self.source.lookup(GameQuery("GB", "Game", str(disc)), {}, None)
        identity.assert_not_called()
        self.assertEqual(answer.status, "not_found")

    def test_a_missing_file(self):
        source = LibretroSource(self.dir / "missing.tsv")
        self.assertEqual(source.unavailable({}), UNAVAILABLE_NO_DATA)
        self.assertEqual(source.table(), {})
        self.assertIsNone(source.problem(None))
        self.assertEqual(source.lookup(GameQuery("GB", "Game", str(self.rom)), {}, None).status, "not_found")


class _Store:
    def __init__(self, signed_in=True):
        self.signed_in = signed_in

    def is_signed_in(self):
        return self.signed_in

    def get_web_api_key(self):
        return "key" if self.signed_in else ""

    def get_username(self):
        return "player"


class _Cache:
    """The achievements cache, as the source reads it."""

    def __init__(self, hashes=None, links=None, facts=None):
        self.hashes = hashes or {}
        self.links = links or {}
        self.stored = dict(facts or {})
        self.saved = 0

    def game_id_for(self, path):
        return self.hashes.get(path)

    def link_for(self, path):
        return self.links.get(path)

    def facts(self, game_id):
        return self.stored.get(game_id)

    def set_facts(self, game_id, facts, now):
        self.stored[game_id] = (facts, now)

    def save_if_dirty(self):
        self.saved += 1


class _Library:
    def __init__(self, store=None, cache=None, opener=None):
        self.store = store or _Store()
        self.cache = cache or _Cache()
        self._opener = opener


class _Client:
    def __init__(self, answer=None, error=None):
        self.answer = answer or {}
        self.error = error
        self.asked = []

    def game_facts(self, game_id):
        self.asked.append(game_id)
        if self.error:
            raise self.error
        return self.answer


SONIC = {"developer": "Sonic Team", "publisher": "Sega", "genre": "Platformer",
         "released": "1991-06-23 00:00:00", "granularity": "day"}
NOW = 10_000_000.0


class RetroAchievementsFieldsTests(unittest.TestCase):
    def test_the_release_date_is_as_precise_as_it_says(self):
        self.assertEqual(release_date("1991-06-23 00:00:00", "day"), "1991-06-23")
        self.assertEqual(release_date("1991-06-23 00:00:00", ""), "1991-06-23")
        self.assertEqual(release_date("1991-06-01 00:00:00", "month"), "1991-06")
        self.assertEqual(release_date("1991-01-01 00:00:00", "year"), "1991")
        self.assertEqual(release_date("", "day"), "")
        self.assertEqual(release_date(None, None), "")
        self.assertEqual(release_date("June 1991", "month"), "")

    def test_fields(self):
        self.assertEqual(ra_fields(SONIC), {"developer": "Sonic Team", "publisher": "Sega",
                                            "genre": "Platformer", "release_date": "1991-06-23"})
        self.assertEqual(ra_fields({"developer": "", "released": ""}), {})


class RetroAchievementsSourceTests(unittest.TestCase):
    def setUp(self):
        self.source = RetroAchievementsSource(clock=lambda: NOW)
        self.path = "/roms/MD/Sonic.md"
        self.game = GameQuery("MD", "Sonic", self.path)

    def attach(self, **kwargs):
        self.library = _Library(**kwargs)
        self.source.attach(self.library)
        return self.library

    def test_unavailable_detached_or_signed_out(self):
        self.assertEqual(self.source.unavailable({}), UNAVAILABLE_SIGNED_OUT)
        self.assertIsNone(self.source.new_run())
        self.attach(store=_Store(signed_in=False))
        self.assertEqual(self.source.unavailable({}), UNAVAILABLE_SIGNED_OUT)
        self.assertIsNone(self.source.new_run())
        self.attach()
        self.assertIsNone(self.source.unavailable(None))
        self.assertIsNone(self.source.problem(None))

    def test_the_run_is_one_paced_client_with_the_librarys_opener(self):
        opener = object()
        self.attach(opener=opener)
        client = self.source.new_run()
        self.assertIsInstance(client, WebApi)
        self.assertIs(client._opener, opener)
        self.assertEqual((client.username, client.api_key), ("player", "key"))

    def test_a_closed_window_lets_go(self):
        library = self.attach()
        self.assertIsNone(self.source.unavailable({}))
        del library, self.library
        gc.collect()
        self.assertEqual(self.source.unavailable({}), UNAVAILABLE_SIGNED_OUT)

    def test_found_by_the_files_hash_one_request_then_cached(self):
        self.attach(cache=_Cache(hashes={self.path: 1}))
        client = _Client(SONIC)
        answer = self.source.lookup(self.game, {}, client)
        self.assertEqual(answer, ({"developer": "Sonic Team", "publisher": "Sega", "genre": "Platformer",
                                   "release_date": "1991-06-23"}, {}, "checksum", "found"))
        self.assertEqual(client.asked, [1])
        self.assertEqual(self.library.cache.stored[1], (SONIC, NOW))
        self.assertEqual(self.library.cache.saved, 1)
        # Inside the week, nothing more is asked.
        self.source.lookup(self.game, {}, client)
        self.assertEqual(client.asked, [1])

    def test_the_users_pick_counts_as_the_game(self):
        self.attach(cache=_Cache(links={self.path: 7}))
        client = _Client(SONIC)
        answer = self.source.lookup(self.game, {}, client)
        self.assertEqual((answer.by, client.asked), ("id", [7]))

    def test_not_found(self):
        self.assertEqual(self.source.lookup(self.game, {}, None).status, "not_found")  # detached
        self.attach(cache=_Cache(hashes={self.path: 1}, links={"/other": 0}))
        client = _Client(SONIC)
        for game in (GameQuery("MD", "Sonic", None), GameQuery("MD", "Other", "/other")):
            self.assertEqual(self.source.lookup(game, {}, client).status, "not_found", game)
        self.assertEqual(client.asked, [])
        # A game RetroAchievements knows with nothing to tell.
        self.assertEqual(self.source.lookup(self.game, {}, _Client({"developer": ""})).status, "not_found")

    def test_an_old_copy_is_asked_again_and_kept_when_that_fails(self):
        old = ({"developer": "Old"}, NOW - 30 * 24 * 3600)
        self.attach(cache=_Cache(hashes={self.path: 1}, facts={1: old}))
        client = _Client(error=WebApiError("HTTP 500"))
        answer = self.source.lookup(self.game, {}, client)
        self.assertEqual((answer.status, answer.fields, client.asked), ("found", {"developer": "Old"}, [1]))
        self.assertEqual(self.library.cache.stored[1], old)
        fresh = self.source.lookup(self.game, {}, _Client(SONIC))
        self.assertEqual(fresh.fields["developer"], "Sonic Team")

    def test_errors(self):
        self.attach(cache=_Cache(hashes={self.path: 1}))
        answer = self.source.lookup(self.game, {}, _Client(error=WebApiError("HTTP 401")))
        self.assertEqual(answer, ({}, {}, None, "error"))
        # No run and signed out since: no client, nothing asked.
        self.library.store.signed_in = False
        self.assertEqual(self.source.lookup(self.game, {}, None).status, "error")

    def test_without_a_run_it_makes_its_own_client(self):
        self.attach(cache=_Cache(hashes={self.path: 1}))
        client = _Client(SONIC)
        with patch.object(RetroAchievementsSource, "new_run", return_value=client):
            self.assertEqual(self.source.lookup(self.game, {}, None).status, "found")
        self.assertEqual(client.asked, [1])


if __name__ == "__main__":
    unittest.main()
