"""Which folder of the ROM root holds which console (issue 1147)."""

import os
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from openemux.core import library_layout
from openemux.core.library_layout import (
    HOW_ALIAS,
    HOW_DETECTED,
    HOW_ID,
    HOW_USER,
    LibraryLayout,
    console_for_folder_name,
    infer_folder_console,
    iter_console_files,
    normalize_folder_config,
    normalize_folder_name,
)
from openemux.core.systems import FOLDER_ALIASES, SYSTEM_IDS, get_system_display_name


def _touch(path, data=b"x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


class TheAliasTableTests(unittest.TestCase):
    def test_every_console_has_aliases(self):
        self.assertEqual(sorted(FOLDER_ALIASES), sorted(SYSTEM_IDS))

    def test_each_console_is_found_by_its_id_and_every_alias(self):
        for console, aliases in FOLDER_ALIASES.items():
            for name in (console, console.lower(), *aliases):
                with self.subTest(console=console, name=name):
                    self.assertEqual(console_for_folder_name(name), console)

    def test_no_alias_names_two_consoles(self):
        seen = {}
        for console, aliases in FOLDER_ALIASES.items():
            for alias in (console, *aliases):
                key = normalize_folder_name(alias)
                self.assertIn(seen.setdefault(key, console), (console,), key)

    def test_aliases_are_written_normalised(self):
        for aliases in FOLDER_ALIASES.values():
            for alias in aliases:
                self.assertEqual(normalize_folder_name(alias), alias)

    def test_the_display_name_of_most_consoles_is_recognised(self):
        # "Nintendo (NES)" and friends carry a parenthesis; the plain names do.
        for console in ("SFC", "MD", "GBA", "PS", "N64", "LYNX"):
            name = get_system_display_name(console).split(" (")[0]
            self.assertIn(console_for_folder_name(name), (console, None))

    def test_spelling_variants_are_one_name(self):
        for name in ("Super Nintendo", "super_nintendo", "SUPER-NINTENDO", "super.nintendo", "SNES"):
            self.assertEqual(console_for_folder_name(name), "SFC")
        self.assertEqual(console_for_folder_name("Sega Mega Drive"), "MD")
        self.assertEqual(console_for_folder_name("PlayStation"), "PS")

    def test_ambiguous_names_are_left_out(self):
        for name in ("nintendo", "sega", "atari", "ngc", "roms", "Random"):
            self.assertIsNone(console_for_folder_name(name))


class InferenceTests(unittest.TestCase):
    def test_unique_extensions_vote(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _touch(folder / "a.sfc")
            _touch(folder / "sub" / "b.smc")
            self.assertEqual(infer_folder_console(folder), ("SFC", ["SFC"]))

    def test_the_winner_needs_ninety_percent(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for index in range(8):
                _touch(folder / f"{index}.sfc")
            _touch(folder / "x.gba")
            _touch(folder / "y.gba")
            console, candidates = infer_folder_console(folder)
            self.assertIsNone(console)
            self.assertEqual(candidates[:2], ["SFC", "GBA"])

    def test_ambiguous_files_never_vote(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _touch(folder / "disc.cue")
            _touch(folder / "disc.bin")
            console, candidates = infer_folder_console(folder)
            self.assertIsNone(console)
            self.assertIn("PS", candidates)
            self.assertIn("SATURN", candidates)

    def test_a_tie_keeps_the_most_likely_console_first(self):
        # Every .bin console ties; the curated detection order breaks it,
        # not the canonical list order (issue 1420), which would put the
        # Virtual Boy first.
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _touch(folder / "one.bin")
            _touch(folder / "two.bin")
            console, candidates = infer_folder_console(folder)
            self.assertIsNone(console)
            self.assertEqual(candidates[:6], ["MD", "PS", "PS2", "A2600", "SMS", "PCE"])

    def test_a_zip_votes_with_what_it_holds(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with zipfile.ZipFile(folder / "game.zip", "w") as archive:
                archive.writestr("Game.gba", b"rom")
            self.assertEqual(infer_folder_console(folder)[0], "GBA")

    def test_the_app_folders_and_unknown_files_are_not_read(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _touch(folder / "covers" / "x.gba")
            _touch(folder / "bios" / "y.gba")
            _touch(folder / "readme.txt")
            self.assertEqual(infer_folder_console(folder), (None, []))

    def test_only_so_many_files_are_read(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for index in range(5):
                _touch(folder / f"{index}.nes")
            self.assertEqual(len(list(iter_console_files(folder, limit=3))), 3)
            with mock.patch.object(library_layout, "INFERENCE_FILE_LIMIT", 2):
                self.assertEqual(infer_folder_console(folder)[0], "FC")

    def test_a_root_under_a_folder_called_bios_is_still_read(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "bios" / "Covers" / "games"
            _touch(folder / "a.gb")
            self.assertEqual([f.name for f in iter_console_files(folder)], ["a.gb"])


class TheLayoutTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "roms"
        self.root.mkdir()
        self.addCleanup(library_layout.forget)

    def mk(self, *names):
        for name in names:
            (self.root / name).mkdir(parents=True, exist_ok=True)

    def test_a_muos_library_is_read_as_it_is(self):
        self.mk("SNES", "GBA", "Genesis", ".hidden", "covers")
        _touch(self.root / "loose.sfc")
        _touch(self.root / "Random" / "a.sfc")
        _touch(self.root / "Discs" / "a.cue")
        layout = LibraryLayout(self.root)
        found = {entry.name: (entry.console, entry.how) for entry in layout.entries}
        self.assertEqual(
            found,
            {
                "GBA": ("GBA", HOW_ID),
                "Genesis": ("MD", HOW_ALIAS),
                "Random": ("SFC", HOW_DETECTED),
                "SNES": ("SFC", HOW_ALIAS),
            },
        )
        self.assertEqual([entry.name for entry in layout.unassigned], ["Discs"])
        self.assertEqual(layout.new_detections, {"Random": "SFC"})
        self.assertEqual(layout.consoles(), ["SFC", "GBA", "MD"])
        self.assertEqual(layout.all_names(), ["GBA", "Genesis", "Random", "SNES", "Discs"])

    def test_the_primary_folder_order(self):
        self.mk("SFC", "snes", "Super Nintendo")
        _touch(self.root / "Mine" / "a.sfc")
        layout = LibraryLayout(self.root)
        self.assertEqual(layout.folders("SFC"), [self.root / n for n in ("SFC", "snes", "Super Nintendo", "Mine")])
        layout = LibraryLayout(self.root, folders={"SFC": ["Mine"]})
        self.assertEqual(layout.primary("SFC"), self.root / "Mine")
        self.assertEqual(layout.entry("Mine").how, HOW_USER)

    def test_a_console_without_a_folder_has_one_to_be(self):
        layout = LibraryLayout(self.root)
        self.assertEqual(layout.primary("SNES"), self.root / "SFC")
        self.assertEqual(layout.folders("SFC"), [])
        layout = LibraryLayout(self.root, folders={"SFC": ["snes"]})
        self.assertEqual(layout.primary("SFC"), self.root / "snes")

    def test_a_user_folder_matches_ignoring_case(self):
        self.mk("MyGames")
        layout = LibraryLayout(self.root, folders={"GBA": ["mygames"]})
        self.assertEqual(layout.console_of_name("MyGames"), "GBA")

    def test_ignored_and_detected_settings(self):
        self.mk("Stuff", "Other")
        layout = LibraryLayout(self.root, detected={"Other": "PS"}, ignored=["stuff"])
        self.assertEqual([e.name for e in layout.ignored], ["Stuff"])
        self.assertEqual(layout.console_of_name("Other"), "PS")
        self.assertEqual(layout.new_detections, {})

    def test_without_inference_an_unknown_folder_is_unassigned(self):
        _touch(self.root / "Random" / "a.sfc")
        layout = LibraryLayout(self.root, infer=False)
        self.assertEqual([e.name for e in layout.unassigned], ["Random"])

    def test_console_of_path(self):
        self.mk("snes")
        layout = LibraryLayout(self.root)
        self.assertEqual(layout.console_of_path(self.root / "snes" / "a.sfc"), "SFC")
        self.assertIsNone(layout.console_of_path(self.root / "a.sfc"))
        self.assertIsNone(layout.console_of_path("/elsewhere/snes/a.sfc"))
        self.assertIsNone(layout.console_of_name("nope"))

    def test_a_root_that_cannot_be_listed_is_empty(self):
        layout = LibraryLayout(self.root / "missing")
        self.assertEqual(layout.entries, [])

    def test_a_file_named_like_a_console_is_not_a_folder(self):
        _touch(self.root / "SFC")
        self.assertEqual(LibraryLayout(self.root).entries, [])


class TheConfigShapeTests(unittest.TestCase):
    def test_bad_entries_are_dropped(self):
        folders, detected, ignored = normalize_folder_config(
            {"snes": ["a", "a", 3, ""], "XX": ["b"], "GBA": "c", "FC": 7},
            {"x": "MD", "y": "XX", "": "MD", "z": 4},
            ["k", "k", 1],
        )
        self.assertEqual(folders, {"SFC": ["a"], "GBA": ["c"]})
        self.assertEqual(detected, {"x": "MD"})
        self.assertEqual(ignored, ["k"])
        self.assertEqual(normalize_folder_config("x", [], "y"), ({}, {}, ["y"]))


class TheRegistryTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.addCleanup(library_layout.forget)

    def test_a_layout_is_kept_until_the_root_changes(self):
        (self.root / "SFC").mkdir()
        first = library_layout.layout_for(self.root)
        self.assertIs(library_layout.layout_for(self.root), first)
        self.assertIsNot(library_layout.layout_for(self.root, refresh=True), first)
        library_layout.forget(self.root)
        self.assertIsNot(library_layout.layout_for(self.root), first)

    def test_configure_changes_the_answer(self):
        (self.root / "Mine").mkdir()
        self.assertEqual(library_layout.console_dirs(self.root, "GBA"), [])
        library_layout.configure(self.root, folders={"GBA": ["Mine"]})
        self.addCleanup(library_layout.configure, self.root)
        self.assertEqual(library_layout.console_dirs(self.root, "GBA"), [self.root / "Mine"])
        self.assertEqual(library_layout.console_dir(self.root, "GBA"), self.root / "Mine")
        self.assertEqual(library_layout.console_of_path(self.root, self.root / "Mine" / "a.gba"), "GBA")

    def test_ensure_console_dir_makes_the_primary(self):
        target = library_layout.ensure_console_dir(self.root, "SFC", "bios")
        self.assertEqual(target, self.root / "SFC" / "bios")
        self.assertTrue(target.is_dir())
        self.assertEqual(library_layout.ensure_console_dir(self.root, "SFC"), self.root / "SFC")
        self.assertEqual(library_layout.console_dirs(self.root, "SFC"), [self.root / "SFC"])

    def test_a_layout_built_while_the_settings_changed_is_not_kept(self):
        real = library_layout.LibraryLayout

        def _racing(*args, **kwargs):
            library_layout.configure(self.root, folders={"GBA": ["x"]})
            return real(*args, **kwargs)

        self.addCleanup(library_layout.configure, self.root)
        with mock.patch.object(library_layout, "LibraryLayout", _racing):
            library_layout.layout_for(self.root)
        self.assertNotIn(os.path.normpath(str(self.root)), library_layout._CACHE)

    def test_a_missing_root_has_no_stamp(self):
        self.assertEqual(library_layout.layout_for(self.root / "missing").entries, [])


class TheConfigManagerTests(unittest.TestCase):
    """``ConfigManager``'s side: the settings and their registry."""

    def setUp(self):
        from openemux.core.config import ConfigManager

        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        base = Path(self._tmp.name)
        self.root = base / "roms"
        self.root.mkdir()
        self.config = ConfigManager(base / "cfg" / "config.yaml")
        self.config.set_roms_path(self.root)
        self.addCleanup(library_layout.forget)

    def library(self):
        return self.config.config["library"]

    def test_the_console_dir_is_the_primary(self):
        (self.root / "snes").mkdir()
        self.assertEqual(self.config.get_console_dir("SFC"), self.root / "snes")
        self.assertEqual(self.config.get_console_bios_dir("SFC"), self.root / "snes" / "bios")
        made = self.config.ensure_console_dir("GBA", "covers")
        self.assertTrue(made.is_dir())

    def test_an_inferred_folder_is_written_down(self):
        _touch(self.root / "Mine" / "a.gba")
        layout = self.config.refresh_library_layout()
        self.assertEqual(layout.console_of_name("Mine"), "GBA")
        self.assertEqual(self.library()["detected_folders"], {"Mine": "GBA"})
        # Seen again, nothing new to write.
        self.config.refresh_library_layout()
        self.assertEqual(self.library()["detected_folders"], {"Mine": "GBA"})

    def test_assigning_keeps_the_primary(self):
        (self.root / "SFC").mkdir()
        (self.root / "Discs").mkdir()
        self.config.assign_console_folder("Discs", "SFC")
        self.assertEqual(self.library()["folders"], {"SFC": ["SFC", "Discs"]})
        self.assertEqual(self.config.get_console_dir("SFC"), self.root / "SFC")
        # Reassigned elsewhere, then marked as not a console folder.
        self.config.assign_console_folder("Discs", "PS")
        self.assertEqual(self.library()["folders"], {"SFC": ["SFC"], "PS": ["Discs"]})
        self.config.assign_console_folder("Discs", None)
        self.assertEqual(self.library()["ignored_folders"], ["Discs"])
        self.assertEqual(self.library()["folders"], {"SFC": ["SFC"]})
        self.config.assign_console_folder("Discs", "PS")
        self.assertNotIn("ignored_folders", self.library())

    def test_a_damaged_library_section_reads_as_no_settings(self):
        self.config.config["library"] = "broken"
        self.assertEqual(self.config._library_folder_settings(), ({}, {}, []))

    def test_assigning_a_console_with_no_folder(self):
        (self.root / "Discs").mkdir()
        self.config.assign_console_folder("Discs", "PS")
        self.assertEqual(self.library()["folders"], {"PS": ["Discs"]})

    def test_following_a_rename_of_the_primary(self):
        (self.root / "snes").mkdir()
        self.config.follow_console_folder_move("SFC", "SFC", "snes", True, False)
        self.assertEqual(self.library()["folders"], {"SFC": ["snes"]})

    def test_following_a_rename_of_a_second_folder(self):
        (self.root / "SFC").mkdir()
        (self.root / "extra").mkdir()
        self.config.follow_console_folder_move("SFC", "snes", "extra", False, False)
        self.assertEqual(self.library()["folders"], {"SFC": ["SFC", "extra"]})
        self.config.follow_console_folder_move("SFC", "extra", "more", False, False)
        self.assertEqual(self.library()["folders"], {"SFC": ["SFC", "more"]})

    def test_merging_into_the_primary_keeps_it_primary(self):
        # Review of PR 1161: "Merge snes into SFC" used to hand the primary
        # slot to a third folder.
        for name in ("SFC", "snes", "Super Nintendo"):
            (self.root / name).mkdir()
        self.config.follow_console_folder_move("SFC", "snes", "SFC", False, False)
        self.assertEqual(self.library()["folders"], {"SFC": ["SFC"]})
        self.library()["folders"] = {"SFC": ["SFC", "snes", "other"]}
        self.config.save_config()
        self.config.follow_console_folder_move("SFC", "snes", "SFC", False, False)
        self.assertEqual(self.library()["folders"], {"SFC": ["SFC", "other"]})

    def test_bios_in_a_second_folder_is_found(self):
        (self.root / "PS" / "bios").mkdir(parents=True)
        self.assertEqual(self.config.get_console_bios_dir("PS"), self.root / "PS" / "bios")
        (self.root / "PS" / "bios").rmdir()
        (self.root / "psx" / "bios").mkdir(parents=True)
        library_layout.forget()
        self.assertEqual(self.config.get_console_bios_dir("PS"), self.root / "psx" / "bios")

    def test_a_cached_layout_does_not_infer_but_keeps_what_was_seen(self):
        _touch(self.root / "Mixed" / "a.gba")
        _touch(self.root / "Mixed" / "b.sfc")
        with mock.patch.object(library_layout, "infer_folder_console", wraps=library_layout.infer_folder_console) as infer:
            first = library_layout.layout_for(self.root)
            self.assertEqual(infer.call_count, 0)
            self.assertEqual(first.unassigned[0].candidates, [])
            seen = library_layout.layout_for(self.root, refresh=True)
            self.assertEqual(infer.call_count, 1)
            (self.root / "Other").mkdir()
            again = library_layout.layout_for(self.root)
            self.assertEqual(infer.call_count, 1)
        mixed = next(entry for entry in again.unassigned if entry.name == "Mixed")
        self.assertEqual(mixed.candidates, seen.unassigned[0].candidates)
        self.assertTrue(mixed.candidates)

    def test_a_merge_that_left_files_keeps_the_old_folder(self):
        library = self.library()
        library["folders"] = {"SFC": ["old"]}
        library["detected_folders"] = {"old": "SFC", "new": "SFC"}
        self.config.save_config()
        self.config.follow_console_folder_move("SFC", "old", "new", True, True)
        self.assertEqual(self.library()["folders"], {"SFC": ["new", "old"]})
        self.assertEqual(self.library()["detected_folders"], {"old": "SFC"})


if __name__ == "__main__":
    unittest.main()
