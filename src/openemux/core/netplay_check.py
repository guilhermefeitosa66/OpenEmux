"""The check before two players connect (issue 1075).

``docs/NETPLAY_PROTOCOL.md`` is the written protocol, the one the desktop and
the Android app both follow (issue 1284), and
``tests/fixtures/netplay/check_vectors.json`` its transcripts; this module is
its reference implementation.

RetroArch only *warns* when the two players run different files -- and
OpenEmux hides that warning -- so a session on two different dumps starts
and desyncs. Before RetroArch connects, the host's OpenEmux and the joiner's
talk over this small channel, on the port right above RetroArch's:

1. host -> joiner  ``{"hello": 1, "nonce": <hex>}``
2. joiner -> host  ``{"proof": HMAC-SHA256(code, nonce)}`` -- the code is not
   sent as such, and a wrong one is told apart from an unreachable host. It
   is no secret from someone recording the network, though: six characters
   can be found from a nonce and its proof by trying them all. That is
   accepted for a session on one's own network, whose slot is taken by the
   first player in (``netplay_max_connections`` is 1);
3. host -> joiner  ``{"offer": {"game": {...}, "core": {...}, "nick": ...}}``
   or ``{"error": "wrong_code"}``;
4. joiner -> host  ``{"status": "ready" | <reason>, "nick": ...}`` -- the
   joiner found the same file and the same core, or says why not;
   ``other_game`` (issue 1105) is a joiner who has the host's file but
   started from another game of the library;
5. on ``ready`` the host starts its game, waits until RetroArch listens, and
   answers ``{"go": <netplay port>}`` (or ``{"error": ...}``); the joiner then
   starts its own game, connecting.

A peer on another protocol is told apart from a wrong code (issue 1284): a
joiner that gets a ``hello`` of another version answers
``{"error": "protocol", "protocol": PROTOCOL}`` before it hangs up, and the
host reports that answer -- or the first line of the Android app's older
check, which speaks first with ``{"t": "hello", ...}`` -- as
``PROTOCOL_MISMATCH``, with no strike against the code. That report comes
before any proof, so it is made once per server: someone on the network
repeating it cannot keep the host's dialog busy.

One JSON object per line, each line bounded, every read with a timeout. The
server only runs while the host's dialog is open, answers one joiner at a
time, and stops answering after ``MAX_FAILED_PROOFS`` wrong codes.

The exchange does not care how the two ends got connected: besides its own
listener, the host can run it over a socket that is already connected
(``CheckServer.serve_connection``), and the joiner over one it already holds
(``check_over``) -- a link through a relay (issue 1210) is one.

Plain sockets and threads, no GTK: the UI hands in callbacks and is called
back from the server's thread.
"""

import hashlib
import hmac
import json
import logging
import secrets
import socket
import threading

from openemux.core import netplay

logger = logging.getLogger(__name__)

#: 2 since issue 1105: the host no longer sets a RetroArch password, which a
#: stock RetroArch client answers with a dialog. An older host still sets
#: one, so the two refuse each other ("update both") instead.
PROTOCOL = 2
MAX_LINE = 8192
IO_TIMEOUT = 10.0
#: How long the host waits for the joiner's verdict: the joiner may hash
#: several files of the same size first.
JUDGE_TIMEOUT = 120.0
#: How long the joiner waits for "go": the host's game has to start first,
#: which the host allows ``HOST_START_TIMEOUT`` plus the wait for its port
#: (``wait_listening``, 30 to 60 s) -- this has to outlast both.
GO_TIMEOUT = 200.0
MAX_FAILED_PROOFS = 20
_HEX_DIGITS = frozenset("0123456789abcdef")

READY = "ready"
CORE_MISSING = "core_missing"
CORE_VERSION = "core_version"
#: The joiner has the host's file but picked another game to join from.
OTHER_GAME = "other_game"
JOINER_STATUSES = (
    READY, netplay.MISSING_GAME, netplay.DIFFERENT_GAME, CORE_MISSING, CORE_VERSION, OTHER_GAME,
)

#: The host's report of a joiner on another protocol ("update both"), and
#: the error a joiner sends to say so.
PROTOCOL_MISMATCH = "protocol"

#: The joiner's errors, as the UI names them.
UNREACHABLE = "unreachable"
WRONG_CODE = "wrong_code"
HOST_FAILED = "host_failed"
PROTOCOL_ERROR = "protocol_error"


class CheckError(Exception):
    """The check could not finish; ``code`` is one of the errors above."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def proof_for(code, nonce):
    """The joiner's answer to the host's ``nonce``, keyed by the typed code."""
    key = netplay.normalize_code(code).encode("utf-8")
    return hmac.new(key, str(nonce).encode("ascii", "replace"), hashlib.sha256).hexdigest()


class _Line:
    """Reads bounded newline-terminated JSON objects from a socket."""

    def __init__(self, sock, closed=PROTOCOL_ERROR):
        self.sock = sock
        self._buffer = b""
        #: The error when the other end hangs up before a whole line.
        self.closed = closed

    def send(self, obj):
        self.sock.sendall(json.dumps(obj).encode("utf-8") + b"\n")

    def receive(self):
        while b"\n" not in self._buffer:
            if len(self._buffer) > MAX_LINE:
                raise CheckError(PROTOCOL_ERROR)
            chunk = self.sock.recv(4096)
            if not chunk:
                raise CheckError(self.closed)
            self._buffer += chunk
        line, self._buffer = self._buffer.split(b"\n", 1)
        if len(line) > MAX_LINE:
            raise CheckError(PROTOCOL_ERROR)
        try:
            value = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            # Deep nesting is a RecursionError before Python 3.13 (issue 1314).
            raise CheckError(PROTOCOL_ERROR) from None
        if not isinstance(value, dict):
            raise CheckError(PROTOCOL_ERROR)
        return value


def _listen(port):
    """A listening socket on every interface, IPv6 too where it can be."""
    if socket.has_dualstack_ipv6():
        return socket.create_server(("", port), family=socket.AF_INET6, dualstack_ipv6=True)
    return socket.create_server(("", port))  # pragma: no cover - no IPv6 on this host


class CheckServer:
    """The host's side, open while it waits for the other player.

    ``offer`` is what a joiner with the right code is told: ``game`` (title,
    console, sha256, size), ``core`` (filename, name, version) and ``nick``.
    ``on_joiner(status, nick)`` reports every joiner that got past the code,
    from the server's thread -- and, once, a joiner of another version
    (``PROTOCOL_MISMATCH``, no nick), which comes before the code. ``start_host(nick)`` starts the host's game and
    returns the netplay port once RetroArch listens, or ``None`` when it could
    not start; it runs on the server's thread and may block.
    """

    def __init__(self, offer, code, on_joiner, start_host, port=netplay.CHECK_PORT,
                 listen=_listen, nonce=lambda: secrets.token_hex(16)):
        self.offer = offer
        self.code = code
        self.on_joiner = on_joiner
        self.start_host = start_host
        self.port = port
        self._listen = listen
        self._nonce = nonce
        self._sock = None
        self._thread = None
        self._stopped = threading.Event()
        self.failed_proofs = 0
        self.started = False
        #: One joiner at a time, whichever way it came in.
        self._serving = threading.Lock()
        #: A joiner of another version was reported (once is enough).
        self.told_other_protocol = False

    def start(self):
        """Open the port; raises ``OSError`` when it is taken."""
        self._sock = self._listen(self.port)
        self._sock.settimeout(0.5)
        self._thread = threading.Thread(target=self._serve, name="openemux-netplay-check", daemon=True)
        self._thread.start()

    def stop(self):
        self._stopped.set()
        sock, self._sock = self._sock, None
        if sock is not None:
            try:
                sock.close()
            except OSError:  # pragma: no cover - close on a listening socket
                pass

    def _serve(self):
        while not self._stopped.is_set():
            sock = self._sock
            if sock is None:
                return
            try:
                conn, _addr = sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            if self.serve_connection(conn):
                # One session per dialog: the game is up, nobody else joins.
                return

    def serve_connection(self, conn):
        """One joiner on an already-connected socket, which is then closed.

        The listener hands each accepted connection here; a relay link
        (issue 1210) is handed in the same way by whoever holds it, from any
        thread, the wrong-code count shared with the listener's joiners.
        Joiners are served one at a time; once the game has started, or the
        server was stopped, a connection is closed without an answer.
        Returns whether the host's game has started.
        """
        with conn, self._serving:
            if self.started or self._stopped.is_set():
                return self.started
            conn.settimeout(IO_TIMEOUT)
            try:
                self.handle(_Line(conn))
            except (CheckError, OSError) as exc:
                logger.info("netplay check: a joiner dropped: %s", exc)
            except Exception:
                # Whatever one joiner set off, the host keeps waiting for the
                # next one (issue 1314).
                logger.exception("netplay check: a joiner broke the check")
        return self.started

    def handle(self, line):
        """One joiner, start to finish."""
        if self.failed_proofs >= MAX_FAILED_PROOFS:
            line.send({"error": WRONG_CODE})
            return
        nonce = self._nonce()
        line.send({"hello": PROTOCOL, "nonce": nonce})
        answer = line.receive()
        if "proof" not in answer and _other_protocol(answer):
            # Another version of OpenEmux, not a wrong code: no strike.
            if not self.told_other_protocol:
                self.told_other_protocol = True
                self.on_joiner(PROTOCOL_MISMATCH, "")
            return
        expected = proof_for(self.code, nonce)
        proof = answer.get("proof")
        # Only a proof's shape is compared: compare_digest refuses a str
        # with non-ASCII characters (issue 1314).
        if not _is_proof(proof) or not hmac.compare_digest(proof.encode("ascii"), expected.encode("ascii")):
            self.failed_proofs += 1
            line.send({"error": WRONG_CODE})
            return
        line.send({"offer": self.offer})
        line.sock.settimeout(JUDGE_TIMEOUT)
        reply = line.receive()
        status = reply.get("status")
        nick = netplay.clean_nick(reply.get("nick"))
        if status not in JOINER_STATUSES:
            raise CheckError(PROTOCOL_ERROR)
        self.on_joiner(status, nick)
        if status != READY:
            return
        try:
            port = self.start_host(nick)
        except Exception:
            # The joiner is told the host's game failed, not left with a
            # bare hang-up (issue 1314).
            logger.exception("netplay check: the host's game did not start")
            port = None
        if not port:
            line.send({"error": HOST_FAILED})
            return
        self.started = True
        line.send({"go": int(port)})


def check_host(address, code, judge, port=netplay.CHECK_PORT, nick="",
               connect=socket.create_connection):
    """The joiner's side: ``(offer, go_port)`` or a ``CheckError``.

    ``judge(offer)`` looks at the host's game and core and returns the
    joiner's status; anything but ``READY`` ends the check with that status
    as the error's code, after telling the host.
    """
    try:
        sock = connect((address, port), timeout=IO_TIMEOUT)
    except OSError:
        raise CheckError(UNREACHABLE) from None
    return check_over(sock, code, judge, nick=nick)


def check_over(sock, code, judge, nick="", closed=PROTOCOL_ERROR):
    """``check_host`` on a socket that is already connected, closed after.

    A relay link (issue 1210) is one: the relay holds the joiner's
    connection until the host links it, and closes it when the session it
    names is gone, so the caller says what a hang-up before the host's first
    line means (``closed``; ``UNREACHABLE`` fits a relay).
    """
    with sock:
        sock.settimeout(IO_TIMEOUT)
        line = _Line(sock, closed=closed)
        try:
            hello = line.receive()
            if hello.get("error") == WRONG_CODE:
                raise CheckError(WRONG_CODE)
            if "hello" in hello and hello["hello"] != PROTOCOL:
                _tell_other_protocol(line)
                raise CheckError(PROTOCOL_ERROR)
            if hello.get("hello") != PROTOCOL or "nonce" not in hello:
                raise CheckError(PROTOCOL_ERROR)
            line.closed = PROTOCOL_ERROR
            line.send({"proof": proof_for(code, hello["nonce"])})
            answer = line.receive()
            if answer.get("error") == WRONG_CODE:
                raise CheckError(WRONG_CODE)
            offer = answer.get("offer")
            if not _valid_offer(offer):
                raise CheckError(PROTOCOL_ERROR)
            sock.settimeout(JUDGE_TIMEOUT)
            status = judge(offer)
            sock.settimeout(IO_TIMEOUT)
            line.send({"status": status, "nick": nick})
            if status != READY:
                raise CheckError(status)
            sock.settimeout(GO_TIMEOUT)
            final = line.receive()
        except OSError:
            # A timeout included: the host went quiet mid-check.
            raise CheckError(UNREACHABLE) from None
    go = final.get("go")
    if isinstance(go, int) and not isinstance(go, bool) and 0 < go < 65536:
        return offer, go
    if final.get("error") == HOST_FAILED:
        raise CheckError(HOST_FAILED)
    raise CheckError(PROTOCOL_ERROR)


def _other_protocol(answer):
    """Is ``answer``, where a proof belongs, a joiner of another version?

    A newer joiner says so; the Android app's check before issue 1285 opens
    with its own ``{"t": "hello", "v": <version>, ...}``.
    """
    if answer.get("error") == PROTOCOL_MISMATCH:
        return True
    return answer.get("t") == "hello" and "v" in answer


def _is_proof(value):
    """Is ``value`` shaped like a proof: 64 lowercase hex digits?"""
    return isinstance(value, str) and len(value) == 64 and set(value) <= _HEX_DIGITS


def _tell_other_protocol(line):
    """Tell a host of another version why this joiner hangs up; best effort."""
    try:
        line.send({"error": PROTOCOL_MISMATCH, "protocol": PROTOCOL})
    except OSError:
        pass


def _valid_offer(offer):
    if not isinstance(offer, dict):
        return False
    game, core = offer.get("game"), offer.get("core")
    if not isinstance(game, dict) or not isinstance(core, dict):
        return False
    sha = game.get("sha256")
    if not isinstance(sha, str) or len(sha) != 64:
        return False
    try:
        int(sha, 16)
    except ValueError:
        return False
    size = game.get("size")
    if not isinstance(size, int) or isinstance(size, bool) or size < 0:
        return False
    if not isinstance(game.get("console"), str) or not isinstance(core.get("filename"), str):
        return False
    return all(isinstance(core.get(key, ""), str) for key in ("name", "version")) and \
        isinstance(game.get("title", ""), str)


def judge_offer(offer, roms, catalog, find=netplay.find_matching_rom, picked=None):
    """The joiner's verdict on the host's offer: ``(status, rom)``.

    ``roms`` are the joiner's games of that console, ``catalog`` its
    ``CoreCatalog``. The core has to be the same file, installed, with the
    same ``.info`` name and version (both unknown counts as the same).
    ``picked`` is the game the joiner started from: the host's file found
    under another entry is ``OTHER_GAME``. When it is of the host's console
    it is searched first, so a copy of the same file elsewhere in the
    library does not count against it.
    """
    game, core = offer["game"], offer["core"]
    if picked is not None and netplay.resolve_system_id(picked.get("console")) == netplay.resolve_system_id(
        game["console"]
    ):
        roms = [picked, *(rom for rom in roms if rom.get("path") != picked.get("path"))]
    rom, reason = find(roms, game["sha256"], game["size"], game.get("title", ""))
    if rom is None:
        return reason, None
    if picked is not None and rom.get("path") != picked.get("path"):
        return OTHER_GAME, rom
    # The joiner's own file of that core: ``.so`` and ``.dll`` alike.
    filename = netplay.local_core_filename(core["filename"])
    if not netplay.core_allowed(game["console"], filename) or not catalog.is_installed(filename):
        return CORE_MISSING, rom
    name, version = catalog.identity_for(filename)
    if (name or "") != core.get("name", "") or (version or "") != core.get("version", ""):
        return CORE_VERSION, rom
    return READY, rom


def wait_listening(port, attempts=60, delay=0.5, connect=socket.create_connection, sleep=None,
                   stopped=None):
    """Does something accept on ``127.0.0.1:port`` within ``attempts * delay`` seconds?

    The host's RetroArch takes a moment to load the core and open its port;
    the joiner must not be told to connect before. The probe connection is
    closed at once; RetroArch logs it as a client that hung up before joining,
    which the log watcher ignores.
    """
    import time

    sleep = sleep or time.sleep
    for _ in range(attempts):
        if stopped is not None and stopped():
            return False
        try:
            probe = connect(("127.0.0.1", port), timeout=delay)
        except OSError:
            sleep(delay)
            continue
        probe.close()
        return True
    return False
