"""The imported GameCube IPL, put where Dolphin looks for it (issue 1163)."""

import os
import random
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

from openemux.core import gc_ipl

NTSC_1_0 = 0x6DAC1F2A
PAL_1_2 = 0xAD1B7F16
MPAL_1_1 = 0x667D0B64
TRIFORCE = 0xD1883221
_POLY = 0xEDB88320
_MASK = 0xFFFFFFFF


def forged_dump(crc, size=64, seed=1):
    """``size`` bytes whose CRC32 over the first ``HASHED_BYTES`` is ``crc``.

    Random bytes with the four before that point solved for it, so the tests
    need no real IPL. CRC32 is linear: run the wanted register back through
    32 shifts and XOR it with the register the prefix leaves.
    """
    data = bytearray(random.Random(seed).randbytes(size))
    end = min(size, gc_ipl.HASHED_BYTES)
    prefix = zlib.crc32(bytes(data[: end - 4])) ^ _MASK
    x = crc ^ _MASK
    for _ in range(32):
        x = (((x ^ _POLY) << 1) | 1) & _MASK if x & 0x80000000 else (x << 1) & _MASK
    tail = x ^ prefix
    data[end - 4:end] = tail.to_bytes(4, "little")
    return bytes(data)


class _Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.bios = self.root / "GC" / "bios"
        self.bios.mkdir(parents=True)
        self.system = self.root / "retroarch" / "system"

    def import_ipl(self, data, name="IPL.bin"):
        path = self.bios / name
        path.write_bytes(data)
        return path

    def copy(self, folder):
        return gc_ipl.target(self.system, folder)

    def placed(self):
        return {folder for folder in gc_ipl.FOLDERS if self.copy(folder).is_file()}

    def sync(self):
        return gc_ipl.sync(self.bios, self.system)


class TheDumpTests(_Case):
    def test_the_forged_dumps_have_their_crc(self):
        self.assertEqual(gc_ipl.crc32(self.import_ipl(forged_dump(NTSC_1_0))), NTSC_1_0)
        self.assertEqual(gc_ipl.crc32(self.import_ipl(forged_dump(PAL_1_2, seed=7))), PAL_1_2)

    def test_only_the_first_two_mib_are_hashed(self):
        data = forged_dump(PAL_1_2, size=gc_ipl.HASHED_BYTES + 10)
        path = self.import_ipl(data)
        self.assertEqual(gc_ipl.crc32(path), PAL_1_2)
        self.assertEqual(self.sync().folders, {"EUR"})
        self.assertEqual(self.copy("EUR").read_bytes(), data)

    def test_the_table_is_dolphins(self):
        ntsc = {"USA", "JAP"}
        self.assertEqual(gc_ipl.KNOWN, {
            0x6DAC1F2A: ntsc, 0xD5E6FEEA: ntsc, 0xD235E3F9: ntsc, 0x86573808: ntsc,
            MPAL_1_1: {"USA"}, 0x4F319F43: {"EUR"}, PAL_1_2: {"EUR"},
        })

    def test_dolphin_is_recognised_by_its_core_file(self):
        self.assertTrue(gc_ipl.is_dolphin("dolphin_libretro.so"))
        self.assertTrue(gc_ipl.is_dolphin("dolphin_libretro.dll"))
        self.assertFalse(gc_ipl.is_dolphin("melonds_libretro.so"))
        self.assertFalse(gc_ipl.is_dolphin(None))


class FindingTheImportTests(_Case):
    def test_none_imported(self):
        self.assertIsNone(gc_ipl.find_ipl(self.bios))

    def test_the_exact_name(self):
        path = self.import_ipl(b"x")
        self.assertEqual(gc_ipl.find_ipl(self.bios), path)

    def test_another_case_of_the_name(self):
        path = self.import_ipl(b"x", "ipl.BIN")
        self.assertEqual(gc_ipl.find_ipl(self.bios), path)

    def test_a_folder_by_that_name_is_not_a_dump(self):
        (self.bios / "ipl.bin").mkdir()
        self.assertIsNone(gc_ipl.find_ipl(self.bios))

    def test_a_bios_folder_that_does_not_exist(self):
        self.assertIsNone(gc_ipl.find_ipl(self.root / "nowhere"))


class SyncTests(_Case):
    def test_every_known_dump_goes_to_the_folders_of_its_region(self):
        for crc, folders in gc_ipl.KNOWN.items():
            with self.subTest(crc=f"{crc:08x}"):
                data = forged_dump(crc)
                self.import_ipl(data)
                self.assertEqual(self.sync(), gc_ipl.Sync(crc, folders))
                self.assertEqual(self.placed(), set(folders))
                for folder in folders:
                    self.assertEqual(self.copy(folder).read_bytes(), data)

    def test_the_copies_are_recorded(self):
        self.import_ipl(forged_dump(NTSC_1_0))
        self.sync()
        record = gc_ipl.gc_sys_dir(self.system) / gc_ipl.RECORD_NAME
        self.assertEqual(record.read_text(encoding="utf-8"), "USA\nJAP\n")

    def test_with_no_ipl_nothing_is_written(self):
        self.assertEqual(self.sync(), gc_ipl.Sync(None, frozenset()))
        self.assertFalse((self.system / "dolphin-emu").exists())

    def test_an_unknown_dump_is_not_used_and_writes_nothing(self):
        self.import_ipl(forged_dump(TRIFORCE))
        self.assertEqual(self.sync(), gc_ipl.Sync(TRIFORCE, frozenset()))
        self.assertFalse((self.system / "dolphin-emu").exists())

    def test_a_deleted_ipl_takes_its_copies_away(self):
        ipl = self.import_ipl(forged_dump(NTSC_1_0))
        self.sync()
        self.assertEqual(self.placed(), {"USA", "JAP"})
        ipl.unlink()
        self.assertEqual(self.sync(), gc_ipl.Sync(None, frozenset()))
        self.assertEqual(self.placed(), set())
        self.assertFalse((gc_ipl.gc_sys_dir(self.system) / gc_ipl.RECORD_NAME).exists())

    def test_a_replaced_ipl_moves_to_its_own_region(self):
        self.import_ipl(forged_dump(PAL_1_2))
        self.sync()
        self.assertEqual(self.placed(), {"EUR"})
        ntsc = forged_dump(NTSC_1_0, seed=3)
        self.import_ipl(ntsc)
        self.sync()
        self.assertEqual(self.placed(), {"USA", "JAP"})
        self.assertEqual(self.copy("JAP").read_bytes(), ntsc)

    def test_an_unknown_dump_takes_the_old_copies_away(self):
        self.import_ipl(forged_dump(MPAL_1_1))
        self.sync()
        self.assertEqual(self.placed(), {"USA"})
        self.import_ipl(forged_dump(TRIFORCE))
        self.sync()
        self.assertEqual(self.placed(), set())

    def test_the_same_bytes_are_not_written_again(self):
        # Launching again, or importing the same dump again, writes nothing.
        self.import_ipl(forged_dump(PAL_1_2))
        self.sync()
        stamp = 1_000_000_000
        os.utime(self.copy("EUR"), (stamp, stamp))
        self.import_ipl(forged_dump(PAL_1_2))
        self.sync()
        self.assertEqual(int(self.copy("EUR").stat().st_mtime), stamp)

    def test_a_copy_that_differs_is_rewritten(self):
        data = forged_dump(PAL_1_2)
        self.import_ipl(data)
        self.sync()
        self.copy("EUR").write_bytes(bytes(len(data)))  # same size, other bytes
        self.sync()
        self.assertEqual(self.copy("EUR").read_bytes(), data)
        self.copy("EUR").write_bytes(b"\x01")  # another size
        self.sync()
        self.assertEqual(self.copy("EUR").read_bytes(), data)
        self.assertFalse(self.copy("EUR").with_name("IPL.bin.part").exists())

    def test_an_ipl_put_there_by_hand_is_left_alone(self):
        hand = self.copy("USA")
        hand.parent.mkdir(parents=True)
        hand.write_bytes(b"mine")
        self.import_ipl(forged_dump(NTSC_1_0))
        self.assertEqual(self.sync().folders, {"USA", "JAP"})
        self.assertEqual(hand.read_bytes(), b"mine")
        self.assertTrue(self.copy("JAP").is_file())
        # Nor removed when the import goes away.
        (self.bios / "IPL.bin").unlink()
        self.sync()
        self.assertEqual(hand.read_bytes(), b"mine")
        self.assertFalse(self.copy("JAP").exists())

    def test_dolphins_other_files_stay_where_they_are(self):
        font = gc_ipl.gc_sys_dir(self.system) / "font_western.bin"
        font.parent.mkdir(parents=True)
        font.write_bytes(b"font")
        other = self.copy("EUR").with_name("notes.txt")
        other.parent.mkdir(parents=True)
        other.write_text("x")
        ipl = self.import_ipl(forged_dump(PAL_1_2))
        self.sync()
        ipl.unlink()
        self.sync()
        self.assertEqual(font.read_bytes(), b"font")
        self.assertEqual(other.read_text(), "x")

    def test_a_record_naming_a_folder_that_holds_a_directory_leaves_it(self):
        record = gc_ipl.gc_sys_dir(self.system) / gc_ipl.RECORD_NAME
        record.parent.mkdir(parents=True)
        record.write_text("EUR\nnonsense\n", encoding="utf-8")
        self.copy("EUR").mkdir(parents=True)
        self.sync()
        self.assertTrue(self.copy("EUR").is_dir())
        self.assertFalse(record.exists())

    def test_a_copy_that_cannot_be_written_leaves_no_part_file(self):
        self.import_ipl(forged_dump(PAL_1_2))
        record = gc_ipl.gc_sys_dir(self.system) / gc_ipl.RECORD_NAME
        record.parent.mkdir(parents=True)
        record.write_text("EUR\n", encoding="utf-8")
        (self.copy("EUR") / "keep").mkdir(parents=True)  # a folder in the copy's place
        with self.assertRaises(OSError):
            self.sync()
        self.assertFalse(self.copy("EUR").with_name("IPL.bin.part").exists())

    def test_a_damaged_record_does_not_stop_the_launch(self):
        record = gc_ipl.gc_sys_dir(self.system) / gc_ipl.RECORD_NAME
        record.parent.mkdir(parents=True)
        record.write_bytes(b"\xff\xfeJAP\nEUR\n")
        self.import_ipl(forged_dump(PAL_1_2))
        self.assertEqual(self.sync().folders, {"EUR"})
        self.assertEqual(self.placed(), {"EUR"})

    def test_the_copies_are_recorded_before_they_are_written(self):
        # A copy that lands while its record does not would pass for one put
        # there by hand at the next launch, and never be removed.
        self.import_ipl(forged_dump(NTSC_1_0))
        with patch.object(gc_ipl.shutil, "copyfile", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.sync()
        record = gc_ipl.gc_sys_dir(self.system) / gc_ipl.RECORD_NAME
        self.assertEqual(record.read_text(encoding="utf-8"), "USA\nJAP\n")


class LaunchOptionsTests(_Case):
    def options(self, **kwargs):
        with self.assertLogs("openemux.core.gc_ipl", "INFO") as logs:
            result = gc_ipl.launch_options(self.bios, self.system, **kwargs)
        return result, logs.output

    def test_a_placed_ipl_turns_the_skip_off(self):
        self.import_ipl(forged_dump(NTSC_1_0))
        result, logs = self.options()
        self.assertEqual(result, {"dolphin_skip_gc_bios": "disabled"})
        self.assertIn("6dac1f2a", logs[0])
        self.assertIn("JAP, USA", logs[0])

    def test_with_no_ipl_the_skip_stays(self):
        result, logs = self.options()
        self.assertEqual(result, {})
        self.assertIn("no GameCube IPL imported", logs[0])

    def test_an_unknown_dump_leaves_the_skip(self):
        self.import_ipl(forged_dump(TRIFORCE))
        result, logs = self.options()
        self.assertEqual(result, {})
        self.assertIn("d1883221", logs[0])

    def test_a_copy_that_cannot_be_made_leaves_the_launch_as_before(self):
        def fail(_bios, _saves):
            raise PermissionError("read-only")

        with self.assertLogs("openemux.core.gc_ipl", "WARNING") as logs:
            self.assertEqual(gc_ipl.launch_options(self.bios, self.system, place=fail), {})
        self.assertIn("read-only", logs.output[0])


if __name__ == "__main__":
    unittest.main()
