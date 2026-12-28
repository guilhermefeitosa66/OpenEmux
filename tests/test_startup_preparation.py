"""Everything `main` does before the GTK stack is imported.

`main.py` sat at 40%. What was covered is the parts other tests reach on their
way past -- the bytecode redirect, the desktop-entry content. What was not is
the preparation itself: the renderer pick, the vendored typelibs a distro without the introspection
packages falls back on, and the desktop integration that has to stand down for
a packaged install.

None of it may run for real here: `prepare_process` migrates the config
directory, hijacks the root logger and replaces `sys.excepthook` for the whole
process (issue #244), and `tests/test_import_side_effects.py` exists because
that once happened merely by importing a helper. Every step is therefore
driven on its own, with the environment and the home directory redirected.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from openemux import main as main_module
from tests.platform_marks import posix_only

from tests.platform_marks import pin_not_macos

# Written as "IS_WINDOWS False means Linux"; macOS has its own tests.
setUpModule, tearDownModule = pin_not_macos("openemux.main")


class _EnvironmentCase(unittest.TestCase):
    """A test that may set environment variables without leaking them."""

    def setUp(self):
        patcher = mock.patch.dict(os.environ, {}, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ("GDK_BACKEND", "GSK_RENDERER", "GI_TYPELIB_PATH"):
            os.environ.pop(name, None)


class TheRendererPickTests(_EnvironmentCase):
    """GTK4's GL renderer can hard-crash on a mismatched host driver (issue 903).

    The AppImage tries it anyway, behind a probe file: written before GTK
    comes up, removed after the first frame, and found at the next start when
    the attempt crashed -- then, and only then, the software renderer.
    """

    def setUp(self):
        super().setUp()
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.addCleanup(setattr, main_module, "_renderer_probe", None)

    def _in_appimage(self):
        return mock.patch.object(main_module, "is_running_in_appimage", return_value=True)

    def test_the_appimage_tries_gtks_own_renderer_and_leaves_a_probe(self):
        with self._in_appimage():
            main_module._configure_gtk_renderer(self.tmp)
        self.assertNotIn("GSK_RENDERER", os.environ)
        probe = main_module.renderer_probe_path(self.tmp)
        self.assertTrue(probe.exists())
        self.assertIn(str(os.getpid()), probe.read_text(encoding="utf-8"))

    def test_a_probe_left_by_a_crashed_start_means_the_software_renderer(self):
        probe = main_module.renderer_probe_path(self.tmp)
        probe.parent.mkdir(parents=True)
        probe.write_text(f"pid=1\nversion={main_module.__version__}\n", encoding="utf-8")
        with self._in_appimage(), self.assertLogs("openemux.main", level="WARNING") as logs:
            main_module._configure_gtk_renderer(self.tmp)
        self.assertEqual(os.environ["GSK_RENDERER"], "cairo")
        self.assertTrue(any("did not reach its first frame" in line for line in logs.output))
        self.assertIsNone(main_module._renderer_probe)

    def _stale_probe(self, content):
        probe = main_module.renderer_probe_path(self.tmp)
        probe.parent.mkdir(parents=True, exist_ok=True)
        probe.write_bytes(content.encode("utf-8") if isinstance(content, str) else content)
        with self._in_appimage(), self.assertLogs("openemux.main", level="INFO") as logs:
            main_module._configure_gtk_renderer(self.tmp)
        self.assertNotIn("GSK_RENDERER", os.environ)
        # Tried over: the marker is this process's now.
        self.assertEqual(
            main_module._read_probe(probe),
            {"pid": str(os.getpid()), "version": main_module.__version__},
        )
        self.assertEqual(main_module._renderer_probe, probe)
        return "\n".join(logs.output)

    def test_a_probe_left_by_1_29_3_or_earlier_is_not_a_crash(self):
        # Those versions never cleared it after a normal session (issue 1474).
        log = self._stale_probe("pid=1\n")
        self.assertIn("is from an earlier version", log)

    def test_a_probe_from_another_version_tries_the_gpu_again(self):
        # The update retries a machine that really did crash, once.
        log = self._stale_probe("pid=1\nversion=0.0.1\n")
        self.assertIn("is from version 0.0.1", log)

    def test_a_probe_that_cannot_be_read_proves_no_crash(self):
        self._stale_probe(b"\xff\xfe not text")
        self._stale_probe("garbage with no equals sign\n")

    def test_a_process_that_returns_drops_its_own_probe(self):
        with self._in_appimage():
            main_module._configure_gtk_renderer(self.tmp)
        self.assertTrue(main_module.discard_renderer_probe())
        self.assertFalse(main_module.renderer_probe_path(self.tmp).exists())
        self.assertIsNone(main_module._renderer_probe)
        # Nothing of its own left: nothing to do.
        self.assertFalse(main_module.discard_renderer_probe())

    def test_a_probe_another_start_rewrote_is_left_to_it(self):
        with self._in_appimage():
            main_module._configure_gtk_renderer(self.tmp)
        probe = main_module.renderer_probe_path(self.tmp)
        probe.write_text(f"pid=1\nversion={main_module.__version__}\n", encoding="utf-8")
        self.assertFalse(main_module.discard_renderer_probe())
        self.assertTrue(probe.exists())

    def test_a_probe_that_will_not_go_on_return_is_not_fatal(self):
        with self._in_appimage():
            main_module._configure_gtk_renderer(self.tmp)
        with mock.patch.object(Path, "unlink", side_effect=OSError("busy")):
            self.assertFalse(main_module.discard_renderer_probe())

    def test_a_probe_that_cannot_be_written_means_the_software_renderer(self):
        unwritable = self.tmp / "file-not-a-dir"
        unwritable.write_text("x", encoding="utf-8")
        with self._in_appimage(), self.assertLogs("openemux.main", level="WARNING"):
            main_module._configure_gtk_renderer(unwritable)
        self.assertEqual(os.environ["GSK_RENDERER"], "cairo")

    def test_the_first_frame_drawn_removes_the_probe_and_names_the_renderer(self):
        with self._in_appimage():
            main_module._configure_gtk_renderer(self.tmp)
        window = mock.Mock()
        window.get_renderer.return_value = mock.Mock(spec=[])
        with self.assertLogs("openemux.main", level="INFO") as logs:
            self.assertTrue(main_module.clear_renderer_probe(window))
        self.assertFalse(main_module.renderer_probe_path(self.tmp).exists())
        self.assertTrue(any("gsk renderer in use: Mock" in line for line in logs.output))
        self.assertIsNone(main_module._renderer_probe)

    def test_clearing_with_no_probe_and_no_window_is_harmless(self):
        main_module._renderer_probe = None
        self.assertFalse(main_module.clear_renderer_probe())
        window = mock.Mock()
        window.get_renderer.return_value = None
        self.assertFalse(main_module.clear_renderer_probe(window))
        window.get_renderer.side_effect = RuntimeError("not realized")
        self.assertIsNone(main_module._renderer_name(window))

    def test_a_probe_that_will_not_delete_is_reported(self):
        with self._in_appimage():
            main_module._configure_gtk_renderer(self.tmp)
        with mock.patch.object(Path, "unlink", side_effect=OSError("busy")), self.assertLogs(
            "openemux.main", level="WARNING"
        ):
            self.assertFalse(main_module.clear_renderer_probe())

    def test_a_source_run_leaves_gtk_to_pick_for_itself(self):
        with mock.patch.object(
            main_module, "is_running_in_appimage", return_value=False
        ):
            main_module._configure_gtk_renderer(self.tmp)
        self.assertNotIn("GSK_RENDERER", os.environ)
        self.assertFalse(main_module.renderer_probe_path(self.tmp).exists())

    def test_a_renderer_the_user_chose_is_never_overridden(self):
        os.environ["GSK_RENDERER"] = "ngl"
        with self._in_appimage(), self.assertLogs("openemux.main", level="INFO"):
            main_module._configure_gtk_renderer(self.tmp)
        self.assertEqual(os.environ["GSK_RENDERER"], "ngl")
        self.assertFalse(main_module.renderer_probe_path(self.tmp).exists())

    def test_the_probe_lives_under_the_apps_own_config_directory(self):
        with mock.patch.object(main_module, "default_config_dir", return_value=self.tmp):
            self.assertEqual(
                main_module.renderer_probe_path(),
                self.tmp / "runtime" / main_module.RENDERER_PROBE_NAME,
            )


class TheVendoredTypelibsTests(_EnvironmentCase):
    """A distro that ships the GTK libraries but not the typelibs."""

    def setUp(self):
        super().setUp()
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vendored = (
            self.tmp / "AppDir" / "usr" / "lib" / "x86_64-linux-gnu" / "girepository-1.0"
        )

    def _vendor(self):
        self.vendored.mkdir(parents=True, exist_ok=True)
        (self.vendored / "Gtk-4.0.typelib").write_bytes(b"")
        (self.vendored / "Adw-1.typelib").write_bytes(b"")

    def _system_probe(self, has_them):
        """Answer only the three ``/usr`` probes, and leave the rest alone.

        `os.path.exists` cannot be blanket-patched here: from Python 3.13 on
        `Path.exists` is itself implemented on top of it, so a `lambda: False`
        also hides the vendored typelibs the test just wrote.
        """
        real = os.path.exists

        def _exists(path):
            return has_them if str(path).startswith("/usr/lib") else real(path)

        return mock.patch.object(main_module.os.path, "exists", _exists)

    def _ensure(self, system_has_them=False, project_root=None):
        with mock.patch.object(main_module, "IS_WINDOWS", False), mock.patch.object(
            main_module, "is_running_in_appimage", return_value=False
        ), self._system_probe(system_has_them), mock.patch.object(
            main_module,
            "get_project_root",
            lambda: project_root if project_root is not None else self.tmp,
        ):
            main_module._ensure_gtk_typelibs()

    def test_a_system_that_ships_the_typelibs_needs_no_fallback(self):
        self._vendor()
        self._ensure(system_has_them=True)
        self.assertNotIn("GI_TYPELIB_PATH", os.environ)

    def test_macos_never_probes_for_typelibs(self):
        # Homebrew's (or the bundle's) introspection knows its own directory.
        self._vendor()
        with mock.patch.object(main_module, "IS_MACOS", True), mock.patch.object(
            main_module, "get_project_root", lambda: self.tmp
        ), self._system_probe(False):
            main_module._ensure_gtk_typelibs()
        self.assertNotIn("GI_TYPELIB_PATH", os.environ)

    def test_a_system_without_them_falls_back_to_the_vendored_pair(self):
        self._vendor()
        with mock.patch.object(main_module, "IS_WINDOWS", False), mock.patch.object(
            main_module, "is_running_in_appimage", return_value=False
        ), self._system_probe(False), mock.patch.object(
            main_module, "get_project_root", lambda: self.tmp
        ):
            main_module._ensure_gtk_typelibs()
        self.assertEqual(os.environ["GI_TYPELIB_PATH"], str(self.vendored))

    def test_an_existing_search_path_is_kept_behind_the_vendored_one(self):
        self._vendor()
        os.environ["GI_TYPELIB_PATH"] = "/somewhere/else"
        with mock.patch.object(main_module, "IS_WINDOWS", False), mock.patch.object(
            main_module, "is_running_in_appimage", return_value=False
        ), self._system_probe(False), mock.patch.object(
            main_module, "get_project_root", lambda: self.tmp
        ):
            main_module._ensure_gtk_typelibs()
        self.assertEqual(
            os.environ["GI_TYPELIB_PATH"],
            os.pathsep.join([str(self.vendored), "/somewhere/else"]),
        )

    def test_a_tree_with_no_vendored_typelibs_changes_nothing(self):
        with mock.patch.object(main_module, "IS_WINDOWS", False), mock.patch.object(
            main_module, "is_running_in_appimage", return_value=False
        ), self._system_probe(False), mock.patch.object(
            main_module, "get_project_root", lambda: self.tmp
        ):
            main_module._ensure_gtk_typelibs()
        self.assertNotIn("GI_TYPELIB_PATH", os.environ)

    def test_a_project_root_that_cannot_be_resolved_changes_nothing(self):
        with mock.patch.object(main_module, "IS_WINDOWS", False), mock.patch.object(
            main_module, "is_running_in_appimage", return_value=False
        ), self._system_probe(False), mock.patch.object(
            main_module, "get_project_root", side_effect=RuntimeError("no root")
        ):
            main_module._ensure_gtk_typelibs()
        self.assertNotIn("GI_TYPELIB_PATH", os.environ)

    def test_the_appimage_carries_its_own_and_needs_no_fallback(self):
        with mock.patch.object(main_module, "IS_WINDOWS", False), mock.patch.object(
            main_module, "is_running_in_appimage", return_value=True
        ):
            main_module._ensure_gtk_typelibs()
        self.assertNotIn("GI_TYPELIB_PATH", os.environ)

    def test_windows_keeps_its_typelibs_inside_the_msys2_prefix(self):
        with mock.patch.object(main_module, "IS_WINDOWS", True):
            main_module._ensure_gtk_typelibs()
        self.assertNotIn("GI_TYPELIB_PATH", os.environ)


class ThePixbufLoaderCacheTests(unittest.TestCase):
    """Windows only: gdk-pixbuf reads its module file once, at init."""

    def test_linux_needs_no_loader_cache(self):
        with mock.patch.object(main_module, "IS_WINDOWS", False):
            main_module._ensure_pixbuf_loaders()

    def test_windows_builds_the_cache_before_anything_decodes_an_image(self):
        with mock.patch.object(main_module, "IS_WINDOWS", True), mock.patch(
            "openemux.core.pixbuf_loaders.ensure_loaders_cache"
        ) as ensure:
            main_module._ensure_pixbuf_loaders()
        ensure.assert_called_once()

    def test_a_cache_that_cannot_be_built_does_not_stop_start_up(self):
        # A blank cover is better than an app that will not start.
        with mock.patch.object(main_module, "IS_WINDOWS", True), mock.patch(
            "openemux.core.pixbuf_loaders.ensure_loaders_cache",
            side_effect=OSError("read-only"),
        ):
            main_module._ensure_pixbuf_loaders()


class TheWindowsAppIdTests(unittest.TestCase):
    """Issue #509: the packaged process tells the shell it is OpenEmux."""

    def test_linux_never_reaches_the_shell(self):
        with mock.patch.object(main_module, "IS_WINDOWS", False), mock.patch(
            "openemux.core.win32_shell.set_process_app_id"
        ) as declare:
            main_module._declare_windows_app_id()
        declare.assert_not_called()

    def test_the_packaged_bundle_declares_the_app_id(self):
        with mock.patch.object(main_module, "IS_WINDOWS", True), mock.patch(
            "openemux.core.win32_shell.launcher_path", return_value=Path("OpenEmux.exe")
        ), mock.patch("openemux.core.win32_shell.set_process_app_id") as declare:
            main_module._declare_windows_app_id()
        declare.assert_called_once_with(main_module.APP_ID)

    def test_a_windows_source_run_has_nothing_to_declare(self):
        # No launcher means nothing a pinned button could start.
        with mock.patch.object(main_module, "IS_WINDOWS", True), mock.patch(
            "openemux.core.win32_shell.launcher_path", return_value=None
        ), mock.patch("openemux.core.win32_shell.set_process_app_id") as declare:
            main_module._declare_windows_app_id()
        declare.assert_not_called()


class ThePreparationRunsOnceTests(unittest.TestCase):
    """Issue #244: it used to be five bare calls at module level."""

    def setUp(self):
        self.calls = []
        for name in (
            "apply_portable_environment",
            "_apply_pending_portable_import",
            "_redirect_bytecode_cache",
            "_configure_gtk_renderer",
            "migrate_legacy_config_dir",
            "configure_startup_logging",
            "_declare_windows_app_id",
            "_ensure_gtk_typelibs",
            "_ensure_pixbuf_loaders",
            "route_glib_messages",
        ):
            patcher = mock.patch.object(
                main_module, name, lambda n=name: self.calls.append(n)
            )
            patcher.start()
            self.addCleanup(patcher.stop)
        prepared = mock.patch.object(main_module, "_prepared", False)
        prepared.start()
        self.addCleanup(prepared.stop)

    def test_every_step_runs_in_the_order_the_next_one_depends_on(self):
        main_module.prepare_process()
        self.assertEqual(
            self.calls,
            [
                "apply_portable_environment",
                "_redirect_bytecode_cache",
                "_apply_pending_portable_import",
                "migrate_legacy_config_dir",
                "configure_startup_logging",
                # After the migration and the log: the renderer probe lives in
                # the config dir and the pick goes on record (issue 903).
                "_configure_gtk_renderer",
                "_declare_windows_app_id",
                "_ensure_gtk_typelibs",
                "_ensure_pixbuf_loaders",
                # Last: GLib needs the typelibs found (issue 1425).
                "route_glib_messages",
            ],
        )

    def test_a_second_call_does_nothing(self):
        # configure_startup_logging uses force=True, so a second call would
        # swap the root handlers out from under the running app.
        main_module.prepare_process()
        main_module.prepare_process()
        self.assertEqual(len(self.calls), 10)

    def test_an_import_swapped_in_at_start_up_is_logged(self):
        with mock.patch.object(
            main_module, "_apply_pending_portable_import", return_value="applied"
        ), self.assertLogs(level="INFO") as logs:
            main_module.prepare_process()
        self.assertIn("portable import at start-up: applied", "\n".join(logs.output))

    def test_the_application_is_built_only_after_the_preparation(self):
        # Importing gi.repository.Gtk runs Gtk.init(), which opens the
        # display, so GDK_BACKEND has to be set before that import.
        application = object()
        with mock.patch.object(
            main_module, "prepare_process", lambda: self.calls.append("prepare")
        ), mock.patch.dict(
            "sys.modules",
            {"openemux.app": mock.Mock(OpenEmuxApplication=lambda: application)},
        ):
            self.assertIs(main_module.build_application(), application)
        self.assertEqual(self.calls, ["prepare"])


class ThePendingPortableImportTests(unittest.TestCase):
    """Issue #768: a staged import is swapped in before anything opens the folder."""

    def apply(self, **behaviour):
        with mock.patch.object(main_module, "portable_root", return_value=Path("/p")), \
                mock.patch(
                    "openemux.core.portable_import.apply_pending_import", **behaviour
                ) as apply:
            return main_module._apply_pending_portable_import(), apply

    def test_the_result_is_passed_on(self):
        self.assertEqual(self.apply(return_value="applied")[0], "applied")

    def test_off_a_portable_install_nothing_is_even_imported(self):
        with mock.patch.object(main_module, "portable_root", return_value=None), \
                mock.patch("openemux.core.portable_import.apply_pending_import") as apply:
            self.assertIsNone(main_module._apply_pending_portable_import())
        apply.assert_not_called()

    def test_a_failure_is_written_to_the_start_up_log_and_is_not_fatal(self):
        with mock.patch.object(main_module, "append_startup_error") as record:
            result, _apply = self.apply(side_effect=RuntimeError("boom"))
        self.assertEqual(result, "error")
        record.assert_called_once()
        self.assertIn("boom", record.call_args.kwargs["exc_text"])


@posix_only("freedesktop .desktop entries and ~/.local/share")
class DesktopIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        home_patch = mock.patch.object(
            main_module.Path, "home", classmethod(lambda _cls: self.home)
        )
        home_patch.start()
        self.addCleanup(home_patch.stop)
        self.project = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.project, ignore_errors=True)
        self.logo = (
            self.project / "src" / "openemux" / "ui" / "assets" / "images" / "logo.png"
        )
        self.logo.parent.mkdir(parents=True, exist_ok=True)
        self.logo.write_bytes(b"\x89PNG\r\n\x1a\n")
        root_patch = mock.patch.object(
            main_module, "get_project_root", lambda: self.project
        )
        root_patch.start()
        self.addCleanup(root_patch.stop)
        for name, value in (
            ("is_running_in_appimage", False),
            ("is_running_in_flatpak", False),
        ):
            patcher = mock.patch.object(main_module, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        packaged = mock.patch.object(
            main_module, "_is_packaged_install", return_value=False
        )
        packaged.start()
        self.addCleanup(packaged.stop)
        # Never the machine's own data folders: OpenEmux may be installed there.
        self.system = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.system, ignore_errors=True)
        data_dirs = mock.patch.dict(os.environ, {"XDG_DATA_DIRS": str(self.system)})
        data_dirs.start()
        self.addCleanup(data_dirs.stop)

    def install(self, data_dir=None):
        """Put a package's menu entry in ``data_dir``."""
        target = (data_dir or self.system) / "applications" / self.entry().name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            "[Desktop Entry]\nName=OpenEmux\nExec=/usr/bin/openemux %U\n", encoding="utf-8"
        )
        return target

    def write_entry(self, content):
        self.entry().parent.mkdir(parents=True, exist_ok=True)
        self.entry().write_text(content, encoding="utf-8")

    def entry_of_1_30(self, command="/x/.venv/bin/python3 /x/src/openemux/main.py"):
        """The entry source runs wrote up to 1.30.0."""
        return (
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Version=1.0\n"
            "Name=OpenEmux\n"
            f"Exec={command}\n"
            f"Icon={main_module.APP_ID}\n"
            "Terminal=false\n"
            "Categories=Game;\n"
            f"StartupWMClass={main_module.APP_ID}\n"
        )

    def entry(self):
        return (
            self.home
            / ".local"
            / "share"
            / "applications"
            / f"{main_module.APP_ID}.desktop"
        )

    def icon(self):
        return (
            self.home
            / ".local"
            / "share"
            / "icons"
            / "hicolor"
            / "512x512"
            / "apps"
            / f"{main_module.APP_ID}.png"
        )

    def test_a_source_run_writes_its_own_entry_and_icon(self):
        main_module._ensure_desktop_integration()
        self.assertTrue(self.entry().is_file())
        self.assertTrue(self.icon().is_file())
        self.assertIn("Name=OpenEmux", self.entry().read_text(encoding="utf-8"))

    def test_an_unchanged_entry_is_not_rewritten(self):
        main_module._ensure_desktop_integration()
        before = self.entry().stat().st_mtime_ns
        main_module._ensure_desktop_integration()
        self.assertEqual(self.entry().stat().st_mtime_ns, before)

    def test_a_tree_with_no_logo_writes_nothing(self):
        self.logo.unlink()
        main_module._ensure_desktop_integration()
        self.assertFalse(self.entry().exists())

    def test_macos_writes_no_freedesktop_entry(self):
        with mock.patch.object(main_module, "IS_MACOS", True):
            main_module._ensure_desktop_integration()
        self.assertFalse(self.entry().exists())

    def test_a_packaged_install_owns_its_own_entry(self):
        # Writing a user-level copy would shadow the package's entry with one
        # pointing at this interpreter.
        main_module._ensure_desktop_integration()
        with mock.patch.object(
            main_module, "_is_packaged_install", return_value=True
        ):
            main_module._ensure_desktop_integration()
        self.assertFalse(self.entry().exists())

    def test_the_appimage_and_the_flatpak_do_the_same(self):
        for name in ("is_running_in_appimage", "is_running_in_flatpak"):
            main_module._ensure_desktop_integration()
            with mock.patch.object(main_module, name, return_value=True):
                main_module._ensure_desktop_integration()
            self.assertFalse(self.entry().exists(), name)

    def test_a_hand_written_entry_is_never_removed(self):
        target = self.entry()
        target.parent.mkdir(parents=True, exist_ok=True)
        for content in (
            "[Desktop Entry]\nName=Something else\n",
            self.entry_of_1_30("/x/python3 /x/src/openemux/main.py --big-picture"),
        ):
            target.write_text(content, encoding="utf-8")
            main_module._remove_generated_desktop_entry()
            self.assertTrue(target.exists())

    def test_no_entry_at_all_is_nothing_to_remove(self):
        main_module._remove_generated_desktop_entry()

    def test_an_entry_that_cannot_be_read_is_left_alone(self):
        target = self.entry()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("[Desktop Entry]\n", encoding="utf-8")
        with mock.patch.object(
            main_module.Path, "read_text", side_effect=OSError("gone")
        ):
            main_module._remove_generated_desktop_entry()
        self.assertTrue(target.exists())

    def test_windows_writes_no_desktop_entry_at_all(self):
        with mock.patch.object(main_module, "IS_WINDOWS", True):
            main_module._ensure_desktop_integration()
        self.assertFalse(self.entry().exists())

    def test_an_installed_openemux_keeps_its_menu_entry(self):
        # The user's folder comes before the package's, so any entry or icon
        # there would replace the installed app's (issue 1506).
        installed = self.install()
        main_module._ensure_desktop_integration()
        self.assertFalse(self.entry().exists())
        self.assertFalse(self.icon().exists())
        self.assertTrue(installed.exists())

    def test_every_data_folder_is_searched(self):
        # A Flatpak exports its entry in a folder of its own.
        exports = self.home / ".local" / "share" / "flatpak" / "exports" / "share"
        self.install(exports)
        os.environ["XDG_DATA_DIRS"] = f"{self.system}:{exports}"
        main_module._ensure_desktop_integration()
        self.assertFalse(self.entry().exists())

    def test_with_no_data_folders_set_the_default_ones_are_searched(self):
        searched = []
        for value in (None, ""):
            with self.subTest(value=value), mock.patch.dict(os.environ), mock.patch.object(
                main_module.os.path, "isfile", side_effect=lambda p: searched.append(str(p))
            ):
                os.environ.pop("XDG_DATA_DIRS")
                if value is not None:
                    os.environ["XDG_DATA_DIRS"] = value
                searched.clear()
                self.assertFalse(main_module._installed_desktop_entry_exists())
                self.assertEqual(
                    searched,
                    [
                        f"{folder}/applications/{self.entry().name}"
                        for folder in ("/usr/local/share", "/usr/share")
                    ],
                )

    def test_the_users_own_folder_is_not_an_install(self):
        # Some sessions list it. The entry there is the one a source run wrote:
        # taken for a package's, it would come and go with every start.
        os.environ["XDG_DATA_DIRS"] = f"{self.home}/.local/share/:{self.system}"
        for _ in range(2):
            main_module._ensure_desktop_integration()
            self.assertTrue(self.entry().exists())

    def test_a_relative_data_folder_is_ignored(self):
        self.install()
        os.environ["XDG_DATA_DIRS"] = os.path.relpath(self.system)
        main_module._ensure_desktop_integration()
        self.assertTrue(self.entry().exists())

    def test_an_earlier_source_runs_entry_goes_once_a_package_is_installed(self):
        main_module._ensure_desktop_integration()
        current = self.entry().read_text(encoding="utf-8")
        self.install()
        in_a_folder_with_a_space = self.entry_of_1_30(
            "/my games/x/.venv/bin/python3 /my games/x/src/openemux/main.py"
        )
        for content in (current, self.entry_of_1_30(), in_a_folder_with_a_space):
            with self.subTest(content=content):
                self.write_entry(content)
                main_module._ensure_desktop_integration()
                self.assertFalse(self.entry().exists())

    def test_the_entry_1_30_wrote_is_replaced_with_one_that_works(self):
        self.write_entry(self.entry_of_1_30())
        main_module._ensure_desktop_integration()
        self.assertIn("PYTHONPATH=", self.entry().read_text(encoding="utf-8"))

    def test_a_write_that_fails_leaves_the_earlier_entry_whole(self):
        # Cut short, the entry would match nothing and never be replaced or
        # removed again, hiding a package's for good.
        earlier = self.entry_of_1_30()
        self.write_entry(earlier)
        with mock.patch(
            "openemux.core.atomic_write.os.replace", side_effect=OSError("disk full")
        ), self.assertRaises(OSError):
            main_module._ensure_desktop_integration()
        self.assertEqual(self.entry().read_text(encoding="utf-8"), earlier)
        self.assertEqual(os.listdir(self.entry().parent), [self.entry().name])

    def test_the_users_own_entry_is_never_changed_or_removed(self):
        generated = self.entry_of_1_30()
        own = {
            "another name": generated.replace("Name=OpenEmux", "Name=OpenEmux (dev)"),
            "a wrapper": self.entry_of_1_30("mangohud /x/python3 /x/src/openemux/main.py"),
            "a wrapper with its path": self.entry_of_1_30(
                "/usr/bin/mangohud /x/python3 /x/src/openemux/main.py"
            ),
            "env with its path": self.entry_of_1_30(
                "/usr/bin/env FOO=1 /x/python3 /x/src/openemux/main.py"
            ),
            "an option": self.entry_of_1_30("/x/python3 /x/src/openemux/main.py --big-picture"),
            "a variable": self.entry_of_1_30(
                'env "PYTHONPATH=/x/src" "MANGOHUD=1" "/x/python3" "/x/src/openemux/main.py"'
            ),
            "one more key": generated + "Comment=my checkout, src/openemux/main.py\n",
            "an integrated AppImage": self.entry_of_1_30("/home/x/AppImages/openemux.appimage"),
            "empty": "",
        }
        for installed in (False, True):
            if installed:
                self.install()
            for case, content in own.items():
                with self.subTest(case=case, installed=installed):
                    self.write_entry(content)
                    main_module._ensure_desktop_integration()
                    self.assertEqual(self.entry().read_text(encoding="utf-8"), content)

    def test_an_entry_that_is_not_utf_8_is_left_alone(self):
        content = self.entry_of_1_30().encode() + b"Comment=caf\xe9\n"
        self.write_entry("")
        self.entry().write_bytes(content)
        main_module._ensure_desktop_integration()
        self.install()
        main_module._ensure_desktop_integration()
        self.assertEqual(self.entry().read_bytes(), content)

    def test_a_path_no_entry_can_run_gets_none(self):
        # `env` takes a program with "=" in its path for a variable, PYTHONPATH
        # is split on ":", and an entry is lines of UTF-8 text.
        for name in ("a=b", "a:b", "bad\udcff", "two\nlines"):
            with self.subTest(name=name):
                self.write_entry(self.entry_of_1_30())
                root = Path("/x") / name
                with mock.patch.object(
                    main_module, "get_project_root", lambda root=root: root
                ), mock.patch.object(sys, "executable", str(root / "python3")):
                    main_module._ensure_desktop_integration()
                self.assertFalse(self.entry().exists())

    def test_the_entry_starts_the_checkout_whatever_its_folder_is_called(self):
        # Read and run the way a menu does it, in a folder named with every
        # character the desktop entry specification reserves.
        from gi.repository import GLib

        repo = Path(__file__).resolve().parents[1]
        for name in ("plain", "with space", "フォルダ\u3000é", "100% %U", "r\"'\\><~|&;$HOME*?#()`id`"):
            with self.subTest(name=name):
                checkout = self.project / name
                checkout.mkdir()
                (checkout / "src").symlink_to(repo / "src")
                (checkout / "venv").symlink_to(Path(sys.executable).parent.parent)
                python = checkout / "venv" / "bin" / Path(sys.executable).name
                with mock.patch.object(
                    main_module, "get_project_root", lambda checkout=checkout: checkout
                ), mock.patch.object(sys, "executable", str(python)):
                    main_module._ensure_desktop_integration()

                keys = GLib.KeyFile()
                keys.load_from_file(str(self.entry()), GLib.KeyFileFlags.NONE)
                line = keys.get_string("Desktop Entry", "Exec").replace("%%", "%")
                _ok, argv = GLib.shell_parse_argv(line)
                self.assertEqual(
                    argv,
                    [
                        "env",
                        f"PYTHONPATH={checkout}/src",
                        str(python),
                        f"{checkout}/src/openemux/main.py",
                    ],
                )
                env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
                env["HOME"] = str(self.home)
                # The one option that opens no window.
                run = subprocess.run(
                    [*argv, "--undo-folder-op", "none"],
                    capture_output=True, text=True, env=env, cwd=self.home, timeout=60,
                )
                self.assertIn("No folder operation 'none'", run.stdout, run.stderr)

                # And it is still recognised as ours.
                self.install()
                main_module._ensure_desktop_integration()
                self.assertFalse(self.entry().exists())
                shutil.rmtree(self.system / "applications")


class TheEntryPointTests(unittest.TestCase):
    def test_it_names_the_program_before_anything_reads_it(self):
        # The WM_CLASS of the first window is read from it.
        application = mock.Mock()
        application.run.return_value = 0
        glib = mock.Mock()
        with mock.patch.object(main_module, "prepare_process"), mock.patch.object(
            main_module, "_ensure_desktop_integration"
        ), mock.patch.object(
            main_module, "build_application", return_value=application
        ), mock.patch.dict("sys.modules", {"gi.repository": glib}):
            self.assertEqual(main_module.main(), 0)
        glib.GLib.set_prgname.assert_called_once_with(main_module.APP_ID)

    def _run_main(self, application):
        with mock.patch.object(main_module, "prepare_process"), mock.patch.object(
            main_module, "_ensure_desktop_integration"
        ), mock.patch.object(
            main_module, "build_application", return_value=application
        ), mock.patch.dict("sys.modules", {"gi.repository": mock.Mock()}), mock.patch.object(
            main_module, "discard_renderer_probe"
        ) as discard, mock.patch.object(main_module, "append_startup_error"):
            try:
                return main_module.main(), discard
            except RuntimeError:
                return None, discard

    def test_the_probe_goes_when_the_application_returns(self):
        # A second launch handed to the running instance returns at once,
        # having drawn nothing (issue 1474).
        application = mock.Mock()
        application.run.return_value = 0
        result, discard = self._run_main(application)
        self.assertEqual(result, 0)
        discard.assert_called_once_with()

    def test_the_probe_goes_when_the_application_raises(self):
        application = mock.Mock()
        application.run.side_effect = RuntimeError("boom")
        result, discard = self._run_main(application)
        self.assertIsNone(result)
        discard.assert_called_once_with()


@posix_only("the AppImage is a Linux start")
class TheScriptStartTests(unittest.TestCase):
    """The AppImage runs ``main.py`` as a script (issue 1474).

    That makes the file the module ``__main__``, while ``app.py`` imports
    ``clear_renderer_probe`` from ``openemux.main``. Each copy had its own
    ``_renderer_probe``: the one that wrote the marker was never asked to
    clear it, and every later start took the leftover for a crash. Started
    for real here, the way the AppImage does, with only the application
    replaced: it clears the probe through a fresh import, as ``app.py`` does.
    """

    # Everything real but the window: a stand-in ``openemux.app`` whose
    # application clears the probe the way the real one does, through
    # ``from openemux.main import clear_renderer_probe``. HOME is a temp dir.
    DRIVER = (
        "import runpy, sys, types\n"
        "class OpenEmuxApplication:\n"
        "    def run(self, argv):\n"
        "        from openemux.main import clear_renderer_probe\n"
        "        clear_renderer_probe(None)\n"
        "        import os\n"
        "        os._exit(0)  # a crash-free exit that skips every cleanup after run()\n"
        "app = types.ModuleType('openemux.app')\n"
        "app.OpenEmuxApplication = OpenEmuxApplication\n"
        "sys.modules['openemux.app'] = app\n"
        "sys.argv = [sys.argv[1]]\n"
        "runpy.run_path(sys.argv[0], run_name='__main__')\n"
    )

    def test_the_marker_written_at_start_is_the_one_cleared(self):
        home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        src = Path(main_module.__file__).resolve().parents[1]
        env = {
            key: value
            for key, value in os.environ.items()
            if key not in ("GSK_RENDERER", "APPDIR", "PYTHONPATH")
        }
        env.update(HOME=str(home), APPIMAGE=str(home / "OpenEmux.AppImage"), PYTHONPATH=str(src))
        out = subprocess.run(
            [sys.executable, "-c", self.DRIVER, str(src / "openemux" / "main.py")],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        probe = home / ".openemux" / "runtime" / main_module.RENDERER_PROBE_NAME
        self.assertFalse(probe.exists(), "the AppImage start left its renderer probe behind")

    def test_a_start_up_that_dies_is_written_to_the_start_up_log(self):
        # Nothing else is up yet to report it: no window, no toast overlay.
        with mock.patch.object(
            main_module, "prepare_process", side_effect=RuntimeError("boom")
        ), mock.patch.object(main_module, "append_startup_error") as record:
            with self.assertRaises(RuntimeError):
                main_module.main()
        record.assert_called_once()


if __name__ == "__main__":
    unittest.main()
