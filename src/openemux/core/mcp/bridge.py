"""The user-only channel between ``openemux-mcp`` and the running app (issue 1031).

Stdlib only: :mod:`multiprocessing.connection` gives the same API over a Unix
socket on Linux and a named pipe on Windows, and its HMAC challenge keyed by a
per-install token is the proof that the caller is this user's own
``openemux-mcp`` and not another account on the machine. Messages are JSON,
sent with ``send_bytes`` -- never ``send``, which would unpickle what arrives.

Where the channel lives:

* Linux: ``$XDG_RUNTIME_DIR/openemux/`` (a 0700 folder; the socket is 0600).
  In the Flatpak, ``$XDG_RUNTIME_DIR/app/<app id>/``, the one runtime folder
  every instance of the same Flatpak app shares -- which is what lets a
  ``flatpak run --command=openemux-mcp`` reach the running app without a new
  sandbox permission. Without ``XDG_RUNTIME_DIR``, the app's own runtime
  folder.
* Windows: ``\\\\.\\pipe\\openemux-agents-<tag>``.

``<tag>`` is a hash of the config folder, so the devbox, a portable copy and
the installed app each answer only for their own data.

The app listens only while Settings > AI Agents allows it.
"""

import hashlib
import json
import logging
import os
import re
import secrets
import socket
import threading
from multiprocessing.connection import AuthenticationError, Client, Listener
from pathlib import Path

from openemux.core.paths import default_config_dir, display_text, store_path
from openemux.core.platform import IS_WINDOWS

log = logging.getLogger(__name__)

#: The largest message either side accepts: a big library listing fits with
#: room to spare, a runaway one does not take the app's memory with it.
MAX_MESSAGE = 16 * 1024 * 1024

TOKEN_FILENAME = "token"

#: How often a connection waiting for a request looks at the stop flag. It
#: closes itself rather than being closed from another thread: on Windows the
#: pipe instance it holds would otherwise keep the name taken, and the app
#: could not listen again until the agent disconnected.
POLL_SECONDS = 0.2
#: How long stop() waits for its wake-up connection. The handshake is only
#: answered by a live accept loop; one that already ended would leave the
#: connection waiting in the backlog for good (issue 1092).
WAKE_SECONDS = 2

#: What a file name's byte that is not valid UTF-8 is in a Python string.
_LONE_SURROGATE = re.compile(r"[\ud800-\udfff]")


def _tag(config_dir):
    digest = hashlib.sha256(str(Path(config_dir).resolve()).encode("utf-8"))
    return digest.hexdigest()[:12]


def endpoint(config_dir=None, environ=None, windows=IS_WINDOWS):
    """``(address, family)`` of the channel for ``config_dir``."""
    config_dir = Path(config_dir) if config_dir is not None else default_config_dir()
    environ = os.environ if environ is None else environ
    tag = _tag(config_dir)
    if windows:
        return rf"\\.\pipe\openemux-agents-{tag}", "AF_PIPE"
    runtime = environ.get("XDG_RUNTIME_DIR")
    flatpak_id = environ.get("FLATPAK_ID")
    if runtime and flatpak_id:
        folder = Path(runtime) / "app" / flatpak_id
    elif runtime:
        folder = Path(runtime) / "openemux"
    else:
        folder = store_path("runtime", config_dir)
    return str(folder / f"agents-{tag}.sock"), "AF_UNIX"


def token_path(config_dir=None):
    return store_path("agents", config_dir) / TOKEN_FILENAME


def read_token(config_dir=None):
    """The install's token as bytes, or ``None`` when the app never made one."""
    try:
        text = token_path(config_dir).read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return text.encode("ascii") if text else None


def ensure_token(config_dir=None):
    """The install's token, made (readable by this user only) when missing."""
    existing = read_token(config_dir)
    if existing is not None:
        return existing
    path = token_path(config_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    text = secrets.token_hex(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as handle:
        handle.write(text + "\n")
    os.chmod(path, 0o600)
    return text.encode("ascii")


def encode(message):
    """``message`` as JSON in UTF-8, on the socket and on openemux-mcp's stdout.

    UTF-8 cannot write a file name with a byte that is not valid in it, and one
    such game cost the agent the whole library (issue 1489). The byte is
    written as :func:`display_text` shows it, ``\\udce9``. That is done here, on
    the finished JSON, because every answer passes through here whatever tool,
    resource or error it came from. The backslash is escaped as JSON wants, so
    what is read back is that text and not the surrogate again.
    """
    text = json.dumps(message, ensure_ascii=False)
    return _LONE_SURROGATE.sub(
        lambda bad: json.dumps(display_text(bad.group()))[1:-1], text
    ).encode("utf-8")


def decode(data):
    message = json.loads(data.decode("utf-8"))
    if not isinstance(message, dict):
        raise ValueError("a bridge message is a JSON object")
    return message


class BridgeError(RuntimeError):
    """The app could not be reached, or stopped answering."""


class BridgeServer:
    """The app's end: accepts ``openemux-mcp`` connections and answers them.

    ``handler(request) -> response`` is called on a connection's own thread
    with the decoded request; the app's handler hops onto the GTK main loop
    itself. A connection that fails the token check is dropped and logged.
    """

    def __init__(self, handler, config_dir=None, environ=None, windows=IS_WINDOWS):
        self._handler = handler
        self._config_dir = config_dir
        self._address, self._family = endpoint(config_dir, environ, windows)
        self._windows = windows
        self._listener = None
        self._thread = None
        self._clients = []
        self._stopping = threading.Event()
        self._token = None

    @property
    def address(self):
        return self._address

    @property
    def running(self):
        return self._listener is not None

    def start(self):
        if self._listener is not None:
            return
        self._token = ensure_token(self._config_dir)
        if self._family == "AF_UNIX":
            folder = Path(self._address).parent
            folder.mkdir(parents=True, exist_ok=True)
            if folder.name in ("openemux", "runtime"):
                os.chmod(folder, 0o700)
            # A socket left by an app that crashed. One app per config folder
            # runs at a time (GApplication is unique), so it is never live.
            try:
                os.unlink(self._address)
            except FileNotFoundError:
                pass
        self._stopping.clear()
        self._listener = Listener(self._address, family=self._family, authkey=self._token)
        if self._family == "AF_UNIX":
            os.chmod(self._address, 0o600)
        self._thread = threading.Thread(
            target=self._accept_loop, args=(self._listener,), name="agents-bridge", daemon=True
        )
        self._thread.start()
        log.info("AI agents: listening for openemux-mcp")

    def stop(self):
        listener = self._listener
        if listener is None:
            return
        self._listener = None
        self._stopping.set()
        # accept() does not return on close() everywhere: a connection of our
        # own wakes it, fails the token check and finds the flag set. Only a
        # live loop answers that handshake, so it is skipped when the loop has
        # ended and bounded otherwise: quitting the app never hangs on it.
        if self._thread is not None and self._thread.is_alive():
            waker = threading.Thread(target=self._wake, name="agents-bridge-wake", daemon=True)
            waker.start()
            waker.join(timeout=WAKE_SECONDS)
        listener.close()
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None
        clients, self._clients = self._clients, []
        for thread in clients:
            thread.join(timeout=2)
        log.info("AI agents: no longer listening")

    def _wake(self):
        """Wake accept(), which does not return on close() everywhere.

        A connection of our own fails the token check, and the loop finds the
        flag set. On a Unix socket it is a bare connect, closed at once: a
        multiprocessing Client would wait for the challenge with no timeout,
        and when the loop had already left (it checks the flag after every
        connection) nobody ever sent one, and stop() hung for good.
        """
        try:
            if self._family == "AF_UNIX":
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                    sock.settimeout(2)
                    sock.connect(self._address)
            else:
                Client(self._address, family=self._family, authkey=b"wake").close()
        except (OSError, AuthenticationError, EOFError):
            pass

    def _accept_loop(self, listener):
        while not self._stopping.is_set():
            try:
                conn = listener.accept()
            except (AuthenticationError, EOFError, ConnectionError) as exc:
                if self._stopping.is_set():
                    return  # stop()'s own wake-up
                log.warning("AI agents: refused a connection (%s)", exc)
                continue
            except OSError:
                return
            if self._stopping.is_set():
                conn.close()
                return
            thread = threading.Thread(
                target=self._serve, args=(conn,), name="agents-client", daemon=True
            )
            self._clients = [t for t in self._clients if t.is_alive()] + [thread]
            thread.start()

    def _serve(self, conn):
        with conn:
            while not self._stopping.is_set():
                try:
                    if not conn.poll(POLL_SECONDS):
                        continue
                    data = conn.recv_bytes(MAX_MESSAGE)
                except (EOFError, OSError):
                    return
                try:
                    request = decode(data)
                except ValueError:
                    response = {"ok": False, "code": "invalid", "error": "not a JSON object"}
                else:
                    response = self._handler(request)
                try:
                    conn.send_bytes(encode(response))
                except (OSError, ValueError):
                    return


class BridgeClient:
    """``openemux-mcp``'s end: one connection, opened on first use."""

    def __init__(self, config_dir=None, environ=None, windows=IS_WINDOWS):
        self._config_dir = config_dir
        self._address, self._family = endpoint(config_dir, environ, windows)
        self._conn = None

    def available(self):
        """Whether an app is listening (a token exists and the channel opens)."""
        try:
            self._connect()
        except BridgeError:
            return False
        return True

    def _connect(self):
        if self._conn is not None:
            return self._conn
        token = read_token(self._config_dir)
        if token is None:
            raise BridgeError("no token")
        try:
            self._conn = Client(self._address, family=self._family, authkey=token)
        except (OSError, AuthenticationError, EOFError) as exc:
            raise BridgeError(str(exc)) from exc
        return self._conn

    def close(self):
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def request(self, message, timeout=60):
        """Send ``message`` and wait up to ``timeout`` seconds for the answer.

        A connection the app closed (it restarted, the switch went off and on)
        is opened again first. A message is sent at most once: if the
        connection drops after it went out, the app may have acted on it, so
        that is reported instead of sending it again.
        """
        for attempt in (1, 2):
            conn = self._connect()
            try:
                # The app never speaks first, so anything to read now is the
                # end of a connection it closed.
                if conn.poll(0):
                    raise EOFError("closed by the app")
                conn.send_bytes(encode(message))
            except (EOFError, OSError) as exc:
                self.close()
                if attempt == 2:
                    raise BridgeError(str(exc)) from exc
                continue
            try:
                if not conn.poll(timeout):
                    self.close()
                    raise BridgeError("OpenEmux did not answer in time")
                return decode(conn.recv_bytes(MAX_MESSAGE))
            except (EOFError, OSError) as exc:
                self.close()
                raise BridgeError(
                    "The connection to OpenEmux dropped before it answered; the "
                    "call may or may not have been carried out. Check before "
                    "trying again."
                ) from exc
