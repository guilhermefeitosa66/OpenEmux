"""The library data as plain values (issue 1461)."""

import json
import unittest

import yaml

from openemux.core import library_stores as ls
from openemux.core.paths import STORE_FILENAMES
from openemux.core.state_recovery import reset_quarantine_log
from tests.library_backup_case import LibraryCase


class EveryStoreIsDecidedTests(unittest.TestCase):
    def test_each_store_is_in_the_backup_or_left_out_on_purpose(self):
        """A new store: one line in BACKED_UP, or in LEFT_OUT with the reason."""
        decided = [*ls.BACKED_UP, *ls.LEFT_OUT]
        self.assertEqual(len(decided), len(set(decided)))
        self.assertEqual(set(decided), set(STORE_FILENAMES))
        self.assertTrue(all(ls.LEFT_OUT.values()))

    def test_no_store_with_an_account_is_in(self):
        for name in ("config", "achievements", "steamgriddb", "share", "agents"):
            self.assertIn(name, ls.LEFT_OUT)


class RoundTripTests(LibraryCase):
    def test_every_store_reads_back_as_it_was_written(self):
        old = self.filled()
        stores = old.stores()
        self.assertEqual(set(stores), set(ls.BACKED_UP))
        for name, data in stores.items():
            self.assertNotEqual(data, ls.BACKED_UP[name].empty(), name)
        new = self.computer("new")
        ls.write_stores(new.config, stores)
        new.reload()
        self.assertEqual(new.stores(), stores)
        # The app's own stores take it too.
        self.assertTrue(new.playlists.is_favorite(self.game))
        self.assertEqual(new.config.cores.get_rom_core(self.game), "snes9x_libretro.so")
        self.assertEqual(new.config.cheats.pick(self.game), "Alpha (World)")
        self.assertTrue(new.config.vmu_cards.seeded(self.disc))

    def test_an_empty_store_makes_no_file(self):
        new = self.computer("new")
        ls.write_stores(new.config, {name: layout.empty() for name, layout in ls.BACKED_UP.items()})
        for name in ls.BACKED_UP:
            if name != "playlists":
                self.assertFalse(new.config.store_path(name).exists(), name)
        self.assertFalse((new.config.get_playlists_dir() / "collections").exists())

    def test_writing_nothing_empties_a_store_that_had_games(self):
        old = self.filled()
        ls.write_stores(old.config, {name: layout.empty() for name, layout in ls.BACKED_UP.items()})
        old.reload()
        self.assertEqual(old.stores(), {name: layout.empty() for name, layout in ls.BACKED_UP.items()})

    def test_the_consoles_own_choices_in_the_same_file_stay(self):
        new = self.computer("new")
        new.config.cartridge_colors.set_console_color("SFC", "#00ff00")
        ls.write_stores(new.config, {"cartridge_colors": {"/roms/SFC/a.sfc": "#ff0000"}})
        new.reload()
        self.assertEqual(new.config.cartridge_colors.get_console_color("SFC"), "#00ff00")
        self.assertEqual(new.config.cartridge_colors.get_rom_color("/roms/SFC/a.sfc"), "#ff0000")

    def test_a_store_the_backup_does_not_name_is_left_alone(self):
        old = self.filled()
        before = old.stores()
        ls.write_stores(old.config, {"cheat_picks": {}})
        self.assertEqual(old.stores(), {**before, "cheat_picks": {}})


class CollectionsTests(LibraryCase):
    def test_collections_are_replaced_with_their_files(self):
        old = self.filled()
        folder = old.config.get_playlists_dir() / "collections"
        ls.write_stores(old.config, {"playlists": {"favorites": [], "collections": [
            {"slug": "played", "name": "Played", "kind": "list", "games": ["/a"]},
            {"slug": "../../evil", "name": "Evil", "kind": "list", "games": []},
            {"slug": "played", "name": "Again", "kind": "smart", "rules": None},
            {"slug": "!", "name": "!", "kind": "list"},
            {"slug": "blank", "name": "  "},
        ]}})
        self.assertEqual(
            sorted(path.name for path in folder.iterdir()),
            ["collection.list", "collections.yaml", "evil.list", "played-2.rules.yaml", "played.list"],
        )
        names = [entry["name"] for entry in old.stores()["playlists"]["collections"]]
        self.assertEqual(names, ["Played", "Evil", "Again", "!"])


class RemapTests(unittest.TestCase):
    STORES = {
        "playlists": {
            "favorites": ["/a", "/b"],
            "collections": [
                {"slug": "x", "name": "X", "kind": "list", "games": ["/b", "/a"]},
                {"slug": "y", "name": "Y", "kind": "smart", "rules": {}},
            ],
        },
        "play_history": {"/a": {"play_count": 1}, "/b": {"play_count": 2}},
        "rom_patch_bases": {"/a": {"base": "/c", "size": 1}, "/b": {"base": "/a"}, "/d": "odd"},
    }

    def test_a_game_with_no_new_name_is_left_out(self):
        renamed = ls.remap_stores(self.STORES, {"/a": "g0", "/b": "g1"}.get)
        self.assertEqual(renamed["playlists"]["favorites"], ["g0", "g1"])
        self.assertEqual(renamed["playlists"]["collections"][0]["games"], ["g1", "g0"])
        self.assertEqual(renamed["playlists"]["collections"][1], {"slug": "y", "name": "Y", "kind": "smart", "rules": {}})
        self.assertEqual(renamed["play_history"], {"g0": {"play_count": 1}, "g1": {"play_count": 2}})
        self.assertEqual(renamed["rom_patch_bases"], {"g0": {"base": "", "size": 1}, "g1": {"base": "g0"}})

    def test_every_game_is_listed_once(self):
        self.assertEqual(ls.stored_games(self.STORES), ["/a", "/b", "/d", "/c"])


class DamagedTests(LibraryCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(reset_quarantine_log)

    def test_a_damaged_store_stops_a_backup_and_is_set_aside_by_a_restore(self):
        old = self.filled()
        for name, text in (("cheats", "[1]"), ("play_history", "{"), ("cores", "a: b: c"), ("vmu_cards", '{"games": [1]}')):
            path = old.config.store_path(name)
            path.write_text(text, encoding="utf-8")
            with self.subTest(name):
                with self.assertRaises(ls.DAMAGED):
                    ls.read_stores(old.config)
                self.assertEqual(ls.read_stores(old.config, set_aside=True)[name], {})
                self.assertFalse(path.exists())

    def test_an_unreadable_store_is_never_taken_for_an_empty_one(self):
        old = self.filled()
        path = old.config.store_path("cheats")
        path.unlink()
        path.mkdir()
        with self.assertRaises(OSError):
            ls.read_stores(old.config, set_aside=True)

    def test_a_yaml_store_that_is_empty_or_missing(self):
        new = self.computer("new")
        new.config.store_path("cores").write_text("", encoding="utf-8")
        ls.write_stores(new.config, {"cores": {"/a": "x.so"}, "shaders": {"/a": "crt"}})
        self.assertEqual(yaml.safe_load(new.config.store_path("cores").read_text()), {"rom_overrides": {"/a": "x.so"}})
        self.assertEqual(new.stores()["shaders"], {"/a": "crt"})


class CleanStoresTests(unittest.TestCase):
    def test_a_store_this_version_does_not_know_is_left_out(self):
        self.assertEqual(ls.clean_stores({"cheats": {}, "from_the_future": 1}), {"cheats": {}})

    def test_the_wrong_shape_is_refused(self):
        good = {"slug": "a", "name": "A", "games": []}
        for stores in (
            [], {"cheats": []}, {"cores": "x"}, {"playlists": {}}, {"playlists": []},
            {"playlists": {"favorites": [1], "collections": []}},
            {"playlists": {"favorites": [], "collections": {}}},
            {"playlists": {"favorites": [], "collections": ["x"]}},
            {"playlists": {"favorites": [], "collections": [{**good, "slug": 1}]}},
            {"playlists": {"favorites": [], "collections": [{**good, "name": None}]}},
            {"playlists": {"favorites": [], "collections": [{**good, "games": [1]}]}},
        ):
            with self.subTest(json.dumps(stores)), self.assertRaises(ValueError):
                ls.clean_stores(stores)


if __name__ == "__main__":
    unittest.main()
