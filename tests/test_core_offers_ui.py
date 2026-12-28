"""The cores banner over the library, and Big Picture's (issue 1394)."""

import unittest
from types import SimpleNamespace
from unittest import mock

from tests.bigpicture_harness import BigPictureCase
from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.window_harness import REAL_CORE_OFFERS_START, WindowCase

if HAVE_DISPLAY:
    from openemux.core.core_offers import (
        CHECK_OFF,
        CHECK_OFFLINE,
        CHECK_OK,
        OFFER_DOWNLOAD,
        OFFER_UPDATE,
        CoreOfferState,
        Offer,
    )
    from openemux.core.systems import get_downloadable_core_candidates, get_system_display_name
    from openemux.ui import core_offers_ui
    from openemux.ui import window as window_module
    from openemux.ui.core_offers_ui import CHECK_PENDING
    from openemux.ui.scopes import ALL_CONSOLES_ID


class _SyncThread:
    """Stands in for ``Thread``: records the target, runs it on ``start()``."""

    started = []

    def __init__(self, target=None, **_kwargs):
        self.target = target

    def start(self):
        _SyncThread.started.append(self.target)
        self.target()


class OffersCase(WindowCase):
    """A window whose cores banner is on, with its threads run in place."""

    def setUp(self):
        super().setUp()
        self.offers = self.win.core_offers
        self.config.finish_bootstrap_success()
        self.config.set_update_check_on_startup(True)
        _SyncThread.started = []
        patcher = mock.patch.object(core_offers_ui, "Thread", _SyncThread)
        patcher.start()
        self.addCleanup(patcher.stop)
        flatpak = mock.patch.object(core_offers_ui, "is_running_in_flatpak", return_value=False)
        flatpak.start()
        self.addCleanup(flatpak.stop)

    def updater(self, index=None, outdated=(), error=None):
        fake = mock.Mock()
        if error:
            fake.fetch_core_index.side_effect = error
        else:
            fake.fetch_core_index.return_value = dict(index or {"a_libretro.so": "0"})
        fake.outdated_cores.return_value = list(outdated)
        return mock.patch.object(core_offers_ui, "RetroArchBuildbotUpdater", return_value=fake)

    def no_cores(self):
        """No core runs any console."""
        return mock.patch.object(
            self.win.runtime_manager.retroarch_launcher, "resolve_core_path", return_value=None
        )

    def every_core(self):
        return mock.patch.object(
            self.win.runtime_manager.retroarch_launcher, "resolve_core_path", return_value="/x.so"
        )

    def activate_with(self, state, check=None):
        """The banner on, with ``state`` as if computed."""
        self.offers.active = True
        # Not a default argument: CHECK_OK is imported only with a display,
        # and a class body runs at import, display or not.
        self.offers._check = (CHECK_OK, None, []) if check is None else check
        self.offers.state = state
        self.offers.sync()

    def select(self, scope):
        self.win.sidebar.select(scope)
        self.pump()


@unittest.skipUnless(HAVE_DISPLAY, "needs a display")
class WhenItApplies(OffersCase):
    def test_a_completed_first_boot_with_the_updater_on(self):
        self.assertTrue(self.offers.available())

    def test_not_inside_flatpak(self):
        with mock.patch.object(core_offers_ui, "is_running_in_flatpak", return_value=True):
            self.assertFalse(self.offers.available())
            self.assertFalse(REAL_CORE_OFFERS_START(self.offers))
        self.assertFalse(self.offers.active)

    def test_not_before_the_first_boot_completed(self):
        self.config.start_bootstrap_run()
        self.assertFalse(self.offers.available())

    def test_not_with_the_updater_off(self):
        self.config.config.setdefault("runtime", {}).setdefault("retroarch", {})["updater"] = {
            "enabled": False
        }
        self.assertFalse(self.offers.available())

    def test_a_refresh_before_the_start_does_nothing(self):
        self.assertFalse(self.offers.refresh())
        self.assertEqual(_SyncThread.started, [])


@unittest.skipUnless(HAVE_DISPLAY, "needs a display")
class TheStartUpCheck(OffersCase):
    def test_every_start_asks_the_buildbot_once(self):
        with self.updater(outdated=["a_libretro.so"]) as made, self.every_core():
            self.assertTrue(REAL_CORE_OFFERS_START(self.offers))
            self.pump()
        made.return_value.fetch_core_index.assert_called_once_with()
        self.assertEqual(self.offers._check, (CHECK_OK, frozenset({"a_libretro.so"}), ["a_libretro.so"]))
        self.assertEqual(self.offers.state.outdated, ["a_libretro.so"])
        self.assertTrue(self.offers.banner.get_revealed())
        self.assertEqual(self.offers.banner.get_title(), self.said("banner.cores.update.library.one"))

    def test_offline_is_quiet_and_offers_nothing(self):
        with self.updater(error=OSError("offline")), self.no_cores(), self.assertLogs(
            "openemux.ui.core_offers_ui", "INFO"
        ):
            REAL_CORE_OFFERS_START(self.offers)
            self.pump()
        self.assertEqual(self.offers._check[0], CHECK_OFFLINE)
        self.assertFalse(self.offers.banner.get_revealed())
        self.assertEqual(self.toasts, [])

    def test_with_start_up_checks_off_nothing_is_asked(self):
        self.config.set_update_check_on_startup(False)
        with self.updater() as made, self.no_cores():
            self.assertTrue(REAL_CORE_OFFERS_START(self.offers))
            self.pump()
        made.assert_not_called()
        self.assertEqual(self.offers.state.checked, CHECK_OFF)
        # A missing core is still offered: a launch would fetch the same one.
        self.assertTrue(self.offers.banner.get_revealed())
        self.assertEqual(self.offers.offer.kind, OFFER_DOWNLOAD)

    def test_nothing_is_shown_before_the_check_answers(self):
        self.activate_with(CoreOfferState(missing={"SFC": ["a"]}), check=(CHECK_PENDING, None, []))
        self.assertFalse(self.offers.banner.get_revealed())


@unittest.skipUnless(HAVE_DISPLAY, "needs a display")
class OnceAWeek(OffersCase):
    """The buildbot is asked at most once a week; in between, the last answer (issue 1423)."""

    def schedule(self):
        from openemux.core.check_schedule import schedule_for

        return schedule_for(self.config)

    def test_a_second_start_reuses_the_last_check(self):
        with self.updater(outdated=["a_libretro.so"]), self.every_core():
            REAL_CORE_OFFERS_START(self.offers)
            self.pump()
        self.assertEqual(
            self.schedule().result("core_index"), {"index": ["a_libretro.so"], "outdated": ["a_libretro.so"]}
        )
        with self.updater() as made, self.every_core(), self.assertLogs(
            "openemux.ui.core_offers_ui", "INFO"
        ):
            self.assertTrue(REAL_CORE_OFFERS_START(self.offers))
            self.pump()
        made.assert_not_called()
        self.assertEqual(self.offers._check, (CHECK_OK, frozenset({"a_libretro.so"}), ["a_libretro.so"]))
        self.assertTrue(self.offers.banner.get_revealed())

    def test_a_failed_check_is_recorded_and_keeps_the_last_answer(self):
        import json

        # Checked long ago: due again, with what that check found.
        self.schedule().path.write_text(json.dumps({"checks": {"core_index": {
            "last_run": "2000-01-01T00:00:00Z", "result": {"index": ["b"], "outdated": []}}}}))
        with self.updater(error=OSError("offline")), self.no_cores(), self.assertLogs(
            "openemux.ui.core_offers_ui", "INFO"
        ):
            REAL_CORE_OFFERS_START(self.offers)
            self.pump()
        self.assertFalse(self.schedule().due("core_index"))
        self.assertEqual(self.schedule().result("core_index"), {"index": ["b"], "outdated": []})

    def test_an_older_check_answering_late_records_nothing(self):
        self.offers.active = True
        fake = mock.Mock()

        def _newer_check_meanwhile():
            # An update asked again while this check was out.
            self.offers._check_generation += 1
            return {"a_libretro.so": "0"}

        fake.fetch_core_index.side_effect = _newer_check_meanwhile
        fake.outdated_cores.return_value = ["a_libretro.so"]
        with mock.patch.object(core_offers_ui, "RetroArchBuildbotUpdater", return_value=fake), self.every_core():
            self.offers._check_now()
            self.pump()
        self.assertIsNone(self.schedule().last_run("core_index"))

    def test_an_update_drops_what_it_replaced_from_the_record(self):
        self.schedule().record("core_index", result={"index": ["a", "b", "c"], "outdated": ["a", "b", "c"]})
        summary = {"downloaded": 1, "outdated": ["a", "b"], "failures": [{"artifact": "b.zip"}]}
        self.assertTrue(self.offers._forget_updated(summary))
        self.assertEqual(self.schedule().result("core_index")["outdated"], ["b", "c"])
        for summary in ({"error": "x", "downloaded": 1}, {"cancelled": True, "downloaded": 1}, {"downloaded": 0}):
            with self.subTest(summary=summary):
                self.assertFalse(self.offers._forget_updated(summary))
        self.schedule().keep("core_index", None)
        self.assertFalse(self.offers._forget_updated({"downloaded": 1, "outdated": ["a"]}))

    def test_what_a_record_stands_for(self):
        cases = [
            (None, (CHECK_OFF, None, [])),
            ({"index": "x", "outdated": []}, (CHECK_OFF, None, [])),
            ({"index": [], "outdated": None}, (CHECK_OFF, None, [])),
            ({"index": ["a", 3], "outdated": ["a", "gone"]}, (CHECK_OK, frozenset({"a"}), ["a"])),
        ]
        for kept, expected in cases:
            with self.subTest(kept=kept):
                self.assertEqual(core_offers_ui._cached_check(kept), expected)


@unittest.skipUnless(HAVE_DISPLAY, "needs a display")
class TheState(OffersCase):
    def test_missing_and_outdated_cores_are_worked_out_per_console(self):
        self.offers.active = True
        sfc = get_downloadable_core_candidates("SFC")
        self.offers._check = (CHECK_OK, frozenset(sfc), ["fceumm_libretro.so"])
        self.config.set_unavailable_cores(window_module.__version__, [sfc[0]])
        launcher = self.win.runtime_manager.retroarch_launcher
        catalog = self.win.core_catalog
        cores = {"FC": [SimpleNamespace(filename="fceumm_libretro.so")]}
        with mock.patch.object(
            launcher, "resolve_core_path", side_effect=lambda c: "/x" if c == "FC" else None
        ), mock.patch.object(catalog, "warm_up"), mock.patch.object(
            catalog, "cores_for_console", side_effect=lambda c: cores.get(c, [])
        ):
            self.assertTrue(self.offers.refresh())
            self.pump()
        state = self.offers.state
        self.assertEqual(state.missing, {"SFC": sfc[1:]})
        self.assertEqual(state.outdated_by_console, {"FC": ["fceumm_libretro.so"]})

    def test_names_known_unavailable_by_an_older_version_are_offered(self):
        self.offers.active = True
        sfc = get_downloadable_core_candidates("SFC")
        self.config.set_unavailable_cores("0.0.1", sfc)
        with self.no_cores():
            self.offers.refresh()
            self.pump()
        self.assertEqual(self.offers.state.missing["SFC"], sfc)

    def test_an_older_answer_is_dropped(self):
        self.offers.active = True
        self.offers._generation = 5
        self.offers._on_state(4, CoreOfferState(missing={"SFC": ["a"]}))
        self.assertIsNone(self.offers.state)

    def test_a_failure_is_logged_and_changes_nothing(self):
        self.offers.active = True
        with mock.patch.object(self.offers, "_build_state", side_effect=RuntimeError("boom")), \
                self.assertLogs("openemux.ui.core_offers_ui", "ERROR"):
            self.offers.refresh()
            self.pump()
        self.assertIsNone(self.offers.state)

    def test_the_idle_form_does_not_repeat(self):
        with mock.patch.object(self.offers, "refresh") as refresh:
            self.assertFalse(self.offers.refresh_idle())
        refresh.assert_called_once_with()

    def test_a_library_change_looks_again(self):
        with mock.patch.object(self.offers, "refresh") as refresh:
            self.win.refresh_library()
            self.win.refresh_library(force=True)
        self.assertEqual(refresh.call_count, 2)


@unittest.skipUnless(HAVE_DISPLAY, "needs a display")
class TheBanner(OffersCase):
    def test_a_console_page_speaks_about_its_own_cores(self):
        self.activate_with(CoreOfferState(missing={"SFC": ["a", "b"]}))
        self.select("SFC")
        name = get_system_display_name("SFC")
        self.assertTrue(self.offers.banner.get_revealed())
        self.assertEqual(self.offers.banner.get_title(), self.said("banner.cores.missing.console", console=name))
        self.assertEqual(self.offers.banner.get_button_label(), self.said("banner.cores.download"))
        self.select("FC")
        self.assertFalse(self.offers.banner.get_revealed())

    def test_the_library_counts_the_consoles(self):
        self.activate_with(CoreOfferState(missing={"SFC": ["a"], "FC": ["b"]}))
        self.select(ALL_CONSOLES_ID)
        self.assertEqual(self.offers.banner.get_title(), self.said("banner.cores.missing.library", count=2))
        self.activate_with(CoreOfferState(missing={"FC": ["b"]}))
        self.assertEqual(
            self.offers.banner.get_title(),
            self.said("banner.cores.missing.library.one", console=get_system_display_name("FC")),
        )

    def test_updates_on_a_console_page_and_on_the_library(self):
        state = CoreOfferState(outdated=["x", "y"], outdated_by_console={"SFC": ["x", "y"], "FC": ["y"]})
        self.activate_with(state)
        self.select("SFC")
        name = get_system_display_name("SFC")
        self.assertEqual(
            self.offers.banner.get_title(), self.said("banner.cores.update.console", count=2, console=name)
        )
        self.assertEqual(self.offers.banner.get_button_label(), self.said("banner.cores.update"))
        self.select("FC")
        self.assertEqual(
            self.offers.banner.get_title(),
            self.said("banner.cores.update.console.one", console=get_system_display_name("FC")),
        )
        self.select(ALL_CONSOLES_ID)
        self.assertEqual(self.offers.banner.get_title(), self.said("banner.cores.update.library", count=2))
        self.assertEqual(self.offers.banner.get_button_label(), self.said("banner.cores.update_all"))

    def test_hidden_while_a_job_writes_the_core_folder(self):
        self.activate_with(CoreOfferState(missing={"SFC": ["a"]}))
        with mock.patch.object(self.offers, "refresh", return_value=True):
            self.win._core_job_running = True
            self.assertFalse(self.offers.banner.get_revealed())
            self.win._core_job_running = False
        self.assertFalse(self.offers.banner.get_revealed())

    def test_a_job_that_ends_shows_it_again_when_nothing_refreshes(self):
        self.activate_with(CoreOfferState(missing={"SFC": ["a"]}))
        with mock.patch.object(self.offers, "refresh", return_value=False):
            self.win._core_job_running = True
            self.win._core_job_running = True  # unchanged: nothing to do
            self.win._core_job_running = False
        self.assertTrue(self.offers.banner.get_revealed())

    def test_the_assets_banner_comes_first(self):
        self.activate_with(CoreOfferState(missing={"SFC": ["a"]}))
        self.win.assets_banner.set_revealed(True)
        self.assertFalse(self.offers.banner.get_revealed())
        self.win.assets_banner.set_revealed(False)
        self.assertTrue(self.offers.banner.get_revealed())

    def test_a_language_change_redraws_it(self):
        self.activate_with(CoreOfferState(missing={"SFC": ["a"]}))
        with mock.patch.object(self.offers, "sync") as sync:
            self.win._retranslate.apply_all()
        sync.assert_called()


@unittest.skipUnless(HAVE_DISPLAY, "needs a display")
class TheActions(OffersCase):
    def test_nothing_to_activate(self):
        self.assertFalse(self.offers.activate(None))

    def test_an_update_goes_to_the_window_with_its_cores(self):
        offer = Offer(OFFER_UPDATE, ("SFC",), ("x",), "SFC")
        with mock.patch.object(self.win, "_start_core_update", return_value=True) as start:
            self.assertTrue(self.offers.activate(offer))
        start.assert_called_once_with(only=["x"])

    def test_the_button_runs_the_offer_on_screen(self):
        self.activate_with(CoreOfferState(missing={"SFC": ["a"]}))
        with mock.patch.object(self.offers, "activate") as activate:
            self.offers.banner.emit("button-clicked")
        activate.assert_called_once_with(self.offers.offer)

    def _download(self, offer, summary):
        fake = mock.Mock()

        def _download_cores(cores, on_progress=None, cancel_event=None):
            fake.cores = cores
            on_progress({"current": 1, "total": 2})
            return summary

        fake.download_cores.side_effect = _download_cores
        labels = []
        real_begin = self.win.tasks.begin

        def _begin(kind, label, **kwargs):
            labels.append(label)
            return real_begin(kind, label, **kwargs)

        with mock.patch.object(core_offers_ui, "FirstBootBootstrapper", return_value=fake), \
                mock.patch.object(self.win.tasks, "begin", _begin), \
                mock.patch.object(self.win.core_catalog, "refresh") as refreshed, \
                mock.patch.object(self.offers, "refresh", return_value=True):
            self.assertTrue(self.offers.activate(offer))
            self.pump()
        return fake, labels, refreshed

    def test_a_console_download_fetches_its_cores_under_the_banner(self):
        offer = Offer(OFFER_DOWNLOAD, ("SFC",), ("a", "b"), "SFC")
        fake, labels, refreshed = self._download(offer, {"downloaded": 2})
        self.assertEqual(fake.cores, ["a", "b"])
        self.assertEqual(
            labels, [self.said("status.cores.downloading_console", console=get_system_display_name("SFC"))]
        )
        refreshed.assert_called_once_with()
        self.assertEqual(self.toasts, [self.said("toast.cores.verify.downloaded", count=2)])
        self.assertFalse(self.win._core_job_running)
        self.assertEqual(len(self.win.tasks), 0)

    def test_a_library_download_and_a_failure(self):
        offer = Offer(OFFER_DOWNLOAD, ("SFC", "FC"), ("a",))
        failure = {"failed": 1, "failures": [{"artifact": "a", "error": "gone"}]}
        _, labels, refreshed = self._download(offer, failure)
        self.assertEqual(labels, [self.said("status.cores.repairing")])
        refreshed.assert_not_called()
        self.assertEqual(self.toasts, [self.said("toast.cores.verify.failed.one", error="a: gone")])

    def test_a_worker_that_dies_still_frees_the_core_folder(self):
        offer = Offer(OFFER_DOWNLOAD, ("SFC",), ("a",), "SFC")
        with mock.patch.object(core_offers_ui, "FirstBootBootstrapper", side_effect=RuntimeError("boom")), \
                mock.patch.object(self.offers, "refresh", return_value=True), \
                self.assertLogs("openemux.ui.core_offers_ui", "ERROR"):
            self.assertTrue(self.offers.activate(offer))
            self.pump()
        self.assertFalse(self.win._core_job_running)
        self.assertEqual(len(self.win.tasks), 0)
        self.assertEqual(self.toasts, [self.said("toast.cores.verify.failed.one", error="cores: boom")])

    def test_a_job_already_running_refuses(self):
        offer = Offer(OFFER_DOWNLOAD, ("SFC",), ("a",), "SFC")
        with mock.patch.object(self.offers, "refresh", return_value=True):
            self.win._core_job_running = True
            self.assertFalse(self.offers.activate(offer))
            self.win._core_job_running = False
        self.assertEqual(self.toasts, [self.said("toast.cores.verify.busy")])

    def test_where_cores_are_not_downloaded_nothing_starts(self):
        offer = Offer(OFFER_DOWNLOAD, ("SFC",), ("a",), "SFC")
        with mock.patch.object(core_offers_ui, "is_running_in_flatpak", return_value=True):
            self.assertFalse(self.offers.activate(offer))
        self.assertEqual(_SyncThread.started, [])

    def test_what_each_download_outcome_says(self):
        say = self.offers.download_message
        cases = [
            ({"disabled": True}, (self.said("toast.cores.verify.disabled"), 3)),
            ({"cancelled": True, "downloaded": 1}, None),
            (
                {"failed": 2, "failures": [{"artifact": "a", "error": "x"}]},
                (self.said("toast.cores.verify.failed", count=2, error="a: x"), 6),
            ),
            ({"downloaded": 1}, (self.said("toast.cores.verify.downloaded.one"), 3)),
            ({}, None),
        ]
        for summary, expected in cases:
            with self.subTest(summary=summary):
                self.assertEqual(say(summary), expected)

    def test_after_an_update_the_buildbot_is_asked_again(self):
        self.offers.active = True
        self.offers._check = (CHECK_OK, None, ["x"])
        with mock.patch.object(self.offers, "_check_now") as check:
            self.assertTrue(self.offers.after_update({"downloaded": 1}))
            self.assertFalse(self.offers.after_update({"error": "offline"}))
            self.assertFalse(self.offers.after_update({"disabled": True}))
            # A start-up check still in flight is asked again too.
            self.offers._check = (CHECK_PENDING, None, [])
            self.assertTrue(self.offers.after_update({}))
            self.offers._check = (CHECK_OFF, None, [])
            self.assertFalse(self.offers.after_update({}))
        self.assertEqual(check.call_count, 2)

    def test_an_answer_from_before_an_update_is_dropped(self):
        self.offers.active = True
        with mock.patch.object(core_offers_ui.GLib, "idle_add") as idle, self.updater(outdated=["x"]):
            self.offers._check_now()
            stale = idle.call_args.args
            self.offers._check_now()
            fresh = idle.call_args.args
        with mock.patch.object(self.offers, "refresh") as refresh:
            stale[0](*stale[1:])
            self.assertEqual(self.offers._check[0], CHECK_PENDING)
            fresh[0](*fresh[1:])
        self.assertEqual(self.offers._check[0], CHECK_OK)
        refresh.assert_called_once_with()

    def test_the_windows_update_ends_with_the_offers(self):
        with mock.patch.object(self.offers, "after_update") as after, \
                mock.patch.object(self.offers, "refresh", return_value=True):
            self.win._core_job_running = True
            self.win._on_core_update_done_ui({"downloaded": 0})
        after.assert_called_once_with({"downloaded": 0})

    def test_the_windows_update_passes_only_to_the_updater(self):
        fake = mock.Mock()
        fake.update_installed_cores.return_value = {"outdated": []}
        with mock.patch.object(window_module, "RetroArchBuildbotUpdater", return_value=fake), \
                mock.patch.object(window_module, "Thread") as thread:
            self.win._start_core_update(only=["x"])
            thread.call_args.kwargs["target"]()
        self.assertEqual(fake.update_installed_cores.call_args.kwargs["only"], ["x"])
        self.pump()


@unittest.skipUnless(HAVE_DISPLAY, "needs a display")
class TheWindowsHooks(OffersCase):
    def test_a_launch_that_fetched_a_core_looks_again(self):
        launcher = self.win.runtime_manager.retroarch_launcher
        boot = mock.Mock()
        boot.download_console_core.return_value = "ready"
        with mock.patch.object(window_module, "FirstBootBootstrapper", return_value=boot), \
                mock.patch.object(launcher, "resolve_core_path", side_effect=[None, "/x.so"]), \
                mock.patch.object(self.win, "_prepare_system_pack", return_value="ready"), \
                mock.patch.object(self.win.core_catalog, "refresh"), \
                mock.patch.object(self.offers, "refresh") as refresh:
            self.assertEqual(self.win.prepare_console_core("SFC"), "ready")
            self.pump()
        refresh.assert_called_once_with()

    def test_an_optional_core_installed_looks_again(self):
        with mock.patch.object(self.offers, "refresh") as refresh, \
                mock.patch.object(self.win.core_catalog, "refresh"):
            self.win._extra_core_jobs["x_libretro.so"] = []
            self.win._on_extra_core_done_ui(self.win.tasks.begin("cores", "x"), "x_libretro.so", "X", "ready")
        refresh.assert_called_once_with()


@needs_display
class TheBigPictureBanner(BigPictureCase):
    def setUp(self):
        super().setUp()
        self.offers = self.win.core_offers
        self.offers.active = True
        self.offers._check = (CHECK_OK, None, [])

    def test_the_shelf_speaks_for_the_library_and_the_games_for_their_scope(self):
        self.offers.state = CoreOfferState(missing={"SFC": ["a"]}, outdated=["x"], outdated_by_console={"FC": ["x"]})
        self.shell.open_library("FC")
        self.offers.sync()
        shelf = self.shell.shelf.banners
        games = self.shell.library.banners
        self.assertTrue(shelf.cores.get_visible())
        self.assertEqual(
            shelf.cores.title_label.get_label(),
            self.said("banner.cores.missing.library.one", console=get_system_display_name("SFC")),
        )
        self.assertEqual(shelf.cores.icon.get_icon_name(), "folder-download-symbolic")
        self.assertTrue(games.cores.get_visible())
        # The games page's is a chip in its header row (issue 1527): the
        # action in a word or two, the desktop's sentence as its tooltip.
        self.assertTrue(games.cores.has_css_class("bp-banner-chip"))
        self.assertEqual(
            games.cores.title_label.get_label(),
            self.said("big_picture.banner.cores_chip", action=self.said("banner.cores.update")),
        )
        self.assertEqual(
            games.cores.get_tooltip_text(),
            self.said("banner.cores.update.console.one", console=get_system_display_name("FC")),
        )
        self.assertEqual(games.cores.icon.get_icon_name(), "software-update-available-symbolic")
        self.assertEqual(games.cores.detail_label.get_label(), "")
        self.assertFalse(shelf.cores.has_css_class("bp-banner-chip"))
        with mock.patch.object(self.offers, "activate") as activate:
            games.cores.emit("clicked")
        activate.assert_called_once_with(games.cores_offer)

    def test_nothing_to_offer_hides_it(self):
        self.offers.state = CoreOfferState()
        self.offers.sync()
        self.assertFalse(self.shell.shelf.banners.cores.get_visible())
        self.assertFalse(self.shell.shelf.banners.get_visible())


if __name__ == "__main__":
    unittest.main()
