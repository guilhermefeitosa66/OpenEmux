"""ROM digests: one read serves every stage that asks (issue #231)."""

import hashlib
import unittest
import zipfile
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from openemux.core import hasher


class RomDigestsTests(unittest.TestCase):
    def setUp(self):
        hasher.forget_rom_digests()

    tearDown = setUp

    def _rom(self, tmp_dir, payload=b"rom-data"):
        path = Path(tmp_dir) / "game.bin"
        path.write_bytes(payload)
        return path

    def test_both_digests_come_from_one_read(self):
        with TemporaryDirectory() as tmp_dir:
            rom = self._rom(tmp_dir)
            reads = []
            real_open = open

            def spy(file, *args, **kwargs):
                if str(file) == str(rom):
                    reads.append(str(file))
                return real_open(file, *args, **kwargs)

            import builtins

            builtins.open = spy
            try:
                crc = hasher.compute_crc32(rom)
                md5 = hasher.compute_md5(rom)
            finally:
                builtins.open = real_open

            self.assertEqual(len(reads), 1, reads)
            self.assertEqual((crc, md5), hasher.rom_digests(rom))

    def test_the_digests_are_the_expected_ones(self):
        import hashlib
        import zlib

        with TemporaryDirectory() as tmp_dir:
            rom = self._rom(tmp_dir, b"hello world")
            crc, md5 = hasher.rom_digests(rom)
            self.assertEqual(crc, format(zlib.crc32(b"hello world") & 0xFFFFFFFF, "08X"))
            self.assertEqual(md5, hashlib.md5(b"hello world").hexdigest().upper())

    def test_a_rom_that_changed_is_read_again(self):
        with TemporaryDirectory() as tmp_dir:
            rom = self._rom(tmp_dir, b"first")
            before = hasher.rom_digests(rom)
            rom.write_bytes(b"second-and-longer")
            self.assertNotEqual(hasher.rom_digests(rom), before)

    def test_an_unreadable_rom_still_raises(self):
        with TemporaryDirectory() as tmp_dir:
            missing = Path(tmp_dir) / "gone.bin"
            with self.assertRaises(OSError):
                hasher.rom_digests(missing)


class RomIdentityTests(unittest.TestCase):
    """rom_identity: what a content lookup should see of a ROM (issue #506)."""

    ROM = b"game-boy-rom-bytes" * 10

    def setUp(self):
        hasher.forget_rom_digests()
        self._tmp = TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()
        hasher.forget_rom_digests()

    def _zip(self, entries, name="Tetris (World).zip"):
        path = self.tmp / name
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            for entry, data in entries.items():
                archive.writestr(entry, data)
        return path

    def _expected_digests(self, data):
        return (
            format(zlib.crc32(data) & 0xFFFFFFFF, "08X"),
            hashlib.md5(data).hexdigest().upper(),
        )

    def test_a_plain_rom_is_itself(self):
        rom = self.tmp / "Tetris (World).gb"
        rom.write_bytes(self.ROM)
        crc, md5 = self._expected_digests(self.ROM)
        self.assertEqual(
            hasher.rom_identity(rom, [".gb"]),
            hasher.RomIdentity("Tetris (World).gb", len(self.ROM), crc, md5),
        )

    def test_a_zipped_rom_is_the_rom_inside(self):
        archive = self._zip({"Tetris (World).gb": self.ROM})
        crc, md5 = self._expected_digests(self.ROM)
        identity = hasher.rom_identity(archive, [".gb"])
        self.assertEqual(
            identity, hasher.RomIdentity("Tetris (World).gb", len(self.ROM), crc, md5)
        )
        self.assertNotEqual(identity.size, archive.stat().st_size)

    def test_the_entry_name_drops_its_folder(self):
        archive = self._zip({"roms/Tetris (World).gb": self.ROM})
        self.assertEqual(hasher.rom_identity(archive, [".gb"]).file_name, "Tetris (World).gb")

    def test_a_large_entry_skips_the_md5(self):
        archive = self._zip({"Tetris (World).gb": self.ROM})
        with patch.object(hasher, "ARCHIVE_MD5_CAP_BYTES", 4):
            identity = hasher.rom_identity(archive, [".gb"])
        self.assertIsNone(identity.md5)
        self.assertEqual(identity.crc32, self._expected_digests(self.ROM)[0])

    def test_an_entry_that_cannot_be_decompressed_keeps_crc_and_size(self):
        archive = self._zip({"Tetris (World).gb": self.ROM})
        with patch.object(hasher.zipfile.ZipFile, "open", side_effect=zipfile.BadZipFile("bad")):
            identity = hasher.rom_identity(archive, [".gb"])
        self.assertIsNone(identity.md5)
        self.assertEqual(identity.size, len(self.ROM))

    def test_an_archive_without_a_rom_is_hashed_as_a_file(self):
        archive = self._zip({"readme.txt": b"hello"})
        crc, md5 = self._expected_digests(archive.read_bytes())
        identity = hasher.rom_identity(archive, [".gb"])
        self.assertEqual(identity, hasher.RomIdentity(archive.name, archive.stat().st_size, crc, md5))

    def test_a_corrupt_archive_is_hashed_as_a_file(self):
        archive = self.tmp / "broken.zip"
        archive.write_bytes(b"not a zip")
        identity = hasher.rom_identity(archive, [".gb"])
        self.assertEqual(identity.crc32, self._expected_digests(b"not a zip")[0])

    def test_a_missing_file_is_all_none_but_its_name(self):
        for name in ("gone.gb", "gone.zip"):
            self.assertEqual(
                hasher.rom_identity(self.tmp / name, [".gb"]),
                hasher.RomIdentity(name, None, None, None),
            )

    def test_an_archive_is_read_once_until_forgotten(self):
        archive = self._zip({"Tetris (World).gb": self.ROM})
        with patch.object(
            hasher.archives, "archive_rom_entry", wraps=hasher.archives.archive_rom_entry
        ) as entry_mock:
            hasher.rom_identity(archive, [".gb"])
            hasher.rom_identity(archive, [".gb"])
            self.assertEqual(entry_mock.call_count, 1)
            hasher.forget_rom_digests()
            hasher.rom_identity(archive, [".gb"])
            self.assertEqual(entry_mock.call_count, 2)



def _crc(data):
    return format(zlib.crc32(data) & 0xFFFFFFFF, "08X")


def _sha1(data):
    return hashlib.sha1(data).hexdigest().upper()


class Sha1Tests(unittest.TestCase):
    """SHA-1 from the same single read (issue 1211)."""

    def setUp(self):
        hasher.forget_rom_digests()
        self.addCleanup(hasher.forget_rom_digests)
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def test_a_plain_file(self):
        rom = self.tmp / "game.gb"
        rom.write_bytes(b"cartridge" * 50)
        self.assertEqual(hasher.rom_sha1(rom), _sha1(b"cartridge" * 50))

    def test_a_zipped_rom_is_the_rom_inside(self):
        archive = self.tmp / "game.zip"
        with zipfile.ZipFile(archive, "w") as handle:
            handle.writestr("Game.gb", b"inside" * 30)
        self.assertEqual(hasher.rom_sha1(archive, [".gb"]), _sha1(b"inside" * 30))
        with patch.object(hasher, "ARCHIVE_MD5_CAP_BYTES", 4):
            self.assertIsNone(hasher.rom_sha1(archive, [".gb"]))
        hasher.forget_rom_digests()
        with patch.object(hasher.zipfile.ZipFile, "open", side_effect=zipfile.BadZipFile("bad")):
            self.assertIsNone(hasher.rom_sha1(archive, [".gb"]))

    def test_game_details_decompress_a_zipped_rom_once(self):
        # CRC32, MD5 and SHA-1 of the ROM inside, from one read (issue 1272).
        archive = self.tmp / "game.zip"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as handle:
            handle.writestr("Game.gb", b"inside" * 300)
        hasher.forget_rom_digests()
        with patch.object(hasher.zipfile.ZipFile, "open", autospec=True, side_effect=zipfile.ZipFile.open) as opened:
            found = hasher.rom_identity(archive, [".gb"])
            sha1 = hasher.rom_sha1(archive, [".gb"])
        self.assertEqual(opened.call_count, 1)
        self.assertEqual(found.md5, hashlib.md5(b"inside" * 300).hexdigest().upper())
        self.assertEqual(sha1, _sha1(b"inside" * 300))

    def test_an_archive_gone_before_its_entry_is_read(self):
        info = zipfile.ZipInfo("Game.gb")
        self.assertEqual(hasher._archive_entry_digests(self.tmp / "gone.zip", info), (None, None))

    def test_an_archive_without_a_rom_is_hashed_as_a_file(self):
        archive = self.tmp / "game.zip"
        with zipfile.ZipFile(archive, "w") as handle:
            handle.writestr("readme.txt", b"x")
        self.assertEqual(hasher.rom_sha1(archive, [".gb"]), _sha1(archive.read_bytes()))

    def test_a_missing_file_is_none(self):
        self.assertIsNone(hasher.rom_sha1(self.tmp / "gone.gb"))


class DumpHashesTests(unittest.TestCase):
    """What a dump list compares: the data without its header (issue 1211)."""

    BODY = bytes(range(256)) * 64

    def setUp(self):
        hasher.forget_rom_digests()
        self.addCleanup(hasher.forget_rom_digests)
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def _file(self, name, data):
        path = self.tmp / name
        path.write_bytes(data)
        return path

    def test_a_headerless_file_is_itself(self):
        rom = self._file("game.gb", self.BODY)
        self.assertEqual(
            hasher.dump_hashes(rom, "GB"),
            [hasher.DumpHashes(len(self.BODY), _crc(self.BODY), _sha1(self.BODY), 0)],
        )

    def test_a_headered_file_gives_its_body_then_the_whole(self):
        for system, header, name in (
            ("FC", b"NES\x1a" + bytes(12), "game.nes"),
            ("LYNX", b"LYNX" + bytes(60), "game.lnx"),
            ("A7800", b"\x01ATARI7800" + bytes(118), "game.a78"),
            ("SFC", bytes(512), "game.smc"),
        ):
            with self.subTest(system=system):
                whole = header + self.BODY
                rom = self._file(name, whole)
                self.assertEqual(
                    hasher.dump_hashes(rom, system),
                    [
                        hasher.DumpHashes(len(self.BODY), _crc(self.BODY), _sha1(self.BODY), len(header)),
                        hasher.DumpHashes(len(whole), _crc(whole), _sha1(whole), 0),
                    ],
                )

    def test_a_byte_swapped_n64_image_is_hashed_big_endian(self):
        big = b"\x80\x37\x12\x40" + bytes(range(256)) * 300
        swapped = bytearray(big)
        swapped[0::2], swapped[1::2] = big[1::2], big[0::2]
        rom = self._file("game.v64", bytes(swapped))
        self.assertEqual(
            hasher.dump_hashes(rom, "N64"),
            [hasher.DumpHashes(len(big), _crc(big), _sha1(big), 0)],
        )

    def test_a_zipped_rom_is_the_rom_inside_without_its_header(self):
        archive = self.tmp / "game.zip"
        with zipfile.ZipFile(archive, "w") as handle:
            handle.writestr("Game.nes", b"NES\x1a" + bytes(12) + self.BODY)
        found = hasher.dump_hashes(archive, "FC", [".nes"])
        self.assertEqual(found[0], hasher.DumpHashes(len(self.BODY), _crc(self.BODY), _sha1(self.BODY), 16))

    def test_a_big_zipped_rom_is_its_directory_crc_unread(self):
        archive = self.tmp / "game.zip"
        with zipfile.ZipFile(archive, "w") as handle:
            handle.writestr("Game.gba", self.BODY)
        with patch.object(hasher, "ARCHIVE_MD5_CAP_BYTES", 4), patch.object(
            hasher.zipfile.ZipFile, "open", side_effect=AssertionError("read")
        ):
            found = hasher.dump_hashes(archive, "GBA", [".gba"])
        self.assertEqual(found, [hasher.DumpHashes(len(self.BODY), _crc(self.BODY), None, 0)])

    def test_nothing_readable_is_an_empty_list(self):
        self.assertEqual(hasher.dump_hashes(self.tmp / "gone.gb", "GB"), [])
        archive = self.tmp / "empty.zip"
        with zipfile.ZipFile(archive, "w") as handle:
            handle.writestr("readme.txt", b"x")
        self.assertEqual(hasher.dump_hashes(archive, "GB", [".gb"]), [])
        broken = self.tmp / "broken.zip"
        with zipfile.ZipFile(broken, "w") as handle:
            handle.writestr("Game.gb", b"x")
        with patch.object(hasher.zipfile.ZipFile, "open", side_effect=zipfile.BadZipFile("bad")):
            self.assertEqual(hasher.dump_hashes(broken, "GB", [".gb"]), [])
        rom = self._file("locked.gb", b"x")
        with patch("builtins.open", side_effect=PermissionError("no")):
            self.assertEqual(hasher.dump_hashes(rom, "GB"), [])

    def test_read_once_until_the_file_changes(self):
        rom = self._file("game.gb", self.BODY)
        with patch.object(hasher, "_stream_dump_hashes", wraps=hasher._stream_dump_hashes) as read:
            hasher.dump_hashes(rom, "GB")
            hasher.dump_hashes(rom, "GB")
            self.assertEqual(read.call_count, 1)
            rom.write_bytes(self.BODY + b"!")
            hasher.dump_hashes(rom, "GB")
            self.assertEqual(read.call_count, 2)


if __name__ == "__main__":
    unittest.main()
