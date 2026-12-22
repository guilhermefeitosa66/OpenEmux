"""Finding a backup's games on this computer (issue 1461)."""

import unicodedata
from pathlib import Path
from unittest import mock

from openemux.core import game_relink
from openemux.core.library_match import (
    is_another_game,
    BY_FINGERPRINT,
    BY_NAME,
    BY_PATH,
    DiskNames,
    WaitingGames,
    WantedGame,
    match_games,
)
from openemux.core.state_recovery import reset_quarantine_log
from tests.library_backup_case import LibraryCase


class MatchTests(LibraryCase):
    def setUp(self):
        super().setUp()
        self.here = self.computer("here")

    def wanted(self, path, data=None, **kwargs):
        """A game of the backup; ``data`` is what its file held there."""
        game = {"target": self.here.roms / path, "console": path.split("/")[0]}
        if data is not None:
            source = self.tmp / "source.bin"
            source.write_bytes(data)
            contents = game_relink.fingerprint(source)
            game.update(size=contents.size, quick=contents.quick)
        return WantedGame(**{**game, **kwargs})

    def test_the_path_comes_first(self):
        same_path = self.here.add("SFC/Game.sfc", b"the dump")
        self.here.add("SFC/Copy.sfc", b"the dump")
        found = match_games({"g0": self.wanted("SFC/Game.sfc", b"the dump")}, self.here.scan())
        self.assertEqual(found, {"g0": (same_path, BY_PATH)})

    def test_another_file_at_the_path_is_another_game(self):
        self.here.add("SFC/Game.sfc", b"another dump")
        wanted = {"g0": self.wanted("SFC/Game.sfc", b"the dump")}
        self.assertEqual(match_games(wanted, self.here.scan()), {})
        renamed = self.here.add("SFC/Copy.sfc", b"the dump")
        self.assertEqual(match_games(wanted, self.here.scan()), {"g0": (renamed, BY_FINGERPRINT)})
        # The same size is not enough either.
        self.here.add("SFC/Game.sfc", b"THE DUMP")
        self.assertEqual(match_games(wanted, self.here.scan()), {"g0": (renamed, BY_FINGERPRINT)})

    def test_what_is_not_known_to_be_another_game(self):
        dump = self.wanted("SFC/Game.sfc", b"the dump")
        path = self.here.add("SFC/Game.sfc", b"THE DUMP")
        self.assertTrue(is_another_game(dump, path))
        self.assertFalse(is_another_game(dump, path, lambda *_a: None))
        self.assertFalse(is_another_game(dump, "/gone.sfc"))
        self.assertFalse(is_another_game(self.wanted("SFC/Game.sfc"), path))
        # An arcade set is what it is called, whatever version it is.
        newer = self.here.add("ARCADE/set.zip", b"a newer set")
        self.assertFalse(is_another_game(self.wanted("ARCADE/set.zip", b"the set"), newer))
        # A sheet says nothing without its tracks, and is its first track with them.
        disc = self.wanted("PS/Disc.cue", b"track")
        sheet = self.here.add("PS/Disc.cue", b'FILE "Disc.bin" BINARY\n')
        self.assertFalse(is_another_game(disc, sheet))
        self.here.add("PS/Disc.bin", b"another track")
        self.assertTrue(is_another_game(disc, sheet))

    def test_a_renamed_game_is_found_by_its_fingerprint(self):
        renamed = self.here.add("SFC/Renamed.sfc", b"the dump")
        self.here.add("SFC/Game2.sfc", b"different")
        found = match_games({"g0": self.wanted("SFC/Game.sfc", b"the dump")}, self.here.scan())
        self.assertEqual(found, {"g0": (renamed, BY_FINGERPRINT)})

    def test_another_consoles_game_is_never_it(self):
        self.here.add("MD/Game.bin", b"the dump")
        found = match_games({"g0": self.wanted("PCE/Game.bin", b"the dump")}, self.here.scan())
        self.assertEqual(found, {})

    def test_two_copies_here_are_ambiguous(self):
        self.here.add("SFC/One.sfc", b"the dump")
        self.here.add("SFC/Two.sfc", b"the dump")
        found = match_games({"g0": self.wanted("SFC/Game.sfc", b"the dump")}, self.here.scan())
        self.assertEqual(found, {})

    def test_two_games_of_the_backup_never_share_one(self):
        self.here.add("SFC/One.sfc", b"the dump")
        wanted = {f"g{n}": self.wanted(f"SFC/{n}.sfc", b"the dump") for n in range(2)}
        self.assertEqual(match_games(wanted, self.here.scan()), {})

    def test_a_game_found_by_its_path_is_not_anothers(self):
        at_path = self.here.add("SFC/One.sfc", b"the dump")
        wanted = {"g0": self.wanted("SFC/One.sfc", b"the dump"), "g1": self.wanted("SFC/Two.sfc", b"the dump")}
        self.assertEqual(match_games(wanted, self.here.scan()), {"g0": (at_path, BY_PATH)})

    def test_the_file_name_is_the_last_resort(self):
        moved = self.here.add("SFC/usa/Game.sfc", b"another dump")
        self.assertEqual(match_games({"g0": self.wanted("SFC/Game.sfc", b"the dump")}, self.here.scan()), {})
        wanted = self.wanted("SFC/Game.sfc")
        self.assertEqual(match_games({"g0": wanted}, self.here.scan()), {"g0": (moved, BY_NAME)})
        self.here.add("SFC/europe/Game.sfc", b"a third dump")
        self.assertEqual(match_games({"g0": wanted}, self.here.scan()), {})

    def test_a_game_whose_file_is_in_the_backup_is_not_matched_by_name(self):
        self.here.add("SFC/usa/Game.sfc", b"another dump")
        wanted = self.wanted("SFC/Game.sfc", b"the dump", by_name=False)
        self.assertEqual(match_games({"g0": wanted}, self.here.scan()), {})

    def test_a_disc_is_found_by_its_first_track(self):
        cue = 'FILE "{0} (Track 1).bin" BINARY\n'
        self.here.add("SATURN/New.cue", cue.format("New").encode())
        self.here.add("SATURN/New (Track 1).bin", b"track" * 50)
        self.here.add("SATURN/Other.cue", cue.format("Missing").encode())
        found = match_games({"g0": self.wanted("SATURN/Old.cue", b"track" * 50)}, self.here.scan())
        self.assertEqual(found, {"g0": (str(self.here.roms / "SATURN/New.cue"), BY_FINGERPRINT)})

    def test_only_files_of_the_right_size_are_read(self):
        self.here.add("SFC/One.sfc", b"longer than that")
        self.here.add("SATURN/A.cue", b"")
        read = mock.Mock(return_value=None)
        match_games({"g0": self.wanted("SFC/Game.sfc", b"short")}, self.here.scan(), fingerprint_of=read)
        read.assert_not_called()

    def test_a_file_that_cannot_be_read_matches_nothing(self):
        self.here.add("SFC/One.sfc", b"the dump")
        found = match_games(
            {"g0": self.wanted("SFC/Game.sfc", b"the dump")}, self.here.scan(), fingerprint_of=lambda *_a: None
        )
        self.assertEqual(found, {})


class DiskNamesTests(LibraryCase):
    def test_an_accent_spelled_the_other_way_is_the_same_name(self):
        composed = unicodedata.normalize("NFC", "Pokémon")
        split = unicodedata.normalize("NFD", composed)
        file = self.tmp / split / f"{split}.gb"
        file.parent.mkdir()
        file.write_bytes(b"")
        disk = DiskNames()
        self.assertEqual(disk.find(self.tmp / composed / f"{composed}.gb"), file)
        self.assertIsNone(disk.find(self.tmp / composed / "Other.gb"))
        self.assertIsNone(disk.find(self.tmp / "nowhere" / "Other.gb"))

    def test_a_folder_that_cannot_be_listed_holds_nothing(self):
        (self.tmp / "file").write_bytes(b"")
        self.assertIsNone(DiskNames().find(self.tmp / "file" / "x"))

    def test_the_root_ends_the_search(self):
        with mock.patch("os.path.exists", return_value=False):
            self.assertIsNone(DiskNames().find(Path("/gone")))


class WaitingGamesTests(LibraryCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(reset_quarantine_log)
        self.here = self.computer("here")
        self.file = self.tmp / "waiting.json"

    def waiting(self, path="SFC/Game.sfc", data=b"the dump"):
        source = self.tmp / "source.bin"
        source.write_bytes(data)
        contents = game_relink.fingerprint(source)
        self.path = str(self.here.roms / path)
        games = WaitingGames(self.file)
        games.replace({self.path: {"console": path.split("/")[0], "size": contents.size, "quick": contents.quick}})
        return games

    def test_the_list_is_kept_in_its_file(self):
        games = self.waiting()
        self.assertEqual(WaitingGames(self.file).snapshot(), games.snapshot())
        games.forget("/unknown")
        games.forget(self.path)
        self.assertEqual(games.paths(), [])
        self.assertFalse(self.file.exists())

    def test_a_damaged_list_is_set_aside(self):
        self.file.write_text("[]", encoding="utf-8")
        self.assertEqual(WaitingGames(self.file).paths(), [])
        self.assertFalse(self.file.exists())
        self.file.write_text('{"/a": 1, "/b": {}}', encoding="utf-8")
        self.assertEqual(WaitingGames(self.file).paths(), ["/b"])

    def test_nothing_waits_nothing_is_read(self):
        self.assertEqual(WaitingGames(self.file).find(set(), {}), [])

    def test_a_game_that_arrives_under_another_name_is_moved_to(self):
        games = self.waiting()
        new = self.here.add("SFC/Renamed.sfc", b"the dump")
        move, = games.find({self.path}, self.here.scan())
        self.assertEqual((move.old_path, move.new_path, move.old_name, move.new_name), (self.path, new, "Game", "Renamed"))
        self.assertEqual(games.paths(), [self.path])
        games.repath(move.old_path, move.new_path)
        self.assertEqual(games.paths(), [])

    def test_a_game_that_arrives_where_it_was_expected_needs_no_move(self):
        games = self.waiting()
        self.here.add("SFC/Game.sfc", b"the dump")
        self.assertEqual(games.find({self.path}, self.here.scan()), [])
        self.assertEqual((games.paths(), games.displaced(())), ([], []))

    def test_another_game_at_the_path_displaces_the_data(self):
        games = self.waiting()
        self.assertEqual(games.displaced(()), [])
        self.here.add("SFC/Game.sfc", b"another dump")
        self.here.add("SFC/Game (2).sfc", b"a third")
        index = self.here.scan()
        self.assertEqual(games.find({self.path}, index), [])
        free = str(self.here.roms / "SFC" / "Game (4).sfc")
        used = {str(self.here.roms / "SFC" / "Game (3).sfc")}
        self.assertEqual(games.displaced(used), [("SFC", self.path, free)])
        games.repath(self.path, free)
        self.assertEqual(games.paths(), [free])
        # And it still finds its file.
        arrived = self.here.add("SFC/Real.sfc", b"the dump")
        move, = games.find({free}, self.here.scan())
        self.assertEqual((move.old_path, move.new_path), (free, arrived))

    def test_a_game_with_data_of_its_own_is_left_alone(self):
        games = self.waiting()
        new = self.here.add("SFC/Renamed.sfc", b"the dump")
        self.assertEqual(games.find({self.path, new}, self.here.scan()), [])
        self.assertEqual(games.paths(), [self.path])

    def test_a_console_folder_renamed_meanwhile_is_followed(self):
        games = self.waiting()
        games.repath("/unknown", "/other")
        games.repath(self.path, "/roms/SNES/Game.sfc")
        self.assertEqual(games.paths(), ["/roms/SNES/Game.sfc"])
