"""Writing the whole library into one file (issue 1461)."""

import errno
import json
import re
import stat
import unittest
import zipfile
from datetime import datetime
from pathlib import Path
from unittest import mock

from openemux.core import library_backup as lb, library_layout
from openemux.core.bios_importer import console_bios_names
from openemux.core.bios_manager import get_console_bios_dir
from openemux.core.library_match import WaitingGames
from openemux.core.systems import SYSTEM_IDS
from tests.library_backup_case import BIG, LibraryCase, stop_after
from tests.platform_marks import raw_byte_names

NOW = datetime(2026, 12, 22, 12, 0)


def read_document(path):
    with zipfile.ZipFile(path) as archive:
        return json.loads(archive.read(lb.DOCUMENT))


class ContentsTests(LibraryCase):
    def test_the_archive_mirrors_the_rom_folder(self):
        old = self.filled()
        path = old.back_up(now=NOW)
        self.assertEqual(path.name, "openemux-library-2026-12-22.zip")
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            self.assertEqual(names[-1], lb.DOCUMENT)
            for name, data in old.files().items():
                self.assertEqual(archive.read(f"roms/{name}"), data)
            self.assertEqual(len(names), len(old.files()) + 1)
            for info in archive.infolist():
                self.assertEqual(info.compress_type, zipfile.ZIP_STORED)
                self.assertTrue(stat.S_IFMT(info.external_attr >> 16) in (0, stat.S_IFREG))

    def test_the_document_names_games_by_console_and_number(self):
        old = self.filled()
        document = read_document(old.back_up())
        self.assertEqual((document["format"], document["version"]), (lb.FORMAT, lb.FORMAT_VERSION))
        games = {game["path"]: (f"g{n}", game) for n, game in enumerate(document["games"])}
        number, game = games["Alpha.sfc"]
        self.assertEqual((game["folder"], game["console"], game["size"]), ("SFC", "SFC", 50))
        self.assertTrue(game["quick"])
        self.assertEqual(document["stores"]["play_history"][number]["play_count"], 3)
        self.assertEqual(document["stores"]["playlists"]["favorites"], [number])
        self.assertEqual(document["stores"]["rom_patch_bases"][games["Alpha.ips"][0]]["base"], number)
        self.assertEqual(games["Disc.cue"][1]["parts"], ["Disc (Track 1).bin", "Disc (Track 2).bin"])
        kinds = {entry["path"]: entry["kind"] for entry in document["files"]}
        self.assertEqual(kinds["covers/Alpha.png"], "cover")
        self.assertEqual(kinds["labels/Alpha.png"], "label")
        self.assertEqual(kinds["bios/scph5501.bin"], "bios")
        self.assertEqual(kinds["Disc (Track 2).bin"], "game")

    def test_no_account_no_save_and_no_full_path_gets_in(self):
        old = self.filled()
        secrets = ["hunter2-screenscraper", "hunter2-cheevos", "hunter2-steamgrid", "hunter2-share", "hunter2-agent"]
        old.config.config["covers"]["sync"]["screenscraper_password"] = secrets[0]
        old.config.save_config()
        for name, secret in zip(("achievements", "steamgriddb"), secrets[1:3]):
            old.config.store_path(name).write_text(f"token: {secret}\n", encoding="utf-8")
        for name, secret in zip(("share", "agents"), secrets[3:]):
            old.config.store_path(name).mkdir(exist_ok=True)
            (old.config.store_path(name) / "key.pem").write_text(secret, encoding="utf-8")
        old.add("SFC/Alpha.srm", b"battery save")
        old.add("SFC/Alpha.state", b"save state")
        old.add("PS/bios/memcard.mcr", b"memory card")
        states = old.config.get_states_dir() / "SFC"
        self.assertTrue(states.is_relative_to(old.config_dir) or not states.exists())
        data = old.back_up().read_bytes()
        for secret in [*secrets, "battery save", "save state", "memory card"]:
            self.assertNotIn(secret.encode(), data)
        self.assertNotIn(str(self.tmp).encode(), data)
        self.assertNotIn(str(Path.home()).encode(), data)

    def test_what_belongs_to_a_console_folder(self):
        old = self.computer("old")
        inside = {
            "PS/Game.cue": b'FILE "Game.wav" WAVE\nFILE "../Out.bin" BINARY\n', "PS/Game.wav": b"audio", "PS/Game.sbi": b"s",
            "PS/Set.m3u": b"disc/One.cue\n", "PS/disc/One.cue": b'FILE "One.bin" BINARY\n', "PS/disc/One.bin": b"1",
            "DC/Game.gdi": b"1\n1 0 4 2352 track01.bin 0\n", "DC/track01.bin": b"t", "SFC/zipped.zip": b"z",
            "DC/orphan.bin": b"o" * (1024 * 1024 + 1), "SFC/sub/Deep.sfc": b"d", "ARCADE/set.7z": b"7",
            "DC/bios/dc/dc_boot.bin": b"boot", "SFC/covers/Deep.WEBP": b"w",
        }
        outside = [
            "DC/T-8101N.A1.bin", "SFC/readme.txt", "SFC/.hidden.sfc", "SFC/.trash/Old.sfc", "SFC/covers/notes.txt",
            "SFC/covers/more/Deep.png", "SFC/covers/.openemux-sources.json", "DC/bios/dc/vmu_save_A1.bin", "Loose.sfc",
            "Unknown folder/file.xyz",
        ]
        for path, data in inside.items():
            old.add(path, data)
        for path in outside:
            old.add(path)
        plan = lb.plan_backup(old.roms)
        self.assertEqual({f"{file.folder}/{file.path}" for file in plan.files}, set(inside))
        self.assertEqual(plan.total_bytes, sum(map(len, inside.values())))
        self.assertEqual((plan.count("cover"), plan.count("bios"), plan.count("label")), (1, 1, 0))
        parts = {game["path"]: game.get("parts") for game in read_document(old.back_up())["games"]}
        self.assertEqual(parts["Game.cue"], ["Game.wav"])
        self.assertEqual(parts["Game.gdi"], ["track01.bin"])

    def test_an_m3u_names_its_discs_and_their_tracks(self):
        old = self.computer("old")
        old.add("DC/Set.m3u", b"disc/One.cue\ndisc/One.cue\ndisc/Two.chd\n")
        old.add("DC/disc/One.cue", b'FILE "One.bin" BINARY\n')
        old.add("DC/disc/One.bin", b"1")
        old.add("DC/disc/Two.chd", b"2")
        parts = {game["path"]: game.get("parts") for game in read_document(old.back_up())["games"]}
        self.assertEqual(parts["Set.m3u"], ["disc/One.cue", "disc/One.bin", "disc/Two.chd"])

    def test_links_are_followed_and_a_folder_goes_in_once(self):
        old = self.computer("old")
        elsewhere = self.tmp / "disk2"
        (elsewhere / "games").mkdir(parents=True)
        (elsewhere / "games" / "Linked.sfc").write_bytes(b"linked")
        (old.roms / "SFC").symlink_to(elsewhere / "games")
        (old.roms / "SNES").symlink_to(elsewhere / "games")
        (elsewhere / "games" / "Gone.sfc").symlink_to(elsewhere / "nothing")
        library_layout.forget(old.roms)
        path = old.back_up()
        with zipfile.ZipFile(path) as archive:
            self.assertEqual(archive.namelist(), ["roms/SFC/Linked.sfc", lb.DOCUMENT])
            self.assertEqual(archive.read("roms/SFC/Linked.sfc"), b"linked")

    def test_a_loop_of_links_ends(self):
        old = self.computer("old")
        old.add("SFC/Game.sfc", b"game")
        old.add("ARCADE/set.zip", b"zip")
        (old.roms / "SFC" / "all").symlink_to(old.roms)
        (old.roms / "SFC" / "self").symlink_to(old.roms / "SFC")
        library_layout.forget(old.roms)
        files = [(file.folder, file.path) for file in lb.plan_backup(old.roms).files]
        self.assertEqual(sorted(files), [("ARCADE", "set.zip"), ("SFC", "Game.sfc")])

    def test_a_folder_two_consoles_lead_to_goes_in_once(self):
        """Under its own place when it has one here, and both consoles get their games."""
        old = self.computer("old")
        old.add("ARCADE/hacks/shared.zip", b"zip")
        (old.roms / "SFC").mkdir()
        (old.roms / "SFC" / "link").symlink_to(old.roms / "ARCADE" / "hacks")
        elsewhere = self.tmp / "handhelds"
        elsewhere.mkdir()
        (elsewhere / "One.gb").write_bytes(b"gb")
        (elsewhere / "Two.gbc").write_bytes(b"gbc")
        (elsewhere / "Both.zip").write_bytes(b"both")
        for console in ("GB", "GBC"):
            (old.roms / console).mkdir()
            (old.roms / console / "all").symlink_to(elsewhere)
        library_layout.forget(old.roms)
        files = [(file.folder, file.path) for file in lb.plan_backup(old.roms).files]
        self.assertEqual(sorted(files), [
            ("ARCADE", "hacks/shared.zip"), ("GB", "all/Both.zip"), ("GB", "all/One.gb"), ("GBC", "all/Two.gbc"),
        ])

    def test_every_bios_the_app_looks_for_is_in(self):
        """In the folder the BIOS page reads, for every console and file it names."""
        old = self.computer("old")
        expected = set()
        for console in SYSTEM_IDS:
            folder = get_console_bios_dir(old.config, console)
            for name in console_bios_names(console):
                old.add((folder / name).relative_to(old.roms), b"bios")
                expected.add(folder / name)
        self.assertGreater(len(expected), 50)
        # FinalBurn Neo also finds a set beside the games.
        beside = Path(old.add("ARCADE/neogeo.zip", b"bios set"))
        found = {file.source: file.kind for file in lb.plan_backup(old.roms).files}
        self.assertEqual({path for path, kind in found.items() if kind == lb.KIND_BIOS}, expected)
        self.assertIn(beside, found)

    def test_a_bios_of_any_name_is_in_when_its_core_boots_any(self):
        """pcsx2 boots whatever BIOS its folder holds (issue 1415)."""
        dump = b"\0" * 160 + b"RESET" + b"\0" * 100
        old = self.computer("old")
        old.add("PS2/bios/pcsx2/bios/My own dump.bin", dump)
        old.add("PS2/bios/pcsx2/bios/readme.txt", b"no bios")
        old.add("PS2/bios/pcsx2/cache/shaders.bin", dump)
        archive = old.back_up()
        new = self.computer("new")
        new.restore(archive)
        self.assertEqual(new.files(), {"PS2/bios/pcsx2/bios/My own dump.bin": dump})

    def test_two_folders_of_one_console(self):
        old = self.computer("old")
        old.add("SFC/Game.sfc", b"one")
        old.add("SNES/Game.sfc", b"two")
        document = read_document(old.back_up())
        self.assertEqual(document["folders"], {
            "SFC": {"console": "SFC", "primary": True}, "SNES": {"console": "SFC", "primary": False},
        })

    @raw_byte_names("a ROM whose name is not valid UTF-8")
    def test_a_name_that_is_not_text_keeps_its_bytes_in_the_document(self):
        old = self.computer("old")
        old.add("SFC/Caf\udce9.sfc", b"odd")
        old.add("SFC/Caf%E9.sfc", b"plain")
        old.add("SFC/back\\slash.sfc", b"slash")
        path = old.back_up()
        files = {entry["path"]: entry["member"] for entry in read_document(path)["files"]}
        self.assertEqual(len(set(files.values())), 3)
        with zipfile.ZipFile(path) as archive:
            self.assertEqual(archive.read(files["Caf\udce9.sfc"]), b"odd")
            self.assertEqual(archive.read(files["Caf%E9.sfc"]), b"plain")
            self.assertEqual(files["back\\slash.sfc"], "roms/SFC/back%5Cslash.sfc")

    def test_a_name_no_disk_could_hold_is_left_out(self):
        self.assertIsNone(lb.file_kind("SFC", "bad\ud800.sfc"))
        old = self.computer("old")
        document = lb.build_document(
            lb.BackupPlan(old.roms), [], {"cheats": {"/roms/SFC/bad\ud800.sfc": []}}, old.config, {},
            library_layout.layout_for(old.roms),
        )
        self.assertEqual((document["games"], document["stores"]), ([], {"cheats": {}}))


class GamesWithoutAFileTests(LibraryCase):
    def test_data_of_a_game_that_is_not_there_is_kept_without_its_file(self):
        old = self.computer("old")
        here = old.add("SFC/Here.sfc")
        missing = str(old.roms / "SFC" / "sub" / "Missing.sfc")
        renamed_folder = str(old.roms / "Super Nintendo" / "Gone.sfc")
        old_root = "/mnt/old disk/SNES/hacks/Before.sfc"
        nowhere = ["/mnt/somewhere/Odd.sfc", str(old.roms / "Mystery" / "Odd.sfc")]
        old.set_stores(play_history={
            path: {"play_count": 1, "last_played": 0.0, "play_seconds": 0.0}
            for path in [here, missing, renamed_folder, old_root, *nowhere]
        })
        document = read_document(old.back_up())
        places = [(game["folder"], game["path"], game["console"], "size" in game) for game in document["games"]]
        self.assertCountEqual(places, [
            ("SFC", "Here.sfc", "SFC", True), ("SNES", "hacks/Before.sfc", "SFC", False),
            ("SFC", "sub/Missing.sfc", "SFC", False), ("Super Nintendo", "Gone.sfc", "SFC", False),
        ])
        self.assertEqual(len(document["stores"]["play_history"]), 4)

    def test_a_game_still_waited_for_keeps_its_fingerprint(self):
        old = self.computer("old")
        waiting = str(old.roms / "SFC" / "Waiting.sfc")
        old.config.waiting_games.replace({
            waiting: {"console": "SFC", "size": 7, "quick": "abc"}, "/x": {"console": "SFC", "size": 0, "quick": ""},
        })
        self.assertIsInstance(old.config.waiting_games, WaitingGames)
        old.set_stores(cheat_picks={waiting: "Name"})
        game, = read_document(old.back_up())["games"]
        self.assertEqual((game["size"], game["quick"]), (7, "abc"))


class WritingTests(LibraryCase):
    def setUp(self):
        super().setUp()
        self.old = self.filled()
        self.dest = self.tmp / "usb"
        self.dest.mkdir()

    def assert_nothing_left(self):
        self.assertEqual(list(self.dest.iterdir()), [])
        self.assertFalse(lb.Leftovers(self.old.config).note.exists())

    def test_an_earlier_backup_is_never_overwritten(self):
        first = self.old.back_up(self.dest, now=NOW)
        second = self.old.back_up(self.dest, now=NOW)
        self.assertEqual([first.name, second.name], ["openemux-library-2026-12-22.zip", "openemux-library-2026-12-22-2.zip"])
        self.assertEqual(len(list(self.dest.iterdir())), 2)

    def test_the_progress_is_in_bytes(self):
        seen = []
        self.old.back_up(self.dest, progress=lambda done, total: seen.append((done, total)))
        total = sum(map(len, self.old.files().values()))
        self.assertEqual(seen[-1], (total, total))
        self.assertEqual(seen, sorted(seen))

    def test_too_little_space_is_said_before_anything_is_written(self):
        usage = mock.Mock(free=1000)
        with mock.patch("shutil.disk_usage", return_value=usage), self.assertRaises(lb.BackupError) as caught:
            self.old.back_up(self.dest)
        self.assertEqual((caught.exception.reason, caught.exception.free), (lb.REASON_NO_SPACE, 1000))
        self.assertGreater(caught.exception.needed, lb.SPACE_MARGIN)
        self.assert_nothing_left()

    def test_stopping_leaves_no_archive(self):
        self.old.add("SFC/Big.sfc", b"x" * BIG)
        index = self.old.scan()
        plan = lb.plan_backup(self.old.roms)
        # Twice per file, once per game of the document.
        for answers in range(2 * len(plan.files) + 1):
            with self.subTest(answers), self.assertRaises(lb.JobCancelled):
                lb.write_backup(plan, self.dest, self.old.config, index, cancelled=stop_after(answers))
            self.assert_nothing_left()
        with self.assertRaises(lb.JobCancelled):
            lb.plan_backup(self.old.roms, cancelled=lambda: True)

    def test_a_disk_that_fails_leaves_no_archive(self):
        for code, reason in ((errno.ENOSPC, lb.REASON_FAILED), (errno.EFBIG, lb.REASON_FILE_TOO_LARGE)):
            with (
                self.subTest(reason),
                mock.patch.object(lb, "_sync", side_effect=OSError(code, "no")),
                self.assertRaises(lb.BackupError) as caught,
            ):
                self.old.back_up(self.dest)
            self.assertEqual(caught.exception.reason, reason)
            self.assert_nothing_left()

    def test_a_drive_pulled_out_before_the_start_is_told(self):
        with (
            mock.patch("shutil.disk_usage", side_effect=OSError(errno.ENODEV, "no such device")),
            self.assertRaises(lb.BackupError) as caught,
        ):
            self.old.back_up(self.dest)
        self.assertEqual((caught.exception.reason, str(caught.exception)), (lb.REASON_FAILED, "no such device"))
        self.assert_nothing_left()

    def test_a_damaged_store_stops_the_backup(self):
        self.old.config.store_path("cheats").write_text("{", encoding="utf-8")
        with self.assertRaises(lb.BackupError) as caught:
            self.old.back_up(self.dest)
        self.assertEqual(caught.exception.reason, lb.REASON_FAILED)
        self.assert_nothing_left()

    def test_the_library_is_no_place_for_its_backup(self):
        linked = self.tmp / "disk2" / "deep"
        linked.mkdir(parents=True)
        (self.old.roms / "SFC" / "more").symlink_to(linked.parent)
        way_in = self.tmp / "way in"
        way_in.symlink_to(self.old.roms / "SFC")
        (self.old.roms / "New folder").mkdir()
        before = self.old.files()
        for folder in (self.old.roms, self.old.roms / "SFC", self.old.roms / "New folder", way_in, linked):
            with self.subTest(folder), self.assertRaises(lb.BackupError) as caught:
                self.old.back_up(folder)
            self.assertEqual(caught.exception.reason, lb.REASON_IN_LIBRARY)
        self.assertEqual(self.old.files(), before)
        self.assertEqual(list(linked.iterdir()), [])
        self.assertFalse(lb._same_folder("/gone", "/gone too"))

    def test_a_backup_put_into_the_library_by_hand_is_no_game(self):
        backup = self.old.back_up(self.dest, now=NOW)
        games = set(self.old.scan())
        files = len(lb.plan_backup(self.old.roms).files)
        for path in ("SFC", "ARCADE", "New folder"):
            self.old.add(f"{path}/{backup.name}", backup.read_bytes())
            self.old.add(f"{path}/.{backup.name}.part", b"unfinished")
        self.assertEqual(set(self.old.scan()), games)
        self.assertEqual(len(lb.plan_backup(self.old.roms).files), files)
        self.assertIsNone(library_layout.layout_for(self.old.roms).console_of_name("New folder"))

    def test_a_disk_that_cannot_hold_the_file_is_seen_before_writing(self):
        """FAT32 stops at 4 GB: Linux refuses a position beyond that."""
        with (
            mock.patch.object(lb.os, "lseek", side_effect=OSError(errno.EINVAL, "no")) as seek,
            mock.patch.object(lb, "_write_files") as write,
            self.assertRaises(lb.BackupError) as caught,
        ):
            self.old.back_up(self.dest)
        self.assertEqual(caught.exception.reason, lb.REASON_FILE_TOO_LARGE)
        self.assertEqual(seek.call_args.args[1], sum(map(len, self.old.files().values())))
        write.assert_not_called()
        self.assert_nothing_left()

    def test_a_write_that_ends_at_four_gigabytes_is_told_as_such(self):
        """Windows says "disk full" there. The limit is a small one here."""
        self.assertEqual(lb.FAT32_LIMIT, 4 * 1024**3 - 1)
        for limit in (mock.patch.object(lb, "FAT32_LIMIT", 1000), mock.patch.object(lb, "CHUNK", 10)):
            limit.start()
            self.addCleanup(limit.stop)
        for size, free, reason in (
            (990, 10**12, lb.REASON_FILE_TOO_LARGE),
            (990, 0, lb.REASON_FAILED),
            (500, 10**12, lb.REASON_FAILED),
        ):
            part = self.tmp / "part"
            part.write_bytes(b"x" * size)
            with self.subTest(size=size, free=free), mock.patch("shutil.disk_usage", return_value=mock.Mock(free=free)):
                self.assertEqual(lb.error_from(OSError(errno.ENOSPC, "full"), part).reason, reason)
        self.assertEqual(lb.error_from(OSError(errno.EIO, "gone"), self.tmp / "gone").reason, lb.REASON_FAILED)

    def test_a_file_that_cannot_be_read_is_left_out_and_counted(self):
        index = self.old.scan()
        plan = lb.plan_backup(self.old.roms)
        gone = self.old.roms / "PS" / "Disc (Track 2).bin"
        gone.unlink()
        summary = lb.write_backup(plan, self.dest, self.old.config, index)
        self.assertEqual(summary["unreadable"], [str(gone)])
        self.assertNotIn("Disc (Track 2).bin", [entry["path"] for entry in read_document(summary["path"])["files"]])

    def test_a_file_that_fails_halfway_is_not_named(self):
        index = self.old.scan()
        plan = lb.plan_backup(self.old.roms)
        real_open = open

        def failing_open(path, *args, **kwargs):
            handle = real_open(path, *args, **kwargs)
            if str(path).endswith("Alpha.sfc") and args == ("rb",):
                wrapped = mock.MagicMock(wraps=handle)
                wrapped.__enter__.return_value = wrapped
                wrapped.__exit__.side_effect = lambda *_a: handle.close()
                wrapped.read.side_effect = [b"half", OSError(errno.EIO, "bad sector")]
                return wrapped
            return handle

        with mock.patch.object(lb, "open", failing_open, create=True):
            summary = lb.write_backup(plan, self.dest, self.old.config, index)
        self.assertEqual(summary["unreadable"], [self.game])
        document = read_document(summary["path"])
        self.assertNotIn("Alpha.sfc", [entry["path"] for entry in document["files"]])
        self.assertIn("Alpha.sfc", [game["path"] for game in document["games"]])


class LargeFilesTests(LibraryCase):
    def test_every_member_can_be_larger_than_four_gigabytes(self):
        """The zip64 header is asked for up front, whatever the size."""
        old = self.filled()
        with mock.patch("zipfile.ZIP64_LIMIT", 10):
            path = old.back_up()
        with zipfile.ZipFile(path) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(archive.getinfo("roms/SFC/Alpha.sfc").extract_version, zipfile.ZIP64_VERSION)

    def test_zip_dates_stay_in_range(self):
        self.assertEqual(lb._zip_date(0)[0], 1980)
        self.assertEqual(lb._zip_date(10**19)[0], 2107)
        self.assertEqual(lb._zip_date(10**40), (1980, 1, 1, 0, 0, 0))


class LeftoversTests(LibraryCase):
    def test_only_names_of_ours_are_removed(self):
        config = self.computer("old").config
        part = self.tmp / ".openemux-library-2026-12-22.zip.part"
        staging, kept = self.tmp / "a" / lb.STAGING_NAME, self.tmp / "b" / lb.STAGING_NAME
        precious = self.tmp / "precious.zip"
        for folder in (staging, kept):
            folder.mkdir(parents=True)
        for file in (part, precious, staging / "0"):
            file.write_bytes(b"x")
        leftovers = lb.Leftovers(config)
        leftovers.remove()
        leftovers.expect([part, staging, kept, precious])
        leftovers.remove(keep=[str(kept)])
        self.assertFalse(part.exists() or staging.exists() or leftovers.note.exists())
        self.assertTrue(precious.exists() and kept.exists())

    def test_a_damaged_note_is_dropped(self):
        leftovers = lb.Leftovers(self.computer("old").config)
        for text in ("{", "3"):
            leftovers.expect([])
            leftovers.note.write_text(text, encoding="utf-8")
            leftovers.remove()
            self.assertFalse(leftovers.note.exists())


class DocumentedFormatTests(unittest.TestCase):
    def test_the_format_document_names_the_version_and_every_field(self):
        text = (Path(__file__).resolve().parents[1] / "docs" / "library-backup.md").read_text(encoding="utf-8")
        self.assertIn(f"format version {lb.FORMAT_VERSION}", text)
        for field in ("folders", "games", "files", "stores", "member", "mtime_ns", "quick", "parts", "primary"):
            self.assertTrue(re.search(rf"`{field}`", text), field)


if __name__ == "__main__":
    unittest.main()
