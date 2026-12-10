"""Starting points: the store, the entry launch and the save sandbox (issue 1215)."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from openemux.core import starting_points
from openemux.core.dreamcast_vmu import VmuCardStore
from openemux.core.save_states import AUTO_SLOT
from openemux.core.starting_points import (
    ENTRY_FAILED,
    SANDBOX_STATES,
    ENTRY_LOADED,
    EntryLaunch,
    SaveSandbox,
    StartingPoint,
    StartingPointStore,
    clean_name,
    entry_state_path,
    entry_state_result,
    read_entry_state_result,
)


class _Case(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.root = self.tmp / "starting-points"
        self.roms = self.tmp / "roms" / "SFC"
        self.roms.mkdir(parents=True)
        self.rom = self.roms / "Chrono Trigger.sfc"
        self.rom.write_bytes(b"rom")
        self.states = self.tmp / "states" / "SFC"
        self.states.mkdir(parents=True)
        self.state = self.states / "Chrono Trigger.state3"
        self.state.write_bytes(b"the state")
        self.thumb = self.states / "Chrono Trigger.state3.png"
        self.thumb.write_bytes(b"png")
        self.now = [1000.0]
        ids = iter(f"id{n}" for n in range(100))
        self.store = StartingPointStore(self.root, clock=lambda: self.now[0], new_id=lambda: next(ids))

    def make(self, name="Final level", rom=None, **kwargs):
        point = self.store.create(rom or self.rom, "SFC", self.state, name, **kwargs)
        self.now[0] += 10
        return point


class NameTests(unittest.TestCase):
    def test_a_name_is_one_trimmed_line(self):
        self.assertEqual(clean_name("  Final\n level\t"), "Final level")

    def test_a_long_name_is_cut(self):
        self.assertEqual(len(clean_name("x" * 200)), starting_points.MAX_NAME_LENGTH)

    def test_nothing_is_empty(self):
        self.assertEqual(clean_name(None), "")


class StoreTests(_Case):
    def test_a_starting_point_is_a_copy_of_the_state_and_its_picture(self):
        point = self.make(thumbnail=self.thumb, core="snes9x_libretro.so", core_version="1.62")
        self.assertEqual(point.state_path.read_bytes(), b"the state")
        self.assertEqual(point.thumbnail.read_bytes(), b"png")
        self.assertEqual(point.folder, self.root / "SFC" / "id0")
        meta = json.loads((point.folder / "meta.json").read_text())
        self.assertEqual(meta["name"], "Final level")
        self.assertEqual(meta["core"], "snes9x_libretro.so")
        self.assertEqual(meta["core_version"], "1.62")
        self.assertEqual(meta["version"], starting_points.META_VERSION)

    def test_the_slot_changing_afterwards_does_not_change_it(self):
        point = self.make()
        self.state.write_bytes(b"saved over")
        self.state.unlink()
        self.assertEqual(point.state_path.read_bytes(), b"the state")

    def test_without_a_picture_it_has_none(self):
        point = self.make(thumbnail=self.tmp / "missing.png")
        self.assertIsNone(point.thumbnail)

    def test_an_empty_name_falls_back_to_the_id(self):
        self.assertEqual(self.make(name="   ").name, "id0")

    def test_a_picture_that_cannot_be_copied_is_left_out(self):
        real = shutil.copy2

        def _copy(src, dst, **kwargs):
            if str(src).endswith(".png"):
                raise OSError("no")
            return real(src, dst, **kwargs)

        with mock.patch.object(starting_points.shutil, "copy2", side_effect=_copy), \
                self.assertLogs("openemux.core.starting_points", "WARNING"):
            point = self.make(thumbnail=self.thumb)
        self.assertIsNone(point.thumbnail)

    def test_a_state_that_cannot_be_copied_leaves_nothing_behind(self):
        with self.assertRaises(OSError):
            self.store.create(self.rom, "SFC", self.tmp / "missing.state", "x")
        self.assertEqual(list((self.root / "SFC").iterdir()), [])

    def test_a_game_lists_its_own_points_oldest_first(self):
        first = self.make("One")
        other = self.roms / "Other.sfc"
        self.make("Elsewhere", rom=other)
        second = self.make("Two")
        self.assertEqual([p.id for p in self.store.list_for(self.rom, "SFC")], [first.id, second.id])
        self.assertEqual([p.name for p in self.store.list_for(self.rom, "snes")], ["One", "Two"])
        self.assertEqual([p.name for p in self.store.list_all()], ["Two", "Elsewhere", "One"])

    def test_nothing_yet_lists_nothing(self):
        self.assertEqual(self.store.list_all(), [])
        self.assertEqual(self.store.list_for(self.rom, "SFC"), [])

    def test_a_broken_folder_is_skipped(self):
        self.make()
        (self.root / "SFC" / "junk").mkdir()
        (self.root / "SFC" / "bad").mkdir()
        (self.root / "SFC" / "bad" / "meta.json").write_text("{nope")
        (self.root / "SFC" / "nostate").mkdir()
        (self.root / "SFC" / "nostate" / "meta.json").write_text(json.dumps({"rom": str(self.rom)}))
        (self.root / "SFC" / "list").mkdir()
        (self.root / "SFC" / "list" / "meta.json").write_text("[]")
        (self.root / "stray-file").write_text("x")
        self.assertEqual(len(self.store.list_all()), 1)

    def test_a_bad_creation_time_reads_as_zero(self):
        point = self.make()
        meta = json.loads((point.folder / "meta.json").read_text())
        meta["created"] = "soon"
        (point.folder / "meta.json").write_text(json.dumps(meta))
        self.assertEqual(self.store.get("SFC", point.id).created, 0.0)

    def test_get_finds_one_and_refuses_odd_ids(self):
        point = self.make()
        self.assertEqual(self.store.get("SFC", point.id).name, "Final level")
        for bad in ("", "../x", "a/b", "a\\b", ".hidden", "missing"):
            with self.subTest(bad=bad):
                self.assertIsNone(self.store.get("SFC", bad))

    def test_rename(self):
        point = self.make()
        renamed = self.store.rename(point, "  Boss  rush ")
        self.assertEqual(renamed.name, "Boss rush")
        self.assertEqual(self.store.get("SFC", point.id).name, "Boss rush")
        self.assertIsNone(self.store.rename(point, "  "))

    def test_delete_with_and_without_a_remover(self):
        one, two = self.make("One"), self.make("Two")
        removed = []
        self.assertTrue(self.store.delete(one, remove=lambda path: removed.append(path) or True))
        self.assertEqual(removed, [one.folder])
        self.assertTrue(self.store.delete(two))
        self.assertFalse(two.folder.exists())

    def test_a_delete_that_fails_says_so(self):
        point = self.make()
        with mock.patch.object(starting_points.shutil, "rmtree", side_effect=OSError("busy")), \
                self.assertLogs("openemux.core.starting_points", "WARNING"):
            self.assertFalse(self.store.delete(point))

    def test_a_renamed_game_keeps_its_points(self):
        self.make()
        self.make(rom=self.roms / "Other.sfc")
        new = self.roms / "Renamed.sfc"
        self.assertEqual(self.store.repath(self.rom, new), 1)
        self.assertEqual(self.store.list_for(self.rom, "SFC"), [])
        self.assertEqual([p.name for p in self.store.list_for(new, "SFC")], ["Final level"])

    def test_a_deleted_game_takes_its_points(self):
        point = self.make()
        self.make(rom=self.roms / "Other.sfc")
        self.assertEqual(self.store.forget(self.rom), 1)
        self.assertFalse(point.folder.exists())
        self.assertEqual(len(self.store.list_all()), 1)

    def test_a_deleted_games_points_can_go_to_the_trash(self):
        point = self.make()
        trashed = []
        self.assertEqual(self.store.forget(self.rom, remove=lambda path: trashed.append(path) or True), 1)
        # Separators aside: on Windows the folder read back is spelled with other ones.
        self.assertEqual(
            [str(path).replace("\\", "/") for path in trashed],
            [str(point.folder).replace("\\", "/")],
        )

    def test_an_unreadable_console_folder_is_skipped(self):
        self.make()
        real = Path.iterdir

        def _iterdir(path):
            if path.name == "SFC":
                raise OSError("denied")
            return real(path)

        with mock.patch.object(Path, "iterdir", _iterdir):
            self.assertEqual(self.store.list_all(), [])

    def test_an_unreadable_root_lists_nothing(self):
        self.root.write_text("not a folder")
        self.assertEqual(self.store.list_all(), [])


class EntryLaunchTests(_Case):
    def test_the_entry_file_is_named_after_the_rom_and_slot(self):
        self.assertEqual(entry_state_path(self.states, self.rom, 0), self.states / "Chrono Trigger.state0.entry")

    def test_a_starting_point_is_staged_as_the_entry_file(self):
        point = self.make()
        launch = EntryLaunch(slot=0, state=point.state_path)
        target = launch.stage(self.tmp / "new-states", self.rom)
        self.assertEqual(target.read_bytes(), b"the state")

    def test_a_slot_launch_clears_a_stale_entry_file(self):
        stale = entry_state_path(self.states, self.rom, 3)
        stale.write_bytes(b"old")
        self.assertIsNone(EntryLaunch(slot=3).stage(self.states, self.rom))
        self.assertFalse(stale.exists())
        # And with none there, nothing to do.
        self.assertIsNone(EntryLaunch(slot=3).stage(self.states, self.rom))

    def test_a_slot_launch_overrides_nothing(self):
        self.assertEqual(EntryLaunch(slot=2).overrides(), {})

    def test_the_automatic_state_is_loaded_and_never_staged(self):
        launch = EntryLaunch(slot=AUTO_SLOT)
        self.assertFalse(launch.uses_entry_slot)
        self.assertEqual(launch.overrides(), {"savestate_auto_load": '"true"'})
        self.assertIsNone(launch.stage(self.states, self.rom))
        self.assertEqual(list(self.states.glob("*.entry")), [])

    def test_a_starting_points_states_go_to_its_sandbox(self):
        sandbox = Path("/tmp/sand box")
        self.assertEqual(EntryLaunch(slot=2).states_dir(self.states), self.states)
        launch = EntryLaunch(sandbox=sandbox)
        self.assertEqual(launch.states_dir(self.states), sandbox / SANDBOX_STATES)
        self.assertEqual(launch.overrides()["savestate_directory"], f'"{sandbox / SANDBOX_STATES}"')

    def test_a_starting_point_session_keeps_its_saves_in_the_sandbox(self):
        overrides = EntryLaunch(sandbox=Path("/tmp/sand box")).overrides()
        self.assertEqual(overrides["savefile_directory"], '"/tmp/sand box"')
        for key in (
            "savefiles_in_content_dir", "sort_savefiles_enable", "sort_savefiles_by_content_enable",
            "savestates_in_content_dir", "sort_savestates_enable", "sort_savestates_by_content_enable",
            "savestate_auto_save", "savestate_auto_load",
        ):
            with self.subTest(key=key):
                self.assertEqual(overrides[key], '"false"')


class SandboxTests(_Case):
    def test_the_real_saves_are_copied_in_and_never_back(self):
        srm = self.roms / "Chrono Trigger.srm"
        srm.write_bytes(b"real save")
        (self.roms / "Other.srm").write_bytes(b"not ours")
        sandbox = SaveSandbox(self.tmp / "sandbox")
        self.assertEqual(sandbox.prepare(self.rom, "SFC"), ["Chrono Trigger.srm"])
        self.assertFalse(sandbox.changed())
        (sandbox.directory / "Chrono Trigger.srm").write_bytes(b"session save")
        self.assertTrue(sandbox.changed())
        sandbox.discard()
        self.assertFalse(sandbox.directory.exists())
        self.assertEqual(srm.read_bytes(), b"real save")

    def test_a_rom_patchs_save_keeps_the_patchs_whole_name(self):
        # Issue 1315: a patch is played through a file named after the whole
        # patch name, so RetroArch reads "Fan Hack.bps.srm" in the sandbox.
        hack = self.roms / "Fan Hack.bps"
        hack.write_bytes(b"patch")
        (self.roms / "Fan Hack.bps.srm").write_bytes(b"hack save")
        sandbox = SaveSandbox(self.tmp / "sandbox")
        self.assertEqual(sandbox.prepare(hack, "SFC"), ["Fan Hack.bps.srm"])
        self.assertEqual((sandbox.directory / "Fan Hack.bps.srm").read_bytes(), b"hack save")

    def test_a_state_saved_in_the_session_counts_and_the_entry_file_does_not(self):
        sandbox = SaveSandbox(self.tmp / "sandbox")
        sandbox.prepare(self.rom, "SFC")
        states = sandbox.directory / SANDBOX_STATES
        states.mkdir()
        (states / "Chrono Trigger.state0.entry").write_bytes(b"staged")
        self.assertFalse(sandbox.changed())
        (states / "Chrono Trigger.state").write_bytes(b"quick save")
        self.assertTrue(sandbox.changed())

    def test_the_shared_memory_cards_are_copied_in_too(self):
        rom = self.tmp / "roms" / "GC" / "Game.iso"
        rom.parent.mkdir(parents=True)
        rom.write_bytes(b"iso")
        card = rom.parent / "User" / "GC" / "USA" / "Card A" / "save.gci"
        card.parent.mkdir(parents=True)
        card.write_bytes(b"real card")
        sandbox = SaveSandbox(self.tmp / "sandbox")
        self.assertEqual(sandbox.prepare(rom, "GC"), ["User/GC/USA/Card A/save.gci"])
        copy = sandbox.directory / "User" / "GC" / "USA" / "Card A" / "save.gci"
        self.assertEqual(copy.read_bytes(), b"real card")
        copy.write_bytes(b"session card")
        self.assertTrue(sandbox.changed())
        sandbox.discard()
        self.assertEqual(card.read_bytes(), b"real card")

    def test_a_dreamcast_games_card_is_copied_in_under_its_own_name(self):
        # Issue 1307: Flycast looks for the card by its product id in the
        # save folder, the sandbox here.
        rom = self.tmp / "roms" / "DC" / "Fake Racer.chd"
        rom.parent.mkdir(parents=True)
        rom.write_bytes(b"disc")
        card = rom.parent / "T-0000X.A1.bin"
        card.write_bytes(b"real card")
        cards = VmuCardStore(self.tmp / "vmu_cards.json")
        sandbox = SaveSandbox(self.tmp / "sandbox")
        cards.link(rom, card)
        self.assertEqual(sandbox.prepare(rom, "DC", cards), ["T-0000X.A1.bin"])
        self.assertEqual((sandbox.directory / "T-0000X.A1.bin").read_bytes(), b"real card")
        (sandbox.directory / "T-0000X.A1.bin").write_bytes(b"session card")
        self.assertTrue(sandbox.changed())
        sandbox.discard()
        self.assertEqual(card.read_bytes(), b"real card")

    def test_every_dreamcast_card_beside_the_game_is_copied_in(self):
        # Issue 1307: a card never linked to the game (saved outside
        # OpenEmux) is still the one Flycast opens in a launch beside the ROM.
        rom = self.tmp / "roms" / "DC" / "Fake Racer.chd"
        rom.parent.mkdir(parents=True)
        rom.write_bytes(b"disc")
        (rom.parent / "T-0000X.A1.bin").write_bytes(b"unlinked card")
        (rom.parent / "Fake Racer.A1.bin").write_bytes(b"stem card")
        (rom.parent / "Folder.A1.bin").mkdir()
        sandbox = SaveSandbox(self.tmp / "sandbox")
        self.assertEqual(sandbox.prepare(rom, "DC"), ["Fake Racer.A1.bin", "T-0000X.A1.bin"])
        self.assertEqual((sandbox.directory / "T-0000X.A1.bin").read_bytes(), b"unlinked card")
        # Another console's folder is not looked through for cards.
        other = self.tmp / "roms" / "SNES" / "Game.sfc"
        other.parent.mkdir(parents=True)
        other.write_bytes(b"rom")
        (other.parent / "T-0000X.A1.bin").write_bytes(b"not a card here")
        self.assertEqual(SaveSandbox(self.tmp / "other").prepare(other, "SFC"), [])

    def test_a_dreamcast_card_that_cannot_be_listed_or_copied_is_skipped(self):
        rom = self.tmp / "roms" / "DC" / "Fake Racer.chd"
        rom.parent.mkdir(parents=True)
        rom.write_bytes(b"disc")
        (rom.parent / "T-0000X.A1.bin").write_bytes(b"card")
        sandbox = SaveSandbox(self.tmp / "sandbox")
        with mock.patch.object(starting_points.shutil, "copy2", side_effect=OSError("no")):
            self.assertEqual(sandbox.prepare(rom, "DC"), [])
        with mock.patch.object(starting_points.Path, "iterdir", side_effect=OSError("no")):
            self.assertEqual(sandbox._copy_cards(rom.parent, []), [])

    def test_a_shared_card_that_cannot_be_copied_is_skipped(self):
        rom = self.tmp / "roms" / "GC" / "Game.iso"
        card = rom.parent / "User" / "GC" / "card.raw"
        card.parent.mkdir(parents=True)
        card.write_bytes(b"real card")
        sandbox = SaveSandbox(self.tmp / "sandbox")
        with mock.patch.object(starting_points.shutil, "copy2", side_effect=OSError("no")):
            self.assertEqual(sandbox.prepare(rom, "GC"), [])

    def test_a_new_save_counts_as_a_change(self):
        sandbox = SaveSandbox(self.tmp / "sandbox")
        self.assertEqual(sandbox.prepare(self.rom, "SFC"), [])
        (sandbox.directory / "Chrono Trigger.srm").write_bytes(b"new")
        self.assertTrue(sandbox.changed())

    def test_a_leftover_sandbox_is_emptied_first(self):
        old = self.tmp / "sandbox"
        old.mkdir()
        (old / "stale.srm").write_bytes(b"x")
        sandbox = SaveSandbox(old)
        sandbox.prepare(self.rom, "SFC")
        self.assertEqual(list(old.iterdir()), [])

    def test_a_save_that_cannot_be_copied_is_skipped(self):
        (self.roms / "Chrono Trigger.srm").write_bytes(b"real save")
        sandbox = SaveSandbox(self.tmp / "sandbox")
        with mock.patch.object(starting_points.shutil, "copy2", side_effect=OSError("no")), \
                self.assertLogs("openemux.core.starting_points", "WARNING"):
            self.assertEqual(sandbox.prepare(self.rom, "SFC"), [])

    def test_a_folder_gone_or_a_file_unreadable_hashes_to_nothing(self):
        sandbox = SaveSandbox(self.tmp / "sandbox")
        sandbox.prepare(self.rom, "SFC")
        (sandbox.directory / "sub").mkdir()
        (sandbox.directory / "a.srm").write_bytes(b"x")
        with mock.patch.object(starting_points, "_sha256", side_effect=OSError("no")):
            self.assertEqual(starting_points._hashes(sandbox.directory), {})
        sandbox.discard()
        self.assertEqual(starting_points._hashes(sandbox.directory), {})


class EntryResultTests(_Case):
    def test_retroarchs_verdict(self):
        loaded = '[INFO] [State] Loading entry state from "/s/Game.state0.entry" succeeded.'
        failed = '[INFO] [State] Loading entry state from "/s/Game.state0.entry" failed.'
        self.assertEqual(entry_state_result(loaded), ENTRY_LOADED)
        self.assertEqual(entry_state_result(failed), ENTRY_FAILED)
        # RetroArch before 1.19 words the same verdict differently.
        older = '[INFO] [State] Found entry state in "/s/Game.state2.entry" succeeded.'
        self.assertEqual(entry_state_result(older), ENTRY_LOADED)
        self.assertIsNone(entry_state_result("nothing yet"))
        self.assertIsNone(entry_state_result(None))

    def test_read_from_a_log_file(self):
        log = self.tmp / "retroarch.log"
        log.write_text('Loading entry state from "x" succeeded.\n')
        self.assertEqual(read_entry_state_result(log), ENTRY_LOADED)
        self.assertIsNone(read_entry_state_result(self.tmp / "missing.log"))
        self.assertIsNone(read_entry_state_result(None))


class StartingPointTests(unittest.TestCase):
    def test_paths(self):
        point = StartingPoint("a", "SFC", "/r.sfc", "n", 1.0, Path("/x/a"))
        self.assertEqual(point.state_path, Path("/x/a/state"))
        self.assertIsNone(point.thumbnail)


if __name__ == "__main__":
    unittest.main()
