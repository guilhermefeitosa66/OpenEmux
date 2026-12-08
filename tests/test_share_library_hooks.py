"""The library hooks a received game reaches the managers through (#589)."""

import unittest
from pathlib import Path
from unittest import mock

from openemux.core.share.library_hooks import ManagerLibraryHooks


class ManagerLibraryHooksTests(unittest.TestCase):
    def setUp(self):
        self.playlists = mock.Mock()
        self.config = mock.Mock()
        self.hooks = ManagerLibraryHooks(self.playlists, self.config)
        self.path = Path("/roms/SFC/Game.sfc")

    def test_a_favorite_is_added(self):
        self.playlists.is_favorite.return_value = False
        self.hooks.set_favorite(self.path)
        self.playlists.toggle_favorite.assert_called_once_with({"path": "/roms/SFC/Game.sfc"})

    def test_a_favorite_already_there_is_never_toggled_off(self):
        self.playlists.is_favorite.return_value = True
        self.hooks.set_favorite(self.path)
        self.playlists.toggle_favorite.assert_not_called()

    def test_overrides_pass_through(self):
        self.hooks.set_cartridge_color(self.path, "SFC", "red")
        self.hooks.set_core(self.path, "snes9x_libretro.so")
        self.hooks.set_shader(self.path, "SFC", "crt")
        self.config.set_rom_cartridge_color.assert_called_once_with("/roms/SFC/Game.sfc", "SFC", "red")
        self.config.set_rom_core.assert_called_once_with("/roms/SFC/Game.sfc", "snes9x_libretro.so")
        self.config.set_rom_shader.assert_called_once_with("/roms/SFC/Game.sfc", "SFC", "crt")

    def test_game_info_fills_the_empty_fields_only(self):
        store = mock.Mock()
        hooks = ManagerLibraryHooks(self.playlists, self.config, store)
        hooks.set_game_info(self.path, {"developer": "Square"})
        store.merge_lookup.assert_called_once_with("/roms/SFC/Game.sfc", {"developer": "Square"})

    def test_changed_game_info_is_announced(self):
        store = mock.Mock()
        seen = []
        hooks = ManagerLibraryHooks(self.playlists, self.config, store, on_game_info=seen.append)
        store.merge_lookup.return_value = ["developer"]
        hooks.set_game_info(self.path, {"developer": "Square"})
        store.merge_lookup.return_value = []
        hooks.set_game_info(self.path, {"developer": "Square"})
        self.assertEqual(seen, ["/roms/SFC/Game.sfc"])
        ManagerLibraryHooks(self.playlists, self.config, store).set_game_info(self.path, {"a": "b"})

    def test_game_info_without_a_store_is_dropped(self):
        self.assertIsNone(self.hooks.set_game_info(self.path, {"developer": "Square"}))

    def test_a_received_card_is_linked(self):
        cards = mock.Mock()
        hooks = ManagerLibraryHooks(self.playlists, self.config, save_cards=cards)
        hooks.link_save_card(Path("/roms/DC/Taxi.chd"), Path("/roms/DC/MK-51035.A1.bin"))
        cards.link.assert_called_once_with("/roms/DC/Taxi.chd", Path("/roms/DC/MK-51035.A1.bin"))
        self.hooks.link_save_card(self.path, Path("/roms/x.A1.bin"))  # no store: nothing


if __name__ == "__main__":
    unittest.main()
