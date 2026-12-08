"""Playing together through a relay, against a fake relay on loopback (issue 1210)."""

import queue
import socket
import threading
import time
import unittest
from unittest import mock

from tests.fake_relay import FakeRelay

from openemux.core import netplay_relay
from openemux.core.netplay_check import (
    PROTOCOL_ERROR,
    READY,
    UNREACHABLE,
    CheckError,
    CheckServer,
    check_over,
)
from openemux.core.netplay_relay import (
    Bridge,
    InviteError,
    RelayError,
    RelaySession,
    decode_invite,
    encode_invite,
    relay_join,
    relay_link,
)

SID = bytes(range(1, 13))
OFFER = {
    "game": {"title": "Super Game", "console": "SFC", "sha256": "ab" * 32, "size": 4},
    "core": {"filename": "snes9x_libretro.so", "name": "Snes9x", "version": "1.62"},
    "nick": "living-room-pc",
}


def _recv_exact(sock, size, timeout=3.0):
    sock.settimeout(timeout)
    data = b""
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            break
        data += chunk
    return data


def _send_quietly(sock, data):
    try:
        sock.sendall(data)
    except OSError:
        pass


def _wait(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


class _Relay:
    """A ``FakeRelay`` and a ``RelaySession`` on it, both closed after the test."""

    def __init__(self, case, **kwargs):
        self.relay = FakeRelay()
        case.addCleanup(self.relay.close)
        self.links = queue.Queue()
        self.closed = queue.Queue()
        self.session = RelaySession(self.relay.address, self.links.put, self.closed.put, **kwargs)
        case.addCleanup(self.session.close)

    def open(self):
        return self.session.open()

    def link(self, timeout=3.0):
        sock = self.links.get(timeout=timeout)
        return sock


class SessionTests(unittest.TestCase):
    def test_a_session_and_a_joiner_talking_both_ways(self):
        relay = _Relay(self)
        session_id = relay.open()
        self.assertIn(session_id, relay.relay.owners)
        self.assertTrue(relay.session.is_open)
        joiner = relay_join(relay.relay.address, session_id)
        self.addCleanup(joiner.close)
        host = relay.link()
        self.addCleanup(host.close)
        joiner.sendall(b"hello host")
        self.assertEqual(_recv_exact(host, 10), b"hello host")
        host.sendall(b"hi")
        self.assertEqual(_recv_exact(joiner, 2), b"hi")

    def test_pings_are_answered(self):
        relay = _Relay(self)
        session_id = relay.open()
        relay.relay.ping(session_id)
        relay.relay.ping(session_id)
        self.assertTrue(relay.relay.wait_for(lambda: relay.relay.pongs[session_id] == 2))
        self.assertEqual(relay.relay.from_owner[session_id], b"", "nothing but pongs")

    def test_an_address_answer_is_read_past(self):
        relay = _Relay(self)
        session_id = relay.open()
        relay.relay.send_raw(session_id, b"RATA" + bytes(12) + bytes(16))
        joiner = relay_join(relay.relay.address, session_id)
        self.addCleanup(joiner.close)
        host = relay.link()
        self.addCleanup(host.close)
        host.sendall(b"x")
        self.assertEqual(_recv_exact(joiner, 1), b"x")

    def test_close_ends_the_session_quietly(self):
        relay = _Relay(self)
        session_id = relay.open()
        relay.session.close()
        relay.session.join(3)
        self.assertFalse(relay.session.is_open)
        self.assertTrue(relay.relay.wait_for(lambda: session_id not in relay.relay.owners))
        self.assertTrue(relay.closed.empty(), "on_closed is for the relay dropping it")
        relay.session.close()  # twice is fine

    def test_the_relay_dropping_the_session(self):
        relay = _Relay(self)
        session_id = relay.open()
        relay.relay.drop(session_id)
        self.assertEqual(relay.closed.get(timeout=3), "the relay closed the session")
        relay.session.join(3)
        self.assertFalse(relay.session.is_open)

    def test_something_unknown_from_the_relay(self):
        relay = _Relay(self)
        session_id = relay.open()
        relay.relay.send_raw(session_id, b"WHAT")
        self.assertIn("unknown", relay.closed.get(timeout=3))

    def test_without_on_closed(self):
        relay = FakeRelay()
        self.addCleanup(relay.close)
        session = RelaySession(relay.address, lambda sock: sock.close())
        session_id = session.open()
        relay.drop(session_id)
        session.join(3)
        self.assertFalse(session.is_open)

    def test_a_joiner_whose_link_fails_is_skipped(self):
        relay = FakeRelay()
        self.addCleanup(relay.close)
        calls = []

        def _connect(address, timeout):
            calls.append(address)
            if len(calls) == 2:
                raise OSError("refused")
            return socket.create_connection(address, timeout=timeout)

        links = queue.Queue()
        session = RelaySession(relay.address, links.put, connect=_connect)
        self.addCleanup(session.close)
        session_id = session.open()
        first = relay_join(relay.address, session_id)
        self.addCleanup(first.close)
        second = relay_join(relay.address, session_id)
        self.addCleanup(second.close)
        linked = links.get(timeout=3)
        self.addCleanup(linked.close)
        self.assertTrue(session.is_open, "a failed link does not end the session")
        self.assertEqual(len(calls), 3)

    def test_a_joiner_on_link_raises_on_is_skipped(self):
        relay = FakeRelay()
        self.addCleanup(relay.close)
        links = queue.Queue()
        calls = []

        def _on_link(sock):
            calls.append(sock)
            if len(calls) == 1:
                links.put(None)
                raise RuntimeError("the dialog is gone")
            links.put(sock)

        session = RelaySession(relay.address, _on_link)
        self.addCleanup(session.close)
        session_id = session.open()
        # Capture from before the join: the session can link the joiner, log
        # the failed hand-over and close it before relay_join() even returns.
        with self.assertLogs("openemux.core.netplay_relay", "ERROR"):
            first = relay_join(relay.address, session_id)
            self.addCleanup(first.close)
            self.assertIsNone(links.get(timeout=3))
            self.assertEqual(_recv_exact(first, 1), b"", "the joiner's link is closed")
        second = relay_join(relay.address, session_id)
        self.addCleanup(second.close)
        linked = links.get(timeout=3)
        self.addCleanup(linked.close)
        self.assertTrue(session.is_open, "a failed hand-over does not end the session")

    def test_join_before_open(self):
        session = RelaySession(("127.0.0.1", 9), lambda sock: None)
        session.join(0)
        self.assertFalse(session.is_open)
        self.assertIsNone(session.session_id)


class OpenFailureTests(unittest.TestCase):
    def _server(self, answer):
        listener = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(listener.close)

        def _serve():
            conn, _addr = listener.accept()
            with conn:
                conn.recv(16)
                answer(conn)

        threading.Thread(target=_serve, daemon=True).start()
        return listener.getsockname()

    def test_nobody_there(self):
        listener = socket.create_server(("127.0.0.1", 0))
        address = listener.getsockname()
        listener.close()
        with self.assertRaises(RelayError):
            RelaySession(address, lambda sock: None).open()

    def test_a_relay_that_hangs_up(self):
        address = self._server(lambda conn: None)
        with self.assertRaises(RelayError):
            RelaySession(address, lambda sock: None).open()

    def test_a_relay_that_answers_something_else(self):
        address = self._server(lambda conn: conn.sendall(b"RATL" + SID))
        with self.assertRaises(RelayError):
            RelaySession(address, lambda sock: None).open()

    def test_a_relay_that_answers_no_id(self):
        address = self._server(lambda conn: conn.sendall(b"RATS" + bytes(12)))
        with self.assertRaises(RelayError):
            RelaySession(address, lambda sock: None).open()

    def test_a_relay_that_never_answers(self):
        done = threading.Event()
        self.addCleanup(done.set)
        address = self._server(lambda conn: done.wait(5))
        with self.assertRaises(RelayError):
            RelaySession(address, lambda sock: None, timeout=0.2).open()

    def test_a_relay_that_hangs_up_on_the_first_message(self):
        sock = mock.Mock()
        sock.sendall.side_effect = OSError("reset")
        with self.assertRaises(RelayError):
            relay_join(("127.0.0.1", 1), SID, connect=lambda address, timeout: sock)
        sock.close.assert_called_once()


class ControlLoopTests(unittest.TestCase):
    """The control loop's endings, on a scripted socket."""

    class _Sock:
        def __init__(self, chunks, send_error=None):
            self.chunks = list(chunks)
            self.send_error = send_error

        def recv(self, size):
            item = self.chunks.pop(0) if self.chunks else b""
            if isinstance(item, BaseException):
                raise item
            return item

        def sendall(self, data):
            if self.send_error:
                raise self.send_error

    def _serve(self, chunks, send_error=None):
        session = RelaySession(("127.0.0.1", 1), lambda sock: None)
        reader = netplay_relay._Reader(self._Sock(chunks, send_error), threading.Event())
        return session._serve(reader)

    def test_a_ping_that_cannot_be_answered(self):
        self.assertEqual(self._serve([b"RATP"], OSError("gone")), "the relay closed the session")

    def test_a_link_cut_short(self):
        self.assertEqual(self._serve([b"RATL", b"abc"]), "the relay closed the session")

    def test_an_address_cut_short(self):
        self.assertEqual(self._serve([b"RATA"]), "the relay closed the session")

    def test_a_read_error_and_a_timeout(self):
        self.assertEqual(self._serve([socket.timeout(), OSError("bad fd")]), "the relay closed the session")

    def test_a_stopped_reader_reads_nothing(self):
        stopped = threading.Event()
        stopped.set()
        self.assertIsNone(netplay_relay._Reader(self._Sock([b"RATP"]), stopped).read(4))


class ConnectionTests(unittest.TestCase):
    def test_a_joiner_naming_a_gone_session_is_closed(self):
        relay = FakeRelay()
        self.addCleanup(relay.close)
        sock = relay_join(relay.address, SID)
        self.addCleanup(sock.close)
        self.assertEqual(_recv_exact(sock, 1), b"")

    def test_a_link_naming_nobody_is_closed(self):
        relay = FakeRelay()
        self.addCleanup(relay.close)
        sock = relay_link(relay.address, SID)
        self.addCleanup(sock.close)
        self.assertEqual(_recv_exact(sock, 1), b"")

    def test_ids_are_twelve_bytes_not_all_zero(self):
        for bad in (b"", bytes(12), b"x" * 11, b"x" * 13, "x" * 12, None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                relay_join(("127.0.0.1", 1), bad, connect=self.fail)
        with self.assertRaises(ValueError):
            relay_link(("127.0.0.1", 1), bytes(12), connect=self.fail)

    def test_an_unreachable_relay(self):
        def _refuse(address, timeout):
            raise OSError("refused")

        with self.assertRaises(RelayError) as caught:
            relay_join(("192.0.2.1", 55435), SID, connect=_refuse)
        self.assertIn("192.0.2.1:55435", str(caught.exception))


class BridgeTests(unittest.TestCase):
    def _pair(self):
        a, a_far = socket.socketpair()
        b, b_far = socket.socketpair()
        for sock in (a_far, b_far):
            self.addCleanup(sock.close)
        return a, a_far, b, b_far

    def test_bytes_go_both_ways_and_are_counted(self):
        a, a_far, b, b_far = self._pair()
        ended = threading.Event()
        bridge = Bridge(a, b, on_end=ended.set)
        bridge.start()
        a_far.sendall(b"input 1")
        self.assertEqual(_recv_exact(b_far, 7), b"input 1")
        b_far.sendall(b"state")
        self.assertEqual(_recv_exact(a_far, 5), b"state")
        self.assertTrue(bridge.is_running)
        a_far.close()
        self.assertTrue(ended.wait(3))
        bridge.join(3)
        self.assertFalse(bridge.is_running)
        self.assertEqual((bridge.sent, bridge.received), (7, 5))
        self.assertEqual(_recv_exact(b_far, 1), b"", "the other side is closed too")

    def test_stop_ends_it_quietly(self):
        a, _a_far, b, b_far = self._pair()
        ended = threading.Event()
        bridge = Bridge(a, b, on_end=ended.set)
        bridge.start()
        bridge.stop()
        bridge.join(3)
        self.assertFalse(bridge.is_running)
        self.assertFalse(ended.is_set())
        self.assertEqual(_recv_exact(b_far, 1), b"")

    def test_stop_ends_a_send_blocked_on_a_side_that_stopped_reading(self):
        a, a_far, b, _b_far = self._pair()
        bridge = Bridge(a, b)
        bridge.start()
        payload = b"x" * (1 << 20)
        threading.Thread(target=lambda: _send_quietly(a_far, payload), daemon=True).start()
        self.assertTrue(_wait(lambda: bridge.sent > 0))
        bridge.stop()
        bridge.join(3)
        self.assertFalse(bridge.is_running)
        bridge.stop()  # both sides already closed: nothing to shut down

    def test_a_side_that_fails(self):
        a, a_far, b, b_far = self._pair()
        b_far.close()
        a_far.sendall(b"x" * 10)  # before the bridge, which may close ``a`` as soon as it starts
        bridge = Bridge(a, b)
        bridge.start()
        bridge.join(3)
        self.assertFalse(bridge.is_running)

    def test_a_read_that_fails(self):
        a, b = mock.Mock(), mock.Mock()
        a.recv.side_effect = OSError("reset")
        bridge = Bridge(a, b)
        with mock.patch("selectors.DefaultSelector") as selector:
            key = mock.Mock(fileobj=a)
            selector.return_value.__enter__.return_value.select.return_value = [(key, 1)]
            bridge._copy()
        self.assertEqual(bridge.sent, 0)

    def test_join_before_start(self):
        bridge = Bridge(None, None)
        bridge.join(0)
        self.assertFalse(bridge.is_running)


class InviteTests(unittest.TestCase):
    def test_round_trip(self):
        invite = encode_invite("madrid", SID, "k7p4qx")
        self.assertTrue(invite.startswith("1-MADRID-K7P-4QX-"))
        self.assertEqual(len(invite.split("-")), 9)
        self.assertEqual(decode_invite(invite), ("madrid", SID, "K7P4QX"))

    def test_every_id_survives(self):
        for session_id in (b"\xff" * 12, b"\x00" * 11 + b"\x01", bytes(range(200, 212))):
            with self.subTest(session_id=session_id):
                invite = encode_invite("nyc", session_id, "222222")
                self.assertEqual(decode_invite(invite)[1], session_id)

    def test_case_spaces_and_dashes_do_not_matter(self):
        invite = encode_invite("NYC", SID, "K7P4QX")
        messy = " " + invite.lower().replace("-", " ") + "\n"
        self.assertEqual(decode_invite(messy), ("nyc", SID, "K7P4QX"))
        self.assertEqual(decode_invite(invite.replace("-", "")), ("nyc", SID, "K7P4QX"))

    def test_letters_that_look_like_digits(self):
        invite = encode_invite("x", SID, "K7P4QX")
        session = invite.replace("-", "")[-20:]
        swapped = session.replace("0", "O").replace("1", "l")
        self.assertNotEqual(session, swapped)
        self.assertEqual(decode_invite(invite.replace("-", "")[:-20] + swapped)[1], SID)

    def test_a_newer_invite_is_named(self):
        invite = encode_invite("nyc", SID, "K7P4QX")
        with self.assertRaises(InviteError) as caught:
            decode_invite("2" + invite[1:])
        self.assertEqual(caught.exception.reason, "version")

    def test_what_is_not_an_invite(self):
        good = encode_invite("nyc", SID, "K7P4QX").replace("-", "")
        bad = [
            "", None, "192.168.1.20", "K7P-4QX", "1-NYC", "X" + good[1:],
            good[:-1], good + "!", "1é" + good[2:],
            "1" + "A" * 13 + good[-26:],  # a relay name too long
            good[:-26] + "K7P4Q0" + good[-20:],  # not the code's alphabet
            good[:-20] + "Z" * 20,  # more than 96 bits
            good[:-20] + "0" * 20,  # no session
            good[:-20] + "U" * 20,  # not base32
            "1" + good[-26:],  # no relay name
        ]
        for text in bad:
            with self.subTest(text=text), self.assertRaises(InviteError) as caught:
                decode_invite(text)
            self.assertEqual(caught.exception.reason, "invalid")

    def test_encode_refuses_what_it_cannot_carry(self):
        for relay, session_id, code in (
            ("", SID, "K7P4QX"), ("mad rid", SID, "K7P4QX"), ("a" * 13, SID, "K7P4QX"),
            ("nyc", bytes(12), "K7P4QX"), ("nyc", SID, "K7P4Q"), ("nyc", SID, "K7P4Q0"),
        ):
            with self.subTest(relay=relay, code=code), self.assertRaises(ValueError):
                encode_invite(relay, session_id, code)


class CheckOverRelayTests(unittest.TestCase):
    """The pre-connect check of issue 1075, carried by a relay link."""

    def test_the_check_and_the_game_through_one_session(self):
        relay = _Relay(self)
        session_id = relay.open()
        started = []
        server = CheckServer(OFFER, "K7MQ2P", lambda status, nick: None,
                             lambda nick: started.append(nick) or 55435)
        threading.Thread(target=lambda: server.serve_connection(relay.link()), daemon=True).start()
        joiner = relay_join(relay.relay.address, session_id)
        offer, port = check_over(joiner, "k7m-q2p", lambda offer: READY, nick="Ana", closed=UNREACHABLE)
        self.assertEqual((offer, port), (OFFER, 55435))
        self.assertEqual(started, ["Ana"])
        self.assertTrue(server.started)

        # The game's own connection: a second link, bridged to the "RetroArch" side.
        game_host, retroarch = socket.socketpair()
        self.addCleanup(retroarch.close)
        game_joiner = relay_join(relay.relay.address, session_id)
        self.addCleanup(game_joiner.close)
        bridge = Bridge(relay.link(), game_host)
        bridge.start()
        self.addCleanup(bridge.stop)
        game_joiner.sendall(b"netplay")
        self.assertEqual(_recv_exact(retroarch, 7), b"netplay")

    def test_a_gone_session_is_unreachable(self):
        relay = FakeRelay()
        self.addCleanup(relay.close)
        joiner = relay_join(relay.address, SID)
        with self.assertRaises(CheckError) as caught:
            check_over(joiner, "K7MQ2P", lambda offer: READY, closed=UNREACHABLE)
        self.assertEqual(caught.exception.code, UNREACHABLE)

    def test_a_host_hanging_up_after_hello_is_still_a_protocol_error(self):
        host, joiner = socket.socketpair()

        def _host():
            host.sendall(b'{"hello": 2, "nonce": "ab"}\n')
            host.recv(4096)
            host.close()

        threading.Thread(target=_host, daemon=True).start()
        with self.assertRaises(CheckError) as caught:
            check_over(joiner, "K7MQ2P", lambda offer: READY, closed=UNREACHABLE)
        self.assertEqual(caught.exception.code, PROTOCOL_ERROR)

    def test_the_wrong_code_count_is_shared(self):
        server = CheckServer(OFFER, "K7MQ2P", lambda status, nick: None, lambda nick: 55435)
        server.failed_proofs = 20
        host, joiner = socket.socketpair()
        threading.Thread(target=lambda: server.serve_connection(host), daemon=True).start()
        with self.assertRaises(CheckError) as caught:
            check_over(joiner, "K7MQ2P", lambda offer: READY)
        self.assertEqual(caught.exception.code, "wrong_code")
        another, far = socket.socketpair()
        self.addCleanup(far.close)
        self.assertFalse(server.serve_connection(another))

    def test_nobody_is_served_once_the_game_started_or_the_server_stopped(self):
        for started, stopped in ((True, False), (False, True)):
            with self.subTest(started=started, stopped=stopped):
                hosts = []
                server = CheckServer(OFFER, "K7MQ2P", lambda status, nick: None,
                                     lambda nick, hosts=hosts: hosts.append(nick) or 55435)
                server.started = started
                if stopped:
                    server.stop()
                host, joiner = socket.socketpair()
                self.addCleanup(joiner.close)
                self.assertEqual(server.serve_connection(host), started)
                self.assertEqual(_recv_exact(joiner, 1), b"", "closed without an answer")
                self.assertEqual(hosts, [])


if __name__ == "__main__":
    unittest.main()
