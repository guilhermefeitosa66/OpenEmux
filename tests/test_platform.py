"""Tests for openemux.core.platform, the OS-difference layer added by issue #118.

Everything here runs on both platforms. Where a Windows-specific answer is
under test, the platform flag is patched rather than the host being asked, so
Linux CI covers the Windows behaviour too -- otherwise the Windows paths would
only ever be exercised on a Windows machine, which is exactly where nobody is
looking when a Linux release goes out.
"""

import unittest
from unittest import mock

from openemux.core import platform
from openemux.core.platform import cfg_path, core_stem, normalize_core_filename


class CoreFilenameTests(unittest.TestCase):
    def test_extension_is_rewritten_to_this_platform(self):
        # The catalogs spell every core ".so"; the resolved name follows the host.
        self.assertEqual(
            normalize_core_filename("snes9x_libretro.so"),
            f"snes9x_libretro{platform.CORE_SUFFIX}",
        )

    def test_both_spellings_normalize_to_the_same_name(self):
        # A user pointing at a directory of cores may have either spelling.
        self.assertEqual(
            normalize_core_filename("mgba_libretro.so"),
            normalize_core_filename("mgba_libretro.dll"),
        )

    def test_names_without_a_core_extension_pass_through(self):
        # Never rewrite something we do not recognise: a path the user chose,
        # or a name with an unfamiliar suffix, must survive untouched.
        for value in ("retroarch", "core.bin", "C:/games/cores/thing.exe", ""):
            with self.subTest(value=value):
                self.assertEqual(normalize_core_filename(value), value)

    def test_none_is_returned_unchanged(self):
        # Callers pass a configured value straight through, and "not configured"
        # is None -- it must not become the string "None" or raise.
        self.assertIsNone(normalize_core_filename(None))
        self.assertIsNone(core_stem(None))

    def test_stem_drops_either_extension(self):
        # The predecessor of this function was filename[:-3], which is one
        # character short for ".dll" and would key the .info lookup off
        # "snes9x_libretro." -- matching nothing, silently.
        self.assertEqual(core_stem("snes9x_libretro.so"), "snes9x_libretro")
        self.assertEqual(core_stem("snes9x_libretro.dll"), "snes9x_libretro")

    def test_stem_leaves_an_unknown_suffix_alone(self):
        self.assertEqual(core_stem("mame2003_plus_libretro"), "mame2003_plus_libretro")
        self.assertEqual(core_stem("core.bin"), "core.bin")


class CfgPathTests(unittest.TestCase):
    """RetroArch reads a backslash inside a quoted .cfg value as an escape.

    ``savestate_directory = "C:\\Users\\me\\.openemux\\states"`` is parsed with
    ``\\U``, ``\\m`` and ``\\.`` consumed, so the directory silently becomes
    something else and the saves appear to vanish. Nothing errors; the user
    just loses data and blames the app.
    """

    def test_backslashes_become_forward_slashes(self):
        self.assertEqual(cfg_path(r"C:\Users\me\.openemux\states"), "C:/Users/me/.openemux/states")

    def test_a_posix_path_is_untouched(self):
        self.assertEqual(cfg_path("/home/me/.openemux/states"), "/home/me/.openemux/states")

    def test_is_idempotent(self):
        once = cfg_path(r"C:\Users\me\states")
        self.assertEqual(cfg_path(once), once)

    def test_accepts_a_path_object(self):
        from pathlib import PurePosixPath

        self.assertEqual(cfg_path(PurePosixPath("/a/b")), "/a/b")


class PlatformDefaultsTests(unittest.TestCase):
    def test_windows_downloads_cores_beside_the_bundled_retroarch(self):
        # Not %APPDATA%\RetroArch: issue #118 requires a RetroArch the user
        # installed themselves to be left untouched.
        with mock.patch.object(platform, "IS_WINDOWS", True):
            resolved = platform.bundled_core_dir("C:/app")
        self.assertIsNotNone(resolved)
        self.assertEqual(resolved.name, "cores")
        self.assertIn("RetroArch-Win64", resolved.as_posix())

    def test_linux_has_no_bundled_core_dir(self):
        with mock.patch.object(platform, "IS_WINDOWS", False):
            self.assertIsNone(platform.bundled_core_dir("/app"))

    def test_a_user_install_is_not_searched_on_linux(self):
        with mock.patch.object(platform, "IS_WINDOWS", False), \
                mock.patch.object(platform, "IS_MACOS", False):
            self.assertEqual(platform.user_retroarch_dirs(), [])
        with mock.patch.object(platform, "IS_WINDOWS", True):
            with mock.patch.dict("os.environ", {"APPDATA": "C:/Users/me/AppData/Roaming"}):
                dirs = platform.user_retroarch_dirs()
        self.assertEqual([d.as_posix() for d in dirs], ["C:/Users/me/AppData/Roaming/RetroArch/cores"])

    def test_the_distribution_core_dirs_are_a_linux_convention(self):
        # Windows has no /usr/lib: its cores come from the bundled portable
        # RetroArch, and searching a POSIX layout there only costs stat calls.
        with mock.patch.object(platform, "IS_WINDOWS", True):
            self.assertEqual(platform.system_core_dirs(), [])
        with mock.patch.object(platform, "IS_WINDOWS", False), \
                mock.patch.object(platform, "IS_MACOS", False):
            self.assertIn("/usr/lib/libretro", platform.system_core_dirs())

    def test_a_missing_appdata_is_not_an_error(self):
        # A service account or a stripped environment has no APPDATA; that
        # means "no user install to find", not a crash on startup.
        with mock.patch.object(platform, "IS_WINDOWS", True):
            with mock.patch.dict("os.environ", {}, clear=True):
                self.assertEqual(platform.user_retroarch_dirs(), [])

    def test_popen_kwargs_hide_the_console_only_on_windows(self):
        with mock.patch.object(platform, "IS_WINDOWS", False):
            self.assertEqual(platform.popen_kwargs(), {})
        with mock.patch.object(platform, "IS_WINDOWS", True):
            self.assertIn("creationflags", platform.popen_kwargs())

    def test_buildbot_os_matches_the_core_extension(self):
        # These two travel together: a Windows URL serving .dll and a .so
        # filter would download 223 archives and extract nothing from any.
        self.assertEqual(
            (platform.BUILDBOT_OS, platform.CORE_SUFFIX)
            in {("windows", ".dll"), ("linux", ".so"), ("apple/osx", ".dylib")},
            True,
        )


def _platform_as(sys_platform, machine="arm64"):
    """A fresh copy of the platform module evaluated as if on ``sys_platform``.

    The constants are computed at import, so patching ``IS_MACOS`` after the
    fact would not move them; loading the module again under a patched
    ``sys.platform`` does.
    """
    import importlib.util

    spec = importlib.util.spec_from_file_location("_platform_probe", platform.__file__)
    module = importlib.util.module_from_spec(spec)
    with mock.patch("sys.platform", sys_platform), \
            mock.patch("platform.machine", return_value=machine):
        spec.loader.exec_module(module)
    return module


class MacOSTests(unittest.TestCase):
    def test_cores_are_dylibs_from_the_apple_tree(self):
        mac = _platform_as("darwin", "arm64")
        self.assertTrue(mac.IS_MACOS)
        self.assertEqual(mac.CORE_SUFFIX, ".dylib")
        self.assertEqual(mac.BUILDBOT_OS, "apple/osx")
        # The apple tree spells ARM "arm64", not linux's "aarch64".
        self.assertEqual(mac.BUILDBOT_ARCH, "arm64")
        self.assertEqual(_platform_as("darwin", "x86_64").BUILDBOT_ARCH, "x86_64")

    def test_the_vendored_retroarch_is_the_app_bundle(self):
        mac = _platform_as("darwin")
        self.assertTrue(mac.VENDORED_RETROARCH.endswith("RetroArch.app/Contents/MacOS/RetroArch"))
        self.assertEqual(mac.LEGACY_VENDORED_RETROARCH, ())

    def test_linux_keeps_aarch64(self):
        linux = _platform_as("linux", "aarch64")
        self.assertFalse(linux.IS_MACOS)
        self.assertEqual((linux.BUILDBOT_OS, linux.BUILDBOT_ARCH), ("linux", "aarch64"))

    def test_a_dylib_normalizes_like_the_other_spellings(self):
        self.assertEqual(core_stem("mgba_libretro.dylib"), "mgba_libretro")
        self.assertEqual(
            normalize_core_filename("mgba_libretro.dylib"),
            normalize_core_filename("mgba_libretro.so"),
        )

    def test_user_cores_live_in_application_support(self):
        with mock.patch.object(platform, "IS_WINDOWS", False), \
                mock.patch.object(platform, "IS_MACOS", True):
            dirs = platform.user_retroarch_dirs()
            self.assertEqual(platform.system_core_dirs(), [])
        self.assertEqual(len(dirs), 1)
        self.assertTrue(dirs[0].as_posix().endswith("Library/Application Support/RetroArch/cores"))

    def test_installed_apps_are_found_only_on_macos(self):
        with mock.patch.object(platform, "IS_MACOS", False):
            self.assertEqual(platform.installed_retroarch_apps(), [])
        with mock.patch.object(platform, "IS_MACOS", True), \
                mock.patch.object(platform, "MACOS_RETROARCH_APPS", ("/nope/RetroArch", __file__)):
            self.assertEqual([str(p) for p in platform.installed_retroarch_apps()], [__file__])


if __name__ == "__main__":
    unittest.main()
