import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from openemux.core.collections import CollectionManager
from openemux.core.config import ConfigManager
from openemux.core.game_data import GameData, PathStore, library_game_data
from openemux.core.game_metadata import MetadataStore
from openemux.core.play_history import PlayHistory
from openemux.core.play_sessions import PlaySessions
from openemux.core.playlist_manager import PlaylistManager
from openemux.core.rom_patches import PatchBaseStore
from openemux.core.scanner import RomScanner
from openemux.core.starting_points import StartingPointStore
from openemux.core.steam_shortcuts import SteamStore


class _Metadata:
    """The window's wrapper: repath and forget, with the store underneath."""

    def __init__(self, store):
        self.store = store
        self.repath = store.repath
        self.forget = store.forget


class GameDataTests(unittest.TestCase):
    def test_every_store_follows_a_new_path_with_its_console(self):
        calls = []
        data = GameData(
            [
                PathStore("a", lambda *args: calls.append(("a",) + args)),
                PathStore("b", lambda *args: calls.append(("b",) + args)),
            ]
        )
        data.repath("SFC", Path("/r/Old.sfc"), Path("/r/New.sfc"))
        self.assertEqual(
            calls,
            [("a", "SFC", "/r/Old.sfc", "/r/New.sfc"), ("b", "SFC", "/r/Old.sfc", "/r/New.sfc")],
        )

    def test_one_store_that_cannot_write_does_not_stop_the_rest(self):
        followed = []
        data = GameData(
            [
                PathStore("broken", mock.Mock(side_effect=OSError("read-only")),
                          mock.Mock(side_effect=OSError("read-only"))),
                PathStore("fine", lambda *args: followed.append(args),
                          lambda *args: followed.append(args)),
            ]
        )
        with self.assertLogs("openemux.core.game_data", "WARNING") as logs:
            data.repath("SFC", "/r/Old.sfc", "/r/New.sfc")
            data.forget("SFC", "/r/New.sfc")
        self.assertEqual(followed, [("SFC", "/r/Old.sfc", "/r/New.sfc"), ("SFC", "/r/New.sfc")])
        self.assertEqual(len(logs.records), 2)

    def test_a_store_that_outlives_the_game_is_not_asked_to_forget_it(self):
        forgotten = []
        data = GameData(
            [
                PathStore("kept", mock.Mock()),
                PathStore("dropped", mock.Mock(), lambda *args: forgotten.append(args)),
            ]
        )
        data.forget("SFC", Path("/r/Game.sfc"))
        self.assertEqual(forgotten, [("SFC", "/r/Game.sfc")])

    def test_known_paths_come_from_the_stores_that_hold_user_data(self):
        data = GameData(
            [
                PathStore("history", mock.Mock(), paths=lambda: ["/r/A.sfc", "/r//B.sfc", ""]),
                PathStore("cache", mock.Mock()),
                PathStore("broken", mock.Mock(), paths=mock.Mock(side_effect=OSError("gone"))),
            ]
        )
        with self.assertLogs("openemux.core.game_data", "WARNING"):
            known = data.known_paths()
        self.assertEqual(known, {"/r/A.sfc", "/r/B.sfc"})


    def test_strict_known_paths_raise_what_a_store_cannot_read(self):
        data = GameData(
            [PathStore("broken", mock.Mock(), paths=mock.Mock(side_effect=OSError("gone")))]
        )
        with self.assertRaises(OSError):
            data.known_paths(strict=True)

class TheLibraryStoresTests(unittest.TestCase):
    """The list a rename, a folder move, a delete and a re-link all drive."""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        base = Path(self._tmp.name)
        self.roms = base / "roms"
        (self.roms / "SFC").mkdir(parents=True)
        self.config = ConfigManager(config_file=base / "config.yaml")
        self.config.set_roms_path(str(self.roms))
        # The favorites file under this test's folder, never the real profile.
        self.config.config.setdefault("library", {})["playlists_dir"] = str(base / "playlists")
        self.playlists = PlaylistManager(self.config, RomScanner(self.roms))
        self.history = PlayHistory(base / "history.json", clock=lambda: 100.0)
        self.sessions = PlaySessions(base / "sessions.json")
        self.collections = CollectionManager(base / "collections")
        self.metadata = _Metadata(MetadataStore(base / "metadata.json"))
        self.achievements = mock.Mock()
        self.save_history = mock.Mock()
        self.patch_bases = PatchBaseStore(base / "rom_patch_bases.json")
        self.steam = SteamStore(base / "steam.json")
        self.starting_points = StartingPointStore(base / "starting-points")
        self.state = base / "game.state"
        self.state.write_bytes(b"state")
        self.trashed = []
        self.data = library_game_data(
            self.playlists, self.history, self.sessions, self.config, self.collections,
            self.metadata, self.achievements, self.save_history, self.patch_bases,
            self.steam, self.starting_points, self._trash,
        )
        self.old = str(self.roms / "SFC" / "Old.sfc")
        self.new = str(self.roms / "SFC" / "New.sfc")

    def tearDown(self):
        self._tmp.cleanup()

    def _trash(self, folder):
        # Stands in for the app's trash: never the user's real one.
        self.trashed.append(folder)
        shutil.rmtree(folder)
        return True

    def _fill(self, path):
        self.playlists.toggle_favorite({"path": path})
        self.history.record_launch(path)
        self.sessions.record(path, "SFC", 100, 60)
        self.config.shaders.set_rom_shader(path, "SFC", "crt-royale")
        self.config.cores.set_rom_core(path, "snes9x_libretro.so")
        self.config.cartridge_colors.set_rom_color(path, "SFC", "black")
        slug = self.collections.create("Best")
        self.collections.add(slug, [path])
        self.metadata.store.set_fields(path, {"rating": "5", "notes": "great"})
        self.config.cheats.set(path, [{"name": "Lives", "codes": ["7E0DBE:09"], "enabled": True}])
        self.config.vmu_cards.link(path, "T-8101N.A1.bin")
        self.steam.set_art_choice(path, {"game": 1})
        self.starting_points.create(path, "SFC", self.state, "Boss")

    def test_every_store_with_user_data_knows_the_game(self):
        self._fill(self.old)
        self.assertEqual(self.data.known_paths(), {self.old})

    def test_looked_up_fields_alone_do_not_make_a_game_worth_following(self):
        self.metadata.store.set_fields(self.old, {"genre": "Platform"})
        self.assertEqual(self.data.known_paths(), set())

    def test_a_rename_carries_everything(self):
        self._fill(self.old)
        self.data.repath("SFC", self.old, self.new)
        self.assertEqual(self.data.known_paths(), {self.new})
        self.assertEqual(self.config.vmu_cards.card_name(self.new), "T-8101N.A1.bin")
        self.assertEqual(self.steam.art_choice(self.new), {"game": 1})
        self.assertEqual(self.sessions.sessions(self.new), [(100, 60)])
        self.assertEqual([p.rom_path for p in self.starting_points.list_all()], [self.new])
        self.achievements.repath.assert_called_once_with(self.old, self.new)
        self.save_history.move_rom.assert_called_once_with(self.old, self.new, "SFC")

    def test_a_renamed_base_keeps_its_patches(self):
        # A patch paired with the base by name gets it as a pick, and a pick
        # made by hand follows it (issue 1169).
        folder = self.roms / "SFC"
        Path(self.old).write_bytes(b"rom")
        paired = folder / "Old (Hack).ips"
        paired.write_bytes(b"PATCHEOF")
        picked = folder / "Other.bps"
        picked.write_bytes(b"x")
        self.patch_bases.set(picked, self.old)
        self.playlists.scan_and_rebuild_playlist("SFC")
        self.data.repath("SFC", self.old, self.new)
        self.assertEqual(self.patch_bases.get(paired)["base"], self.new)
        self.assertEqual(self.patch_bases.get(picked)["base"], self.new)

    def test_a_renamed_patch_keeps_its_pick(self):
        Path(self.old).write_bytes(b"rom")
        hack = str(self.roms / "SFC" / "Hack.bps")
        moved = str(self.roms / "SFC" / "Hack (v2).bps")
        self.patch_bases.set(hack, self.old)
        self.data.repath("SFC", hack, moved)
        self.assertIsNone(self.patch_bases.get(hack))
        self.assertEqual(self.patch_bases.get(moved)["base"], self.old)

    def test_a_delete_drops_everything_but_the_save_history(self):
        self._fill(self.old)
        self.data.forget("SFC", self.old)
        self.assertEqual(self.data.known_paths(), set())
        self.achievements.forget.assert_called_once_with(self.old)
        self.assertEqual(len(self.trashed), 1)
        self.save_history.assert_not_called()
        self.assertFalse(self.save_history.method_calls)


if __name__ == "__main__":
    unittest.main()
