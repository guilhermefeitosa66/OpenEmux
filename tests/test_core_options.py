"""Per-console core options (issue #296).

Core options are not config keys, and a value the core does not recognise is
silently ignored -- which looks exactly like the setting doing nothing. So the
catalog is the contract, and anything outside it never reaches a file.
"""

import unittest
from unittest import mock
from pathlib import Path
from tempfile import TemporaryDirectory

from openemux.core import core_options
from openemux.core.core_options import CoreOptionsStore

BEETLE = "mednafen_psx_hw_libretro.so"
PPSSPP = "ppsspp_libretro.so"


class CatalogTests(unittest.TestCase):
    def test_the_core_stem_drops_the_libretro_suffix(self):
        self.assertEqual(core_options.core_stem(BEETLE), "mednafen_psx_hw")
        self.assertEqual(core_options.core_stem("/a/b/ppsspp_libretro.so"), "ppsspp")
        self.assertEqual(core_options.core_stem(""), "")

    def test_a_macos_core_has_the_same_options(self):
        # macOS cores are .dylib; without the suffix here their options were
        # never offered nor written.
        self.assertEqual(core_options.core_stem("mednafen_psx_hw_libretro.dylib"), "mednafen_psx_hw")
        self.assertEqual(
            core_options.options_for_core("mednafen_psx_hw_libretro.dylib", "PS"),
            core_options.options_for_core("mednafen_psx_hw_libretro.so", "PS"),
        )

    def test_a_core_with_no_entry_has_no_options(self):
        self.assertEqual(core_options.options_for_core("nestopia_libretro.so", "FC"), [])

    def test_every_option_default_is_one_of_its_own_values(self):
        # A default outside the list would mean the UI opens on a value the
        # core never offered.
        for core, options in core_options.CORE_OPTIONS.items():
            for option in options:
                self.assertIn(option.default, option.values, f"{core}/{option.key}")

    def test_every_option_shares_its_core_prefix(self):
        # The launcher recognises a core's own options file by that prefix,
        # and it is not the file name: Beetle PSX HW ships as
        # mednafen_psx_hw_libretro.so and names its options beetle_psx_hw_*.
        for core, options in core_options.CORE_OPTIONS.items():
            prefix = core_options.option_prefix(f"{core}_libretro.so")
            self.assertTrue(prefix, core)
            for option in options:
                self.assertTrue(option.key.startswith(prefix), option.key)

    def test_the_option_prefix_is_the_cores_own_name(self):
        self.assertEqual(core_options.option_prefix(BEETLE), "beetle_psx_hw_")
        self.assertEqual(core_options.option_prefix(PPSSPP), "ppsspp_")
        self.assertEqual(core_options.option_prefix("nestopia_libretro.so"), "")


class SanitizeTests(unittest.TestCase):
    def test_a_known_value_survives(self):
        self.assertEqual(
            core_options.sanitize(PPSSPP, {"ppsspp_internal_resolution": "960x544"}, "PSP"),
            {"ppsspp_internal_resolution": "960x544"},
        )

    def test_an_option_the_core_does_not_have_is_dropped(self):
        self.assertEqual(core_options.sanitize(PPSSPP, {"beetle_psx_hw_filter": "xBR"}, "PSP"), {})

    def test_a_value_the_core_does_not_accept_is_dropped(self):
        self.assertEqual(
            core_options.sanitize(PPSSPP, {"ppsspp_texture_filtering": "Trilinear"}, "PSP"), {}
        )

    def test_the_default_is_not_written(self):
        self.assertEqual(
            core_options.sanitize(BEETLE, {"beetle_psx_hw_renderer": "hardware"}, "PS"), {}
        )


class OptionsFileTests(unittest.TestCase):
    def test_the_file_is_retroarch_shaped(self):
        text = core_options.render_options_file({"beetle_psx_hw_filter": "xBR"})
        self.assertEqual(text, 'beetle_psx_hw_filter = "xBR"\n')

    def test_nothing_chosen_writes_nothing(self):
        self.assertEqual(core_options.render_options_file({}), "")

    def test_what_the_user_set_inside_retroarch_is_carried_over(self):
        text = core_options.render_options_file(
            {"beetle_psx_hw_filter": "xBR"},
            inherited={"beetle_psx_hw_dither_mode": "internal resolution"},
        )
        self.assertIn('beetle_psx_hw_dither_mode = "internal resolution"', text)
        self.assertIn('beetle_psx_hw_filter = "xBR"', text)

    def test_ours_wins_over_the_inherited_value(self):
        text = core_options.render_options_file(
            {"beetle_psx_hw_filter": "xBR"},
            inherited={"beetle_psx_hw_filter": "nearest"},
        )
        self.assertEqual(text, 'beetle_psx_hw_filter = "xBR"\n')

    def test_a_file_round_trips(self):
        with TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "core-options.cfg"
            path.write_text(
                core_options.render_options_file({"beetle_psx_hw_filter": "xBR"}),
                encoding="utf-8",
            )
            self.assertEqual(
                core_options.read_options_file(path), {"beetle_psx_hw_filter": "xBR"}
            )

    def test_a_missing_file_reads_as_nothing(self):
        self.assertEqual(core_options.read_options_file("/nowhere/at/all.cfg"), {})


class StoreTests(unittest.TestCase):
    def _store(self, tmp_dir):
        return CoreOptionsStore(Path(tmp_dir) / "core_options.config")

    def test_a_choice_round_trips(self):
        with TemporaryDirectory() as tmp_dir:
            store = self._store(tmp_dir)
            store.set_for_console("PS", BEETLE, "beetle_psx_hw_internal_resolution", "4x")
            self.assertEqual(
                store.get_for_console("PS", BEETLE),
                {"beetle_psx_hw_internal_resolution": "4x"},
            )

    def test_each_console_keeps_its_own(self):
        # The same core serves more than one console.
        with TemporaryDirectory() as tmp_dir:
            store = self._store(tmp_dir)
            store.set_for_console("PS", BEETLE, "beetle_psx_hw_filter", "xBR")
            self.assertEqual(store.get_for_console("PSP", PPSSPP), {})

    def test_choosing_the_default_clears_the_entry(self):
        with TemporaryDirectory() as tmp_dir:
            store = self._store(tmp_dir)
            store.set_for_console("PS", BEETLE, "beetle_psx_hw_filter", "xBR")
            store.set_for_console("PS", BEETLE, "beetle_psx_hw_filter", "nearest")
            self.assertEqual(store.get_for_console("PS", BEETLE), {})

    def test_clearing_the_last_option_drops_the_console(self):
        with TemporaryDirectory() as tmp_dir:
            store = self._store(tmp_dir)
            store.set_for_console("PS", BEETLE, "beetle_psx_hw_filter", "xBR")
            store.set_for_console("PS", BEETLE, "beetle_psx_hw_filter", None)
            self.assertEqual(store.load(), {})

    def test_a_value_the_core_rejects_never_lands(self):
        with TemporaryDirectory() as tmp_dir:
            store = self._store(tmp_dir)
            store.set_for_console("PS", BEETLE, "beetle_psx_hw_filter", "Trilinear")
            self.assertEqual(store.get_for_console("PS", BEETLE), {})

    def test_a_corrupt_store_reads_as_empty(self):
        with TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "core_options.config"
            path.write_text("{not json", encoding="utf-8")
            self.assertEqual(CoreOptionsStore(path).load(), {})

    def test_a_stale_entry_for_another_core_is_ignored(self):
        # The console's core can change under the store.
        with TemporaryDirectory() as tmp_dir:
            store = self._store(tmp_dir)
            store.set_for_console("PS", BEETLE, "beetle_psx_hw_filter", "xBR")
            self.assertEqual(store.get_for_console("PS", "swanstation_libretro.so"), {})


class HowValuesAndCoresAreNamedTests(unittest.TestCase):
    def test_a_value_with_no_friendly_name_is_shown_as_it_is(self):
        # The tables cover the shared vocabulary; a core's own value passes
        # through rather than being hidden behind a guess.
        self.assertEqual(core_options.value_label("2x"), "2x")

    def test_a_core_filename_with_no_known_suffix_keeps_its_name(self):
        self.assertEqual(core_options.core_stem("mednafen_psx_hw"), "mednafen_psx_hw")


class ReadingAnOptionsFileTests(unittest.TestCase):
    def test_a_line_that_is_not_an_assignment_is_skipped(self):
        with TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "Beetle.opt"
            path.write_text(
                "# written by RetroArch\n\nbeetle_psx_hw_filter = \"xBR\"\n",
                encoding="utf-8",
            )
            self.assertEqual(
                core_options.read_options_file(path), {"beetle_psx_hw_filter": "xBR"}
            )

    def test_a_file_that_cannot_be_read_yields_nothing(self):
        with TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "Beetle.opt"
            path.write_text("a = b\n", encoding="utf-8")
            with mock.patch.object(
                Path, "read_text", side_effect=OSError("permission denied")
            ):
                with self.assertLogs("openemux.core.core_options", level="WARNING"):
                    self.assertEqual(core_options.read_options_file(path), {})


class WhatTheStoreRefusesTests(unittest.TestCase):
    def _store(self, tmp_dir):
        return CoreOptionsStore(Path(tmp_dir) / "core_options.json")

    def test_a_file_that_is_not_an_object_is_set_aside(self):
        with TemporaryDirectory() as tmp_dir:
            store = self._store(tmp_dir)
            store.config_file.write_text("[1, 2]", encoding="utf-8")
            self.assertEqual(store.load(), {})
            self.assertEqual(
                len(list(Path(tmp_dir).glob("core_options.json.broken-*"))), 1
            )

    def test_an_option_the_core_does_not_have_is_not_stored(self):
        with TemporaryDirectory() as tmp_dir:
            store = self._store(tmp_dir)
            self.assertEqual(
                store.set_for_console("PS", BEETLE, "not_an_option", "x"), {}
            )
            self.assertFalse(store.config_file.exists())


GAMBATTE = "gambatte_libretro.so"
COLORS = "gambatte_gb_colorization"


FLYCAST = "flycast_libretro.so"
THREADED = "reicast_threaded_rendering"


class DreamcastThreadedRenderingTests(unittest.TestCase):
    """Issue 1141: Flycast's threaded rendering, a per-console choice."""

    def test_the_dreamcast_offers_on_and_off_with_on_by_default(self):
        [option] = core_options.advanced_options(FLYCAST, "DC")
        self.assertEqual(option.key, THREADED)
        self.assertEqual(option.values, ["enabled", "disabled"])
        self.assertEqual(option.default, "enabled")

    def test_turning_it_off_is_written_and_leaving_it_on_is_not(self):
        self.assertEqual(core_options.sanitize(FLYCAST, {THREADED: "disabled"}, "DC"), {THREADED: "disabled"})
        self.assertEqual(core_options.sanitize(FLYCAST, {THREADED: "enabled"}, "DC"), {})

    def test_the_option_prefix_finds_flycasts_options_file(self):
        # Its Graphics settings are reicast_* too (issue 1530).
        self.assertEqual(core_options.option_prefix(FLYCAST), "reicast_")
        self.assertEqual(core_options.options_folder(FLYCAST), "Flycast")

    def test_the_value_labels_are_translated(self):
        [option] = core_options.advanced_options(FLYCAST, "DC")
        said = [core_options.value_label(v, option, lambda key: f"t:{key}") for v in option.values]
        self.assertEqual(said, [
            "t:core_options.threaded_rendering.on",
            "t:core_options.threaded_rendering.off",
        ])


class DreamcastPerGameCardTests(unittest.TestCase):
    """Issue 1213: every Dreamcast launch asks Flycast for a card per game."""

    def test_flycast_on_the_dreamcast_always_gets_a_card_per_game(self):
        expected = {"reicast_per_content_vmus": "VMU A1"}
        self.assertEqual(core_options.fixed_options(FLYCAST, "DC"), expected)
        self.assertEqual(core_options.fixed_options(FLYCAST, "dreamcast"), expected)

    def test_other_consoles_and_cores_get_nothing(self):
        self.assertEqual(core_options.fixed_options(FLYCAST, "NAOMI"), {})
        self.assertEqual(core_options.fixed_options("snes9x_libretro.so", "SFC"), {})
        self.assertEqual(core_options.fixed_options(None, "DC"), {})

    def test_it_is_not_a_choice_the_user_sees(self):
        keys = [option.key for option in core_options.options_for_core(FLYCAST, "DC")]
        self.assertNotIn("reicast_per_content_vmus", keys)

    def test_a_copy_is_returned(self):
        core_options.fixed_options(FLYCAST, "DC")["reicast_per_content_vmus"] = "disabled"
        self.assertEqual(core_options.fixed_options(FLYCAST, "DC")["reicast_per_content_vmus"], "VMU A1")


class GameBoyColorsTests(unittest.TestCase):
    """Issue #1134: Gambatte's colorization, for original Game Boy games only."""

    def test_game_boy_offers_the_four_verified_values(self):
        [option] = core_options.options_for_core(GAMBATTE, "GB")
        self.assertEqual(option.key, COLORS)
        self.assertEqual(option.values, ["disabled", "auto", "GBC", "SGB"])
        self.assertEqual(option.default, "disabled")

    def test_game_boy_color_on_the_same_core_has_no_colors_option(self):
        # GB and GBC both run on Gambatte; colorizing a GBC game does nothing.
        self.assertEqual(core_options.options_for_core(GAMBATTE, "GBC"), [])

    def test_the_console_is_resolved_before_it_is_compared(self):
        self.assertEqual(
            core_options.options_for_core(GAMBATTE, "gb"),
            core_options.options_for_core(GAMBATTE, "GB"),
        )

    def test_another_game_boy_core_has_no_colors_option(self):
        self.assertEqual(core_options.options_for_core("mgba_libretro.so", "GB"), [])

    def test_an_option_for_every_console_applies_to_any_of_them(self):
        [option, *_] = core_options.options_for_core(BEETLE, "PS")
        self.assertIsNone(option.consoles)
        self.assertTrue(option.applies_to("PS"))

    def test_the_values_that_need_a_second_setting_are_refused(self):
        # The core accepts "internal" and "custom" too, but each needs a
        # palette list or file this catalog does not offer.
        for value in ("internal", "custom"):
            self.assertEqual(core_options.sanitize(GAMBATTE, {COLORS: value}, "GB"), {})

    def test_a_chosen_value_is_written_for_game_boy(self):
        self.assertEqual(core_options.sanitize(GAMBATTE, {COLORS: "GBC"}, "GB"), {COLORS: "GBC"})

    def test_the_same_choice_is_dropped_for_game_boy_color(self):
        self.assertEqual(core_options.sanitize(GAMBATTE, {COLORS: "GBC"}, "GBC"), {})

    def test_the_store_refuses_the_option_for_game_boy_color(self):
        with TemporaryDirectory() as tmp_dir:
            store = CoreOptionsStore(Path(tmp_dir) / "core_options.config")
            self.assertEqual(store.set_for_console("GBC", GAMBATTE, COLORS, "SGB"), {})
            self.assertEqual(store.set_for_console("GB", GAMBATTE, COLORS, "SGB"), {COLORS: "SGB"})
            self.assertEqual(store.get_for_console("GBC", GAMBATTE), {})

    def test_the_option_prefix_still_finds_gambattes_options_file(self):
        # One option: the prefix is the whole key, which RetroArch writes to
        # Gambatte.opt along with every other option the core declares.
        self.assertTrue(COLORS.startswith(core_options.option_prefix(GAMBATTE)))

    def test_the_value_labels_are_translated(self):
        [option] = core_options.options_for_core(GAMBATTE, "GB")
        said = [core_options.value_label(v, option, lambda key: f"t:{key}") for v in option.values]
        self.assertEqual(said, [
            "t:core_options.gb_colors.off",
            "t:core_options.gb_colors.auto",
            "t:core_options.gb_colors.gbc",
            "t:core_options.gb_colors.sgb",
        ])

    def test_without_a_translator_the_value_is_shown_as_it_is(self):
        [option] = core_options.options_for_core(GAMBATTE, "GB")
        self.assertEqual(core_options.value_label("GBC", option), "GBC")

    def test_every_value_label_key_exists_in_every_locale(self):
        from openemux.i18n.locales import de, en, es, fr, ja, pt_BR, ta, zh_CN

        keys = {
            key
            for options in core_options.CORE_OPTIONS.values()
            for option in options
            for key in [option.label_key, *option.value_label_keys.values()]
        }
        for module in (de, en, es, fr, ja, pt_BR, ta, zh_CN):
            for key in keys:
                self.assertIn(key, module.TRANSLATIONS, f"{module.__name__}: {key}")


if __name__ == "__main__":
    unittest.main()


DESMUME = "desmume_libretro.so"
MELONDS = "melonds_libretro.so"


class NintendoDsScreenLayoutTests(unittest.TestCase):
    """Issue 1306: the two DS cores' screen layout, with Android's four."""

    def test_both_ds_cores_offer_the_same_four_layouts(self):
        [desmume] = core_options.advanced_options(DESMUME, "NDS")
        [melonds] = core_options.advanced_options(MELONDS, "NDS")
        self.assertEqual(desmume.key, "desmume_screens_layout")
        self.assertEqual(desmume.values, ["top/bottom", "left/right", "top only", "bottom only"])
        self.assertEqual(desmume.default, "top/bottom")
        self.assertEqual(melonds.key, "melonds_screen_layout")
        self.assertEqual(melonds.values, ["Top/Bottom", "Left/Right", "Top Only", "Bottom Only"])
        self.assertEqual(melonds.default, "Top/Bottom")
        self.assertEqual(desmume.label_key, melonds.label_key)
        said = [[core_options.value_label(v, o, lambda key: key) for v in o.values]
                for o in (desmume, melonds)]
        self.assertEqual(said[0], said[1])
        self.assertEqual(said[0], [
            "core_options.ds_layout.top_bottom",
            "core_options.ds_layout.side_by_side",
            "core_options.ds_layout.top_only",
            "core_options.ds_layout.bottom_only",
        ])

    def test_top_and_bottom_is_never_written(self):
        self.assertEqual(core_options.sanitize(DESMUME, {"desmume_screens_layout": "top/bottom"}, "NDS"), {})
        self.assertEqual(
            core_options.sanitize(DESMUME, {"desmume_screens_layout": "left/right"}, "NDS"),
            {"desmume_screens_layout": "left/right"},
        )

    def test_the_layouts_left_out_are_refused(self):
        for value in ("bottom/top", "right/left", "hybrid/top"):
            self.assertEqual(core_options.sanitize(DESMUME, {"desmume_screens_layout": value}, "NDS"), {})

    def test_the_option_prefix_finds_each_cores_options_file(self):
        # With the Graphics settings the prefix is the core's (issue 1530).
        self.assertEqual(core_options.option_prefix(DESMUME), "desmume_")
        self.assertEqual(core_options.option_prefix(MELONDS), "melonds_")

    def test_each_ds_core_is_found_by_its_own_folder(self):
        self.assertEqual(core_options.options_folder(DESMUME), "DeSmuME")
        self.assertEqual(core_options.options_folder(MELONDS), "melonDS")
        self.assertIsNone(core_options.options_folder("gambatte_libretro.so"))


class NintendoDsTouchscreenTests(unittest.TestCase):
    """Issue 1306: a click touches the DS screen under the pointer."""

    def test_desmume_gets_touch_when_the_user_never_chose(self):
        expected = {"desmume_pointer_type": "touch"}
        self.assertEqual(core_options.launch_defaults(DESMUME, "NDS", {}), expected)
        # RetroArch writes the core's own default into the .opt by itself.
        self.assertEqual(
            core_options.launch_defaults(DESMUME, "nds", {"desmume_pointer_type": "mouse"}), expected
        )

    def test_melonds_gets_touch_unless_another_mode_was_chosen(self):
        self.assertEqual(
            core_options.launch_defaults(MELONDS, "NDS", {"melonds_touch_mode": "Mouse"}),
            {"melonds_touch_mode": "Touch"},
        )
        self.assertEqual(
            core_options.launch_defaults(MELONDS, "NDS", {"melonds_touch_mode": "Joystick"}), {}
        )

    def test_other_cores_and_consoles_get_nothing(self):
        self.assertEqual(core_options.launch_defaults("mgba_libretro.so", "GBA", {}), {})
        self.assertEqual(core_options.launch_defaults(DESMUME, "GBA", {}), {})
        self.assertTrue(core_options.has_launch_defaults(DESMUME, "NDS"))
        self.assertTrue(core_options.has_launch_defaults(MELONDS, "nds"))
        self.assertFalse(core_options.has_launch_defaults(FLYCAST, "DC"))
        self.assertFalse(core_options.has_launch_defaults(None, "NDS"))

    def test_it_is_not_a_choice_the_user_sees(self):
        keys = [option.key for option in core_options.options_for_core(DESMUME, "NDS")]
        self.assertNotIn("desmume_pointer_type", keys)


class KeepingInGameChangesTests(unittest.TestCase):
    """Issue 1434: RetroArch's in-game changes carried to the core's own file."""

    def setUp(self):
        self._dir = TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.base = Path(self._dir.name)
        self.runtime = self.base / "coreopts_nds_stamp.cfg"
        self.opt = self.base / "config" / "Core" / "Core.opt"

    def _launch(self, written, owned=(), opt_path="default"):
        self.runtime.write_text(core_options.render_options_file(written), encoding="utf-8")
        return core_options.LaunchOptionsFile(
            str(self.runtime), written, owned, self.opt if opt_path == "default" else opt_path)

    def _ended(self, values):
        self.runtime.write_text(core_options.render_options_file(values), encoding="utf-8")

    def test_only_what_changed_and_is_not_openemuxs_counts(self):
        launch = self._launch({"core_a": "1", "core_b": "1", "core_c": "1"}, owned={"core_b"})
        self._ended({"core_a": "2", "core_b": "2", "core_c": "1", "core_new": "x"})
        self.assertEqual(launch.changes(), {"core_a": "2", "core_new": "x"})

    def test_an_untouched_game_writes_nothing(self):
        launch = self._launch({"core_a": "1"})
        self.assertEqual(launch.write_back(), {})
        self.assertFalse(self.opt.exists())

    def test_a_missing_runtime_file_writes_nothing(self):
        launch = self._launch({"core_a": "1"})
        self.runtime.unlink()
        self.assertEqual(launch.write_back(), {})

    def test_the_changes_are_written_in_place_keeping_the_rest(self):
        self.opt.parent.mkdir(parents=True)
        self.opt.write_text('# a comment\ncore_a = "1"\ncore_z = "keep"\n', encoding="utf-8")
        launch = self._launch({"core_a": "1", "core_z": "keep"})
        self._ended({"core_a": "2", "core_b": "new", "core_z": "keep"})
        self.assertEqual(launch.write_back(), {"core_a": "2", "core_b": "new"})
        self.assertEqual(
            self.opt.read_text(encoding="utf-8"),
            '# a comment\ncore_a = "2"\ncore_z = "keep"\ncore_b = "new"\n')

    def test_a_core_with_nowhere_to_keep_them_logs_and_writes_nothing(self):
        launch = self._launch({"core_a": "1"}, opt_path=None)
        self._ended({"core_a": "2"})
        with self.assertLogs("openemux.core.core_options", level="INFO"):
            self.assertEqual(launch.write_back(), {})

    def test_a_core_file_that_is_not_utf8_is_reported_not_raised(self):
        self.opt.parent.mkdir(parents=True)
        self.opt.write_bytes(b'core_a = "\xff"\n')
        launch = self._launch({"core_a": "1"})
        self._ended({"core_a": "2"})
        with self.assertLogs("openemux.core.core_options", level="WARNING"):
            self.assertEqual(launch.write_back(), {})
        self.assertEqual(self.opt.read_bytes(), b'core_a = "\xff"\n')

    def test_a_game_file_that_is_not_utf8_is_reported_not_raised(self):
        launch = self._launch({"core_a": "1"})
        self.runtime.write_bytes(b'core_a = "\xff"\n')
        with self.assertLogs("openemux.core.core_options", level="WARNING"):
            self.assertEqual(launch.write_back(), {})
        self.assertFalse(self.opt.exists())

    def test_a_file_that_cannot_be_written_is_reported_not_raised(self):
        launch = self._launch({"core_a": "1"})
        self._ended({"core_a": "2"})
        with mock.patch.object(core_options, "atomic_write_text", side_effect=OSError("read-only")), \
                self.assertLogs("openemux.core.core_options", level="WARNING"):
            self.assertEqual(launch.write_back(), {})
