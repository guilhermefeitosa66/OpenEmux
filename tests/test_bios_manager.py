import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from openemux.core.bios_catalog import get_required_for_core
from openemux.core.bios_manager import (
    _entry_label,
    find_missing_required_for_core,
    get_console_bios_dir,
    scan_console_bios_status,
)


class _DummyConfig:
    def __init__(self, roms_path):
        self.roms_path = Path(roms_path)

    def get_console_bios_dir(self, console):
        return self.roms_path / console / "bios"

    def get_roms_path(self):
        return self.roms_path


class BiosManagerTests(unittest.TestCase):
    def test_scan_console_status_reports_present_and_missing(self):
        with TemporaryDirectory() as tmp_dir:
            cfg = _DummyConfig(tmp_dir)
            bios_dir = cfg.get_console_bios_dir("PS")
            bios_dir.mkdir(parents=True, exist_ok=True)
            (bios_dir / "scph5501.bin").write_bytes(b"bios")

            status = scan_console_bios_status(cfg, "PS")

        self.assertTrue(status["has_entries"])
        required_entries = status["required"]
        self.assertTrue(any(entry["present"] for entry in required_entries))

    def test_missing_required_for_core_handles_any_of(self):
        with TemporaryDirectory() as tmp_dir:
            cfg = _DummyConfig(tmp_dir)
            bios_dir = cfg.get_console_bios_dir("PS")
            bios_dir.mkdir(parents=True, exist_ok=True)

            missing = find_missing_required_for_core(cfg, "PS", "mednafen_psx_libretro.so")
            self.assertTrue(missing)

            (bios_dir / "scph5501.bin").write_bytes(b"bios")
            missing_after = find_missing_required_for_core(cfg, "PS", "mednafen_psx_libretro.so")
            self.assertEqual(missing_after, [])

    def test_a_look_at_the_missing_files_creates_no_folder(self):
        # Issue 911: the sidebar checks every console at start-up. Issue
        # 1147: neither does the pre-launch check; the folder is made when
        # the first BIOS file is imported, or by "Show folder".
        with TemporaryDirectory() as tmp_dir:
            cfg = _DummyConfig(tmp_dir)
            missing = find_missing_required_for_core(
                cfg, "PS", "mednafen_psx_libretro.so", ensure_dir=False
            )
            self.assertTrue(missing)
            self.assertFalse(cfg.get_console_bios_dir("PS").exists())
            find_missing_required_for_core(cfg, "PS", "mednafen_psx_libretro.so")
            self.assertFalse(cfg.get_console_bios_dir("PS").exists())
            scan_console_bios_status(cfg, "PS")
            self.assertFalse(cfg.get_console_bios_dir("PS").exists())

    def test_required_mapping_exists_for_known_core(self):
        required = get_required_for_core("SATURN", "kronos_libretro.so")
        self.assertTrue(required)


class ArcadeBiosSetsTests(unittest.TestCase):
    """FinalBurn Neo's BIOS sets count next to the games too (issue 1142)."""

    def test_a_bios_set_is_found_in_the_bios_folder_or_beside_the_games(self):
        with TemporaryDirectory() as tmp_dir:
            cfg = _DummyConfig(tmp_dir)
            bios_dir = cfg.get_console_bios_dir("ARCADE")
            bios_dir.mkdir(parents=True)
            (bios_dir / "pgm.zip").write_bytes(b"pgm")
            (bios_dir.parent / "neogeo.zip").write_bytes(b"neogeo")

            status = scan_console_bios_status(cfg, "ARCADE")

        present = {entry["label"] for entry in status["optional"] if entry["present"]}
        self.assertEqual(present, {"pgm.zip", "neogeo.zip"})
        self.assertEqual(status["required"], [])
        self.assertEqual(len(status["optional"]), 20)

    def test_a_bios_set_beside_the_games_of_another_arcade_folder_counts(self):
        from openemux.core import library_layout

        with TemporaryDirectory() as tmp_dir:
            cfg = _DummyConfig(tmp_dir)
            (Path(tmp_dir) / "ARCADE").mkdir()
            (Path(tmp_dir) / "fbneo").mkdir()
            (Path(tmp_dir) / "fbneo" / "neogeo.zip").write_bytes(b"neogeo")
            library_layout.forget()
            self.addCleanup(library_layout.forget)
            status = scan_console_bios_status(cfg, "ARCADE")

        present = {entry["label"] for entry in status["optional"] if entry["present"]}
        self.assertEqual(present, {"neogeo.zip"})


class HowARequirementIsLabelledTests(unittest.TestCase):
    """The label is what the BIOS page shows for one requirement."""

    def test_a_single_file_is_named_by_its_filename(self):
        self.assertEqual(_entry_label({"file": "scph5501.bin"}), "scph5501.bin")

    def test_a_choice_of_files_is_spelled_as_alternatives(self):
        self.assertEqual(
            _entry_label({"any_of": ["bios7.bin", "biosnds7.rom"]}),
            "bios7.bin | biosnds7.rom",
        )

    def test_an_entry_that_names_nothing_has_no_label(self):
        self.assertEqual(_entry_label({}), "")
        self.assertEqual(_entry_label({"any_of": []}), "")


if __name__ == "__main__":
    unittest.main()



class SubfolderTests(unittest.TestCase):
    """Issue 1141: the Dreamcast's BIOS lives in its BIOS folder's dc/."""

    def test_the_dreamcast_bios_dir_is_the_subfolder_flycast_reads(self):
        cfg = _DummyConfig("/roms")
        self.assertEqual(get_console_bios_dir(cfg, "DC"), Path("/roms/DC/bios/dc"))
        self.assertEqual(get_console_bios_dir(cfg, "PS"), Path("/roms/PS/bios"))

    def test_a_bios_in_the_subfolder_is_found(self):
        with TemporaryDirectory() as tmp_dir:
            cfg = _DummyConfig(tmp_dir)
            files = cfg.get_console_bios_dir("DC") / "dc"
            files.mkdir(parents=True)
            (files / "dc_boot.bin").write_bytes(b"bios")

            status = scan_console_bios_status(cfg, "DC")

        self.assertEqual(status["bios_dir"], files)
        self.assertEqual(status["required"], [])
        self.assertTrue(status["optional"][0]["present"])
