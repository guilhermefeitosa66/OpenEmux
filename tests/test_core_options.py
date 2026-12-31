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
from openemux.core.systems import get_runtime_core_candidates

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
    """Issue 1306: the two DS cores' screen layout, with Android's four and
    the in-game bar's two large ones (issue 1574)."""

    def test_both_ds_cores_offer_the_same_six_layouts(self):
        desmume = core_options.screen_layout_option(DESMUME, "NDS")
        melonds = core_options.screen_layout_option(MELONDS, "NDS")
        self.assertEqual(core_options.advanced_options(DESMUME, "NDS"), [])
        self.assertEqual(desmume.key, "desmume_screens_layout")
        self.assertEqual(
            desmume.values,
            ["top/bottom", "left/right", "top only", "bottom only", "hybrid/top", "hybrid/bottom"],
        )
        self.assertEqual(desmume.default, "top/bottom")
        self.assertEqual(melonds.key, "melonds_screen_layout")
        self.assertEqual(
            melonds.values,
            ["Top/Bottom", "Left/Right", "Top Only", "Bottom Only", "Hybrid Top", "Hybrid Bottom"],
        )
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
            "core_options.ds_layout.large_top",
            "core_options.ds_layout.large_bottom",
        ])

    def test_it_is_the_first_graphics_setting(self):
        for core in (DESMUME, MELONDS):
            first = core_options.graphics_options(core, "NDS")[0]
            self.assertEqual(first.setting, "screen_layout")
            self.assertEqual(core_options.description_key(first), "graphics.screen_layout.description")
        self.assertIsNone(core_options.screen_layout_option("mgba_libretro.so", "GBA"))

    def test_a_large_screen_shows_only_the_other_one_small(self):
        self.assertEqual(
            core_options.expand(DESMUME, {"desmume_screens_layout": "hybrid/bottom"}, "NDS"),
            {"desmume_screens_layout": "hybrid/bottom", "desmume_hybrid_showboth_screens": "disabled"},
        )
        self.assertEqual(
            core_options.expand(MELONDS, {"melonds_screen_layout": "Hybrid Top"}, "NDS"),
            {"melonds_screen_layout": "Hybrid Top", "melonds_hybrid_small_screen": "Bottom"},
        )
        self.assertEqual(
            core_options.expand(MELONDS, {"melonds_screen_layout": "Hybrid Bottom"}, "NDS"),
            {"melonds_screen_layout": "Hybrid Bottom", "melonds_hybrid_small_screen": "Top"},
        )

    def test_layout_writes_are_the_cores_own_options_for_a_name(self):
        desmume = core_options.screen_layout_option(DESMUME, "NDS")
        self.assertEqual(core_options.layout_writes(desmume, "top_only"), {"desmume_screens_layout": "top only"})
        self.assertEqual(
            core_options.layout_writes(desmume, "large_top"),
            {"desmume_screens_layout": "hybrid/top", "desmume_hybrid_showboth_screens": "disabled"},
        )
        self.assertEqual(
            core_options.option_keys(desmume), {"desmume_screens_layout", "desmume_hybrid_showboth_screens"}
        )

    def test_collapse_finds_the_layout_the_cores_options_stand_for(self):
        melonds = core_options.screen_layout_option(MELONDS, "NDS")
        self.assertEqual(
            core_options.collapse(
                melonds, {"melonds_screen_layout": "Hybrid Bottom", "melonds_hybrid_small_screen": "Top"}),
            "Hybrid Bottom",
        )
        self.assertEqual(core_options.collapse(melonds, {"melonds_screen_layout": "Left/Right"}), "Left/Right")
        # A hybrid layout with both small screens, chosen in RetroArch's menu,
        # is not the bar's: nothing to keep.
        self.assertIsNone(core_options.collapse(
            melonds, {"melonds_screen_layout": "Hybrid Top", "melonds_hybrid_small_screen": "Duplicate"}))
        self.assertIsNone(core_options.collapse(melonds, {"melonds_screen_layout": "Bottom/Top"}))
        self.assertIsNone(core_options.collapse(melonds, {}))

    def test_top_and_bottom_is_never_written(self):
        self.assertEqual(core_options.sanitize(DESMUME, {"desmume_screens_layout": "top/bottom"}, "NDS"), {})
        self.assertEqual(
            core_options.sanitize(DESMUME, {"desmume_screens_layout": "left/right"}, "NDS"),
            {"desmume_screens_layout": "left/right"},
        )

    def test_the_layouts_left_out_are_refused(self):
        for value in ("bottom/top", "right/left", "quick switch"):
            self.assertEqual(core_options.sanitize(DESMUME, {"desmume_screens_layout": value}, "NDS"), {})

    def test_the_option_prefix_finds_each_cores_options_file(self):
        # With the Graphics settings the prefix is the core's (issue 1530).
        self.assertEqual(core_options.option_prefix(DESMUME), "desmume_")
        self.assertEqual(core_options.option_prefix(MELONDS), "melonds_")

    def test_each_ds_core_is_found_by_its_own_folder(self):
        self.assertEqual(core_options.options_folder(DESMUME), "DeSmuME")
        self.assertEqual(core_options.options_folder(MELONDS), "melonDS")
        self.assertIsNone(core_options.options_folder("gambatte_libretro.so"))


#: DS and 3DS cores that are not candidates but that the console's core
#: picker lists by their .info (issue 1574): each keeps the in-game bar's
#: layout button. The rest of the buildbot's DS and 3DS cores are issue 1587.
LISTED_BY_INFO = {"NDS": ("melondsds_libretro.so",), "N3DS": ("citra_libretro.so",)}


class EveryDualScreenCoreHasALayoutTests(unittest.TestCase):
    """Issue 1574: the 3DS bar had no layout button on Citra, because only
    Azahar declared the option. Every candidate core of the DS and 3DS has it,
    so a core added to a candidate list cannot silently lose the button."""

    def _check(self, core, console):
        option = core_options.screen_layout_option(core, console)
        self.assertIsNotNone(option, f"{core} on {console} has no Screen layout")
        self.assertEqual(len(option.values), len(core_options.SCREEN_LAYOUTS))
        said = [core_options.value_label(v, option, lambda key: key) for v in option.values]
        self.assertEqual(said, [f"core_options.ds_layout.{n}" for n in core_options.SCREEN_LAYOUTS])
        # Each layout writes the core's own keys, and is read back as itself.
        for name, value in zip(core_options.SCREEN_LAYOUTS, option.values):
            writes = core_options.layout_writes(option, name)
            self.assertTrue(set(writes) <= core_options.option_keys(option))
            self.assertEqual(core_options.collapse(option, writes), value)
        self.assertIsNotNone(core_options.options_folder(core))

    def test_every_candidate_core_has_the_six_layouts(self):
        for console in ("NDS", "N3DS"):
            cores = get_runtime_core_candidates(console)
            self.assertTrue(cores)
            for core in cores:
                with self.subTest(console=console, core=core):
                    self._check(core, console)
                    self.assertTrue(core_options.has_launch_defaults(core, console))

    def test_citra_and_melonds_ds_have_them_too(self):
        for console, cores in LISTED_BY_INFO.items():
            for core in cores:
                with self.subTest(console=console, core=core):
                    self._check(core, console)

    def test_citra_writes_its_own_layout_and_swap(self):
        citra = core_options.screen_layout_option("citra_libretro.so", "N3DS")
        self.assertEqual(citra.key, "citra_layout_option")
        self.assertEqual(citra.default, "default")
        self.assertEqual(core_options.layout_writes(citra, "large_bottom"), {
            "citra_layout_option": "Large Screen, Small Screen", "citra_swap_screen": "Bottom"})
        self.assertEqual(core_options.layout_writes(citra, "top_only"), {
            "citra_layout_option": "Single Screen Only", "citra_swap_screen": "Top"})
        self.assertEqual(
            core_options.expand("citra_libretro.so", {"citra_layout_option": "side_by_side"}, "N3DS"),
            {"citra_layout_option": "Side by Side", "citra_swap_screen": "Top"},
        )
        # Azahar's stored names mean the same layout on Citra: a console's
        # choice survives switching between the two.
        azahar = core_options.screen_layout_option("azahar_libretro.so", "N3DS")
        self.assertEqual(citra.values, azahar.values)
        self.assertEqual(core_options.options_folder("citra_libretro.so"), "Citra")
        self.assertEqual(
            core_options.launch_defaults("citra_libretro.so", "N3DS", {}), {"citra_mouse_touchscreen": "enabled"})
        self.assertEqual(core_options.launch_defaults(
            "citra_libretro.so", "N3DS", {"citra_mouse_touchscreen": "disabled"}), {})

    def test_melonds_ds_shows_a_list_of_one_layout(self):
        core = "melondsds_libretro.so"
        option = core_options.screen_layout_option(core, "NDS")
        self.assertEqual(option.key, "melonds_screen_layout1")
        self.assertEqual(core_options.layout_writes(option, "large_top"), {
            "melonds_number_of_screen_layouts": "1", "melonds_screen_layout1": "largescreen-top"})
        # Top and bottom is the first of the core's own list: nothing else to say.
        self.assertEqual(core_options.layout_writes(option, "top_bottom"), {"melonds_screen_layout1": "top-bottom"})
        self.assertEqual(core_options.collapse(option, {
            "melonds_number_of_screen_layouts": "2", "melonds_screen_layout1": "top-bottom"}), "top-bottom")
        self.assertIsNone(core_options.collapse(option, {
            "melonds_number_of_screen_layouts": "2", "melonds_screen_layout1": "largescreen-top"}))
        self.assertEqual(core_options.options_folder(core), "melonDS DS")
        # Its "auto" touch already follows the pointer and the stick: kept.
        self.assertEqual(core_options.launch_defaults(core, "NDS", {}), {})
        self.assertFalse(core_options.has_launch_defaults(core, "NDS"))
        # Not melonDS's options, whose keys share the prefix.
        self.assertEqual(core_options.screen_layout_option(MELONDS, "NDS").key, "melonds_screen_layout")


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


class GraphicsCatalogTests(unittest.TestCase):
    """Issue 1530: the Graphics settings, in plain words, for the 3D consoles."""

    CONSOLE_CORES = {
        "GC": "dolphin", "WII": "dolphin", "N3DS": "azahar", "PS2": "pcsx2", "PSP": "ppsspp",
        "DC": "flycast", "N64": "mupen64plus_next", "PS": "mednafen_psx_hw", "NDS": "desmume",
    }

    def test_every_3d_console_offers_resolution_on_a_core(self):
        for console, stem in self.CONSOLE_CORES.items():
            with self.subTest(console):
                option = core_options.resolution_option(f"{stem}_libretro.so", console)
                self.assertIsNotNone(option)
                self.assertEqual(option.label_key, "graphics.resolution")

    def test_every_graphics_option_is_well_formed(self):
        for core, options in core_options.CORE_OPTIONS.items():
            for option in options:
                if not option.graphics:
                    continue
                with self.subTest(f"{core}/{option.key}"):
                    self.assertIn(option.setting, core_options.GRAPHICS_SETTINGS)
                    self.assertEqual(option.label_key, core_options.GRAPHICS_LABELS[option.setting][0])
                    self.assertIn(option.default, option.values)
                    if option.setting == "resolution":
                        self.assertEqual(set(option.sizes), set(option.values))
                        self.assertTrue(option.native)
                        widths = [option.sizes[value][0] for value in option.values]
                        self.assertEqual(widths, sorted(widths))
                    for value, written in option.writes.items():
                        self.assertIn(value, option.values)
                        self.assertIn(option.key, written)

    def test_every_new_core_is_found_by_its_own_folder(self):
        # Their keys are shared with sibling builds (bsnes-hd beta, Snes9x 2010).
        for core in core_options.CORE_OPTIONS:
            if core == "gambatte":
                continue
            with self.subTest(core):
                self.assertTrue(core_options.options_folder(f"{core}_libretro.so"))

    def test_graphics_and_advanced_split_the_options(self):
        graphics = core_options.graphics_options("dolphin_libretro.so", "WII")
        self.assertEqual(
            [option.setting for option in graphics], ["resolution", "anisotropy", "widescreen", "stutter"]
        )
        self.assertEqual([o.key for o in core_options.advanced_options("dolphin_libretro.so", "WII")],
                         ["dolphin_ir_mode"])
        self.assertIsNone(core_options.resolution_option("bsnes_libretro.so", "SFC"))
        self.assertIsNone(core_options.resolution_option("", "SFC"))

    def test_a_description_key_per_setting(self):
        option = core_options.resolution_option("pcsx2_libretro.so", "PS2")
        self.assertEqual(core_options.description_key(option), "graphics.resolution.description")
        self.assertTrue(option.restart)

    def test_resolution_values_read_as_multiples_with_their_screen(self):
        option = core_options.resolution_option("dolphin_libretro.so", "GC")
        said = core_options.resolution_labels(
            option, lambda key, **kwargs: f"{key}:{kwargs.get('factor', '')}:{kwargs.get('screen', '')}"
        )
        self.assertEqual(said["1"], "graphics.resolution.original::")
        self.assertEqual(said["2"], "graphics.resolution.for_screen:2x:720p")
        self.assertEqual(said["3"], "graphics.resolution.for_screen:3x:1080p")
        self.assertEqual(said["4"], "graphics.resolution.for_screen:4x:1440p")
        # 1440p was named already, on 4x.
        self.assertEqual(said["5"], "5x")
        self.assertEqual(said["6"], "graphics.resolution.for_screen:6x:4K")
        self.assertEqual(core_options.value_label("3", option, lambda key, **kw: key), "graphics.resolution.for_screen")

    def test_a_fractional_multiple_is_shown_as_such(self):
        option = core_options.resolution_option("flycast_libretro.so", "DC")
        said = core_options.resolution_labels(option, lambda key, **kwargs: kwargs.get("factor", key))
        self.assertEqual(said["960x720"], "1.5x")
        self.assertEqual(said["640x480"], "graphics.resolution.original")

    def test_a_screen_smaller_than_720p_is_not_named(self):
        self.assertIsNone(core_options.screen_for((1024, 768)))
        self.assertEqual(core_options.screen_for((3840, 2160)), "4K")

    def test_numbers_are_shown_by_their_untranslated_names(self):
        option = core_options.option_for_key("dolphin_libretro.so", "dolphin_max_anisotropy", "GC")
        self.assertEqual(core_options.value_label("4", option, lambda key: key), "16x")
        self.assertEqual(core_options.value_label("0", option, lambda key: key), "graphics.value.off")
        self.assertEqual(core_options.value_label("4", option), "16x")

    def test_mupen_writes_the_matching_widescreen_size(self):
        written = core_options.expand(
            "mupen64plus_next_libretro.so", {"mupen64plus-43screensize": "1280x960"}, "N64"
        )
        self.assertEqual(written, {
            "mupen64plus-43screensize": "1280x960", "mupen64plus-169screensize": "1920x1080",
        })

    def test_melonds_turns_its_opengl_renderer_on_above_native(self):
        option = core_options.resolution_option("melonds_libretro.so", "NDS")
        written = core_options.expand("melonds_libretro.so", {option.key: option.values[2]}, "NDS")
        self.assertEqual(written["melonds_opengl_renderer"], "enabled")
        native = core_options.expand("melonds_libretro.so", {option.key: option.values[0]}, "NDS")
        self.assertEqual(native, {option.key: option.values[0]})

    def test_the_vulkan_only_options_are_left_out(self):
        keys = [option.key for option in core_options.options_for_core("ppsspp_libretro.so", "PSP")]
        self.assertNotIn("ppsspp_texture_shader", keys)
        self.assertNotIn("ppsspp_mulitsample_level", keys)

    def test_the_graphics_api_is_still_pinned(self):
        self.assertEqual(core_options.fixed_options("pcsx2_libretro.so", "PS2"), {"pcsx2_renderer": "OpenGL"})
        self.assertEqual(
            core_options.fixed_options("azahar_libretro.so", "N3DS"), {"citra_graphics_api": "OpenGL"}
        )

    def test_every_graphics_label_and_value_key_exists_in_every_locale(self):
        from openemux.i18n import LOCALE_TRANSLATIONS

        keys = set()
        for name, description in core_options.GRAPHICS_LABELS.values():
            keys.update((name, description))
        for options in core_options.CORE_OPTIONS.values():
            for option in options:
                keys.update(option.value_label_keys.values())
        for locale, table in LOCALE_TRANSLATIONS.items():
            with self.subTest(locale):
                self.assertEqual(sorted(keys - set(table)), [])


class GameValuesTests(unittest.TestCase):
    """Issue 1530: a game's own values over its console's."""

    DOLPHIN = "dolphin_libretro.so"
    SCALE = "dolphin_efb_scale"

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.store = CoreOptionsStore(Path(self._tmp.name) / "core_options.config")

    def test_a_game_value_round_trips_and_wins_over_the_console(self):
        self.store.set_for_console("GC", self.DOLPHIN, self.SCALE, "2")
        self.assertEqual(self.store.set_for_rom("/g/a.iso", "GC", self.DOLPHIN, self.SCALE, "3"), {self.SCALE: "3"})
        self.assertEqual(self.store.effective("/g/a.iso", "GC", self.DOLPHIN), {self.SCALE: "3"})
        self.assertEqual(self.store.effective("/g/b.iso", "GC", self.DOLPHIN), {self.SCALE: "2"})
        self.assertEqual(self.store.effective(None, "GC", self.DOLPHIN), {self.SCALE: "2"})

    def test_the_original_value_on_a_game_is_a_choice_and_is_written(self):
        self.store.set_for_console("GC", self.DOLPHIN, self.SCALE, "3")
        self.store.set_for_rom("/g/a.iso", "GC", self.DOLPHIN, self.SCALE, "1")
        self.assertEqual(self.store.effective("/g/a.iso", "GC", self.DOLPHIN), {self.SCALE: "1"})

    def test_giving_the_value_back_follows_the_console_and_drops_the_entry(self):
        self.store.set_for_rom("/g/a.iso", "GC", self.DOLPHIN, self.SCALE, "3")
        self.store.set_for_rom("/g/a.iso", "GC", self.DOLPHIN, self.SCALE, None)
        self.assertEqual(self.store.game_values("/g/a.iso"), {})
        self.assertNotIn(core_options.GAMES, self.store.load())

    def test_a_value_or_option_the_core_does_not_know_is_refused(self):
        self.store.set_for_rom("/g/a.iso", "GC", self.DOLPHIN, self.SCALE, "99")
        self.store.set_for_rom("/g/a.iso", "GC", self.DOLPHIN, "nope", "1")
        self.assertEqual(self.store.game_values("/g/a.iso"), {})

    def test_another_core_does_not_carry_values_it_does_not_know(self):
        self.store.set_for_rom("/g/a.iso", "GC", self.DOLPHIN, self.SCALE, "3")
        self.assertEqual(self.store.get_for_rom("/g/a.iso", "GC", "gambatte_libretro.so"), {})

    def test_several_at_once(self):
        values = {self.SCALE: "2", "dolphin_widescreen_hack": "enabled"}
        self.assertEqual(self.store.set_many_for_rom("/g/a.iso", "GC", self.DOLPHIN, values), values)

    def test_a_game_follows_a_rename_and_goes_with_a_delete(self):
        self.store.set_for_rom("/g/a.iso", "GC", self.DOLPHIN, self.SCALE, "3")
        self.store.set_for_rom("/g/c.iso", "GC", self.DOLPHIN, self.SCALE, "2")
        self.store.repath_rom("/g/a.iso", "/g/b.iso")
        self.store.repath_rom("/g/none.iso", "/g/x.iso")
        self.assertEqual(sorted(self.store.rom_override_paths()), ["/g/b.iso", "/g/c.iso"])
        self.store.forget_rom("/g/b.iso")
        self.store.forget_rom("/g/none.iso")
        self.assertEqual(self.store.rom_override_paths(), ["/g/c.iso"])
        self.store.forget_rom("/g/c.iso")
        self.assertNotIn(core_options.GAMES, self.store.load())

    def test_a_damaged_games_entry_reads_as_nothing(self):
        self.store.save({core_options.GAMES: ["not", "a", "dict"]})
        self.assertEqual(self.store.rom_override_paths(), [])
        self.store.save({core_options.GAMES: {"/g/a.iso": "nope", "/g/b.iso": {"options": 3}}})
        self.assertEqual(self.store.game_values("/g/a.iso"), {})
        self.assertEqual(self.store.game_values("/g/b.iso"), {})
        self.store.set_for_rom("/g/a.iso", "GC", self.DOLPHIN, self.SCALE, "2")
        self.assertEqual(self.store.game_values("/g/a.iso"), {self.SCALE: "2"})

    def test_the_console_entries_ignore_the_games(self):
        self.store.set_for_rom("/g/a.iso", "GC", self.DOLPHIN, self.SCALE, "3")
        self.assertEqual(self.store.get_for_console("GC", self.DOLPHIN), {})


class OwningAKeyTests(unittest.TestCase):
    def test_an_owned_key_is_not_an_in_game_change(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "launch.opt"
            path.write_text('dolphin_efb_scale = "3"\nother = "b"\n', encoding="utf-8")
            launch = core_options.LaunchOptionsFile(str(path), {"dolphin_efb_scale": "1", "other": "a"}, (), None)
            self.assertEqual(launch.changes(), {"dolphin_efb_scale": "3", "other": "b"})
            launch.own({"dolphin_efb_scale": "3"})
            self.assertEqual(launch.changes(), {"other": "b"})


class EveryDsCoreScreenLayoutTests(unittest.TestCase):
    """Issue 1587: every DS and 3DS core has the layout switch, or has none on purpose."""

    NOODS = "noods_libretro.so"

    #: The DS and 3DS cores of the buildbot (every desktop platform's index)
    #: and of the .info files that claim "nds" or "3ds", 2026-12-30. The
    #: console's picker lists any of them that is installed.
    BUILDBOT = {
        "NDS": ("desmume", "desmume2015", "melonds", "melondsds", "noods"),
        "N3DS": ("azahar", "citra", "citra2018", "panda3ds", "azahar_splitscreen", "citra_canary", "trident"),
    }

    def _known_cores(self):
        from openemux.core.extra_cores import EXTRA_CORES
        from openemux.core.systems import get_system

        for console in ("NDS", "N3DS"):
            cores = {core_options.core_stem(core) for core in get_system(console)["runtime_core_candidates"]}
            cores.update(
                core_options.core_stem(core) for core, extra in EXTRA_CORES.items() if console in extra["consoles"]
            )
            cores.update(self.BUILDBOT[console])
            for core in sorted(cores):
                yield console, core

    def test_every_ds_and_3ds_core_has_a_layout_or_none_on_purpose(self):
        known = list(self._known_cores())
        self.assertIn(("NDS", "pokedaisy_ds"), known)
        for console, core in known:
            with self.subTest(console=console, core=core):
                filename = f"{core}_libretro.so"
                option = core_options.screen_layout_option(filename, console)
                if core_options.has_no_screen_layout(filename):
                    self.assertIsNone(option, "a core with a layout is listed as having none")
                    continue
                # The six, in the bar's order, each read back as itself.
                EveryDualScreenCoreHasALayoutTests._check(self, filename, console)

    def test_every_core_without_a_layout_says_why(self):
        for core, reason in core_options.NO_SCREEN_LAYOUT.items():
            with self.subTest(core=core):
                self.assertTrue(reason)
                self.assertNotIn(core, core_options.CORE_OPTIONS)
        self.assertFalse(core_options.has_no_screen_layout(self.NOODS))
        self.assertTrue(core_options.has_no_screen_layout("panda3ds_libretro.dll"))

    def test_noods_offers_the_six_layouts_with_both_of_its_keys(self):
        option = core_options.screen_layout_option(self.NOODS, "NDS")
        self.assertEqual(option.key, "noods_screenArrangement")
        self.assertEqual(option.default, "top_bottom")
        self.assertEqual(option.setting, "screen_layout")
        expected = {
            "top_bottom": ("Automatic", "Even"),
            "side_by_side": ("Horizontal", "Even"),
            "top_only": ("Single Screen", "Even"),
            "bottom_only": ("Single Screen", "Enlarge Bottom"),
            "large_top": ("Horizontal", "Enlarge Top"),
            "large_bottom": ("Horizontal", "Enlarge Bottom"),
        }
        for name, (arrangement, sizing) in expected.items():
            with self.subTest(layout=name):
                written = {"noods_screenArrangement": arrangement, "noods_screenSizing": sizing}
                self.assertEqual(core_options.layout_writes(option, name), written)
                self.assertEqual(core_options.collapse(option, written), name)
        self.assertEqual(core_options.option_keys(option), {"noods_screenArrangement", "noods_screenSizing"})

    def test_citra_2018_writes_its_own_layout_and_swap(self):
        option = core_options.screen_layout_option("citra2018_libretro.so", "N3DS")
        self.assertEqual(option.key, "citra2018_layout_option")
        self.assertEqual(core_options.layout_writes(option, "large_bottom"), {
            "citra2018_layout_option": "Large Screen, Small Screen", "citra2018_swap_screen": "Bottom"})
        self.assertEqual(core_options.options_folder("citra2018_libretro.so"), "Citra2018")
        self.assertEqual(
            core_options.launch_defaults("citra2018_libretro.so", "N3DS", {}),
            {"citra2018_mouse_touchscreen": "enabled"},
        )

    def test_desmume_2015_has_desmumes_layout(self):
        option = core_options.screen_layout_option("desmume2015_libretro.so", "NDS")
        self.assertIs(option, core_options.screen_layout_option(DESMUME, "NDS"))
        self.assertEqual(core_options.options_folder("desmume2015_libretro.so"), "DeSmuME 2015")
        self.assertEqual(
            core_options.launch_defaults("desmume2015_libretro.so", "NDS", {}), {"desmume_pointer_type": "touch"})

    def test_noods_own_layouts_collapse_to_none(self):
        option = core_options.screen_layout_option(self.NOODS, "NDS")
        # A pair of its own, set in RetroArch's menu, is none of ours.
        self.assertIsNone(core_options.collapse(option, {"noods_screenArrangement": "Vertical"}))
        self.assertIsNone(core_options.collapse(
            option, {"noods_screenArrangement": "Vertical", "noods_screenSizing": "Enlarge Top"}))

    def test_noods_own_defaults_are_top_and_bottom_and_never_written(self):
        # The .opt RetroArch writes holds the core's defaults: read back as
        # "Top and bottom", which sanitize then drops, as every core's default.
        option = core_options.screen_layout_option(self.NOODS, "NDS")
        defaults = {"noods_screenArrangement": "Automatic", "noods_screenSizing": "Even"}
        self.assertEqual(core_options.collapse(option, defaults), "top_bottom")
        self.assertEqual(core_options.sanitize(self.NOODS, {"noods_screenArrangement": "top_bottom"}, "NDS"), {})

    def test_a_noods_layout_expands_to_both_keys(self):
        self.assertEqual(
            core_options.expand(self.NOODS, {"noods_screenArrangement": "bottom_only"}, "NDS"),
            {"noods_screenArrangement": "Single Screen", "noods_screenSizing": "Enlarge Bottom"},
        )
        self.assertEqual(core_options.options_folder(self.NOODS), "NooDS")
        # One option: its whole key, which RetroArch writes into the file too.
        self.assertEqual(core_options.option_prefix(self.NOODS), "noods_screenArrangement")


class KeepingTheScreenLayoutTests(unittest.TestCase):
    """Issue 1574: the layout a DS or 3DS game ended on is the game's own."""

    ROM = "/roms/nds/game.nds"

    def setUp(self):
        self._dir = TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.base = Path(self._dir.name)
        self.runtime = self.base / "coreopts_nds_stamp.cfg"
        self.store = CoreOptionsStore(self.base / "core_options.config")

    def _launch(self, written, core=DESMUME, console="NDS", rom=ROM, owned=(), user_keys=()):
        self.runtime.write_text(core_options.render_options_file(written), encoding="utf-8")
        return core_options.LaunchOptionsFile(
            str(self.runtime), written, owned, None, user_keys=user_keys, rom_path=rom, console=console,
            core=core)

    def _ended(self, values):
        self.runtime.write_text(core_options.render_options_file(values), encoding="utf-8")

    def test_the_layout_keys_are_openemuxs(self):
        launch = self._launch({"desmume_screens_layout": "top/bottom"}, user_keys={"desmume_screens_layout"})
        self.assertIn("desmume_hybrid_showboth_screens", launch.owned)
        self.assertNotIn("desmume_screens_layout", launch.user_keys)
        self._ended({"desmume_screens_layout": "left/right", "desmume_hybrid_showboth_screens": "enabled"})
        self.assertEqual(launch.changes(), {})
        self.assertEqual(launch.user_changes(), {})

    def test_a_layout_chosen_in_the_game_is_kept_for_it(self):
        launch = self._launch({"desmume_screens_layout": "top/bottom"})
        self._ended({"desmume_screens_layout": "hybrid/bottom", "desmume_hybrid_showboth_screens": "disabled"})
        with self.assertLogs("openemux.core.core_options", level="INFO"):
            self.assertTrue(launch.keep_screen_layout(self.store))
        self.assertEqual(self.store.get_for_rom(self.ROM, "NDS", DESMUME), {"desmume_screens_layout": "hybrid/bottom"})

    def test_a_3ds_layout_is_kept_by_its_own_name(self):
        launch = self._launch({"citra_layout_option": "default"}, core="azahar_libretro.so", console="N3DS")
        self._ended({"citra_layout_option": "single_screen", "citra_swap_screen": "Bottom"})
        self.assertTrue(launch.keep_screen_layout(self.store))
        self.assertEqual(
            self.store.get_for_rom(self.ROM, "N3DS", "azahar_libretro.so"), {"citra_layout_option": "bottom_only"})

    def test_the_layout_it_started_on_is_not_kept(self):
        self.store.set_for_console("NDS", DESMUME, "desmume_screens_layout", "left/right")
        launch = self._launch({"desmume_screens_layout": "left/right"})
        self._ended({"desmume_screens_layout": "left/right"})
        self.assertFalse(launch.keep_screen_layout(self.store))
        self.assertEqual(self.store.game_values(self.ROM), {})

    def test_the_default_is_not_pinned_on_every_game(self):
        # Nothing chosen: the launch did not write the key, and the game ends
        # on the core's default.
        launch = self._launch({"desmume_pointer_type": "touch"})
        self._ended({"desmume_pointer_type": "touch", "desmume_screens_layout": "top/bottom"})
        self.assertFalse(launch.keep_screen_layout(self.store))
        self.assertEqual(self.store.game_values(self.ROM), {})

    def test_back_to_the_launchs_layout_after_the_pause_menu_chose_another(self):
        # Review of issue 1574: the pause menu stored Side by side during
        # play; the bar then went back to Top and bottom, where the game ends.
        launch = self._launch({"desmume_screens_layout": "top/bottom"})
        self.store.set_for_rom(self.ROM, "NDS", DESMUME, "desmume_screens_layout", "left/right")
        self._ended({"desmume_screens_layout": "top/bottom"})
        self.assertTrue(launch.keep_screen_layout(self.store))
        self.assertEqual(self.store.get_for_rom(self.ROM, "NDS", DESMUME)["desmume_screens_layout"], "top/bottom")

    def test_a_store_that_cannot_be_read_counts_as_nothing_kept(self):
        launch = self._launch({"desmume_screens_layout": "top/bottom"})
        self._ended({"desmume_screens_layout": "left/right"})
        with mock.patch.object(self.store, "effective", side_effect=ValueError("bad")):
            self.assertTrue(launch.keep_screen_layout(self.store))

    def test_the_3ds_layouts_after_a_bottom_one_put_the_top_screen_back(self):
        option = core_options.screen_layout_option("azahar_libretro.so", "N3DS")
        for name in ("top_bottom", "side_by_side"):
            self.assertEqual(core_options.layout_writes(option, name)["citra_swap_screen"], "Top")

    def test_a_layout_the_bar_does_not_offer_is_left_alone(self):
        launch = self._launch({"desmume_screens_layout": "top/bottom"})
        self._ended({"desmume_screens_layout": "bottom/top"})
        self.assertFalse(launch.keep_screen_layout(self.store))

    def test_nothing_to_keep_without_a_store_a_file_or_a_layout(self):
        launch = self._launch({"desmume_screens_layout": "top/bottom"})
        self.assertFalse(launch.keep_screen_layout(None))
        self.runtime.unlink()
        self.assertFalse(launch.keep_screen_layout(self.store))
        other = self._launch({"gambatte_gb_colorization": "auto"}, core="gambatte_libretro.so", console="GB")
        self.assertIsNone(other.layout)
        self.assertFalse(other.keep_screen_layout(self.store))
        no_game = self._launch({"desmume_screens_layout": "top/bottom"}, rom=None)
        self.assertIsNone(no_game.layout)

    def test_a_store_that_cannot_be_written_is_reported_not_raised(self):
        launch = self._launch({"desmume_screens_layout": "top/bottom"})
        self._ended({"desmume_screens_layout": "top only"})
        with mock.patch.object(self.store, "set_for_rom", side_effect=OSError("read-only")), \
                self.assertLogs("openemux.core.core_options", level="WARNING"):
            self.assertFalse(launch.keep_screen_layout(self.store))
