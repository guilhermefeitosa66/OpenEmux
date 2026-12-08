"""Game info sources (issue 1217): the list, ScreenScraper, the offline
database. No network: ScreenScraper's client is patched, and the offline
database is a tiny file written here."""

import unittest
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from openemux.core import metadata_sources, screenscraper
from openemux.core.metadata_sources import (
    DEFAULT_METADATA_SOURCES,
    SOURCE_LIBRETRO,
    SOURCE_SCREENSCRAPER,
    UNAVAILABLE_NO_ACCOUNT,
    UNAVAILABLE_NO_DATA,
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
            [{"id": SOURCE_SCREENSCRAPER, "enabled": False}, {"id": SOURCE_LIBRETRO, "enabled": True}],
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
            [{"id": SOURCE_LIBRETRO, "enabled": False}, {"id": SOURCE_SCREENSCRAPER, "enabled": False}],
        )
        # A stored entry wins over the artwork default.
        self.assertEqual(
            normalize_metadata_sources([{"id": SOURCE_SCREENSCRAPER}], screenscraper_default=False)[0],
            {"id": SOURCE_SCREENSCRAPER, "enabled": True},
        )

    def test_enabled_ids(self):
        self.assertEqual(enabled_ids(None), [SOURCE_SCREENSCRAPER, SOURCE_LIBRETRO])
        settings = {"metadata_sources": [{"id": SOURCE_LIBRETRO, "enabled": True},
                                         {"id": SOURCE_SCREENSCRAPER, "enabled": False}]}
        self.assertEqual(enabled_ids(settings), [SOURCE_LIBRETRO])

    def test_get_source_is_one_instance(self):
        with patch.dict(metadata_sources._instances, clear=True):
            self.assertIsInstance(get_source(SOURCE_SCREENSCRAPER), ScreenScraperSource)
            self.assertIsInstance(get_source(SOURCE_LIBRETRO), LibretroSource)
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


if __name__ == "__main__":
    unittest.main()
