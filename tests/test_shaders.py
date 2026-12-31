import unittest
import tempfile
from unittest import mock
import os
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from openemux.core.shaders import (
    DISABLED_SHADER_ID,
    ShaderCatalog,
    ShaderConfigStore,
    resolve_default_shader_id,
)
from tests.platform_marks import IS_WINDOWS

from tests.platform_marks import pin_not_macos

# Written as "IS_WINDOWS False means Linux"; macOS has its own tests.
setUpModule, tearDownModule = pin_not_macos("openemux.core.video_driver")


class ShaderConfigStoreTests(unittest.TestCase):
    def test_defaults_follow_console_rules(self):
        with TemporaryDirectory() as tmp_dir:
            store = ShaderConfigStore(config_file=Path(tmp_dir) / "shaders.config")
            self.assertEqual(store.get_console_shader("GBA"), "dot")
            self.assertEqual(store.get_console_shader("FC"), "geom-crt")

    def test_override_persists_and_reset_restores(self):
        with TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "shaders.config"
            store = ShaderConfigStore(config_file=cfg_path)
            store.set_console_shader("FC", "zfast-crt")
            reloaded = ShaderConfigStore(config_file=cfg_path)
            self.assertEqual(reloaded.get_console_shader("FC"), "zfast-crt")
            reloaded.reset_defaults()
            self.assertEqual(reloaded.get_console_shader("FC"), "geom-crt")

    def test_show_all_flag_persists(self):
        with TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "shaders.config"
            store = ShaderConfigStore(config_file=cfg_path)
            store.set_show_all_shaders(True)
            self.assertTrue(ShaderConfigStore(config_file=cfg_path).get_show_all_shaders())

    def test_rom_override_wins_over_console_and_persists(self):
        with TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "shaders.config"
            store = ShaderConfigStore(config_file=cfg_path)
            store.set_console_shader("SFC", "geom-crt")
            rom = "/games/SFC/Chrono Trigger.sfc"
            store.set_rom_shader(rom, "SFC", "disabled")

            reloaded = ShaderConfigStore(config_file=cfg_path)
            self.assertEqual(reloaded.get_rom_shader(rom), "disabled")
            self.assertEqual(reloaded.get_effective_shader(rom, "SFC"), "disabled")
            # A different game on the same console still follows the console.
            self.assertEqual(
                reloaded.get_effective_shader("/games/SFC/Other.sfc", "SFC"), "geom-crt"
            )

    def test_use_console_setting_clears_rom_override(self):
        with TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "shaders.config"
            store = ShaderConfigStore(config_file=cfg_path)
            rom = "/games/GBA/Metroid.gba"
            store.set_rom_shader(rom, "GBA", "zfast-crt")
            store.set_rom_shader(rom, "GBA", None)
            self.assertIsNone(store.get_rom_shader(rom))
            self.assertEqual(store.get_effective_shader(rom, "GBA"), "dot")

    def test_rom_override_equal_to_console_is_not_stored(self):
        with TemporaryDirectory() as tmp_dir:
            store = ShaderConfigStore(config_file=Path(tmp_dir) / "shaders.config")
            rom = "/games/FC/Contra.nes"
            # geom-crt is FC's default -- storing it as a ROM override is a no-op.
            store.set_rom_shader(rom, "FC", "geom-crt")
            self.assertIsNone(store.get_rom_shader(rom))

    def test_rom_override_follows_rename_and_drops_on_delete(self):
        with TemporaryDirectory() as tmp_dir:
            store = ShaderConfigStore(config_file=Path(tmp_dir) / "shaders.config")
            old, new = "/games/MD/Sonic.md", "/games/MD/Sonic 1.md"
            store.set_rom_shader(old, "MD", "disabled")
            store.repath_rom(old, new)
            self.assertIsNone(store.get_rom_shader(old))
            self.assertEqual(store.get_rom_shader(new), "disabled")
            store.forget_rom(new)
            self.assertIsNone(store.get_rom_shader(new))


class TheLcdEraConsolesStartWithNoShaderTests(unittest.TestCase):
    """GC, Wii, 3DS, Dreamcast, PSP and PS2 start with the raw picture (issue 1549)."""

    NO_SHADER = ("GC", "WII", "N3DS", "DC", "PSP", "PS2")

    def _store(self, tmp_dir):
        return ShaderConfigStore(config_file=Path(tmp_dir) / "shaders.config")

    def test_their_default_is_disabled(self):
        for console in self.NO_SHADER:
            with self.subTest(console=console):
                self.assertEqual(resolve_default_shader_id(console), DISABLED_SHADER_ID)
        # An alias reaches the same answer.
        self.assertEqual(resolve_default_shader_id("3ds"), DISABLED_SHADER_ID)

    def test_every_other_console_keeps_its_default(self):
        for console in ("GB", "GBC", "GBA", "POKEMINI", "NDS"):
            with self.subTest(console=console):
                self.assertEqual(resolve_default_shader_id(console), "dot")
        for console in ("FC", "SFC", "MD", "PS", "N64"):
            with self.subTest(console=console):
                self.assertEqual(resolve_default_shader_id(console), "geom-crt")

    def test_a_fresh_config_answers_disabled_for_them(self):
        with TemporaryDirectory() as tmp_dir:
            store = self._store(tmp_dir)
            for console in self.NO_SHADER:
                with self.subTest(console=console):
                    self.assertEqual(store.get_console_shader(console), DISABLED_SHADER_ID)
                    self.assertEqual(
                        store.get_effective_shader(f"/games/{console}/Game.iso", console),
                        DISABLED_SHADER_ID,
                    )

    def test_a_shader_the_user_picked_is_kept(self):
        with TemporaryDirectory() as tmp_dir:
            store = self._store(tmp_dir)
            store.set_console_shader("PS2", "zfast-crt")
            rom = "/games/GC/Game.iso"
            store.set_rom_shader(rom, "GC", "dot")
            reloaded = self._store(tmp_dir)
            self.assertEqual(reloaded.get_console_shader("PS2"), "zfast-crt")
            self.assertEqual(reloaded.get_effective_shader(rom, "GC"), "dot")
            self.assertEqual(reloaded.get_console_shader("GC"), DISABLED_SHADER_ID)

    def test_the_old_default_written_in_the_file_is_kept(self):
        # Nothing ever stored it (an override equal to the default was dropped),
        # but a file edited by hand may carry it: it is a pick, and stays one.
        with TemporaryDirectory() as tmp_dir:
            store = self._store(tmp_dir)
            store.config_file.write_text(
                "console_overrides:\n  GC: geom-crt\n  N3DS: dot\n", encoding="utf-8"
            )
            self.assertEqual(store.get_console_shader("GC"), "geom-crt")
            store.set_show_all_shaders(True)
            reloaded = self._store(tmp_dir).load()["console_overrides"]
            self.assertEqual(reloaded, {"GC": "geom-crt", "N3DS": "dot"})

    def test_picking_disabled_for_them_stores_nothing(self):
        with TemporaryDirectory() as tmp_dir:
            store = self._store(tmp_dir)
            store.set_console_shader("PSP", "disabled")
            store.set_console_shader("SFC", "disabled")
            overrides = self._store(tmp_dir).load()["console_overrides"]
            self.assertEqual(overrides, {"SFC": DISABLED_SHADER_ID})


class ShaderCatalogTests(unittest.TestCase):
    """Which preset a driver gets. The backend is not a preference (issue #366).

    ``.glslp`` is loadable only by ``gl`` and ``.slangp`` only by the
    Vulkan-era drivers, so "prefer glsl, fall back to slang" was right on Linux
    by accident and wrong on every Windows install, where RetroArch runs
    ``d3d11`` and quietly dropped the ``.glslp`` it was handed.
    """

    def _catalog_with_both_presets(self, tmp_dir, shader_id):
        runtime_dir = Path(tmp_dir) / "runtime"
        glsl_file = runtime_dir / "shaders_glsl" / "handheld" / f"{shader_id}.glslp"
        slang_file = runtime_dir / "shaders_slang" / "handheld" / f"{shader_id}.slangp"
        glsl_file.parent.mkdir(parents=True, exist_ok=True)
        slang_file.parent.mkdir(parents=True, exist_ok=True)
        glsl_file.write_text("glsl", encoding="utf-8")
        slang_file.write_text("slang", encoding="utf-8")
        return runtime_dir, glsl_file, slang_file

    def test_the_gl_driver_gets_the_glsl_preset(self):
        with TemporaryDirectory() as tmp_dir:
            shader_id = "openemux-dot-test"
            runtime_dir, glsl_file, _ = self._catalog_with_both_presets(tmp_dir, shader_id)
            catalog = ShaderCatalog(runtime_dir=runtime_dir)
            self.assertEqual(
                catalog.resolve_shader_path(shader_id, video_driver="gl"),
                str(glsl_file),
            )

    def test_a_d3d11_host_gets_the_slang_preset(self):
        with TemporaryDirectory() as tmp_dir:
            shader_id = "openemux-dot-test"
            runtime_dir, _, slang_file = self._catalog_with_both_presets(tmp_dir, shader_id)
            catalog = ShaderCatalog(runtime_dir=runtime_dir)
            for driver in ("d3d11", "d3d12", "vulkan", "glcore"):
                with self.subTest(driver=driver):
                    self.assertEqual(
                        catalog.resolve_shader_path(shader_id, video_driver=driver),
                        str(slang_file),
                    )

    def test_a_driver_never_gets_the_other_backend_as_a_fallback(self):
        # The old glsl-then-slang order made this look like a graceful
        # fallback. It is not: RetroArch discards the preset without a word,
        # which is the whole of issue #366.
        with TemporaryDirectory() as tmp_dir:
            shader_id = "openemux-dot-test"
            runtime_dir, glsl_file, slang_file = self._catalog_with_both_presets(
                tmp_dir, shader_id
            )
            slang_file.unlink()
            catalog = ShaderCatalog(runtime_dir=runtime_dir)
            self.assertIsNone(
                catalog.resolve_shader_path(shader_id, video_driver="d3d11")
            )

            slang_file.write_text("slang", encoding="utf-8")
            glsl_file.unlink()
            catalog = ShaderCatalog(runtime_dir=runtime_dir)
            self.assertIsNone(catalog.resolve_shader_path(shader_id, video_driver="gl"))

    def test_a_driver_with_no_shader_pipeline_gets_nothing(self):
        with TemporaryDirectory() as tmp_dir:
            shader_id = "openemux-dot-test"
            runtime_dir, _, _ = self._catalog_with_both_presets(tmp_dir, shader_id)
            catalog = ShaderCatalog(runtime_dir=runtime_dir)
            # An empty string is "nobody said", not "a driver with no
            # pipeline": that case is the next test.
            for driver in ("sdl2", "null", "d3d9"):
                with self.subTest(driver=driver):
                    self.assertIsNone(
                        catalog.resolve_shader_path(shader_id, video_driver=driver)
                    )

    def test_no_driver_named_means_the_one_this_platform_runs(self):
        with TemporaryDirectory() as tmp_dir:
            shader_id = "openemux-dot-test"
            runtime_dir, glsl_file, slang_file = self._catalog_with_both_presets(
                tmp_dir, shader_id
            )
            catalog = ShaderCatalog(runtime_dir=runtime_dir)
            expected = slang_file if IS_WINDOWS else glsl_file
            self.assertEqual(catalog.resolve_shader_path(shader_id), str(expected))

    def test_get_options_short_list_includes_disabled(self):
        catalog = ShaderCatalog(runtime_dir=Path("/tmp/does-not-matter"))
        options = catalog.get_options(show_all=False)
        self.assertGreaterEqual(len(options), 2)
        self.assertEqual(options[0][0], "disabled")


class WhatTheStoreRefusesToKeepTests(unittest.TestCase):
    def _store(self, tmp_dir):
        return ShaderConfigStore(config_file=Path(tmp_dir) / "shaders.config")

    def test_a_console_that_does_not_exist_has_no_shader_of_its_own(self):
        self.assertEqual(resolve_default_shader_id("JAGUAR"), DISABLED_SHADER_ID)

    def test_a_file_that_is_not_a_mapping_is_set_aside(self):
        with TemporaryDirectory() as tmp_dir:
            store = self._store(tmp_dir)
            store.config_file.write_text("- crt\n", encoding="utf-8")
            self.assertEqual(store.get_console_shader("FC"), "geom-crt")
            self.assertEqual(
                len(list(Path(tmp_dir).glob("shaders.config.broken-*"))), 1
            )

    def test_an_override_for_a_console_that_does_not_exist_is_dropped(self):
        with TemporaryDirectory() as tmp_dir:
            store = self._store(tmp_dir)
            store.config_file.write_text(
                "console_overrides:\n  JAGUAR: crt\n  FC: crt\n", encoding="utf-8"
            )
            self.assertEqual(store.load()["console_overrides"], {"FC": "crt"})

    def test_a_rom_override_with_no_path_is_dropped(self):
        with TemporaryDirectory() as tmp_dir:
            store = self._store(tmp_dir)
            store.config_file.write_text(
                'rom_overrides:\n  "": crt\n', encoding="utf-8"
            )
            self.assertEqual(store.load()["rom_overrides"], {})

    def test_setting_a_shader_on_a_console_that_does_not_exist_stores_nothing(self):
        with TemporaryDirectory() as tmp_dir:
            store = self._store(tmp_dir)
            store.set_console_shader("JAGUAR", "crt")
            self.assertEqual(store.load()["console_overrides"], {})

    def test_a_console_set_back_to_its_default_is_not_written_out(self):
        # Stating the default pins it against a later change of default.
        with TemporaryDirectory() as tmp_dir:
            store = self._store(tmp_dir)
            store.save({"console_overrides": {"FC": "geom-crt"}, "rom_overrides": {}})
            self.assertEqual(store.load()["console_overrides"], {})

    def test_a_rom_override_with_no_shader_is_not_written_out(self):
        with TemporaryDirectory() as tmp_dir:
            store = self._store(tmp_dir)
            store.save({"rom_overrides": {"/roms/SFC/Game.sfc": ""}})
            self.assertEqual(store.load()["rom_overrides"], {})


class TheFullShaderListTests(unittest.TestCase):
    """"Show all" lists what is installed, each preset once (issue #366)."""

    def test_a_preset_that_ships_in_both_backends_is_offered_once(self):
        with TemporaryDirectory() as tmp_dir:
            runtime_dir = Path(tmp_dir) / "runtime"
            for backend, suffix in (("shaders_glsl", ".glslp"), ("shaders_slang", ".slangp")):
                target = runtime_dir / backend / "handheld" / f"zfast-lcd{suffix}"
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("preset", encoding="utf-8")

            options = ShaderCatalog(runtime_dir=runtime_dir).get_options(show_all=True)

        ids = [shader_id for shader_id, _label in options]
        self.assertEqual(ids.count("zfast-lcd"), 1)
        self.assertEqual(ids[0], DISABLED_SHADER_ID)

    def test_a_preset_named_like_the_off_switch_does_not_appear_twice(self):
        # "none.slangp" ships in the RetroArch shader packs, and it normalises
        # to the same id as the "Disabled" row that always heads the list.
        with TemporaryDirectory() as tmp_dir:
            runtime_dir = Path(tmp_dir) / "runtime"
            target = runtime_dir / "shaders_slang" / "stock" / "none.slangp"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("preset", encoding="utf-8")

            options = ShaderCatalog(runtime_dir=runtime_dir).get_options(show_all=True)

        ids = [shader_id for shader_id, _label in options]
        self.assertEqual(ids.count(DISABLED_SHADER_ID), 1)


class AnIndexThatOutlivesItsPacksTests(unittest.TestCase):
    """A shader pack can land after the window opened (issue #442)."""

    def test_a_preset_installed_after_the_index_is_found_once_refreshed(self):
        with TemporaryDirectory() as tmp_dir:
            runtime_dir = Path(tmp_dir) / "runtime"
            catalog = ShaderCatalog(runtime_dir=runtime_dir)
            shader_id = "openemux-late-test"
            self.assertIsNone(catalog.resolve_shader_path(shader_id, video_driver="vulkan"))

            preset = runtime_dir / "shaders_slang" / "handheld" / f"{shader_id}.slangp"
            preset.parent.mkdir(parents=True, exist_ok=True)
            preset.write_text("slang", encoding="utf-8")
            self.assertIsNone(catalog.resolve_shader_path(shader_id, video_driver="vulkan"))

            catalog.refresh()
            self.assertEqual(
                catalog.resolve_shader_path(shader_id, video_driver="vulkan"), str(preset)
            )


class TheIndexOnDiskTests(unittest.TestCase):
    """The preset index cached beside the config (issue 904)."""

    def _packs(self, runtime_dir):
        glsl = Path(runtime_dir) / "shaders_glsl" / "crt"
        glsl.mkdir(parents=True)
        (glsl / "crt-geom.glslp").write_text("x", encoding="utf-8")
        return glsl

    def test_the_second_catalog_reads_the_index_instead_of_walking(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            self._packs(tmp_dir)
            cache = Path(tmp_dir) / "shaders_index.json"
            first = ShaderCatalog(runtime_dir=tmp_dir, project_root=tmp_dir, cache_file=cache)
            self.assertIn("crt-geom", first.list_available_shader_ids())
            self.assertTrue(cache.is_file())
            second = ShaderCatalog(runtime_dir=tmp_dir, project_root=tmp_dir, cache_file=cache)
            with mock.patch.object(second, "_build_index") as build:
                self.assertEqual(
                    second.resolve_shader_path("crt-geom", video_driver="gl"),
                    first.resolve_shader_path("crt-geom", video_driver="gl"),
                )
            build.assert_not_called()

    def test_a_directory_that_changed_rebuilds_the_index(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            glsl = self._packs(tmp_dir)
            cache = Path(tmp_dir) / "shaders_index.json"
            ShaderCatalog(runtime_dir=tmp_dir, project_root=tmp_dir, cache_file=cache).list_available_shader_ids()
            (glsl.parent / "lcd").mkdir()
            os.utime(glsl.parent, (1, 1))
            (glsl.parent / "lcd" / "lcd-grid.glslp").write_text("x", encoding="utf-8")
            later = ShaderCatalog(runtime_dir=tmp_dir, project_root=tmp_dir, cache_file=cache)
            self.assertIn("lcd-grid", later.list_available_shader_ids())

    def test_a_refresh_walks_again_whatever_the_stamps_say(self):
        # A pack extracted into a directory that already existed leaves its
        # mtime alone; refresh() is the updater's way to insist.
        with tempfile.TemporaryDirectory() as tmp_dir:
            glsl = self._packs(tmp_dir)
            cache = Path(tmp_dir) / "shaders_index.json"
            catalog = ShaderCatalog(runtime_dir=tmp_dir, project_root=tmp_dir, cache_file=cache)
            catalog.list_available_shader_ids()
            stamps = catalog._stamps()
            (glsl / "crt-lottes.glslp").write_text("x", encoding="utf-8")
            for base in stamps:
                os.utime(base, ns=(stamps[base], stamps[base]))
            catalog.refresh()
            self.assertIn("crt-lottes", catalog.list_available_shader_ids())
            # ...and the cache now knows it too.
            again = ShaderCatalog(runtime_dir=tmp_dir, project_root=tmp_dir, cache_file=cache)
            with mock.patch.object(again, "_build_index") as build:
                self.assertIn("crt-lottes", again.list_available_shader_ids())
            build.assert_not_called()

    def test_a_cache_that_cannot_be_read_is_set_aside(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            self._packs(tmp_dir)
            cache = Path(tmp_dir) / "shaders_index.json"
            cache.write_text("{not json", encoding="utf-8")
            catalog = ShaderCatalog(runtime_dir=tmp_dir, project_root=tmp_dir, cache_file=cache)
            self.assertIn("crt-geom", catalog.list_available_shader_ids())
            self.assertTrue(list(Path(tmp_dir).glob("shaders_index.json.broken-*")))

    def test_a_cache_of_another_shape_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            self._packs(tmp_dir)
            cache = Path(tmp_dir) / "shaders_index.json"
            for raw in ('[]', '{"version": 99}', '{"version": 1, "stamps": {}, "presets": "x"}'):
                cache.write_text(raw, encoding="utf-8")
                catalog = ShaderCatalog(runtime_dir=tmp_dir, project_root=tmp_dir, cache_file=cache)
                self.assertIn("crt-geom", catalog.list_available_shader_ids())

    def test_junk_entries_inside_a_valid_cache_are_skipped(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            self._packs(tmp_dir)
            cache = Path(tmp_dir) / "shaders_index.json"
            catalog = ShaderCatalog(runtime_dir=tmp_dir, project_root=tmp_dir, cache_file=cache)
            catalog.list_available_shader_ids()
            raw = json.loads(cache.read_text(encoding="utf-8"))
            raw["presets"]["junk"] = "not a mapping"
            raw["presets"]["crt-geom"]["slang"] = 42
            cache.write_text(json.dumps(raw), encoding="utf-8")
            again = ShaderCatalog(runtime_dir=tmp_dir, project_root=tmp_dir, cache_file=cache)
            self.assertNotIn("junk", again.list_available_shader_ids())
            self.assertIsNone(again.resolve_shader_path("crt-geom", video_driver="vulkan"))

    def test_a_cache_that_cannot_be_written_is_only_a_warning(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            self._packs(tmp_dir)
            blocker = Path(tmp_dir) / "blocked"
            blocker.write_text("a file, not a folder", encoding="utf-8")
            catalog = ShaderCatalog(
                runtime_dir=tmp_dir, project_root=tmp_dir, cache_file=blocker / "index.json"
            )
            with self.assertLogs("openemux.core.shaders", "WARNING"):
                self.assertIn("crt-geom", catalog.list_available_shader_ids())

    def test_without_a_cache_file_the_index_lives_in_memory_only(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            self._packs(tmp_dir)
            catalog = ShaderCatalog(runtime_dir=tmp_dir, project_root=tmp_dir)
            self.assertIn("crt-geom", catalog.list_available_shader_ids())
            self.assertEqual(list(Path(tmp_dir).glob("*.json")), [])


if __name__ == "__main__":
    unittest.main()
