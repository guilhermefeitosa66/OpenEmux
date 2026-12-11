import unittest
from unittest import mock
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

from openemux.core import artwork_sources, rom_actions
from openemux.core.archives import archive_rom_name, rename_archive_rom_entry
from openemux.core.rom_actions import (
    RomActionError,
    _gio_trash,
    can_rename,
    delete_rom,
    follow_moved_rom,
    rename_rom,
    sanitize_rom_name,
)
from openemux.core.game_relink import Move
from openemux.core.scraper import find_local_art, COVER_ART, LABEL_ART


def _rom(roms_dir, console="GB", name="Kirby", suffix=".gb"):
    path = Path(roms_dir) / console / f"{name}{suffix}"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"rom")
    return {"name": name, "path": str(path), "console": console}


def _art(roms_dir, console, name, kind=COVER_ART, ext="png"):
    path = Path(roms_dir) / console / kind / f"{name}.{ext}"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"art")
    return path


class SanitizeTests(unittest.TestCase):
    def test_rejects_empty_and_path_escapes(self):
        for value in ("", "   ", "..", "a/b", "a\\b"):
            with self.assertRaises(RomActionError):
                sanitize_rom_name(value)

    def test_trims_surrounding_space(self):
        self.assertEqual(sanitize_rom_name("  Super Mario Land "), "Super Mario Land")


class DeleteRomTests(unittest.TestCase):
    def test_trashes_the_file_and_drops_the_composite(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            rom = _rom(base / "roms")
            cache = base / "cache" / "GB"
            cache.mkdir(parents=True)
            (cache / "Kirby.0123456789ab.png").write_bytes(b"png")
            (cache / "Other.0123456789ab.png").write_bytes(b"png")

            trashed = []

            def fake_trash(path):
                trashed.append(Path(path))
                Path(path).unlink()
                return True

            self.assertTrue(
                delete_rom(base / "roms", rom, trash=fake_trash, cache_dir=base / "cache")
            )

            self.assertEqual(trashed, [Path(rom["path"])])
            self.assertFalse((cache / "Kirby.0123456789ab.png").exists())
            self.assertTrue((cache / "Other.0123456789ab.png").exists())

    def test_reports_when_the_trash_refuses(self):
        with TemporaryDirectory() as tmp:
            rom = _rom(Path(tmp))
            with self.assertRaises(RomActionError):
                delete_rom(Path(tmp), rom, trash=lambda path: False)
            self.assertTrue(Path(rom["path"]).exists())

    def test_missing_file_is_an_error_not_a_silent_success(self):
        with TemporaryDirectory() as tmp:
            rom = _rom(Path(tmp))
            Path(rom["path"]).unlink()
            with self.assertRaises(RomActionError):
                delete_rom(Path(tmp), rom, trash=lambda path: True)


class DeletingADiscGameTests(unittest.TestCase):
    """Issue 1141: a sheet's tracks go with it, the library never shows them alone."""

    def _delete(self, sheet, trash=None):
        trashed = []

        def fake_trash(path):
            trashed.append(Path(path).name)
            return True

        rom = {"name": sheet.stem, "path": str(sheet), "console": "DC"}
        with mock.patch("openemux.core.rom_actions.cartridge_render.drop_cached"):
            delete_rom(sheet.parent.parent, rom, trash=trash or fake_trash)
        return trashed

    def test_a_gdi_takes_its_own_tracks_and_leaves_shared_ones(self):
        with TemporaryDirectory() as tmp:
            dc = Path(tmp) / "DC"
            dc.mkdir()
            for name in ("track01.bin", "track02.raw", "shared.bin", "Other.A1.bin"):
                (dc / name).write_bytes(b"x")
            game = dc / "Game.gdi"
            game.write_text(
                "4\n1 0 4 2352 track01.bin 0\n2 756 0 2352 track02.raw 0\n"
                "3 900 4 2352 shared.bin 0\n4 999 4 2352 gone.bin 0\n5 1000 4 2352 track01.bin 0\n"
            )
            (dc / "Other.gdi").write_text("1\n1 0 4 2352 shared.bin 0\n")
            (dc / "notes").mkdir()
            self.assertEqual(self._delete(game), ["Game.gdi", "track01.bin", "track02.raw"])

    def test_a_track_outside_the_folder_is_never_taken(self):
        with TemporaryDirectory() as tmp:
            dc = Path(tmp) / "DC"
            dc.mkdir()
            outside = Path(tmp) / "elsewhere.bin"
            outside.write_bytes(b"x")
            (dc / "track01.bin").write_bytes(b"x")
            game = dc / "Game.cue"
            game.write_text(
                'FILE "track01.bin" BINARY\n'
                'FILE "../elsewhere.bin" BINARY\n'
                f'FILE "{outside}" BINARY\n'
                'FILE "C:elsewhere.bin" BINARY\n'
            )
            self.assertEqual(self._delete(game), ["Game.cue", "track01.bin"])
            self.assertTrue(outside.exists())

    def test_an_unreadable_sheet_beside_keeps_every_track(self):
        with TemporaryDirectory() as tmp:
            dc = Path(tmp) / "DC"
            dc.mkdir()
            (dc / "shared.bin").write_bytes(b"x")
            game = dc / "Game.gdi"
            game.write_text("1\n1 0 4 2352 shared.bin 0\n")
            other = dc / "Other.gdi"
            other.write_text("1\n1 0 4 2352 shared.bin 0\n")
            real = rom_actions.sheet_references
            with mock.patch.object(rom_actions, "sheet_references",
                                   side_effect=lambda s: None if Path(s).name == "Other.gdi" else real(s)), \
                    self.assertLogs("openemux.core.rom_actions", "WARNING"):
                self.assertEqual(self._delete(game), ["Game.gdi"])

    def test_an_unlistable_folder_keeps_every_track(self):
        with TemporaryDirectory() as tmp:
            dc = Path(tmp) / "DC"
            dc.mkdir()
            (dc / "track01.bin").write_bytes(b"x")
            game = dc / "Game.gdi"
            game.write_text("1\n1 0 4 2352 track01.bin 0\n")
            with mock.patch.object(Path, "iterdir", side_effect=OSError("gone")), \
                    self.assertLogs("openemux.core.rom_actions", "WARNING"):
                self.assertEqual(self._delete(game), ["Game.gdi"])

    def test_an_m3u_takes_none_of_its_discs(self):
        with TemporaryDirectory() as tmp:
            dc = Path(tmp) / "DC"
            dc.mkdir()
            (dc / "Game (Disc 1).chd").write_bytes(b"x")
            game = dc / "Game.m3u"
            game.write_text("Game (Disc 1).chd\n")
            self.assertEqual(self._delete(game), ["Game.m3u"])

    def test_a_track_the_trash_refuses_is_logged_not_raised(self):
        with TemporaryDirectory() as tmp:
            dc = Path(tmp) / "DC"
            dc.mkdir()
            (dc / "track01.bin").write_bytes(b"x")
            game = dc / "Game.gdi"
            game.write_text("1\n1 0 4 2352 track01.bin 0\n")
            with self.assertLogs("openemux.core.rom_actions", "WARNING"):
                self._delete(game, trash=lambda path: Path(path).suffix == ".gdi")


class AnArcadeSetKeepsItsNameTests(unittest.TestCase):
    """FinalBurn Neo opens a set by its name, so it is never renamed (issue 1142)."""

    def test_only_an_arcade_game_cannot_be_renamed(self):
        self.assertFalse(can_rename({"console": "ARCADE"}))
        self.assertTrue(can_rename({"console": "GB"}))

    def test_the_rename_is_refused_and_the_file_left_alone(self):
        with TemporaryDirectory() as tmp:
            roms_dir = Path(tmp) / "roms"
            rom = _rom(roms_dir, console="ARCADE", name="sf2", suffix=".zip")
            with self.assertRaises(RomActionError):
                rename_rom(roms_dir, rom, "Street Fighter II")
            self.assertTrue(Path(rom["path"]).exists())


class RenameRomTests(unittest.TestCase):
    def test_renames_file_keeping_extension_and_carries_art_over(self):
        with TemporaryDirectory() as tmp:
            roms_dir = Path(tmp) / "roms"
            rom = _rom(roms_dir, name="Kirby", suffix=".gb")
            _art(roms_dir, "GB", "Kirby", COVER_ART, "png")
            _art(roms_dir, "GB", "Kirby", LABEL_ART, "jpg")

            renamed = rename_rom(roms_dir, rom, "Kirby's Dream Land 2")

            self.assertEqual(renamed["name"], "Kirby's Dream Land 2")
            self.assertTrue(Path(renamed["path"]).exists())
            self.assertTrue(Path(renamed["path"]).name.endswith(".gb"))
            self.assertFalse(Path(rom["path"]).exists())
            self.assertIsNotNone(find_local_art(roms_dir, "GB", "Kirby's Dream Land 2", COVER_ART))
            self.assertIsNotNone(find_local_art(roms_dir, "GB", "Kirby's Dream Land 2", LABEL_ART))
            self.assertIsNone(find_local_art(roms_dir, "GB", "Kirby", COVER_ART))

    def test_the_artwork_source_follows_the_rename(self):
        # Issue #510: a chosen cover is still "chosen by you" after a rename.
        with TemporaryDirectory() as tmp:
            roms_dir = Path(tmp) / "roms"
            rom = _rom(roms_dir, name="Kirby", suffix=".gb")
            _art(roms_dir, "GB", "Kirby", COVER_ART, "png")
            art = find_local_art(roms_dir, "GB", "Kirby", COVER_ART)
            artwork_sources.record(
                roms_dir, "GB", COVER_ART, "Kirby", art, artwork_sources.SOURCE_MANUAL
            )

            rename_rom(roms_dir, rom, "Kirby 2")

            state = artwork_sources.describe(roms_dir, "GB", "Kirby 2", COVER_ART)
            self.assertEqual(state.source, artwork_sources.SOURCE_MANUAL)

    def test_refuses_to_overwrite_an_existing_rom(self):
        with TemporaryDirectory() as tmp:
            roms_dir = Path(tmp) / "roms"
            rom = _rom(roms_dir, name="Kirby")
            _rom(roms_dir, name="Pokemon")
            with self.assertRaises(RomActionError):
                rename_rom(roms_dir, rom, "Pokemon")
            self.assertTrue(Path(rom["path"]).exists())

    def test_archive_entry_is_renamed_so_the_card_follows(self):
        with TemporaryDirectory() as tmp:
            roms_dir = Path(tmp) / "roms"
            archive = roms_dir / "GB" / "Kirby.zip"
            archive.parent.mkdir(parents=True)
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("Kirby.gb", b"rom data")
                zf.writestr("readme.txt", b"notes")
            rom = {"name": "Kirby", "path": str(archive), "console": "GB"}

            renamed = rename_rom(roms_dir, rom, "Kirby 2")

            self.assertTrue(Path(renamed["path"]).name == "Kirby 2.zip")
            self.assertEqual(archive_rom_name(renamed["path"], (".gb",)), "Kirby 2")
            with zipfile.ZipFile(renamed["path"]) as zf:
                self.assertEqual(sorted(zf.namelist()), ["Kirby 2.gb", "readme.txt"])
                self.assertEqual(zf.read("Kirby 2.gb"), b"rom data")

    def test_states_follow_the_rename(self):
        # #134 cause 1: states are keyed on the file stem; slot files, the
        # auto state and thumbnails in the console dir and the per-core
        # subdirectory all move.
        with TemporaryDirectory() as tmp:
            roms_dir = Path(tmp) / "roms"
            states_dir = Path(tmp) / "states" / "GB"
            rom = _rom(roms_dir, name="Kirby", suffix=".gb")
            core_dir = states_dir / "Gambatte"
            core_dir.mkdir(parents=True)
            (states_dir / "Kirby.state").write_bytes(b"s0")
            (states_dir / "Kirby.state1").write_bytes(b"s1")
            (states_dir / "Kirby.state1.png").write_bytes(b"thumb")
            (states_dir / "Kirby.state.auto").write_bytes(b"auto")
            (core_dir / "Kirby.state2").write_bytes(b"s2")
            # A different game sharing the prefix must not be dragged along.
            (states_dir / "Kirby 2.state").write_bytes(b"other")

            rename_rom(roms_dir, rom, "Kirby DX", states_dir=states_dir)

            self.assertTrue((states_dir / "Kirby DX.state").exists())
            self.assertTrue((states_dir / "Kirby DX.state1").exists())
            self.assertTrue((states_dir / "Kirby DX.state1.png").exists())
            self.assertTrue((states_dir / "Kirby DX.state.auto").exists())
            self.assertTrue((core_dir / "Kirby DX.state2").exists())
            self.assertTrue((states_dir / "Kirby 2.state").exists())
            self.assertFalse((states_dir / "Kirby.state").exists())

    def test_screenshots_follow_the_rename(self):
        # They carry the same stem in their names (issue 1133).
        with TemporaryDirectory() as tmp:
            roms_dir = Path(tmp) / "roms"
            shots_dir = Path(tmp) / "screenshots" / "GB"
            shots_dir.mkdir(parents=True)
            rom = _rom(roms_dir, name="Kirby", suffix=".gb")
            (shots_dir / "Kirby-261201-100000.png").write_bytes(b"png")
            (shots_dir / "Kirby 2-261201-100000.png").write_bytes(b"other")

            rename_rom(roms_dir, rom, "Kirby DX", screenshots_dir=shots_dir)

            self.assertTrue((shots_dir / "Kirby DX-261201-100000.png").exists())
            self.assertTrue((shots_dir / "Kirby 2-261201-100000.png").exists())
            self.assertFalse((shots_dir / "Kirby-261201-100000.png").exists())

    def test_state_rename_refuses_to_overwrite(self):
        with TemporaryDirectory() as tmp:
            roms_dir = Path(tmp) / "roms"
            states_dir = Path(tmp) / "states" / "GB"
            states_dir.mkdir(parents=True)
            rom = _rom(roms_dir, name="Kirby", suffix=".gb")
            (states_dir / "Kirby.state").write_bytes(b"mine")
            (states_dir / "Kirby DX.state").write_bytes(b"theirs")

            rename_rom(roms_dir, rom, "Kirby DX", states_dir=states_dir)

            # Both survive: refuse rather than overwrite.
            self.assertEqual((states_dir / "Kirby.state").read_bytes(), b"mine")
            self.assertEqual((states_dir / "Kirby DX.state").read_bytes(), b"theirs")

    def test_battery_saves_follow_the_rename(self):
        # #134 cause 2: the .srm and core-specific companions live next to
        # the ROM under the same stem.
        with TemporaryDirectory() as tmp:
            roms_dir = Path(tmp) / "roms"
            rom = _rom(roms_dir, console="SFC", name="Chrono Trigger", suffix=".smc")
            rom_dir = Path(rom["path"]).parent
            (rom_dir / "Chrono Trigger.srm").write_bytes(b"battery")
            (rom_dir / "Chrono Trigger.data.szsnes").write_bytes(b"core data")
            # Another ROM sharing the stem is its own game and stays put...
            (rom_dir / "Chrono Trigger.sfc").write_bytes(b"other rom")
            # ...and loose artwork next to the ROM is not a save either.
            (rom_dir / "Chrono Trigger.png").write_bytes(b"shot")

            renamed = rename_rom(roms_dir, rom, "CT")

            new_dir = Path(renamed["path"]).parent
            self.assertEqual((new_dir / "CT.srm").read_bytes(), b"battery")
            self.assertEqual((new_dir / "CT.data.szsnes").read_bytes(), b"core data")
            self.assertTrue((rom_dir / "Chrono Trigger.sfc").exists())
            self.assertTrue((rom_dir / "Chrono Trigger.png").exists())
            self.assertFalse((rom_dir / "Chrono Trigger.srm").exists())

    def test_a_disc_sheets_tracks_stay_put(self):
        # Issue 1141: a .gdi names its tracks by file name, so a track sharing
        # the sheet's stem is content the sheet still points at, not a save.
        with TemporaryDirectory() as tmp:
            roms_dir = Path(tmp) / "roms"
            rom = _rom(roms_dir, console="DC", name="Crazy Taxi", suffix=".gdi")
            rom_dir = Path(rom["path"]).parent
            Path(rom["path"]).write_text(
                '2\n1 0 4 2352 "Crazy Taxi.bin" 0\n2 756 0 2352 "Crazy Taxi.raw" 0\n'
            )
            (rom_dir / "Crazy Taxi.bin").write_bytes(b"track 1")
            (rom_dir / "Crazy Taxi.raw").write_bytes(b"track 2")
            (rom_dir / "Crazy Taxi.srm").write_bytes(b"battery")
            # Flycast's per-game memory card: no sheet names it, so it is a
            # save and follows the game.
            (rom_dir / "Crazy Taxi.A1.bin").write_bytes(b"card")

            renamed = rename_rom(roms_dir, rom, "Taxi")

            self.assertEqual(Path(renamed["path"]).name, "Taxi.gdi")
            self.assertTrue((rom_dir / "Crazy Taxi.bin").exists())
            self.assertTrue((rom_dir / "Crazy Taxi.raw").exists())
            self.assertEqual((rom_dir / "Taxi.srm").read_bytes(), b"battery")
            self.assertEqual((rom_dir / "Taxi.A1.bin").read_bytes(), b"card")

    def test_multi_rom_archive_keeps_its_artwork_and_display_name(self):
        # #134 cause 3: the card is named after the entry inside, which the
        # rename cannot touch -- so the artwork must keep that name too.
        with TemporaryDirectory() as tmp:
            roms_dir = Path(tmp) / "roms"
            archive = roms_dir / "GB" / "Pack.zip"
            archive.parent.mkdir(parents=True)
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("One.gb", b"a")
                zf.writestr("Two.gb", b"b")
            # The card shows the inner entry's name; art is keyed on it.
            _art(roms_dir, "GB", "One", COVER_ART, "png")
            rom = {"name": "One", "path": str(archive), "console": "GB"}

            renamed = rename_rom(roms_dir, rom, "Best Pack")

            self.assertTrue(Path(renamed["path"]).name == "Best Pack.zip")
            # Display name unchanged, artwork still reachable under it.
            self.assertEqual(renamed["name"], "One")
            self.assertIsNotNone(find_local_art(roms_dir, "GB", "One", COVER_ART))

    def test_multi_rom_archive_keeps_its_entries(self):
        with TemporaryDirectory() as tmp:
            roms_dir = Path(tmp) / "roms"
            archive = roms_dir / "GB" / "Pack.zip"
            archive.parent.mkdir(parents=True)
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("One.gb", b"a")
                zf.writestr("Two.gb", b"b")

            self.assertFalse(rename_archive_rom_entry(archive, "Whatever", (".gb",)))
            with zipfile.ZipFile(archive) as zf:
                self.assertEqual(sorted(zf.namelist()), ["One.gb", "Two.gb"])


class ALongerNamedGameBesideItTests(unittest.TestCase):
    """A game whose name is this one's plus a dot and more keeps its saves (issue 1308)."""

    def _folder(self, tmp, *names):
        roms_dir = Path(tmp) / "roms"
        folder = roms_dir / "FC"
        folder.mkdir(parents=True)
        for name in ("Fake Quest.nes", "Fake Quest.srm", "Fake Quest. 3.nes", "Fake Quest. 3.srm", *names):
            (folder / name).write_bytes(name.encode())
        return roms_dir, folder

    def _rename(self, roms_dir, folder, name="Fake Quest", file_name="Fake Quest.nes"):
        rom = {"name": name, "path": str(folder / file_name), "console": "FC"}
        rename_rom(roms_dir, rom, "Other Name")
        return sorted(path.name for path in folder.iterdir())

    def test_renaming_the_shorter_name_leaves_the_longer_one_s_save(self):
        with TemporaryDirectory() as tmp:
            roms_dir, folder = self._folder(tmp)
            names = self._rename(roms_dir, folder)
            self.assertEqual((folder / "Fake Quest. 3.srm").read_bytes(), b"Fake Quest. 3.srm")
        self.assertEqual(names, ["Fake Quest. 3.nes", "Fake Quest. 3.srm", "Other Name.nes", "Other Name.srm"])

    def test_a_patch_with_the_longer_name_keeps_its_save_too(self):
        with TemporaryDirectory() as tmp:
            roms_dir, folder = self._folder(tmp, "Fake Quest. 3.ips", "Fake Quest. 3.ips.srm")
            names = self._rename(roms_dir, folder)
        self.assertEqual(names, [
            "Fake Quest. 3.ips", "Fake Quest. 3.ips.srm", "Fake Quest. 3.nes", "Fake Quest. 3.srm",
            "Other Name.nes", "Other Name.srm",
        ])

    def test_an_archived_game_with_the_longer_name_keeps_its_save_and_its_name(self):
        with TemporaryDirectory() as tmp:
            roms_dir = Path(tmp) / "roms"
            folder = roms_dir / "FC"
            folder.mkdir(parents=True)
            for name in ("Fake Quest.nes", "Fake Quest.srm", "Fake Quest. 3.zip", "Fake Quest. 3.srm"):
                (folder / name).write_bytes(name.encode())
            names = self._rename(roms_dir, folder)
        self.assertEqual(names, ["Fake Quest. 3.srm", "Fake Quest. 3.zip", "Other Name.nes", "Other Name.srm"])

    def test_renaming_the_longer_name_takes_only_its_own_save(self):
        with TemporaryDirectory() as tmp:
            roms_dir, folder = self._folder(tmp)
            names = self._rename(roms_dir, folder, "Fake Quest. 3", "Fake Quest. 3.nes")
        self.assertEqual(names, ["Fake Quest.nes", "Fake Quest.srm", "Other Name.nes", "Other Name.srm"])


class WhenTheTrashRefusesTests(unittest.TestCase):
    def test_a_path_the_trash_will_not_take_is_reported_not_raised(self):
        # A volume with no trash directory, or a file already gone: the
        # caller turns this into "could not be moved to the trash".
        with self.assertLogs("openemux.core.file_trash", level="WARNING"):
            self.assertFalse(_gio_trash("/nowhere/at/all/Game.sfc"))

    def test_a_delete_of_a_file_that_is_not_there_says_so(self):
        with TemporaryDirectory() as tmp_dir:
            rom = _rom(tmp_dir)
            Path(rom["path"]).unlink()
            with self.assertRaises(RomActionError):
                delete_rom(Path(tmp_dir), rom)

    def test_a_delete_the_trash_refuses_is_an_error_not_a_silent_no_op(self):
        with TemporaryDirectory() as tmp_dir:
            rom = _rom(tmp_dir)
            with self.assertRaises(RomActionError):
                delete_rom(Path(tmp_dir), rom, trash=lambda _path: False)
            self.assertTrue(Path(rom["path"]).exists())


class RenamingWhatIsNoLongerThereTests(unittest.TestCase):
    def test_a_rom_that_left_the_disk_cannot_be_renamed(self):
        # The library entry outlives the file: a rename from a stale grid.
        with TemporaryDirectory() as tmp_dir:
            rom = _rom(tmp_dir)
            Path(rom["path"]).unlink()
            with self.assertRaises(RomActionError):
                rename_rom(Path(tmp_dir), rom, "Kirby 2")


class TheSaveFilesThatTravelWithARenameTests(unittest.TestCase):
    """Issue #134: the battery save has to follow the ROM, and never clobber."""

    def _rom_with_save(self, tmp_dir, save_suffix=".srm"):
        rom = _rom(tmp_dir)
        save = Path(rom["path"]).with_suffix(save_suffix)
        save.write_bytes(b"save")
        return rom, save

    def test_a_save_whose_target_is_taken_is_left_where_it_is(self):
        with TemporaryDirectory() as tmp_dir:
            rom, save = self._rom_with_save(tmp_dir)
            taken = save.with_name("Kirby 2.srm")
            taken.write_bytes(b"someone else's save")

            with self.assertLogs("openemux.core.rom_actions", level="WARNING"):
                rename_rom(Path(tmp_dir), rom, "Kirby 2")

            self.assertTrue(save.exists())
            self.assertEqual(taken.read_bytes(), b"someone else's save")

    def test_a_save_that_cannot_be_moved_does_not_fail_the_rename(self):
        with TemporaryDirectory() as tmp_dir:
            rom, save = self._rom_with_save(tmp_dir)
            path_class = type(save)
            real_rename = path_class.rename

            # Patched on the concrete class and matched by name, so what is
            # refused does not depend on how this platform's paths compare.
            def _refuse(self, target):
                if self.name == save.name:
                    raise OSError("read-only")
                return real_rename(self, target)

            with mock.patch.object(path_class, "rename", _refuse):
                with self.assertLogs("openemux.core.rom_actions", level="WARNING"):
                    renamed = rename_rom(Path(tmp_dir), rom, "Kirby 2")

            self.assertTrue(Path(renamed["path"]).exists())



class AGameRenamedInTheFileManagerTests(unittest.TestCase):
    """What follows a game found again after an outside rename (issue 1209)."""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        base = Path(self._tmp.name)
        self.roms = base / "roms"
        self.states = base / "states" / "GB"
        self.shots = base / "screenshots" / "GB"
        # Never the real profile's cartridge cache.
        self.cache = base / "cache"
        self.states.mkdir(parents=True)
        self.shots.mkdir(parents=True)
        self.folder = self.roms / "GB" / "Platformers"
        self.folder.mkdir(parents=True)
        self.old = self.roms / "GB" / "Kirby.gb"
        self.new = self.folder / "Kirby DX.gb"
        self.new.write_bytes(b"rom")

    def tearDown(self):
        self._tmp.cleanup()

    def move(self, old_console="GB", new_console="GB", old_name="Kirby", new_name="Kirby DX"):
        return Move(str(self.old), str(self.new), old_console, new_console, old_name, new_name)

    def follow(self, move=None):
        return follow_moved_rom(
            self.roms, move or self.move(), cache_dir=self.cache,
            states_dir=self.states, screenshots_dir=self.shots,
        )

    def test_the_save_beside_it_states_screenshots_and_art_take_the_new_name(self):
        (self.folder / "Kirby.srm").write_bytes(b"save")
        (self.states / "Kirby.state1").write_bytes(b"state")
        (self.shots / "Kirby-261201-100000.png").write_bytes(b"png")
        _art(self.roms, "GB", "Kirby")
        self.assertEqual(self.follow(), 1)
        self.assertEqual((self.folder / "Kirby DX.srm").read_bytes(), b"save")
        self.assertTrue((self.states / "Kirby DX.state1").exists())
        self.assertTrue((self.shots / "Kirby DX-261201-100000.png").exists())
        self.assertIsNotNone(find_local_art(self.roms, "GB", "Kirby DX"))

    def test_a_save_the_new_name_already_has_is_never_overwritten(self):
        (self.folder / "Kirby.srm").write_bytes(b"old save")
        (self.folder / "Kirby DX.srm").write_bytes(b"new save")
        self.assertEqual(self.follow(), 0)
        self.assertEqual((self.folder / "Kirby DX.srm").read_bytes(), b"new save")
        self.assertEqual((self.folder / "Kirby.srm").read_bytes(), b"old save")

    def test_art_the_new_name_already_has_is_never_overwritten(self):
        _art(self.roms, "GB", "Kirby")
        artwork_sources.record(
            self.roms, "GB", COVER_ART, "Kirby", _art(self.roms, "GB", "Kirby"),
            artwork_sources.SOURCE_MANUAL,
        )
        theirs = _art(self.roms, "GB", "Kirby DX", ext="jpg")
        theirs.write_bytes(b"their cover")
        artwork_sources.record(
            self.roms, "GB", COVER_ART, "Kirby DX", theirs, artwork_sources.SOURCE_SYNCED,
        )
        # A label the new name lacks still follows.
        _art(self.roms, "GB", "Kirby", LABEL_ART)
        self.follow()
        self.assertEqual(theirs.read_bytes(), b"their cover")
        self.assertTrue((self.roms / "GB" / COVER_ART / "Kirby.png").exists())
        self.assertFalse((self.roms / "GB" / COVER_ART / "Kirby DX.png").exists())
        self.assertTrue((self.roms / "GB" / LABEL_ART / "Kirby DX.png").exists())
        self.assertEqual(
            artwork_sources.describe(self.roms, "GB", "Kirby DX", COVER_ART).source,
            artwork_sources.SOURCE_SYNCED,
        )

    def test_a_save_another_game_still_answers_to_stays(self):
        (self.folder / "Kirby.gb").write_bytes(b"another game")
        (self.folder / "Kirby.srm").write_bytes(b"its save")
        self.assertEqual(self.follow(), 0)
        self.assertTrue((self.folder / "Kirby.srm").exists())

    def test_a_longer_named_game_s_save_stays(self):
        # Issue 1308: "Kirby. 2.srm" starts with "Kirby." but is Kirby. 2's.
        (self.folder / "Kirby.srm").write_bytes(b"save")
        (self.folder / "Kirby. 2.gb").write_bytes(b"another game")
        (self.folder / "Kirby. 2.srm").write_bytes(b"its save")
        self.assertEqual(self.follow(), 1)
        self.assertEqual((self.folder / "Kirby DX.srm").read_bytes(), b"save")
        self.assertEqual((self.folder / "Kirby. 2.srm").read_bytes(), b"its save")

    def test_a_folder_that_cannot_be_listed_is_logged(self):
        real_iterdir = Path.iterdir

        def _iterdir(path):
            if path == self.folder:
                raise OSError("io")
            return real_iterdir(path)

        with mock.patch.object(Path, "iterdir", _iterdir):
            with self.assertLogs("openemux.core.rom_actions", "WARNING"):
                self.assertEqual(self.follow(), 0)

    def test_a_game_that_only_moved_keeps_every_name(self):
        self.new = self.folder / "Kirby.gb"
        self.new.write_bytes(b"rom")
        (self.states / "Kirby.state1").write_bytes(b"state")
        with mock.patch.object(rom_actions, "rename_local_art") as art:
            self.assertEqual(self.follow(self.move(new_name="Kirby")), 0)
        art.assert_not_called()
        self.assertTrue((self.states / "Kirby.state1").exists())

    def test_without_its_folders_only_the_saves_follow(self):
        (self.folder / "Kirby.srm").write_bytes(b"save")
        self.assertEqual(follow_moved_rom(self.roms, self.move(old_name=""), cache_dir=self.cache), 1)

    def test_a_game_moved_to_another_console_takes_nothing_along(self):
        (self.folder / "Kirby.srm").write_bytes(b"save")
        with self.assertLogs("openemux.core.rom_actions", "INFO"):
            self.assertEqual(self.follow(self.move(old_console="GBC")), 0)
        self.assertTrue((self.folder / "Kirby.srm").exists())


if __name__ == "__main__":
    unittest.main()


class RomPatchRenameTests(unittest.TestCase):
    """Saves follow the game they belong to (issue 1169)."""

    def _folder(self, tmp):
        roms_dir = Path(tmp) / "roms"
        folder = roms_dir / "SFC"
        folder.mkdir(parents=True)
        for name in ("Game.sfc", "Game.srm", "Game.ips", "Game.ips.srm", "Game.bps.srm"):
            (folder / name).write_bytes(b"x")
        return roms_dir, folder

    def test_renaming_a_rom_leaves_a_patch_and_the_patch_s_saves(self):
        with TemporaryDirectory() as tmp:
            roms_dir, folder = self._folder(tmp)
            rom = {"name": "Game", "path": str(folder / "Game.sfc"), "console": "SFC"}
            rename_rom(roms_dir, rom, "New")
            names = sorted(path.name for path in folder.iterdir())
        self.assertEqual(names, ["Game.bps.srm", "Game.ips", "Game.ips.srm", "New.sfc", "New.srm"])

    def test_renaming_a_patch_takes_its_saves_and_states(self):
        with TemporaryDirectory() as tmp:
            roms_dir, folder = self._folder(tmp)
            states = Path(tmp) / "states"
            states.mkdir()
            (states / "Game.ips.state1").write_bytes(b"s")
            (states / "Game.state1").write_bytes(b"s")
            rom = {"name": "Game (IPS)", "path": str(folder / "Game.ips"), "console": "SFC"}
            renamed = rename_rom(roms_dir, rom, "Hack", states_dir=states)
            names = sorted(path.name for path in folder.iterdir())
            state_names = sorted(path.name for path in states.iterdir())
        self.assertEqual(renamed["path"], str(folder / "Hack.ips"))
        self.assertEqual(names, ["Game.bps.srm", "Game.sfc", "Game.srm", "Hack.ips", "Hack.ips.srm"])
        self.assertEqual(state_names, ["Game.state1", "Hack.ips.state1"])
