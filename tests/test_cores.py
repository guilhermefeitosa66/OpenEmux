import os
import unittest
from unittest import mock
from pathlib import Path
from tempfile import TemporaryDirectory

from openemux.core import cores as cores_module
from openemux.core.cores import (
    CoreCatalog,
    CoreConfigStore,
    core_search_dirs,
    parse_core_info,
)
from openemux.core.platform import CORE_SUFFIX, core_stem


def _core_name(stem):
    """A core filename spelled the way this platform resolves it.

    ``.so`` on Linux, ``.dll`` on Windows. The catalogs in ``systems.py`` keep
    the ``.so`` spelling and the extension is applied at lookup time, so a
    fixture that hardcoded ``.so`` would pass on Linux and match nothing on
    Windows (issue #118).
    """
    return f"{stem}_libretro{CORE_SUFFIX}"


def _write_core(base, filename, info_fields=None):
    (base / filename).write_text("", encoding="utf-8")
    if info_fields is not None:
        stem = core_stem(filename)
        lines = [f'{k} = "{v}"' for k, v in info_fields.items()]
        (base / f"{stem}.info").write_text("\n".join(lines), encoding="utf-8")


class CoreCatalogTests(unittest.TestCase):
    def test_display_name_from_info_corename(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            _write_core(base, _core_name("snes9x"), {"corename": "Snes9x"})
            catalog = CoreCatalog(core_dirs=[base])
            self.assertEqual(catalog.display_name_for(_core_name("snes9x")), "Snes9x")

    def test_display_name_falls_back_to_humanized_filename(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            _write_core(base, _core_name("bsnes"))  # no .info
            catalog = CoreCatalog(core_dirs=[base])
            self.assertEqual(catalog.display_name_for(_core_name("bsnes")), "Bsnes")

    def test_a_core_that_is_not_installed_is_still_named(self):
        # A console override or a ROM's chosen core can name a core this
        # machine does not have; the label falls back to its filename.
        with TemporaryDirectory() as tmp_dir:
            catalog = CoreCatalog(core_dirs=[Path(tmp_dir)])
            self.assertEqual(catalog.display_name_for(_core_name("mesen")), "Mesen")
            self.assertEqual(catalog.display_name_for(""), "")

    def test_cores_for_console_lists_candidates_first(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            # SFC candidates are snes9x then bsnes; mesen-s matches via database.
            _write_core(base, _core_name("snes9x"), {"corename": "Snes9x"})
            _write_core(base, _core_name("bsnes"), {"corename": "bsnes"})
            _write_core(
                base,
                _core_name("mesen-s"),
                {
                    "corename": "Mesen-S",
                    "database": "Nintendo - Super Nintendo Entertainment System",
                },
            )
            # An unrelated core must not appear.
            _write_core(base, _core_name("mgba"), {"corename": "mGBA"})

            catalog = CoreCatalog(core_dirs=[base])
            names = [c.filename for c in catalog.cores_for_console("SFC")]
            self.assertEqual(names[:2], [_core_name("snes9x"), _core_name("bsnes")])
            self.assertIn(_core_name("mesen-s"), names)
            self.assertNotIn(_core_name("mgba"), names)

    def test_cores_for_console_empty_when_none_installed(self):
        with TemporaryDirectory() as tmp_dir:
            catalog = CoreCatalog(core_dirs=[Path(tmp_dir)])
            self.assertEqual(catalog.cores_for_console("SFC"), [])

    def test_info_and_so_may_live_in_separate_dirs(self):
        with TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            so_dir = root / "flatpak"
            info_dir = root / "config"
            so_dir.mkdir()
            info_dir.mkdir()
            (so_dir / _core_name("snes9x")).write_text("", encoding="utf-8")
            (info_dir / "snes9x_libretro.info").write_text(
                'corename = "Snes9x"', encoding="utf-8"
            )
            catalog = CoreCatalog(core_dirs=[info_dir, so_dir])
            self.assertEqual(catalog.display_name_for(_core_name("snes9x")), "Snes9x")
            self.assertTrue(catalog.is_installed(_core_name("snes9x")))


class OptionalCoresInThePickersTests(unittest.TestCase):
    """PokeDaisy is offered before it is downloaded (issue 1025)."""

    def test_not_installed_optional_cores_are_offered_with_the_label(self):
        with TemporaryDirectory() as tmp_dir:
            catalog = CoreCatalog(core_dirs=[Path(tmp_dir)])
            catalog.downloadable_label = lambda name: f"{name} [get]"
            offered = catalog.downloadable_for_console("GBA")
            self.assertEqual([c.filename for c in offered], ["pokedaisy_gba_libretro" + CORE_SUFFIX])
            self.assertEqual(offered[0].display_name, "PokeDaisy (Game Boy Advance) [get]")
            self.assertFalse(offered[0].installed)
            self.assertEqual(catalog.downloadable_for_console("SFC"), [])
            self.assertEqual(
                catalog.display_name_for("pokedaisy_gba_libretro" + CORE_SUFFIX), "PokeDaisy (Game Boy Advance)"
            )

    def test_an_installed_one_is_listed_even_without_its_info(self):
        with TemporaryDirectory() as tmp_dir:
            (Path(tmp_dir) / ("pokedaisy_gba_libretro" + CORE_SUFFIX)).write_bytes(b"")
            catalog = CoreCatalog(core_dirs=[Path(tmp_dir)])
            self.assertEqual(
                [c.filename for c in catalog.cores_for_console("GBA")], ["pokedaisy_gba_libretro" + CORE_SUFFIX]
            )
            self.assertEqual(catalog.cores_for_console("SFC"), [])

    def test_nothing_is_offered_where_nothing_can_be_downloaded(self):
        with TemporaryDirectory() as tmp_dir:
            catalog = CoreCatalog(core_dirs=[Path(tmp_dir)])
            catalog.offer_downloads = False
            self.assertEqual(catalog.downloadable_for_console("GBA"), [])

    def test_an_installed_one_is_no_longer_downloadable(self):
        with TemporaryDirectory() as tmp_dir:
            (Path(tmp_dir) / ("pokedaisy_gba_libretro" + CORE_SUFFIX)).write_bytes(b"")
            catalog = CoreCatalog(core_dirs=[Path(tmp_dir)])
            self.assertEqual(catalog.downloadable_for_console("GBA"), [])
            self.assertTrue(catalog.installed()["pokedaisy_gba_libretro" + CORE_SUFFIX].installed)


class TheOptInCoreTests(unittest.TestCase):
    """FinalBurn Neo is offered, never fetched on the user's behalf (issue 1142)."""

    def test_it_is_offered_for_arcade_until_it_is_installed(self):
        with TemporaryDirectory() as tmp_dir:
            catalog = CoreCatalog(core_dirs=[Path(tmp_dir)])
            offered = catalog.downloadable_for_console("ARCADE")
            self.assertEqual([core.filename for core in offered], ["fbneo_libretro" + CORE_SUFFIX])
            self.assertEqual(offered[0].display_name, "FinalBurn Neo")
            self.assertFalse(offered[0].installed)
            self.assertEqual(catalog.display_name_for("fbneo_libretro" + CORE_SUFFIX), "FinalBurn Neo")
            (Path(tmp_dir) / ("fbneo_libretro" + CORE_SUFFIX)).write_bytes(b"")
            catalog.refresh()
            self.assertEqual(catalog.downloadable_for_console("ARCADE"), [])
            self.assertEqual(
                [core.filename for core in catalog.cores_for_console("ARCADE")],
                ["fbneo_libretro" + CORE_SUFFIX],
            )

    def test_the_sweep_leaves_it_out_though_its_info_names_arcade(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "fbneo_libretro.info").write_text(
                'database = "FBNeo - Arcade Games"\n', encoding="utf-8"
            )
            wanted = cores_module.pickable_core_filenames([base])
        self.assertNotIn("fbneo_libretro" + CORE_SUFFIX, wanted)


class PickableCoresTests(unittest.TestCase):
    """What the deferred sweep fetches: the cores a picker would list (issue 908)."""

    def test_curated_cores_are_always_wanted(self):
        with TemporaryDirectory() as tmp:
            wanted = cores_module.pickable_core_filenames([Path(tmp)])
        for name in cores_module.curated_core_filenames():
            self.assertIn(name, wanted)

    def test_a_core_whose_info_names_a_supported_system_is_wanted(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "bsnes_hd_beta_libretro.info").write_text(
                'database = "Nintendo - Super Nintendo Entertainment System"\n', encoding="utf-8"
            )
            (base / "mame2003_libretro.info").write_text(
                'database = "MAME 2003"\n', encoding="utf-8"
            )
            (base / "notes.txt").write_text("x", encoding="utf-8")
            wanted = cores_module.pickable_core_filenames([base, base / "missing"])
        self.assertIn("bsnes_hd_beta_libretro" + CORE_SUFFIX, wanted)
        self.assertNotIn("mame2003_libretro" + CORE_SUFFIX, wanted)

    def test_the_first_directory_with_an_info_file_answers_for_it(self):
        with TemporaryDirectory() as tmp:
            first, second = Path(tmp) / "a", Path(tmp) / "b"
            first.mkdir()
            second.mkdir()
            (first / "x_libretro.info").write_text('database = "MAME"\n', encoding="utf-8")
            (second / "x_libretro.info").write_text(
                'database = "Nintendo - Game Boy"\n', encoding="utf-8"
            )
            wanted = cores_module.pickable_core_filenames([first, second])
        self.assertNotIn("x_libretro" + CORE_SUFFIX, wanted)


class TheCatalogCacheTests(unittest.TestCase):
    """The scan is kept beside the config and reloaded while the directories stand still."""

    def _catalog(self, base):
        cores_dir = base / "cores"
        cores_dir.mkdir(exist_ok=True)
        _write_core(cores_dir, _core_name("snes9x"), {"corename": "Snes9x", "database": "Nintendo - SNES", "display_version": "1.62"})
        return CoreCatalog(core_dirs=[cores_dir], cache_file=base / "cores_catalog.json")

    def test_the_scan_is_written_once_and_read_back_without_parsing(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            first = self._catalog(base)
            self.assertEqual(first.display_name_for(_core_name("snes9x")), "Snes9x")
            self.assertTrue((base / "cores_catalog.json").exists())
            second = CoreCatalog(core_dirs=first.core_dirs, cache_file=base / "cores_catalog.json")
            with mock.patch.object(cores_module, "parse_core_info", side_effect=AssertionError("parsed")):
                core = second.installed()[_core_name("snes9x")]
        self.assertEqual((core.display_name, core.database, core.version), ("Snes9x", "Nintendo - SNES", "1.62"))
        self.assertTrue(core.path.endswith(_core_name("snes9x")))

    def test_a_directory_that_moved_invalidates_the_cache(self):
        import os, time

        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            first = self._catalog(base)
            first.installed()
            old = time.time() - 100
            os.utime(base / "cores", (old, old))
            second = CoreCatalog(core_dirs=first.core_dirs, cache_file=base / "cores_catalog.json")
            with mock.patch.object(cores_module, "parse_core_info", wraps=cores_module.parse_core_info) as parse:
                second.installed()
            self.assertEqual(parse.call_count, 1)

    def test_a_broken_cache_is_set_aside_and_the_scan_runs(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            catalog = self._catalog(base)
            (base / "cores_catalog.json").write_text("{broken", encoding="utf-8")
            self.assertIn(_core_name("snes9x"), catalog.installed())
            self.assertTrue((base / "cores_catalog.json").exists())  # rewritten
            catalog.refresh()
            (base / "cores_catalog.json").write_text('{"version": 0, "stamps": {}, "cores": {}}', encoding="utf-8")
            self.assertIn(_core_name("snes9x"), catalog.installed())

    def test_a_directory_that_is_not_there_has_no_stamp(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            catalog = self._catalog(base)
            catalog.core_dirs.append(base / "nowhere")
            self.assertEqual(list(catalog._stamps()), [str(base / "cores")])

    def test_without_a_cache_file_the_catalog_scans_as_before(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "cores").mkdir()
            _write_core(base / "cores", _core_name("snes9x"), {"corename": "Snes9x"})
            catalog = CoreCatalog(core_dirs=[base / "cores"])
            self.assertFalse(catalog.is_ready())
            catalog.warm_up()
            self.assertTrue(catalog.is_ready())
            self.assertEqual(os.listdir(tmp), ["cores"])

    def test_a_cache_that_cannot_be_written_is_not_an_error(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "cores").mkdir()
            _write_core(base / "cores", _core_name("snes9x"), {"corename": "Snes9x"})
            blocked = base / "blocked"
            blocked.write_text("x", encoding="utf-8")
            catalog = CoreCatalog(core_dirs=[base / "cores"], cache_file=blocked / "cores_catalog.json")
            self.assertIn(_core_name("snes9x"), catalog.installed())

    def test_two_threads_asking_at_once_scan_once(self):
        from concurrent.futures import ThreadPoolExecutor

        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            catalog = self._catalog(base)
            with mock.patch.object(catalog, "_scan", wraps=catalog._scan) as scan:
                with ThreadPoolExecutor(max_workers=4) as pool:
                    list(pool.map(lambda _i: catalog.installed(), range(8)))
            self.assertEqual(scan.call_count, 1)


class CoreConfigStoreTests(unittest.TestCase):
    def test_rom_override_persists(self):
        with TemporaryDirectory() as tmp_dir:
            cfg = Path(tmp_dir) / "cores.config"
            store = CoreConfigStore(config_file=cfg)
            store.set_rom_core("/g/SFC/ct.sfc", _core_name("bsnes"))
            self.assertEqual(
                CoreConfigStore(config_file=cfg).get_rom_core("/g/SFC/ct.sfc"),
                _core_name("bsnes"),
            )

    def test_none_clears_override(self):
        with TemporaryDirectory() as tmp_dir:
            store = CoreConfigStore(config_file=Path(tmp_dir) / "cores.config")
            rom = "/g/SFC/ct.sfc"
            store.set_rom_core(rom, _core_name("bsnes"))
            store.set_rom_core(rom, None)
            self.assertIsNone(store.get_rom_core(rom))

    def test_override_follows_rename_and_drops_on_delete(self):
        with TemporaryDirectory() as tmp_dir:
            store = CoreConfigStore(config_file=Path(tmp_dir) / "cores.config")
            old, new = "/g/SFC/a.sfc", "/g/SFC/b.sfc"
            store.set_rom_core(old, _core_name("snes9x"))
            store.repath_rom(old, new)
            self.assertIsNone(store.get_rom_core(old))
            self.assertEqual(store.get_rom_core(new), _core_name("snes9x"))
            store.forget_rom(new)
            self.assertIsNone(store.get_rom_core(new))


class ParseCoreInfoTests(unittest.TestCase):
    def test_parses_quoted_fields(self):
        with TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "x.info"
            path.write_text(
                'corename = "Snes9x"\n'
                'database = "Nintendo - SNES|Nintendo - Satellaview"\n'
                "unrelated = 3\n",
                encoding="utf-8",
            )
            fields = parse_core_info(path)
            self.assertEqual(fields["corename"], "Snes9x")
            self.assertIn("Satellaview", fields["database"])
            self.assertNotIn("unrelated", fields)


class AnInfoFileThatCannotBeReadTests(unittest.TestCase):
    def test_a_missing_file_yields_no_fields_rather_than_raising(self):
        # The .info sits beside the core and is often simply not shipped.
        self.assertEqual(parse_core_info(Path("/nowhere/at/all.info")), {})

    def test_a_line_that_is_not_a_field_is_skipped(self):
        with TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "x.info"
            path.write_text(
                "# a comment\n\ncorename = \"Snes9x\"\n", encoding="utf-8"
            )
            self.assertEqual(parse_core_info(path), {"corename": "Snes9x"})


class WhereCoresAreLookedForTests(unittest.TestCase):
    def test_the_checkout_contributes_its_vendored_directory(self):
        dirs = [str(d) for d in core_search_dirs("/checkout")]
        self.assertIn(str(Path("/checkout") / "vendors" / "retroarch-assets" / "cores"), dirs)

    def test_the_windows_bundle_keeps_its_cores_beside_the_executable(self):
        # Portable mode: %APPDATA% belongs to the user's own RetroArch, and
        # the updater must not download into it.
        with mock.patch.object(cores_module, "bundled_core_dir",
                               return_value=Path("/bundle/cores")):
            dirs = [str(d) for d in core_search_dirs("/checkout")]
        self.assertIn("/bundle/cores", dirs)

    def test_the_flatpak_searches_only_its_own_retroarchs_folder(self):
        # The host's cores and the Flathub RetroArch's are built against other
        # libraries than the runtime's (issue 1558).
        own = Path("/sandbox/config/retroarch")
        with mock.patch.object(cores_module, "flatpak_retroarch_dir", return_value=own), \
                mock.patch.object(cores_module, "system_core_dirs", return_value=["/usr/lib/libretro"]):
            dirs = core_search_dirs("/app")
        self.assertEqual(dirs, [own / "cores", Path("/usr/lib/libretro")])

    def test_without_a_checkout_only_the_installed_locations_are_searched(self):
        dirs = [str(d) for d in core_search_dirs()]
        self.assertFalse(any("retroarch-assets" in d for d in dirs))


class WhereACoreIsOnDiskTests(unittest.TestCase):
    def test_an_installed_core_answers_with_its_path(self):
        with TemporaryDirectory() as tmp_dir:
            cores_dir = Path(tmp_dir) / "cores"
            cores_dir.mkdir()
            name = _core_name("snes9x")
            (cores_dir / name).write_bytes(b"core")
            catalog = CoreCatalog(core_dirs=[cores_dir])
            self.assertEqual(catalog.path_for(name), str(cores_dir / name))

    def test_a_core_that_is_not_installed_has_no_path(self):
        with TemporaryDirectory() as tmp_dir:
            catalog = CoreCatalog(core_dirs=[Path(tmp_dir)])
            self.assertIsNone(catalog.path_for(_core_name("snes9x")))


class ACatalogThatOutlivesItsScanTests(unittest.TestCase):
    """Cores arrive after the window opens now (issue #442)."""

    def test_a_core_installed_after_the_scan_appears_once_refreshed(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            catalog = CoreCatalog(core_dirs=[base])
            self.assertFalse(catalog.is_installed(_core_name("snes9x")))

            _write_core(base, _core_name("snes9x"), {"corename": "Snes9x"})
            # Cached: the scan is not repeated on every question.
            self.assertFalse(catalog.is_installed(_core_name("snes9x")))

            catalog.refresh()
            self.assertTrue(catalog.is_installed(_core_name("snes9x")))
            self.assertEqual(catalog.display_name_for(_core_name("snes9x")), "Snes9x")



class CoreIdentityTests(unittest.TestCase):
    """The corename + display_version a save state is tied to (issue #588)."""

    def catalog(self, tmp_dir):
        base = Path(tmp_dir)
        _write_core(base, _core_name("snes9x"), {"corename": "Snes9x", "display_version": "1.62.3"})
        _write_core(base, _core_name("snes9x2010"), {"corename": "Snes9x", "display_version": "1.52.4"})
        _write_core(base, _core_name("noversion"), {"corename": "NoVersion"})
        _write_core(base, _core_name("bare"))
        return CoreCatalog(core_dirs=[base])

    def test_display_version_is_parsed(self):
        with TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "x.info"
            path.write_text('display_version = "v1.2"\n', encoding="utf-8")
            self.assertEqual(parse_core_info(path)["display_version"], "v1.2")

    def test_identity_for(self):
        with TemporaryDirectory() as tmp_dir:
            catalog = self.catalog(tmp_dir)
            self.assertEqual(catalog.identity_for(_core_name("snes9x")), ("Snes9x", "1.62.3"))
            self.assertEqual(catalog.identity_for(_core_name("noversion")), ("NoVersion", ""))
            self.assertEqual(catalog.identity_for(_core_name("bare")), ("", ""))
            self.assertEqual(catalog.identity_for(_core_name("missing")), ("", ""))
            self.assertEqual(catalog.identity_for(None), ("", ""))

    def test_find_by_identity_is_exact(self):
        with TemporaryDirectory() as tmp_dir:
            catalog = self.catalog(tmp_dir)
            self.assertEqual(catalog.find_by_identity("Snes9x", "1.52.4").filename, _core_name("snes9x2010"))
            self.assertIsNone(catalog.find_by_identity("snes9x", "1.62.3"))
            self.assertIsNone(catalog.find_by_identity("Snes9x", "1.62"))
            self.assertIsNone(catalog.find_by_identity("NoVersion", ""))
            self.assertIsNone(catalog.find_by_identity("", ""))

    def test_find_by_name(self):
        with TemporaryDirectory() as tmp_dir:
            catalog = self.catalog(tmp_dir)
            # Two cores share the name: the first filename wins, every time.
            self.assertEqual(catalog.find_by_name("Snes9x").filename, _core_name("snes9x2010"))
            self.assertEqual(catalog.find_by_name("NoVersion").filename, _core_name("noversion"))
            self.assertIsNone(catalog.find_by_name("Genesis Plus GX"))
            self.assertIsNone(catalog.find_by_name(""))


if __name__ == "__main__":
    unittest.main()


class TheVersionAPickerShowsTests(unittest.TestCase):
    """A core's version beside its name, "melonDS v1.1" (issue 1405)."""

    def test_a_number_gets_a_lowercase_v(self):
        self.assertEqual(cores_module.shown_core_version("1.61"), "v1.61")
        self.assertEqual(cores_module.shown_core_version("0.10-dev"), "v0.10-dev")

    def test_a_v_the_core_wrote_is_never_doubled(self):
        self.assertEqual(cores_module.shown_core_version("v1.7.4"), "v1.7.4")
        self.assertEqual(cores_module.shown_core_version("V2.0"), "v2.0")

    def test_any_other_spelling_is_shown_as_given(self):
        self.assertEqual(cores_module.shown_core_version("r24"), "r24")
        self.assertEqual(cores_module.shown_core_version("Version X"), "Version X")

    def test_whitespace_is_collapsed(self):
        self.assertEqual(cores_module.shown_core_version("  1.0 \t (a1b2c3) "), "v1.0 (a1b2c3)")

    def test_placeholders_and_nothing_are_no_version(self):
        for value in ("", None, "   ", "Git", "git", "GIT", "SVN", "hg", "Unknown", "N/A", "-"):
            with self.subTest(value=value):
                self.assertEqual(cores_module.shown_core_version(value), "")

    def test_a_long_version_ends_in_an_ellipsis(self):
        shown = cores_module.shown_core_version("v105 (Super Famicom Balanced)")
        self.assertEqual(len(shown), cores_module.MAX_SHOWN_VERSION)
        self.assertEqual(shown, "v105 (Super Famicom\u2026")


class TheCoreLabelTests(unittest.TestCase):
    """One helper names a core in every picker (issue 1405)."""

    def _catalog(self, base, fields):
        _write_core(base, _core_name("snes9x"), fields)
        return CoreCatalog(core_dirs=[base])

    def test_the_label_is_the_name_and_the_version(self):
        with TemporaryDirectory() as tmp_dir:
            catalog = self._catalog(Path(tmp_dir), {"corename": "Snes9x", "display_version": "1.61"})
            core = catalog.installed()[_core_name("snes9x")]
            self.assertEqual(catalog.label(core), "Snes9x v1.61")
            self.assertEqual(catalog.label_for(_core_name("snes9x")), "Snes9x v1.61")

    def test_the_window_sets_the_pattern(self):
        with TemporaryDirectory() as tmp_dir:
            catalog = self._catalog(Path(tmp_dir), {"corename": "Snes9x", "display_version": "1.61"})
            catalog.version_label = lambda name, version: f"{version} / {name}"
            self.assertEqual(catalog.label_for(_core_name("snes9x")), "v1.61 / Snes9x")

    def test_no_usable_version_is_the_name_alone(self):
        for fields in ({"corename": "Snes9x"}, {"corename": "Snes9x", "display_version": "Git"}):
            with self.subTest(fields=fields), TemporaryDirectory() as tmp_dir:
                catalog = self._catalog(Path(tmp_dir), fields)
                self.assertEqual(catalog.label_for(_core_name("snes9x")), "Snes9x")

    def test_no_info_file_is_the_humanized_name_alone(self):
        with TemporaryDirectory() as tmp_dir:
            catalog = self._catalog(Path(tmp_dir), None)
            self.assertEqual(catalog.label_for(_core_name("snes9x")), "Snes9X")

    def test_a_core_not_on_disk_is_named_as_before(self):
        with TemporaryDirectory() as tmp_dir:
            catalog = CoreCatalog(core_dirs=[Path(tmp_dir)])
            self.assertEqual(catalog.label_for(""), "")
            self.assertEqual(
                catalog.label_for("pokedaisy_gba_libretro" + CORE_SUFFIX), "PokeDaisy (Game Boy Advance)"
            )

    def test_a_downloadable_core_has_no_version(self):
        with TemporaryDirectory() as tmp_dir:
            catalog = CoreCatalog(core_dirs=[Path(tmp_dir)])
            offered = catalog.downloadable_for_console("GBA")[0]
            offered.version = "1.0"
            self.assertEqual(catalog.label(offered), offered.display_name)

    def test_an_updated_core_shows_its_new_version_after_a_refresh(self):
        with TemporaryDirectory() as tmp_dir, TemporaryDirectory() as cache_dir:
            base = Path(tmp_dir)
            _write_core(base, _core_name("snes9x"), {"corename": "Snes9x", "display_version": "1.61"})
            catalog = CoreCatalog(core_dirs=[base], cache_file=Path(cache_dir) / "catalog.json")
            self.assertEqual(catalog.label_for(_core_name("snes9x")), "Snes9x v1.61")
            # An update renames the new build in and rewrites its .info.
            (base / "snes9x_libretro.info").write_text(
                'corename = "Snes9x"\ndisplay_version = "1.62"', encoding="utf-8"
            )
            new_build = base / "incoming.tmp"
            new_build.write_bytes(b"new")
            os.replace(new_build, base / _core_name("snes9x"))
            stat = base.stat()
            os.utime(base, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
            catalog.refresh()
            self.assertEqual(catalog.label_for(_core_name("snes9x")), "Snes9x v1.62")
