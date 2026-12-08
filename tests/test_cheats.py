"""Cheats per game (issue 1042): the .cht format, the store, the launch."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from openemux.core import cheats
from openemux.core.cheats import (
    CheatFileError,
    CheatStore,
    clean_cheats,
    code_formats,
    format_cht,
    launch_overrides,
    make_cheat,
    parse_cht,
    read_cht,
    split_codes,
    write_cht,
)


class SplittingCodesTests(unittest.TestCase):
    def test_lines_and_plus_signs_both_separate_codes(self):
        self.assertEqual(split_codes("AAAA-BBBB\nCCCC + DDDD\r\n\n  "), ["AAAA-BBBB", "CCCC", "DDDD"])

    def test_anything_but_text_is_no_code(self):
        self.assertEqual(split_codes(None), [])
        self.assertEqual(split_codes(12), [])

    def test_codes_are_capped_in_number_and_length(self):
        too_long = "X" * (cheats.MAX_CODE_LENGTH + 5)
        codes = split_codes("\n".join([too_long] * (cheats.MAX_CODES_PER_CHEAT + 5)))
        self.assertEqual(len(codes), cheats.MAX_CODES_PER_CHEAT)
        self.assertEqual(len(codes[0]), cheats.MAX_CODE_LENGTH)


class MakingACheatTests(unittest.TestCase):
    def test_double_quotes_cannot_end_the_value_early(self):
        cheat = make_cheat('Say "hi"', ['7E0DBE"05'])
        self.assertEqual(cheat["name"], "Say 'hi'")
        self.assertEqual(cheat["codes"], ["7E0DBE'05"])

    def test_a_list_of_codes_keeps_only_the_text_ones(self):
        cheat = make_cheat("x", ["A", None, 3, "B+C"], enabled=False)
        self.assertEqual(cheat, {"name": "x", "codes": ["A", "B", "C"], "enabled": False})

    def test_no_name_and_no_codes_are_empty(self):
        self.assertEqual(make_cheat(None, None), {"name": "", "codes": [], "enabled": True})
        self.assertEqual(make_cheat(5, "A")["name"], "5")


class CleaningCheatsTests(unittest.TestCase):
    def test_only_dicts_with_a_code_survive(self):
        raw = [
            {"name": "a", "codes": ["X"], "enabled": True},
            {"name": "b", "codes": []},
            "junk",
            {"name": "c", "codes": "Y", "enabled": "yes"},
        ]
        self.assertEqual(
            clean_cheats(raw),
            [
                {"name": "a", "codes": ["X"], "enabled": True},
                {"name": "c", "codes": ["Y"], "enabled": False},
            ],
        )

    def test_anything_but_a_list_is_no_cheats(self):
        self.assertEqual(clean_cheats({"a": 1}), [])

    def test_a_game_keeps_at_most_the_cap(self):
        raw = [{"name": str(i), "codes": ["X"]} for i in range(cheats.MAX_CHEATS_PER_GAME + 5)]
        self.assertEqual(len(clean_cheats(raw)), cheats.MAX_CHEATS_PER_GAME)


class CodeFormatsTests(unittest.TestCase):
    def test_a_known_console_names_its_formats(self):
        self.assertIn("Game Genie", code_formats("SFC"))
        self.assertIn("GameShark", code_formats("PS"))

    def test_an_alias_resolves(self):
        self.assertEqual(code_formats("SNES"), code_formats("SFC"))

    def test_an_unknown_console_has_none(self):
        self.assertEqual(code_formats("VECTREX"), ())
        self.assertEqual(code_formats("nope"), ())


CHT = """\
# exported by RetroArch
cheats = 4

cheat0_desc = "Infinite lives"
cheat0_code = "7E0DBE05"
cheat0_enable = true

cheat1_desc = "Max money"
cheat1_code = "C9AF-ECE8+DDAF-E4E8"
cheat1_enable = false

cheat2_desc = "Memory search"
cheat2_address = "1234"
cheat2_handler = "1"

cheat3_code = RAW01  # unquoted, with a comment
cheat3_enable = 1
not a key line
"""


class ParsingTests(unittest.TestCase):
    def test_a_retroarch_file_reads_back_in_order(self):
        parsed, skipped = parse_cht(CHT)
        self.assertEqual(skipped, 1)
        self.assertEqual(
            parsed,
            [
                {"name": "Infinite lives", "codes": ["7E0DBE05"], "enabled": True},
                {"name": "Max money", "codes": ["C9AF-ECE8", "DDAF-E4E8"], "enabled": False},
                {"name": "Cheat 4", "codes": ["RAW01"], "enabled": True},
            ],
        )

    def test_a_quoted_value_may_carry_a_comment(self):
        parsed, _ = parse_cht('cheat0_code = "7E0DBE09" # lives\n')
        self.assertEqual(parsed[0]["codes"], ["7E0DBE09"])

    def test_entries_past_the_stated_count_are_left_out(self):
        text = 'cheats = 1\ncheat0_code = "A"\ncheat1_code = "B"\n'
        self.assertEqual([c["codes"] for c in parse_cht(text)[0]], [["A"]])

    def test_a_count_that_is_not_a_number_is_ignored(self):
        text = 'cheats = many\ncheat0_code = "A"\ncheat1_code = "B"\n'
        self.assertEqual(len(parse_cht(text)[0]), 2)

    def test_nothing_reads_as_nothing(self):
        self.assertEqual(parse_cht(""), ([], 0))
        self.assertEqual(parse_cht(None), ([], 0))

    def test_formatting_round_trips(self):
        parsed, _ = parse_cht(CHT)
        self.assertEqual(parse_cht(format_cht(parsed)), (parsed, 0))

    def test_the_format_is_retroarchs(self):
        text = format_cht([make_cheat("A", ["X", "Y"], False)])
        self.assertIn("cheats = 1", text)
        self.assertIn('cheat0_desc = "A"', text)
        self.assertIn('cheat0_code = "X+Y"', text)
        self.assertIn("cheat0_enable = false", text)


class FilesTests(unittest.TestCase):
    def test_write_then_read(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "game.cht"
            write_cht(path, [make_cheat("A", "X")])
            self.assertEqual(read_cht(path), ([make_cheat("A", "X")], 0))

    def test_a_missing_or_binary_file_is_an_error(self):
        with TemporaryDirectory() as tmp:
            with self.assertRaises(CheatFileError):
                read_cht(Path(tmp) / "missing.cht")
            binary = Path(tmp) / "bad.cht"
            binary.write_bytes(b"\xff\xfe\xfa")
            with self.assertRaises(CheatFileError):
                read_cht(binary)

    def test_a_write_that_fails_is_an_error(self):
        with mock.patch("openemux.core.cheats.atomic_write_text", side_effect=OSError("ro")):
            with self.assertRaises(CheatFileError):
                write_cht("/nowhere/x.cht", [])


class StoreTests(unittest.TestCase):
    def setUp(self):
        self._dir = TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.file = Path(self._dir.name) / "cheats.json"

    def test_a_new_store_is_empty(self):
        store = CheatStore(self.file)
        self.assertEqual(store.get("/r/a.sfc"), [])
        self.assertEqual(store.counts("/r/a.sfc"), (0, 0))

    def test_cheats_persist_in_order(self):
        store = CheatStore(self.file)
        store.set("/r/a.sfc", [make_cheat("b", "2", False), make_cheat("a", "1")])
        again = CheatStore(self.file)
        self.assertEqual([c["name"] for c in again.get("/r/a.sfc")], ["b", "a"])
        self.assertEqual(again.counts("/r/a.sfc"), (2, 1))
        self.assertEqual([c["name"] for c in again.enabled("/r/a.sfc")], ["a"])

    def test_get_returns_copies(self):
        store = CheatStore(self.file)
        store.set("/r/a.sfc", [make_cheat("a", "1")])
        store.get("/r/a.sfc")[0]["codes"].append("2")
        self.assertEqual(store.get("/r/a.sfc")[0]["codes"], ["1"])

    def test_the_same_list_again_writes_nothing(self):
        store = CheatStore(self.file)
        store.set("/r/a.sfc", [make_cheat("a", "1")])
        with mock.patch.object(store, "save") as save:
            store.set("/r/a.sfc", [make_cheat("a", "1")])
            store.set("/r/other.sfc", [])
        save.assert_not_called()

    def test_an_empty_list_removes_the_game(self):
        store = CheatStore(self.file)
        store.set("/r/a.sfc", [make_cheat("a", "1")])
        store.set("/r/a.sfc", [])
        self.assertEqual(json.loads(self.file.read_text()), {})

    def test_repath_and_forget(self):
        store = CheatStore(self.file)
        store.set("/r/a.sfc", [make_cheat("a", "1")])
        store.repath("/r/a.sfc", "/r/b.sfc")
        store.repath("/r/none.sfc", "/r/c.sfc")
        self.assertEqual(store.get("/r/a.sfc"), [])
        self.assertEqual(len(CheatStore(self.file).get("/r/b.sfc")), 1)
        store.forget("/r/b.sfc")
        store.forget("/r/b.sfc")
        self.assertEqual(CheatStore(self.file).get("/r/b.sfc"), [])

    def test_a_corrupt_file_is_kept_aside(self):
        self.file.write_text("{not json", encoding="utf-8")
        with mock.patch("openemux.core.cheats.quarantine_state_file") as quarantine:
            store = CheatStore(self.file)
        quarantine.assert_called_once()
        self.assertEqual(store.get("/r/a.sfc"), [])

    def test_a_file_that_is_not_an_object_is_kept_aside(self):
        self.file.write_text("[]", encoding="utf-8")
        with mock.patch("openemux.core.cheats.quarantine_state_file") as quarantine:
            CheatStore(self.file)
        quarantine.assert_called_once()

    def test_entries_with_nothing_valid_are_dropped_on_load(self):
        self.file.write_text(json.dumps({"/r/a.sfc": [{"name": "x"}], "/r/b.sfc": [{"codes": ["1"]}]}))
        store = CheatStore(self.file)
        self.assertEqual(store.get("/r/a.sfc"), [])
        self.assertEqual(store.counts("/r/b.sfc"), (1, 1))

    def test_a_save_that_fails_is_only_logged(self):
        store = CheatStore(self.file)
        with mock.patch("openemux.core.cheats.atomic_write_text", side_effect=OSError("full")):
            with self.assertLogs("openemux.core.cheats", "WARNING"):
                store.set("/r/a.sfc", [make_cheat("a", "1")])


class LaunchTests(unittest.TestCase):
    def setUp(self):
        self._dir = TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.base = Path(self._dir.name)
        self.store = CheatStore(self.base / "cheats.json")
        self.runtime = self.base / "runtime"
        self.rom = "/roms/SFC/Super Game (USA).sfc"

    def launch(self, **kwargs):
        args = dict(
            store=self.store, rom_path=self.rom, console="SFC", core_name="Snes9x",
            runtime_dir=self.runtime, timestamp="20261202120000",
        )
        args.update(kwargs)
        return launch_overrides(**args)

    def test_a_game_without_cheats_gets_nothing(self):
        self.assertEqual(self.launch(), {})
        self.assertFalse(self.runtime.exists())

    def test_no_store_or_no_rom_gets_nothing(self):
        self.assertEqual(self.launch(store=None), {})
        self.assertEqual(self.launch(rom_path=None), {})

    def test_cheats_all_off_get_nothing(self):
        self.store.set(self.rom, [make_cheat("a", "1", False)])
        self.assertEqual(self.launch(), {})

    def test_enabled_cheats_land_where_retroarch_looks(self):
        self.store.set(self.rom, [make_cheat("a", "1"), make_cheat("b", "2", False)])
        overrides = self.launch()
        database = self.runtime / "cheats_sfc_20261202120000"
        self.assertEqual(overrides["apply_cheats_after_load"], '"true"')
        self.assertEqual(overrides["cheat_database_path"], f'"{database}"')
        written = database / "Snes9x" / "Super Game (USA).cht"
        self.assertEqual(read_cht(written), ([make_cheat("a", "1")], 0))

    def test_a_rom_patch_s_cheats_go_under_its_launch_name(self):
        # A patched game is launched as "Hack.bps.sfc" (issue 1169).
        hack = "/roms/SFC/Hack.bps"
        self.store.set(hack, [make_cheat("a", "1")])
        self.launch(rom_path=hack)
        written = self.runtime / "cheats_sfc_20261202120000" / "Snes9x" / "Hack.bps.cht"
        self.assertTrue(written.exists())

    def test_hardcore_leaves_them_out(self):
        self.store.set(self.rom, [make_cheat("a", "1")])
        with self.assertLogs("openemux.core.cheats", "INFO"):
            self.assertEqual(self.launch(hardcore=True), {})
        self.assertFalse(self.runtime.exists())

    def test_an_unknown_or_unsafe_core_name_leaves_them_out(self):
        self.store.set(self.rom, [make_cheat("a", "1")])
        for name in ("", None, "..", "a/b", "a\\b"):
            with self.subTest(name=name), self.assertLogs("openemux.core.cheats", "WARNING"):
                self.assertEqual(self.launch(core_name=name), {})

    def test_a_file_that_cannot_be_written_leaves_them_out(self):
        self.store.set(self.rom, [make_cheat("a", "1")])
        with mock.patch.object(Path, "write_text", side_effect=OSError("ro")):
            with self.assertLogs("openemux.core.cheats", "WARNING"):
                self.assertEqual(self.launch(), {})

    def test_an_unknown_console_still_gets_a_directory(self):
        self.store.set(self.rom, [make_cheat("a", "1")])
        overrides = self.launch(console="nope")
        self.assertIn("cheats_", overrides["cheat_database_path"])


if __name__ == "__main__":
    unittest.main()


class FitsTests(unittest.TestCase):
    """What the cheat database page may add without cutting it (issue 1214)."""

    def test_codes_within_the_caps_fit(self):
        self.assertTrue(cheats.fits("EDA5-0F6F+61A5-040F"))
        self.assertTrue(cheats.fits("_L 0x20061758 0x24062710 _L 0x2000 0x1"))
        self.assertTrue(cheats.fits("+".join(["X" * cheats.MAX_CODE_LENGTH] * cheats.MAX_CODES_PER_CHEAT)))

    def test_a_code_or_a_count_over_the_caps_does_not(self):
        self.assertFalse(cheats.fits("X" * (cheats.MAX_CODE_LENGTH + 1)))
        self.assertFalse(cheats.fits("+".join(["1"] * (cheats.MAX_CODES_PER_CHEAT + 1))))

    def test_no_code_at_all_does_not(self):
        self.assertFalse(cheats.fits(" + \n"))
        self.assertFalse(cheats.fits(None))

    def test_the_playstation_devices_are_named(self):
        self.assertEqual(code_formats("PS"), ("GameShark", "Game Buster", "Xploder"))


class PickTests(unittest.TestCase):
    """The database game picked by hand for a ROM (issue 1214)."""

    def setUp(self):
        self._dir = TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.file = Path(self._dir.name) / "cheats.json"
        self.picks = Path(self._dir.name) / "cheat_picks.json"

    def test_a_pick_persists_beside_the_cheats(self):
        store = CheatStore(self.file)
        self.assertEqual(store.picks_file, self.picks)
        self.assertIsNone(store.pick("/r/a.sfc"))
        store.set_pick("/r/a.sfc", " Super Mario World (USA) ")
        self.assertEqual(CheatStore(self.file).pick("/r/a.sfc"), "Super Mario World (USA)")
        self.assertFalse(self.file.exists())

    def test_the_same_pick_again_writes_nothing_and_none_forgets(self):
        store = CheatStore(self.file, self.picks)
        store.set_pick("/r/a.sfc", "A")
        with mock.patch.object(store, "_save_picks") as save:
            store.set_pick("/r/a.sfc", "A")
            store.set_pick("/r/other.sfc", None)
        save.assert_not_called()
        store.set_pick("/r/a.sfc", "")
        self.assertEqual(json.loads(self.picks.read_text()), {})

    def test_a_pick_follows_a_rename_and_goes_with_a_delete(self):
        store = CheatStore(self.file)
        store.set_pick("/r/a.sfc", "A")
        with mock.patch.object(store, "save") as save:
            store.repath("/r/a.sfc", "/r/b.sfc")
        save.assert_not_called()  # no cheats to move: cheats.json is not rewritten
        self.assertEqual(CheatStore(self.file).pick("/r/b.sfc"), "A")
        self.assertIsNone(store.pick("/r/a.sfc"))
        with mock.patch.object(store, "save") as save:
            store.forget("/r/b.sfc")
        save.assert_not_called()
        self.assertIsNone(CheatStore(self.file).pick("/r/b.sfc"))

    def test_cheats_without_a_pick_move_alone(self):
        store = CheatStore(self.file)
        store.set("/r/a.sfc", [make_cheat("a", "1")])
        with mock.patch.object(store, "_save_picks") as save_picks:
            store.repath("/r/a.sfc", "/r/b.sfc")
            store.forget("/r/b.sfc")
        save_picks.assert_not_called()

    def test_junk_in_the_picks_file_is_dropped(self):
        self.picks.write_text(json.dumps({"/r/a.sfc": 3, "/r/b.sfc": "  ", "/r/c.sfc": "C"}))
        store = CheatStore(self.file)
        self.assertIsNone(store.pick("/r/a.sfc"))
        self.assertIsNone(store.pick("/r/b.sfc"))
        self.assertEqual(store.pick("/r/c.sfc"), "C")

    def test_a_corrupt_picks_file_is_kept_aside(self):
        self.picks.write_text("{not json", encoding="utf-8")
        with mock.patch("openemux.core.cheats.quarantine_state_file") as quarantine:
            store = CheatStore(self.file)
        quarantine.assert_called_once_with(self.picks, mock.ANY)
        self.assertIsNone(store.pick("/r/a.sfc"))

    def test_a_picks_save_that_fails_is_only_logged(self):
        store = CheatStore(self.file)
        with mock.patch("openemux.core.cheats.atomic_write_text", side_effect=OSError("full")):
            with self.assertLogs("openemux.core.cheats", "WARNING"):
                store.set_pick("/r/a.sfc", "A")
