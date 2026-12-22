"""Every save state and screenshot, grouped by game (issue 1133)."""

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from openemux.core import captures, save_states
from openemux.core.captures import KIND_SCREENSHOTS, KIND_STATES


def _file(path, mtime):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    os.utime(path, (mtime, mtime))
    return path


ROMS = {
    "SFC": [{"name": "Chrono Trigger", "path": "/roms/SFC/Chrono Trigger.sfc"}],
    "FC": [{"name": "Metroid", "path": "/roms/FC/Metroid.nes"}, {"name": "No path"}],
}


class CollectTests(unittest.TestCase):
    def test_states_are_grouped_by_game_the_newest_game_first(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            _file(root / "SFC" / "Chrono Trigger.state", 100)
            _file(root / "SFC" / "Chrono Trigger.state2", 150)
            _file(root / "FC" / "Metroid.state1", 300)
            _file(root / "FC" / "Gone Game.state", 50)
            _file(root / "FC" / "Metroid.state.auto", 400)
            (root / "NOPE").mkdir()  # not a console
            if not (root / "sfc").exists():  # Windows and macOS: same folder as SFC
                (root / "sfc").mkdir()  # an alias spelling, not the folder the app writes
            (root / "GBA").mkdir()  # a console with nothing in it
            _file(root / "stray.txt", 1)
            groups = captures.collect(KIND_STATES, root, ROMS.get)
        self.assertEqual([(g.console, g.stem) for g in groups], [("FC", "Metroid"), ("SFC", "Chrono Trigger"), ("FC", "Gone Game")])
        self.assertEqual([s.slot for s in groups[1].items], [2, 0])
        self.assertEqual(groups[0].rom["name"], "Metroid")
        self.assertEqual(groups[0].title, "Metroid")
        self.assertIsNone(groups[2].rom)
        self.assertEqual(groups[2].title, "Gone Game")
        self.assertEqual(groups[1].newest, 150)

    def test_the_automatic_state_is_listed_only_when_asked(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            _file(root / "FC" / "Metroid.state.auto", 400)
            self.assertEqual(captures.collect(KIND_STATES, root, ROMS.get), [])
            groups = captures.collect(KIND_STATES, root, ROMS.get, include_auto=True)
        self.assertEqual(groups[0].items[0].slot, save_states.AUTO_SLOT)

    def test_a_hidden_game_is_left_out_with_its_captures(self):
        # Issue 1459: gone, not "not in your library".
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            _file(root / "SFC" / "Chrono Trigger.state", 100)
            _file(root / "FC" / "Metroid.state1", 300)
            groups = captures.collect(KIND_STATES, root, ROMS.get, hidden={"/roms/FC/Metroid.nes"})
            self.assertEqual([g.stem for g in groups], ["Chrono Trigger"])
            # The captures two games of one name share stay with the listed one.
            twins = {"FC": [{"name": "Metroid", "path": "/roms/FC/Metroid.nes"},
                            {"name": "Metroid", "path": "/roms/FC/Metroid.zip"}]}
            for hidden in twins["FC"]:
                groups = captures.collect(KIND_STATES, root, twins.get, hidden={hidden["path"]})
                shown = next(g.rom["path"] for g in groups if g.console == "FC")
                self.assertNotEqual(shown, hidden["path"])

    def test_screenshots_are_grouped_the_same_way(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            _file(root / "SFC" / "Chrono Trigger-261201-100000.png", 100)
            _file(root / "SFC" / "Chrono Trigger-261202-100000.png", 200)
            groups = captures.collect(KIND_SCREENSHOTS, root, lambda _c: [])
        self.assertEqual(len(groups), 1)
        self.assertEqual(len(groups[0].items), 2)
        self.assertIsNone(groups[0].rom)

    def test_a_missing_root_has_nothing(self):
        self.assertEqual(captures.collect(KIND_STATES, "/no/such/root", ROMS.get), [])

    def test_a_rom_with_no_name_is_titled_by_its_stem(self):
        group = captures.CaptureGroup("SFC", "Stem", {"path": "/x/Stem.sfc"}, [])
        self.assertEqual(group.title, "Stem")


class AnyPresentTests(unittest.TestCase):
    def test_states(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "SFC").mkdir()
            self.assertFalse(captures.any_present(KIND_STATES, root))
            _file(root / "SFC" / "Chrono Trigger.state.auto", 1)
            self.assertFalse(captures.any_present(KIND_STATES, root))
            self.assertTrue(captures.any_present(KIND_STATES, root, include_auto=True))

    def test_screenshots(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "SFC").mkdir()
            self.assertFalse(captures.any_present(KIND_SCREENSHOTS, root))
            _file(root / "SFC" / "Chrono Trigger-261201-100000.png", 1)
            self.assertTrue(captures.any_present(KIND_SCREENSHOTS, root))

    def test_a_hidden_games_captures_do_not_count(self):
        # Issue 1459: the sidebar row goes when only a hidden game has any.
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "FC").mkdir()
            (root / "SFC").mkdir()
            chrono = {"path": "/roms/SFC/Chrono Trigger.sfc"}
            metroid = {"path": "/roms/FC/Metroid.nes"}
            roms = {"SFC": [chrono], "FC": [metroid]}
            _file(root / "SFC" / "Chrono Trigger-261201-100000.png", 1)
            hidden = {chrono["path"]}
            self.assertTrue(captures.any_present(KIND_SCREENSHOTS, root, roms_for=roms.get))
            self.assertFalse(captures.any_present(KIND_SCREENSHOTS, root, roms_for=roms.get, hidden=hidden))
            _file(root / "FC" / "Metroid-261201-100000.png", 2)
            self.assertTrue(captures.any_present(KIND_SCREENSHOTS, root, roms_for=roms.get, hidden=hidden))


class FilterTests(unittest.TestCase):
    def test_by_title_case_insensitively(self):
        groups = [captures.CaptureGroup("SFC", "Chrono Trigger", None, []), captures.CaptureGroup("FC", "Metroid", None, [])]
        self.assertEqual([g.stem for g in captures.filter_groups(groups, " chrono ")], ["Chrono Trigger"])
        self.assertEqual(len(captures.filter_groups(groups, "")), 2)
        self.assertEqual(captures.filter_groups(groups, "zelda"), [])


if __name__ == "__main__":
    unittest.main()
