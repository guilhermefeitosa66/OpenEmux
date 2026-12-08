"""Renaming, merging and removing console folders (issue 1147)."""

import errno
import io
import json
import os
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from openemux.core import folder_ops, library_layout
from openemux.core.artwork_sources import SOURCES_FILE
from openemux.core.folder_ops import (
    INVALID_DOTS,
    INVALID_EMPTY,
    INVALID_OTHER_CONSOLE,
    INVALID_RESERVED,
    INVALID_SAME,
    INVALID_SEPARATOR,
    KEEP_ARTWORK,
    KEEP_OTHER,
    FolderOpError,
    apply_folder_move,
    finish_folder_move,
    folder_status,
    pending_journals,
    plan_empty_folders,
    plan_folder_move,
    prune_journals,
    read_journal,
    remove_empty_folder,
    undo_folder_move,
    validate_folder_name,
)
from openemux.core.library_layout import LibraryLayout

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 96


def _touch(path, data=b"x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


class _Base(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        base = Path(self._tmp.name)
        self.root = base / "roms"
        self.root.mkdir()
        self.journals = base / "folder-ops"
        self.addCleanup(library_layout.forget)


class ValidateTests(_Base):
    def test_each_refusal(self):
        (self.root / "SFC").mkdir()
        (self.root / "GBA").mkdir()
        (self.root / "Discs").mkdir()
        layout = LibraryLayout(self.root)
        cases = {
            "": INVALID_EMPTY,
            "  ": INVALID_EMPTY,
            "a/b": INVALID_SEPARATOR,
            "a\\b": INVALID_SEPARATOR,
            ".x": INVALID_DOTS,
            "..": INVALID_DOTS,
            "Covers": INVALID_RESERVED,
            "SFC": INVALID_SAME,
            "genesis": INVALID_OTHER_CONSOLE,
            "gba": INVALID_OTHER_CONSOLE,
            "discs": INVALID_OTHER_CONSOLE,
        }
        for name, error in cases.items():
            with self.subTest(name=name):
                self.assertEqual(validate_folder_name(layout, "SFC", "SFC", name), (error, False))

    def test_rename_merge_and_case(self):
        (self.root / "SFC").mkdir()
        (self.root / "snes").mkdir()
        layout = LibraryLayout(self.root)
        self.assertEqual(validate_folder_name(layout, "SFC", "SFC", "Mine"), (None, False))
        self.assertEqual(validate_folder_name(layout, "SFC", "SFC", "SNES"), (None, True))
        self.assertEqual(validate_folder_name(layout, "SFC", "SFC", "sfc"), (None, False))


class PlanTests(_Base):
    def test_a_plain_rename_counts_what_moves(self):
        src = self.root / "SFC"
        _touch(src / "Game.sfc")
        _touch(src / "Game.srm")
        _touch(src / "Other.zip")
        _touch(src / "covers" / "Game.png")
        _touch(src / "labels" / "Game.png")
        _touch(src / "bios" / "x.bin")
        _touch(src / "notes.txt")
        os.symlink("/nowhere", src / "link")
        plan = plan_folder_move(self.root, "SFC", "SFC", "snes")
        self.assertFalse(plan.merge)
        self.assertTrue(plan.was_primary)
        self.assertEqual(
            plan.counts,
            # notes.txt reads as a battery save, as a backup would take it.
            {"games": 2, "covers": 1, "labels": 1, "bios": 1, "saves": 2, "other": 1},
        )
        self.assertEqual(len(plan.moves), 8)

    def test_disc_tracks_count_as_games_and_a_memory_card_as_a_save(self):
        # Issue 1141: a .gdi's tracks are part of its game; Flycast's per-game
        # card (a .bin no sheet names) is a save.
        src = self.root / "DC"
        _touch(src / "Game.gdi", b"2\n1 0 4 2352 track01.bin 0\n2 756 0 2352 track02.raw 0\n")
        _touch(src / "track01.bin")
        _touch(src / "track02.raw")
        _touch(src / "Game.A1.bin")
        plan = plan_folder_move(self.root, "DC", "DC", "dreamcast")
        self.assertEqual(plan.counts["games"], 3)
        self.assertEqual(plan.counts["saves"], 1)

    def test_a_merge_finds_duplicates_and_conflicts(self):
        _touch(self.root / "SFC" / "Same.sfc", b"same")
        _touch(self.root / "SFC" / "Clash.sfc", b"mine")
        _touch(self.root / "SFC" / "Sized.sfc", b"aa")
        _touch(self.root / "SFC" / "New.sfc", b"new")
        _touch(self.root / "snes" / "Same.sfc", b"same")
        _touch(self.root / "snes" / "Clash.sfc", b"them")
        _touch(self.root / "snes" / "Sized.sfc", b"aaa")
        plan = plan_folder_move(self.root, "SFC", "SFC", "snes")
        self.assertTrue(plan.merge)
        self.assertEqual(plan.duplicates, ["Same.sfc"])
        self.assertEqual(sorted(plan.conflicts), ["Clash.sfc", "Sized.sfc"])
        self.assertEqual(plan.moves, ["New.sfc"])

    def test_links_compare_by_target(self):
        for name in ("a", "b"):
            (self.root / name).mkdir()
        os.symlink("/x", self.root / "a" / "same.sfc")
        os.symlink("/x", self.root / "b" / "same.sfc")
        os.symlink("/x", self.root / "a" / "mixed.sfc")
        _touch(self.root / "b" / "mixed.sfc")
        plan = plan_folder_move(self.root, "SFC", "a", "b")
        self.assertEqual(plan.duplicates, ["same.sfc"])
        self.assertEqual(plan.conflicts, ["mixed.sfc"])

    def test_an_unreadable_file_is_a_conflict(self):
        _touch(self.root / "a" / "x.sfc")
        _touch(self.root / "b" / "x.sfc")
        with mock.patch.object(folder_ops, "_sha256", side_effect=OSError("no")):
            plan = plan_folder_move(self.root, "SFC", "a", "b")
        self.assertEqual(plan.conflicts, ["x.sfc"])

    def test_a_missing_source_is_refused(self):
        with self.assertRaises(FolderOpError):
            plan_folder_move(self.root, "SFC", "nope", "snes")


class MoveTests(_Base):
    def test_a_rename_moves_the_folder_and_can_be_undone(self):
        _touch(self.root / "SFC" / "Game.sfc")
        result = apply_folder_move(plan_folder_move(self.root, "SFC", "SFC", "snes"), self.journals)
        self.assertTrue((self.root / "snes" / "Game.sfc").is_file())
        self.assertFalse((self.root / "SFC").exists())
        self.assertEqual(result.pairs, [(str(self.root / "SFC" / "Game.sfc"), str(self.root / "snes" / "Game.sfc"))])
        self.assertEqual(result.journal["state"], folder_ops.STATE_DONE)
        undone = undo_folder_move(self.journals, read_journal(self.journals, result.journal["id"]))
        self.assertTrue((self.root / "SFC" / "Game.sfc").is_file())
        self.assertFalse((self.root / "snes").exists())
        self.assertEqual(undone.pairs[0][0], str(self.root / "snes" / "Game.sfc"))
        with self.assertRaises(FolderOpError):
            undo_folder_move(self.journals, undone.journal)

    def test_a_case_only_rename_goes_through_a_temporary_name(self):
        _touch(self.root / "SFC" / "Game.sfc")
        renames = []
        real = os.rename

        def _spy(a, b):
            renames.append((Path(a).name, Path(b).name))
            return real(a, b)

        with mock.patch.object(folder_ops.os, "rename", _spy):
            result = apply_folder_move(plan_folder_move(self.root, "SFC", "SFC", "sfc"), self.journals)
            undo_folder_move(self.journals, result.journal)
        self.assertEqual(renames[0], ("SFC", "SFC.openemux-rename"))
        self.assertEqual(renames[1], ("SFC.openemux-rename", "sfc"))
        self.assertTrue((self.root / "SFC" / "Game.sfc").is_file())

    def test_a_merge_never_overwrites(self):
        _touch(self.root / "SFC" / "Same.sfc", b"same")
        _touch(self.root / "SFC" / "Clash.sfc", b"mine")
        _touch(self.root / "SFC" / "sub" / "New.sfc", b"new")
        _touch(self.root / "snes" / "Same.sfc", b"same")
        _touch(self.root / "snes" / "Clash.sfc", b"them")
        result = apply_folder_move(plan_folder_move(self.root, "SFC", "SFC", "snes"), self.journals)
        self.assertEqual((self.root / "snes" / "Clash.sfc").read_bytes(), b"them")
        self.assertEqual((self.root / "SFC" / "Clash.sfc").read_bytes(), b"mine")
        self.assertFalse((self.root / "SFC" / "Same.sfc").exists())
        self.assertFalse((self.root / "SFC" / "sub").exists())
        self.assertTrue((self.root / "snes" / "sub" / "New.sfc").is_file())
        self.assertEqual(result.left, ["Clash.sfc"])
        undo_folder_move(self.journals, result.journal)
        self.assertEqual((self.root / "SFC" / "Same.sfc").read_bytes(), b"same")
        self.assertTrue((self.root / "snes" / "Same.sfc").is_file())
        self.assertTrue((self.root / "SFC" / "sub" / "New.sfc").is_file())
        self.assertFalse((self.root / "snes" / "sub").exists())

    def test_a_merge_does_not_repath_the_duplicates(self):
        # The target's copy keeps its own history (review of PR 1161).
        _touch(self.root / "SFC" / "Same.sfc", b"same")
        _touch(self.root / "SFC" / "Moved.sfc", b"moved")
        _touch(self.root / "snes" / "Same.sfc", b"same")
        result = apply_folder_move(plan_folder_move(self.root, "SFC", "SFC", "snes"), self.journals)
        self.assertEqual([Path(old).name for old, _new in result.pairs], ["Moved.sfc"])

    def test_a_rename_onto_a_folder_that_appeared_meanwhile_is_refused(self):
        _touch(self.root / "a" / "x.sfc")
        plan = plan_folder_move(self.root, "SFC", "a", "b")
        (self.root / "b").mkdir()
        with self.assertRaises(FolderOpError):
            apply_folder_move(plan, self.journals)
        self.assertEqual(folder_ops.list_journals(self.journals), [])
        journal = {"src": str(self.root / "a"), "dst": str(self.root / "b"), "merge": False,
                   "case_only": False, "moves": [], "duplicates": []}
        with self.assertRaises(FolderOpError):
            folder_ops._run(journal)
        self.assertTrue((self.root / "a" / "x.sfc").is_file())

    def test_case_only_undo_renames_back_even_when_both_names_resolve(self):
        # On a case-insensitive disk "snes" and "SNES" are one entry.
        _touch(self.root / "SFC" / "Game.sfc")
        result = apply_folder_move(plan_folder_move(self.root, "SFC", "SFC", "sfc"), self.journals)
        real = os.path.lexists
        with mock.patch.object(folder_ops.os.path, "lexists", lambda p: True if Path(p).name == "SFC" else real(p)):
            undo_folder_move(self.journals, result.journal)
        self.assertEqual(sorted(os.listdir(self.root)), ["SFC"])

    def test_two_folders_differing_in_case_merge(self):
        _touch(self.root / "snes" / "a.sfc")
        _touch(self.root / "SNES" / "b.sfc")
        if sorted(os.listdir(self.root)) != ["SNES", "snes"]:
            self.skipTest("case-insensitive disk")
        layout = LibraryLayout(self.root, folders={"SFC": ["snes", "SNES"]})
        self.assertEqual(validate_folder_name(layout, "SFC", "snes", "SNES"), (None, True))
        plan = plan_folder_move(self.root, "SFC", "snes", "SNES")
        self.assertTrue(plan.merge)
        self.assertFalse(plan.case_only)
        apply_folder_move(plan, self.journals)
        self.assertEqual(sorted(os.listdir(self.root / "SNES")), ["a.sfc", "b.sfc"])
        self.assertEqual(folder_ops._listing(self.root / "missing"), set())

    def test_a_file_that_appeared_at_the_target_is_left(self):
        _touch(self.root / "a" / "x.sfc", b"1")
        (self.root / "b").mkdir()
        plan = plan_folder_move(self.root, "SFC", "a", "b")
        _touch(self.root / "b" / "x.sfc", b"2")
        apply_folder_move(plan, self.journals)
        self.assertEqual((self.root / "a" / "x.sfc").read_bytes(), b"1")
        self.assertEqual((self.root / "b" / "x.sfc").read_bytes(), b"2")

    def test_across_filesystems_files_are_copied(self):
        _touch(self.root / "a" / "x.sfc", b"rom")
        os.symlink("/target", self.root / "a" / "link.sfc")
        (self.root / "b").mkdir()
        real = os.rename

        def _exdev(a, b):
            if Path(a).parent.name == "a":
                raise OSError(errno.EXDEV, "cross-device")
            return real(a, b)

        with mock.patch.object(folder_ops.os, "rename", _exdev):
            apply_folder_move(plan_folder_move(self.root, "SFC", "a", "b"), self.journals)
        self.assertEqual((self.root / "b" / "x.sfc").read_bytes(), b"rom")
        self.assertEqual(os.readlink(self.root / "b" / "link.sfc"), "/target")
        self.assertFalse((self.root / "a").exists())

    def test_a_short_copy_is_an_error(self):
        _touch(self.root / "a" / "x.sfc", b"rom")
        (self.root / "b").mkdir()

        def _short(src, dst, **kwargs):
            Path(dst).write_bytes(b"r")

        with mock.patch.object(folder_ops.os, "rename", side_effect=OSError(errno.EXDEV, "x")), \
             mock.patch.object(folder_ops.shutil, "copy2", _short):
            with self.assertRaises(OSError):
                apply_folder_move(plan_folder_move(self.root, "SFC", "a", "b"), self.journals)
        self.assertTrue((self.root / "a" / "x.sfc").is_file())
        self.assertFalse((self.root / "b" / "x.sfc").exists())

    def test_other_errors_are_raised(self):
        _touch(self.root / "a" / "x.sfc")
        (self.root / "b").mkdir()
        with mock.patch.object(folder_ops.os, "rename", side_effect=OSError(errno.EACCES, "no")):
            with self.assertRaises(OSError):
                apply_folder_move(plan_folder_move(self.root, "SFC", "a", "b"), self.journals)


class TheEdgeTests(_Base):
    def test_a_linked_directory_moves_as_a_link(self):
        target = self.root.parent / "elsewhere"
        target.mkdir()
        (self.root / "a").mkdir()
        (self.root / "b").mkdir()
        (self.root / "a" / "discs").symlink_to(target, target_is_directory=True)
        plan = plan_folder_move(self.root, "SFC", "a", "b")
        self.assertEqual(plan.moves, ["discs"])
        apply_folder_move(plan, self.journals)
        self.assertTrue((self.root / "b" / "discs").is_symlink())

    def test_pruning_leaves_what_is_not_a_plain_empty_folder(self):
        folder_ops._prune_empty_dirs(self.root / "missing")
        _touch(self.root / "keep" / "sub" / "x")
        folder_ops._prune_parents(self.root / "keep" / "sub" / "gone", self.root)
        self.assertTrue((self.root / "keep" / "sub" / "x").is_file())


class JournalTests(_Base):
    def _crash_after_journal(self, plan):
        with mock.patch.object(folder_ops, "_run", side_effect=RuntimeError("crash")):
            with self.assertRaises(RuntimeError):
                apply_folder_move(plan, self.journals)
        (journal,) = pending_journals(self.journals)
        return journal

    def test_a_crashed_rename_is_finished_forward(self):
        _touch(self.root / "SFC" / "Game.sfc")
        journal = self._crash_after_journal(plan_folder_move(self.root, "SFC", "SFC", "snes"))
        result = finish_folder_move(self.journals, journal)
        self.assertTrue((self.root / "snes" / "Game.sfc").is_file())
        self.assertEqual(pending_journals(self.journals), [])
        self.assertEqual(len(result.pairs), 1)
        # Finishing twice does nothing more.
        finish_folder_move(self.journals, journal)
        self.assertTrue((self.root / "snes" / "Game.sfc").is_file())

    def test_a_crash_between_the_two_hops_of_a_case_rename(self):
        _touch(self.root / "SFC" / "Game.sfc")
        journal = self._crash_after_journal(plan_folder_move(self.root, "SFC", "SFC", "sfc"))
        os.rename(self.root / "SFC", self.root / "SFC.openemux-rename")
        finish_folder_move(self.journals, journal)
        self.assertEqual([p.name for p in self.root.iterdir()], ["sfc"])

    def test_a_crashed_merge_is_finished_forward(self):
        _touch(self.root / "a" / "x.sfc", b"1")
        _touch(self.root / "a" / "y.sfc", b"2")
        _touch(self.root / "a" / "d.sfc", b"d")
        _touch(self.root / "b" / "d.sfc", b"d")
        journal = self._crash_after_journal(plan_folder_move(self.root, "SFC", "a", "b"))
        os.rename(self.root / "a" / "x.sfc", self.root / "b" / "x.sfc")  # half done
        finish_folder_move(self.journals, journal)
        self.assertEqual(sorted(p.name for p in (self.root / "b").iterdir()), ["d.sfc", "x.sfc", "y.sfc"])
        self.assertFalse((self.root / "a").exists())

    def test_undo_of_a_rename_whose_source_came_back(self):
        _touch(self.root / "a" / "x.sfc")
        result = apply_folder_move(plan_folder_move(self.root, "SFC", "a", "b"), self.journals)
        (self.root / "a").mkdir()
        undo_folder_move(self.journals, result.journal)
        self.assertTrue((self.root / "a" / "x.sfc").is_file())
        self.assertFalse((self.root / "b").exists())

    def test_unreadable_and_old_journals(self):
        self.journals.mkdir()
        (self.journals / "bad.json").write_text("{", encoding="utf-8")
        (self.journals / "other.json").write_text(json.dumps({"id": "else"}), encoding="utf-8")
        self.assertIsNone(read_journal(self.journals, "bad"))
        self.assertEqual(folder_ops.list_journals(self.journals), [])
        now = time.time()
        for op_id, state, age in (("old", "done", 40), ("new", "done", 1), ("run", "running", 40)):
            data = {"id": op_id, "state": state, "created": now - age * 24 * 3600}
            (self.journals / f"{op_id}.json").write_text(json.dumps(data), encoding="utf-8")
        with mock.patch.object(Path, "unlink", side_effect=OSError("busy")):
            self.assertEqual(prune_journals(self.journals, now=now), 0)
        self.assertEqual(prune_journals(self.journals, now=now), 1)
        self.assertEqual(sorted(j["id"] for j in folder_ops.list_journals(self.journals)), ["new", "run"])
        self.assertEqual(prune_journals(self.root / "missing"), 0)

    def test_a_damaged_date_does_not_stop_the_pruning(self):
        self.journals.mkdir()
        for op_id, created in (("empty", ""), ("null", None)):
            data = {"id": op_id, "state": "done", "created": created}
            (self.journals / f"{op_id}.json").write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(prune_journals(self.journals), 2)


class _Config:
    def __init__(self, base):
        self.config_dir = base
        self.moves = []

    def store_path(self, name):
        return self.config_dir / "folder-ops"

    def follow_console_folder_move(self, *args, **kwargs):
        self.moves.append((args, kwargs))


class FollowTests(_Base):
    def test_done_and_undo_tell_the_config(self):
        config = _Config(self.root.parent)
        journal = {"console": "SFC", "src": str(self.root / "a"), "dst": str(self.root / "b"),
                   "merge": True, "conflicts": ["x"], "was_primary": True}
        (self.root / "a").mkdir()
        folder_ops.follow_done(config, journal)
        folder_ops.follow_undo(config, journal)
        self.assertEqual(config.moves, [
            (("SFC", "a", "b", True), {"old_remains": True}),
            (("SFC", "b", "a", True), {"old_remains": True}),
        ])


class CommandLineTests(_Base):
    def test_undo_from_the_command_line(self):
        _touch(self.root / "SFC" / "Game.sfc")
        config = _Config(self.root.parent)
        playlists = config.config_dir / "playlists"
        _touch(playlists / "FAVORITES.list", f"{self.root / 'snes' / 'Game.sfc'}\n".encode())
        result = apply_folder_move(plan_folder_move(self.root, "SFC", "SFC", "snes"), config.store_path("x"))
        out = io.StringIO()
        status = folder_ops.undo_from_command_line(result.journal["id"], config_manager=config, out=out)
        self.assertEqual(status, 0, out.getvalue())
        self.assertTrue((self.root / "SFC" / "Game.sfc").is_file())
        self.assertIn(str(self.root / "SFC" / "Game.sfc"), (playlists / "FAVORITES.list").read_text())
        self.assertEqual(len(config.moves), 1)
        # Again: nothing done to undo.
        self.assertEqual(folder_ops.undo_from_command_line(result.journal["id"], config, out), 1)
        self.assertEqual(folder_ops.undo_from_command_line("nope", config, out), 1)

    def test_the_default_config_and_output(self):
        with mock.patch("openemux.core.config.ConfigManager") as manager, \
             mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            manager.return_value.store_path.return_value = self.journals
            self.assertEqual(folder_ops.undo_from_command_line("nope"), 1)
        self.assertIn("No folder operation", out.getvalue())


class EmptyFolderTests(_Base):
    def layout(self):
        return LibraryLayout(self.root)

    def test_what_is_removed_and_what_is_kept(self):
        (self.root / "SFC" / "covers").mkdir(parents=True)
        _touch(self.root / "SFC" / "labels" / SOURCES_FILE, b"{}")
        _touch(self.root / "GBA" / "Game.gba")
        _touch(self.root / "PS" / "bios" / "scph.bin")
        _touch(self.root / "MD" / "covers" / "Old.png", PNG)
        _touch(self.root / "N64" / "notes.txt")
        (self.root / "NDS" / "extra").mkdir(parents=True)
        _touch(self.root / "GB" / "covers" / "junk.txt")
        _touch(self.root / "GBC" / "covers" / "deep" / "a.png", PNG)
        os.symlink(self.root / "SFC", self.root / "FC")
        report = plan_empty_folders(self.layout())
        self.assertEqual([entry.name for entry in report.remove], ["SFC"])
        kept = {entry.name: (reason, images) for entry, reason, images in report.keep}
        self.assertEqual(kept, {
            "FC": (KEEP_OTHER, 0),
            "GB": (KEEP_OTHER, 0),
            "GBC": (KEEP_OTHER, 0),
            "MD": (KEEP_ARTWORK, 1),
            "N64": (KEEP_OTHER, 0),
            "NDS": (KEEP_OTHER, 0),
        })

    def test_removal_uses_the_trash_when_it_can(self):
        (self.root / "SFC" / "covers").mkdir(parents=True)
        (entry,) = plan_empty_folders(self.layout()).remove
        trashed = []
        self.assertTrue(remove_empty_folder(entry, trash=lambda path: trashed.append(path) or True))
        self.assertEqual(trashed, [self.root / "SFC"])

    def test_without_a_trash_only_empty_directories_go(self):
        _touch(self.root / "SFC" / "labels" / SOURCES_FILE, b"{}")
        (self.root / "SFC" / "covers").mkdir()
        (entry,) = plan_empty_folders(self.layout()).remove
        self.assertTrue(remove_empty_folder(entry, trash=lambda path: False))
        self.assertFalse((self.root / "SFC").exists())

    def test_a_folder_that_got_a_file_meanwhile_stays(self):
        (self.root / "SFC").mkdir()
        (entry,) = plan_empty_folders(self.layout()).remove
        _touch(self.root / "SFC" / "Game.sfc")
        self.assertFalse(remove_empty_folder(entry))
        self.assertTrue((self.root / "SFC" / "Game.sfc").is_file())

    def test_a_folder_with_a_game_is_not_listed(self):
        _touch(self.root / "SFC" / "Game.zip")
        self.assertIsNone(folder_status(self.root / "SFC", "SFC"))


if __name__ == "__main__":
    unittest.main()
