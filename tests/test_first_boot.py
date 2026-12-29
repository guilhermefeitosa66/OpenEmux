import threading
import unittest
from contextlib import ExitStack
import urllib.error
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from openemux.core import first_boot, system_packs
from openemux.core.first_boot import FirstBootBootstrapper
from openemux.core.systems import curated_core_filenames, get_runtime_core_candidates, opt_in_core_filenames


class _FakeConfigManager:
    def __init__(self, base_dir):
        self.base_dir = Path(base_dir)
        self.roms_path = self.base_dir / "roms"
        self.playlists_dir = self.base_dir / "playlists"
        self.runtime_dir = self.base_dir / "runtime"
        self.video_driver = "auto"
        self.state = {
            "status": "pending",
            "completed_steps": [],
            "failed_step": None,
            "retry_requested": False,
            "retry_count": 0,
        }
        self.config = {
            "setup": {"bootstrap": self.state},
            "runtime": {
                "retroarch": {
                    "updater": {
                        "mode": "buildbot_all_cores",
                        "enabled": False,
                        "cores_base_url": "",
                        "core_info_base_url": "",
                        "request_timeout_sec": 5,
                        "retries": 0,
                        "parallel_downloads": 1,
                    }
                }
            },
        }

    def get_roms_path(self):
        return self.roms_path

    def get_playlists_dir(self):
        return self.playlists_dir

    def get_runtime_dir(self):
        return self.runtime_dir

    def get_retroarch_updater_settings(self):
        return self.config["runtime"]["retroarch"]["updater"]

    def save_config(self, config=None):
        if config:
            self.config = config

    def ensure_rom_directories(self):
        self.roms_path.mkdir(parents=True, exist_ok=True)
        self.playlists_dir.mkdir(parents=True, exist_ok=True)
        self.runtime_dir.mkdir(parents=True, exist_ok=True)

    def ensure_input_profiles(self):
        # no-op for this unit test
        return None

    def bootstrap_needs_run(self):
        return self.state.get("status") in ("pending", "running") or self.state.get("retry_requested", False)

    def get_bootstrap_state(self):
        return self.state

    def start_bootstrap_run(self):
        self.state["status"] = "running"
        self.state["failed_step"] = None
        self.state["retry_requested"] = False

    def mark_bootstrap_step_completed(self, step_id):
        if step_id not in self.state["completed_steps"]:
            self.state["completed_steps"].append(step_id)

    def finish_bootstrap_success(self):
        self.state["status"] = "completed"
        self.state["failed_step"] = None
        self.state["retry_requested"] = False

    def get_retroarch_video_driver(self):
        return self.video_driver

    def deferred_assets_pending(self):
        return self.state.get("deferred_assets") == "pending"

    def mark_deferred_assets_pending(self):
        self.state["deferred_assets"] = "pending"

    def mark_deferred_assets_done(self):
        self.state["deferred_assets"] = "done"

    def get_unavailable_cores(self):
        return self.state.get("cores_unavailable") or {"version": None, "names": []}

    def set_unavailable_cores(self, version, names):
        self.state["cores_unavailable"] = {"version": version, "names": sorted(names)}

    def get_flatpak_migration(self):
        stored = self.config["setup"].get("flatpak_retroarch_migration")
        return dict(stored) if stored is not None else None

    def set_flatpak_migration(self, state):
        self.config["setup"]["flatpak_retroarch_migration"] = {**state, "announced": False}

    def enable_retroarch_updater(self):
        self.config["runtime"]["retroarch"]["updater"]["enabled"] = True

    def finish_bootstrap_failure(self, step_id, error_message):
        self.state["status"] = "failed"
        self.state["failed_step"] = step_id
        self.state["last_error"] = str(error_message)
        self.state["retry_requested"] = False


class FirstBootBootstrapperTests(unittest.TestCase):
    def test_run_marks_bootstrap_completed(self):
        with TemporaryDirectory() as tmp_dir:
            cfg = _FakeConfigManager(tmp_dir)
            bootstrapper = FirstBootBootstrapper(cfg)
            events = []
            result = bootstrapper.run(on_event=lambda evt: events.append(evt["type"]))

        self.assertTrue(result["success"])
        self.assertEqual(cfg.state["status"], "completed")
        self.assertIn("openemux_config_files", cfg.state["completed_steps"])
        self.assertIn("retroarch_download_all_cores", cfg.state["completed_steps"])
        self.assertIn("bootstrap_completed", events)
        # The updater is off here, so nothing is owed for the background.
        self.assertFalse(cfg.deferred_assets_pending())

    def test_run_downloads_nothing_and_owes_everything_to_the_background(self):
        # Issue 909: the window used to wait on the curated cores; now the
        # gate is the cheap steps only, and every download is owed.
        with TemporaryDirectory() as tmp_dir:
            cfg = _FakeConfigManager(tmp_dir)
            cfg.config["runtime"]["retroarch"]["updater"]["enabled"] = True
            bootstrapper = FirstBootBootstrapper(cfg)
            recorder = _RecordingUpdater(bootstrapper.updater)
            with patch("openemux.core.first_boot.is_running_in_flatpak", return_value=False):
                result = bootstrapper.run()

        self.assertTrue(result["success"])
        self.assertEqual(cfg.state["status"], "completed")
        self.assertEqual(recorder.calls, {})
        self.assertTrue(cfg.deferred_assets_pending())


class ResumingAnInterruptedBootstrapTests(unittest.TestCase):
    """The steps are resumable: a crash mid-run must not redo the downloads."""

    def test_a_step_already_done_is_reported_as_skipped_and_not_rerun(self):
        with TemporaryDirectory() as tmp_dir:
            cfg = _FakeConfigManager(tmp_dir)
            cfg.state["completed_steps"] = ["openemux_config_files"]
            bootstrapper = FirstBootBootstrapper(cfg)
            ran = []
            bootstrapper._step_config_files = lambda on_event=None: ran.append(1)
            events = []

            bootstrapper.run(on_event=events.append)

        self.assertEqual(ran, [])
        skipped = [evt for evt in events if evt["type"] == "step_skipped"]
        self.assertEqual([evt["step_id"] for evt in skipped], ["openemux_config_files"])

    def test_a_step_that_raises_ends_the_run_and_names_the_step(self):
        with TemporaryDirectory() as tmp_dir:
            cfg = _FakeConfigManager(tmp_dir)
            bootstrapper = FirstBootBootstrapper(cfg)

            def _boom(on_event=None):
                raise RuntimeError("disk full")

            bootstrapper._step_directories = _boom
            events = []

            result = bootstrapper.run(on_event=events.append)

        self.assertFalse(result["success"])
        failed = [evt for evt in events if evt["type"] == "bootstrap_failed"]
        self.assertEqual(failed[0]["step_id"], "openemux_directories")


class TheCoreDownloadStepTests(unittest.TestCase):
    def test_inside_the_flatpak_the_cores_are_owed_like_anywhere(self):
        # It bundles its own RetroArch now, and downloads its cores (issue 1558).
        with TemporaryDirectory() as tmp_dir:
            cfg = _FakeConfigManager(tmp_dir)
            cfg.config["runtime"]["retroarch"]["updater"]["enabled"] = True
            bootstrapper = FirstBootBootstrapper(cfg)
            with patch("openemux.core.first_boot.is_running_in_flatpak", return_value=True):
                detail = bootstrapper._step_retroarch_cores()
        self.assertTrue(detail["deferred"])
        self.assertTrue(cfg.deferred_assets_pending())

    def test_the_download_progress_is_passed_on_to_the_caller(self):
        # The downloads moved to the background sweep (issue 909); it is
        # the sweep that passes each step's progress on to the banner.
        with TemporaryDirectory() as tmp_dir:
            bootstrapper = FirstBootBootstrapper(_FakeConfigManager(tmp_dir))
            bootstrapper.updater.download_all = (
                lambda on_progress=None, **_kwargs: on_progress({"type": "core"}) or _clean()
            )
            bootstrapper.updater.install_core_info = lambda on_progress=None, **_kwargs: _clean()
            bootstrapper.updater.download_shader_packs_if_missing = (
                lambda on_progress=None, **_kwargs: on_progress({"type": "shader"}) or _clean()
            )
            seen = []
            bootstrapper.download_deferred_assets(on_progress=seen.append)
        self.assertEqual(seen, [{"type": "core"}, {"type": "core"}, {"type": "shader"}])


def _clean(**extra):
    summary = {"total": 0, "downloaded": 0, "failed": 0, "failures": []}
    summary.update(extra)
    return summary


class _RecordingUpdater:
    """Stands in for the updater's download methods and records the calls."""

    def __init__(self, updater, cores=None, shaders=None, info=None, assets=None, packs=None):
        self.calls = {}
        self._cores = cores or _clean()
        self._shaders = shaders or _clean()
        self._info = info or _clean()
        self._assets = assets or _clean()
        self._packs = packs or _clean()
        updater.download_all = self._record("download_all", lambda: self._cores)
        updater.download_shader_packs_if_missing = self._record("shaders", lambda: self._shaders)
        updater.install_core_info = self._record("core_info", lambda: self._info)
        updater.download_menu_assets_if_missing = self._record("assets", lambda: self._assets)
        updater.download_system_packs_if_missing = self._record("packs", lambda: self._packs)

    def _record(self, name, result):
        def _call(**kwargs):
            self.calls[name] = kwargs
            return result()

        return _call


class TheFirstBootWaitsForNoDownloadTests(unittest.TestCase):
    """The cores step owes everything and holds the window for nothing (issue 909)."""

    def _step(self, tmp_dir, enabled=True):
        cfg = _FakeConfigManager(tmp_dir)
        cfg.config["runtime"]["retroarch"]["updater"]["enabled"] = enabled
        bootstrapper = FirstBootBootstrapper(cfg)
        recorder = _RecordingUpdater(bootstrapper.updater)
        with patch("openemux.core.first_boot.is_running_in_flatpak", return_value=False):
            detail = bootstrapper._step_retroarch_cores()
        return cfg, recorder, detail

    def test_it_downloads_nothing_itself(self):
        with TemporaryDirectory() as tmp_dir:
            _, recorder, detail = self._step(tmp_dir)
        self.assertEqual(recorder.calls, {})
        self.assertTrue(detail["deferred"])
        self.assertIsNone(detail["warning"])

    def test_everything_is_recorded_as_owed(self):
        with TemporaryDirectory() as tmp_dir:
            cfg, _, _ = self._step(tmp_dir)
        self.assertTrue(cfg.deferred_assets_pending())

    def test_with_the_updater_off_nothing_is_owed(self):
        with TemporaryDirectory() as tmp_dir:
            cfg, _, _ = self._step(tmp_dir, enabled=False)
        self.assertFalse(cfg.deferred_assets_pending())


class TheDeferredDownloadTests(unittest.TestCase):
    """The cores and shaders the first boot left for the background (#442)."""

    def _run(self, tmp_dir, cancel_event=None, video_driver="gl", **outcomes):
        cfg = _FakeConfigManager(tmp_dir)
        cfg.video_driver = video_driver
        cfg.mark_deferred_assets_pending()
        bootstrapper = FirstBootBootstrapper(cfg)
        recorder = _RecordingUpdater(bootstrapper.updater, **outcomes)
        result = bootstrapper.download_deferred_assets(cancel_event=cancel_event)
        return cfg, recorder, result

    def test_it_fetches_only_the_cores_a_picker_would_list(self):
        # Issue 908: the sweep used to fetch all ~240 cores the buildbot
        # builds; the ~200 no picker shows are an opt-in now.
        with TemporaryDirectory() as tmp_dir:
            with patch(
                "openemux.core.first_boot.pickable_core_filenames",
                return_value=["extra_libretro.so"] + curated_core_filenames()[:1],
            ):
                _, recorder, _ = self._run(tmp_dir)
        self.assertEqual(
            recorder.calls["download_all"]["skip"], curated_core_filenames() + opt_in_core_filenames()
        )
        self.assertEqual(recorder.calls["download_all"]["only"], ["extra_libretro.so"])

    def test_the_playable_set_comes_first(self):
        # Issue 909: the first boot no longer waits for the curated cores,
        # the core info and the driver's shader pack; the sweep fetches them
        # before anything else.
        with TemporaryDirectory() as tmp_dir:
            cfg = _FakeConfigManager(tmp_dir)
            cfg.mark_deferred_assets_pending()
            # "auto" resolves to the platform's driver (gl here, d3d11 on
            # Windows), and the driver decides which pack comes first.
            cfg.video_driver = "gl"
            bootstrapper = FirstBootBootstrapper(cfg)
            order = []
            recorder = _RecordingUpdater(bootstrapper.updater)
            real = {name: getattr(bootstrapper.updater, name) for name in
                    ("download_all", "install_core_info", "download_shader_packs_if_missing")}
            for name, fn in real.items():
                def _noting(fn=fn, name=name, **kwargs):
                    order.append((name, kwargs.get("only"), kwargs.get("packs")))
                    return fn(**kwargs)
                setattr(bootstrapper.updater, name, _noting)
            bootstrapper.download_deferred_assets()
        self.assertEqual(order[0], ("download_all", curated_core_filenames(), None))
        self.assertEqual(order[1][0], "install_core_info")
        self.assertEqual(order[2][0], "download_all")
        self.assertEqual(order[3], ("download_shader_packs_if_missing", None, ["shaders_glsl", "shaders_slang"]))
        self.assertIn("download_all", recorder.calls)

    def test_a_failure_in_the_playable_set_leaves_the_debt_owed(self):
        with TemporaryDirectory() as tmp_dir:
            cfg = _FakeConfigManager(tmp_dir)
            cfg.mark_deferred_assets_pending()
            bootstrapper = FirstBootBootstrapper(cfg)
            failing = _clean(failed=3, failures=[{"artifact": "manifest", "error": "offline"}])
            bootstrapper.updater.download_all = lambda **_kw: failing
            bootstrapper.updater.install_core_info = lambda **_kw: _clean()
            bootstrapper.updater.download_shader_packs_if_missing = lambda **_kw: _clean()
            with self.assertLogs("openemux.core.first_boot", "WARNING"):
                result = bootstrapper.download_deferred_assets()
        self.assertTrue(cfg.deferred_assets_pending())
        self.assertEqual(result["failed"], 6)
        self.assertEqual(result["playable"], failing)

    def test_missing_core_info_is_only_a_warning(self):
        with TemporaryDirectory() as tmp_dir:
            info = _clean(failed=1, failures=[{"artifact": "core_info", "error": "404"}])
            with self.assertLogs("openemux.core.first_boot", "WARNING") as logs:
                cfg, _, result = self._run(tmp_dir, info=info)
        self.assertFalse(cfg.deferred_assets_pending())
        self.assertEqual(result["failed"], 0)
        self.assertIn("core_info: 404", "\n".join(logs.output))

    def test_opting_in_fetches_every_core(self):
        with TemporaryDirectory() as tmp_dir:
            cfg = _FakeConfigManager(tmp_dir)
            cfg.config["runtime"]["retroarch"]["updater"]["download_all_cores"] = True
            cfg.mark_deferred_assets_pending()
            bootstrapper = FirstBootBootstrapper(cfg)
            recorder = _RecordingUpdater(bootstrapper.updater)
            bootstrapper.download_deferred_assets()
        self.assertIsNone(recorder.calls["download_all"]["only"])
        self.assertEqual(
            recorder.calls["download_all"]["skip"], curated_core_filenames() + opt_in_core_filenames()
        )

    def test_the_info_files_are_looked_for_in_the_updaters_core_dir_first(self):
        with TemporaryDirectory() as tmp_dir:
            bootstrapper = FirstBootBootstrapper(_FakeConfigManager(tmp_dir))
            dirs = bootstrapper._core_info_dirs()
        self.assertEqual(dirs[0], bootstrapper.updater.core_dir)
        self.assertGreater(len(dirs), 1)

    def test_it_fetches_the_drivers_shader_pack_first_and_the_other_after(self):
        for driver, packs in (
            ("gl", ["shaders_glsl", "shaders_slang"]),
            ("vulkan", ["shaders_slang", "shaders_glsl"]),
            ("sdl2", ["shaders_glsl", "shaders_slang"]),
        ):
            with self.subTest(driver=driver), TemporaryDirectory() as tmp_dir:
                _, recorder, _ = self._run(tmp_dir, video_driver=driver)
                self.assertEqual(recorder.calls["shaders"]["packs"], packs)

    def test_a_clean_sweep_pays_the_debt(self):
        with TemporaryDirectory() as tmp_dir:
            cfg, _, result = self._run(tmp_dir)
        self.assertFalse(cfg.deferred_assets_pending())
        self.assertEqual((result["failed"], result["cancelled"]), (0, False))

    def test_a_failure_leaves_it_owed_for_the_next_launch(self):
        cores = _clean(failed=1, failures=[{"artifact": "x.zip", "error": "reset"}])
        with TemporaryDirectory() as tmp_dir:
            with self.assertLogs("openemux.core.first_boot", "WARNING"):
                cfg, _, result = self._run(tmp_dir, cores=cores)
        self.assertTrue(cfg.deferred_assets_pending())
        # The fake answers both core sweeps (the playable set and the rest).
        self.assertEqual(result["failed"], 2)

    def test_a_cancelled_sweep_leaves_it_owed_and_skips_the_rest(self):
        cancel = threading.Event()
        cancel.set()
        with TemporaryDirectory() as tmp_dir:
            with self.assertLogs("openemux.core.first_boot", "WARNING"):
                cfg, recorder, result = self._run(
                    tmp_dir, cancel_event=cancel, cores=_clean(cancelled=4)
                )
        self.assertTrue(cfg.deferred_assets_pending())
        self.assertTrue(result["cancelled"])
        # Only the playable set was asked for before the event was seen.
        self.assertIs(recorder.calls["download_all"]["cancel_event"], cancel)
        self.assertEqual(recorder.calls["download_all"]["only"], curated_core_filenames())
        self.assertNotIn("core_info", recorder.calls)
        self.assertNotIn("shaders", recorder.calls)

    def test_cores_cancelled_without_the_event_still_count(self):
        with TemporaryDirectory() as tmp_dir:
            with self.assertLogs("openemux.core.first_boot", "WARNING"):
                cfg, _, result = self._run(tmp_dir, cores=_clean(cancelled=1))
        self.assertTrue(result["cancelled"])
        self.assertTrue(cfg.deferred_assets_pending())


class _CoreFolders:
    """Two core folders standing in for every directory the launcher searches."""

    def __init__(self, tmp_dir):
        self.download = Path(tmp_dir) / "download"
        self.system = Path(tmp_dir) / "system"
        self.download.mkdir()
        self.system.mkdir()

    def put(self, folder, *names):
        for name in names:
            (folder / name).write_bytes(b"core")

    def everything_in(self, folder, but=()):
        self.put(folder, *[name for name in curated_core_filenames() if name not in but])

    def patches(self, flatpak=False):
        return (
            patch(
                "openemux.core.first_boot.core_search_dirs",
                return_value=[self.download, self.system],
            ),
            patch("openemux.core.first_boot.is_running_in_flatpak", return_value=flatpak),
        )


class MissingCuratedCoresTests(unittest.TestCase):
    """The start-up check behind issue #512: what no searched folder holds."""

    def _missing(self, tmp_dir, arrange, flatpak=False, **kwargs):
        folders = _CoreFolders(tmp_dir)
        cfg = _FakeConfigManager(tmp_dir)
        arrange(folders, cfg)
        bootstrapper = FirstBootBootstrapper(cfg)
        dirs_patch, flatpak_patch = folders.patches(flatpak)
        with dirs_patch, flatpak_patch:
            return bootstrapper.missing_curated_cores(**kwargs)

    def test_nothing_is_missing_when_every_core_is_there(self):
        with TemporaryDirectory() as tmp_dir:
            missing = self._missing(tmp_dir, lambda f, _c: f.everything_in(f.download))
        self.assertEqual(missing, [])

    def test_a_core_in_a_system_folder_is_not_missing(self):
        first = curated_core_filenames()[0]

        def arrange(folders, _cfg):
            folders.everything_in(folders.download, but=[first])
            folders.put(folders.system, first)

        with TemporaryDirectory() as tmp_dir:
            self.assertEqual(self._missing(tmp_dir, arrange), [])

    def test_an_empty_folder_misses_the_whole_curated_set(self):
        with TemporaryDirectory() as tmp_dir:
            missing = self._missing(tmp_dir, lambda _f, _c: None)
        self.assertEqual(missing, curated_core_filenames())

    def test_names_known_as_unavailable_are_left_out(self):
        first, second = curated_core_filenames()[:2]

        def arrange(folders, cfg):
            folders.everything_in(folders.download, but=[first, second])
            cfg.set_unavailable_cores(first_boot.__version__, [first])

        with TemporaryDirectory() as tmp_dir:
            self.assertEqual(self._missing(tmp_dir, arrange), [second])
        with TemporaryDirectory() as tmp_dir:
            self.assertEqual(
                self._missing(tmp_dir, arrange, ignore_unavailable=False), [first, second]
            )

    def test_names_remembered_by_another_version_are_checked_again(self):
        first = curated_core_filenames()[0]

        def arrange(folders, cfg):
            folders.everything_in(folders.download, but=[first])
            cfg.set_unavailable_cores("0.0.1", [first])

        with TemporaryDirectory() as tmp_dir:
            self.assertEqual(self._missing(tmp_dir, arrange), [first])

    def test_inside_the_flatpak_missing_cores_are_found_too(self):
        # Its cores are OpenEmux's to download now (issue 1558).
        with TemporaryDirectory() as tmp_dir:
            self.assertEqual(
                len(self._missing(tmp_dir, lambda _f, _c: None, flatpak=True)), len(curated_core_filenames())
            )


class RepairingMissingCoresTests(unittest.TestCase):
    """Bringing back the curated cores without touching the setup (#512)."""

    def _repair(self, tmp_dir, arrange=None, enabled=True, cores=None, **kwargs):
        folders = _CoreFolders(tmp_dir)
        cfg = _FakeConfigManager(tmp_dir)
        cfg.state["status"] = "completed"
        cfg.state["completed_steps"] = ["retroarch_download_all_cores"]
        cfg.config["runtime"]["retroarch"]["updater"]["enabled"] = enabled
        if arrange:
            arrange(folders, cfg)
        bootstrapper = FirstBootBootstrapper(cfg)
        bootstrapper.updater.core_dir = folders.download
        recorder = _RecordingUpdater(bootstrapper.updater, cores=cores)
        dirs_patch, flatpak_patch = folders.patches()
        with dirs_patch, flatpak_patch:
            summary = bootstrapper.repair_missing_cores(**kwargs)
        return cfg, recorder, summary

    def _two_missing(self, folders, _cfg):
        folders.everything_in(folders.download, but=curated_core_filenames()[:2])

    def test_a_healthy_install_asks_the_network_nothing(self):
        told = []
        with TemporaryDirectory() as tmp_dir:
            cfg, recorder, summary = self._repair(
                tmp_dir, lambda f, _c: f.everything_in(f.download), on_missing=told.append
            )
        self.assertEqual(recorder.calls, {})
        self.assertEqual(summary["missing"], [])
        self.assertEqual(told, [])
        self.assertNotIn("cores_unavailable", cfg.state)

    def test_only_the_missing_cores_are_downloaded(self):
        told = []
        cancel = threading.Event()
        with TemporaryDirectory() as tmp_dir:
            cfg, recorder, summary = self._repair(
                tmp_dir,
                self._two_missing,
                cores=_clean(downloaded=2, unlisted=[]),
                on_missing=told.append,
                cancel_event=cancel,
            )
        missing = curated_core_filenames()[:2]
        self.assertEqual(recorder.calls["download_all"]["only"], missing)
        self.assertIs(recorder.calls["download_all"]["cancel_event"], cancel)
        self.assertEqual(told, [missing])
        self.assertEqual(summary["downloaded"], 2)
        self.assertIn("core_info", recorder.calls)
        self.assertEqual(cfg.state["status"], "completed")
        self.assertEqual(cfg.state["completed_steps"], ["retroarch_download_all_cores"])
        # The folder still had cores: the rest are not owed again.
        self.assertNotIn("deferred_assets", cfg.state)

    def test_an_empty_download_folder_owes_the_rest_again(self):
        with TemporaryDirectory() as tmp_dir:
            cfg, _, _ = self._repair(tmp_dir, cores=_clean(downloaded=35))
        self.assertTrue(cfg.deferred_assets_pending())

    def test_unlisted_names_are_remembered_for_this_version(self):
        first = curated_core_filenames()[0]
        with TemporaryDirectory() as tmp_dir:
            cfg, recorder, summary = self._repair(
                tmp_dir, self._two_missing, cores=_clean(downloaded=1, unlisted=[first])
            )
        self.assertEqual(
            cfg.state["cores_unavailable"],
            {"version": first_boot.__version__, "names": [first]},
        )
        self.assertEqual(summary["unlisted"], [first])

    def test_the_start_up_check_keeps_the_names_it_already_knew(self):
        known, lost = curated_core_filenames()[:2]

        def arrange(folders, cfg):
            folders.everything_in(folders.download, but=[known, lost])
            cfg.set_unavailable_cores(first_boot.__version__, [known])

        with TemporaryDirectory() as tmp_dir:
            cfg, recorder, _ = self._repair(tmp_dir, arrange, cores=_clean(downloaded=1, unlisted=[]))
        self.assertEqual(recorder.calls["download_all"]["only"], [lost])
        # Not asked about this time, so still remembered as unavailable.
        self.assertEqual(cfg.state["cores_unavailable"]["names"], [known])

    def test_the_manual_check_looks_at_unavailable_names_again(self):
        first = curated_core_filenames()[0]

        def arrange(folders, cfg):
            folders.everything_in(folders.download, but=[first])
            cfg.set_unavailable_cores(first_boot.__version__, [first])

        with TemporaryDirectory() as tmp_dir:
            _, recorder, _ = self._repair(tmp_dir, arrange)
        self.assertEqual(recorder.calls, {})
        with TemporaryDirectory() as tmp_dir:
            cfg, recorder, _ = self._repair(tmp_dir, arrange, manual=True)
        self.assertEqual(recorder.calls["download_all"]["only"], [first])
        # Listed this time: it is no longer remembered as unavailable.
        self.assertEqual(cfg.state["cores_unavailable"]["names"], [])

    def test_nothing_downloaded_installs_no_core_info(self):
        with TemporaryDirectory() as tmp_dir:
            _, recorder, _ = self._repair(tmp_dir, self._two_missing, cores=_clean())
        self.assertNotIn("core_info", recorder.calls)

    def test_with_the_updater_off_nothing_is_fetched(self):
        with TemporaryDirectory() as tmp_dir:
            _, recorder, summary = self._repair(tmp_dir, self._two_missing, enabled=False)
        self.assertTrue(summary["disabled"])
        self.assertEqual(recorder.calls, {})

    def test_a_failure_is_reported_and_remembers_nothing(self):
        cores = _clean(failed=1, failures=[{"artifact": "manifest", "error": "offline"}])
        with TemporaryDirectory() as tmp_dir:
            cfg, _, summary = self._repair(tmp_dir, self._two_missing, cores=cores)
        self.assertEqual(summary["failed"], 1)
        self.assertEqual(summary["failures"], cores["failures"])
        self.assertNotIn("cores_unavailable", cfg.state)

    def test_a_cancellation_is_reported(self):
        cancel = threading.Event()
        cancel.set()
        with TemporaryDirectory() as tmp_dir:
            _, _, summary = self._repair(tmp_dir, self._two_missing, cancel_event=cancel)
        self.assertTrue(summary["cancelled"])
        with TemporaryDirectory() as tmp_dir:
            _, _, summary = self._repair(tmp_dir, self._two_missing, cores=_clean(cancelled=2))
        self.assertTrue(summary["cancelled"])

    def test_an_updater_exception_does_not_escape(self):
        with TemporaryDirectory() as tmp_dir:
            folders = _CoreFolders(tmp_dir)
            cfg = _FakeConfigManager(tmp_dir)
            cfg.config["runtime"]["retroarch"]["updater"]["enabled"] = True
            bootstrapper = FirstBootBootstrapper(cfg)
            bootstrapper.updater.core_dir = folders.download

            def _boom(**_kwargs):
                raise OSError("disk full")

            bootstrapper.updater.download_all = _boom
            dirs_patch, flatpak_patch = folders.patches()
            with dirs_patch, flatpak_patch, self.assertLogs("openemux.core.first_boot", "ERROR"):
                summary = bootstrapper.repair_missing_cores()
        self.assertEqual(summary["failed"], 1)
        self.assertEqual(summary["failures"], [{"artifact": "repair", "error": "disk full"}])


class WhatTheFailureMessageSaysTests(unittest.TestCase):
    def test_a_failure_with_no_details_at_all_still_says_something(self):
        # "Something failed" is not actionable, but neither is an empty string.
        self.assertEqual(
            first_boot._first_failure_reason({"failures": []}, {}),
            "no details reported",
        )


class OfflineFirstBootTests(unittest.TestCase):
    """Installing offline from a package that bundles cores must still work."""

    def _bootstrapper(self, tmp_dir):
        cfg = _FakeConfigManager(tmp_dir)
        cfg.config["runtime"]["retroarch"]["updater"]["enabled"] = True
        cfg.config["runtime"]["retroarch"]["updater"]["cores_base_url"] = (
            "https://example.invalid/buildbot/"
        )
        return cfg, FirstBootBootstrapper(cfg)

    def test_offline_the_first_boot_completes_and_owes_the_downloads(self):
        # Issue 909: the app opens without a connection; the debt is for the
        # background sweep, which fails quietly and tries again next start.
        with TemporaryDirectory() as tmp_dir:
            cfg, bootstrapper = self._bootstrapper(tmp_dir)
            with patch(
                "urllib.request.urlopen",
                side_effect=urllib.error.URLError("Network is unreachable"),
            ), patch("openemux.core.first_boot.is_running_in_flatpak", return_value=False):
                result = bootstrapper.run()
                self.assertTrue(cfg.deferred_assets_pending())
                with self.assertLogs("openemux.core.first_boot", "WARNING") as logs:
                    sweep = bootstrapper.download_deferred_assets()

        self.assertTrue(result["success"])
        self.assertEqual(cfg.state["status"], "completed")
        self.assertIn("retroarch_download_all_cores", cfg.state["completed_steps"])
        self.assertGreater(sweep["failed"], 0)
        self.assertTrue(cfg.deferred_assets_pending())
        self.assertIn("unreachable", "\n".join(logs.output))

    def test_an_empty_listing_leaves_the_debt_owed(self):
        with TemporaryDirectory() as tmp_dir:
            cfg, bootstrapper = self._bootstrapper(tmp_dir)
            cfg.mark_deferred_assets_pending()
            bootstrapper.updater.download_shader_packs_if_missing = (
                lambda on_progress=None, **_kwargs: {"total": 0, "downloaded": 0, "failed": 0, "failures": []}
            )
            bootstrapper.updater.install_core_info = (
                lambda on_progress=None, **_kwargs: {"total": 0, "downloaded": 0, "failed": 0, "failures": []}
            )
            with patch(
                "urllib.request.urlopen",
                return_value=_FakeListing(b"<html>the layout changed</html>"),
            ), self.assertLogs("openemux.core.first_boot", "WARNING"):
                sweep = bootstrapper.download_deferred_assets()

        self.assertGreater(sweep["failed"], 0)
        self.assertTrue(cfg.deferred_assets_pending())


class DownloadingACoreOnDemandTests(unittest.TestCase):
    """A launch that found no core fetches the console's (issue 909)."""

    def _bootstrapper(self, tmp_dir, enabled=True):
        cfg = _FakeConfigManager(tmp_dir)
        cfg.config["runtime"]["retroarch"]["updater"]["enabled"] = enabled
        return FirstBootBootstrapper(cfg)

    def test_it_asks_for_the_consoles_candidates_and_reports_ready(self):
        with TemporaryDirectory() as tmp_dir:
            bootstrapper = self._bootstrapper(tmp_dir)
            recorder = _RecordingUpdater(bootstrapper.updater, cores=_clean(downloaded=1))
            with patch("openemux.core.first_boot.is_running_in_flatpak", return_value=False):
                state = bootstrapper.download_console_core("SFC")
        self.assertEqual(state, "ready")
        self.assertEqual(
            recorder.calls["download_all"]["only"], get_runtime_core_candidates("SFC")
        )

    def test_nothing_downloaded_is_a_failure(self):
        with TemporaryDirectory() as tmp_dir:
            bootstrapper = self._bootstrapper(tmp_dir)
            _RecordingUpdater(bootstrapper.updater, cores=_clean(failed=2))
            with patch("openemux.core.first_boot.is_running_in_flatpak", return_value=False):
                self.assertEqual(bootstrapper.download_console_core("SFC"), "failed")

    def test_a_set_event_is_a_cancellation(self):
        cancel = threading.Event()
        cancel.set()
        with TemporaryDirectory() as tmp_dir:
            bootstrapper = self._bootstrapper(tmp_dir)
            _RecordingUpdater(bootstrapper.updater, cores=_clean(cancelled=2))
            with patch("openemux.core.first_boot.is_running_in_flatpak", return_value=False):
                state = bootstrapper.download_console_core("SFC", cancel_event=cancel)
        self.assertEqual(state, "cancelled")

    def test_with_the_updater_off_the_launcher_decides(self):
        with TemporaryDirectory() as tmp_dir:
            off = self._bootstrapper(tmp_dir, enabled=False)
            recorder = _RecordingUpdater(off.updater)
            with patch("openemux.core.first_boot.is_running_in_flatpak", return_value=False):
                self.assertEqual(off.download_console_core("SFC"), "ready")
        self.assertEqual(recorder.calls, {})


class DownloadingTheOfferedCoresTests(unittest.TestCase):
    """The cores banner fetches a list of cores (issue 1394)."""

    def _bootstrapper(self, tmp_dir, enabled=True):
        cfg = _FakeConfigManager(tmp_dir)
        cfg.config["runtime"]["retroarch"]["updater"]["enabled"] = enabled
        return FirstBootBootstrapper(cfg)

    def _download(self, cores, wanted=("a_libretro.so", "b_libretro.so"), cancel=None):
        with TemporaryDirectory() as tmp_dir:
            bootstrapper = self._bootstrapper(tmp_dir)
            recorder = _RecordingUpdater(bootstrapper.updater, cores=cores)
            with patch("openemux.core.first_boot.is_running_in_flatpak", return_value=False):
                summary = bootstrapper.download_cores(list(wanted), cancel_event=cancel)
        return summary, recorder

    def test_the_cores_come_down_with_their_info(self):
        summary, recorder = self._download(_clean(downloaded=2))
        self.assertEqual(recorder.calls["download_all"]["only"], ["a_libretro.so", "b_libretro.so"])
        self.assertIn("core_info", recorder.calls)
        self.assertEqual((summary["downloaded"], summary["failed"]), (2, 0))
        self.assertFalse(summary["cancelled"])

    def test_nothing_downloaded_fetches_no_info(self):
        summary, recorder = self._download(_clean(failed=1, failures=[{"artifact": "a", "error": "x"}]))
        self.assertNotIn("core_info", recorder.calls)
        self.assertEqual(summary["failed"], 1)
        self.assertEqual(summary["failures"], [{"artifact": "a", "error": "x"}])

    def test_a_core_the_listing_lacks_is_remembered_not_failed(self):
        # Not built for this machine: no later offer lists it in this version.
        from openemux import __version__

        with TemporaryDirectory() as tmp_dir:
            bootstrapper = self._bootstrapper(tmp_dir)
            cfg = bootstrapper.config_manager
            cfg.set_unavailable_cores(__version__, ["c_libretro.so"])
            _RecordingUpdater(
                bootstrapper.updater, cores=_clean(downloaded=1, unlisted=["b_libretro.so"])
            )
            with patch("openemux.core.first_boot.is_running_in_flatpak", return_value=False):
                summary = bootstrapper.download_cores(["a_libretro.so", "b_libretro.so"])
            stored = cfg.get_unavailable_cores()
            # A record from another version is replaced, not extended.
            cfg.set_unavailable_cores("0.0.1", ["c_libretro.so"])
            with patch("openemux.core.first_boot.is_running_in_flatpak", return_value=False):
                bootstrapper.download_cores(["b_libretro.so"])
            replaced = cfg.get_unavailable_cores()
        self.assertEqual(summary["failed"], 0)
        self.assertEqual(summary["unlisted"], ["b_libretro.so"])
        self.assertEqual(stored, {"version": __version__, "names": ["b_libretro.so", "c_libretro.so"]})
        self.assertEqual(replaced, {"version": __version__, "names": ["b_libretro.so"]})

    def test_a_set_event_is_a_cancellation(self):
        cancel = threading.Event()
        cancel.set()
        summary, _ = self._download(_clean(), cancel=cancel)
        self.assertTrue(summary["cancelled"])

    def test_an_empty_list_asks_for_nothing(self):
        summary, recorder = self._download(_clean(), wanted=())
        self.assertEqual(recorder.calls, {})
        self.assertEqual(summary["downloaded"], 0)

    def test_a_crash_is_reported_not_raised(self):
        with TemporaryDirectory() as tmp_dir:
            bootstrapper = self._bootstrapper(tmp_dir)
            bootstrapper.updater.download_all = lambda **_kwargs: 1 / 0
            with patch("openemux.core.first_boot.is_running_in_flatpak", return_value=False), \
                    self.assertLogs("openemux.core.first_boot", "ERROR"):
                summary = bootstrapper.download_cores(["a_libretro.so"])
        self.assertEqual(summary["failed"], 1)
        self.assertEqual(summary["failures"][0]["artifact"], "cores")

    def test_with_the_updater_off_nothing_is_asked(self):
        with TemporaryDirectory() as tmp_dir:
            off = self._bootstrapper(tmp_dir, enabled=False)
            recorder = _RecordingUpdater(off.updater)
            with patch("openemux.core.first_boot.is_running_in_flatpak", return_value=False):
                self.assertTrue(off.download_cores(["a_libretro.so"])["disabled"])
        self.assertEqual(recorder.calls, {})


class TheOptInCoreTests(unittest.TestCase):
    """FinalBurn Neo comes down only when the user picks it (issue 1142)."""

    def _bootstrapper(self, tmp_dir, enabled=True):
        cfg = _FakeConfigManager(tmp_dir)
        cfg.config["runtime"]["retroarch"]["updater"]["enabled"] = enabled
        return FirstBootBootstrapper(cfg)

    def test_a_launch_never_fetches_it(self):
        with TemporaryDirectory() as tmp_dir:
            bootstrapper = self._bootstrapper(tmp_dir)
            recorder = _RecordingUpdater(bootstrapper.updater, cores=_clean(downloaded=1))
            with patch("openemux.core.first_boot.is_running_in_flatpak", return_value=False):
                self.assertEqual(bootstrapper.download_console_core("ARCADE"), "failed")
        self.assertEqual(recorder.calls, {})

    def test_choosing_it_fetches_it_and_its_info(self):
        with TemporaryDirectory() as tmp_dir:
            bootstrapper = self._bootstrapper(tmp_dir)
            recorder = _RecordingUpdater(bootstrapper.updater, cores=_clean(downloaded=1))
            with patch("openemux.core.first_boot.is_running_in_flatpak", return_value=False):
                state = bootstrapper.download_opt_in_core("fbneo_libretro.so")
        self.assertEqual(state, "ready")
        self.assertEqual(recorder.calls["download_all"]["only"], ["fbneo_libretro.so"])
        self.assertIn("core_info", recorder.calls)

    def test_a_failed_or_cancelled_download_says_so(self):
        cancel = threading.Event()
        cancel.set()
        with TemporaryDirectory() as tmp_dir:
            bootstrapper = self._bootstrapper(tmp_dir)
            _RecordingUpdater(bootstrapper.updater, cores=_clean(failed=1))
            with patch("openemux.core.first_boot.is_running_in_flatpak", return_value=False):
                self.assertEqual(bootstrapper.download_opt_in_core("fbneo_libretro.so"), "failed")
                self.assertEqual(
                    bootstrapper.download_opt_in_core("fbneo_libretro.so", cancel_event=cancel),
                    "cancelled",
                )

    def test_with_the_updater_off_nothing_comes_down(self):
        with TemporaryDirectory() as tmp_dir:
            off = self._bootstrapper(tmp_dir, enabled=False)
            recorder = _RecordingUpdater(off.updater)
            with patch("openemux.core.first_boot.is_running_in_flatpak", return_value=False):
                self.assertEqual(off.download_opt_in_core("fbneo_libretro.so"), "unavailable")
        self.assertEqual(recorder.calls, {})


class _FakeListing:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def read(self):
        return self.payload



class RetroArchsMenuAssetsTests(unittest.TestCase):
    """The fonts and icons RetroArch's notifications and menu read (issue 1108)."""

    def _bootstrapper(self, tmp_dir, enabled=True):
        cfg = _FakeConfigManager(tmp_dir)
        cfg.config["runtime"]["retroarch"]["updater"]["enabled"] = enabled
        return cfg, FirstBootBootstrapper(cfg)

    def _on_linux(self, windows=False, flatpak=False, vendored=True):
        stack = ExitStack()
        stack.enter_context(patch("openemux.core.first_boot.IS_WINDOWS", windows))
        stack.enter_context(
            patch("openemux.core.first_boot.is_running_in_flatpak", return_value=flatpak)
        )
        stack.enter_context(
            patch("openemux.core.first_boot.vendored_retroarch_present", return_value=vendored)
        )
        return stack

    def _install_markers(self, cfg):
        root = cfg.get_runtime_dir() / "retroarch_assets"
        for marker in ("ozone/regular.ttf", "ozone/bold.ttf", "xmb/monochrome/png/menu_check.png"):
            (root / marker).parent.mkdir(parents=True, exist_ok=True)
            (root / marker).write_bytes(b"x")

    def test_the_sweep_fetches_them_after_the_shader_packs(self):
        with TemporaryDirectory() as tmp_dir:
            cfg, bootstrapper = self._bootstrapper(tmp_dir)
            cfg.mark_deferred_assets_pending()
            recorder = _RecordingUpdater(bootstrapper.updater)
            order = []
            for name in ("download_shader_packs_if_missing", "download_menu_assets_if_missing"):
                fn = getattr(bootstrapper.updater, name)

                def _noting(fn=fn, name=name, **kwargs):
                    order.append(name)
                    return fn(**kwargs)

                setattr(bootstrapper.updater, name, _noting)
            with self._on_linux():
                result = bootstrapper.download_deferred_assets()
        self.assertEqual(order, ["download_shader_packs_if_missing", "download_menu_assets_if_missing"])
        self.assertIn("cancel_event", recorder.calls["assets"])
        self.assertEqual(result["assets"], _clean())
        self.assertFalse(cfg.deferred_assets_pending())

    def test_a_failure_leaves_the_sweep_owed(self):
        assets = _clean(failed=1, failures=[{"artifact": "retroarch_assets", "error": "reset"}])
        with TemporaryDirectory() as tmp_dir:
            cfg, bootstrapper = self._bootstrapper(tmp_dir)
            cfg.mark_deferred_assets_pending()
            _RecordingUpdater(bootstrapper.updater, assets=assets)
            with self._on_linux(), self.assertLogs("openemux.core.first_boot", "WARNING") as logs:
                result = bootstrapper.download_deferred_assets()
        self.assertTrue(cfg.deferred_assets_pending())
        self.assertEqual(result["failed"], 1)
        self.assertIn("retroarch_assets: reset", "\n".join(logs.output))

    def test_a_cancelled_fetch_leaves_the_sweep_owed(self):
        with TemporaryDirectory() as tmp_dir:
            cfg, bootstrapper = self._bootstrapper(tmp_dir)
            cfg.mark_deferred_assets_pending()
            _RecordingUpdater(bootstrapper.updater, assets=_clean(cancelled=1))
            with self._on_linux(), self.assertLogs("openemux.core.first_boot", "WARNING"):
                result = bootstrapper.download_deferred_assets()
        self.assertTrue(result["cancelled"])
        self.assertTrue(cfg.deferred_assets_pending())

    def test_a_cancelled_sweep_does_not_ask_for_them(self):
        cancel = threading.Event()
        cancel.set()
        with TemporaryDirectory() as tmp_dir:
            cfg, bootstrapper = self._bootstrapper(tmp_dir)
            cfg.mark_deferred_assets_pending()
            recorder = _RecordingUpdater(bootstrapper.updater)
            with self._on_linux(), self.assertLogs("openemux.core.first_boot", "WARNING"):
                result = bootstrapper.download_deferred_assets(cancel_event=cancel)
        self.assertNotIn("assets", recorder.calls)
        self.assertEqual(result["assets"]["failed"], 0)

    def test_an_install_they_do_not_apply_to_never_asks_for_them(self):
        for where in ({"windows": True}, {"vendored": False}):
            with self.subTest(**where), TemporaryDirectory() as tmp_dir:
                cfg, bootstrapper = self._bootstrapper(tmp_dir)
                cfg.mark_deferred_assets_pending()
                recorder = _RecordingUpdater(bootstrapper.updater)
                with self._on_linux(**where):
                    bootstrapper.download_deferred_assets()
                    owed = first_boot.menu_assets_owed(cfg)
                self.assertNotIn("assets", recorder.calls)
                self.assertFalse(owed)

    def test_they_are_owed_only_with_the_updater_on_and_until_on_disk(self):
        with TemporaryDirectory() as tmp_dir:
            cfg, _ = self._bootstrapper(tmp_dir)
            with self._on_linux():
                self.assertTrue(first_boot.menu_assets_owed(cfg))
                self._install_markers(cfg)
                self.assertFalse(first_boot.menu_assets_owed(cfg))
        with TemporaryDirectory() as tmp_dir:
            cfg, _ = self._bootstrapper(tmp_dir, enabled=False)
            with self._on_linux():
                self.assertFalse(first_boot.menu_assets_owed(cfg))

    def test_the_vendored_retroarch_is_looked_for_in_the_project(self):
        with TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            with patch("openemux.core.first_boot.get_project_root", return_value=root):
                self.assertFalse(first_boot.vendored_retroarch_present())
                binary = root / first_boot.VENDORED_RETROARCH
                binary.parent.mkdir(parents=True)
                binary.write_bytes(b"")
                self.assertTrue(first_boot.vendored_retroarch_present())

    def test_an_install_whose_sweep_is_done_fetches_only_them(self):
        with TemporaryDirectory() as tmp_dir:
            _, bootstrapper = self._bootstrapper(tmp_dir)
            recorder = _RecordingUpdater(bootstrapper.updater, assets=_clean(downloaded=1))
            cancel = threading.Event()
            with self._on_linux():
                result = bootstrapper.download_menu_assets(
                    on_progress=lambda _event: None, cancel_event=cancel
                )
        self.assertEqual(list(recorder.calls), ["assets", "packs"])
        self.assertIs(recorder.calls["assets"]["cancel_event"], cancel)
        self.assertEqual((result["failed"], result["cancelled"]), (0, False))
        self.assertTrue(result["assets_only"])
        self.assertEqual(result["assets"]["downloaded"], 1)

    def test_the_standalone_fetch_reports_a_failure_and_a_cancellation(self):
        for assets, expected in (
            (_clean(failed=1), (1, False)),
            (_clean(cancelled=1), (0, True)),
        ):
            with self.subTest(assets=assets), TemporaryDirectory() as tmp_dir:
                _, bootstrapper = self._bootstrapper(tmp_dir)
                _RecordingUpdater(bootstrapper.updater, assets=assets)
                with self._on_linux():
                    result = bootstrapper.download_menu_assets()
                self.assertEqual((result["failed"], result["cancelled"]), expected)


class PPSSPPsSystemFilesTests(unittest.TestCase):
    """The system files a core reads, fetched with the rest (issue 1359)."""

    def _bootstrapper(self, tmp_dir, enabled=True):
        cfg = _FakeConfigManager(tmp_dir)
        cfg.config["runtime"]["retroarch"]["updater"]["enabled"] = enabled
        return cfg, FirstBootBootstrapper(cfg)

    def _where(self, flatpak=False, vendored=True):
        stack = ExitStack()
        stack.enter_context(patch("openemux.core.first_boot.IS_WINDOWS", False))
        stack.enter_context(patch("openemux.core.first_boot.is_running_in_flatpak", return_value=flatpak))
        stack.enter_context(
            patch("openemux.core.first_boot.vendored_retroarch_present", return_value=vendored)
        )
        return stack

    def test_the_sweep_fetches_them_last_and_clears_the_debt(self):
        with TemporaryDirectory() as tmp_dir:
            cfg, bootstrapper = self._bootstrapper(tmp_dir)
            cfg.mark_deferred_assets_pending()
            recorder = _RecordingUpdater(bootstrapper.updater, packs=_clean(downloaded=1))
            cancel = threading.Event()
            with self._where():
                result = bootstrapper.download_deferred_assets(cancel_event=cancel)
        self.assertEqual(list(recorder.calls)[-1], "packs")
        self.assertIs(recorder.calls["packs"]["cancel_event"], cancel)
        self.assertEqual(result["packs"]["downloaded"], 1)
        self.assertFalse(cfg.deferred_assets_pending())

    def test_a_failure_leaves_the_sweep_owed(self):
        packs = _clean(failed=1, failures=[{"artifact": "PPSSPP", "error": "reset"}])
        with TemporaryDirectory() as tmp_dir:
            cfg, bootstrapper = self._bootstrapper(tmp_dir)
            cfg.mark_deferred_assets_pending()
            _RecordingUpdater(bootstrapper.updater, packs=packs)
            with self._where(), self.assertLogs("openemux.core.first_boot", "WARNING") as logs:
                result = bootstrapper.download_deferred_assets()
        self.assertEqual(result["failed"], 1)
        self.assertTrue(cfg.deferred_assets_pending())
        self.assertIn("PPSSPP: reset", "\n".join(logs.output))

    def test_a_cancelled_fetch_leaves_the_sweep_owed(self):
        with TemporaryDirectory() as tmp_dir:
            cfg, bootstrapper = self._bootstrapper(tmp_dir)
            cfg.mark_deferred_assets_pending()
            _RecordingUpdater(bootstrapper.updater, packs=_clean(cancelled=1))
            with self._where(), self.assertLogs("openemux.core.first_boot", "WARNING"):
                result = bootstrapper.download_deferred_assets()
        self.assertTrue(result["cancelled"])
        self.assertTrue(cfg.deferred_assets_pending())

    def test_a_sweep_cancelled_earlier_does_not_ask(self):
        cancel = threading.Event()
        cancel.set()
        with TemporaryDirectory() as tmp_dir:
            cfg, bootstrapper = self._bootstrapper(tmp_dir)
            cfg.mark_deferred_assets_pending()
            recorder = _RecordingUpdater(bootstrapper.updater)
            with self._where(), self.assertNoLogs("openemux.core.system_packs"):
                result = bootstrapper.download_deferred_assets(cancel_event=cancel)
            self.assertNotIn("packs", recorder.calls)
            self.assertEqual(result["packs"]["failed"], 0)

    def test_the_start_up_pass_fetches_them_where_menu_assets_do_not_apply(self):
        with TemporaryDirectory() as tmp_dir:
            _, bootstrapper = self._bootstrapper(tmp_dir)
            recorder = _RecordingUpdater(bootstrapper.updater, packs=_clean(failed=1))
            with self._where(vendored=False):
                result = bootstrapper.download_menu_assets()
        self.assertEqual(list(recorder.calls), ["packs"])
        self.assertEqual((result["failed"], result["cancelled"]), (1, False))
        self.assertEqual(result["packs"]["failed"], 1)

    def test_the_start_up_pass_reports_a_cancelled_pack(self):
        with TemporaryDirectory() as tmp_dir:
            _, bootstrapper = self._bootstrapper(tmp_dir)
            _RecordingUpdater(bootstrapper.updater, packs=_clean(cancelled=1))
            with self._where():
                result = bootstrapper.download_menu_assets()
        self.assertTrue(result["cancelled"])

    def test_the_start_up_pass_stops_at_a_cancelled_asset_fetch(self):
        with TemporaryDirectory() as tmp_dir:
            _, bootstrapper = self._bootstrapper(tmp_dir)
            recorder = _RecordingUpdater(bootstrapper.updater, assets=_clean(cancelled=1))
            with self._where():
                bootstrapper.download_menu_assets()
            self.assertNotIn("packs", recorder.calls)

    def test_the_start_up_pass_inside_flatpak_fetches_the_assets_and_the_packs(self):
        # Its bundled RetroArch is a vendored one (issue 1558): our fonts and
        # icons, and the system files a core reads, as anywhere else.
        with TemporaryDirectory() as tmp_dir:
            _, bootstrapper = self._bootstrapper(tmp_dir)
            recorder = _RecordingUpdater(bootstrapper.updater, packs=_clean(downloaded=2))
            with self._where(flatpak=True):
                result = bootstrapper.download_menu_assets()
        self.assertEqual(sorted(recorder.calls), ["assets", "packs"])
        self.assertEqual(result["packs"]["downloaded"], 2)

    def test_a_launch_fetches_its_consoles_pack_when_owed(self):
        cancel = threading.Event()
        for packs, expected in (
            (_clean(downloaded=1), "ready"),
            (_clean(failed=1), "failed"),
            (_clean(cancelled=1), "cancelled"),
        ):
            with self.subTest(expected=expected), TemporaryDirectory() as tmp_dir:
                _, bootstrapper = self._bootstrapper(tmp_dir)
                recorder = _RecordingUpdater(bootstrapper.updater, packs=packs)
                with self._where():
                    state = bootstrapper.download_system_pack(
                        "PSP", "ppsspp_libretro.so", cancel_event=cancel
                    )
                self.assertEqual(state, expected)
                self.assertEqual(recorder.calls["packs"]["packs"], [system_packs.PPSSPP])
                self.assertTrue(recorder.calls["packs"]["quick"])
                system_packs._launch_failures.clear()

    def test_a_failed_launch_fetch_is_not_retried_by_the_next_launches(self):
        self.addCleanup(system_packs._launch_failures.clear)
        with TemporaryDirectory() as tmp_dir:
            _, bootstrapper = self._bootstrapper(tmp_dir)
            recorder = _RecordingUpdater(bootstrapper.updater, packs=_clean(failed=1))
            with self._where():
                first = bootstrapper.download_system_pack("PSP", "ppsspp_libretro.so")
                recorder.calls.clear()
                with self.assertLogs("openemux.core.first_boot", "INFO"):
                    second = bootstrapper.download_system_pack("PSP", "ppsspp_libretro.so")
        self.assertEqual((first, second), ("failed", "ready"))
        self.assertEqual(recorder.calls, {})

    def test_a_cancel_set_during_the_fetch_is_a_cancellation(self):
        cancel = threading.Event()
        with TemporaryDirectory() as tmp_dir:
            _, bootstrapper = self._bootstrapper(tmp_dir)
            bootstrapper.updater.download_system_packs_if_missing = (
                lambda **_kwargs: cancel.set() or _clean()
            )
            with self._where():
                self.assertEqual(
                    bootstrapper.download_system_pack(
                        "PSP", "ppsspp_libretro.so", cancel_event=cancel
                    ),
                    "cancelled",
                )

    def test_a_launch_with_nothing_owed_fetches_nothing(self):
        with TemporaryDirectory() as tmp_dir:
            _, bootstrapper = self._bootstrapper(tmp_dir)
            recorder = _RecordingUpdater(bootstrapper.updater)
            with self._where():
                self.assertEqual(bootstrapper.download_system_pack("GBA", "mgba_libretro.so"), "ready")
                self.assertEqual(bootstrapper.download_system_pack("PSP", "other_libretro.so"), "ready")
            _, off = self._bootstrapper(tmp_dir, enabled=False)
            _RecordingUpdater(off.updater)
            with self._where():
                self.assertEqual(off.download_system_pack("PSP", "ppsspp_libretro.so"), "ready")
        self.assertEqual(recorder.calls, {})

    def test_a_wii_or_gamecube_launch_fetches_dolphins_pack_inside_flatpak_too(self):
        # "codehandler.bin missing!" on the first Wii game (issue 1513).
        for console, flatpak in (("WII", False), ("GC", True)):
            with self.subTest(console=console), TemporaryDirectory() as tmp_dir:
                _, bootstrapper = self._bootstrapper(tmp_dir)
                recorder = _RecordingUpdater(bootstrapper.updater, packs=_clean(downloaded=1))
                with self._where(flatpak=flatpak):
                    state = bootstrapper.download_system_pack(console, "dolphin_libretro.so")
                self.assertEqual(state, "ready")
                self.assertEqual(recorder.calls["packs"]["packs"], [system_packs.DOLPHIN])


if __name__ == "__main__":
    unittest.main()


class TheFlatpakMigrationStepTests(unittest.TestCase):
    """The first start of the new Flatpak copies the Flathub RetroArch's files (issue 1558)."""

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.cfg = _FakeConfigManager(base)
        self.home = base / "home"
        self.own = base / "sandbox" / "config" / "retroarch"
        self.legacy = self.home / ".var/app/org.libretro.RetroArch/config/retroarch"
        for patcher in (
            patch("openemux.core.first_boot.is_running_in_flatpak", return_value=True),
            patch("openemux.core.first_boot.get_real_home", return_value=self.home),
            patch("openemux.core.first_boot.flatpak_retroarch_dir", return_value=self.own),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _done_install(self):
        """An install whose first boot finished before issue 1558."""
        self.cfg.state.update(
            status="completed",
            completed_steps=[
                "openemux_config_files", "openemux_directories", "input_profiles_seed",
                "playlists_seed", "retroarch_environment", "retroarch_download_all_cores",
            ],
        )

    def _bios(self):
        (self.legacy / "system").mkdir(parents=True)
        (self.legacy / "system" / "bios.bin").write_bytes(b"bios")

    def test_an_existing_flatpak_install_opens_the_first_boot_window_for_it(self):
        self._done_install()
        bootstrapper = FirstBootBootstrapper(self.cfg)
        self.assertTrue(bootstrapper.needs_bootstrap())

    def test_outside_the_flatpak_nothing_is_owed(self):
        self._done_install()
        with patch("openemux.core.first_boot.is_running_in_flatpak", return_value=False):
            self.assertFalse(FirstBootBootstrapper(self.cfg).needs_bootstrap())

    def test_the_step_copies_turns_the_updater_on_and_owes_the_cores(self):
        self._done_install()
        self._bios()
        bootstrapper = FirstBootBootstrapper(self.cfg)
        events = []
        result = bootstrapper.run(on_event=lambda e: events.append((e["type"], e.get("step_id"))))
        self.assertTrue(result["success"])
        self.assertEqual((self.own / "system" / "bios.bin").read_bytes(), b"bios")
        self.assertTrue((self.legacy / "system" / "bios.bin").exists())
        stored = self.cfg.get_flatpak_migration()
        self.assertEqual(stored["status"], "copied")
        self.assertEqual(stored["copied"], {"system": 1})
        self.assertTrue(self.cfg.get_retroarch_updater_settings()["enabled"])
        self.assertTrue(bootstrapper.updater.settings["enabled"])
        self.assertTrue(self.cfg.deferred_assets_pending())
        # Only the new step ran: the others were done long ago.
        started = [step for kind, step in events if kind == "step_started"]
        self.assertEqual(started, [first_boot.FLATPAK_MIGRATION_STEP])
        self.assertFalse(bootstrapper.needs_bootstrap())

    def test_a_fresh_flatpak_install_runs_it_in_order_with_nothing_to_copy(self):
        bootstrapper = FirstBootBootstrapper(self.cfg)
        events = []
        bootstrapper.run(on_event=lambda e: events.append((e["type"], e.get("step_id"))))
        started = [step for kind, step in events if kind == "step_started"]
        self.assertEqual(started[-2:], [first_boot.FLATPAK_MIGRATION_STEP, "retroarch_download_all_cores"])
        self.assertEqual(self.cfg.get_flatpak_migration()["status"], "nothing")

    def test_a_full_disk_leaves_it_owed_and_the_next_start_finishes(self):
        self._done_install()
        self._bios()
        (self.legacy / "system" / "more.bin").write_bytes(b"more")
        import errno as _errno
        from openemux.core import flatpak_migration

        real = flatpak_migration._copy_one
        calls = []

        def _full_once(source, target, strip_directories=False):
            calls.append(source.name)
            if len(calls) == 2:
                raise OSError(_errno.ENOSPC, "No space left on device")
            return real(source, target, strip_directories)

        with patch("openemux.core.flatpak_migration._copy_one", side_effect=_full_once):
            FirstBootBootstrapper(self.cfg).run()
        self.assertEqual(self.cfg.get_flatpak_migration()["status"], "no_space")
        self.assertEqual(self.cfg.get_flatpak_migration()["attempts"], 1)
        self.assertTrue(self.cfg.deferred_assets_pending())
        self.cfg.mark_deferred_assets_done()
        again = FirstBootBootstrapper(self.cfg)
        self.assertTrue(again.needs_bootstrap())
        again.run()
        stored = self.cfg.get_flatpak_migration()
        self.assertEqual(stored["status"], "copied")
        self.assertEqual(stored["copied"], {"system": 1})
        self.assertEqual(stored["attempts"], 2)
        # The retry is not a first run: the updater and the sweep are left be.
        self.assertFalse(self.cfg.deferred_assets_pending())
        self.assertEqual(sorted(p.name for p in (self.own / "system").iterdir()), ["bios.bin", "more.bin"])

    def test_a_copy_that_keeps_failing_is_tried_three_times_in_all(self):
        # Review of issue 1558: the first-boot window must not come back forever.
        self._done_install()
        self._bios()
        from openemux.core import flatpak_migration

        with patch("openemux.core.flatpak_migration._copy_one",
                   side_effect=OSError(5, "Input/output error")), \
                self.assertLogs("openemux.core.flatpak_migration", level="WARNING"):
            for attempt in range(1, flatpak_migration.MAX_ATTEMPTS + 1):
                bootstrapper = FirstBootBootstrapper(self.cfg)
                self.assertTrue(bootstrapper.needs_bootstrap())
                bootstrapper.run()
                self.assertEqual(self.cfg.get_flatpak_migration()["attempts"], attempt)
        self.assertEqual(self.cfg.get_flatpak_migration()["status"], "failed")
        self.assertFalse(FirstBootBootstrapper(self.cfg).needs_bootstrap())
