import contextlib
import faulthandler
import io
import logging
import logging.handlers
import sys
import threading
import unittest
from unittest import mock
from pathlib import Path
from tempfile import TemporaryDirectory

from openemux.core import startup_logging
from openemux.core.startup_logging import (
    LOG_BACKUP_COUNT,
    LOG_MAX_BYTES,
    append_startup_error,
    configure_startup_logging,
    get_startup_log_path,
)


class StartupLoggingTests(unittest.TestCase):
    def test_append_startup_error_creates_log_file(self):
        with TemporaryDirectory() as tmp_dir:
            log_path = append_startup_error(
                "startup failed",
                exc_text="traceback line",
                runtime_dir=tmp_dir,
            )
            self.assertTrue(log_path.exists())
            text = log_path.read_text(encoding="utf-8")
            self.assertIn("startup failed", text)
            self.assertIn("traceback line", text)

    def test_get_startup_log_path_uses_runtime_dir(self):
        with TemporaryDirectory() as tmp_dir:
            path = get_startup_log_path(runtime_dir=tmp_dir)
            self.assertEqual(path, Path(tmp_dir) / "openemux_startup.log")


class WhereTheLogGoesWhenTheHomeIsUnusableTests(unittest.TestCase):
    """Refusing to start because a *log* cannot be written would be worse."""

    def test_without_a_runtime_dir_it_lands_beside_the_other_state(self):
        with mock.patch.object(
            startup_logging, "store_path", return_value=Path("/tmp/openemux-store")
        ) as store:
            path = get_startup_log_path()
        store.assert_called_once_with("runtime")
        self.assertEqual(path.name, "openemux_startup.log")

    def test_a_directory_that_cannot_be_created_falls_back_to_the_temp_dir(self):
        with TemporaryDirectory() as tmp_dir:
            real_mkdir = Path.mkdir
            refused = Path(tmp_dir) / "runtime"

            def _mkdir(self, *args, **kwargs):
                if self == refused:
                    raise OSError("read-only")
                return real_mkdir(self, *args, **kwargs)

            with mock.patch.object(Path, "mkdir", _mkdir):
                path = get_startup_log_path(runtime_dir=refused)

        self.assertEqual(path.parent.name, "openemux")
        self.assertEqual(path.name, "openemux_startup.log")

    def test_an_error_that_cannot_be_written_anywhere_goes_to_stderr(self):
        stderr = io.StringIO()
        with mock.patch.object(
            startup_logging, "get_startup_log_path", side_effect=OSError("read-only")
        ), contextlib.redirect_stderr(stderr):
            self.assertIsNone(
                append_startup_error("startup failed", exc_text="traceback line")
            )
        self.assertIn("startup failed", stderr.getvalue())
        self.assertIn("traceback line", stderr.getvalue())


class RotatingStartupLogTests(unittest.TestCase):
    """The startup log has a ceiling (issue #221).

    It used to be an append-mode ``FileHandler``, so the file only ever grew --
    260,000 lines on the development machine.
    """

    def setUp(self):
        self._saved = list(logging.getLogger().handlers)
        self._saved_level = logging.getLogger().level
        self._saved_excepthook = sys.excepthook
        self._saved_thread_excepthook = threading.excepthook

    def tearDown(self):
        self._release()

    def _release(self):
        root = logging.getLogger()
        for handler in list(root.handlers):
            handler.close()
        root.handlers = list(self._saved)
        root.setLevel(self._saved_level)
        # configure_startup_logging installs the crash handlers; leaving them
        # behind would make every later test report through this module.
        sys.excepthook = self._saved_excepthook
        threading.excepthook = self._saved_thread_excepthook
        # It also holds the log file open for faulthandler; hand it back so
        # the temp directory can go away cleanly.
        faulthandler.enable(file=sys.__stderr__, all_threads=True)
        startup_logging._release_crash_log()

    @contextlib.contextmanager
    def _runtime_dir(self):
        # Released before the directory goes, not after in tearDown: Windows
        # refuses to delete a file a handler still has open.
        with TemporaryDirectory() as tmp_dir:
            try:
                yield tmp_dir
            finally:
                self._release()

    @staticmethod
    def _rotating_handler():
        return next(
            handler
            for handler in logging.getLogger().handlers
            if isinstance(handler, logging.handlers.RotatingFileHandler)
        )

    def test_a_log_file_that_cannot_be_opened_still_leaves_a_console(self):
        # A read-only runtime directory: the app starts, and everything it
        # logs still reaches the terminal.
        with self._runtime_dir() as tmp_dir:
            with mock.patch.object(
                logging.handlers,
                "RotatingFileHandler",
                side_effect=OSError("read-only"),
            ):
                configure_startup_logging(runtime_dir=tmp_dir)
            self.assertFalse(
                any(
                    isinstance(handler, logging.handlers.RotatingFileHandler)
                    for handler in logging.getLogger().handlers
                )
            )

    def test_the_log_panel_buffer_is_on_the_root_logger(self):
        # What the log panel and bug reports read (issue #461).
        from openemux.core import log_buffer

        with self._runtime_dir() as tmp_dir:
            configure_startup_logging(runtime_dir=tmp_dir)
            self.assertIn(log_buffer.BUFFER, logging.getLogger().handlers)

    def test_every_handler_writes_the_home_as_a_tilde(self):
        # The file is what a bug report used to ask for; the user's name
        # must not be in it either (issue #461).
        from openemux.core import log_buffer

        with self._runtime_dir() as tmp_dir:
            configure_startup_logging(runtime_dir=tmp_dir)
            for handler in logging.getLogger().handlers:
                self.assertIsInstance(handler.formatter, log_buffer.RedactingFormatter)

    def test_the_file_handler_rotates(self):
        with self._runtime_dir() as tmp_dir:
            configure_startup_logging(runtime_dir=tmp_dir)
            handler = self._rotating_handler()
            self.assertEqual(handler.maxBytes, LOG_MAX_BYTES)
            self.assertEqual(handler.backupCount, LOG_BACKUP_COUNT)

    def test_total_size_stays_bounded(self):
        with self._runtime_dir() as tmp_dir:
            log_path = configure_startup_logging(runtime_dir=tmp_dir)
            handler = self._rotating_handler()
            handler.maxBytes = 1024
            # Keep 2000 lines of test output off the terminal.
            logging.getLogger().handlers = [handler]
            logger = logging.getLogger("openemux.test")
            for index in range(2000):
                logger.info("a line that is long enough to matter %d %s", index, "x" * 60)

            written = sorted(Path(tmp_dir).glob("openemux_startup.log*"))
            self.assertLessEqual(len(written), LOG_BACKUP_COUNT + 1)
            self.assertLess(sum(p.stat().st_size for p in written), 64 * 1024)
            self.assertTrue(log_path.exists())


class TheCrashHandlersTests(unittest.TestCase):
    """The difference between "segmentation fault" and knowing where."""

    def setUp(self):
        self._saved_excepthook = sys.excepthook
        self._saved_thread_excepthook = threading.excepthook
        self.addCleanup(setattr, sys, "excepthook", self._saved_excepthook)
        self.addCleanup(
            setattr, threading, "excepthook", self._saved_thread_excepthook
        )
        self.addCleanup(faulthandler.enable, sys.__stderr__, True)
        self.addCleanup(startup_logging._release_crash_log)

    def test_closing_the_log_lets_go_of_every_handle_on_it(self):
        with TemporaryDirectory() as tmp_dir:
            log_path = Path(tmp_dir) / "openemux_startup.log"
            root = logging.getLogger()
            handler = logging.FileHandler(log_path)
            console = logging.StreamHandler(io.StringIO())
            root.addHandler(handler)
            root.addHandler(console)
            self.addCleanup(root.removeHandler, console)
            startup_logging.install_crash_handlers(log_path)
            crash_log = startup_logging._crash_log_handle
            startup_logging.close_startup_log()
            self.assertNotIn(handler, root.handlers)
            self.assertIn(console, root.handlers)
            self.assertIsNone(handler.stream)
            self.assertTrue(crash_log.closed)
            self.assertIsNone(startup_logging._crash_log_handle)
            self.assertTrue(faulthandler.is_enabled())

    def test_closing_the_log_under_pythonw_with_no_stderr_does_not_raise(self):
        with TemporaryDirectory() as tmp_dir:
            log_path = Path(tmp_dir) / "openemux_startup.log"
            startup_logging.install_crash_handlers(log_path)
            crash_log = startup_logging._crash_log_handle
            with mock.patch.object(sys, "__stderr__", None):
                startup_logging.close_startup_log()
            self.assertFalse(faulthandler.is_enabled())
            self.assertTrue(crash_log.closed)
            self.assertIsNone(startup_logging._crash_log_handle)

    def test_with_no_log_file_the_traces_still_go_to_the_terminal(self):
        startup_logging.install_crash_handlers()
        self.assertTrue(faulthandler.is_enabled())
        self.assertIsNone(startup_logging._crash_log_handle)

    def test_a_log_file_that_cannot_be_opened_is_not_fatal(self):
        with mock.patch("builtins.open", side_effect=OSError("read-only")):
            startup_logging.install_crash_handlers(Path("/nowhere/at/all.log"))
        self.assertTrue(faulthandler.is_enabled())
        self.assertIsNone(startup_logging._crash_log_handle)

    def test_an_uncaught_exception_is_written_to_the_log(self):
        startup_logging.install_crash_handlers()
        try:
            raise RuntimeError("boom")
        except RuntimeError:
            info = sys.exc_info()
        with self.assertLogs("openemux", level="CRITICAL") as caught:
            sys.excepthook(*info)
        self.assertIn("boom", "\n".join(caught.output))

    def test_ctrl_c_is_left_to_python_rather_than_logged_as_a_crash(self):
        startup_logging.install_crash_handlers()
        called = []
        with mock.patch.object(sys, "__excepthook__", lambda *a: called.append(a)):
            sys.excepthook(KeyboardInterrupt, KeyboardInterrupt(), None)
        self.assertEqual(len(called), 1)

    def test_a_thread_that_dies_reports_through_the_same_hook(self):
        startup_logging.install_crash_handlers()
        try:
            raise RuntimeError("boom in a worker")
        except RuntimeError:
            info = sys.exc_info()
        args = threading.ExceptHookArgs(
            [info[0], info[1], info[2], None]
        )
        with self.assertLogs("openemux", level="CRITICAL") as caught:
            threading.excepthook(args)
        self.assertIn("boom in a worker", "\n".join(caught.output))


class GlibMessagesReachTheLogTests(unittest.TestCase):
    """GDK says why before a native exit(1); the log must have it (issue 1425)."""

    def setUp(self):
        from gi.repository import GLib as real_glib

        self.fake = mock.Mock()
        self.fake.LogLevelFlags = real_glib.LogLevelFlags
        self.fake.LogWriterOutput = real_glib.LogWriterOutput
        self.fake.log_writer_format_fields.return_value = (
            "Gdk-Message: 09:23:40.246: Error 71 (Protocol error) dispatching to Wayland display.\n"
        )
        self.fake.log_writer_default.return_value = "handled"
        import gi.repository

        patcher = mock.patch.object(gi.repository, "GLib", self.fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        installed = mock.patch.object(startup_logging, "_glib_writer_installed", False)
        installed.start()
        self.addCleanup(installed.stop)
        self.flags = real_glib.LogLevelFlags

    def _writer(self):
        self.assertTrue(startup_logging.route_glib_messages())
        return self.fake.log_set_writer_func.call_args.args[0]

    def test_a_message_goes_through_our_log_once(self):
        from gi.repository import GLib as real_glib

        writer = self._writer()
        with self.assertLogs("openemux.glib", level="INFO") as logs:
            result = writer(self.flags.LEVEL_MESSAGE, ["fields"], 1, "data")
        self.assertIn("Error 71", logs.output[0])
        self.assertTrue(logs.output[0].startswith("INFO:"))
        # Our handlers print it on the terminal too: GLib does not again.
        self.assertEqual(result, real_glib.LogWriterOutput.HANDLED)
        self.fake.log_writer_default.assert_not_called()

    def test_warnings_and_criticals_keep_their_weight(self):
        writer = self._writer()
        for level, name in (
            (self.flags.LEVEL_WARNING, "WARNING"),
            # A GTK critical is an assertion, not the app's error (log badge).
            (self.flags.LEVEL_CRITICAL, "WARNING"),
            (self.flags.LEVEL_ERROR | self.flags.FLAG_FATAL, "ERROR"),
        ):
            with self.subTest(level=level), self.assertLogs("openemux.glib", level="INFO") as logs:
                writer(level, [], None)
            self.assertTrue(logs.output[0].startswith(name + ":"))

    def test_info_and_debug_stay_glibs_own(self):
        writer = self._writer()
        with self.assertNoLogs("openemux.glib", level="DEBUG"):
            writer(self.flags.LEVEL_INFO, [], None)
            writer(self.flags.LEVEL_DEBUG, [])
        self.assertEqual(self.fake.log_writer_default.call_count, 2)
        self.assertIsNone(self.fake.log_writer_default.call_args.args[2])

    def test_a_failure_to_copy_still_prints_the_message(self):
        writer = self._writer()
        self.fake.log_writer_format_fields.side_effect = RuntimeError("no fields")
        self.assertEqual(writer(self.flags.LEVEL_WARNING, [], None), "handled")
        self.fake.log_writer_default.assert_called_once()

    def test_installed_once(self):
        self._writer()
        self.assertTrue(startup_logging.route_glib_messages())
        self.fake.log_set_writer_func.assert_called_once()

    def test_a_refused_writer_leaves_the_terminal_as_it_was(self):
        self.fake.log_set_writer_func.side_effect = RuntimeError("already set")
        with self.assertLogs("openemux.core.startup_logging", level="INFO"):
            self.assertFalse(startup_logging.route_glib_messages())
        self.assertFalse(startup_logging._glib_writer_installed)


if __name__ == "__main__":
    unittest.main()
