"""Save-state browsing over the managed states directory (issue #73)."""

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from openemux.core import save_states

ROM = "/roms/SFC/Chrono Trigger (USA).sfc"


class ListStatesTests(unittest.TestCase):
    def _touch(self, directory, name):
        path = Path(directory) / name
        path.write_bytes(b"state")
        return path

    def test_slots_are_parsed_and_sorted(self):
        with TemporaryDirectory() as tmp_dir:
            self._touch(tmp_dir, "Chrono Trigger (USA).state3")
            self._touch(tmp_dir, "Chrono Trigger (USA).state")
            self._touch(tmp_dir, "Chrono Trigger (USA).state1")
            states = save_states.list_states(tmp_dir, ROM)
            self.assertEqual([s.slot for s in states], [0, 1, 3])

    def test_other_roms_and_junk_are_ignored(self):
        with TemporaryDirectory() as tmp_dir:
            self._touch(tmp_dir, "Chrono Trigger (USA).state")
            self._touch(tmp_dir, "Terranigma.state")           # another ROM
            self._touch(tmp_dir, "Chrono Trigger (USA).state.auto")  # auto state
            self._touch(tmp_dir, "Chrono Trigger (USA).state.png")   # screenshot
            self._touch(tmp_dir, "notes.txt")
            states = save_states.list_states(tmp_dir, ROM)
            self.assertEqual([s.slot for s in states], [0])

    def test_companion_thumbnail_is_attached_when_present(self):
        with TemporaryDirectory() as tmp_dir:
            self._touch(tmp_dir, "Chrono Trigger (USA).state2")
            thumb = self._touch(tmp_dir, "Chrono Trigger (USA).state2.png")
            no_thumb = save_states.list_states(tmp_dir, ROM)
            self.assertEqual(no_thumb[0].thumbnail, thumb)
            thumb.unlink()
            self.assertIsNone(save_states.list_states(tmp_dir, ROM)[0].thumbnail)

    def test_missing_directory_is_empty(self):
        self.assertEqual(save_states.list_states("/nope/nothing", ROM), [])

    def test_states_sorted_into_core_subdirectories_are_found(self):
        # RetroArch with sort_savestates_enable files states under
        # <console>/<Core Name>/ -- the layout that hid the user's saves.
        with TemporaryDirectory() as tmp_dir:
            core_dir = Path(tmp_dir) / "Snes9x"
            core_dir.mkdir()
            (core_dir / "Chrono Trigger (USA).state").write_bytes(b"s")
            thumb = core_dir / "Chrono Trigger (USA).state.png"
            thumb.write_bytes(b"p")
            states = save_states.list_states(tmp_dir, ROM)
            self.assertEqual([s.slot for s in states], [0])
            self.assertEqual(states[0].thumbnail, thumb)

    def test_same_slot_in_two_places_keeps_the_newest(self):
        import os

        with TemporaryDirectory() as tmp_dir:
            flat = Path(tmp_dir) / "Chrono Trigger (USA).state"
            flat.write_bytes(b"old")
            os.utime(flat, (1000, 1000))
            core_dir = Path(tmp_dir) / "bsnes"
            core_dir.mkdir()
            newer = core_dir / "Chrono Trigger (USA).state"
            newer.write_bytes(b"new")
            os.utime(newer, (2000, 2000))
            states = save_states.list_states(tmp_dir, ROM)
            self.assertEqual(len(states), 1)
            self.assertEqual(states[0].path, newer)


class SlotEntriesTests(unittest.TestCase):
    """The context menu's slot list: full range, empties visible (issue #73)."""

    def test_full_range_with_empties_as_none(self):
        with TemporaryDirectory() as tmp_dir:
            (Path(tmp_dir) / "Chrono Trigger (USA).state").write_bytes(b"s")
            (Path(tmp_dir) / "Chrono Trigger (USA).state4").write_bytes(b"s")
            entries = save_states.slot_entries(tmp_dir, ROM)
        self.assertEqual(len(entries), 10)
        self.assertEqual([slot for slot, _ in entries], list(range(10)))
        filled = {slot for slot, mtime in entries if mtime is not None}
        self.assertEqual(filled, {0, 4})

    def test_missing_directory_is_all_empty(self):
        entries = save_states.slot_entries("/nope/nothing", ROM)
        self.assertTrue(all(mtime is None for _slot, mtime in entries))
        self.assertEqual(len(entries), 10)


class DeleteStateTests(unittest.TestCase):
    def test_delete_removes_state_and_screenshot(self):
        with TemporaryDirectory() as tmp_dir:
            state_file = Path(tmp_dir) / "Chrono Trigger (USA).state1"
            state_file.write_bytes(b"s")
            thumb = Path(tmp_dir) / "Chrono Trigger (USA).state1.png"
            thumb.write_bytes(b"p")
            state = save_states.list_states(tmp_dir, ROM)[0]
            self.assertTrue(save_states.delete_state(state))
            self.assertFalse(state_file.exists())
            self.assertFalse(thumb.exists())

    def test_delete_of_a_gone_file_reports_failure(self):
        state = save_states.SaveState("/nope/x.state", 0, 0)
        self.assertFalse(save_states.delete_state(state))


class WhatIsNotAStateTests(unittest.TestCase):
    """The states directory holds companions and unrelated files too."""

    def _states(self, tmp_dir, *names):
        console = Path(tmp_dir) / "SFC"
        console.mkdir(parents=True)
        for name in names:
            (console / name).write_bytes(b"state")
        return console

    def test_the_automatic_state_and_the_thumbnails_are_not_slots(self):
        self.assertIsNone(save_states._slot_for(Path("Game.state.auto")))
        self.assertIsNone(save_states._slot_for(Path("Game.png")))
        self.assertEqual(save_states._slot_for(Path("Game.state")), 0)
        self.assertEqual(save_states._slot_for(Path("Game.state3")), 3)

    def test_a_companion_file_is_not_listed_as_a_state(self):
        with TemporaryDirectory() as tmp_dir:
            self._states(
                tmp_dir, "Chrono Trigger (USA).state1", "Chrono Trigger (USA).srm"
            )
            states = save_states.list_states(tmp_dir, ROM)
        self.assertEqual([state.slot for state in states], [1])

    def test_a_file_that_vanishes_mid_scan_is_skipped(self):
        # RetroArch writes into this directory while OpenEmux reads it, so an
        # entry that was listed a moment ago may be gone by the stat.
        class _Vanishing:
            stem = "Chrono Trigger (USA)"
            suffix = ".state2"

            def is_file(self):
                return True

            def is_dir(self):
                return False

            def stat(self):
                raise OSError("gone")

        with TemporaryDirectory() as tmp_dir:
            self._states(tmp_dir, "Chrono Trigger (USA).state1")
            real_entries = save_states._entries

            def _entries(directory):
                return list(real_entries(directory)) + [_Vanishing()]

            with mock.patch.object(save_states, "_entries", _entries):
                states = save_states.list_states(tmp_dir, ROM)

        self.assertEqual([state.slot for state in states], [1])

    def test_the_newest_copy_of_a_slot_is_the_one_that_counts(self):
        # Two cores saved slot 1 and only one of them is what the user just
        # made; the console directory is scanned before its per-core ones, so
        # this is the case where the second copy found is the older.
        with TemporaryDirectory() as tmp_dir:
            console = self._states(tmp_dir, "Chrono Trigger (USA).state1")
            nested = console / "snes9x"
            nested.mkdir()
            older = nested / "Chrono Trigger (USA).state1"
            older.write_bytes(b"older")
            os.utime(older, (1_000_000, 1_000_000))

            states = save_states.list_states(console, ROM)

        self.assertEqual(len(states), 1)
        self.assertEqual(states[0].path.parent.name, "SFC")


class WhenAStateWillNotBudgeTests(unittest.TestCase):
    def test_a_state_that_cannot_be_renamed_does_not_stop_the_rest(self):
        with TemporaryDirectory() as tmp_dir:
            console = Path(tmp_dir) / "SFC"
            console.mkdir(parents=True)
            stuck = console / "Chrono Trigger (USA).state1"
            stuck.write_bytes(b"state")
            (console / "Chrono Trigger (USA).state2").write_bytes(b"state")
            path_class = type(stuck)
            real_rename = path_class.rename

            # Patched on the concrete class and matched by name, so what is
            # refused does not depend on how this platform's paths compare.
            def _refuse(self, target):
                if self.name == stuck.name:
                    raise OSError("read-only")
                return real_rename(self, target)

            with mock.patch.object(path_class, "rename", _refuse):
                with self.assertLogs("openemux.core.save_states", level="WARNING"):
                    moved = save_states.rename_states(
                        tmp_dir, "Chrono Trigger (USA)", "Chrono Trigger"
                    )

        self.assertEqual(moved, 1)

    def test_a_screenshot_that_will_not_delete_is_not_an_error(self):
        # The state itself is gone, which is what the user asked for.
        with TemporaryDirectory() as tmp_dir:
            console = Path(tmp_dir) / "SFC"
            console.mkdir(parents=True)
            state = console / "Chrono Trigger (USA).state1"
            state.write_bytes(b"state")
            thumbnail = console / "Chrono Trigger (USA).state1.png"
            thumbnail.write_bytes(b"png")

            entry = save_states.list_states(tmp_dir, ROM)[0]
            thumbnail.unlink()
            self.assertTrue(save_states.delete_state(entry))
            self.assertFalse(state.exists())


class TheAutomaticStateTests(unittest.TestCase):
    """The ``.state.auto`` RetroArch writes on exit (issue 910)."""

    def test_a_game_with_an_automatic_state_has_one(self):
        with TemporaryDirectory() as tmp_dir:
            console = Path(tmp_dir) / "SFC"
            console.mkdir()
            (console / "Chrono Trigger (USA).state.auto").write_bytes(b"state")
            self.assertTrue(save_states.has_auto_state(console, ROM))

    def test_a_numbered_slot_is_not_the_automatic_state(self):
        with TemporaryDirectory() as tmp_dir:
            console = Path(tmp_dir) / "SFC"
            console.mkdir()
            (console / "Chrono Trigger (USA).state1").write_bytes(b"state")
            (console / "Other Game.state.auto").write_bytes(b"state")
            self.assertFalse(save_states.has_auto_state(console, ROM))

    def test_a_state_sorted_into_a_core_directory_counts(self):
        with TemporaryDirectory() as tmp_dir:
            core_dir = Path(tmp_dir) / "SFC" / "Snes9x"
            core_dir.mkdir(parents=True)
            (core_dir / "Chrono Trigger (USA).state.auto").write_bytes(b"state")
            self.assertTrue(save_states.has_auto_state(Path(tmp_dir) / "SFC", ROM))

    def test_a_console_never_played_has_no_directory_and_no_state(self):
        with TemporaryDirectory() as tmp_dir:
            self.assertFalse(save_states.has_auto_state(Path(tmp_dir) / "N64", ROM))

    def test_a_directory_that_cannot_be_read_is_no_state_either(self):
        with TemporaryDirectory() as tmp_dir:
            console = Path(tmp_dir) / "SFC"
            console.mkdir()
            with mock.patch.object(Path, "is_file", side_effect=OSError("gone")):
                self.assertFalse(save_states.has_auto_state(console, ROM))




class HoldingTheAutomaticStateTests(unittest.TestCase):
    """A session that saves an automatic state only to carry the game across
    a relaunch sets the user's own aside meanwhile (issue 1530)."""

    def _console(self, tmp_dir, core=None):
        console = Path(tmp_dir) / "WII"
        directory = console / core if core else console
        directory.mkdir(parents=True)
        return console, directory

    def test_the_users_state_and_thumbnail_are_set_aside_and_come_back(self):
        with TemporaryDirectory() as tmp_dir:
            console, directory = self._console(tmp_dir, core="dolphin-emu")
            state = directory / "Chrono Trigger (USA).state.auto"
            thumbnail = directory / "Chrono Trigger (USA).state.auto.png"
            state.write_bytes(b"mine")
            thumbnail.write_bytes(b"png")

            self.assertTrue(save_states.hold_auto_state(console, ROM))
            self.assertFalse(state.exists())
            self.assertFalse(thumbnail.exists())
            # Nothing lists it while it is held.
            self.assertFalse(save_states.has_auto_state(console, ROM))
            self.assertEqual(save_states.list_console_states(console, include_auto=True), {})

            # The session saves its own on exit...
            state.write_bytes(b"session")
            thumbnail.write_bytes(b"session png")
            # ...and the end of it puts the user's back.
            self.assertTrue(save_states.release_auto_state(console, ROM))
            self.assertEqual(state.read_bytes(), b"mine")
            self.assertEqual(thumbnail.read_bytes(), b"png")
            self.assertEqual(
                sorted(path.name for path in directory.iterdir()),
                ["Chrono Trigger (USA).state.auto", "Chrono Trigger (USA).state.auto.png"],
            )

    def test_with_nothing_to_hold_the_sessions_state_simply_goes(self):
        with TemporaryDirectory() as tmp_dir:
            console, directory = self._console(tmp_dir)
            self.assertTrue(save_states.hold_auto_state(console, ROM))
            (directory / "Chrono Trigger (USA).state.auto").write_bytes(b"session")
            self.assertTrue(save_states.release_auto_state(console, ROM))
            self.assertEqual(list(directory.iterdir()), [])
            # Nothing held and nothing saved: nothing to do.
            self.assertTrue(save_states.release_auto_state(console, ROM))

    def _stamped(self, path, data, seconds):
        path.write_bytes(data)
        os.utime(path, ns=(seconds * 10**9, seconds * 10**9))

    def test_a_hold_no_session_released_keeps_the_newer_state(self):
        # The app was killed mid-session. Whatever is newer -- the dead
        # session's state, or a later "Resume" session's -- is the game's
        # latest progress.
        with TemporaryDirectory() as tmp_dir:
            console, directory = self._console(tmp_dir)
            held = directory / "Chrono Trigger (USA).state.auto.held"
            held_png = directory / "Chrono Trigger (USA).state.auto.png.held"
            auto = directory / "Chrono Trigger (USA).state.auto"
            self._stamped(held, b"mine", 100)
            held_png.write_bytes(b"png")
            self._stamped(auto, b"newer", 200)
            # Still held: a hold over it would lose it.
            self.assertFalse(save_states.hold_auto_state(console, ROM))
            self.assertTrue(save_states.recover_held_auto_state(console, ROM))
            self.assertEqual([path.name for path in directory.iterdir()], [auto.name])
            self.assertEqual(auto.read_bytes(), b"newer")

    def test_a_held_state_newer_than_the_one_there_comes_back(self):
        with TemporaryDirectory() as tmp_dir:
            console, directory = self._console(tmp_dir)
            self._stamped(directory / "Chrono Trigger (USA).state.auto.held", b"mine", 300)
            self._stamped(directory / "Chrono Trigger (USA).state.auto", b"older", 200)
            self.assertTrue(save_states.recover_held_auto_state(console, ROM))
            self.assertEqual((directory / "Chrono Trigger (USA).state.auto").read_bytes(), b"mine")
            # Held alone: it simply comes back.
            (directory / "Chrono Trigger (USA).state.auto").rename(
                directory / "Chrono Trigger (USA).state.auto.held")
            self.assertTrue(save_states.recover_held_auto_state(console, ROM))
            self.assertEqual(
                [path.name for path in directory.iterdir()], ["Chrono Trigger (USA).state.auto"])
            # Nothing held: nothing to do.
            self.assertTrue(save_states.recover_held_auto_state(console, ROM))

    def test_a_held_state_that_will_not_delete_says_so(self):
        with TemporaryDirectory() as tmp_dir:
            console, directory = self._console(tmp_dir)
            self._stamped(directory / "Chrono Trigger (USA).state.auto.held", b"mine", 100)
            self._stamped(directory / "Chrono Trigger (USA).state.auto", b"newer", 200)
            with mock.patch.object(save_states, "_unlink", return_value=False):
                self.assertFalse(save_states.recover_held_auto_state(console, ROM))

    def test_an_unreadable_held_state_gives_way_to_the_one_there(self):
        with TemporaryDirectory() as tmp_dir:
            console, directory = self._console(tmp_dir)
            (directory / "Chrono Trigger (USA).state.auto.held").write_bytes(b"mine")
            (directory / "Chrono Trigger (USA).state.auto").write_bytes(b"there")
            real = save_states._mtime
            with mock.patch.object(
                save_states, "_mtime",
                side_effect=lambda path: None if path.name.endswith(".held") else real(path),
            ):
                self.assertTrue(save_states.recover_held_auto_state(console, ROM))
            self.assertEqual((directory / "Chrono Trigger (USA).state.auto").read_bytes(), b"there")
            self.assertIsNone(save_states._mtime(directory / "missing"))

    def test_renaming_the_game_takes_a_held_state_with_it(self):
        with TemporaryDirectory() as tmp_dir:
            console, directory = self._console(tmp_dir)
            (directory / "Chrono Trigger (USA).state.auto.held").write_bytes(b"mine")
            (directory / "Chrono Trigger (USA).state.auto.png.held").write_bytes(b"png")
            self.assertEqual(
                save_states.rename_states(console, "Chrono Trigger (USA)", "Chrono Trigger"), 2)
            self.assertTrue(save_states.recover_held_auto_state(console, "/roms/WII/Chrono Trigger.iso"))
            self.assertTrue((directory / "Chrono Trigger.state.auto").is_file())

    def test_a_state_that_cannot_be_set_aside_says_so(self):
        with TemporaryDirectory() as tmp_dir:
            console, directory = self._console(tmp_dir)
            (directory / "Chrono Trigger (USA).state.auto").write_bytes(b"mine")
            path_class = type(directory)
            with mock.patch.object(path_class, "rename", side_effect=OSError("read-only")):
                with self.assertLogs("openemux.core.save_states", level="WARNING"):
                    self.assertFalse(save_states.hold_auto_state(console, ROM))

    def test_a_state_that_cannot_be_put_back_says_so(self):
        with TemporaryDirectory() as tmp_dir:
            console, directory = self._console(tmp_dir)
            (directory / "Chrono Trigger (USA).state.auto").write_bytes(b"mine")
            self.assertTrue(save_states.hold_auto_state(console, ROM))
            path_class = type(directory)
            with mock.patch.object(path_class, "rename", side_effect=OSError("read-only")):
                with self.assertLogs("openemux.core.save_states", level="WARNING"):
                    self.assertFalse(save_states.release_auto_state(console, ROM))

    def test_a_sessions_state_that_will_not_delete_says_so(self):
        with TemporaryDirectory() as tmp_dir:
            console, directory = self._console(tmp_dir)
            (directory / "Chrono Trigger (USA).state.auto").write_bytes(b"session")
            with mock.patch.object(save_states, "_unlink", return_value=False):
                self.assertFalse(save_states.release_auto_state(console, ROM))

    def test_a_console_never_played_or_unreadable_holds_nothing(self):
        with TemporaryDirectory() as tmp_dir:
            self.assertTrue(save_states.hold_auto_state(Path(tmp_dir) / "N64", ROM))
            self.assertTrue(save_states.release_auto_state(Path(tmp_dir) / "N64", ROM))
            console, _directory = self._console(tmp_dir)
            with mock.patch.object(Path, "is_file", side_effect=OSError("gone")):
                self.assertEqual(save_states._held_auto_states(console, ROM), [])


class StemsWithStatesTests(unittest.TestCase):
    """One listing for a whole console (issue 957)."""

    def test_user_slots_count_auto_states_do_not(self):
        import tempfile
        from pathlib import Path

        from openemux.core.save_states import stems_with_states

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Core").mkdir()
            (root / "A.state").write_text("x")
            (root / "Core" / "B.state3").write_text("x")
            (root / "C.state.auto").write_text("x")
            (root / "D.state.png").write_text("x")
            self.assertEqual(stems_with_states(root), {"A", "B"})
            self.assertEqual(stems_with_states(root / "missing"), set())


class ConsoleListingTests(unittest.TestCase):
    """Every game's states in one walk, for the Save States page (issue 1133)."""

    def _write(self, path, mtime):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"state")
        os.utime(path, (mtime, mtime))
        return path

    def test_states_are_grouped_by_stem_newest_first(self):
        with TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            self._write(root / "Chrono Trigger (USA).state", 100)
            self._write(root / "Chrono Trigger (USA).state3", 300)
            self._write(root / "Chrono Trigger (USA).state3.png", 300)
            self._write(root / "Terranigma.state1", 200)
            self._write(root / "notes.txt", 1)
            found = save_states.list_console_states(root)
        self.assertEqual(sorted(found), ["Chrono Trigger (USA)", "Terranigma"])
        self.assertEqual([s.slot for s in found["Chrono Trigger (USA)"]], [3, 0])
        self.assertIsNotNone(found["Chrono Trigger (USA)"][0].thumbnail)

    def test_the_automatic_state_only_when_asked(self):
        with TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            self._write(root / "Snes9x" / "Terranigma.state.auto", 10)
            self.assertEqual(save_states.list_console_states(root), {})
            found = save_states.list_console_states(root, include_auto=True)
        self.assertEqual(found["Terranigma"][0].slot, save_states.AUTO_SLOT)

    def test_the_newest_copy_of_a_slot_wins(self):
        with TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            self._write(root / "Terranigma.state1", 10)
            self._write(root / "Snes9x" / "Terranigma.state1", 20)
            self._write(root / "bsnes" / "Terranigma.state1", 5)
            found = save_states.list_console_states(root)
        self.assertEqual(len(found["Terranigma"]), 1)
        self.assertEqual(found["Terranigma"][0].mtime, 20)

    def test_a_missing_folder_or_a_vanishing_file_lists_nothing(self):
        self.assertEqual(save_states.list_console_states("/no/such/dir"), {})
        with TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            self._write(root / "Terranigma.state1", 10)
            (root / "Dir.state2").mkdir()
            with mock.patch.object(Path, "stat", side_effect=OSError("gone")):
                self.assertEqual(save_states.list_console_states(root), {})

    def test_a_folder_that_cannot_be_checked_is_not_a_folder(self):
        unreadable = mock.Mock()
        unreadable.is_dir.side_effect = PermissionError("denied")
        self.assertFalse(save_states._is_dir(unreadable))

    def test_delete_with_a_remover_hands_it_both_files(self):
        with TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            self._write(root / "Terranigma.state1", 10)
            self._write(root / "Terranigma.state1.png", 10)
            state = save_states.list_states(root, "/r/Terranigma.sfc")[0]
            remove = mock.Mock(return_value=True)
            self.assertTrue(save_states.delete_state(state, remove=remove))
        self.assertEqual([c.args[0].name for c in remove.call_args_list], ["Terranigma.state1", "Terranigma.state1.png"])

    def test_a_remover_that_fails_keeps_the_thumbnail(self):
        with TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            self._write(root / "Terranigma.state1", 10)
            self._write(root / "Terranigma.state1.png", 10)
            state = save_states.list_states(root, "/r/Terranigma.sfc")[0]
            remove = mock.Mock(return_value=False)
            self.assertFalse(save_states.delete_state(state, remove=remove))
        remove.assert_called_once()


if __name__ == "__main__":
    unittest.main()


class RomPatchStemTests(unittest.TestCase):
    def test_a_rom_patch_s_states_carry_its_whole_file_name(self):
        # Issue 1169: never the base ROM's "Game" states.
        from openemux.core.save_states import rom_state_stem

        self.assertEqual(rom_state_stem("/roms/SFC/Game.sfc"), "Game")
        self.assertEqual(rom_state_stem("/roms/SFC/Game.ips"), "Game.ips")
