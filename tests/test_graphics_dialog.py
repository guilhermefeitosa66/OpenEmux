"""The Graphics settings dialog and "Find the best settings" (issue 1530), on the real window."""

import unittest
from types import SimpleNamespace
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    from openemux.core import core_options, graphics_bench
    from openemux.ui import graphics_dialog as gd
    from openemux.ui.game_details import GameDetailsDialog
    from openemux.ui.graphics_dialog import BenchController, GraphicsDialog

    #: The real one: every case below pins the core instead.
    REAL_GAME_CORE = gd.game_core

DOLPHIN = "dolphin_libretro.so"
SCALE = "dolphin_efb_scale"


class _FakeBench:
    """Stands for GraphicsBench: records what it was given, runs nothing."""

    made = []

    def __init__(self, launch, option, tried, current, sandbox, rom_path, console, **kwargs):
        self.launch = launch
        self.option = option
        self.tried = tried
        self.current = current
        self.sandbox = sandbox
        self.kwargs = kwargs
        self.started = False
        self.cancelled = False
        _FakeBench.made.append(self)

    def start(self):
        self.started = True

    def cancel(self):
        self.cancelled = True


class _GraphicsCase(WindowCase):
    library = {"GC": ["Space Game.iso", "Other Game.iso"], "SFC": ["Chrono Trigger.sfc"]}

    def setUp(self):
        super().setUp()
        self.game = self.rom("GC")
        self.store = self.win.config_manager.core_options
        self.core = DOLPHIN
        patcher = mock.patch.object(gd, "game_core", lambda win, rom: self.core)
        patcher.start()
        self.addCleanup(patcher.stop)
        _FakeBench.made = []
        bench = mock.patch.object(graphics_bench, "GraphicsBench", _FakeBench)
        bench.start()
        self.addCleanup(bench.stop)
        self.toasts = []
        toast = mock.patch.object(self.win, "_toast", lambda text, timeout=3: self.toasts.append(text))
        toast.start()
        self.addCleanup(toast.stop)

    def dialog(self, rom=True, console=None, changed=None):
        dialog = GraphicsDialog(self.win, rom=self.game if rom else None, console=console, on_changed=changed)
        self.addCleanup(dialog.force_close)
        return dialog

    def row(self, dialog, key):
        return next(row for row in dialog.rows if row.option.key == key)

    def labels(self, row):
        model = row.get_model()
        return [model.get_string(i) for i in range(model.get_n_items())]


@needs_display
class TheHelpersTests(_GraphicsCase):
    def test_the_console_core_is_the_override_or_the_first_installed(self):
        self.win.config_manager.set_console_core_override("GC", DOLPHIN)
        self.assertEqual(gd.console_core(self.win, "GC"), DOLPHIN)
        self.win.config_manager.set_console_core_override("GC", None)
        with mock.patch.object(self.win.core_catalog, "cores_for_console", return_value=[]):
            self.assertIsNone(gd.console_core(self.win, "GC"))
        with mock.patch.object(
            self.win.core_catalog, "cores_for_console", return_value=[SimpleNamespace(filename=DOLPHIN)]
        ):
            self.assertEqual(gd.console_core(self.win, "GC"), DOLPHIN)

    def test_the_game_core_is_the_file_a_launch_runs(self):
        launcher = self.win.runtime_manager.retroarch_launcher
        with mock.patch.object(launcher, "resolve_core_path", return_value="C:\\cores\\dolphin_libretro.dll"):
            self.assertEqual(REAL_GAME_CORE(self.win, self.game), "dolphin_libretro.dll")
        with mock.patch.object(launcher, "resolve_core_path", return_value=None):
            self.assertIsNone(REAL_GAME_CORE(self.win, self.game))

    def test_another_core_is_offered_only_when_it_has_settings(self):
        cores = [SimpleNamespace(filename="mednafen_psx_libretro.so"),
                 SimpleNamespace(filename="mednafen_psx_hw_libretro.so")]
        with mock.patch.object(self.win.core_catalog, "cores_for_console", return_value=cores[:1]), \
                mock.patch.object(self.win.core_catalog, "downloadable_for_console", return_value=cores[1:]):
            self.assertEqual(gd.other_core(self.win, "PS", "mednafen_psx_libretro.so"), "mednafen_psx_hw_libretro.so")
            self.assertIsNone(gd.other_core(self.win, "PS", "mednafen_psx_hw_libretro.so"))

    def test_a_game_gets_the_row_when_a_core_has_settings(self):
        self.assertTrue(gd.offered(self.win, self.game))
        self.core = "nestopia_libretro.so"
        with mock.patch.object(gd, "other_core", return_value=None):
            self.assertFalse(gd.offered(self.win, self.rom("SFC")))
        with mock.patch.object(gd, "other_core", return_value="x"):
            self.assertTrue(gd.offered(self.win, self.rom("SFC")))

    def test_the_summary_names_the_games_own_settings(self):
        t = self.win.t
        self.assertEqual(gd.summary(t, self.win, self.game), t("graphics.summary.console"))
        self.store.set_for_rom(self.game["path"], "GC", DOLPHIN, SCALE, "3")
        self.assertEqual(
            gd.summary(t, self.win, self.game),
            t("graphics.summary.own", settings=t("graphics.resolution")),
        )

    def test_the_screen_width_falls_back_when_it_cannot_be_read(self):
        self.assertEqual(gd.screen_width(None), gd.DEFAULT_SCREEN_WIDTH)
        widget = mock.Mock()
        widget.get_native.return_value = None
        self.assertEqual(gd.screen_width(widget), gd.DEFAULT_SCREEN_WIDTH)
        surface = mock.Mock()
        widget.get_native.return_value = mock.Mock()
        widget.get_native.return_value.get_surface.return_value = surface
        surface.get_display.return_value.get_monitor_at_surface.return_value = None
        self.assertEqual(gd.screen_width(widget), gd.DEFAULT_SCREEN_WIDTH)
        monitor = surface.get_display.return_value.get_monitor_at_surface.return_value = mock.Mock()
        monitor.get_geometry.return_value.width = 1280
        monitor.get_scale_factor.return_value = 2
        self.assertEqual(gd.screen_width(widget), 2560)


@needs_display
class TheGameSettingsTests(_GraphicsCase):
    def test_every_setting_starts_on_the_consoles_value(self):
        self.store.set_for_console("GC", DOLPHIN, SCALE, "2")
        dialog = self.dialog()
        self.assertEqual(
            [row.option.setting for row in dialog.rows], ["resolution", "anisotropy", "widescreen", "stutter"]
        )
        row = self.row(dialog, SCALE)
        self.assertEqual(row.get_selected(), 0)
        option = row.option
        self.assertEqual(
            self.labels(row)[0],
            self.win.t("details.console_default", value=core_options.value_label("2", option, self.win.t)),
        )
        self.assertFalse(row.reset_button.get_visible())
        self.assertTrue(dialog.settings_group.get_visible())

    def test_picking_a_value_gives_the_game_its_own_and_the_reset_gives_it_back(self):
        changed = []
        dialog = self.dialog(changed=lambda: changed.append(1))
        row = self.row(dialog, SCALE)
        row.set_selected(3)
        self.assertEqual(self.store.game_values(self.game["path"]), {SCALE: "3"})
        self.assertTrue(row.reset_button.get_visible())
        self.assertEqual(changed, [1])
        dialog._on_selected(row, None)  # the same value again: nothing to do
        self.assertEqual(changed, [1])
        row.reset_button.emit("clicked")
        self.assertEqual(self.store.game_values(self.game["path"]), {})
        self.assertFalse(row.reset_button.get_visible())

    def test_a_ds_game_has_the_six_screen_layouts_first(self):
        # Issue 1574: the layout is the game's own Graphics setting.
        self.core = "desmume_libretro.so"
        dialog = self.dialog()
        self.assertEqual(dialog.rows[0].option.setting, "screen_layout")
        labels = self.labels(dialog.rows[0])
        self.assertEqual(len(labels), 7)  # the console's, then the six
        self.assertEqual(labels[5], self.win.t("core_options.ds_layout.large_top"))
        dialog.rows[0].set_selected(3)
        self.assertEqual(self.store.game_values(self.game["path"]), {"desmume_screens_layout": "top only"})

    def test_an_impossible_index_is_console_default(self):
        dialog = self.dialog()
        row = self.row(dialog, SCALE)
        with mock.patch.object(row, "get_selected", return_value=99):
            self.assertIsNone(dialog.chosen(row))

    def test_a_game_that_has_its_own_opens_on_it(self):
        self.store.set_for_rom(self.game["path"], "GC", DOLPHIN, SCALE, "2")
        dialog = self.dialog()
        self.assertEqual(self.row(dialog, SCALE).get_selected(), 2)

    def test_a_core_without_settings_shows_none(self):
        self.core = "nestopia_libretro.so"
        with mock.patch.object(gd, "other_core", return_value=None):
            dialog = self.dialog()
        self.assertEqual(dialog.rows, [])
        self.assertFalse(dialog.settings_group.get_visible())
        self.assertFalse(dialog.core_group.get_visible())
        self.assertFalse(dialog.find_group.get_visible())


@needs_display
class TheConsoleSettingsTests(_GraphicsCase):
    def setUp(self):
        super().setUp()
        self.win.config_manager.set_console_core_override("GC", DOLPHIN)

    def test_the_console_scope_saves_the_consoles_value(self):
        dialog = self.dialog(rom=False, console="GC")
        row = self.row(dialog, SCALE)
        self.assertEqual(row.get_selected(), 0)
        self.assertEqual(len(self.labels(row)), len(row.option.values))
        row.set_selected(2)
        self.assertEqual(self.store.get_for_console("GC", DOLPHIN), {SCALE: "3"})
        with mock.patch.object(row, "get_selected", return_value=99):
            dialog._on_selected(row, None)
        dialog._on_selected(row, None)  # the stored value: nothing to do
        self.assertEqual(self.store.get_for_console("GC", DOLPHIN), {SCALE: "3"})
        self.assertFalse(hasattr(dialog, "find_group"))

    def test_a_stored_value_the_core_no_longer_lists_shows_the_first(self):
        with mock.patch.object(self.store, "get_for_console", return_value={SCALE: "gone"}):
            dialog = self.dialog(rom=False, console="GC")
        self.assertEqual(self.row(dialog, SCALE).get_selected(), 0)


@needs_display
class TheOtherCoreTests(_GraphicsCase):
    def setUp(self):
        super().setUp()
        self.core = "mednafen_psx_libretro.so"
        self.game = dict(self.game, console="PS")
        self.applied = []

        def set_rom_core(rom, core, on_done=None):
            self.applied.append(core)
            self.core = core
            self.on_done = on_done

        mock.patch.object(self.win, "set_rom_core", set_rom_core).start()
        mock.patch.object(gd, "other_core", lambda win, console, current: (
            "mednafen_psx_hw_libretro.so" if current != "mednafen_psx_hw_libretro.so" else None
        )).start()
        self.addCleanup(mock.patch.stopall)

    def test_a_core_without_settings_offers_one_that_has_them(self):
        dialog = self.dialog()
        self.assertTrue(dialog.core_group.get_visible())
        name = self.win.core_catalog.display_name_for("mednafen_psx_hw_libretro.so")
        self.assertEqual(dialog.core_row.get_title(), self.win.t("graphics.other_core.title", core=name))
        with mock.patch.object(self.win, "core_needs_download", return_value=False):
            dialog.core_button.emit("clicked")
        self.assertEqual(self.applied, ["mednafen_psx_hw_libretro.so"])
        self.assertTrue(dialog.rows)
        self.assertFalse(dialog.core_group.get_visible())
        dialog.use_other_core()  # nothing to offer any more
        self.assertEqual(len(self.applied), 1)

    def test_a_core_to_download_rebuilds_once_it_is_installed(self):
        dialog = self.dialog()
        with mock.patch.object(self.win, "core_needs_download", return_value=True):
            dialog.use_other_core()
        self.assertEqual(dialog.rows, [])
        self.on_done(True)
        self.assertTrue(dialog.rows)

    def test_no_core_at_all_says_none(self):
        self.core = None
        dialog = self.dialog()
        self.assertIn(self.win.t("context.core.none"), dialog.core_row.get_subtitle())


@needs_display
class TheTestTests(_GraphicsCase):
    # The default is read inside: graphics_bench is only imported with a
    # display, and a default argument is evaluated when the class is built.
    def recommendation(self, value="3", current="1", from_state=False, reason=None):
        if reason is None:
            reason = graphics_bench.REASON_SCREEN
        return graphics_bench.Recommendation(SCALE, value, current, reason, {}, {"1": 300.0}, from_state)

    def test_the_test_runs_from_the_dialog_and_offers_its_answer(self):
        dialog = self.dialog()
        self.assertTrue(dialog.find_button.get_sensitive())
        self.assertFalse(dialog.busy_row.get_visible())
        dialog.find_button.emit("clicked")
        [bench] = _FakeBench.made
        self.assertTrue(bench.started)
        self.assertIs(self.win.graphics_bench, dialog.controller)
        self.assertEqual(bench.sandbox.name, gd.SANDBOX_FOLDER)
        self.assertTrue(dialog.progress_row.get_visible())
        self.assertFalse(dialog.find_button.get_sensitive())

        bench.kwargs["on_progress"](1, 3, "2")
        self.pump()
        self.assertAlmostEqual(dialog.progress_bar.get_fraction(), 1 / 3)
        label = core_options.value_label("2", dialog.controller.option, self.win.t)
        self.assertEqual(
            dialog.progress_row.get_title(),
            self.win.t("graphics.find.testing", value=label, index=2, total=3),
        )

        bench.kwargs["on_done"](self.recommendation(), None)
        self.pump()
        self.assertIsNone(self.win.graphics_bench)
        self.assertTrue(dialog.result_row.get_visible())
        self.assertIn(self.win.t("graphics.find.from_start"), dialog.result_row.get_subtitle())
        dialog.apply_game_button.emit("clicked")
        self.assertEqual(self.store.game_values(self.game["path"]), {SCALE: "3"})
        self.assertEqual(self.toasts, [self.win.t("graphics.find.applied_game")])
        self.assertFalse(dialog.result_row.get_visible())
        dialog.apply(console=False)  # the answer is gone: nothing more
        self.assertEqual(len(self.toasts), 1)

    def test_applying_to_the_console_gives_the_games_own_back(self):
        self.store.set_for_rom(self.game["path"], "GC", DOLPHIN, SCALE, "2")
        dialog = self.dialog()
        dialog.start_test()
        _FakeBench.made[0].kwargs["on_done"](self.recommendation(from_state=True), None)
        self.pump()
        dialog.apply_console_button.emit("clicked")
        self.assertEqual(self.store.get_for_console("GC", DOLPHIN), {SCALE: "3"})
        self.assertEqual(self.store.game_values(self.game["path"]), {})

    def test_cancel_drops_the_answer(self):
        dialog = self.dialog()
        dialog.start_test()
        _FakeBench.made[0].kwargs["on_done"](self.recommendation(value="1", current="1"), None)
        self.pump()
        # Already on it: no "now" part.
        now = self.win.t("graphics.find.now", value="§").split("§")[0]
        self.assertNotIn(now, dialog.result_row.get_subtitle())
        dialog.dismiss_button.emit("clicked")
        self.assertFalse(dialog.result_row.get_visible())
        self.assertEqual(self.store.game_values(self.game["path"]), {})

    def test_a_failed_or_stopped_test_says_so(self):
        dialog = self.dialog()
        dialog.start_test()
        dialog.stop_button.emit("clicked")
        self.assertTrue(_FakeBench.made[0].cancelled)
        _FakeBench.made[0].kwargs["on_done"](None, None)
        self.pump()
        dialog.start_test()
        _FakeBench.made[1].kwargs["on_done"](None, "graphics.find.error.exit")
        self.pump()
        self.assertEqual(self.toasts, [self.win.t("graphics.find.cancelled"), self.win.t("graphics.find.error.exit")])

    def test_closing_the_dialog_stops_the_test(self):
        dialog = self.dialog()
        dialog.start_test()
        dialog.emit("closed")
        self.assertTrue(_FakeBench.made[0].cancelled)

    def test_a_running_game_keeps_the_test_off(self):
        with mock.patch.object(self.win.runtime_manager, "is_running", return_value=True):
            dialog = self.dialog()
            self.assertFalse(dialog.find_button.get_sensitive())
            self.assertTrue(dialog.busy_row.get_visible())
            self.assertFalse(dialog.start_test())
        self.assertEqual(_FakeBench.made, [])
        self.assertIsNone(dialog.controller)

    def test_a_game_still_starting_keeps_the_test_off(self):
        # Code review of PR 1537: it would share the launcher with the test.
        self.win.game._launching = self.game
        self.addCleanup(setattr, self.win.game, "_launching", None)
        self.assertEqual(BenchController(self.win, self.game).available(), "graphics.find.busy")

    def test_a_core_without_resolution_has_no_test(self):
        self.core = "bsnes_libretro.so"
        controller = BenchController(self.win, self.rom("SFC"))
        self.assertEqual(controller.available(), "graphics.find.no_resolution")
        self.assertFalse(controller.start(1920))
        controller.cancel()

    def test_the_launch_is_the_games_own_with_the_test_attached(self):
        controller = BenchController(self.win, dict(self.game, patch="/p.ips"))
        controller.start(1920)
        bench = _FakeBench.made[0]
        launcher = self.win.runtime_manager.retroarch_launcher
        with mock.patch.object(launcher, "launch_process", return_value=("p", None)) as launch:
            self.assertEqual(bench.launch("B", "E"), ("p", None))
        launch.assert_called_once_with(
            self.game["path"], "GC", resume=False, entry="E", bench="B", patch="/p.ips"
        )
        # A second one waits for the first.
        self.assertEqual(BenchController(self.win, self.game).available(), "graphics.find.busy")

    def test_a_done_from_an_old_test_leaves_the_new_one_alone(self):
        first = BenchController(self.win, self.game)
        first.start(1920)
        other = object()
        self.win.graphics_bench = other
        first._done(None, None)
        self.assertIs(self.win.graphics_bench, other)
        self.win.graphics_bench = None

    def test_describe_says_what_it_is_now_when_it_changes(self):
        controller = BenchController(self.win, self.game)
        headline, reason = controller.describe(self.recommendation(value="3", current="1", from_state=True))
        self.assertIn(core_options.value_label("3", controller.option, self.win.t), headline)
        self.assertIn(self.win.t("graphics.find.now", value=core_options.value_label("1", controller.option, self.win.t)), reason)


@needs_display
class TheWindowTests(_GraphicsCase):
    def test_game_details_has_a_graphics_row_that_opens_the_dialog(self):
        details = GameDetailsDialog(self.win, self.game)
        self.addCleanup(details.force_close)
        self.assertTrue(details.graphics_row.get_visible())
        self.assertEqual(details.graphics_row.get_subtitle(), self.win.t("graphics.summary.console"))
        with mock.patch.object(GraphicsDialog, "present"):
            dialog = details._on_graphics()
        self.addCleanup(dialog.force_close)
        self.assertIs(dialog.rom, details.rom)
        self.row(dialog, SCALE).set_selected(2)
        self.assertIn(self.win.t("graphics.resolution"), details.graphics_row.get_subtitle())

    def test_a_game_with_no_graphics_core_has_no_row(self):
        self.core = "nestopia_libretro.so"
        with mock.patch.object(gd, "other_core", return_value=None):
            details = GameDetailsDialog(self.win, self.rom("SFC"))
        self.addCleanup(details.force_close)
        self.assertFalse(details.graphics_row.get_visible())

    def test_the_window_opens_it_for_a_console(self):
        with mock.patch.object(GraphicsDialog, "present") as present:
            dialog = self.win.open_graphics_dialog(console="GC")
        self.addCleanup(dialog.force_close)
        present.assert_called_once_with(self.win)
        self.assertIsNone(dialog.rom)

    def test_closing_the_window_stops_a_test(self):
        controller = mock.Mock()
        self.win.graphics_bench = controller
        with mock.patch.object(self.win.game, "stop_for_exit"):
            self.assertFalse(self.win._on_close_stop_game())
        controller.cancel.assert_called_once()
        self.win.graphics_bench = None

    def test_a_game_waits_while_a_test_runs(self):
        self.win.graphics_bench = mock.Mock()
        self.addCleanup(setattr, self.win, "graphics_bench", None)
        with mock.patch.object(self.win.game, "_settle_ended_game") as settle:
            self.assertIsNone(self.win.game._start(self.game, {}))
        settle.assert_not_called()
        self.assertEqual(self.toasts, [self.win.t("graphics.find.wait")])

    def test_a_caller_waiting_for_the_launch_is_told(self):
        # Code review of PR 1537: Play together waits on on_failed.
        self.win.graphics_bench = mock.Mock()
        self.addCleanup(setattr, self.win, "graphics_bench", None)
        failed = []
        self.win.game._start(self.game, {}, on_failed=failed.append)
        self.assertEqual(failed, [self.win.t("graphics.find.wait")])
        self.assertEqual(self.toasts, [])


if __name__ == "__main__":
    unittest.main()
