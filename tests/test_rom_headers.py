"""Dump headers and N64 byte order, by signature (issue 1211)."""

import unittest

from openemux.core import rom_headers


class HeaderSizeTests(unittest.TestCase):
    def test_signature_headers(self):
        cases = [
            ("FC", b"NES\x1a" + bytes(12), 16),
            ("FDS", b"FDS\x1a" + bytes(12), 16),
            ("LYNX", b"LYNX" + bytes(12), 64),
            ("A7800", b"\x01ATARI7800" + bytes(6), 128),
        ]
        for system, head, size in cases:
            with self.subTest(system=system):
                self.assertEqual(rom_headers.header_size(system, head, 4096, ".x"), size)

    def test_no_signature_no_header(self):
        self.assertEqual(rom_headers.header_size("FC", bytes(16), 40960, ".nes"), 0)

    def test_a_signature_on_another_console_is_ignored(self):
        self.assertEqual(rom_headers.header_size("GB", b"NES\x1a" + bytes(12), 4096, ".gb"), 0)

    def test_a_file_no_bigger_than_its_header_has_none(self):
        self.assertEqual(rom_headers.header_size("FC", b"NES\x1a" + bytes(12), 16, ".nes"), 0)

    def test_snes_copier_header_by_size_and_extension(self):
        self.assertEqual(rom_headers.header_size("SFC", bytes(16), 512 * 1024 + 512, ".SMC"), 512)
        self.assertEqual(rom_headers.header_size("SFC", bytes(16), 512 * 1024, ".smc"), 0)
        self.assertEqual(rom_headers.header_size("SFC", bytes(16), 512 * 1024 + 512, ".bin"), 0)

    def test_has_copier_header(self):
        self.assertTrue(rom_headers.has_copier_header(1536, ".fig"))
        self.assertFalse(rom_headers.has_copier_header(1024, ".fig"))


class N64OrderTests(unittest.TestCase):
    def test_orders(self):
        self.assertEqual(rom_headers.n64_order("N64", rom_headers.N64_BIG_ENDIAN), rom_headers.Z64)
        self.assertEqual(rom_headers.n64_order("N64", rom_headers.N64_BYTE_SWAPPED), rom_headers.V64)
        self.assertEqual(rom_headers.n64_order("N64", rom_headers.N64_LITTLE_ENDIAN), rom_headers.N64)
        self.assertIsNone(rom_headers.n64_order("N64", b"\x00\x00\x00\x00"))
        self.assertIsNone(rom_headers.n64_order("SFC", rom_headers.N64_BIG_ENDIAN))

    def test_to_big_endian(self):
        big = b"\x80\x37\x12\x40\x01\x02\x03\x04"
        self.assertEqual(rom_headers.to_big_endian(b"\x37\x80\x40\x12\x02\x01\x04\x03", rom_headers.V64), big)
        self.assertEqual(rom_headers.to_big_endian(b"\x40\x12\x37\x80\x04\x03\x02\x01", rom_headers.N64), big)
        self.assertEqual(rom_headers.to_big_endian(big, rom_headers.Z64), big)
        self.assertEqual(rom_headers.to_big_endian(big, None), big)

    def test_a_trailing_part_word_is_left_alone(self):
        self.assertEqual(
            rom_headers.to_big_endian(b"\x37\x80\x40\x12\xaa\xbb", rom_headers.V64),
            b"\x80\x37\x12\x40\xaa\xbb",
        )


if __name__ == "__main__":
    unittest.main()
