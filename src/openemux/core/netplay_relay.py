"""Playing together through a relay server, without RetroArch's relay mode (issue 1210).

RetroArch can host through a relay ("MITM" or tunnel server), but a stock
RetroArch hands the session id it gets from the relay only to the public
lobby, which OpenEmux never announces to. So OpenEmux speaks the relay's
protocol itself and RetroArch stays as it is on a local network: the host's
OpenEmux forwards each linked joiner to its own RetroArch on loopback, and
the joiner's OpenEmux forwards its RetroArch's loopback connection into the
relay session (``Bridge``). The pre-connect check (``netplay_check``) runs over
a relay link of its own first.

The protocol is the one of the open-source RetroArch tunnel server
(libretro/netplay-tunnel-server). Every message is a 4-byte magic, most with a
12-byte id:

* host -> relay, new connection: ``RATS`` + 12 zero bytes asks for a session;
  the relay answers ``RATS`` + the session id on it, which stays open as the
  session's control connection;
* joiner -> relay, new connection: ``RATS`` + session id; the relay holds it
  until the host links it, or closes it when no such session exists;
* relay -> host, control: ``RATL`` + joiner id when a joiner arrived;
* host -> relay, new connection: ``RATL`` + joiner id links it -- from then on
  both connections are one byte stream, which the relay can read;
* relay -> host, control: ``RATP`` when idle, answered with ``RATP`` (the
  reference server drops a host after three unanswered pings a minute apart);
* ``RATA`` + id asks for a joiner's address; never asked here, but an answer
  (``RATA`` + id + 16-byte address) is read past.

Which relay to use comes from libretro's lobby, the way RetroArch asks it
(``lookup_relay``, ``rank_regions``, issue 1283); the session code itself
takes any address. Plain sockets and threads, no GTK.
"""

import logging
import re
import selectors
import socket
import threading

from openemux.core import netplay

logger = logging.getLogger(__name__)

MAGIC_SESSION = b"RATS"
MAGIC_LINK = b"RATL"
MAGIC_ADDRESS = b"RATA"
MAGIC_PING = b"RATP"
MAGIC_SIZE = 4
ID_SIZE = 12
ADDRESS_SIZE = 16
NO_ID = bytes(ID_SIZE)

CONNECT_TIMEOUT = 10.0
#: How often the control loop wakes up to see whether it was closed.
POLL_INTERVAL = 0.5
BRIDGE_CHUNK = 65536


class RelayError(Exception):
    """The relay could not be used; ``str()`` says why, for the log."""


# -- connections -----------------------------------------------------------------------
def _open(address, connect, timeout):
    try:
        return connect(address, timeout=timeout)
    except OSError as exc:
        raise RelayError(f"cannot reach the relay at {address[0]}:{address[1]}: {exc}") from None


def _send_first(sock, data):
    try:
        sock.sendall(data)
    except OSError as exc:
        sock.close()
        raise RelayError(f"the relay hung up: {exc}") from None
    return sock


def _check_id(value):
    if not isinstance(value, (bytes, bytearray)) or len(value) != ID_SIZE or bytes(value) == NO_ID:
        raise ValueError("a relay id is 12 bytes, not all zero")
    return bytes(value)


def relay_join(address, session_id, connect=socket.create_connection, timeout=CONNECT_TIMEOUT):
    """A joiner's connection into the session ``session_id`` at ``address``.

    The relay holds it until the host links it; a session that is gone shows
    as the relay closing it, on the first read.
    """
    session_id = _check_id(session_id)
    return _send_first(_open(address, connect, timeout), MAGIC_SESSION + session_id)


def relay_link(address, joiner_id, connect=socket.create_connection, timeout=CONNECT_TIMEOUT):
    """The host's end of the joiner ``joiner_id``, linked through the relay."""
    joiner_id = _check_id(joiner_id)
    return _send_first(_open(address, connect, timeout), MAGIC_LINK + joiner_id)


class _Reader:
    """Exact-size reads off the control connection that can be interrupted."""

    def __init__(self, sock, stopped):
        self.sock = sock
        self.stopped = stopped
        self._buffer = b""

    def read(self, size, patient=True):
        """``size`` bytes, or ``None`` once closed, stopped or, unless ``patient``, timed out."""
        while len(self._buffer) < size:
            if self.stopped.is_set():
                return None
            try:
                chunk = self.sock.recv(4096)
            except socket.timeout:
                if patient:
                    continue
                return None
            except OSError:
                return None
            if not chunk:
                return None
            self._buffer += chunk
        data, self._buffer = self._buffer[:size], self._buffer[size:]
        return data


class RelaySession:
    """The host's session on a relay, open while it waits for and plays with a joiner.

    ``on_link(sock)`` gets each joiner the relay announces, already linked
    (``relay_link``), from the session's thread; it owns the socket and
    should hand it off quickly, since the relay's pings go unanswered while
    it runs. A joiner whose link fails, or that ``on_link`` raises on, is
    logged and skipped. ``on_closed(reason)`` is
    called once when the relay drops the session, not after ``close()``.
    """

    def __init__(self, address, on_link, on_closed=None, connect=socket.create_connection,
                 timeout=CONNECT_TIMEOUT):
        self.address = address
        self.on_link = on_link
        self.on_closed = on_closed
        self._connect = connect
        self._timeout = timeout
        self._sock = None
        self._thread = None
        self._stopped = threading.Event()
        self.session_id = None

    def open(self):
        """Ask the relay for a session; returns its id or raises ``RelayError``."""
        sock = _send_first(_open(self.address, self._connect, self._timeout), MAGIC_SESSION + NO_ID)
        sock.settimeout(self._timeout)
        reader = _Reader(sock, self._stopped)
        answer = reader.read(MAGIC_SIZE + ID_SIZE, patient=False)
        if answer is None or answer[:MAGIC_SIZE] != MAGIC_SESSION or answer[MAGIC_SIZE:] == NO_ID:
            sock.close()
            raise RelayError("the relay did not open a session")
        self.session_id = answer[MAGIC_SIZE:]
        self._sock = sock
        sock.settimeout(POLL_INTERVAL)
        self._thread = threading.Thread(
            target=self._run, args=(reader,), name="openemux-netplay-relay", daemon=True
        )
        self._thread.start()
        return self.session_id

    def close(self):
        """End the session: the relay forgets it and drops the joiners not yet linked."""
        self._stopped.set()
        sock, self._sock = self._sock, None
        if sock is not None:
            sock.close()

    def join(self, timeout=None):
        if self._thread is not None:
            self._thread.join(timeout)

    @property
    def is_open(self):
        return self._thread is not None and self._thread.is_alive()

    def _run(self, reader):
        reason = self._serve(reader)
        if self._stopped.is_set():
            return
        self.close()
        logger.info("netplay relay: the session ended: %s", reason)
        if self.on_closed is not None:
            self.on_closed(reason)

    def _serve(self, reader):
        while True:
            magic = reader.read(MAGIC_SIZE)
            if magic is None:
                return "the relay closed the session"
            if magic == MAGIC_PING:
                try:
                    reader.sock.sendall(MAGIC_PING)
                except OSError:
                    return "the relay closed the session"
            elif magic == MAGIC_LINK:
                joiner_id = reader.read(ID_SIZE)
                if joiner_id is None:
                    return "the relay closed the session"
                self._link(joiner_id)
            elif magic == MAGIC_ADDRESS:
                if reader.read(ID_SIZE + ADDRESS_SIZE) is None:
                    return "the relay closed the session"
            else:
                return f"the relay sent something unknown: {magic!r}"

    def _link(self, joiner_id):
        try:
            sock = relay_link(self.address, joiner_id, self._connect, self._timeout)
        except (RelayError, ValueError) as exc:
            logger.info("netplay relay: a joiner could not be linked: %s", exc)
            return
        try:
            self.on_link(sock)
        except Exception:
            logger.exception("netplay relay: a linked joiner could not be handed over")
            sock.close()


# -- the two-way copy ------------------------------------------------------------------
class Bridge:
    """Copies bytes both ways between two connected sockets until either side ends.

    Then both are closed and ``on_end()`` is called once, from the bridge's
    thread (not after ``stop()``). ``sent`` and ``received`` count the bytes
    from ``a`` to ``b`` and back, for the log.
    """

    def __init__(self, a, b, on_end=None):
        self.a = a
        self.b = b
        self.on_end = on_end
        self.sent = 0
        self.received = 0
        self._stopped = threading.Event()
        self._thread = None

    def start(self):
        self._thread = threading.Thread(target=self._run, name="openemux-netplay-bridge", daemon=True)
        self._thread.start()

    def stop(self):
        """End the copy; a send blocked on a side that stopped reading ends too."""
        self._stopped.set()
        for sock in (self.a, self.b):
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def join(self, timeout=None):
        if self._thread is not None:
            self._thread.join(timeout)

    @property
    def is_running(self):
        return self._thread is not None and self._thread.is_alive()

    def _run(self):
        try:
            self._copy()
        finally:
            for sock in (self.a, self.b):
                sock.close()
        logger.info("netplay relay: bridge closed after %d bytes out, %d in", self.sent, self.received)
        if not self._stopped.is_set() and self.on_end is not None:
            self.on_end()

    def _copy(self):
        with selectors.DefaultSelector() as selector:
            for sock in (self.a, self.b):
                sock.setblocking(True)
                sock.settimeout(None)
                selector.register(sock, selectors.EVENT_READ)
            while not self._stopped.is_set():
                for key, _events in selector.select(POLL_INTERVAL):
                    source = key.fileobj
                    target = self.b if source is self.a else self.a
                    try:
                        data = source.recv(BRIDGE_CHUNK)
                        if not data:
                            return
                        target.sendall(data)
                    except OSError:
                        return
                    if source is self.a:
                        self.sent += len(data)
                    else:
                        self.received += len(data)


# -- the invite ------------------------------------------------------------------------
INVITE_VERSION = "1"
#: Crockford's base32: no I, L, O or U, which read as 1, 1, 0 and V.
_BASE32 = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_BASE32_ALIASES = str.maketrans({"I": "1", "L": "1", "O": "0"})
_SESSION_CHARS = 20  # 12 bytes = 96 bits = 19.2 base32 characters
_RELAY = re.compile(r"[A-Z0-9]{1,12}")


class InviteError(ValueError):
    """Not an invite this OpenEmux reads; ``reason`` is ``"invalid"`` or ``"version"``."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def _b32encode(data):
    number = int.from_bytes(data, "big")
    chars = []
    for _ in range(_SESSION_CHARS):
        number, digit = divmod(number, 32)
        chars.append(_BASE32[digit])
    return "".join(reversed(chars))


def _b32decode(text):
    number = 0
    for char in text.translate(_BASE32_ALIASES):
        digit = _BASE32.find(char)
        if digit < 0:
            raise InviteError("invalid")
        number = number * 32 + digit
    if number >> (ID_SIZE * 8):
        raise InviteError("invalid")
    return number.to_bytes(ID_SIZE, "big")


def encode_invite(relay, session_id, code):
    """What the host sends the other player: ``1-MADRID-K7P-4QX-HX4K-…``.

    ``relay`` is a short name for the relay server (letters and digits,
    twelve at most) that both players' OpenEmux turn into the same address;
    ``session_id`` the relay's 12-byte session; ``code`` the one-time code
    the check proves. The version comes first, so a later format (a key for
    encryption, say) is refused by name rather than misread.
    """
    relay = str(relay or "").upper()
    if not _RELAY.fullmatch(relay):
        raise ValueError("a relay name is 1 to 12 letters or digits")
    session = _b32encode(_check_id(session_id))
    code = netplay.normalize_code(code)
    if len(code) != netplay.CODE_LENGTH or any(c not in netplay.CODE_ALPHABET for c in code):
        raise ValueError("not a one-time code")
    groups = [session[i:i + 4] for i in range(0, _SESSION_CHARS, 4)]
    return "-".join([INVITE_VERSION, relay, netplay.format_code(code), *groups])


def decode_invite(text):
    """``(relay, session_id, code)`` from an invite as typed or pasted.

    Case, spaces and dashes do not matter. Raises ``InviteError``: ``version``
    for an invite of a newer format, ``invalid`` for anything else.
    """
    flat = re.sub(r"[\s\-]", "", str(text or "")).upper()
    if not flat or not flat.isalnum() or not flat.isascii():
        raise InviteError("invalid")
    if flat[0] != INVITE_VERSION:
        raise InviteError("version" if flat[0].isdigit() else "invalid")
    body = flat[1:]
    if len(body) < netplay.CODE_LENGTH + _SESSION_CHARS + 1:
        raise InviteError("invalid")
    session_text = body[-_SESSION_CHARS:]
    code = body[-_SESSION_CHARS - netplay.CODE_LENGTH:-_SESSION_CHARS]
    relay = body[:-_SESSION_CHARS - netplay.CODE_LENGTH]
    if not _RELAY.fullmatch(relay) or any(c not in netplay.CODE_ALPHABET for c in code):
        raise InviteError("invalid")
    session_id = _b32decode(session_text)
    if session_id == NO_ID:
        raise InviteError("invalid")
    return relay.lower(), session_id, code


# -- libretro's relays (issue 1283) ------------------------------------------------------
#: RetroArch's own relay regions (``netplay_mitm_server_list``), in its order.
RELAY_REGIONS = ("nyc", "madrid", "saopaulo", "singapore")
#: Where RetroArch asks for a region's relay address; plain HTTP, as RetroArch does.
LOBBY_TUNNEL_URL = "http://lobby.libretro.com/tunnel?name={region}"
LOOKUP_TIMEOUT = 5.0
LOOKUP_MAX_BYTES = 4096
#: How long a region's relay gets to accept the probe connection.
PROBE_TIMEOUT = 3.0
_HOSTNAME = re.compile(r"(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*")


def _fetch(url, timeout=LOOKUP_TIMEOUT):
    """The first ``LOOKUP_MAX_BYTES`` of ``url``; raises ``OSError`` on any failure."""
    import urllib.request

    request = urllib.request.Request(url, headers={"User-Agent": "OpenEmux"})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # nosec B310 - fixed http URL
        return response.read(LOOKUP_MAX_BYTES + 1)


def parse_tunnel(text):
    """``(host, port)`` from the lobby's ``tunnel_addr=`` / ``tunnel_port=`` lines, else ``None``."""
    fields = {}
    for line in str(text).splitlines():
        key, sep, value = line.partition("=")
        if sep:
            fields[key.strip()] = value.strip()
    host = fields.get("tunnel_addr", "")
    port = fields.get("tunnel_port", "")
    if not _HOSTNAME.fullmatch(host) or not port.isdigit() or not 0 < int(port) < 65536:
        return None
    return host, int(port)


def lookup_relay(region, fetch=_fetch):
    """The address of ``region``'s relay, as libretro's lobby gives it; raises ``RelayError``."""
    if region not in RELAY_REGIONS:
        raise RelayError(f"no relay region {region!r}")
    try:
        data = fetch(LOBBY_TUNNEL_URL.format(region=region))
    except Exception as exc:  # OSError, ValueError, http.client.HTTPException: all mean "no answer"
        raise RelayError(f"cannot ask the lobby for the {region} relay: {exc}") from None
    if len(data) > LOOKUP_MAX_BYTES:
        raise RelayError(f"the lobby's answer for {region} is too long")
    address = parse_tunnel(data.decode("ascii", "replace"))
    if address is None:
        raise RelayError(f"the lobby did not give an address for {region}")
    return address


def rank_regions(regions=RELAY_REGIONS, lookup=lookup_relay, connect=socket.create_connection,
                 clock=None, timeout=PROBE_TIMEOUT):
    """``[(region, address)]`` of the relays that answered, the fastest to connect to first.

    Every region is looked up and probed at once, on threads of its own: a
    TCP connection opened and closed, nothing sent. Those that fail are left
    out; an empty list means no relay can be reached.
    """
    import time

    clock = clock or time.monotonic
    results = {}

    def _probe(region):
        try:
            address = lookup(region)
            started = clock()
            connect(address, timeout=timeout).close()
            results[region] = (clock() - started, address)
        except (RelayError, OSError) as exc:
            logger.info("netplay relay: %s is out: %s", region, exc)

    threads = [threading.Thread(target=_probe, args=(region,), daemon=True) for region in regions]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(LOOKUP_TIMEOUT + timeout + 1)
    found = [(results[region][0], index, region) for index, region in enumerate(regions) if region in results]
    return [(region, results[region][1]) for _elapsed, _index, region in sorted(found)]


def open_session(ranked, on_link, on_closed=None, factory=RelaySession):
    """``(region, session)``: the first relay of ``ranked`` that opens one; raises ``RelayError``."""
    for region, address in ranked:
        session = factory(address, on_link, on_closed)
        try:
            session.open()
        except RelayError as exc:
            logger.info("netplay relay: %s did not open a session: %s", region, exc)
            continue
        logger.info("netplay relay: hosting through %s", region)
        return region, session
    raise RelayError("no relay opened a session")


_INVITE_START = re.compile(r"\s*\d[\s\-]+[A-Za-z]")


def looks_like_invite(text):
    """Was ``text`` meant as an invite rather than an address?

    An invite starts with its version and a dash before the relay's name
    (``1-MADRID-…``), is long, and has no dots or colons; a host name such
    as ``living-room-desktop-pc`` does not start with a digit and a dash.
    """
    text = str(text or "")
    flat = re.sub(r"[\s\-]", "", text)
    return (
        bool(_INVITE_START.match(text)) and len(flat) > _SESSION_CHARS and "." not in flat and ":" not in flat
    )


def read_invite(text):
    """``decode_invite``, also refusing a relay that is not one of ``RELAY_REGIONS``."""
    region, session_id, code = decode_invite(text)
    if region not in RELAY_REGIONS:
        raise InviteError("invalid")
    return region, session_id, code


# -- the joiner's end of the game (issue 1283) -----------------------------------------
#: How long the joiner's RetroArch gets to connect to the loopback port.
LOCAL_ACCEPT_TIMEOUT = 120.0


class LocalBridge:
    """The joiner's loopback port, forwarded into the relay session.

    ``start()`` listens on ``127.0.0.1`` and returns the port for RetroArch's
    ``--connect``. The first connection there is joined to the session
    (``relay_join``) and the two are bridged; nothing else is accepted.
    ``on_end()`` is called once when the game connection ends or could not
    be made, not after ``stop()``.
    """

    def __init__(self, address, session_id, on_end=None, join=relay_join, timeout=LOCAL_ACCEPT_TIMEOUT,
                 bridge=Bridge):
        self.address = address
        self.session_id = session_id
        self.on_end = on_end
        self._join = join
        self._timeout = timeout
        self._bridge_factory = bridge
        self._listener = None
        self._stopped = threading.Event()
        self.bridge = None

    def start(self):
        listener = socket.create_server(("127.0.0.1", 0))
        listener.settimeout(POLL_INTERVAL)
        self._listener = listener
        threading.Thread(target=self._run, name="openemux-netplay-local", daemon=True).start()
        return listener.getsockname()[1]

    def stop(self):
        self._stopped.set()
        listener, self._listener = self._listener, None
        if listener is not None:
            listener.close()
        if self.bridge is not None:
            self.bridge.stop()

    def _run(self):
        local = self._accept()
        if local is None:
            self._ended()
            return
        try:
            remote = self._join(self.address, self.session_id)
        except (RelayError, ValueError) as exc:
            logger.info("netplay relay: the game could not join the session: %s", exc)
            local.close()
            self._ended()
            return
        bridge = self._bridge_factory(local, remote, on_end=self._ended)
        self.bridge = bridge
        if self._stopped.is_set():
            bridge.stop()
            return
        bridge.start()

    def _accept(self):
        import time

        deadline = time.monotonic() + self._timeout
        listener = self._listener
        if listener is None:
            return None
        with listener:
            while not self._stopped.is_set() and time.monotonic() < deadline:
                try:
                    conn, _addr = listener.accept()
                except socket.timeout:
                    continue
                except OSError:
                    return None
                return conn
        return None

    def _ended(self):
        if not self._stopped.is_set() and self.on_end is not None:
            self.on_end()
