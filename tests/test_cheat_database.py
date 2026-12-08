"""libretro's cheat database (issue 1214): names, matching, reading, download.

Never touches the network: the database is a small zip built here, and the
download reads it through a fake opener.
"""

import http.client
import io
import os
import threading
import unittest
import zipfile
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from openemux.core import cheat_database
from openemux.core.cheat_database import (
    CheatDatabase,
    CheatDatabaseError,
    DownloadCancelled,
    database_for,
    match_games,
    parse_entries,
    search_games,
    split_device,
)

SNES = "Nintendo - Super Nintendo Entertainment System"
PSP = "Sony - PlayStation Portable"

SMW_RAW = """cheats = 2

cheat0_desc = "Infinite Lives"
cheat0_code = "7E0DBE63"
cheat0_enable = false

cheat1_desc = "Infinite Coins"
cheat1_code = "7E0DBF63"
cheat1_enable = false
"""

SMW_GENIE = 'cheats = 1\ncheat0_desc = "Mario On Ice"\ncheat0_code = "EDA5-0F6F+61A5-040F"\n'

LAST_MODIFIED = "Tue, 08 Dec 2026 10:06:44 GMT"
LAST_MODIFIED_TS = 1796724404.0


def build_zip(path, files=None):
    files = files if files is not None else {
        f"{SNES}/Super Mario World (USA).cht": SMW_RAW,
        f"{SNES}/Super Mario World (USA) (Game Genie).cht": SMW_GENIE,
        f"{SNES}/Super Mario World (Europe).cht": SMW_RAW,
        f"{SNES}/Super Mario World (Japan) (Action Replay).cht": SMW_RAW,
        f"{SNES}/Super Mario World 2 - Yoshi's Island (USA).cht": SMW_RAW,
        f"{SNES}/README.md": "not a cheat file",
        f"{PSP}/Undead Knights [EU] [ULES-01390].cht": SMW_RAW,
        f"{PSP}/Undead Knights [US] [ULUS-10453].cht": SMW_RAW,
        "stray.cht": SMW_RAW,
        f"{SNES}/deeper/odd.cht": SMW_RAW,
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    Path(path).write_bytes(buffer.getvalue())
    return buffer.getvalue()


class FakeResponse:
    def __init__(self, data=b"", headers=None):
        self._stream = io.BytesIO(data)
        self.headers = headers or {}
        self.reads = 0

    def read(self, size=-1):
        self.reads += 1
        return self._stream.read(size)

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


class NamesTests(unittest.TestCase):
    def test_a_device_suffix_is_split_off(self):
        self.assertEqual(split_device("Contra III (USA) (Game Genie)"), ("Contra III (USA)", "Game Genie"))
        self.assertEqual(split_device("Contra III (USA) (GameGenie)"), ("Contra III (USA)", "Game Genie"))
        self.assertEqual(split_device("Bloody Roar (USA) (Xploder)"), ("Bloody Roar (USA)", "Xploder"))

    def test_other_tags_are_part_of_the_name(self):
        self.assertEqual(split_device("Contra III (USA)"), ("Contra III (USA)", None))
        self.assertEqual(split_device("Super Mario World"), ("Super Mario World", None))


class MatchingTests(unittest.TestCase):
    GAMES = [
        "Super Mario World (Europe)",
        "Super Mario World (Japan)",
        "Super Mario World (USA)",
        "Super Mario World 2 - Yoshi's Island (USA)",
        "Legend of Zelda, The - A Link to the Past (USA)",
    ]

    def test_the_identified_name_wins(self):
        found = match_games(self.GAMES, "/r/smw.sfc", "Super Mario World", identified_name="super mario world (japan)")
        self.assertEqual(found, ["Super Mario World (Japan)"])

    def test_an_identified_name_the_database_lacks_falls_through(self):
        found = match_games(self.GAMES, "/r/Super Mario World (USA).sfc", identified_name="Nothing (USA)")
        self.assertEqual(found, ["Super Mario World (USA)"])

    def test_the_file_name_matches_exactly(self):
        self.assertEqual(match_games(self.GAMES, "C:\\r\\Super Mario World (Europe).sfc"), ["Super Mario World (Europe)"])

    def test_the_cleaned_title_matches_every_region_closest_first(self):
        found = match_games(self.GAMES, "/r/Super Mario World (Japan) [!].sfc")
        self.assertEqual(found[0], "Super Mario World (Japan)")
        self.assertEqual(len(found), 3)

    def test_without_a_region_the_priority_decides(self):
        found = match_games(self.GAMES, "/r/smw.sfc", "Super Mario World", region_priority=["Europe", "USA"])
        self.assertEqual(found[:2], ["Super Mario World (Europe)", "Super Mario World (USA)"])

    def test_a_renamed_file_matches_by_title_and_the_article_moves(self):
        found = match_games(self.GAMES, "/r/zelda3.sfc", "The Legend of Zelda: A Link to the Past")
        self.assertEqual(found, ["Legend of Zelda, The - A Link to the Past (USA)"])

    def test_short_psp_region_tags_follow_the_priority(self):
        games = ["Undead Knights [EU] [ULES-01390]", "Undead Knights [US] [ULUS-10453]"]
        found = match_games(games, "/r/uk.iso", "Undead Knights", region_priority=["USA", "Europe"])
        self.assertEqual(found[0], "Undead Knights [US] [ULUS-10453]")

    def test_nothing_to_go_on_is_no_match(self):
        self.assertEqual(match_games(self.GAMES, "/r/().sfc", None), [])
        self.assertEqual(match_games(self.GAMES, "/r/tetris.sfc", "Tetris"), [])

    def test_search_holds_every_word(self):
        self.assertEqual(search_games(self.GAMES, "world yoshi"), ["Super Mario World 2 - Yoshi's Island (USA)"])
        self.assertEqual(len(search_games(self.GAMES, "")), 5)
        self.assertEqual(search_games(self.GAMES, "", limit=2), sorted(self.GAMES, key=str.lower)[:2])


class ParsingTests(unittest.TestCase):
    def test_entries_keep_their_order_codes_and_fit(self):
        entries = parse_entries(SMW_RAW)
        self.assertEqual([e["name"] for e in entries], ["Infinite Lives", "Infinite Coins"])
        self.assertEqual(entries[0], {"name": "Infinite Lives", "codes": "7E0DBE63", "heading": False, "fits": True})

    def test_headings_and_memory_search_entries(self):
        text = "\n".join([
            "# a comment",
            "junk line",
            'cheats = "5"',
            'cheat0_desc = "Group"',
            'cheat1_desc = "Search"',
            'cheat1_address = "1234"',
            'cheat2_desc = "Handler"',
            'cheat2_handler = "1"',
            'cheat3_code = "ABCD" # trailing comment',
            "cheat4_desc = Unquoted # comment",
            f'cheat4_code = "{"X" * 1001}"',
            'cheat9_desc = "Past the count"',
            'cheat9_code = "1"',
        ])
        entries = parse_entries(text)
        self.assertEqual(entries[0], {"name": "Group", "codes": "", "heading": True, "fits": False})
        self.assertEqual(entries[1]["name"], "Cheat 4")
        self.assertEqual(entries[1]["codes"], "ABCD")
        self.assertEqual(entries[2]["name"], "Unquoted")
        self.assertFalse(entries[2]["fits"])
        self.assertEqual(len(entries), 3)

    def test_a_bad_count_reads_every_entry(self):
        entries = parse_entries('cheats = many\ncheat0_code = "1"\ncheat0_desc = ""\ncheat1_desc = ""\n')
        self.assertEqual([e["name"] for e in entries], ["Cheat 1"])
        self.assertEqual(parse_entries(None), [])


class _DatabaseCase(unittest.TestCase):
    def setUp(self):
        self._dir = TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.dir = Path(self._dir.name)
        self.path = self.dir / "runtime" / "cheats.zip"


class ReadingTests(_DatabaseCase):
    def setUp(self):
        super().setUp()
        self.path.parent.mkdir()
        build_zip(self.path)
        self.db = CheatDatabase(self.path)

    def test_a_console_has_a_folder_or_not(self):
        self.assertTrue(self.db.available())
        self.assertTrue(self.db.has_console("SFC"))
        self.assertFalse(self.db.has_console("GC"))
        self.assertFalse(self.db.has_console("nothing"))

    def test_games_are_grouped_across_devices(self):
        self.assertEqual(self.db.games("SFC"), [
            "Super Mario World (Europe)",
            "Super Mario World (Japan)",
            "Super Mario World (USA)",
            "Super Mario World 2 - Yoshi's Island (USA)",
        ])
        self.assertEqual(self.db.games("GC"), [])

    def test_raw_codes_come_first_then_devices(self):
        self.assertEqual(self.db.files("SFC", "Super Mario World (USA)"), [
            ("Super Mario World (USA)", None),
            ("Super Mario World (USA) (Game Genie)", "Game Genie"),
        ])
        self.assertEqual(self.db.files("SFC", "Nothing"), [])

    def test_match_and_search_use_the_consoles_games(self):
        self.assertEqual(self.db.match("SFC", "/r/Super Mario World (USA).sfc"), ["Super Mario World (USA)"])
        self.assertEqual(self.db.search("PSP", "undead"), [
            "Undead Knights [EU] [ULES-01390]", "Undead Knights [US] [ULUS-10453]",
        ])

    def test_a_file_is_read_in_place(self):
        entries = self.db.read("SFC", "Super Mario World (USA) (Game Genie)")
        self.assertEqual(entries[0]["codes"], "EDA5-0F6F+61A5-040F")
        self.assertFalse((self.dir / "runtime" / SNES).exists())

    def test_a_missing_member_is_an_error(self):
        with self.assertRaises(CheatDatabaseError):
            self.db.read("SFC", "Nothing")

    def test_a_member_too_big_is_an_error(self):
        with mock.patch.object(cheat_database, "MAX_MEMBER_BYTES", 10):
            with self.assertRaises(CheatDatabaseError):
                self.db.read("SFC", "Super Mario World (USA)")

    def test_a_damaged_member_is_an_error_not_a_crash(self):
        for error in (zlib.error("bad"), NotImplementedError("lzma"), EOFError(), RuntimeError("encrypted")):
            with self.subTest(error=type(error).__name__):
                with mock.patch.object(cheat_database.zipfile.ZipFile, "read", side_effect=error):
                    with self.assertRaises(CheatDatabaseError):
                        self.db.read("SFC", "Super Mario World (USA)")

    def test_the_index_is_read_once_per_copy(self):
        self.db.games("SFC")
        with mock.patch.object(cheat_database.zipfile, "ZipFile", side_effect=AssertionError("re-read")):
            self.db.games("SFC")
        build_zip(self.path, {f"{SNES}/Only (USA).cht": SMW_RAW})
        os.utime(self.path, ns=(1, 1))
        self.assertEqual(self.db.games("SFC"), ["Only (USA)"])

    def test_a_corrupt_zip_reads_as_empty(self):
        self.path.write_bytes(b"not a zip")
        with self.assertLogs("openemux.core.cheat_database", "WARNING"):
            self.assertEqual(self.db.games("SFC"), [])
        with self.assertRaises(CheatDatabaseError):
            self.db.read("SFC", "Super Mario World (USA)")


class AgeTests(_DatabaseCase):
    def test_no_copy_has_no_age_and_is_not_stale(self):
        db = CheatDatabase(self.path)
        self.assertFalse(db.available())
        self.assertIsNone(db.age_days())
        self.assertFalse(db.stale())
        self.assertEqual(db.games("SFC"), [])

    def test_a_copy_is_stale_past_thirty_days(self):
        self.path.parent.mkdir()
        build_zip(self.path)
        os.utime(self.path, (1000.0, 1000.0))
        fresh = CheatDatabase(self.path, clock=lambda: 1000.0 + 86400 * 10)
        old = CheatDatabase(self.path, clock=lambda: 1000.0 + 86400 * 31)
        self.assertAlmostEqual(fresh.age_days(), 10.0)
        self.assertFalse(fresh.stale())
        self.assertTrue(old.stale())


class DownloadTests(_DatabaseCase):
    def opener(self, *responses, error=None):
        calls = []

        def urlopen(request, timeout):
            calls.append((request.get_method(), request.full_url, timeout))
            if error is not None:
                raise error
            return responses[len(calls) - 1]

        self.calls = calls
        return urlopen

    def test_the_download_lands_whole_dated_like_the_server(self):
        data = build_zip(self.dir / "source.zip")
        response = FakeResponse(data, {"Content-Length": str(len(data)), "Last-Modified": LAST_MODIFIED})
        db = CheatDatabase(self.path, url="https://example.invalid/cheats.zip", urlopen=self.opener(response))
        progress = []
        db.download(on_progress=lambda done, total: progress.append((done, total)))
        self.assertEqual(self.path.read_bytes(), data)
        self.assertEqual(self.path.stat().st_mtime, LAST_MODIFIED_TS)
        self.assertEqual(progress[-1], (len(data), len(data)))
        self.assertEqual(self.calls, [("GET", "https://example.invalid/cheats.zip", 30)])
        self.assertFalse(self.path.with_name("cheats.zip.part").exists())
        self.assertTrue(db.has_console("SFC"))

    def test_a_server_that_says_neither_size_nor_date(self):
        data = build_zip(self.dir / "source.zip")
        db = CheatDatabase(self.path, urlopen=self.opener(FakeResponse(data, {"Last-Modified": "garbage"})))
        progress = []
        db.download(on_progress=lambda done, total: progress.append(total))
        self.assertEqual(set(progress), {None})
        self.assertTrue(db.available())

    def test_a_failed_download_keeps_the_old_copy(self):
        self.path.parent.mkdir()
        old = build_zip(self.path)
        db = CheatDatabase(self.path, urlopen=self.opener(error=OSError("unreachable")))
        with self.assertRaises(CheatDatabaseError):
            db.download()
        self.assertEqual(self.path.read_bytes(), old)

    def test_a_download_that_is_no_zip_is_refused(self):
        db = CheatDatabase(self.path, urlopen=self.opener(FakeResponse(b"<html>error</html>")))
        with self.assertRaises(CheatDatabaseError):
            db.download()
        self.assertFalse(self.path.exists())
        self.assertFalse(self.path.with_name("cheats.zip.part").exists())

    def test_a_zip_without_cheat_files_is_refused(self):
        data = build_zip(self.dir / "source.zip", {"readme.txt": "hi"})
        db = CheatDatabase(self.path, urlopen=self.opener(FakeResponse(data)))
        with self.assertRaisesRegex(CheatDatabaseError, "no cheat files"):
            db.download()
        self.assertFalse(self.path.exists())

    def test_a_reply_cut_short_is_a_failure(self):
        class CutResponse(FakeResponse):
            def read(self, size=-1):
                raise http.client.IncompleteRead(b"partial")

        db = CheatDatabase(self.path, urlopen=self.opener(CutResponse()))
        with self.assertRaises(CheatDatabaseError):
            db.download()
        self.assertFalse(self.path.with_name("cheats.zip.part").exists())

    def test_a_download_past_the_cap_stops(self):
        db = CheatDatabase(self.path, urlopen=self.opener(FakeResponse(b"x" * 64)))
        with mock.patch.object(cheat_database, "MAX_DOWNLOAD_BYTES", 10), mock.patch.object(cheat_database, "CHUNK_BYTES", 8):
            with self.assertRaisesRegex(CheatDatabaseError, "too big"):
                db.download()
        self.assertFalse(self.path.exists())
        self.assertFalse(self.path.with_name("cheats.zip.part").exists())

    def test_a_cancelled_download_leaves_nothing(self):
        data = build_zip(self.dir / "source.zip")
        cancel = threading.Event()
        cancel.set()
        db = CheatDatabase(self.path, urlopen=self.opener(FakeResponse(data)))
        with self.assertRaises(DownloadCancelled):
            db.download(cancel_event=cancel)
        self.assertFalse(self.path.exists())
        self.assertFalse(self.path.with_name("cheats.zip.part").exists())

    def test_a_part_file_that_cannot_be_removed_is_left(self):
        db = CheatDatabase(self.path, urlopen=self.opener(error=OSError("down")))
        with mock.patch.object(Path, "unlink", side_effect=OSError("busy")):
            with self.assertRaises(CheatDatabaseError):
                db.download()

    def test_newer_compares_the_servers_date(self):
        self.path.parent.mkdir()
        build_zip(self.path)
        os.utime(self.path, (LAST_MODIFIED_TS, LAST_MODIFIED_TS))
        same = CheatDatabase(self.path, urlopen=self.opener(FakeResponse(headers={"Last-Modified": LAST_MODIFIED})))
        self.assertFalse(same.newer_available())
        self.assertEqual(self.calls[0][0], "HEAD")
        os.utime(self.path, (1000.0, 1000.0))
        older = CheatDatabase(self.path, urlopen=self.opener(FakeResponse(headers={"Last-Modified": LAST_MODIFIED})))
        self.assertTrue(older.newer_available())
        undated = CheatDatabase(self.path, urlopen=self.opener(FakeResponse(headers=None)))
        self.assertFalse(undated.newer_available())

    def test_newer_without_a_copy_and_offline(self):
        self.assertTrue(CheatDatabase(self.path, urlopen=self.opener(error=AssertionError)).newer_available())
        self.path.parent.mkdir()
        build_zip(self.path)
        offline = CheatDatabase(self.path, urlopen=self.opener(error=OSError("offline")))
        with self.assertRaises(CheatDatabaseError):
            offline.newer_available()
        garbled = CheatDatabase(self.path, urlopen=self.opener(error=http.client.BadStatusLine("?")))
        with self.assertRaises(CheatDatabaseError):
            garbled.newer_available()

    def test_the_real_opener_is_urllib(self):
        db = CheatDatabase(self.path, url="https://example.invalid/c.zip", timeout=1)
        with mock.patch("urllib.request.urlopen", return_value="opened") as urlopen:
            self.assertEqual(db._open("request"), "opened")
        urlopen.assert_called_once_with("request", timeout=5)


class ForTheAppTests(unittest.TestCase):
    def test_the_database_lives_in_the_runtime_dir_with_the_configured_url(self):
        config = mock.Mock()
        config.get_runtime_dir.return_value = "/rt"
        config.get_retroarch_updater_settings.return_value = {"cheats_url": "https://x/c.zip", "request_timeout_sec": 9}
        db = database_for(config)
        self.assertEqual(db.path, Path("/rt/cheats.zip"))
        self.assertEqual(db.url, "https://x/c.zip")
        self.assertEqual(db.timeout, 9)
        config.get_retroarch_updater_settings.return_value = {}
        self.assertEqual(database_for(config).url, cheat_database.DEFAULT_URL)


if __name__ == "__main__":
    unittest.main()
