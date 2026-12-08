"""ScreenScraper as a source of game metadata (issue 1024). No network."""

import json
import unittest
import urllib.error
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from openemux.core import screenscraper
from openemux.core.screenscraper import (
    ScreenScraperCredentials,
    ScreenScraperRun,
    fetch_game,
    lookup_game_metadata,
    parse_game_metadata,
)

FULL_PAYLOAD = {
    "response": {
        "jeu": {
            "noms": [
                {"region": "jp", "text": "Pocket Monsters LeafGreen"},
                {"region": "us", "text": "Pokemon LeafGreen"},
                {"region": "us"},
                "junk",
            ],
            "developpeur": {"id": "1", "text": "Game Freak"},
            "editeur": {"id": "2", "text": " Nintendo "},
            "joueurs": {"text": "1-2"},
            "dates": [{"region": "jp", "text": "2004-01-29"}, {"region": "us", "text": "2004-09-07"}],
            "genres": [
                {"principale": "0", "noms": [{"langue": "en", "text": "Adventure"}]},
                {"principale": "1", "noms": [{"langue": "fr", "text": "Jeu de role"}, {"langue": "en", "text": "Role-playing"}]},
            ],
            "familles": [{"noms": [{"langue": "fr", "text": "Pokemon"}]}],
            "rom": {
                "romfilename": "Pokemon - LeafGreen Version (USA, Europe) (Rev 1).gba",
                "romserial": "AGB-BPGE-USA",
                "regions": {"regions_shortname": ["us", "eu", "xx"]},
                "langues": {"langues_shortname": ["en"]},
            },
        }
    }
}


def creds():
    return ScreenScraperCredentials(devid="dev", devpassword="pw")


class _Response:
    def __init__(self, payload):
        self.body = json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self.body


class ParseTests(unittest.TestCase):
    def test_a_full_answer(self):
        self.assertEqual(
            parse_game_metadata(FULL_PAYLOAD),
            {
                "title": "Pokemon LeafGreen",
                "developer": "Game Freak",
                "publisher": "Nintendo",
                "players": "1-2",
                "release_date": "2004-09-07",
                "genre": "Role-playing",
                "series": "Pokemon",
                "product_code": "AGB-BPGE-USA",
                "region": "USA, Europe, XX",
                "languages": "En",
                "version": "Rev 1",
            },
        )

    def test_region_names_in_english_win_and_roms_list_is_read(self):
        payload = {
            "response": {
                "jeu": {
                    "genres": [{"noms": [{"langue": "en", "text": "Platform"}]}, "junk"],
                    "familles": [{"noms": []}],
                    "roms": ["junk", {"regions": {"regions_en": ["World"]}, "romfilename": "Sonic (v1.1).md"}],
                }
            }
        }
        self.assertEqual(
            parse_game_metadata(payload),
            {"genre": "Platform", "region": "World", "version": "v1.1"},
        )

    def test_a_rom_flagged_as_a_hack(self):
        payload = {"response": {"jeu": {"rom": {"hack": "1", "romfilename": "Monomyth (v1.2).gba"}}}}
        self.assertEqual(parse_game_metadata(payload), {"version": "v1.2", "rom_hack": "1"})
        payload["response"]["jeu"]["rom"]["hack"] = "0"
        self.assertEqual(parse_game_metadata(payload), {"version": "v1.2"})

    def test_anything_malformed_is_skipped(self):
        for payload in (
            None,
            "text",
            {},
            {"response": "x"},
            {"response": {"jeu": "x"}},
            {"response": {"jeu": {"noms": "x", "dates": [5], "genres": "x", "developpeur": True,
                                  "joueurs": {"text": ["x"]}, "rom": "x", "roms": "x",
                                  "familles": [{"noms": "x"}]}}},
            {"response": {"jeu": {"rom": {"regions": {"regions_shortname": "us"}, "langues": "en"}}}},
        ):
            self.assertIn(parse_game_metadata(payload), ({},), payload)

    def test_numbers_are_read_as_text(self):
        payload = {"response": {"jeu": {"joueurs": {"text": 2}}}}
        self.assertEqual(parse_game_metadata(payload), {"players": "2"})


class FetchTests(unittest.TestCase):
    def setUp(self):
        patcher = patch("openemux.core.screenscraper.throttle")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_without_credentials_nothing_is_asked(self):
        run = ScreenScraperRun()
        self.assertEqual(
            fetch_game(None, "GBA", "x.gba", quota=run), (None, screenscraper.STATUS_NO_CREDENTIALS)
        )
        self.assertEqual(
            fetch_game(creds(), "GBA", "x.gba", opener=lambda u, timeout=None: _Response({})),
            ({}, screenscraper.STATUS_OK),
        )

    def test_a_closed_latch_asks_nothing(self):
        run = ScreenScraperRun()
        run.note_status(430)
        self.assertEqual(fetch_game(creds(), "GBA", "x.gba", quota=run), (None, screenscraper.STATUS_QUOTA))

    def test_an_unmapped_console_asks_nothing(self):
        self.assertEqual(fetch_game(creds(), "NOPE", "x"), (None, screenscraper.STATUS_NOT_FOUND))

    def test_a_url_that_cannot_be_built(self):
        with patch("openemux.core.screenscraper.build_jeu_infos_url", return_value=None):
            self.assertEqual(fetch_game(creds(), "GBA", "x"), (None, screenscraper.STATUS_NO_CREDENTIALS))

    def test_by_name_sends_no_checksum(self):
        urls = []

        def opener(url, timeout=None):
            urls.append(url)
            return _Response({})

        with TemporaryDirectory() as tmp:
            rom = Path(tmp) / "Game.gba"
            rom.write_bytes(b"rom")
            fetch_game(creds(), "GBA", "Game", rom_path=str(rom), opener=opener, by_checksum=False)
            fetch_game(creds(), "GBA", "Game", rom_path=str(rom), opener=opener)
        self.assertNotIn("crc=", urls[0])
        self.assertIn("romnom=Game.gba", urls[0])
        self.assertIn("crc=", urls[1])

    def test_an_arcade_set_is_asked_for_by_its_file_name(self):
        # Issue 1142: under ScreenScraper's arcade system, never by checksum.
        urls = []

        def opener(url, timeout=None):
            urls.append(url)
            return _Response({})

        with TemporaryDirectory() as tmp:
            rom = Path(tmp) / "sf2.zip"
            rom.write_bytes(b"not read")
            fetch_game(creds(), "ARCADE", "Street Fighter II", rom_path=str(rom), opener=opener)
        self.assertEqual(screenscraper.get_screenscraper_system_id("ARCADE"), 75)
        self.assertIn("systemeid=75", urls[0])
        self.assertIn("romnom=sf2.zip", urls[0])
        self.assertNotIn("crc=", urls[0])
        self.assertNotIn("md5=", urls[0])

    def test_by_name_a_zip_is_named_after_the_rom_inside(self):
        import zipfile

        urls = []

        def opener(url, timeout=None):
            urls.append(url)
            return _Response({})

        with TemporaryDirectory() as tmp:
            archive = Path(tmp) / "Pack.zip"
            with zipfile.ZipFile(archive, "w") as handle:
                handle.writestr("Inner Game.gba", b"rom")
            fetch_game(creds(), "GBA", "Pack", rom_path=str(archive), opener=opener, by_checksum=False)
        self.assertIn("romnom=Inner+Game.gba", urls[0])
        self.assertNotIn("crc=", urls[0])


class LookupTests(unittest.TestCase):
    def setUp(self):
        patcher = patch("openemux.core.screenscraper.throttle")
        patcher.start()
        self.addCleanup(patcher.stop)
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.rom = Path(self._tmp.name) / "Game.gba"
        self.rom.write_bytes(b"rom")

    def test_by_checksum_first(self):
        urls = []

        def opener(url, timeout=None):
            urls.append(url)
            return _Response(FULL_PAYLOAD)

        fields, by, status = lookup_game_metadata(creds(), "GBA", "Game", rom_path=str(self.rom), opener=opener)
        self.assertEqual((by, status, fields["developer"]), ("checksum", "ok", "Game Freak"))
        self.assertEqual(len(urls), 1)

    def test_then_by_name(self):
        urls = []

        def opener(url, timeout=None):
            urls.append(url)
            if "crc=" in url:
                raise urllib.error.HTTPError(url, 404, "Not found", {}, None)
            return _Response(FULL_PAYLOAD)

        fields, by, _status = lookup_game_metadata(creds(), "GBA", "Game", rom_path=str(self.rom), opener=opener)
        self.assertEqual(by, "name")
        self.assertEqual(len(urls), 2)
        self.assertTrue(fields)

    def test_an_unknown_arcade_set_is_asked_for_once(self):
        # Issue 1142: both tries would send the same name; one is enough.
        urls = []

        def opener(url, timeout=None):
            urls.append(url)
            raise urllib.error.HTTPError(url, 404, "Not found", {}, None)

        with TemporaryDirectory() as tmp:
            rom = Path(tmp) / "unknownset.zip"
            rom.write_bytes(b"not read")
            _fields, by, _status = lookup_game_metadata(
                creds(), "ARCADE", "unknownset", rom_path=str(rom), opener=opener
            )
        self.assertIsNone(by)
        self.assertEqual(len(urls), 1)

    def test_neither_finds_it(self):
        def opener(url, timeout=None):
            raise urllib.error.HTTPError(url, 404, "Not found", {}, None)

        self.assertEqual(
            lookup_game_metadata(creds(), "GBA", "Game", rom_path=str(self.rom), opener=opener),
            ({}, None, screenscraper.STATUS_NOT_FOUND),
        )

    def test_an_error_does_not_fall_back_to_the_name(self):
        urls = []

        def opener(url, timeout=None):
            urls.append(url)
            raise urllib.error.HTTPError(url, 500, "Down", {}, None)

        result = lookup_game_metadata(creds(), "GBA", "Game", rom_path=str(self.rom), opener=opener)
        self.assertEqual(result, ({}, None, screenscraper.STATUS_UNREACHABLE))
        self.assertEqual(len(urls), 1)

    def test_without_a_file_only_the_name_is_asked(self):
        _fields, by, _status = lookup_game_metadata(
            creds(), "GBA", "Game", opener=lambda url, timeout=None: _Response(FULL_PAYLOAD)
        )
        self.assertEqual(by, "name")



class GameIdTests(unittest.TestCase):
    """Issue 1217: the game's ScreenScraper id, kept and asked for again."""

    def setUp(self):
        patcher = patch("openemux.core.screenscraper.throttle")
        patcher.start()
        self.addCleanup(patcher.stop)
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.rom = Path(self._tmp.name) / "Game.gba"
        self.rom.write_bytes(b"rom")

    def payload(self, game_id="19358"):
        payload = json.loads(json.dumps(FULL_PAYLOAD))
        payload["response"]["jeu"]["id"] = game_id
        return payload

    def test_parse_game_id(self):
        self.assertEqual(screenscraper.parse_game_id(self.payload()), "19358")
        self.assertEqual(screenscraper.parse_game_id(self.payload(19358)), "19358")
        self.assertEqual(screenscraper.parse_game_id(self.payload("x1")), "")
        self.assertEqual(screenscraper.parse_game_id({"response": {"jeu": "x"}}), "")
        self.assertEqual(screenscraper.parse_game_id({"response": []}), "")
        self.assertEqual(screenscraper.parse_game_id(None), "")

    def test_the_id_comes_back_with_a_match(self):
        result = screenscraper.lookup_game(
            creds(), "GBA", "Game", rom_path=str(self.rom), opener=lambda url, timeout=None: _Response(self.payload())
        )
        self.assertEqual(result[1:], ("checksum", "ok", "19358"))

    def test_a_known_id_is_asked_for_alone(self):
        urls = []

        def opener(url, timeout=None):
            urls.append(url)
            return _Response(self.payload())

        _fields, by, _status, game_id = screenscraper.lookup_game(
            creds(), "GB", "Game", rom_path=str(self.rom), opener=opener, game_id="19358"
        )
        self.assertEqual((by, game_id), ("id", "19358"))
        self.assertEqual(len(urls), 1)
        self.assertIn("gameid=19358", urls[0])
        for param in ("crc=", "md5=", "romtaille=", "systemeid=", "romnom="):
            self.assertNotIn(param, urls[0])

    def test_a_stale_id_falls_back_to_the_checksum(self):
        urls = []

        def opener(url, timeout=None):
            urls.append(url)
            if "gameid=" in url:
                raise urllib.error.HTTPError(url, 404, "Not found", {}, None)
            return _Response(self.payload("7"))

        _fields, by, _status, game_id = screenscraper.lookup_game(
            creds(), "GB", "Game", rom_path=str(self.rom), opener=opener, game_id="1"
        )
        # No Game Boy Color retry for the id: the id is the game, whatever the system.
        self.assertEqual((by, game_id, len(urls)), ("checksum", "7", 2))

    def test_nothing_found_has_no_id(self):
        def opener(url, timeout=None):
            raise urllib.error.HTTPError(url, 404, "Not found", {}, None)

        result = screenscraper.lookup_game(creds(), "GBA", "Game", rom_path=str(self.rom), opener=opener)
        self.assertEqual(result, ({}, None, screenscraper.STATUS_NOT_FOUND, ""))

    def test_build_url_with_a_game_id(self):
        url = screenscraper.build_jeu_infos_url(creds(), 12, "Game.gba", crc="AB", game_id="5")
        self.assertIn("gameid=5", url)
        self.assertNotIn("crc=", url)


if __name__ == "__main__":
    unittest.main()
