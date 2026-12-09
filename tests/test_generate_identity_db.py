"""The dump-list generator (issue 1211): tools/generate_identity_db.py.

Loaded by file path -- tools/ is not a package -- and run against tiny DAT
files written here, so no real DAT is ever needed or downloaded.
"""

import importlib.util
import sqlite3
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from openemux.core import identity

_TOOL = Path(__file__).parent.parent / "tools" / "generate_identity_db.py"
_spec = importlib.util.spec_from_file_location("generate_identity_db", _TOOL)
generate_identity_db = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(generate_identity_db)

NO_INTRO = """<?xml version="1.0"?>
<datafile>
  <header>
    <name>Nintendo - Nintendo Entertainment System (Headerless) (Parent-Clone)</name>
    <version>20261201-000000</version>
    <homepage>No-Intro</homepage>
  </header>
  <game name="Super Mario Bros. (World) (Rev 1)">
    <rom name="Super Mario Bros. (World) (Rev 1).nes" size="40960" crc="3337ec46" sha1="ea343f4e445a9050d4b4fbac2c77d0693b1d0922"/>
  </game>
  <game name="Zelda (USA, Europe) (En,Fr,De)">
    <rom name="Zelda.nes" size="131072" crc="aabbccdd"/>
  </game>
  <game name="No Size (USA)"><rom name="x.nes" crc="11111111"/></game>
  <game name="No Crc (USA)"><rom name="x.nes" size="10"/></game>
  <game name="Nothing (USA)"></game>
</datafile>
"""

REDUMP = """<?xml version="1.0"?>
<datafile>
  <header>
    <name>Sony - PlayStation</name>
    <version>2026-12-01</version>
    <homepage>redump.info</homepage>
  </header>
  <game name="Game (Europe) (Disc 1)">
    <rom name="Game (Europe) (Disc 1).cue" size="100" crc="00000000"/>
    <rom name="Game (Europe) (Disc 1) (Track 1).bin" size="7056" crc="01020304" sha1="aa"/>
    <rom name="Game (Europe) (Disc 1) (Track 2).bin" size="4704" crc="05060708" sha1="bb"/>
  </game>
</datafile>
"""

ALIAS = """<?xml version="1.0"?>
<datafile>
  <header><name>Sega - Mega CD &amp; Sega CD</name><url>http://redump.info</url></header>
  <machine name="Sonic CD (USA)"><rom name="t.bin" size="9" crc="99999999"/></machine>
</datafile>
"""


class GenerateTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.dats = self.tmp / "dats"
        self.dats.mkdir()
        (self.dats / "nes.dat").write_text(NO_INTRO)
        (self.dats / "psx.xml").write_text(REDUMP)
        (self.dats / "segacd.dat").write_text(ALIAS)
        (self.dats / "unknown.dat").write_text(
            '<datafile><header><name>Commodore - Amiga</name></header></datafile>'
        )
        (self.dats / "noheader.dat").write_text("<datafile></datafile>")
        (self.dats / "broken.dat").write_text("<datafile>")
        (self.dats / "readme.txt").write_text("ignored")

    def build(self, name="identity.db.zip"):
        out = self.tmp / name
        count = generate_identity_db.build(self.dats, out)
        return out, count

    def rows(self, out):
        db = self.tmp / "read.db"
        with zipfile.ZipFile(out) as archive:
            db.write_bytes(archive.read(identity.DB_FILENAME))
        conn = sqlite3.connect(db)
        try:
            dumps = conn.execute(
                "SELECT system, name, game_key, region, languages, revision, source, tracks FROM dumps ORDER BY id"
            ).fetchall()
            files = conn.execute("SELECT dump_id, size, crc32, sha1 FROM files ORDER BY rowid").fetchall()
            meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
        finally:
            conn.close()
        return dumps, files, meta

    def test_builds_the_list(self):
        out, count = self.build()
        self.assertEqual(count, 4)
        dumps, files, meta = self.rows(out)
        self.assertEqual(
            dumps,
            [
                ("FC", "Super Mario Bros. (World) (Rev 1)", "super mario bros.", "World", "", "Rev 1", "no-intro", 1),
                ("FC", "Zelda (USA, Europe) (En,Fr,De)", "zelda", "USA, Europe", "En, Fr, De", "", "no-intro", 1),
                ("MCD", "Sonic CD (USA)", "sonic cd", "USA", "", "", "redump", 1),
                ("PS", "Game (Europe) (Disc 1)", "game", "Europe", "", "", "redump", 2),
            ],
        )
        self.assertEqual(files[0], (1, 40960, "3337EC46", "EA343F4E445A9050D4B4FBAC2C77D0693B1D0922"))
        self.assertEqual(files[1], (2, 131072, "AABBCCDD", None))
        # The disc's sheet is left out; its two tracks are in.
        self.assertEqual([row[1] for row in files if row[0] == 4], [4704, 7056])
        self.assertEqual(meta["format"], identity.FORMAT_VERSION)
        self.assertEqual(len(meta["version"]), 16)
        self.assertIn("Sony - PlayStation 2026-12-01", meta["dats"])

    def test_the_app_reads_it(self):
        out, _count = self.build()
        index = identity.IdentityIndex(self.tmp / "x" / identity.DB_FILENAME, shipped_zip=out)
        self.assertEqual(index.describe(1).name, "Super Mario Bros. (World) (Rev 1)")

    def test_reproducible(self):
        first, _ = self.build("a.zip")
        second, _ = self.build("b.zip")
        self.assertEqual(first.read_bytes(), second.read_bytes())

    def test_refuses_an_empty_folder(self):
        empty = self.tmp / "empty"
        empty.mkdir()
        with self.assertRaises(SystemExit):
            generate_identity_db.build(empty, self.tmp / "out.zip")
        self.assertFalse((self.tmp / "out.zip").exists())

    def test_command_line(self):
        out = self.tmp / "cli.zip"
        # The tool sets up its own log handler; the suite's root logger stays as it is.
        with patch.object(generate_identity_db.logging, "basicConfig") as configure:
            self.assertEqual(generate_identity_db.main(["--dats", str(self.dats), "--output", str(out)]), 0)
        configure.assert_called_once()
        self.assertTrue(out.exists())

    def test_system_names(self):
        known = generate_identity_db.system_ids()
        self.assertEqual(generate_identity_db.system_for("Sony - PlayStation", known), "PS")
        self.assertEqual(
            generate_identity_db.system_for("Nintendo - Family Computer Disk System (FDS)", known), "FDS"
        )
        self.assertIsNone(generate_identity_db.system_for("", known))

    def test_the_variant_hasher_matches(self):
        """Each console's DAT variant is the one whose checksums the app computes."""
        known = generate_identity_db.system_ids()
        system_for = generate_identity_db.system_for
        expected = {
            "Atari - Atari 2600": "A2600",
            "Atari - Atari 5200": "A5200",
            "Atari - Atari 7800 (BIN)": "A7800",
            "Atari - Atari Lynx (LYX)": "LYNX",
            "Nintendo - Family Computer Disk System (FDS)": "FDS",
            "Nintendo - Nintendo Entertainment System (Headerless)": "FC",
            "SNK - NeoGeo Pocket": "NGP",
            "SNK - NeoGeo Pocket Color": "NGP",
            "Nintendo - Nintendo 64 (BigEndian)": "N64",
            "Nintendo - Nintendo DS (Decrypted)": "NDS",
            "Magnavox - Odyssey 2": "O2",
            "Sega - SG-1000 - SC-3000": "SG1000",
            "NEC - PC Engine - TurboGrafx-16": "PCE",
            "Sega - Mega CD & Sega CD": "MCD",
            "NEC - PC Engine CD & TurboGrafx CD": "PCECD",
            "Bandai - WonderSwan Color": "WS",
        }
        for name, system in expected.items():
            with self.subTest(name=name):
                self.assertEqual(system_for(name, known), system)
        # The other variants would list every game twice, or not match at all.
        for name in (
            "Atari - Atari 7800 (A78)",
            "Atari - Atari Lynx (LNX)",
            "Atari - Atari Lynx (BLL)",
            "Nintendo - Family Computer Disk System (QD)",
            "Nintendo - Nintendo Entertainment System (Headered)",
            "Nintendo - Nintendo 64 (ByteSwapped)",
            "Nintendo - Nintendo DS (Encrypted)",
            "Nintendo - Game Boy Advance (Video)",
            "Non-Redump - Sony - PlayStation",
        ):
            with self.subTest(name=name):
                self.assertIsNone(system_for(name, known))

    def test_neutral_notes_are_dropped(self):
        known = generate_identity_db.system_ids()
        system_for = generate_identity_db.system_for
        self.assertEqual(system_for("Nintendo - Game Boy (Parent-Clone)", known), "GB")
        self.assertEqual(system_for("Nintendo - Game Boy (20261207-131801)", known), "GB")
        self.assertEqual(system_for("Nintendo - Game Boy (Parent-Clone) (20261207)", known), "GB")
        self.assertIsNone(system_for("Nintendo - Game Boy (Parent-Clone) (Video)", known))

    def test_counts_every_console(self):
        counts = generate_identity_db.per_system([("GB", "A", "No-Intro", [])] * 2)
        self.assertEqual(counts["GB"], 2)
        self.assertEqual(counts["N64"], 0)
        self.assertNotIn("ARCADE", counts)

    def test_every_console_refuses_a_gap(self):
        out = self.tmp / "gap.zip"
        with self.assertRaises(SystemExit) as caught:
            generate_identity_db.build(self.dats, out, every_console=True)
        self.assertIn("no dumps for", str(caught.exception))
        self.assertFalse(out.exists())

    def test_every_console_builds_when_all_have_dumps(self):
        out = self.tmp / "full.zip"
        full = {system: 1 for system in generate_identity_db.per_system([])}
        with patch.object(generate_identity_db, "per_system", return_value=full):
            self.assertGreater(generate_identity_db.build(self.dats, out, every_console=True), 0)
        self.assertTrue(out.exists())


if __name__ == "__main__":
    unittest.main()
