"""Playing together over the internet: libretro's relays and the joiner's loopback (issue 1283).

Nothing here reaches the network: the lobby is a fake ``fetch``, the relays a
``FakeRelay`` on loopback.
"""

import json
import queue
import socket
import threading
import unittest
from pathlib import Path

from tests.fake_relay import FakeRelay

from openemux.core import netplay_relay
from openemux.core.netplay_check import READY, UNREACHABLE, CheckError, CheckServer, check_over
from openemux.core.netplay_relay import (
    InviteError,
    LocalBridge,
    RelayError,
    RelaySession,
    decode_invite,
    encode_invite,
    looks_like_invite,
    lookup_relay,
    open_session,
    parse_tunnel,
    rank_regions,
    read_invite,
)

VECTORS = Path(__file__).parent / "fixtures" / "netplay" / "invite_vectors.json"


def _recv_exact(sock, size, timeout=3.0):
    sock.settimeout(timeout)
    data = b""
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            break
        data += chunk
    return data


class InviteVectorTests(unittest.TestCase):
    """The file the Android app copies pins the format both apps read."""

    @classmethod
    def setUpClass(cls):
        cls.vectors = json.loads(VECTORS.read_text(encoding="utf-8"))

    def test_every_valid_invite_decodes_to_its_fields(self):
        self.assertGreaterEqual(len(self.vectors["valid"]), 4)
        for vector in self.vectors["valid"]:
            with self.subTest(invite=vector["invite"]):
                region, session_id, code = read_invite(vector["invite"])
                self.assertEqual(region, vector["region"])
                self.assertEqual(session_id.hex(), vector["session_id"])
                self.assertEqual(code, vector["code"])

    def test_the_canonical_ones_are_what_the_encoder_writes(self):
        for vector in self.vectors["valid"]:
            if "note" in vector:
                continue
            with self.subTest(invite=vector["invite"]):
                self.assertEqual(
                    encode_invite(vector["region"], bytes.fromhex(vector["session_id"]), vector["code"]),
                    vector["invite"],
                )

    def test_every_invalid_invite_is_refused_with_its_reason(self):
        self.assertIn("version", {vector["reason"] for vector in self.vectors["invalid"]})
        for vector in self.vectors["invalid"]:
            with self.subTest(invite=vector["invite"]):
                with self.assertRaises(InviteError) as raised:
                    read_invite(vector["invite"])
                self.assertEqual(raised.exception.reason, vector["reason"])

    def test_every_region_fits_an_invite(self):
        for region in netplay_relay.RELAY_REGIONS:
            invite = encode_invite(region, bytes(range(1, 13)), "K7MQ2P")
            self.assertEqual(decode_invite(invite)[0], region)


class LooksLikeInviteTests(unittest.TestCase):
    def test_addresses_are_not_invites(self):
        for text in (
            "192.168.1.20", "fe80::1", "my-desktop.local", "", "living-room", None,
            "guilherme-alienware-m16", "living-room-desktop-computer", "1-2-3-4-5-6-7-8-9-10-11-12",
        ):
            self.assertFalse(looks_like_invite(text), text)

    def test_invites_and_their_mangled_copies_are(self):
        invite = encode_invite("madrid", bytes(range(1, 13)), "K7MQ2P")
        self.assertTrue(looks_like_invite(invite))
        self.assertTrue(looks_like_invite(invite[:-3]))
        self.assertTrue(looks_like_invite(invite.lower().replace("-", " ")))


class LookupTests(unittest.TestCase):
    def test_the_lobby_answer_is_parsed(self):
        urls = []

        def fetch(url):
            urls.append(url)
            return b"tunnel_addr=relay.example.org\ntunnel_port=55435\n"

        self.assertEqual(lookup_relay("madrid", fetch=fetch), ("relay.example.org", 55435))
        self.assertEqual(urls, ["http://lobby.libretro.com/tunnel?name=madrid"])

    def test_an_ipv4_literal_and_extra_lines(self):
        answer = b"something=else\r\ntunnel_addr = 203.0.113.9 \r\ntunnel_port=443\r\nnoise"
        self.assertEqual(lookup_relay("nyc", fetch=lambda _u: answer), ("203.0.113.9", 443))

    def test_an_unknown_region_is_never_asked(self):
        with self.assertRaises(RelayError):
            lookup_relay("paris", fetch=lambda _u: self.fail("asked"))

    def test_what_is_refused(self):
        for answer in (
            b"",
            b"tunnel_addr=relay.example.org",
            b"tunnel_port=55435",
            b"tunnel_addr=relay.example.org\ntunnel_port=0",
            b"tunnel_addr=relay.example.org\ntunnel_port=70000",
            b"tunnel_addr=relay.example.org\ntunnel_port=-1",
            b"tunnel_addr=http://evil/\ntunnel_port=1",
            b"tunnel_addr=a b\ntunnel_port=1",
            b"tunnel_addr=-relay\ntunnel_port=1",
            b"x" * (netplay_relay.LOOKUP_MAX_BYTES + 1),
        ):
            with self.subTest(answer=answer[:40]):
                with self.assertRaises(RelayError):
                    lookup_relay("madrid", fetch=lambda _u, a=answer: a)

    def test_a_broken_http_answer(self):
        import http.client

        def fetch(_url):
            raise http.client.BadStatusLine("garbage")

        with self.assertRaises(RelayError):
            lookup_relay("madrid", fetch=fetch)

    def test_a_failed_request(self):
        def fetch(_url):
            raise OSError("no route")

        with self.assertRaises(RelayError):
            lookup_relay("madrid", fetch=fetch)

        def bad(_url):
            raise ValueError("bad url")

        with self.assertRaises(RelayError):
            lookup_relay("madrid", fetch=bad)

    def test_parse_tunnel_alone(self):
        self.assertEqual(parse_tunnel("tunnel_addr=x\ntunnel_port=1"), ("x", 1))
        self.assertIsNone(parse_tunnel("tunnel_addr=\ntunnel_port=1"))

    def test_the_real_fetch_reads_a_bounded_answer(self):
        """``_fetch`` against a one-shot HTTP server on loopback."""
        server = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(server.close)
        port = server.getsockname()[1]
        requests = []

        def _serve():
            conn, _ = server.accept()
            with conn:
                requests.append(conn.recv(4096))
                body = b"tunnel_addr=relay.example.org\ntunnel_port=55435\n"
                conn.sendall(b"HTTP/1.0 200 OK\r\nContent-Length: %d\r\n\r\n%s" % (len(body), body))

        thread = threading.Thread(target=_serve, daemon=True)
        thread.start()
        data = netplay_relay._fetch(f"http://127.0.0.1:{port}/tunnel?name=madrid", timeout=3)
        thread.join(3)
        self.assertEqual(parse_tunnel(data.decode()), ("relay.example.org", 55435))
        self.assertIn(b"User-Agent: OpenEmux", requests[0])


class _Clock:
    """Each probe takes as long as its region's delay."""

    def __init__(self, delays):
        self.delays = delays
        self.local = threading.local()

    def __call__(self):
        value = getattr(self.local, "value", 0.0)
        self.local.value = value + self.delays.get(threading.current_thread().region, 0.0)
        return value


class RankTests(unittest.TestCase):
    def test_fastest_first_and_the_unreachable_left_out(self):
        delays = {"nyc": 0.3, "madrid": 0.05, "saopaulo": 0.2}
        clock = _Clock(delays)
        closed = []

        def lookup(region):
            threading.current_thread().region = region
            if region == "singapore":
                raise RelayError("lobby said nothing")
            return (f"{region}.relay", 1)

        class _Sock:
            def __init__(self, address):
                self.address = address

            def close(self):
                closed.append(self.address)

        def connect(address, timeout):
            if address[0] == "saopaulo.relay":
                raise OSError("refused")
            return _Sock(address)

        ranked = rank_regions(lookup=lookup, connect=connect, clock=clock)
        self.assertEqual(ranked, [("madrid", ("madrid.relay", 1)), ("nyc", ("nyc.relay", 1))])
        self.assertCountEqual(closed, [("madrid.relay", 1), ("nyc.relay", 1)])

    def test_none_reachable(self):
        def lookup(_region):
            raise RelayError("down")

        self.assertEqual(rank_regions(lookup=lookup), [])


class OpenSessionTests(unittest.TestCase):
    def test_the_first_relay_that_opens_one(self):
        good = FakeRelay()
        self.addCleanup(good.close)
        dead = socket.create_server(("127.0.0.1", 0))
        dead_address = dead.getsockname()[:2]
        dead.close()
        region, session = open_session(
            [("nyc", dead_address), ("madrid", good.address)], on_link=lambda s: s.close(),
        )
        self.addCleanup(session.close)
        self.assertEqual(region, "madrid")
        self.assertIn(session.session_id, good.owners)

    def test_none_opens_one(self):
        with self.assertRaises(RelayError):
            open_session([], on_link=None)

        class _Refused(RelaySession):
            def open(self):
                raise RelayError("full")

        with self.assertRaises(RelayError):
            open_session([("nyc", ("x", 1))], on_link=None, factory=_Refused)


class LocalBridgeTests(unittest.TestCase):
    def setUp(self):
        self.relay = FakeRelay()
        self.addCleanup(self.relay.close)
        self.links = queue.Queue()
        self.session = RelaySession(self.relay.address, self.links.put)
        self.addCleanup(self.session.close)
        self.session_id = self.session.open()
        self.ended = queue.Queue()

    def _bridge(self, **kwargs):
        bridge = LocalBridge(self.relay.address, self.session_id, on_end=lambda: self.ended.put(True), **kwargs)
        self.addCleanup(bridge.stop)
        return bridge

    def test_the_local_game_reaches_the_host(self):
        bridge = self._bridge()
        port = bridge.start()
        game = socket.create_connection(("127.0.0.1", port), timeout=3)
        self.addCleanup(game.close)
        host = self.links.get(timeout=3)
        self.addCleanup(host.close)
        game.sendall(b"netplay header")
        self.assertEqual(_recv_exact(host, 14), b"netplay header")
        host.sendall(b"ok")
        self.assertEqual(_recv_exact(game, 2), b"ok")
        host.close()
        self.assertTrue(self.ended.get(timeout=3))

    def test_nothing_connects_in_time(self):
        bridge = self._bridge(timeout=0.2)
        bridge.start()
        self.assertTrue(self.ended.get(timeout=3))

    def test_the_session_is_gone(self):
        def join(_address, _session):
            raise RelayError("relay down")

        bridge = self._bridge(join=join)
        port = bridge.start()
        game = socket.create_connection(("127.0.0.1", port), timeout=3)
        self.addCleanup(game.close)
        self.assertTrue(self.ended.get(timeout=3))
        self.assertEqual(_recv_exact(game, 1), b"", "the game's connection is closed")

    def test_stop_is_quiet(self):
        bridge = self._bridge()
        bridge.start()
        bridge.stop()
        bridge.stop()
        with self.assertRaises(queue.Empty):
            self.ended.get(timeout=1.0)

    def test_stop_before_start_and_a_failing_listener(self):
        bridge = self._bridge()
        bridge.stop()
        self.assertIsNone(bridge._accept())

        class _Broken:
            def accept(self):
                raise OSError("closed")

            def close(self):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

        other = self._bridge()
        other._listener = _Broken()
        self.assertIsNone(other._accept())

    def test_stopped_while_joining_the_session(self):
        made = []

        class _Bridge:
            def __init__(self, a, b, on_end=None):
                self.sockets = (a, b)
                made.append(self)

            def stop(self):
                for sock in self.sockets:
                    sock.close()

            def start(self):  # pragma: no cover - stopped before it starts
                raise AssertionError("started after stop")

        holder = {}

        def join(address, session_id):
            holder["bridge"].stop()
            return netplay_relay.relay_join(address, session_id)

        bridge = self._bridge(join=join, bridge=_Bridge)
        holder["bridge"] = bridge
        port = bridge.start()
        game = socket.create_connection(("127.0.0.1", port), timeout=3)
        self.addCleanup(game.close)
        self.assertEqual(_recv_exact(game, 1), b"", "closed, not bridged")
        self.assertEqual(len(made), 1)
        with self.assertRaises(queue.Empty):
            self.ended.get(timeout=0.3)


class EndToEndTests(unittest.TestCase):
    """Host and joiner through one fake relay, as the coordinator wires them.

    The host: a ``RelaySession`` whose links go to a real ``CheckServer``
    until the check passes, then the next one is bridged to a stand-in for
    the host's RetroArch on loopback. The joiner: ``check_over`` on its own
    link, then a ``LocalBridge`` its stand-in RetroArch connects to.
    """

    def test_a_game_over_the_relay(self):
        relay = FakeRelay()
        self.addCleanup(relay.close)
        retroarch_host = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(retroarch_host.close)
        offer = {
            "game": {"title": "Super Game", "console": "SFC", "sha256": "ab" * 32, "size": 4},
            "core": {"filename": "snes9x_libretro.so", "name": "Snes9x", "version": "1.62"},
            "nick": "host-pc",
        }
        server = CheckServer(offer, "K7MQ2P", lambda status, nick: None, lambda nick: 55435)
        bridges = []

        def on_link(sock):
            if not server.started:
                threading.Thread(target=server.serve_connection, args=(sock,), daemon=True).start()
            elif not bridges:
                local = socket.create_connection(retroarch_host.getsockname()[:2], timeout=3)
                bridges.append(netplay_relay.Bridge(sock, local))
                bridges[0].start()
            else:
                sock.close()

        session = RelaySession(relay.address, on_link)
        self.addCleanup(session.close)
        session.open()
        invite = encode_invite("madrid", session.session_id, "K7MQ2P")
        self.addCleanup(lambda: [bridge.stop() for bridge in bridges])

        # The joiner, from the invite alone.
        region, session_id, code = read_invite(invite)
        self.assertEqual(region, "madrid")
        joiner = netplay_relay.relay_join(relay.address, session_id)
        got, _port = check_over(joiner, code, lambda _offer: READY, nick="joiner-pc", closed=UNREACHABLE)
        self.assertEqual(got, offer)
        local = LocalBridge(relay.address, session_id)
        self.addCleanup(local.stop)
        port = local.start()
        retroarch_client = socket.create_connection(("127.0.0.1", port), timeout=3)
        self.addCleanup(retroarch_client.close)
        host_side, _ = retroarch_host.accept()
        self.addCleanup(host_side.close)
        retroarch_client.sendall(b"client header")
        self.assertEqual(_recv_exact(host_side, 13), b"client header")
        host_side.sendall(b"savestate")
        self.assertEqual(_recv_exact(retroarch_client, 9), b"savestate")

        # The invite works once: a second joiner is turned away.
        late = netplay_relay.relay_join(relay.address, session_id)
        self.addCleanup(late.close)
        with self.assertRaises(CheckError) as caught:
            check_over(late, code, lambda _offer: READY, closed=UNREACHABLE)
        self.assertEqual(caught.exception.code, UNREACHABLE)


if __name__ == "__main__":
    unittest.main()
