import contextlib
import faulthandler
import io
import logging
import logging.handlers
import os
import subprocess
import sys
import threading
import unittest
import weakref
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


@contextlib.contextmanager
def windows_rename_rule():
    """Refuse to rename a file that this process has open, as Windows does.

    Only files opened with ``open()`` inside the block count, which is how the
    log handler and the crash log open theirs.
    """
    opened = []
    real_open, real_rename, real_replace = open, os.rename, os.replace

    def tracking_open(file, *args, **kwargs):
        stream = real_open(file, *args, **kwargs)
        if not isinstance(file, int):
            opened.append((os.path.abspath(file), weakref.ref(stream)))
        return stream

    def refuse_open_files(*paths):
        for path in map(os.path.abspath, paths):
            for name, ref in opened:
                stream = ref()
                if name == path and stream is not None and not stream.closed:
                    raise PermissionError(13, "[WinError 32] in use", path)

    def rename(source, target):
        refuse_open_files(source, target)
        real_rename(source, target)

    def replace(source, target):
        refuse_open_files(source, target)
        real_replace(source, target)

    with mock.patch("builtins.open", tracking_open), \
            mock.patch.object(os, "rename", rename), \
            mock.patch.object(os, "replace", replace):
        yield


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
        startup_logging._crash_log_path = None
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
                startup_logging,
                "_StartupLogHandler",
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

            # Every older file there and the newest line in the live one:
            # a log that never rolled over is bounded too (issue 1488).
            written = {p.name for p in Path(tmp_dir).glob("openemux_startup.log*")}
            self.assertEqual(
                written,
                {log_path.name}
                | {f"{log_path.name}.{n}" for n in range(1, LOG_BACKUP_COUNT + 1)},
            )
            for name in written:
                self.assertLessEqual((Path(tmp_dir) / name).stat().st_size, 1024)
            self.assertIn("matter 1999 ", log_path.read_text(encoding="utf-8"))


class RolloverWithTheCrashLogOpenTests(RotatingStartupLogTests):
    """Windows never rolled the log over: the crash handle kept it open (issue 1488).

    Inherits the tests above, so that they run under the Windows rule too.
    """

    def setUp(self):
        super().setUp()
        rule = windows_rename_rule()
        rule.__enter__()
        self.addCleanup(rule.__exit__, None, None, None)
        # Where logging reports a line it lost.
        self.lost = []
        patcher = mock.patch.object(
            logging.Handler, "handleError", lambda _handler, record: self.lost.append(record)
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    @contextlib.contextmanager
    def _small_log(self, max_bytes=1024):
        """The configured log with a low limit, and only it on the root logger."""
        with self._runtime_dir() as tmp_dir:
            log_path = configure_startup_logging(runtime_dir=tmp_dir)
            handler = self._rotating_handler()
            handler.maxBytes = max_bytes
            logging.getLogger().handlers = [handler]
            yield log_path, handler

    @staticmethod
    def _log_until(condition):
        """Log numbered lines until ``condition()``; return the last number."""
        for index in range(1000):
            logging.getLogger("openemux.test").info("line %04d %s", index, "x" * 60)
            if condition():
                return index
        raise AssertionError("the condition never came true")

    @staticmethod
    def _older(log_path, number):
        return log_path.with_name(f"{log_path.name}.{number}")

    def _numbers(self, log_path):
        """The numbered lines in the log and its older files, oldest first."""
        files = [self._older(log_path, n) for n in range(LOG_BACKUP_COUNT, 0, -1)]
        return [
            int(line.split("line ")[1][:4])
            for path in [*files, log_path] if path.exists()
            for line in path.read_text(encoding="utf-8").splitlines()
            if "line " in line
        ]

    def test_no_line_is_lost_or_doubled_over_the_rollovers(self):
        with self._small_log() as (log_path, _handler):
            last = self._log_until(self._older(log_path, LOG_BACKUP_COUNT).exists)
            self.assertEqual(self._numbers(log_path), list(range(last + 1)))
        self.assertEqual(self.lost, [])

    def test_a_start_with_a_full_log_has_its_newest_line(self):
        # Full, and with room left for the first line of the new run only: that
        # one is logged before the crash log is open.
        for room in (0, 1024):
            with self.subTest(room=room), self._runtime_dir() as tmp_dir:
                log_path = get_startup_log_path(runtime_dir=tmp_dir)
                log_path.write_text(
                    "an earlier run\n" + "x" * (LOG_MAX_BYTES - room - 16) + "\n",
                    encoding="utf-8",
                )
                configure_startup_logging(runtime_dir=tmp_dir)
                logging.getLogger("openemux.test").info("the newest line %s", "x" * 1024)
                self.assertIn("the newest line", log_path.read_text(encoding="utf-8"))
                with self._older(log_path, 1).open(encoding="utf-8") as older:
                    self.assertEqual(older.readline(), "an earlier run\n")

    def test_the_crash_log_is_the_new_file_after_a_rollover(self):
        with self._small_log() as (log_path, _handler):
            self._log_until(self._older(log_path, 1).exists)
            crash_log = startup_logging._crash_log_handle
            os.write(crash_log.fileno(), b"a trace")
            self.assertIn("a trace", log_path.read_text(encoding="utf-8"))
            self.assertTrue(faulthandler.is_enabled())

    def test_a_crash_between_the_two_files_goes_to_the_terminal(self):
        with self._small_log() as (log_path, _handler):
            with mock.patch.object(faulthandler, "enable", wraps=faulthandler.enable) as enable:
                self._log_until(self._older(log_path, 1).exists)
            targets = [call.kwargs["file"] for call in enable.call_args_list]
            self.assertEqual(targets, [sys.__stderr__, startup_logging._crash_log_handle])

    def test_under_pythonw_with_no_stderr_it_rolls_over_too(self):
        for stderr in (None, mock.Mock(fileno=mock.Mock(side_effect=ValueError("closed")))):
            with self.subTest(stderr=stderr), self._small_log() as (log_path, _handler), \
                    mock.patch.object(sys, "__stderr__", stderr):
                last = self._log_until(self._older(log_path, 1).exists)
                self.assertEqual(self._numbers(log_path), list(range(last + 1)))
                self.assertIsNotNone(startup_logging._crash_log_handle)
                self.assertTrue(faulthandler.is_enabled())
        self.assertEqual(self.lost, [])

    def test_a_log_something_else_holds_keeps_growing_until_it_lets_go(self):
        # A virus scanner, or a second copy of the app.
        with self._small_log() as (log_path, _handler):
            self._log_until(self._older(log_path, 2).exists)
            older = [self._older(log_path, n).read_bytes() for n in (1, 2)]
            with open(log_path, encoding="utf-8"):
                self._log_until(lambda: log_path.stat().st_size > 8 * 1024)
                # Many refused attempts later, no older file is gone.
                self.assertEqual(
                    [self._older(log_path, n).read_bytes() for n in (2, 3)], older
                )
                self.assertIsNotNone(startup_logging._crash_log_handle)
            held = log_path.read_bytes()
            logging.getLogger("openemux.test").info("the newest line")
            self.assertEqual(self._older(log_path, 1).read_bytes(), held)
            self.assertIn("the newest line", log_path.read_text(encoding="utf-8"))
        self.assertEqual(self.lost, [])

    def test_an_older_file_something_else_holds_costs_no_line(self):
        with self._small_log() as (log_path, _handler):
            self._log_until(self._older(log_path, 1).exists)
            with open(self._older(log_path, 1), encoding="utf-8"):
                last = self._log_until(lambda: log_path.stat().st_size > 8 * 1024)
                self.assertFalse(self._older(log_path, 2).exists())
                self.assertIn(f"line {last:04d}", log_path.read_text(encoding="utf-8"))
        self.assertEqual(self.lost, [])

    def test_a_crash_log_that_cannot_be_opened_again_costs_no_line(self):
        with self._small_log() as (log_path, _handler):
            with mock.patch.object(startup_logging, "open", create=True,
                                   side_effect=PermissionError("scanned")):
                last = self._log_until(self._older(log_path, 1).exists)
            self.assertEqual(self._numbers(log_path), list(range(last + 1)))
            self.assertIsNone(startup_logging._crash_log_handle)
            self.assertTrue(faulthandler.is_enabled())
            # The next line has crash traces back in the log.
            logging.getLogger("openemux.test").info("the next line")
            os.write(startup_logging._crash_log_handle.fileno(), b"a trace")
            self.assertIn("a trace", log_path.read_text(encoding="utf-8"))
        self.assertEqual(self.lost, [])

    def test_a_crash_log_faulthandler_refuses_is_closed_and_costs_no_line(self):
        real_open, real_enable = open, faulthandler.enable
        opened = []

        def tracking_open(*args, **kwargs):
            opened.append(real_open(*args, **kwargs))
            return opened[-1]

        def refuse_the_log(file=None, **kwargs):
            if file in opened:
                raise AttributeError("no fileno")
            real_enable(file=file, **kwargs)

        with self._small_log() as (log_path, _handler):
            with mock.patch.object(startup_logging, "open", create=True,
                                   side_effect=tracking_open), \
                    mock.patch.object(faulthandler, "enable", side_effect=refuse_the_log):
                last = self._log_until(self._older(log_path, 1).exists)
            self.assertTrue(opened)
            self.assertTrue(all(handle.closed for handle in opened))
            self.assertIsNone(startup_logging._crash_log_handle)
            self.assertEqual(self._numbers(log_path), list(range(last + 1)))
        self.assertEqual(self.lost, [])

    def test_a_terminal_without_a_descriptor_turns_crash_traces_off(self):
        with mock.patch.object(sys, "__stderr__", object()):
            startup_logging._send_traces_to_terminal()
        self.addCleanup(faulthandler.enable, all_threads=True)
        self.assertFalse(faulthandler.is_enabled())

    def test_a_crash_log_step_that_fails_is_reported_not_raised(self):
        with self._small_log() as (log_path, _handler):
            with mock.patch.object(startup_logging, "_send_traces_to_log",
                                   side_effect=RuntimeError("boom")):
                self._log_until(self._older(log_path, 1).exists)
            self.assertEqual(len(self.lost), 1)
            # The next line opens the crash log as usual.
            logging.getLogger("openemux.test").info("the next line")
            self.assertIsNotNone(startup_logging._crash_log_handle)

    def test_closing_the_log_waits_for_a_line_that_is_opening_the_crash_log(self):
        # The portable import renames the folder right after closing the log.
        with self._small_log() as (log_path, handler):
            # A line on its way when the log is closed: the handler is no
            # longer on the root logger.
            logging.getLogger().handlers = []
            closing = threading.Thread(target=startup_logging.close_startup_log)
            real_open = open

            def slow_open(*args, **kwargs):
                closing.start()
                closing.join(0.2)
                return real_open(*args, **kwargs)

            with mock.patch.object(startup_logging, "open", slow_open, create=True):
                for _ in range(10):
                    handler.handle(logging.makeLogRecord({"msg": "x" * 200}))
                    if closing.ident is not None:
                        break
            closing.join()
            self.assertIsNone(startup_logging._crash_log_handle)
            handler.close()
            os.rename(log_path, log_path.with_name("moved.log"))

    def test_a_full_disk_costs_only_what_did_not_fit(self):
        with self._small_log() as (log_path, handler):
            logger = logging.getLogger("openemux.test")
            logger.info("line 0000")
            real = handler.stream
            self.addCleanup(real.close)
            handler.stream = mock.Mock(
                tell=lambda: 1024, close=mock.Mock(side_effect=OSError(28, "no space left"))
            )
            logger.info("line 0001")
            real.close()
            logger.info("line 0002")
            self.assertEqual(self._numbers(log_path), [0, 1, 2])
        self.assertEqual(self.lost, [])

    def test_threads_logging_through_the_rollovers_lose_nothing(self):
        with self._small_log() as (log_path, handler):
            handler.backupCount = 1000

            def work(worker):
                for index in range(200):
                    logging.getLogger("openemux.test").info("w%d-%03d %s", worker, index, "x" * 60)

            threads = [threading.Thread(target=work, args=(n,)) for n in range(6)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            files = list(log_path.parent.glob(f"{log_path.name}*"))
            self.assertGreater(len(files), 50)
            text = "".join(p.read_text(encoding="utf-8") for p in files)
            for worker in range(6):
                for index in range(200):
                    self.assertEqual(text.count(f" w{worker}-{index:03d} "), 1)
        self.assertEqual(self.lost, [])

    def test_the_folder_is_free_once_the_log_is_closed(self):
        # The portable import renames it (issue 768): no rollover, not even
        # one from a thread that is late, may open the crash log again.
        with self._small_log() as (log_path, handler):
            self._log_until(self._older(log_path, 1).exists)
            startup_logging.close_startup_log()
            self.assertIsNone(startup_logging._crash_log_handle)
            handler.handle(logging.makeLogRecord({"msg": "a late line %s" % ("x" * 1024)}))
            self.assertTrue(self._older(log_path, 2).exists())
            self.assertIsNone(startup_logging._crash_log_handle)
            handler.close()
            os.rename(log_path, log_path.with_name("moved.log"))


class ACrashAfterARolloverTests(unittest.TestCase):
    def test_the_trace_is_in_the_live_log(self):
        # A real one, so in a process of its own.
        script = """
import logging, logging.handlers, signal, sys
from openemux.core import startup_logging
log_path = startup_logging.configure_startup_logging(sys.argv[1])
root = logging.getLogger()
root.handlers = [h for h in root.handlers
                 if isinstance(h, logging.handlers.RotatingFileHandler)]
root.handlers[0].maxBytes = 1024
older = log_path.with_name(log_path.name + ".1")
while not older.exists():
    logging.info("x" * 60)
signal.raise_signal(signal.SIGABRT)
"""
        with TemporaryDirectory() as tmp_dir:
            done = subprocess.run(
                [sys.executable, "-c", script, tmp_dir],
                env={**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, sys.path))},
                capture_output=True, text=True, timeout=60,
            )
            self.assertNotEqual(done.returncode, 0)
            log_path = get_startup_log_path(runtime_dir=tmp_dir)
            trace = "most recent call first"
            self.assertIn(trace, log_path.read_text(encoding="utf-8"), done.stderr)
            older = log_path.with_name(log_path.name + ".1").read_text(encoding="utf-8")
            self.assertNotIn(trace, older)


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
        self.addCleanup(setattr, startup_logging, "_crash_log_path", None)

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
