"""Identifying games the way RetroAchievements does (issue 1026)."""

import hashlib
import os
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from openemux.core import cheevos_hash
from openemux.core.cheevos_hash import game_hash


def md5(data):
    return hashlib.md5(data).hexdigest()


SYNC = b"\x00" + b"\xff" * 10 + b"\x00"


class _Dir:
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name)
        cheevos_hash.forget()

    def tearDown(self):
        cheevos_hash.forget()
        self._tmp.cleanup()

    def write(self, name, data):
        path = self.root / name
        path.write_bytes(data)
        return path


class CartridgeTests(_Dir, unittest.TestCase):
    def test_plain_consoles_hash_the_whole_file(self):
        body = os.urandom(4096)
        self.assertEqual(game_hash(self.write("a.gba", body), "GBA"), md5(body))
        self.assertEqual(game_hash(self.write("a.md", body), "MD"), md5(body))

    def test_the_hash_is_lowercase(self):
        value = game_hash(self.write("a.gb", b"x" * 64), "GB")
        self.assertEqual(value, value.lower())

    def test_nes_drops_the_ines_header(self):
        body = os.urandom(32768)
        self.assertEqual(game_hash(self.write("h.nes", b"NES\x1a" + b"\0" * 12 + body), "FC"), md5(body))
        self.assertEqual(game_hash(self.write("n.nes", body), "FC"), md5(body))

    def test_fds_drops_its_header(self):
        body = os.urandom(65500)
        self.assertEqual(game_hash(self.write("h.fds", b"FDS\x1a" + b"\0" * 12 + body), "FDS"), md5(body))
        self.assertEqual(game_hash(self.write("n.fds", body), "FDS"), md5(body))

    def test_snes_drops_a_copier_header(self):
        body = os.urandom(8192 * 4)
        self.assertEqual(game_hash(self.write("h.smc", b"\0" * 512 + body), "SFC"), md5(body))
        self.assertEqual(game_hash(self.write("n.sfc", body), "SFC"), md5(body))

    def test_pc_engine_drops_a_header_by_the_size_bit(self):
        body = os.urandom(131072)
        self.assertEqual(game_hash(self.write("h.pce", b"\0" * 512 + body), "PCE"), md5(body))
        self.assertEqual(game_hash(self.write("n.pce", body), "PCE"), md5(body))

    def test_atari_7800_drops_its_header(self):
        body = os.urandom(16384)
        header = b"\x01ATARI7800" + b"\0" * 118
        self.assertEqual(game_hash(self.write("h.a78", header + body), "A7800"), md5(body))
        self.assertEqual(game_hash(self.write("n.a78", body), "A7800"), md5(body))

    def test_lynx_drops_its_header(self):
        body = os.urandom(8192)
        self.assertEqual(game_hash(self.write("h.lnx", b"LYNX\0" + b"\0" * 59 + body), "LYNX"), md5(body))
        self.assertEqual(game_hash(self.write("n.lnx", body), "LYNX"), md5(body))

    def test_n64_is_hashed_big_endian(self):
        z64 = b"\x80\x37\x12\x40" + os.urandom(1020)
        v64 = bytearray(z64)
        v64[0::2], v64[1::2] = z64[1::2], z64[0::2]
        n64 = bytearray(len(z64))
        for i in range(0, len(z64), 4):
            n64[i : i + 4] = z64[i : i + 4][::-1]
        expected = md5(z64)
        self.assertEqual(game_hash(self.write("a.z64", z64), "N64"), expected)
        self.assertEqual(game_hash(self.write("a.v64", bytes(v64)), "N64"), expected)
        self.assertEqual(game_hash(self.write("a.n64", bytes(n64)), "N64"), expected)

    def test_n64_keeps_a_trailing_partial_word(self):
        z64 = b"\x80\x37\x12\x40" + b"abcdefgh" + b"xy"
        n64 = b"\x40\x12\x37\x80" + b"dcbahgfe" + b"xy"
        self.assertEqual(game_hash(self.write("a.n64", n64), "N64"), md5(z64))

    def test_n64_with_an_unknown_first_byte_is_not_identified(self):
        self.assertIsNone(game_hash(self.write("a.z64", b"\x00" * 64), "N64"))

    def test_a_zipped_rom_hashes_the_entry_with_its_rules(self):
        body = os.urandom(4096)
        path = self.root / "game.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("game.nes", b"NES\x1a" + b"\0" * 12 + body)
        self.assertEqual(game_hash(path, "FC"), md5(body))

    def test_a_zip_without_a_rom_is_not_identified(self):
        path = self.root / "empty.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("readme.txt", b"hi")
        self.assertIsNone(game_hash(path, "FC"))

    def test_a_broken_zip_is_not_identified(self):
        self.assertIsNone(game_hash(self.write("bad.zip", b"PK\x03\x04garbage"), "FC"))

    def test_a_zip_entry_found_but_unreadable_is_not_identified(self):
        path = self.root / "game.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("game.nes", b"x")
        with mock.patch.object(cheevos_hash.zipfile.ZipFile, "read", side_effect=zipfile.BadZipFile):
            self.assertIsNone(game_hash(path, "FC"))

    def test_too_big_for_a_cartridge(self):
        path = self.write("big.gba", b"x" * 16)
        with mock.patch.object(cheevos_hash, "CARTRIDGE_CAP_BYTES", 8):
            self.assertIsNone(game_hash(path, "GBA"))

    def test_a_zip_entry_too_big_for_a_cartridge(self):
        path = self.root / "game.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("game.gba", b"x" * 16)
        with mock.patch.object(cheevos_hash, "CARTRIDGE_CAP_BYTES", 8):
            self.assertIsNone(game_hash(path, "GBA"))

    def test_unsupported_console_and_missing_file(self):
        self.assertIsNone(game_hash(self.write("a.iso", b"x"), "GC"))
        self.assertIsNone(game_hash(self.root / "missing.gba", "GBA"))
        self.assertFalse(cheevos_hash.is_supported("PSP"))
        self.assertTrue(cheevos_hash.is_supported("PS"))

    def test_an_unreadable_file_is_not_identified(self):
        path = self.write("a.gba", b"x")
        with mock.patch.object(Path, "read_bytes", side_effect=PermissionError):
            self.assertIsNone(game_hash(path, "GBA"))

    def test_memoized_until_the_file_changes(self):
        path = self.write("a.gba", b"one")
        first = game_hash(path, "GBA")
        with mock.patch.object(Path, "read_bytes", side_effect=AssertionError("read again")):
            self.assertEqual(game_hash(path, "GBA"), first)
        path.write_bytes(b"two, longer")
        self.assertEqual(game_hash(path, "GBA"), md5(b"two, longer"))


# ----- discs -------------------------------------------------------------------


def _record(name, sector, size, is_dir=False):
    encoded = name.encode("latin-1")
    length = 33 + len(encoded) + (1 - len(encoded) % 2)
    record = bytearray(length)
    record[0] = length
    record[2:6] = sector.to_bytes(4, "little")
    record[10:14] = size.to_bytes(4, "little")
    record[25] = 0x02 if is_dir else 0
    record[32] = len(encoded)
    record[33 : 33 + len(encoded)] = encoded
    return bytes(record)


class ArcadeTests(_Dir, unittest.TestCase):
    """Issue 1142: rcheevos' rc_hash_arcade, the set's name and nothing else."""

    def test_a_set_is_the_md5_of_its_name_without_the_extension(self):
        path = self.write("sf2.zip", os.urandom(512))
        self.assertEqual(game_hash(path, "ARCADE"), md5(b"sf2"))

    def test_the_name_keeps_its_case_and_the_file_is_never_read(self):
        path = self.write("SF2.7z", b"")
        with mock.patch.object(cheevos_hash, "_cartridge_bytes") as read:
            self.assertEqual(game_hash(path, "ARCADE"), md5(b"SF2"))
        read.assert_not_called()

    def test_arcade_is_retroachievements_console_27(self):
        self.assertTrue(cheevos_hash.is_supported("ARCADE"))
        self.assertEqual(cheevos_hash.RA_CONSOLE_IDS["ARCADE"], 27)


class _Iso:
    """A tiny ISO 9660 image, cooked (2048-byte sectors)."""

    def __init__(self, sectors=40):
        self.sectors = [bytearray(2048) for _ in range(sectors)]

    def file(self, sector, data):
        for index in range(0, max(1, len(data)), 2048):
            chunk = data[index : index + 2048]
            self.sectors[sector + index // 2048][: len(chunk)] = chunk

    def directory(self, sector, records, pad_to_next=False):
        data = b"".join(records)
        self.sectors[sector][: len(data)] = data
        return len(data)

    def volume(self, root_sector, root_size):
        pvd = self.sectors[16]
        pvd[0] = 1
        pvd[1:6] = b"CD001"
        pvd[156:190] = _record("\0", root_sector, root_size, True)[:34]

    def cooked(self):
        return b"".join(bytes(s) for s in self.sectors)

    def raw(self, mode=2):
        out = bytearray()
        for sector in self.sectors:
            header = bytearray(SYNC) + b"\0\0\0" + bytes([mode])
            if mode == 2:
                header += b"\0" * 8
            out += header + sector + b"\0" * (2352 - len(header) - 2048)
        return bytes(out)


def _ps_iso(system_cnf, exe_name="SLUS_000.01", exe=None, folder=None):
    iso = _Iso()
    exe = exe if exe is not None else b"PS-X EXE" + b"\0" * 20 + (100).to_bytes(4, "little") + os.urandom(3000)
    iso.file(30, system_cnf)
    iso.file(32, exe)
    records = [_record("\0", 20, 2048, True), _record("\x01", 20, 2048, True),
               _record("SYSTEM.CNF;1", 30, len(system_cnf))]
    if folder:
        records.append(_record(folder, 21, 2048, True))
        iso.directory(21, [_record(exe_name + ";1", 32, len(exe))])
    else:
        records.append(_record(exe_name + ";1", 32, len(exe)))
    size = iso.directory(20, records)
    iso.volume(20, size)
    return iso, exe


class DiscTests(_Dir, unittest.TestCase):
    def test_playstation_hashes_the_boot_executable_name_and_contents(self):
        iso, exe = _ps_iso(b"BOOT = cdrom:\\SLUS_000.01;1\r\nTCB = 4\r\n")
        expected = md5(b"SLUS_000.01" + exe[: 100 + 2048])
        self.assertEqual(game_hash(self.write("g.iso", iso.cooked()), "PS"), expected)

    def test_playstation_raw_image_from_a_cue(self):
        iso, exe = _ps_iso(b"BOOT=cdrom:\\SLUS_000.01;1\n")
        self.write("g.bin", iso.raw(mode=2))
        cue = self.write("g.cue", b'FILE "g.bin" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n')
        self.assertEqual(game_hash(cue, "PS"), md5(b"SLUS_000.01" + exe[: 100 + 2048]))

    def test_playstation_bare_raw_bin(self):
        iso, exe = _ps_iso(b"BOOT=cdrom:\\SLUS_000.01;1\n")
        self.assertEqual(
            game_hash(self.write("g.bin", iso.raw(mode=2)), "PS"), md5(b"SLUS_000.01" + exe[: 100 + 2048])
        )

    def test_playstation_executable_in_a_folder(self):
        iso, exe = _ps_iso(b"BOOT = cdrom:\\GAME\\MAIN.EXE;1\n", exe_name="MAIN.EXE", folder="GAME")
        self.assertEqual(game_hash(self.write("g.iso", iso.cooked()), "PS"), md5(b"GAME\\MAIN.EXE" + exe[:2148]))

    def test_playstation_executable_without_a_header_uses_the_file_size(self):
        exe = os.urandom(2500)
        iso, _ = _ps_iso(b"BOOT=cdrom:SLUS_000.01;1\n", exe=exe)
        self.assertEqual(game_hash(self.write("g.iso", iso.cooked()), "PS"), md5(b"SLUS_000.01" + exe))

    def test_playstation_falls_back_to_psx_exe(self):
        iso, exe = _ps_iso(b"TCB = 4\nBOOTX\nBOOT nothing\n", exe_name="PSX.EXE")
        self.assertEqual(game_hash(self.write("g.iso", iso.cooked()), "PS"), md5(b"PSX.EXE" + exe[:2148]))

    def test_playstation_without_system_cnf_or_executable(self):
        iso = _Iso()
        size = iso.directory(20, [_record("OTHER.TXT;1", 30, 10)])
        iso.volume(20, size)
        self.assertIsNone(game_hash(self.write("a.iso", iso.cooked()), "PS"))
        iso, _ = _ps_iso(b"BOOT=cdrom:\\MISSING.EXE;1\n", exe_name="OTHER.EXE")
        self.assertIsNone(game_hash(self.write("b.iso", iso.cooked()), "PS"))

    def test_playstation_without_system_cnf_boots_psx_exe(self):
        iso = _Iso()
        exe = b"PS-X EXE" + b"\0" * 20 + (100).to_bytes(4, "little") + os.urandom(3000)
        iso.file(32, exe)
        size = iso.directory(20, [_record("PSX.EXE;1", 32, len(exe))])
        iso.volume(20, size)
        self.assertEqual(game_hash(self.write("g.iso", iso.cooked()), "PS"), md5(b"PSX.EXE" + exe[:2148]))

    def test_not_an_iso_9660_image(self):
        self.assertIsNone(game_hash(self.write("a.iso", b"\0" * 2048 * 20), "PS"))

    def test_a_truncated_directory_listing_stops(self):
        iso = _Iso()
        iso.sectors[20][0] = 20  # a record shorter than a record can be
        iso.volume(20, 40)
        self.assertIsNone(game_hash(self.write("a.iso", iso.cooked()), "PS"))

    def test_records_continue_on_the_next_sector(self):
        iso, exe = _ps_iso(b"BOOT=cdrom:\\SLUS_000.01;1\n")
        # Move SYSTEM.CNF's record to the second sector of a two-sector root.
        records = [_record("\0", 20, 4096, True)]
        iso.sectors[20] = bytearray(2048)
        iso.directory(20, records)
        iso.directory(21, [_record("SYSTEM.CNF;1", 30, 30), _record("SLUS_000.01;1", 32, len(exe))])
        iso.volume(20, 4096)
        self.assertEqual(game_hash(self.write("g.iso", iso.cooked()), "PS"), md5(b"SLUS_000.01" + exe[:2148]))

    def _sega(self, magic):
        iso = _Iso(sectors=20)
        header = magic + os.urandom(496)
        iso.file(0, header)
        iso.volume(17, 0)
        return iso, header

    def test_sega_cd_hashes_the_first_512_bytes(self):
        iso, header = self._sega(b"SEGADISCSYSTEM  ")
        self.write("s.bin", iso.raw(mode=1))
        cue = self.write("s.cue", b"FILE s.bin BINARY\nTRACK 01 MODE1/2352\nINDEX 01 00:00:00\n")
        self.assertEqual(game_hash(cue, "MCD"), md5(header))

    def test_saturn_hashes_the_first_512_bytes(self):
        iso, header = self._sega(b"SEGA SEGASATURN ")
        self.assertEqual(game_hash(self.write("s.iso", iso.cooked()), "SATURN"), md5(header))

    def test_a_sega_disc_with_the_wrong_magic(self):
        iso, _header = self._sega(b"SEGA SEGASATURN ")
        self.assertIsNone(game_hash(self.write("s.iso", iso.cooked()), "MCD"))

    def test_a_cue_whose_data_track_comes_after_audio(self):
        iso, header = self._sega(b"SEGA SEGASATURN ")
        self.write("d.bin", iso.raw(mode=1))
        cue = self.write(
            "d.cue",
            b'FILE "a.wav" WAVE\nTRACK 01 AUDIO\nFILE "d.bin" BINARY\nTRACK 02 MODE1/2352\nINDEX 01 00:00:00\n',
        )
        self.assertEqual(game_hash(cue, "SATURN"), md5(header))

    def test_a_cue_without_a_data_track(self):
        cue = self.write("x.cue", b'FILE "a.wav" WAVE\nTRACK 01 AUDIO\n')
        self.assertIsNone(game_hash(cue, "SATURN"))

    def test_a_cue_trusts_its_mode_when_the_image_says_nothing(self):
        data = b"SEGA SEGASATURN " + os.urandom(496)
        self.write("x.img", b"\0" * 16 + data + b"\0" * (2352 - 528))
        cue = self.write("x.cue", b"FILE x.img BINARY\nTRACK 01 MODE1/2352\n")
        self.assertEqual(game_hash(cue, "SATURN"), md5(data))

    def test_layout_from_the_size_alone(self):
        data = b"SEGA SEGASATURN " + os.urandom(496)
        self.assertEqual(
            game_hash(self.write("a.bin", b"\0" * 24 + data + b"\0" * (2352 - 536)), "SATURN"), md5(data)
        )
        self.assertEqual(game_hash(self.write("b.iso", data + b"\0" * (2048 - 512)), "SATURN"), md5(data))
        self.assertEqual(
            game_hash(self.write("c.bin", b"\0" * 8 + data + b"\0" * (2336 - 520)), "SATURN"), md5(data)
        )
        self.assertIsNone(game_hash(self.write("d.bin", b"\0" * 1000), "SATURN"))
        self.assertIsNone(game_hash(self.write("e.bin", b""), "SATURN"))

    def test_compressed_images_are_not_read(self):
        self.assertIsNone(game_hash(self.write("g.chd", b"MComprHD"), "PS"))

    def test_a_short_image_is_not_identified(self):
        self.write("s.img", b"SEGA SEGASATURN " + b"\0" * 284)
        cue = self.write("s.cue", b"FILE s.img BINARY\nTRACK 01 MODE1/2048\n")
        self.assertIsNone(game_hash(cue, "SATURN"))

    def test_the_boot_line(self):
        boot = cheevos_hash._boot_executable
        self.assertEqual(boot("BOOT=cdrom:\\\\SLES_123.45;1"), "SLES_123.45")
        self.assertEqual(boot("BOOT = CDROM:SLES_123.45 ;1"), "SLES_123.45")
        self.assertIsNone(boot("BOOT = cdrom:"))
        self.assertIsNone(boot("TCB=4"))
        self.assertEqual(len(boot("BOOT=" + "A" * 100)), 63)


if __name__ == "__main__":
    unittest.main()


class RomPatchHashTests(_Dir, unittest.TestCase):
    """A ROM patch is identified as the patched game (issue 1169)."""

    def test_the_hash_is_the_patched_bytes(self):
        base = self.write("Game.gba", b"ABCDEFGH")
        hack = self.write("Hack.ips", b"PATCH" + b"\0\0\0\0\1Z" + b"EOF")
        self.assertEqual(game_hash(hack, "GBA", patch_base=base), md5(b"ZBCDEFGH"))

    def test_what_cannot_be_hashed(self):
        base = self.write("Game.gba", b"ABCDEFGH")
        broken = self.write("Broken.ips", b"nope")
        self.assertIsNone(game_hash(broken, "GBA", patch_base=base))
        self.assertIsNone(game_hash(broken, "GBA", patch_base=self.root / "gone.gba"))
        self.assertIsNone(game_hash(broken, "PS", patch_base=base))
        self.assertIsNone(game_hash(broken, "NOPE", patch_base=base))

    def test_too_big_a_result_is_not_hashed(self):
        base = self.write("Game.gba", b"ABCDEFGH")
        hack = self.write("Hack.ips", b"PATCHEOF")
        with mock.patch.object(cheevos_hash, "CARTRIDGE_CAP_BYTES", 4):
            self.assertIsNone(game_hash(hack, "GBA", patch_base=base))
        # Under the cap, the base is read; a patch growing it past is refused.
        grows = self.write("Grows.ips", b"PATCH" + b"\0\0\x0f\0\1Z" + b"EOF")
        with mock.patch.object(cheevos_hash, "CARTRIDGE_CAP_BYTES", 12):
            self.assertIsNone(game_hash(grows, "GBA", patch_base=base))
