import unittest
import unittest.mock
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

from openemux.core.playlist_manager import PlaylistManager
from openemux.core.scanner import RomScanner


class _DummyConfig:
    def __init__(self, playlists_dir, roms_path=None):
        self._playlists_dir = Path(playlists_dir)
        self._roms_path = Path(roms_path) if roms_path else Path(playlists_dir).parent / "roms"

    def get_playlists_dir(self):
        return self._playlists_dir

    def get_roms_path(self):
        return self._roms_path

    def refresh_library_layout(self):
        return None


class HasFavoritesTests(unittest.TestCase):
    """Whether anything is starred at all -- the sidebar row's condition (#382)."""

    def _manager(self, base):
        roms_dir = base / "roms"
        roms_dir.mkdir(parents=True, exist_ok=True)
        return PlaylistManager(
            _DummyConfig(base / "playlists", roms_path=roms_dir), RomScanner(roms_dir)
        )

    def test_a_library_with_no_favorites_file_has_none(self):
        with TemporaryDirectory() as tmp_dir:
            manager = self._manager(Path(tmp_dir))
            self.assertFalse(manager.has_favorites())

    def test_an_empty_favorites_file_still_counts_as_none(self):
        with TemporaryDirectory() as tmp_dir:
            manager = self._manager(Path(tmp_dir))
            manager.get_favorites_playlist_path().parent.mkdir(
                parents=True, exist_ok=True
            )
            manager.get_favorites_playlist_path().write_text("\n", encoding="utf-8")
            self.assertFalse(manager.has_favorites())

    def test_starring_and_unstarring_flips_it(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._manager(base)
            rom = {"path": str(base / "roms" / "SFC" / "Chrono Trigger.sfc")}

            manager.toggle_favorite(rom)
            self.assertTrue(manager.has_favorites())

            manager.toggle_favorite(rom)
            self.assertFalse(manager.has_favorites())

    def test_many_at_once_in_one_write(self):
        # The bulk editor's Favorite row (issue 1087).
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._manager(base)
            a = str(base / "roms" / "SFC" / "A.sfc")
            b = str(base / "roms" / "SFC" / "B.sfc")
            manager.toggle_favorite({"path": a})
            self.assertEqual(manager.set_favorites([a, b], True), 1)
            self.assertEqual(manager.list_favorite_paths(), {a, b})
            self.assertEqual(manager.set_favorites([a, b], True), 0)
            self.assertEqual(manager.set_favorites([a], False), 1)
            self.assertEqual(manager.list_favorite_paths(), {b})
            self.assertEqual(manager.set_favorites([a], False), 0)

    def test_an_unreachable_favorite_still_counts(self):
        # A favorite on an unplugged drive is missing, not gone -- so the row
        # stays and the games come back with the drive (issue #210).
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._manager(base)
            manager.toggle_favorite(
                {"path": str(base / "media" / "usb" / "roms" / "PS" / "FF7.chd")}
            )
            self.assertTrue(manager.has_favorites())


class PlaylistManagerTests(unittest.TestCase):
    def test_scan_and_rebuild_all_playlists_rewrites_empty_and_non_empty(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            roms_dir = base / "roms"
            (roms_dir / "FC").mkdir(parents=True, exist_ok=True)
            (roms_dir / "FC" / "Mario.nes").write_bytes(b"rom-data")
            (roms_dir / "SFC").mkdir(parents=True, exist_ok=True)

            playlists_dir = base / "playlists"
            scanner = RomScanner(roms_dir)
            manager = PlaylistManager(_DummyConfig(playlists_dir), scanner)

            summary = manager.scan_and_rebuild_all_playlists(consoles=["FC", "SFC"])

            self.assertEqual(summary["total_consoles"], 2)
            self.assertEqual(summary["total_roms"], 1)
            self.assertEqual(summary["consoles"]["FC"], 1)
            self.assertEqual(summary["consoles"]["SFC"], 0)

            fc_playlist = playlists_dir / "FC.list"
            sfc_playlist = playlists_dir / "SFC.list"
            self.assertTrue(fc_playlist.exists())
            self.assertTrue(sfc_playlist.exists())
            self.assertIn("Mario.nes", fc_playlist.read_text(encoding="utf-8"))
            self.assertEqual(sfc_playlist.read_text(encoding="utf-8"), "")

    def test_scan_and_rebuild_all_playlists_reports_progress(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            roms_dir = base / "roms"
            (roms_dir / "FC").mkdir(parents=True, exist_ok=True)
            (roms_dir / "FC" / "Mario.nes").write_bytes(b"rom-data")
            (roms_dir / "SFC").mkdir(parents=True, exist_ok=True)
            (roms_dir / "SFC" / "Chrono.sfc").write_bytes(b"rom-data")

            manager = PlaylistManager(_DummyConfig(base / "playlists"), RomScanner(roms_dir))
            events = []

            summary = manager.scan_and_rebuild_all_playlists(consoles=["FC", "SFC"], on_progress=events.append)

        self.assertEqual(summary["total_roms"], 2)
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0]["console"], "FC")
        self.assertEqual(events[0]["current"], 1)
        self.assertEqual(events[0]["total"], 2)
        self.assertEqual(events[1]["console"], "SFC")

    def test_scan_and_rebuild_playlist_ps_uses_cue_entry_only(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            roms_dir = base / "roms"
            ps_dir = roms_dir / "PS"
            ps_dir.mkdir(parents=True, exist_ok=True)
            (ps_dir / "Ridge Racer.cue").write_text(
                'FILE "Ridge Racer (Track 1).bin" BINARY\n',
                encoding="utf-8",
            )
            (ps_dir / "Ridge Racer (Track 1).bin").write_bytes(b"track")

            playlists_dir = base / "playlists"
            manager = PlaylistManager(_DummyConfig(playlists_dir), RomScanner(roms_dir))
            roms = manager.scan_and_rebuild_playlist("PS")
            playlist_path = playlists_dir / "PS.list"
            self.assertEqual(len(roms), 1)
            self.assertTrue(playlist_path.exists())
            content = playlist_path.read_text(encoding="utf-8")
            self.assertIn("Ridge Racer.cue", content)
            self.assertNotIn("Ridge Racer (Track 1).bin", content)

    def test_toggle_favorite_adds_and_removes(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            roms_dir = base / "roms"
            (roms_dir / "GBA").mkdir(parents=True, exist_ok=True)
            rom_path = roms_dir / "GBA" / "Golden Sun.gba"
            rom_path.write_bytes(b"rom-data")
            manager = PlaylistManager(_DummyConfig(base / "playlists", roms_path=roms_dir), RomScanner(roms_dir))
            rom = {"name": "Golden Sun", "path": str(rom_path), "console": "GBA"}

            added = manager.toggle_favorite(rom)
            self.assertTrue(added)
            self.assertTrue(manager.is_favorite(str(rom_path)))
            self.assertEqual(len(manager.load_favorites_playlist()), 1)

            removed = manager.toggle_favorite(rom)
            self.assertFalse(removed)
            self.assertFalse(manager.is_favorite(str(rom_path)))
            self.assertEqual(manager.load_favorites_playlist(), [])

    def test_load_favorites_ignores_missing_or_invalid_entries(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            roms_dir = base / "roms"
            (roms_dir / "PS").mkdir(parents=True, exist_ok=True)
            valid = roms_dir / "PS" / "Game.cue"
            valid.write_bytes(b"cue")
            invalid_ext = roms_dir / "PS" / "Readme.txt"
            invalid_ext.write_text("x", encoding="utf-8")

            manager = PlaylistManager(_DummyConfig(base / "playlists", roms_path=roms_dir), RomScanner(roms_dir))
            favorites_path = manager.get_favorites_playlist_path()
            favorites_path.parent.mkdir(parents=True, exist_ok=True)
            favorites_path.write_text(
                f"{valid}\n{invalid_ext}\n{base / 'missing.gba'}\n",
                encoding="utf-8",
            )

            loaded = manager.load_favorites_playlist()

        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded[0]["path"], str(valid))


class SymlinkedConsoleDirTests(unittest.TestCase):
    """A favourite under a symlinked console directory has to show up (#228).

    ``_console_from_rom_path`` used to resolve before comparing. With
    ``roms/SFC`` a link to another disk, resolving rewrites the path to its
    physical location -- outside the library root -- so ``relative_to`` raised
    and the entry was skipped. The file still existed, so the pruning pass kept
    the line: the favourite was stored and never displayed.
    """

    def _manager(self, tmp_dir):
        base = Path(tmp_dir)
        roms_dir = base / "roms"
        roms_dir.mkdir(parents=True, exist_ok=True)
        elsewhere = base / "storage" / "snes"
        elsewhere.mkdir(parents=True, exist_ok=True)
        (elsewhere / "Super Metroid.sfc").write_bytes(b"rom")
        (roms_dir / "SFC").symlink_to(elsewhere, target_is_directory=True)

        playlists_dir = base / "playlists"
        playlists_dir.mkdir(parents=True, exist_ok=True)
        manager = PlaylistManager(
            _DummyConfig(playlists_dir, roms_path=roms_dir), RomScanner(roms_dir)
        )
        return manager, roms_dir / "SFC" / "Super Metroid.sfc"

    def test_the_console_is_derived_from_the_symlinked_path(self):
        with TemporaryDirectory() as tmp_dir:
            manager, rom_path = self._manager(tmp_dir)
            self.assertEqual(manager._console_from_rom_path(rom_path), "SFC")

    def test_a_favourite_under_the_link_resolves_to_an_entry(self):
        with TemporaryDirectory() as tmp_dir:
            manager, rom_path = self._manager(tmp_dir)

            entries = manager.entries_for_paths([str(rom_path)])

        self.assertEqual([entry["name"] for entry in entries], ["Super Metroid"])
        self.assertEqual(entries[0]["console"], "SFC")

    def test_a_path_outside_the_library_is_still_rejected(self):
        with TemporaryDirectory() as tmp_dir:
            manager, _rom_path = self._manager(tmp_dir)
            stray = Path(tmp_dir) / "storage" / "snes" / "Super Metroid.sfc"

            # Reached by its physical path, it is not under the library root
            # through any console directory -- there is no console to name.
            self.assertIsNone(manager._console_from_rom_path(stray))

    def test_a_rom_directly_in_the_library_root_has_no_console(self):
        with TemporaryDirectory() as tmp_dir:
            manager, _rom_path = self._manager(tmp_dir)
            loose = Path(tmp_dir) / "roms" / "loose.sfc"
            loose.write_bytes(b"rom")

            self.assertIsNone(manager._console_from_rom_path(loose))


if __name__ == "__main__":
    unittest.main()


class ZippedRomPlaylistTests(unittest.TestCase):
    """Regression: a zipped ROM was indexed but dropped when the playlist was read.

    scan_and_rebuild_playlist wrote the archive path correctly, then load_playlist
    re-filtered every line by the console's extensions -- and ".zip" is not one of
    them -- so the game never reached the library. See issue reported after 1.2.0.
    """

    def _build(self, tmp_dir):
        base = Path(tmp_dir)
        roms_dir = base / "roms"
        playlists_dir = base / "playlists"
        playlists_dir.mkdir(parents=True, exist_ok=True)
        manager = PlaylistManager(_DummyConfig(playlists_dir, roms_dir), RomScanner(roms_dir))
        return roms_dir, manager

    def test_zipped_rom_is_listed_with_its_inner_name(self):
        with TemporaryDirectory() as tmp_dir:
            roms_dir, manager = self._build(tmp_dir)
            (roms_dir / "SFC").mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(roms_dir / "SFC" / "Aladdin.zip", "w") as archive:
                archive.writestr("Aladdin (USA).sfc", b"rom-data")

            manager.scan_and_rebuild_playlist("SFC")
            entries = manager.load_playlist("SFC")

            self.assertEqual(len(entries), 1)
            # Inner name, not the archive stem -- this is what cover lookups match.
            self.assertEqual(entries[0]["name"], "Aladdin (USA)")
            self.assertTrue(entries[0]["path"].endswith("Aladdin.zip"))

    def test_zip_without_a_matching_rom_is_not_listed(self):
        with TemporaryDirectory() as tmp_dir:
            roms_dir, manager = self._build(tmp_dir)
            (roms_dir / "SFC").mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(roms_dir / "SFC" / "Docs.zip", "w") as archive:
                archive.writestr("readme.txt", b"nothing playable here")

            manager.scan_and_rebuild_playlist("SFC")
            self.assertEqual(manager.load_playlist("SFC"), [])

    def test_zipped_rom_can_be_favorited(self):
        with TemporaryDirectory() as tmp_dir:
            roms_dir, manager = self._build(tmp_dir)
            (roms_dir / "SFC").mkdir(parents=True, exist_ok=True)
            archive_path = roms_dir / "SFC" / "Aladdin.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("Aladdin (USA).sfc", b"rom-data")

            manager.toggle_favorite({"path": str(archive_path)})
            favorites = manager.load_favorites_playlist()

            self.assertEqual([entry["name"] for entry in favorites], ["Aladdin (USA)"])

    def test_an_arcade_set_is_listed_and_favorited_under_its_set_name(self):
        # Issue 1142: the zip is the game; nothing inside it names anything.
        with TemporaryDirectory() as tmp_dir:
            roms_dir, manager = self._build(tmp_dir)
            (roms_dir / "ARCADE").mkdir(parents=True, exist_ok=True)
            sf2 = roms_dir / "ARCADE" / "sf2.zip"
            with zipfile.ZipFile(sf2, "w") as archive:
                archive.writestr("sf2_09.bin", b"a")
            with zipfile.ZipFile(roms_dir / "ARCADE" / "neogeo.zip", "w") as archive:
                archive.writestr("sp-s2.sp1", b"bios")
            (roms_dir / "ARCADE" / "notes.txt").write_text("x")

            manager.scan_and_rebuild_playlist("ARCADE")
            self.assertEqual([entry["name"] for entry in manager.load_playlist("ARCADE")], ["sf2"])
            manager.toggle_favorite({"path": str(sf2)})
            manager.toggle_favorite({"path": str(roms_dir / "ARCADE" / "neogeo.zip")})
            manager.toggle_favorite({"path": str(roms_dir / "ARCADE" / "notes.txt")})
            self.assertEqual([entry["name"] for entry in manager.load_favorites_playlist()], ["sf2"])

    def test_a_bios_set_or_a_stray_file_is_no_arcade_game(self):
        with TemporaryDirectory() as tmp_dir:
            _roms_dir, manager = self._build(tmp_dir)
            extensions = {".zip", ".7z"}
            for name in ("neogeo.zip", "notes.txt"):
                with self.subTest(name=name):
                    self.assertIsNone(manager._playlist_entry_name(Path(name), "ARCADE", extensions))
            self.assertEqual(manager._playlist_entry_name(Path("mslug.7z"), "ARCADE", extensions), "mslug")

    def test_stale_archive_for_a_fullpath_core_is_not_listed(self):
        # PS cores need a real file; the importer extracts these, so an archive
        # left in the folder by hand is not playable and must not be offered.
        with TemporaryDirectory() as tmp_dir:
            roms_dir, manager = self._build(tmp_dir)
            (roms_dir / "PS").mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(roms_dir / "PS" / "Disc.zip", "w") as archive:
                archive.writestr("Disc.cue", b'FILE "Disc.bin" BINARY\n')

            manager.scan_and_rebuild_playlist("PS")
            self.assertEqual(manager.load_playlist("PS"), [])

    def test_forget_rom_drops_it_from_playlist_and_favorites(self):
        with TemporaryDirectory() as tmp_dir:
            roms_dir, manager = self._build(tmp_dir)
            (roms_dir / "GB").mkdir(parents=True, exist_ok=True)
            kept = roms_dir / "GB" / "Kirby.gb"
            gone = roms_dir / "GB" / "Pokemon.gb"
            for path in (kept, gone):
                path.write_bytes(b"rom")
            manager.scan_and_rebuild_playlist("GB")
            manager.toggle_favorite({"path": str(gone), "console": "GB", "name": "Pokemon"})

            gone.unlink()
            manager.forget_rom("GB", gone)

            self.assertEqual([rom["name"] for rom in manager.load_playlist("GB")], ["Kirby"])
            self.assertEqual(manager.list_favorite_paths(), set())

    def test_repath_rom_follows_a_rename_in_playlist_and_favorites(self):
        with TemporaryDirectory() as tmp_dir:
            roms_dir, manager = self._build(tmp_dir)
            (roms_dir / "GB").mkdir(parents=True, exist_ok=True)
            old = roms_dir / "GB" / "Kirby.gb"
            old.write_bytes(b"rom")
            manager.scan_and_rebuild_playlist("GB")
            manager.toggle_favorite({"path": str(old), "console": "GB", "name": "Kirby"})

            new = roms_dir / "GB" / "Kirby's Dream Land 2.gb"
            old.rename(new)
            manager.repath_rom("GB", old, new)

            self.assertEqual(
                [rom["name"] for rom in manager.load_playlist("GB")], ["Kirby's Dream Land 2"]
            )
            self.assertEqual(manager.list_favorite_paths(), {str(new)})


class FavoriteLookupTests(unittest.TestCase):
    """is_favorite is a per-card call, so it reads paths and nothing else (#217)."""

    def _manager(self, base, favorites=()):
        roms_dir = base / "roms"
        (roms_dir / "FC").mkdir(parents=True, exist_ok=True)
        playlists_dir = base / "playlists"
        playlists_dir.mkdir(parents=True, exist_ok=True)
        if favorites:
            (playlists_dir / "FAVORITES.list").write_text(
                "".join(f"{path}\n" for path in favorites), encoding="utf-8"
            )
        return PlaylistManager(_DummyConfig(playlists_dir, roms_dir), RomScanner(roms_dir))

    def test_a_favorite_is_recognised(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            rom = base / "roms" / "FC" / "Mario.nes"
            manager = self._manager(base, favorites=[rom])
            rom.write_bytes(b"rom-data")
            self.assertTrue(manager.is_favorite(rom))
            self.assertFalse(manager.is_favorite(base / "roms" / "FC" / "Other.nes"))

    def test_no_favorites_file_is_no_favorites(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._manager(base)
            self.assertFalse(manager.is_favorite(base / "roms" / "FC" / "Mario.nes"))
            self.assertEqual(manager.list_favorite_paths(), set())

    def test_the_file_is_parsed_once_per_write_not_once_per_card(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            rom = base / "roms" / "FC" / "Mario.nes"
            rom.parent.mkdir(parents=True, exist_ok=True)
            rom.write_bytes(b"rom-data")
            manager = self._manager(base, favorites=[rom])

            reads = []
            real_open = open

            def spy(file, *args, **kwargs):
                if Path(file).name == "FAVORITES.list":
                    reads.append(str(file))
                return real_open(file, *args, **kwargs)

            import builtins

            builtins.open = spy
            try:
                for _ in range(50):  # a page of cards
                    manager.is_favorite(rom)
            finally:
                builtins.open = real_open
            self.assertEqual(len(reads), 1, reads)

    def test_a_page_of_cards_stats_the_file_once_not_per_card(self):
        # Issue 907: the stamp is compared at most every FAVORITES_STAMP_TTL_S,
        # so a page of stars costs no syscall per card.
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            rom = base / "roms" / "FC" / "Mario.nes"
            rom.parent.mkdir(parents=True, exist_ok=True)
            manager = self._manager(base, favorites=[rom])
            self.assertTrue(manager.is_favorite(rom))
            with unittest.mock.patch.object(Path, "stat", side_effect=AssertionError("stat")):
                for _ in range(200):
                    self.assertTrue(manager.is_favorite(rom))

    def test_an_edit_made_outside_the_app_is_seen_after_the_grace_period(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            rom = base / "roms" / "FC" / "Mario.nes"
            rom.parent.mkdir(parents=True, exist_ok=True)
            manager = self._manager(base)
            self.assertFalse(manager.is_favorite(rom))
            other = self._manager(base)
            other.toggle_favorite({"path": str(rom)})
            self.assertFalse(manager.is_favorite(rom))
            from openemux.core.playlist_manager import FAVORITES_STAMP_TTL_S

            manager._favorites_checked_at -= FAVORITES_STAMP_TTL_S
            self.assertTrue(manager.is_favorite(rom))

    def test_after_the_grace_period_an_unchanged_file_is_not_parsed_again(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            rom = base / "roms" / "FC" / "Mario.nes"
            rom.parent.mkdir(parents=True, exist_ok=True)
            manager = self._manager(base, favorites=[rom])
            self.assertTrue(manager.is_favorite(rom))
            from openemux.core.playlist_manager import FAVORITES_STAMP_TTL_S

            manager._favorites_checked_at -= FAVORITES_STAMP_TTL_S
            with unittest.mock.patch(
                "openemux.core.playlist_manager.read_path_lines",
                side_effect=AssertionError("parsed"),
            ):
                self.assertTrue(manager.is_favorite(rom))

    def test_a_write_invalidates_the_parse(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            rom = base / "roms" / "FC" / "Mario.nes"
            rom.parent.mkdir(parents=True, exist_ok=True)
            rom.write_bytes(b"rom-data")
            manager = self._manager(base)
            self.assertFalse(manager.is_favorite(rom))
            manager.toggle_favorite({"path": str(rom)})
            self.assertTrue(manager.is_favorite(rom))
            manager.toggle_favorite({"path": str(rom)})
            self.assertFalse(manager.is_favorite(rom))

    def test_a_favorite_on_an_unmounted_drive_survives_a_toggle(self):
        # Reading raw lines means an unreachable favorite is merely missing.
        # Resolving them first meant every toggle rewrote the file without it.
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            here = base / "roms" / "FC" / "Mario.nes"
            away = Path("/mnt/external/roms/FC/Chrono Trigger.sfc")
            manager = self._manager(base, favorites=[away])
            here.write_bytes(b"rom-data")

            manager.toggle_favorite({"path": str(here)})

            self.assertEqual(
                manager.list_favorite_paths(), {str(away), str(here)}
            )


class WhatAPlaylistFileMayContainTests(unittest.TestCase):
    """It is a plain list of paths, written and read across sessions."""

    def _manager(self, base):
        roms_dir = base / "roms"
        (roms_dir / "SFC").mkdir(parents=True, exist_ok=True)
        return PlaylistManager(
            _DummyConfig(base / "playlists", roms_path=roms_dir), RomScanner(roms_dir)
        )

    def test_a_console_with_no_playlist_yet_loads_as_empty(self):
        with TemporaryDirectory() as tmp_dir:
            manager = self._manager(Path(tmp_dir))
            self.assertEqual(manager.load_playlist("SFC"), [])

    def test_a_console_that_already_has_one_is_not_rescanned(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._manager(base)
            self.assertTrue(manager.ensure_playlist("SFC"))
            self.assertFalse(manager.ensure_playlist("SFC"))

    def test_blank_lines_are_skipped_and_a_list_without_an_index_still_loads(self):
        # A list written by an older version has no meta index beside it:
        # the names are derived from the files, as they always were.
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._manager(base)
            present = base / "roms" / "SFC" / "Chrono Trigger.sfc"
            present.write_bytes(b"rom")
            playlist = manager.get_playlist_path("SFC")
            playlist.parent.mkdir(parents=True, exist_ok=True)
            playlist.write_text(f"\n{present}\n\n", encoding="utf-8")

            entries = manager.load_playlist("SFC")

        self.assertEqual([entry["name"] for entry in entries], ["Chrono Trigger"])

    def test_a_game_that_left_the_disk_stays_listed_until_the_next_scan(self):
        # Issue 901: a load is a parse, with no exists() per game. The scan
        # is what decides what is on the disk, and the next start's rescan
        # sees the folder's mtime move and drops the game.
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._manager(base)
            rom = base / "roms" / "SFC" / "Chrono Trigger.sfc"
            rom.write_bytes(b"rom")
            manager.scan_and_rebuild_playlist("SFC")
            rom.unlink()
            with unittest.mock.patch.object(Path, "exists", side_effect=AssertionError("stat")):
                names = [entry["name"] for entry in manager.load_playlist("SFC")]
            self.assertEqual(names, ["Chrono Trigger"])
            self.assertFalse(manager.playlist_is_current("SFC"))
            manager.scan_and_rebuild_all_playlists(consoles=["SFC"], only_changed=True)
            self.assertEqual(manager.load_playlist("SFC"), [])

    def test_an_archive_the_core_cannot_open_is_not_a_game(self):
        # PlayStation cores need a real file; the importer extracts these, so
        # a leftover .zip in the index is not playable.
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._manager(base)
            console_dir = base / "roms" / "PS"
            console_dir.mkdir(parents=True, exist_ok=True)
            archive = console_dir / "Final Fantasy VII.zip"
            with zipfile.ZipFile(archive, "w") as zipped:
                zipped.writestr("Final Fantasy VII.cue", b"cue")
            playlist = manager.get_playlist_path("PS")
            playlist.parent.mkdir(parents=True, exist_ok=True)
            playlist.write_text(f"{archive}\n", encoding="utf-8")

            self.assertEqual(manager.load_playlist("PS"), [])

    def test_a_file_the_console_does_not_recognise_is_not_a_game(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._manager(base)
            stray = base / "roms" / "SFC" / "readme.txt"
            stray.write_text("not a game", encoding="utf-8")
            playlist = manager.get_playlist_path("SFC")
            playlist.parent.mkdir(parents=True, exist_ok=True)
            playlist.write_text(f"{stray}\n", encoding="utf-8")

            self.assertEqual(manager.load_playlist("SFC"), [])


class TheMetaIndexTests(unittest.TestCase):
    """What the scan writes beside the list, and what a load reads from it (issue 901)."""

    def _manager(self, base):
        roms_dir = base / "roms"
        (roms_dir / "SFC").mkdir(parents=True, exist_ok=True)
        return PlaylistManager(
            _DummyConfig(base / "playlists", roms_path=roms_dir), RomScanner(roms_dir)
        )

    def test_a_scan_writes_the_names_sizes_dates_and_the_fingerprint(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._manager(base)
            rom = base / "roms" / "SFC" / "Chrono Trigger.sfc"
            rom.write_bytes(b"rom-data")
            manager.scan_and_rebuild_playlist("SFC")
            meta = manager._read_meta("SFC")
        self.assertIn(".", meta["dirs"])
        self.assertEqual(meta["roms"][str(rom)]["name"], "Chrono Trigger")
        self.assertEqual(meta["roms"][str(rom)]["size"], 8)
        self.assertGreater(meta["roms"][str(rom)]["added"], 0)

    def test_a_load_is_a_parse_and_opens_no_archive(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._manager(base)
            (base / "roms" / "FC").mkdir()
            archive = base / "roms" / "FC" / "pack.zip"
            with zipfile.ZipFile(archive, "w") as zipped:
                zipped.writestr("Mega Man 2.nes", b"rom")
            manager.scan_and_rebuild_playlist("FC")
            size = archive.stat().st_size
            with unittest.mock.patch.object(zipfile, "ZipFile", side_effect=AssertionError("opened")):
                entries = manager.load_playlist("FC")
        self.assertEqual([entry["name"] for entry in entries], ["Mega Man 2"])
        self.assertEqual(entries[0]["size"], size)

    def test_an_unchanged_library_is_not_written_again(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._manager(base)
            (base / "roms" / "SFC" / "Game.sfc").write_bytes(b"x")
            manager.scan_and_rebuild_playlist("SFC")
            with unittest.mock.patch(
                "openemux.core.playlist_manager.write_path_lines", side_effect=AssertionError("written")
            ), unittest.mock.patch("openemux.core.atomic_write.os.fsync", side_effect=AssertionError("fsync")):
                manager.scan_and_rebuild_playlist("SFC")

    def test_the_startup_scan_skips_the_consoles_whose_folders_did_not_move(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._manager(base)
            (base / "roms" / "SFC" / "Game.sfc").write_bytes(b"x")
            (base / "roms" / "FC").mkdir()
            (base / "roms" / "FC" / "Game.nes").write_bytes(b"x")
            manager.scan_and_rebuild_all_playlists(consoles=["SFC", "FC"])
            # The FC folder moves: a ROM lands in it.
            import os, time
            old = time.time() - 100
            os.utime(base / "roms" / "SFC", (old, old))
            manager.scan_and_rebuild_playlist("SFC")  # stamps the old time
            (base / "roms" / "FC" / "Another.nes").write_bytes(b"x")
            with unittest.mock.patch.object(
                manager.scanner, "scan_console", wraps=manager.scanner.scan_console
            ) as scan:
                summary = manager.scan_and_rebuild_all_playlists(
                    consoles=["SFC", "FC"], only_changed=True
                )
        self.assertEqual([call.args[0] for call in scan.call_args_list], ["FC"])
        self.assertEqual(summary["skipped"], ["SFC"])
        self.assertEqual(summary["consoles"], {"SFC": 1, "FC": 2})

    def test_a_console_with_no_index_yet_is_never_current(self):
        with TemporaryDirectory() as tmp_dir:
            manager = self._manager(Path(tmp_dir))
            self.assertFalse(manager.playlist_is_current("SFC"))

    def test_an_index_from_an_older_scan_is_not_current(self):
        # ROM patches (issue 1169) were not listed before version 2: the
        # first start after the upgrade rescans, folders untouched or not.
        import json

        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._manager(base)
            (base / "roms" / "SFC" / "Game.sfc").write_bytes(b"x")
            manager.scan_and_rebuild_playlist("SFC")
            self.assertTrue(manager.playlist_is_current("SFC"))
            meta_path = manager.get_meta_path("SFC")
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta["version"] = 1
            meta_path.write_text(json.dumps(meta), encoding="utf-8")
            self.assertFalse(manager.playlist_is_current("SFC"))
            del meta["version"]
            meta_path.write_text(json.dumps(meta), encoding="utf-8")
            self.assertFalse(manager.playlist_is_current("SFC"))

    def test_a_broken_index_is_set_aside_and_the_list_still_loads(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._manager(base)
            rom = base / "roms" / "SFC" / "Game.sfc"
            rom.write_bytes(b"x")
            manager.scan_and_rebuild_playlist("SFC")
            manager.get_meta_path("SFC").write_text("[1, 2]", encoding="utf-8")
            self.assertEqual([e["name"] for e in manager.load_playlist("SFC")], ["Game"])
            self.assertFalse(manager.get_meta_path("SFC").exists())
            manager.get_meta_path("SFC").write_text("{broken json", encoding="utf-8")
            self.assertEqual([e["name"] for e in manager.load_playlist("SFC")], ["Game"])

    def test_a_rename_and_a_removal_follow_in_the_index(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._manager(base)
            rom = base / "roms" / "SFC" / "Game.sfc"
            rom.write_bytes(b"x")
            manager.scan_and_rebuild_playlist("SFC")
            renamed = rom.with_name("Renamed.sfc")
            rom.rename(renamed)
            manager.repath_rom("SFC", rom, renamed)
            self.assertEqual(manager.name_for_path("SFC", renamed), "Renamed")
            self.assertIsNone(manager.name_for_path("SFC", rom))
            manager.forget_rom("SFC", renamed)
            self.assertIsNone(manager.name_for_path("SFC", renamed))
            # A path the index never knew changes nothing.
            manager.repath_rom("SFC", base / "roms" / "SFC" / "nope.sfc", renamed)

    def test_a_renamed_archive_keeps_its_inner_name(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._manager(base)
            (base / "roms" / "FC").mkdir()
            archive = base / "roms" / "FC" / "pack.zip"
            with zipfile.ZipFile(archive, "w") as zipped:
                zipped.writestr("Mega Man 2.nes", b"rom")
            manager.scan_and_rebuild_playlist("FC")
            moved = archive.with_name("moved.zip")
            archive.rename(moved)
            manager.repath_rom("FC", archive, moved)
            self.assertEqual(manager.name_for_path("FC", moved), "Mega Man 2")

    def test_favorites_take_their_names_from_the_index(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._manager(base)
            (base / "roms" / "FC").mkdir()
            archive = base / "roms" / "FC" / "pack.zip"
            with zipfile.ZipFile(archive, "w") as zipped:
                zipped.writestr("Mega Man 2.nes", b"rom")
            manager.scan_and_rebuild_playlist("FC")
            manager.toggle_favorite({"path": str(archive)})
            with unittest.mock.patch.object(zipfile, "ZipFile", side_effect=AssertionError("opened")):
                names = [e["name"] for e in manager.load_favorites_playlist()]
        self.assertEqual(names, ["Mega Man 2"])

    def test_a_console_folder_that_vanished_is_not_current(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._manager(base)
            (base / "roms" / "SFC" / "Game.sfc").write_bytes(b"x")
            manager.scan_and_rebuild_playlist("SFC")
            import shutil
            shutil.rmtree(base / "roms" / "SFC")
            self.assertFalse(manager.playlist_is_current("SFC"))


class TurningPathsIntoEntriesTests(unittest.TestCase):
    """What a drag-and-drop or a collection hands back to the grid."""

    def _manager(self, base):
        roms_dir = base / "roms"
        (roms_dir / "SFC").mkdir(parents=True, exist_ok=True)
        return PlaylistManager(
            _DummyConfig(base / "playlists", roms_path=roms_dir), RomScanner(roms_dir)
        )

    def test_the_same_path_twice_yields_one_entry(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._manager(base)
            rom = base / "roms" / "SFC" / "Chrono Trigger.sfc"
            rom.write_bytes(b"rom")

            entries = manager.entries_for_paths([str(rom), f" {rom} ", ""])

        self.assertEqual(len(entries), 1)

    def test_a_path_outside_the_library_belongs_to_no_console(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._manager(base)
            outside = base / "elsewhere.sfc"
            outside.write_bytes(b"rom")

            self.assertEqual(manager.entries_for_paths([str(outside)]), [])


class RewritingAnIndexThatDoesNotHaveItTests(unittest.TestCase):
    def _manager(self, base):
        roms_dir = base / "roms"
        (roms_dir / "SFC").mkdir(parents=True, exist_ok=True)
        return PlaylistManager(
            _DummyConfig(base / "playlists", roms_path=roms_dir), RomScanner(roms_dir)
        )

    def test_a_rename_of_a_game_no_index_lists_changes_nothing(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._manager(base)
            playlist = manager.get_playlist_path("SFC")
            playlist.parent.mkdir(parents=True, exist_ok=True)
            playlist.write_text("/roms/SFC/Another.sfc\n", encoding="utf-8")

            self.assertEqual(
                manager.repath_rom("SFC", "/roms/SFC/Missing.sfc", "/roms/SFC/New.sfc"),
                0,
            )

    def test_pruning_with_no_favorites_file_at_all_removes_nothing(self):
        with TemporaryDirectory() as tmp_dir:
            manager = self._manager(Path(tmp_dir))
            self.assertEqual(manager.remove_missing_favorites(), 0)


if __name__ == "__main__":
    unittest.main()


class UnreachableFavoritesTests(unittest.TestCase):
    """A library on an external drive must survive a boot without it (#210)."""

    def _manager(self, base):
        roms_dir = base / "roms"
        roms_dir.mkdir(parents=True, exist_ok=True)
        return PlaylistManager(
            _DummyConfig(base / "playlists", roms_path=roms_dir), RomScanner(roms_dir)
        )

    def _favorites(self, manager):
        text = manager.get_favorites_playlist_path().read_text(encoding="utf-8")
        return [line for line in text.splitlines() if line]

    def test_a_favorite_on_an_unmounted_drive_is_kept(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._manager(base)
            # /media/usb is not there at all: the drive is not plugged in.
            unmounted = base / "media" / "usb" / "roms" / "PS" / "Final Fantasy VII.chd"
            manager.toggle_favorite({"path": str(unmounted)})

            removed = manager.remove_missing_favorites()

            self.assertEqual(removed, 0)
            self.assertEqual(self._favorites(manager), [str(unmounted)])

    def test_a_rom_deleted_from_a_mounted_drive_is_pruned(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._manager(base)
            console_dir = base / "roms" / "SFC"
            console_dir.mkdir(parents=True, exist_ok=True)
            gone = console_dir / "Deleted.sfc"
            manager.toggle_favorite({"path": str(gone)})

            removed = manager.remove_missing_favorites()

            self.assertEqual(removed, 1)
            self.assertEqual(self._favorites(manager), [])

    def test_the_reachable_ones_are_pruned_and_the_unreachable_ones_kept(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._manager(base)
            console_dir = base / "roms" / "SFC"
            console_dir.mkdir(parents=True, exist_ok=True)
            present = console_dir / "Chrono Trigger.sfc"
            present.write_bytes(b"rom")
            deleted = console_dir / "Deleted.sfc"
            unmounted = base / "media" / "usb" / "roms" / "PS" / "FF7.chd"
            for path in (present, deleted, unmounted):
                manager.toggle_favorite({"path": str(path)})

            removed = manager.remove_missing_favorites()

            self.assertEqual(removed, 1)
            self.assertEqual(
                sorted(self._favorites(manager)),
                sorted([str(present), str(unmounted)]),
            )

    def test_visiting_favorites_repeatedly_never_erodes_the_list(self):
        # _ensure_favorites_loaded calls this on every visit to the page.
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._manager(base)
            unmounted = base / "media" / "usb" / "roms" / "PS" / "FF7.chd"
            manager.toggle_favorite({"path": str(unmounted)})

            for _ in range(5):
                manager.remove_missing_favorites()

            self.assertEqual(self._favorites(manager), [str(unmounted)])

    def test_starring_a_game_while_a_drive_is_unmounted_keeps_its_favorites(self):
        # The other half of #210, fixed in #280: toggle_favorite rebuilt the
        # file from resolved entries, which dropped everything unreachable.
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._manager(base)
            unmounted = base / "media" / "usb" / "roms" / "PS" / "FF7.chd"
            manager.toggle_favorite({"path": str(unmounted)})

            console_dir = base / "roms" / "SFC"
            console_dir.mkdir(parents=True, exist_ok=True)
            present = console_dir / "Chrono Trigger.sfc"
            present.write_bytes(b"rom")
            manager.toggle_favorite({"path": str(present)})

            self.assertEqual(
                sorted(self._favorites(manager)),
                sorted([str(present), str(unmounted)]),
            )

    def test_unstarring_a_game_leaves_the_unreachable_ones_alone(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._manager(base)
            console_dir = base / "roms" / "SFC"
            console_dir.mkdir(parents=True, exist_ok=True)
            present = console_dir / "Chrono Trigger.sfc"
            present.write_bytes(b"rom")
            unmounted = base / "media" / "usb" / "roms" / "PS" / "FF7.chd"
            manager.toggle_favorite({"path": str(unmounted)})
            manager.toggle_favorite({"path": str(present)})

            manager.toggle_favorite({"path": str(present)})

            self.assertEqual(self._favorites(manager), [str(unmounted)])

    def test_an_unreadable_drive_is_never_pruned(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._manager(base)
            path = base / "roms" / "SFC" / "Chrono Trigger.sfc"
            manager.toggle_favorite({"path": str(path)})

            original_is_dir = Path.is_dir

            def _raising_is_dir(self):
                if self.name == "SFC":
                    raise OSError("host is down")
                return original_is_dir(self)

            with unittest.mock.patch.object(Path, "is_dir", _raising_is_dir):
                removed = manager.remove_missing_favorites()

            self.assertEqual(removed, 0)
            self.assertEqual(self._favorites(manager), [str(path)])


class TheLibraryIndexTests(unittest.TestCase):
    """Every game the scans found, read from the indexes alone (issue 1209)."""

    def test_every_console_index_is_read_and_a_bad_entry_skipped(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            roms_dir = base / "roms"
            (roms_dir / "SFC").mkdir(parents=True)
            (roms_dir / "SFC" / "Mario.sfc").write_bytes(b"1234")
            manager = PlaylistManager(_DummyConfig(base / "playlists", roms_path=roms_dir), RomScanner(roms_dir))
            manager.scan_and_rebuild_playlist("SFC")
            meta = manager.get_meta_path("GB")
            meta.write_text('{"roms": {"/r/GB/Odd.gb": "not a dict", "/r/GB/Kirby.gb": {"size": 2}}}', encoding="utf-8")
            found = manager.indexed_roms()
            self.assertEqual(found[str(roms_dir / "SFC" / "Mario.sfc")], ("SFC", "Mario", 4))
            self.assertEqual(found["/r/GB/Kirby.gb"], ("GB", "Kirby", 2))
            self.assertNotIn("/r/GB/Odd.gb", found)
            self.assertEqual(list(manager.indexed_roms(["GB"])), ["/r/GB/Kirby.gb"])

    def test_a_favorite_that_moved_to_two_places_is_not_pruned(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            roms_dir = base / "roms"
            (roms_dir / "SFC").mkdir(parents=True)
            manager = PlaylistManager(_DummyConfig(base / "playlists", roms_path=roms_dir), RomScanner(roms_dir))
            ambiguous = str(roms_dir / "SFC" / "Copied.sfc")
            deleted = str(roms_dir / "SFC" / "Deleted.sfc")
            manager.toggle_favorite({"path": ambiguous})
            manager.toggle_favorite({"path": deleted})
            self.assertEqual(manager.remove_missing_favorites(keep=[ambiguous]), 1)
            self.assertEqual(manager.list_favorite_paths(), {ambiguous})


class RomPatchIndexTests(unittest.TestCase):
    """A ROM patch keeps its base through the index (issue 1169)."""

    def _manager(self, base):
        roms_dir = base / "roms"
        (roms_dir / "SFC").mkdir(parents=True, exist_ok=True)
        return PlaylistManager(
            _DummyConfig(base / "playlists", roms_path=roms_dir), RomScanner(roms_dir)
        )

    def _library(self, base):
        manager = self._manager(base)
        folder = base / "roms" / "SFC"
        game = folder / "Game.sfc"
        game.write_bytes(b"rom")
        hack = folder / "Game (Hack).ips"
        hack.write_bytes(b"PATCHEOF")
        manager.scan_and_rebuild_playlist("SFC")
        return manager, game, hack

    def test_a_load_and_a_favorite_carry_the_patch(self):
        with TemporaryDirectory() as tmp_dir:
            manager, game, hack = self._library(Path(tmp_dir))
            loaded = {entry["path"]: entry for entry in manager.load_playlist("SFC")}
            favorites = manager.entries_for_paths([str(hack), str(game)])
        expected = {"format": "ips", "base": str(game), "base_name": "Game"}
        self.assertEqual(loaded[str(hack)]["patch"], expected)
        self.assertNotIn("patch", loaded[str(game)])
        self.assertEqual([entry.get("patch") for entry in favorites], [None, expected])

    def test_a_patch_the_index_does_not_know_waits_for_a_scan(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._manager(base)
            hack = base / "roms" / "SFC" / "Hack.bps"
            hack.write_bytes(b"x")
            (base / "playlists").mkdir()
            manager.get_playlist_path("SFC").write_text(f"{hack}\n", encoding="utf-8")
            entries = manager.load_playlist("SFC")
            favorites = manager.entries_for_paths([str(hack)])
        self.assertEqual(entries[0]["patch"], {"format": "bps", "base": "", "base_name": ""})
        self.assertEqual(favorites[0]["patch"]["format"], "bps")

    def test_a_renamed_or_removed_base_is_followed(self):
        with TemporaryDirectory() as tmp_dir:
            manager, game, hack = self._library(Path(tmp_dir))
            renamed = game.with_name("Renamed.sfc")
            manager.repath_rom("SFC", game, renamed)
            moved = manager._read_meta("SFC")["roms"][str(hack)]["patch"]
            manager.forget_rom("SFC", renamed)
            gone = manager._read_meta("SFC")["roms"][str(hack)]["patch"]
        self.assertEqual(moved, {"format": "ips", "base": str(renamed), "base_name": "Renamed"})
        self.assertEqual(gone, {"format": "ips", "base": "", "base_name": ""})

    def test_a_record_that_is_not_an_object_is_skipped(self):
        with TemporaryDirectory() as tmp_dir:
            manager, game, _hack = self._library(Path(tmp_dir))
            meta = manager._read_meta("SFC")
            meta["roms"]["/nope"] = "junk"
            manager.get_meta_path("SFC").write_text(__import__("json").dumps(meta), encoding="utf-8")
            manager._names_cache = None
            self.assertNotIn("/nope", manager._known_meta("SFC"))
            self.assertIn(str(game), manager._known_meta("SFC"))


class ACachedPlaylistTests(unittest.TestCase):
    """Going back to a console reads nothing while its files keep their
    stamps (issue 1282)."""

    def _manager(self, base):
        roms_dir = base / "roms"
        (roms_dir / "SFC").mkdir(parents=True, exist_ok=True)
        return PlaylistManager(
            _DummyConfig(base / "playlists", roms_path=roms_dir), RomScanner(roms_dir)
        )

    @staticmethod
    def _age(manager, console="SFC", seconds=60):
        """Make the console's files look written ``seconds`` ago."""
        import os
        import time

        old = time.time() - seconds
        for path in (manager.get_playlist_path(console), manager.get_meta_path(console)):
            os.utime(path, (old, old))

    def _library(self, base, *names):
        manager = self._manager(base)
        for name in names:
            (base / "roms" / "SFC" / name).write_bytes(b"rom")
        manager.scan_and_rebuild_playlist("SFC")
        return manager

    def _reads(self):
        from openemux.core import playlist_manager as module

        return unittest.mock.patch.object(module, "read_path_lines", wraps=module.read_path_lines)

    def test_an_unchanged_playlist_is_not_read_again(self):
        with TemporaryDirectory() as tmp_dir:
            manager = self._library(Path(tmp_dir), "A.sfc", "B.sfc")
            self._age(manager)
            first = manager.load_playlist("SFC")
            with self._reads() as reads:
                again = manager.load_playlist("SFC")
        reads.assert_not_called()
        self.assertEqual(again, first)

    def test_a_rewritten_playlist_is_read_again(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._library(base, "A.sfc")
            self._age(manager)
            manager.load_playlist("SFC")
            (base / "roms" / "SFC" / "B.sfc").write_bytes(b"rom")
            manager.scan_and_rebuild_playlist("SFC")
            with self._reads() as reads:
                names = [entry["name"] for entry in manager.load_playlist("SFC")]
        reads.assert_called_once()
        self.assertEqual(names, ["A", "B"])

    def test_a_playlist_written_just_now_is_never_trusted(self):
        # The file system's clock is coarse: a second write in the same tick
        # could keep the stamp, so a fresh file is read on every load.
        with TemporaryDirectory() as tmp_dir:
            manager = self._library(Path(tmp_dir), "A.sfc")
            manager.load_playlist("SFC")
            with self._reads() as reads:
                manager.load_playlist("SFC")
        reads.assert_called_once()
        self.assertNotIn("SFC", manager._loaded)

    def test_a_playlist_without_its_index_is_not_cached(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._manager(base)
            rom = base / "roms" / "SFC" / "A.sfc"
            rom.write_bytes(b"rom")
            (base / "playlists").mkdir()
            manager.get_playlist_path("SFC").write_text(f"{rom}\n", encoding="utf-8")
            self.assertIsNone(manager._playlist_stamps("SFC"))
            manager.load_playlist("SFC")
            with self._reads() as reads:
                manager.load_playlist("SFC")
        reads.assert_called_once()

    def test_a_line_the_index_does_not_know_is_not_cached(self):
        # Its name comes from the file and the console's settings, which can
        # change while the list and the index stay as they are.
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._library(base, "A.sfc")
            extra = base / "roms" / "SFC" / "B.sfc"
            extra.write_bytes(b"rom")
            with manager.get_playlist_path("SFC").open("a", encoding="utf-8") as handle:
                handle.write(f"{extra}\n")
            self._age(manager)
            names = [entry["name"] for entry in manager.load_playlist("SFC")]
            with self._reads() as reads:
                manager.load_playlist("SFC")
        self.assertEqual(names, ["A", "B"])
        reads.assert_called_once()
        self.assertNotIn("SFC", manager._loaded)

    def test_an_empty_playlist_without_its_index_is_not_cached(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._manager(base)
            (base / "playlists").mkdir()
            manager.get_playlist_path("SFC").write_text("", encoding="utf-8")
            self.assertEqual(manager.load_playlist("SFC"), [])
        self.assertEqual(manager._loaded, {})

    def test_a_missing_playlist_is_still_empty(self):
        with TemporaryDirectory() as tmp_dir:
            manager = self._manager(Path(tmp_dir))
            self.assertEqual(manager.load_playlist("SFC"), [])
        self.assertEqual(manager._loaded, {})

    def test_what_a_caller_edits_never_reaches_the_cache(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            manager = self._manager(base)
            folder = base / "roms" / "SFC"
            (folder / "Game.sfc").write_bytes(b"rom")
            (folder / "Game (Hack).ips").write_bytes(b"PATCHEOF")
            manager.scan_and_rebuild_playlist("SFC")
            self._age(manager)
            for entry in manager.load_playlist("SFC"):
                entry["name"] = "edited"
                if "patch" in entry:
                    entry["patch"]["base"] = "edited"
            for entry in manager.load_playlist("SFC"):
                entry["name"] = "edited again"
            again = manager.load_playlist("SFC")
        self.assertEqual(sorted(entry["name"] for entry in again), ["Game", "Game (Hack)"])
        patched = [entry for entry in again if "patch" in entry]
        self.assertEqual(len(patched), 1)
        self.assertNotEqual(patched[0]["patch"]["base"], "edited")
