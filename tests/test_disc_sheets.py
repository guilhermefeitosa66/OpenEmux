import tempfile
import unittest
from pathlib import Path

from openemux.core.disc_sheets import (
    SHEET_EXTENSIONS,
    cue_references,
    folder_listed_files,
    gdi_references,
    is_sheet,
    m3u_entries,
    same_file_key,
    sheet_references,
)


class DiscSheetTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _write(self, name, text):
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_a_cue_lists_quoted_and_bare_file_names_in_order(self):
        cue = self._write(
            "Game.cue",
            'FILE "Game (Track 1).bin" BINARY\n  TRACK 01 MODE2/2352\n'
            "file track2.bin BINARY\nFILE \"  \" BINARY\nREM nothing\n",
        )
        self.assertEqual(cue_references(cue), ["Game (Track 1).bin", "track2.bin"])

    def test_a_gdi_lists_its_track_files(self):
        gdi = self._write(
            "Game.gdi",
            '3\n1 0 4 2352 track01.bin 0\n2 756 0 2352 "track 02.raw" 0\n'
            "3 45000 4 2352 track03.bin 0\nbroken \"line\n\n",
        )
        self.assertEqual(gdi_references(gdi), ["track01.bin", "track 02.raw", "track03.bin"])

    def test_a_gdi_name_with_an_apostrophe_is_read(self):
        gdi = self._write("Game.gdi", "1\n1 0 4 2352 Tom's.raw 0\n")
        self.assertEqual(gdi_references(gdi), ["Tom's.raw"])

    def test_a_folder_lists_what_its_sheets_name(self):
        self._write("Game.gdi", "1\n1 0 4 2352 track01.bin 0\n")
        self._write("Game.cue", 'FILE "Game.bin" BINARY\n')
        (self.root / "folder.cue").mkdir()
        self.assertEqual(
            folder_listed_files(self.root),
            {same_file_key(self.root / "track01.bin"), same_file_key(self.root / "Game.bin")},
        )
        self.assertEqual(folder_listed_files(self.root / "nowhere"), set())

    def test_an_m3u_lists_its_discs_without_comments(self):
        m3u = self._write("Game.m3u", "#EXTM3U\nGame (Disc 1).cue\n\n  Game (Disc 2).cue  \n")
        self.assertEqual(m3u_entries(m3u), ["Game (Disc 1).cue", "Game (Disc 2).cue"])

    def test_an_unreadable_sheet_lists_nothing(self):
        missing = self.root / "gone"
        for reader in (cue_references, gdi_references, m3u_entries):
            self.assertIsNone(reader(missing.with_suffix(".cue")))

    def test_sheet_references_picks_the_reader_by_extension(self):
        cue = self._write("Game.CUE", 'FILE "a.bin" BINARY\n')
        self.assertEqual(sheet_references(cue), ["a.bin"])
        self.assertIsNone(sheet_references(self._write("Game.bin", "x")))

    def test_is_sheet(self):
        self.assertEqual(set(SHEET_EXTENSIONS), {".cue", ".gdi", ".m3u"})
        self.assertTrue(is_sheet(Path("a.Cue")))
        self.assertFalse(is_sheet(Path("a.bin")))

    def test_same_file_key_ignores_spelling(self):
        self.assertEqual(same_file_key(Path("/a/b/../b/c.bin")), same_file_key("/a/b/c.bin"))


if __name__ == "__main__":
    unittest.main()
