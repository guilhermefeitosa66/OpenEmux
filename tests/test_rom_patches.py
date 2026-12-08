"""ROM hacks and translations from patch files (issue 1169).

Every ROM and patch here is a few made-up bytes built by the helpers below.
"""

import json
import unittest
import zipfile
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from openemux.core import rom_patches
from openemux.core.rom_patches import PatchBaseStore, PatchError


# ----- building patches ------------------------------------------------------


def enc(value):
    """A number in the beat encoding BPS and UPS use."""
    out = bytearray()
    while True:
        low = value & 0x7F
        value >>= 7
        if value == 0:
            out.append(0x80 | low)
            return bytes(out)
        out.append(low)
        value -= 1


def crc(data):
    return (zlib.crc32(data) & 0xFFFFFFFF).to_bytes(4, "little")


def with_footer(body, source, target):
    body = body + crc(source) + crc(target)
    return body + crc(body)


def bps(source, target, actions, metadata=b""):
    body = bytearray(b"BPS1" + enc(len(source)) + enc(len(target)) + enc(len(metadata)) + metadata)
    for action in actions:
        kind = action[0]
        if kind == "sr":
            body += enc(((action[1] - 1) << 2) | 0)
        elif kind == "tr":
            body += enc(((len(action[1]) - 1) << 2) | 1) + action[1]
        else:
            length, delta = action[1], action[2]
            command = 2 if kind == "sc" else 3
            body += enc(((length - 1) << 2) | command) + enc((abs(delta) << 1) | (delta < 0))
    return with_footer(bytes(body), source, target)


def ups(source, target):
    body = bytearray(b"UPS1" + enc(len(source)) + enc(len(target)))
    size = max(len(source), len(target))
    src = source.ljust(size, b"\0")
    tgt = target.ljust(size, b"\0")
    index = last = 0
    while index < len(target):
        if src[index] == tgt[index]:
            index += 1
            continue
        body += enc(index - last)
        while index < len(target) and src[index] != tgt[index]:
            body.append(src[index] ^ tgt[index])
            index += 1
        body.append(0)
        index += 1
        last = index
    return with_footer(bytes(body), source, target)


def ips(records, truncate=None):
    body = bytearray(b"PATCH")
    for offset, data in records:
        body += offset.to_bytes(3, "big")
        if isinstance(data, tuple):  # a run: (count, byte)
            body += b"\0\0" + data[0].to_bytes(2, "big") + bytes([data[1]])
        else:
            body += len(data).to_bytes(2, "big") + data
    body += b"EOF"
    if truncate is not None:
        body += truncate.to_bytes(3, "big")
    return bytes(body)


SOURCE = b"ABCDEFGH"


def rom(path, name=None, size=None):
    path = Path(path)
    return {
        "name": name or path.stem,
        "path": str(path),
        "size": path.stat().st_size if size is None and path.exists() else size,
    }


class ReadingTests(unittest.TestCase):
    def test_the_format_comes_from_the_extension(self):
        self.assertEqual(rom_patches.patch_format("a/Hack.BPS"), "bps")
        self.assertEqual(rom_patches.patch_format("Hack.xdelta"), "xdelta")
        self.assertIsNone(rom_patches.patch_format("Game.sfc"))
        self.assertTrue(rom_patches.is_patch("x.ips"))
        self.assertFalse(rom_patches.is_patch("x.srm"))

    def test_a_patch_keys_its_saves_on_its_whole_file_name(self):
        self.assertEqual(rom_patches.save_stem("/r/Hack.bps"), "Hack.bps")
        self.assertEqual(rom_patches.save_stem("/r/Game.sfc"), "Game")

    def test_a_number_that_runs_past_the_end_is_refused(self):
        with self.assertRaises(PatchError) as raised:
            rom_patches._varint(b"\x01", 0)
        self.assertEqual(raised.exception.key, rom_patches.ERROR_PATCH_UNREADABLE)

    def test_bps_and_ups_name_the_rom_they_were_made_for(self):
        with TemporaryDirectory() as tmp:
            for name, data in (("a.bps", bps(SOURCE, b"AB", [("sr", 2)])), ("a.ups", ups(SOURCE, b"AX"))):
                with self.subTest(name=name):
                    path = Path(tmp) / name
                    path.write_bytes(data)
                    requirement = rom_patches.source_requirement(path)
                    self.assertEqual(requirement.size, len(SOURCE))
                    self.assertEqual(requirement.crc32, format(zlib.crc32(SOURCE), "08X"))

    def test_other_formats_and_broken_files_name_nothing(self):
        with TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "a.ips").write_bytes(ips([]))
            (tmp / "bad.bps").write_bytes(b"NOPE" + b"\0" * 20)
            (tmp / "short.bps").write_bytes(b"BPS1\x01")
            (tmp / "cut.bps").write_bytes(b"BPS1" + b"\x01" * 20)
            for name in ("a.ips", "bad.bps", "short.bps", "cut.bps", "missing.bps"):
                with self.subTest(name=name):
                    self.assertIsNone(rom_patches.source_requirement(tmp / name))


class IpsTests(unittest.TestCase):
    def test_records_and_runs_are_written_over_the_rom(self):
        patch_data = ips([(1, b"xy"), (5, (2, ord("z")))])
        self.assertEqual(rom_patches.apply_patch(SOURCE, patch_data, "ips"), b"AxyDEzzH")

    def test_a_record_past_the_end_grows_the_rom(self):
        self.assertEqual(rom_patches.apply_patch(b"AB", ips([(4, b"Z")]), "ips"), b"AB\0\0Z")

    def test_a_size_after_eof_truncates(self):
        self.assertEqual(rom_patches.apply_patch(SOURCE, ips([], truncate=3), "ips"), b"ABC")

    def test_broken_patches_are_refused(self):
        cases = {
            "magic": b"NOTIT",
            "no eof": b"PATCH",
            "record header": b"PATCH\0\0\1\0",
            "record data": b"PATCH\0\0\1\0\5ab",
            "run": b"PATCH\0\0\1\0\0\0",
        }
        for label, data in cases.items():
            with self.subTest(label=label), self.assertRaises(PatchError):
                rom_patches.apply_patch(SOURCE, data, "ips")


class BpsTests(unittest.TestCase):
    def test_every_action(self):
        actions = [("sr", 2), ("tr", b"xy"), ("sc", 2, 4), ("tc", 2, 0), ("sc", 1, -6)]
        target = b"ABxyEFABA"
        self.assertEqual(rom_patches.apply_patch(SOURCE, bps(SOURCE, target, actions, b"meta"), "bps"), target)

    def test_a_target_copy_may_overlap_what_it_writes(self):
        target = b"AAAA"
        self.assertEqual(
            rom_patches.apply_patch(SOURCE, bps(SOURCE, target, [("tr", b"A"), ("tc", 3, 0)]), "bps"),
            target,
        )

    def test_another_rom_is_the_wrong_base(self):
        data = bps(SOURCE, b"AB", [("sr", 2)])
        with self.assertRaises(PatchError) as raised:
            rom_patches.apply_patch(b"ABCDEFGX", data, "bps")
        self.assertEqual(raised.exception.key, rom_patches.ERROR_WRONG_BASE)

    def test_broken_patches_are_refused(self):
        good = bps(SOURCE, b"AB", [("sr", 2)])
        too_long = bps(SOURCE, b"AB", [("sr", 3)])
        wrong_result = with_footer(good[:-12], SOURCE, b"XX")
        damaged = good[:-1] + bytes([good[-1] ^ 1])
        for label, data in {
            "magic": b"XPS1" + good[4:],
            "short": b"BPS1",
            "damaged": damaged,
            "past the end": too_long,
            "wrong result": wrong_result,
        }.items():
            with self.subTest(label=label), self.assertRaises(PatchError) as raised:
                rom_patches.apply_patch(SOURCE, data, "bps")
            self.assertEqual(raised.exception.key, rom_patches.ERROR_PATCH_UNREADABLE)


class UntrustedPatchTests(unittest.TestCase):
    """A patch file is untrusted input: whatever it claims, applying it ends
    in the patched bytes or a :class:`PatchError`, nothing else."""

    def assertBroken(self, data, fmt, key=rom_patches.ERROR_PATCH_UNREADABLE):
        with self.assertRaises(PatchError) as raised:
            rom_patches.apply_patch(SOURCE, data, fmt)
        self.assertEqual(raised.exception.key, key)

    def test_a_result_larger_than_the_cap_is_never_allocated(self):
        huge = rom_patches.MAX_PATCHED_COPY_BYTES + 1
        bps_body = b"BPS1" + enc(len(SOURCE)) + enc(huge) + enc(0)
        ups_body = b"UPS1" + enc(len(SOURCE)) + enc(huge)
        with patch.object(rom_patches, "bytearray", create=True, side_effect=AssertionError):
            self.assertBroken(with_footer(bps_body, SOURCE, b""), "bps", rom_patches.ERROR_TOO_LARGE)
            self.assertBroken(with_footer(ups_body, SOURCE, b""), "ups", rom_patches.ERROR_TOO_LARGE)

    def test_bps_reads_outside_what_it_reads_from_are_refused(self):
        def raw(*commands, size=16):
            body = b"BPS1" + enc(len(SOURCE)) + enc(size) + enc(0) + b"".join(commands)
            return with_footer(body, SOURCE, b"")

        cases = {
            # source read of 12 bytes from an 8-byte ROM
            "source read": raw(enc((11 << 2) | 0)),
            # target read of 4 bytes with 1 left
            "target read": raw(enc((3 << 2) | 1) + b"x"),
            # source copy from offset -1
            "source copy back": raw(enc((0 << 2) | 2) + enc((1 << 1) | 1)),
            # source copy from offset 7, 2 bytes long
            "source copy past": raw(enc((1 << 2) | 2) + enc(7 << 1)),
            # target copy of what is not written yet
            "target copy ahead": raw(enc((0 << 2) | 3) + enc(0)),
            "target copy back": raw(enc((0 << 2) | 1) + b"A" + enc((0 << 2) | 3) + enc((1 << 1) | 1)),
        }
        for label, data in cases.items():
            with self.subTest(label=label):
                self.assertBroken(data, "bps")

    def test_anything_unforeseen_is_still_a_broken_patch(self):
        for error in (IndexError("x"), ValueError("x"), OverflowError("x"), MemoryError()):
            with self.subTest(error=error), patch.object(rom_patches, "_apply_ips", side_effect=error):
                self.assertBroken(b"PATCHEOF", "ips")


class UpsTests(unittest.TestCase):
    def test_hunks_are_xored_in(self):
        for target in (b"AXCDEYGH", b"AXC", b"ABCDEFGHIJ"):
            with self.subTest(target=target):
                self.assertEqual(rom_patches.apply_patch(SOURCE, ups(SOURCE, target), "ups"), target)

    def test_another_rom_is_the_wrong_base(self):
        with self.assertRaises(PatchError) as raised:
            rom_patches.apply_patch(b"other", ups(SOURCE, b"AX"), "ups")
        self.assertEqual(raised.exception.key, rom_patches.ERROR_WRONG_BASE)

    def test_broken_patches_are_refused(self):
        good = ups(SOURCE, b"AXCDEFGH")
        unterminated = with_footer(b"UPS1" + enc(len(SOURCE)) + enc(8) + enc(1) + b"\x1a", SOURCE, b"AXCDEFGH")
        past_target = with_footer(b"UPS1" + enc(len(SOURCE)) + enc(2) + enc(5) + b"\x01\x00", SOURCE, b"AB")
        for label, data in {
            "magic": b"XPS1" + good[4:],
            "unterminated": unterminated,
            "wrong result": with_footer(good[:-12], SOURCE, b"nope"),
        }.items():
            with self.subTest(label=label), self.assertRaises(PatchError):
                rom_patches.apply_patch(SOURCE, data, "ups")
        # A byte past the target's end is dropped, not written.
        self.assertEqual(rom_patches.apply_patch(SOURCE, past_target, "ups"), b"AB")

    def test_xdelta_is_left_to_retroarch(self):
        with self.assertRaises(PatchError) as raised:
            rom_patches.apply_patch(SOURCE, b"", "xdelta")
        self.assertEqual(raised.exception.key, rom_patches.ERROR_NEEDS_SOFT_PATCH)


class BaseBytesTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _zip(self, name, entries):
        path = self.tmp / name
        with zipfile.ZipFile(path, "w") as archive:
            for entry, data in entries.items():
                archive.writestr(entry, data)
        return path

    def test_a_file_and_a_zipped_rom(self):
        plain = self.tmp / "Game.sfc"
        plain.write_bytes(SOURCE)
        self.assertEqual(rom_patches.read_base_bytes(plain), (SOURCE, ".sfc"))
        zipped = self._zip("Game.zip", {"readme.txt": b"hi", "Game.smc": SOURCE})
        self.assertEqual(rom_patches.read_base_bytes(zipped, (".smc",)), (SOURCE, ".smc"))

    def test_what_cannot_be_patched_by_copy(self):
        (self.tmp / "Game.cue").write_text("FILE x", encoding="utf-8")
        empty_zip = self._zip("Empty.zip", {"readme.txt": b"hi"})
        big = self.tmp / "Big.sfc"
        big.write_bytes(SOURCE)
        big_zip = self._zip("Big.zip", {"Big.sfc": SOURCE})
        (self.tmp / "Broken.zip").write_bytes(b"not a zip")
        cases = {
            "Game.cue": rom_patches.ERROR_DISC,
            "Missing.sfc": rom_patches.ERROR_BASE_MISSING,
            "Broken.zip": rom_patches.ERROR_BASE_MISSING,
            empty_zip.name: rom_patches.ERROR_BASE_MISSING,
        }
        for name, key in cases.items():
            with self.subTest(name=name), self.assertRaises(PatchError) as raised:
                rom_patches.read_base_bytes(self.tmp / name, (".sfc",))
            self.assertEqual(raised.exception.key, key)
        with patch.object(rom_patches, "MAX_PATCHED_COPY_BYTES", 4):
            for path in (big, big_zip):
                with self.subTest(path=path.name), self.assertRaises(PatchError) as raised:
                    rom_patches.read_base_bytes(path, (".sfc",))
                self.assertEqual(raised.exception.key, rom_patches.ERROR_TOO_LARGE)

    def test_a_base_over_the_callers_cap_is_not_read(self):
        rom_path = self.tmp / "Cap.sfc"
        rom_path.write_bytes(SOURCE)
        with patch.object(Path, "read_bytes", side_effect=AssertionError):
            with self.assertRaises(PatchError) as raised:
                rom_patches.read_base_bytes(rom_path, max_bytes=4)
        self.assertEqual(raised.exception.key, rom_patches.ERROR_TOO_LARGE)
        zipped = self._zip("Cap.zip", {"Cap.sfc": SOURCE})
        with self.assertRaises(PatchError) as raised:
            rom_patches.read_base_bytes(zipped, (".sfc",), max_bytes=4)
        self.assertEqual(raised.exception.key, rom_patches.ERROR_TOO_LARGE)

    def test_patched_bytes(self):
        base = self.tmp / "Game.sfc"
        base.write_bytes(SOURCE)
        hack = self.tmp / "Hack.ips"
        hack.write_bytes(ips([(0, b"Z")]))
        self.assertEqual(rom_patches.patched_bytes(hack, base), b"ZBCDEFGH")
        with self.assertRaises(PatchError) as raised:
            rom_patches.patched_bytes(self.tmp / "Gone.ips", base)
        self.assertEqual(raised.exception.key, rom_patches.ERROR_PATCH_UNREADABLE)
        with self.assertRaises(PatchError) as raised:
            rom_patches.patched_bytes(self.tmp / "Hack.xdelta", base)
        self.assertEqual(raised.exception.key, rom_patches.ERROR_NEEDS_SOFT_PATCH)


class PairingTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _rom(self, name, data=SOURCE):
        path = self.tmp / name
        path.write_bytes(data)
        return rom(path)

    def test_a_patch_named_like_a_rom_gets_the_format_in_its_name(self):
        self.assertEqual(rom_patches.display_name("/r/Game.ips", {"Game"}), "Game (IPS)")
        self.assertEqual(rom_patches.display_name("/r/Hack.bps", {"Game"}), "Hack")

    def test_by_name(self):
        usa = self._rom("Chrono Trigger (USA).sfc")
        japan = self._rom("Chrono Trigger (Japan).sfc")
        other = self._rom("Other.sfc")
        match = rom_patches.match_by_name
        self.assertIs(match("other", [usa, other]), other)
        self.assertIs(match("Chrono Trigger (USA) [T-Fr]", [usa, japan]), usa)
        self.assertIs(match("Chrono Trigger (Retranslation)", [usa, other]), usa)
        # Two regions of the game: the user picks.
        self.assertIsNone(match("Chrono Trigger (Retranslation)", [usa, japan]))
        self.assertIsNone(match("Unrelated", [usa]))

    def test_by_checksum_only_the_right_size_is_hashed(self):
        wrong_size = self._rom("Small.sfc", b"AB")
        right = self._rom("Right.sfc")
        same_size_other = self._rom("Same.sfc", b"ABCDEFGX")
        archive = self.tmp / "Zipped.zip"
        with zipfile.ZipFile(archive, "w") as handle:
            handle.writestr("Zipped.sfc", SOURCE)
        requirement = rom_patches.SourceRequirement(len(SOURCE), format(zlib.crc32(SOURCE), "08X"))
        with patch.object(rom_patches.hasher, "rom_identity", wraps=rom_patches.hasher.rom_identity) as spy:
            found = rom_patches.match_by_checksum(requirement, [wrong_size, same_size_other, right], (".sfc",))
        self.assertIs(found, right)
        self.assertNotIn(wrong_size["path"], [call.args[0] for call in spy.call_args_list])
        zipped = rom(archive)
        self.assertIs(rom_patches.match_by_checksum(requirement, [zipped], (".sfc",)), zipped)
        self.assertIsNone(rom_patches.match_by_checksum(requirement, [wrong_size], (".sfc",)))

    def test_whether_a_rom_fits_the_patch(self):
        right = self._rom("Right.sfc")
        other = self._rom("Other.sfc", b"ABCDEFGX")
        made_for_right = self.tmp / "Hack.bps"
        made_for_right.write_bytes(bps(SOURCE, b"xBCDEFGH", [("tr", b"x"), ("sr", 7)]))
        self.assertTrue(rom_patches.fits_base(made_for_right, right["path"], (".sfc",)))
        self.assertFalse(rom_patches.fits_base(made_for_right, other["path"], (".sfc",)))
        self.assertFalse(rom_patches.fits_base(made_for_right, self.tmp / "gone.sfc", (".sfc",)))
        # An IPS names no ROM: any fits.
        named_none = self.tmp / "Hack.ips"
        named_none.write_bytes(ips([(0, b"x")]))
        self.assertTrue(rom_patches.fits_base(named_none, other["path"], (".sfc",)))

    def test_find_base_order(self):
        game = self._rom("Game.sfc")
        renamed = self._rom("Renamed.sfc", b"12345678")
        other = self._rom("Hack.sfc", b"zzzzzzzz")
        hack = self.tmp / "Hack.bps"
        hack.write_bytes(bps(SOURCE, b"AB", [("sr", 2)]))
        roms = [game, renamed, other]
        # The checksum beats the name.
        self.assertIs(rom_patches.find_base(hack, roms), game)
        # A pick by path wins.
        self.assertIs(rom_patches.find_base(hack, roms, {"base": other["path"]}), other)
        # A picked ROM that was renamed is found again by its checksum.
        pick = {"base": "/gone.sfc", "size": 8, "crc32": format(zlib.crc32(b"12345678"), "08X")}
        self.assertIs(rom_patches.find_base(hack, roms, pick, (".sfc",)), renamed)
        # A pick that matches nothing falls back to the automatic pairing.
        self.assertIs(rom_patches.find_base(hack, roms, {"base": "/gone.sfc"}), game)
        lost = {"base": "/gone.sfc", "size": 1, "crc32": "00000000"}
        self.assertIs(rom_patches.find_base(hack, roms, lost), game)
        # A checksum that matches no ROM falls back to the name.
        self.assertIs(rom_patches.find_base(hack, [renamed, other]), other)

    def test_patch_entry_and_status(self):
        game = self._rom("Game.sfc")
        hack = self.tmp / "Game.ips"
        hack.write_bytes(ips([]))
        info = hack.stat()
        entry = rom_patches.patch_entry(hack, "SFC", info, [game])
        self.assertEqual(entry["name"], "Game (IPS)")
        self.assertEqual(entry["console"], "SFC")
        self.assertEqual(entry["patch"], {"format": "ips", "base": game["path"], "base_name": "Game"})
        self.assertEqual(rom_patches.patch_status(entry), rom_patches.STATUS_READY)
        lonely = rom_patches.patch_entry(hack, "SFC", info, [], picks=PatchBaseStore(self.tmp / "p.json"))
        self.assertEqual(lonely["patch"]["base"], "")
        self.assertEqual(rom_patches.patch_status(lonely), rom_patches.STATUS_BASE_MISSING)
        self.assertIsNone(rom_patches.patch_status(game))
        self.assertIsNone(rom_patches.patch_status(None))

    def test_clean_patch_info(self):
        self.assertIsNone(rom_patches.clean_patch_info(None))
        self.assertIsNone(rom_patches.clean_patch_info({"format": "zip"}))
        self.assertEqual(
            rom_patches.clean_patch_info({"format": "bps", "base": None}),
            {"format": "bps", "base": "", "base_name": ""},
        )


class PatchBaseStoreTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.file = self.tmp / "picks.json"

    def tearDown(self):
        self._tmp.cleanup()

    def test_a_pick_is_kept_with_its_checksum_and_follows_a_rename(self):
        base = self.tmp / "Game.sfc"
        base.write_bytes(SOURCE)
        store = PatchBaseStore(self.file)
        self.assertIsNone(store.get("/r/Hack.bps"))
        store.set("/r/Hack.bps", str(base))
        again = PatchBaseStore(self.file)
        self.assertEqual(
            again.get("/r/Hack.bps"),
            {"base": str(base), "size": 8, "crc32": format(zlib.crc32(SOURCE), "08X")},
        )
        again.rename("/r/Hack.bps", "/r/New.bps")
        again.rename("/r/Unknown.bps", "/r/Other.bps")
        self.assertIsNone(PatchBaseStore(self.file).get("/r/Hack.bps"))
        self.assertIsNotNone(PatchBaseStore(self.file).get("/r/New.bps"))
        again.set("/r/New.bps", None)
        again.set("/r/New.bps", "")
        self.assertIsNone(PatchBaseStore(self.file).get("/r/New.bps"))

    def test_an_unreadable_file_means_no_picks_and_is_kept_aside(self):
        self.file.write_text("[1, 2]", encoding="utf-8")
        self.assertIsNone(PatchBaseStore(self.file).get("x"))
        self.assertTrue(list(self.tmp.glob("picks.json.broken-*")))
        self.file.write_text(json.dumps({"a": "b", "c": {"base": 3}, "d": {"base": "/e"}}), encoding="utf-8")
        store = PatchBaseStore(self.file)
        self.assertIsNone(store.get("a"))
        self.assertIsNone(store.get("c"))
        self.assertEqual(store.get("d"), {"base": "/e"})

    def test_a_failed_write_is_only_logged(self):
        store = PatchBaseStore(self.file)
        with patch.object(rom_patches, "atomic_write_text", side_effect=OSError("read-only")):
            store.set("/r/Hack.bps", "/r/Game.sfc")
        self.assertEqual(store.get("/r/Hack.bps")["base"], "/r/Game.sfc")

    def test_picks_follow_a_renamed_base_and_automatic_pairs_become_picks(self):
        store = PatchBaseStore(self.file)
        store._entries["/r/Picked.ips"] = {"base": "/r/Game.sfc", "size": 8, "crc32": "X"}
        store._entries["/r/Other.ips"] = {"base": "/r/Else.sfc"}
        store.follow_base("/r/Game.sfc", "/r/Renamed.sfc", ["/r/Auto.ips", "/r/Picked.ips"])
        again = PatchBaseStore(self.file)
        self.assertEqual(again.get("/r/Picked.ips"), {"base": "/r/Renamed.sfc", "size": 8, "crc32": "X"})
        self.assertEqual(again.get("/r/Auto.ips"), {"base": "/r/Renamed.sfc"})
        self.assertEqual(again.get("/r/Other.ips"), {"base": "/r/Else.sfc"})
        with patch.object(PatchBaseStore, "_save") as save:
            again.follow_base("/r/Nothing.sfc", "/r/New.sfc", ["/r/Auto.ips"])
        save.assert_not_called()

    def test_the_default_file_is_the_apps_store(self):
        with patch.object(rom_patches, "store_path", return_value=self.file) as store_path:
            store = PatchBaseStore()
        store_path.assert_called_once_with("rom_patch_bases")
        self.assertEqual(store.store_file, self.file)


class LaunchTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.runtime = self.tmp / "runtime"
        self.roms = self.tmp / "SFC"
        self.roms.mkdir()
        self.base = self.roms / "Game.sfc"
        self.base.write_bytes(SOURCE)
        self.hack = self.roms / "Hack.ips"
        self.hack.write_bytes(ips([(0, b"Z")]))
        self.core = self.tmp / "snes9x_libretro.so"
        self.core.write_bytes(b"")

    def tearDown(self):
        self._tmp.cleanup()

    def _info(self, text):
        self.core.with_suffix(".info").write_text(text, encoding="utf-8")

    def test_how_a_core_loads_its_game(self):
        self.assertFalse(rom_patches.core_loads_from_memory(self.core))
        self._info('display_name = "x"\nneeds_fullpath = "true"\n')
        self.assertFalse(rom_patches.core_loads_from_memory(self.core))
        self._info('needs_fullpath = "false"\n')
        self.assertTrue(rom_patches.core_loads_from_memory(self.core))
        self._info('display_name = "x"\n')
        self.assertTrue(rom_patches.core_loads_from_memory(self.core))

    def test_a_memory_core_gets_a_link_named_after_the_patch_and_its_flag(self):
        self._info('needs_fullpath = "false"\n')
        stale = rom_patches.launch_dir(self.runtime)
        stale.mkdir(parents=True)
        (stale / "Old.bps.sfc").write_bytes(b"old")
        plan = rom_patches.plan_launch(self.hack, self.base, self.core, self.runtime)
        self.assertEqual(plan.content, stale / "Hack.ips.sfc")
        self.assertEqual(plan.content.read_bytes(), SOURCE)
        self.assertEqual(plan.args, ["--ips", str(self.hack)])
        self.assertEqual(plan.save_dir, self.roms)
        self.assertEqual(sorted(path.name for path in stale.iterdir()), ["Hack.ips.sfc"])

    def test_a_memory_core_refuses_a_bps_made_for_another_rom(self):
        # RetroArch would skip the patch and start the plain game.
        self._info('needs_fullpath = "false"\n')
        hack = self.roms / "Hack.bps"
        hack.write_bytes(bps(b"other ROM", b"AB", [("tr", b"AB")]))
        with self.assertRaises(PatchError) as raised:
            rom_patches.plan_launch(hack, self.base, self.core, self.runtime)
        self.assertEqual(raised.exception.key, rom_patches.ERROR_WRONG_BASE)
        hack.write_bytes(bps(SOURCE, b"AB", [("sr", 2)]))
        plan = rom_patches.plan_launch(hack, self.base, self.core, self.runtime)
        self.assertEqual(plan.args, ["--bps", str(hack)])

    def test_a_link_that_cannot_be_made_is_a_copy(self):
        self._info('needs_fullpath = "false"\n')
        with patch.object(rom_patches.os, "link", side_effect=OSError("cross-device")):
            plan = rom_patches.plan_launch(self.hack, self.base, self.core, self.runtime)
        self.assertEqual(plan.content.read_bytes(), SOURCE)
        with patch.object(rom_patches, "_link_or_copy", side_effect=OSError("full")):
            with self.assertRaises(PatchError) as raised:
                rom_patches.plan_launch(self.hack, self.base, self.core, self.runtime)
        self.assertEqual(raised.exception.key, rom_patches.ERROR_BASE_MISSING)

    def test_a_full_path_core_gets_a_patched_copy(self):
        plan = rom_patches.plan_launch(self.hack, self.base, self.core, self.runtime)
        self.assertEqual(plan.content.name, "Hack.ips.sfc")
        self.assertEqual(plan.content.read_bytes(), b"ZBCDEFGH")
        self.assertEqual(plan.args, [])
        self.assertEqual(self.base.read_bytes(), SOURCE, "the ROM itself is never changed")

    def test_a_zipped_base_is_copied_under_its_entrys_extension(self):
        archive = self.roms / "Game.zip"
        with zipfile.ZipFile(archive, "w") as handle:
            handle.writestr("Game.smc", SOURCE)
        plan = rom_patches.plan_launch(self.hack, archive, self.core, self.runtime, (".smc",))
        self.assertEqual(plan.content.name, "Hack.ips.smc")
        self.assertEqual(plan.content.read_bytes(), b"ZBCDEFGH")

    def test_what_refuses_a_launch(self):
        xdelta = self.roms / "Hack.xdelta"
        xdelta.write_bytes(b"\xd6\xc3\xc4")
        cases = [
            ((self.hack, "", self.core), rom_patches.ERROR_BASE_MISSING),
            ((self.hack, self.roms / "Gone.sfc", self.core), rom_patches.ERROR_BASE_MISSING),
            ((self.roms / "Gone.ips", self.base, self.core), rom_patches.ERROR_PATCH_UNREADABLE),
            ((xdelta, self.base, self.core), rom_patches.ERROR_NEEDS_SOFT_PATCH),
        ]
        for args, key in cases:
            with self.subTest(key=key, args=args), self.assertRaises(PatchError) as raised:
                rom_patches.plan_launch(*args, self.runtime)
            self.assertEqual(raised.exception.key, key)

    def test_a_patch_that_cannot_be_read_or_written(self):
        real_read = Path.read_bytes

        def _read(path):
            if path == self.hack:
                raise OSError("gone")
            return real_read(path)

        with patch.object(Path, "read_bytes", _read), self.assertRaises(PatchError) as raised:
            rom_patches.plan_launch(self.hack, self.base, self.core, self.runtime)
        self.assertEqual(raised.exception.key, rom_patches.ERROR_PATCH_UNREADABLE)
        with patch.object(rom_patches, "atomic_write_bytes", side_effect=OSError("disk full")):
            with self.assertRaises(PatchError) as raised:
                rom_patches.plan_launch(self.hack, self.base, self.core, self.runtime)
        self.assertEqual(raised.exception.key, rom_patches.ERROR_TOO_LARGE)

    def test_clearing_the_launch_folder(self):
        rom_patches.clear_launch_dir(self.runtime)  # nothing there yet
        folder = rom_patches.launch_dir(self.runtime)
        folder.mkdir(parents=True)
        (folder / "a.sfc").write_bytes(b"")
        with patch.object(Path, "unlink", side_effect=OSError("busy")):
            rom_patches.clear_launch_dir(self.runtime)
        self.assertTrue((folder / "a.sfc").exists())
        rom_patches.clear_launch_dir(self.runtime)
        self.assertFalse((folder / "a.sfc").exists())


# A made-up SNES ROM, and the same dump with a copier header in front.
GAME = bytes(range(256)) * 4
HEADERED = bytes(512) + GAME


class CopierHeaderTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.base = self.tmp / "Game.smc"
        self.base.write_bytes(HEADERED)
        self.target = b"Z" + GAME[1:]

    def tearDown(self):
        self._tmp.cleanup()

    def _patch(self, name, data):
        path = self.tmp / name
        path.write_bytes(data)
        return path

    def test_what_has_a_copier_header(self):
        self.assertTrue(rom_patches.has_copier_header(1536, ".SMC"))
        self.assertTrue(rom_patches.has_copier_header(512, ".fig"))
        self.assertFalse(rom_patches.has_copier_header(1024, ".sfc"))
        self.assertFalse(rom_patches.has_copier_header(1536, ".gba"))

    def test_a_bps_or_ups_for_the_rom_without_its_header(self):
        for name, data in (
            ("Hack.bps", bps(GAME, self.target, [("tr", b"Z"), ("sr", len(GAME) - 1)])),
            ("Hack.ups", ups(GAME, self.target)),
        ):
            with self.subTest(name):
                hack = self._patch(name, data)
                self.assertTrue(rom_patches.fits_base(hack, self.base))
                self.assertTrue(rom_patches.strips_header(hack, self.base))
                self.assertEqual(rom_patches.patched_bytes(hack, self.base), self.target)

    def test_a_bps_for_the_headered_rom_keeps_the_header(self):
        target = HEADERED[:-1] + b"Z"
        hack = self._patch("Hack.bps", bps(HEADERED, target, [("sr", len(HEADERED) - 1), ("tr", b"Z")]))
        self.assertFalse(rom_patches.strips_header(hack, self.base))
        self.assertEqual(rom_patches.patched_bytes(hack, self.base), target)

    def test_a_broken_or_foreign_bps_strips_nothing(self):
        other = bps(b"x" * 1024, b"y" * 1024, [("tr", b"y" * 1024)])
        for data in (b"BPS1", other, other[:-1] + b"\0", b"BPS1" + b"\xff" * 20):
            with self.subTest(data=data[:8]):
                self.assertEqual(
                    rom_patches.prepare_source(HEADERED, ".smc", data, "bps"), (HEADERED, False)
                )

    def test_an_ips_goes_on_the_rom_without_its_header_unless_named_headered(self):
        records = ips([(0, b"Z")])
        source, stripped = rom_patches.prepare_source(HEADERED, ".smc", records, "ips", "Hack.ips")
        self.assertEqual((source, stripped), (GAME, True))
        hack = self._patch("Hack (Unheadered).ips", records)
        self.assertEqual(rom_patches.patched_bytes(hack, self.base), self.target)
        kept = self._patch("Hack (Headered).ips", records)
        self.assertFalse(rom_patches.strips_header(kept, self.base))
        self.assertEqual(rom_patches.patched_bytes(kept, self.base), b"Z" + HEADERED[1:])
        # A ROM with no header is left as it is.
        self.assertEqual(rom_patches.prepare_source(GAME, ".smc", records, "ips"), (GAME, False))

    def test_xdelta_and_unreadable_files_strip_nothing(self):
        self.assertEqual(rom_patches.prepare_source(HEADERED, ".smc", b"", "xdelta"), (HEADERED, False))
        self.assertFalse(rom_patches.strips_header(self._patch("Hack.xdelta", b"x"), self.base))
        hack = self._patch("Hack.ips", ips([(0, b"Z")]))
        self.assertFalse(rom_patches.strips_header(hack, self.tmp / "Gone.smc"))
        self.assertFalse(rom_patches.strips_header(self.tmp / "Gone.ips", self.base))
        plain = self.tmp / "Plain.sfc"
        plain.write_bytes(GAME)
        self.assertFalse(rom_patches.strips_header(hack, plain))
        broken = self.tmp / "Broken.zip"
        broken.write_bytes(b"not a zip")
        self.assertFalse(rom_patches.strips_header(hack, broken, (".smc",)))

    def test_matching_without_the_header(self):
        requirement = rom_patches.SourceRequirement(len(GAME), format(zlib.crc32(GAME), "08X"))
        exact = self.tmp / "Exact.sfc"
        exact.write_bytes(GAME)
        not_snes = self.tmp / "Game.gba"
        not_snes.write_bytes(HEADERED)
        archive = self.tmp / "Zipped.zip"
        with zipfile.ZipFile(archive, "w") as handle:
            handle.writestr("Game.smc", HEADERED)
        broken = self.tmp / "Broken.zip"
        broken.write_bytes(b"not a zip")
        wrong = self.tmp / "Wrong.smc"
        wrong.write_bytes(bytes(512) + b"w" * 1024)
        ext = (".smc",)
        find = rom_patches.match_by_checksum
        self.assertEqual(find(requirement, [rom(self.base), rom(exact)], ext)["path"], str(exact),
                         "a ROM that matches as it is comes first")
        self.assertEqual(find(requirement, [rom(not_snes), rom(wrong), rom(self.base)], ext)["path"],
                         str(self.base))
        self.assertEqual(find(requirement, [rom(broken), rom(archive)], ext)["path"], str(archive))
        self.assertIsNone(find(requirement, [rom(not_snes), rom(wrong), rom(broken)], ext))

    def test_a_memory_core_gets_a_copy_without_the_header(self):
        core = self.tmp / "snes9x_libretro.so"
        core.write_bytes(b"")
        core.with_suffix(".info").write_text('needs_fullpath = "false"\n', encoding="utf-8")
        runtime = self.tmp / "runtime"
        hack = self._patch("Hack.ips", ips([(0, b"Z")]))
        plan = rom_patches.plan_launch(hack, self.base, core, runtime)
        self.assertEqual(plan.args, [], "RetroArch would patch the header too")
        self.assertEqual(plan.content.name, "Hack.ips.smc")
        self.assertEqual(plan.content.read_bytes(), self.target)
        self.assertEqual(self.base.read_bytes(), HEADERED, "the ROM itself is never changed")
        kept = self._patch("Hack (Headered).ips", ips([(0, b"Z")]))
        plan = rom_patches.plan_launch(kept, self.base, core, runtime)
        self.assertEqual(plan.args, ["--ips", str(kept)])


if __name__ == "__main__":
    unittest.main()
