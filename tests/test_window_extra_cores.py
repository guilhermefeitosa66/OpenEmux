"""The window's side of the optional PokeDaisy cores (issue 1025)."""

import unittest
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    from openemux.core.platform import CORE_SUFFIX
    from openemux.ui import window as window_module

GBA = "pokedaisy_gba_libretro" + (CORE_SUFFIX if HAVE_DISPLAY else ".so")


class _InlineThread:
    def __init__(self, target, daemon=None, name=None):
        self.target = target

    def start(self):
        self.target()


class _HeldThread(_InlineThread):
    started = []

    def start(self):
        self.started.append(self.target)


def _inline_idle(fn, *args):
    fn(*args)
    return 1


@needs_display
class ExtraCoreWindowCase(WindowCase):
    def setUp(self):
        super().setUp()
        for target, value in (
            (mock.patch.object(window_module, "Thread", _InlineThread), None),
            (mock.patch.object(window_module.GLib, "idle_add", _inline_idle), None),
        ):
            target.start()
            self.addCleanup(target.stop)
        self.installer = mock.Mock()
        self.installer.install.return_value = "ready"
        patcher = mock.patch.object(self.win, "_extra_core_installer", return_value=self.installer)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.installed = set()
        patcher = mock.patch.object(
            self.win.core_catalog, "is_installed", side_effect=lambda f: f in self.installed
        )
        patcher.start()
        self.addCleanup(patcher.stop)


class InstallingAnOptionalCoreTests(ExtraCoreWindowCase):
    def test_success_refreshes_the_catalog_says_so_and_calls_back(self):
        seen = []
        with mock.patch.object(self.win.core_catalog, "refresh") as refresh:
            self.win.install_extra_core(GBA, seen.append)
        self.assertEqual(seen, ["ready"])
        refresh.assert_called_once()
        self.assertIn(self.win.t("toast.extra_core.installed", core="PokeDaisy (Game Boy Advance)"), self.toasts)
        self.assertEqual(self.win._extra_core_jobs, {})

    def test_each_failure_has_its_message(self):
        name = "PokeDaisy (Game Boy Advance)"
        for state, key in (("mismatch", "toast.extra_core.mismatch"), ("failed", "toast.extra_core.failed"),
                           ("unavailable", "toast.extra_core.failed")):
            self.toasts.clear()
            self.installer.install.return_value = state
            self.win.install_extra_core(GBA)
            self.assertEqual(self.toasts, [self.win.t(key, core=name)], state)

    def test_cancelled_says_nothing(self):
        self.installer.install.return_value = "cancelled"
        self.win.install_extra_core(GBA)
        self.assertEqual(self.toasts, [])

    def test_a_crashing_install_counts_as_failed(self):
        self.installer.install.side_effect = RuntimeError("boom")
        seen = []
        with self.assertLogs("openemux.ui.window", "ERROR"):
            self.win.install_extra_core(GBA, seen.append)
        self.assertEqual(seen, ["failed"])

    def test_progress_reaches_the_banner(self):
        def _install(filename, on_progress=None, cancel_event=None):
            on_progress({"current": 1, "total": 2})
            return "ready"

        self.installer.install.side_effect = _install
        with mock.patch.object(self.win.tasks, "update") as update:
            self.win.install_extra_core(GBA)
        self.assertEqual(update.call_args.args[1:], (1, 2))

    def test_a_second_pick_waits_for_the_first_download(self):
        _HeldThread.started = []
        seen = []
        with mock.patch.object(window_module, "Thread", _HeldThread):
            self.win.install_extra_core(GBA, lambda s: seen.append(("first", s)))
            self.win.install_extra_core(GBA, lambda s: seen.append(("second", s)))
        self.assertEqual(len(_HeldThread.started), 1)
        _HeldThread.started[0]()
        self.assertEqual(seen, [("first", "ready"), ("second", "ready")])


class ChoosingAnOptionalCoreTests(ExtraCoreWindowCase):
    def test_a_console_core_is_saved_only_once_installed(self):
        seen = []
        self.win.set_console_core("GBA", GBA, on_done=seen.append)
        self.assertEqual(self.config.get_console_core_override("GBA"), GBA)
        self.assertEqual(seen, [True])

    def test_a_failed_download_keeps_the_previous_console_core(self):
        self.installer.install.return_value = "failed"
        seen = []
        self.win.set_console_core("GBA", GBA, on_done=seen.append)
        self.assertIsNone(self.config.get_console_core_override("GBA"))
        self.assertEqual(seen, [False])

    def test_an_installed_or_automatic_core_applies_at_once(self):
        self.installed.add(GBA)
        self.win.set_console_core("GBA", GBA)
        self.assertEqual(self.config.get_console_core_override("GBA"), GBA)
        self.win.set_console_core("GBA", None)
        self.assertIsNone(self.config.get_console_core_override("GBA"))
        self.installer.install.assert_not_called()

    def test_a_game_core_likewise(self):
        rom = {"path": "/roms/GBA/emerald.gba", "name": "Emerald", "console": "GBA"}
        self.installer.install.return_value = "mismatch"
        seen = []
        self.win.set_rom_core(rom, GBA, on_done=seen.append)
        self.assertIsNone(self.config.get_rom_core_override(rom["path"]))
        self.installer.install.return_value = "ready"
        self.win.set_rom_core(rom, GBA, on_done=seen.append)
        self.assertEqual(self.config.get_rom_core_override(rom["path"]), GBA)
        self.assertEqual(seen, [False, True])

    def test_a_download_that_ends_after_another_choice_does_not_overwrite_it(self):
        _HeldThread.started = []
        seen = []
        with mock.patch.object(window_module, "Thread", _HeldThread):
            self.win.set_console_core("GBA", GBA, on_done=seen.append)
        self.win.set_console_core("GBA", "mgba_libretro.so")
        _HeldThread.started[0]()
        self.assertEqual(self.config.get_console_core_override("GBA"), "mgba_libretro.so")
        self.assertEqual(seen, [False])

    def test_the_pickers_offer_downloads_only_where_they_can_happen(self):
        self.assertEqual(
            self.win.core_catalog.offer_downloads, window_module.ExtraCoreInstaller(
                self.config, self.tmp
            ).available()
        )

    def test_needs_download(self):
        self.assertTrue(self.win.core_needs_download(GBA))
        self.installed.add(GBA)
        self.assertFalse(self.win.core_needs_download(GBA))
        self.assertFalse(self.win.core_needs_download(None))
        self.assertFalse(self.win.core_needs_download("mgba_libretro" + CORE_SUFFIX))

    def test_the_pickers_label_is_translated(self):
        offered = self.win.core_catalog.downloadable_for_console("GBA")
        self.assertEqual(
            offered[0].display_name,
            self.win.t("core.extra.pending", name="PokeDaisy (Game Boy Advance)"),
        )


class LaunchingOnAnOptionalCoreTests(ExtraCoreWindowCase):
    def setUp(self):
        super().setUp()
        launcher = self.win.runtime_manager.retroarch_launcher
        for name, value in (("resolve_core_file", None), ("resolve_core_path", "/cores/x.so")):
            patcher = mock.patch.object(launcher, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_the_chosen_core_prefers_the_games_own(self):
        self.config.set_console_core_override("GBA", "mgba_libretro.so")
        self.assertEqual(self.win._chosen_core("GBA", "/r/a.gba"), "mgba_libretro.so")
        self.config.set_rom_core("/r/a.gba", GBA)
        self.assertEqual(self.win._chosen_core("GBA", "/r/a.gba"), GBA)
        self.assertEqual(self.win._chosen_core("GBA"), "mgba_libretro.so")

    def test_a_missing_optional_core_is_fetched_before_the_launch(self):
        self.config.set_console_core_override("GBA", GBA)
        with mock.patch.object(self.win.core_catalog, "refresh") as refresh:
            self.assertEqual(self.win.prepare_console_core("GBA", rom_path="/r/a.gba"), "ready")
        self.installer.install.assert_called_once()
        refresh.assert_called_once()

    def test_failures_are_passed_on(self):
        self.config.set_rom_core("/r/a.gba", GBA)
        # Unavailable (no build for this machine): the launch goes on as
        # for any missing choice, on what the launcher resolves.
        for state, expected in (("mismatch", "mismatch"), ("cancelled", "cancelled"),
                                ("failed", "failed"), ("unavailable", "ready")):
            self.installer.install.return_value = state
            self.assertEqual(self.win.prepare_console_core("GBA", rom_path="/r/a.gba"), expected)

    def test_an_ordinary_choice_downloads_nothing(self):
        self.config.set_console_core_override("GBA", "mgba_libretro.so")
        self.assertEqual(self.win.prepare_console_core("GBA"), "ready")
        self.installer.install.assert_not_called()


FBNEO = "fbneo_libretro" + (CORE_SUFFIX if HAVE_DISPLAY else ".so")


class FinalBurnNeoTests(ExtraCoreWindowCase):
    """FinalBurn Neo comes from the buildbot, only when chosen (issue 1142)."""

    def test_choosing_it_downloads_it_from_the_buildbot(self):
        seen = []
        with mock.patch.object(window_module, "FirstBootBootstrapper") as boot, mock.patch.object(
            self.win.core_catalog, "refresh"
        ):
            boot.return_value.download_opt_in_core.return_value = "ready"
            self.win.install_extra_core(FBNEO, seen.append)
        self.assertEqual(seen, ["ready"])
        self.assertEqual(boot.return_value.download_opt_in_core.call_args.args, (FBNEO,))
        self.installer.install.assert_not_called()

    def test_it_needs_a_download_until_installed(self):
        self.assertTrue(self.win.core_needs_download(FBNEO))
        self.installed.add(FBNEO)
        self.assertFalse(self.win.core_needs_download(FBNEO))

    def test_a_launch_without_it_downloads_nothing_and_says_so(self):
        launcher = self.win.runtime_manager.retroarch_launcher
        with mock.patch.object(launcher, "resolve_core_path", return_value=None), mock.patch.object(
            window_module, "FirstBootBootstrapper"
        ) as boot:
            self.assertEqual(self.win.prepare_console_core("ARCADE", rom_path="/r/sf2.zip"), "opt_in")
        boot.assert_not_called()

    def test_a_launch_with_it_installed_is_ready(self):
        launcher = self.win.runtime_manager.retroarch_launcher
        with mock.patch.object(launcher, "resolve_core_path", return_value="/cores/fbneo.so"):
            self.assertEqual(self.win.prepare_console_core("ARCADE", rom_path="/r/sf2.zip"), "ready")

    def test_open_cores_settings_opens_the_cores_page(self):
        with mock.patch.object(self.win, "_open_preferences") as open_preferences:
            self.win.open_cores_settings()
        open_preferences.assert_called_once_with(page="cores")


class KeepingThemUpToDateTests(ExtraCoreWindowCase):
    def test_nothing_is_asked_without_an_installed_one(self):
        self.installer.available.return_value = True
        self.installer.load_record.return_value = {}
        self.assertFalse(self.win._start_extra_core_update())
        self.installer.available.return_value = False
        self.installer.load_record.return_value = {"x": {}}
        self.assertFalse(self.win._start_extra_core_update())
        self.installer.update_installed.assert_not_called()

    def test_an_update_refreshes_the_catalog(self):
        self.installer.available.return_value = True
        self.installer.load_record.return_value = {"pokedaisy_gba_libretro": {}}
        self.installer.update_installed.return_value = [GBA]
        with mock.patch.object(self.win.core_catalog, "refresh") as refresh, mock.patch.object(
            self.win, "_warm_core_catalog"
        ) as warm:
            self.assertTrue(self.win._start_extra_core_update())
        refresh.assert_called_once()
        warm.assert_called_once()

    def test_no_update_and_a_crash_are_quiet(self):
        self.installer.available.return_value = True
        self.installer.load_record.return_value = {"pokedaisy_gba_libretro": {}}
        self.installer.update_installed.return_value = []
        with mock.patch.object(self.win.core_catalog, "refresh") as refresh:
            self.win._start_extra_core_update()
            self.installer.update_installed.side_effect = RuntimeError("boom")
            with self.assertLogs("openemux.ui.window", "ERROR"):
                self.win._start_extra_core_update()
        refresh.assert_not_called()


@needs_display
class TheRealInstallerTests(WindowCase):
    def test_it_installs_where_the_buildbot_cores_go(self):
        installer = self.win._extra_core_installer()
        updater = window_module.RetroArchBuildbotUpdater(self.config)
        self.assertEqual(installer.core_dir, updater.core_dir)


if __name__ == "__main__":
    unittest.main()
