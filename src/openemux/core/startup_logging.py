import faulthandler
import logging
import logging.handlers
import os
import sys
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path

from openemux.core import log_buffer
from openemux.core.paths import store_path


#: How log output handles a character its encoder cannot represent.
#:
#: The app logs ROM paths, and a filename is bytes: one carrying a non-UTF-8
#: byte reaches logging as a lone surrogate ('Contra \udcff.nes'). A strict
#: handler raises inside emit(), and Python answers with a "--- Logging
#: error ---" traceback on stderr and drops the line -- once per log call, for
#: every such ROM (issue #214). Escaped is readable and cannot fail.
LOG_ERRORS = "backslashreplace"

#: How large the startup log is allowed to get before it rolls over, and how
#: many rolled files are kept -- so at most 8 MB total, forever.
#:
#: It used to be a plain append-mode ``FileHandler``, which is to say no
#: ceiling at all: the file on the development machine passed 260,000 lines
#: (issue #221). A ceiling is only half of it -- the lines that filled it were
#: one per ROM per rescan, one per artwork candidate and one per mouse click,
#: and those now log at DEBUG, where an INFO root logger never sees them.
LOG_MAX_BYTES = 2 * 1024 * 1024
LOG_BACKUP_COUNT = 3

#: The file faulthandler was pointed at. faulthandler writes to its descriptor
#: from a signal handler, so it has to be kept open -- and holding the reference
#: here is also what lets a rollover, :func:`close_startup_log` and a test hand
#: the descriptor back.
_crash_log_handle = None

#: Where crash traces belong, also while no handle is open; ``None`` when they
#: go to the terminal.
_crash_log_path = None

#: Held while the crash log changes hands: the log handler does that on
#: whichever thread logs, and must not undo a :func:`close_startup_log`.
_crash_log_lock = threading.RLock()


def _reconfigure_stream(stream):
    """Make a stream tolerate un-encodable characters, if it can be told to."""
    try:
        stream.reconfigure(errors=LOG_ERRORS)
    except (AttributeError, ValueError, OSError):  # pragma: no cover - stream dependent
        pass


def get_startup_log_path(runtime_dir=None):
    if runtime_dir:
        base_dir = Path(runtime_dir).expanduser()
    else:
        base_dir = store_path("runtime")
    try:
        base_dir.mkdir(parents=True, exist_ok=True)
        return base_dir / "openemux_startup.log"
    except OSError:
        fallback_dir = Path(tempfile.gettempdir()) / "openemux"
        fallback_dir.mkdir(parents=True, exist_ok=True)
        return fallback_dir / "openemux_startup.log"


def append_startup_error(message, exc_text=None, runtime_dir=None):
    try:
        log_path = get_startup_log_path(runtime_dir=runtime_dir)
        timestamp = datetime.now(timezone.utc).isoformat()
        lines = [f"{timestamp} ERROR {message}"]
        if exc_text:
            lines.append(exc_text.rstrip())
        with open(log_path, "a", encoding="utf-8", errors=LOG_ERRORS) as handle:
            handle.write("\n".join(lines) + "\n")
        return log_path
    except OSError:
        print(f"openemux startup error: {message}", file=sys.stderr)
        if exc_text:
            print(exc_text.rstrip(), file=sys.stderr)
        return None


def _release_crash_log():
    """Close the previous crash-log handle, once faulthandler has let go."""
    global _crash_log_handle

    handle, _crash_log_handle = _crash_log_handle, None
    if handle is None:
        return
    try:
        handle.close()
    except OSError:  # pragma: no cover - closing a file that is already gone
        pass


def _send_traces_to_terminal():
    """Point faulthandler at the terminal and let go of the crash log."""
    # pythonw.exe -- how the Windows bundle runs -- has no stderr at all, and a
    # closed one is refused: crash traces then go nowhere until the log is open
    # again.
    try:
        if sys.__stderr__ is None:
            faulthandler.disable()
        else:
            faulthandler.enable(file=sys.__stderr__, all_threads=True)
    # A stand-in stderr with no descriptor (an embedding launcher) raises
    # AttributeError rather than OSError: none of these may reach the caller,
    # which can be any thread that logs a line.
    except Exception:
        faulthandler.disable()
    _release_crash_log()


def _send_traces_to_log(log_path):
    """Point faulthandler at the log, or at the terminal if it cannot be opened."""
    global _crash_log_handle

    try:
        handle = open(log_path, "a", encoding="utf-8", errors=LOG_ERRORS)
    except OSError:
        _send_traces_to_terminal()
        return
    try:
        faulthandler.enable(file=handle, all_threads=True)
    except Exception:
        handle.close()
        _send_traces_to_terminal()
        return
    _release_crash_log()
    _crash_log_handle = handle


class _StartupLogHandler(logging.handlers.RotatingFileHandler):
    """The start-up log on disk, which rolls over on Windows too (issue 1488).

    Windows refuses to rename a file that is open, and faulthandler keeps this
    one open. Nothing in here may log: it runs inside a handler.
    """

    def emit(self, record):
        """Write the line, then open the crash log if a rollover closed it.

        One that cannot be opened is tried again with the next line.
        """
        super().emit(record)
        # Outside the base class's guard: whatever goes wrong here is reported
        # the way logging reports a lost line, never raised into the caller.
        try:
            with _crash_log_lock:
                if _crash_log_path is not None and _crash_log_handle is None:
                    _send_traces_to_log(_crash_log_path)
        except Exception:
            self.handleError(record)

    def doRollover(self):
        """Roll over, or leave the log as it is when a file is in use.

        Something else can hold a file as well: a virus scanner, or a second
        copy of the app. The line that asked for the rollover is then written
        to the full log, and the next line tries again.
        """
        with _crash_log_lock:
            if _crash_log_handle is not None:
                _send_traces_to_terminal()
        # Without a stream, the base class opens the file for the next line.
        stream, self.stream = self.stream, None
        try:
            stream.close()
            self._shift_files()
        except OSError:
            pass

    def _shift_files(self):
        """Rename the log to ``.1``, and the older files one number up.

        Only as far as the first free number, which a refused rename leaves
        behind. Moving all of them on each attempt, as the base class does,
        would push the older files out one by one.
        """
        names = [self.baseFilename]
        for number in range(1, self.backupCount + 1):
            names.append(f"{self.baseFilename}.{number}")
            if not os.path.exists(names[-1]):
                break
        for index in range(len(names) - 1, 0, -1):
            os.replace(names[index - 1], names[index])


def close_startup_log():
    """Let go of every handle on the start-up log until it is configured again.

    The file handlers and faulthandler's descriptor both keep the log open, and
    Windows refuses to rename a folder with a file open in it -- which is what
    the first-start portable import does to the config dir (issue #768).
    Crash traces go to the terminal meanwhile.
    """
    global _crash_log_path

    root = logging.getLogger()
    for handler in list(root.handlers):
        if isinstance(handler, logging.FileHandler):
            root.removeHandler(handler)
            handler.close()
    with _crash_log_lock:
        _crash_log_path = None
        _send_traces_to_terminal()


def install_crash_handlers(log_path=None):
    """Leave a trace behind when the process dies instead of just vanishing.

    Two different failures are covered. A Python exception nobody caught goes
    through ``sys.excepthook`` (and the threading one) into the log. A crash in
    the GTK/GDK C stack cannot be caught at all -- the process is gone -- but
    ``faulthandler`` writes the native and Python stacks to the log file on the
    way down, which is the difference between a bare "segmentation fault" in
    the terminal and knowing where it happened.
    """
    global _crash_log_path

    with _crash_log_lock:
        _crash_log_path = log_path
        if log_path is None:
            _send_traces_to_terminal()
        else:
            _send_traces_to_log(log_path)

    def _log_exception(exc_type, exc_value, exc_tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        logging.getLogger("openemux").critical(
            "unhandled exception", exc_info=(exc_type, exc_value, exc_tb)
        )

    sys.excepthook = _log_exception
    threading.excepthook = lambda args: _log_exception(
        args.exc_type, args.exc_value, args.exc_traceback
    )


#: Whether :func:`route_glib_messages` installed its writer: GLib aborts the
#: process on a second ``g_log_set_writer_func``.
_glib_writer_installed = False


def _glib_writer(GLib, level, fields, user_data):
    """Send a GLib/GDK message through our log, or leave it to GLib.

    MESSAGE and above go to our handlers -- the start-up log and the terminal,
    so the terminal still shows them, once -- and are then handled. INFO and
    DEBUG stay GLib's own (``G_MESSAGES_DEBUG``), and so does anything our
    copy failed on: a log writer that raised would lose the message it exists
    to keep. Fatal levels abort in GLib after the writer returns, as before.
    """
    try:
        flags = GLib.LogLevelFlags
        level_value = int(level)
        if level_value & int(flags.LEVEL_ERROR):
            python_level = logging.ERROR
        elif level_value & int(flags.LEVEL_WARNING | flags.LEVEL_CRITICAL):
            # GTK's criticals are routine assertions, not the app's errors:
            # at ERROR they would light the log panel's error badge.
            python_level = logging.WARNING
        elif level_value & int(flags.LEVEL_MESSAGE):
            python_level = logging.INFO
        else:
            python_level = None
        if python_level is not None:
            text = GLib.log_writer_format_fields(level, fields, False).strip()
            logging.getLogger("openemux.glib").log(python_level, "%s", text)
            return GLib.LogWriterOutput.HANDLED
    except Exception:  # noqa: BLE001 - never lose the message over our copy of it
        pass
    return GLib.log_writer_default(level, fields, user_data)


def route_glib_messages():
    """Send GLib's and GDK's own messages to the start-up log too (issue 1425).

    They used to reach the terminal only. GDK's Wayland backend writes
    "Error 71 (Protocol error) dispatching to Wayland display" and then calls
    ``exit(1)``: no Python traceback, no faulthandler trace, and a log that
    ended on whatever was said before it. With the line in the log, a silent
    exit names its cause. Once per process; returns whether it is installed.
    GLib only, never GTK: this runs before the display is chosen.
    """
    global _glib_writer_installed
    if _glib_writer_installed:
        return True
    try:
        from gi.repository import GLib
    except (ImportError, ValueError) as exc:  # pragma: no cover - PyGObject is a hard dependency
        logging.getLogger(__name__).info("GLib messages stay on the terminal: %s", exc)
        return False

    def _writer(level, fields, *rest):
        # PyGObject passes n_fields before user_data on some versions.
        return _glib_writer(GLib, level, fields, rest[-1] if rest else None)

    try:
        GLib.log_set_writer_func(_writer, None)
    except Exception as exc:  # noqa: BLE001 - logging is not worth failing the start over
        logging.getLogger(__name__).info("GLib messages stay on the terminal: %s", exc)
        return False
    _glib_writer_installed = True
    return True


def configure_startup_logging(runtime_dir=None):
    log_path = get_startup_log_path(runtime_dir=runtime_dir)
    # stderr is what the console handler writes to; a surrogate in a ROM path
    # would otherwise raise inside its emit() on every line that names one.
    _reconfigure_stream(sys.stderr)
    handlers = [logging.StreamHandler()]
    try:
        handlers.append(
            _StartupLogHandler(
                log_path,
                maxBytes=LOG_MAX_BYTES,
                backupCount=LOG_BACKUP_COUNT,
                encoding="utf-8",
                errors=LOG_ERRORS,
            )
        )
    except OSError:
        pass
    # Set here rather than left to basicConfig: the home directory comes out
    # as "~" in the file and on the console too, not only in the panel, since
    # the file is what a bug report used to ask for (issue #461).
    for handler in handlers:
        handler.setFormatter(log_buffer.RedactingFormatter(log_buffer.LOG_FORMAT))
    # The in-memory view the log panel and bug reports read (log_buffer).
    handlers.append(log_buffer.BUFFER)
    logging.basicConfig(
        level=logging.INFO,
        format=log_buffer.LOG_FORMAT,
        handlers=handlers,
        force=True,
    )
    logging.getLogger(__name__).info(
        "startup context: appimage=%s appdir=%s project_root_env=%s display=%s wayland=%s session=%s gsk_renderer=%s gdk_backend=%s python=%s",
        os.environ.get("APPIMAGE"),
        os.environ.get("APPDIR"),
        os.environ.get("OPENEMUX_PROJECT_ROOT"),
        os.environ.get("DISPLAY"),
        os.environ.get("WAYLAND_DISPLAY"),
        os.environ.get("XDG_SESSION_TYPE"),
        os.environ.get("GSK_RENDERER"),
        os.environ.get("GDK_BACKEND"),
        sys.version.split()[0],
    )
    install_crash_handlers(log_path)
    return log_path
