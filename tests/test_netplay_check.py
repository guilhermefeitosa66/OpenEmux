"""The check before two players connect, over real loopback sockets (issue 1075)."""

import json
import socket
import threading
import unittest
from unittest import mock

from openemux.core import netplay, netplay_check
from openemux.core.platform import CORE_SUFFIX
from openemux.core.netplay_check import (
    CORE_MISSING,
    CORE_VERSION,
    OTHER_GAME,
    PROTOCOL,
    HOST_FAILED,
    PROTOCOL_ERROR,
    READY,
    UNREACHABLE,
    WRONG_CODE,
    CheckError,
    CheckServer,
    check_host,
    judge_offer,
    proof_for,
    wait_listening,
)

SHA = "ab" * 32
OFFER = {
    "game": {"title": "Super Game", "console": "SFC", "sha256": SHA, "size": 4},
    "core": {"filename": "snes9x_libretro.so", "name": "Snes9x", "version": "1.62"},
    "nick": "living-room-pc",
}


def _json_loads_raises(exc):
    """Make only this module's ``json.loads`` raise ``exc``.

    Patching the stdlib module itself would break every ``json.loads`` in
    the process, other threads included, while the patch is on.
    """
    return mock.patch.object(netplay_check, "json", mock.Mock(wraps=json, loads=mock.Mock(side_effect=exc)))


class _Server:
    """A ``CheckServer`` on an ephemeral loopback port, stopped after the test."""

    def __init__(self, case, start_host=lambda nick: 55435, code="K7MQ2P"):
        self.joiners = []
        self.started_for = []

        def _start(nick):
            self.started_for.append(nick)
            return start_host(nick)

        self.server = CheckServer(
            OFFER, code, lambda status, nick: self.joiners.append((status, nick)), _start, port=0,
            listen=lambda port: socket.create_server(("127.0.0.1", port)),
        )
        self.server.start()
        case.addCleanup(self.server.stop)
        self.port = self.server._sock.getsockname()[1]


class ExchangeTests(unittest.TestCase):
    def test_a_joiner_with_the_right_code_and_the_same_game(self):
        host = _Server(self)
        seen = []

        def _judge(offer):
            seen.append(offer)
            return READY

        offer, port = check_host("127.0.0.1", "k7m q2p", _judge, port=host.port, nick="Ana")
        self.assertEqual(offer, OFFER)
        self.assertEqual(port, 55435)
        self.assertEqual(seen, [OFFER])
        self.assertEqual(host.joiners, [(READY, "Ana")])
        self.assertEqual(host.started_for, ["Ana"])
        host.server._thread.join(2)
        self.assertFalse(host.server._thread.is_alive(), "nobody else joins a started session")

    def test_a_wrong_code_learns_nothing_about_the_game(self):
        host = _Server(self)
        with self.assertRaises(CheckError) as caught:
            check_host("127.0.0.1", "AAAAAA", lambda offer: self.fail("judged"), port=host.port)
        self.assertEqual(caught.exception.code, WRONG_CODE)
        self.assertEqual(host.joiners, [])
        self.assertEqual(host.server.failed_proofs, 1)

    def _send_raw(self, port, line):
        """Anyone on the network: read the hello, send ``line``, return the reply."""
        with socket.create_connection(("127.0.0.1", port), timeout=2) as sock:
            reader = sock.makefile("rb")
            reader.readline()
            sock.sendall(line)
            return reader.readline()

    def test_a_malformed_line_does_not_stop_the_host(self):
        # Issue 1314: a non-ASCII proof made compare_digest raise, and deep
        # nesting made json.loads raise RecursionError before Python 3.13;
        # either one killed the listener, and the real joiner got "unreachable".
        host = _Server(self)
        reply = self._send_raw(host.port, '{"proof": "\u00e9"}\n'.encode())
        self.assertEqual(json.loads(reply), {"error": WRONG_CODE})
        with _json_loads_raises(RecursionError):
            self.assertEqual(self._send_raw(host.port, b"[[[[\n"), b"")
        self.assertTrue(host.server._thread.is_alive())
        _offer, port = check_host("127.0.0.1", "K7MQ2P", lambda offer: READY, port=host.port, nick="Ana")
        self.assertEqual(port, 55435)
        self.assertEqual(host.started_for, ["Ana"])
        self.assertEqual(host.server.failed_proofs, 1)

    def test_a_host_game_that_raises_is_a_host_failure(self):
        # Issue 1314: the joiner hears "host_failed", not a bare hang-up,
        # and the host waits for the next one.
        calls = []

        def _start(nick):
            calls.append(nick)
            if len(calls) == 1:
                raise RuntimeError("boom")
            return 55435

        host = _Server(self, start_host=_start)
        with self.assertLogs("openemux.core.netplay_check", "ERROR") as logs, \
                self.assertRaises(CheckError) as caught:
            check_host("127.0.0.1", "K7MQ2P", lambda offer: READY, port=host.port, nick="Ana")
        self.assertEqual(caught.exception.code, HOST_FAILED)
        self.assertIn("the host's game did not start", logs.output[0])
        _offer, port = check_host("127.0.0.1", "K7MQ2P", lambda offer: READY, port=host.port, nick="Bob")
        self.assertEqual(port, 55435)
        self.assertEqual(host.started_for, ["Ana", "Bob"])

    def test_a_joiner_that_breaks_the_check_is_logged_and_the_host_waits(self):
        # A bug no test has found yet must not stop the server either.
        host = _Server(self)
        on_joiner = host.server.on_joiner
        host.server.on_joiner = mock.Mock(side_effect=[RuntimeError("boom"), None])
        with self.assertLogs("openemux.core.netplay_check", "ERROR") as logs, self.assertRaises(CheckError):
            check_host("127.0.0.1", "K7MQ2P", lambda offer: READY, port=host.port, nick="Ana")
        self.assertIn("a joiner broke the check", logs.output[0])
        host.server.on_joiner = on_joiner
        _offer, port = check_host("127.0.0.1", "K7MQ2P", lambda offer: READY, port=host.port, nick="Bob")
        self.assertEqual(port, 55435)
        self.assertEqual(host.started_for, ["Bob"])

    def test_too_many_wrong_codes_close_the_door(self):
        host = _Server(self)
        host.server.failed_proofs = netplay_check.MAX_FAILED_PROOFS
        with self.assertRaises(CheckError) as caught:
            check_host("127.0.0.1", "K7MQ2P", lambda offer: READY, port=host.port)
        self.assertEqual(caught.exception.code, WRONG_CODE)

    def test_a_joiner_without_the_game_is_reported_and_the_host_waits(self):
        host = _Server(self)
        with self.assertRaises(CheckError) as caught:
            check_host("127.0.0.1", "K7MQ2P", lambda offer: netplay.DIFFERENT_GAME, port=host.port, nick="Ana")
        self.assertEqual(caught.exception.code, netplay.DIFFERENT_GAME)
        offer, _port = check_host("127.0.0.1", "K7MQ2P", lambda offer: READY, port=host.port, nick="Bob")
        self.assertEqual(host.joiners, [(netplay.DIFFERENT_GAME, "Ana"), (READY, "Bob")])
        self.assertEqual(host.started_for, ["Bob"])

    def test_the_host_game_not_starting(self):
        host = _Server(self, start_host=lambda nick: None)
        with self.assertRaises(CheckError) as caught:
            check_host("127.0.0.1", "K7MQ2P", lambda offer: READY, port=host.port)
        self.assertEqual(caught.exception.code, HOST_FAILED)

    def test_nobody_listening(self):
        probe = socket.create_server(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()
        with self.assertRaises(CheckError) as caught:
            check_host("127.0.0.1", "K7MQ2P", lambda offer: READY, port=port)
        self.assertEqual(caught.exception.code, UNREACHABLE)

    def test_a_port_already_taken(self):
        host = _Server(self)
        twin = CheckServer(OFFER, "C", None, None, port=host.port,
                           listen=lambda port: socket.create_server(("127.0.0.1", port)))
        with self.assertRaises(OSError):
            twin.start()

    def test_stop_twice_and_before_start(self):
        server = CheckServer(OFFER, "C", None, None)
        server.stop()
        host = _Server(self)
        host.server.stop()
        host.server.stop()
        host.server._thread.join(2)
        self.assertFalse(host.server._thread.is_alive())

    def test_the_real_listener_is_dual_stack(self):
        listener = netplay_check._listen(0)
        self.addCleanup(listener.close)
        self.assertIn(listener.family, (socket.AF_INET, socket.AF_INET6))


class _FakeHost:
    """A scripted host on the other end of a socket pair."""

    def __init__(self, case, script):
        self.joiner, self.host = socket.socketpair()
        case.addCleanup(self.joiner.close)
        case.addCleanup(self.host.close)
        self.received = []
        self.thread = threading.Thread(target=self._run, args=(script,), daemon=True)
        self.thread.start()

    def _run(self, script):
        reader = netplay_check._Line(self.host)
        for step in script:
            if step == "read":
                try:
                    self.received.append(reader.receive())
                except (CheckError, OSError):
                    return
            elif step == "close":
                self.host.close()
                return
            elif isinstance(step, bytes):
                self.host.sendall(step)
            else:
                self.host.sendall(json.dumps(step).encode() + b"\n")

    def connect(self, _address, timeout=None):
        return self.joiner


class JoinerSideTests(unittest.TestCase):
    def _check(self, script, judge=lambda offer: READY):
        fake = _FakeHost(self, script)
        return check_host("h", "K7MQ2P", judge, connect=fake.connect)

    def _code(self, script, judge=lambda offer: READY):
        with self.assertRaises(CheckError) as caught:
            self._check(script, judge)
        return caught.exception.code

    def test_a_host_that_refuses_at_hello(self):
        self.assertEqual(self._code([{"error": WRONG_CODE}]), WRONG_CODE)

    def test_a_hello_of_another_protocol(self):
        # 1 is an OpenEmux from before issue 1105, whose host still sets a
        # RetroArch password: refused, never the emulator's prompt.
        self.assertEqual(self._code([{"hello": 1, "nonce": "n"}]), PROTOCOL_ERROR)
        self.assertEqual(self._code([{"hello": PROTOCOL + 1, "nonce": "n"}]), PROTOCOL_ERROR)
        self.assertEqual(self._code([{"hello": PROTOCOL}]), PROTOCOL_ERROR)

    def test_a_host_of_another_protocol_is_told_why(self):
        # Issue 1284: a newer host shows "update both" instead of waiting.
        fake = _FakeHost(self, [{"hello": PROTOCOL + 1, "nonce": "n"}, "read"])
        with self.assertRaises(CheckError) as caught:
            check_host("h", "K7MQ2P", lambda offer: READY, connect=fake.connect)
        fake.thread.join(2)
        self.assertEqual(caught.exception.code, PROTOCOL_ERROR)
        self.assertEqual(fake.received, [{"error": netplay_check.PROTOCOL_MISMATCH, "protocol": PROTOCOL}])

    def test_telling_the_host_is_best_effort(self):
        line = mock.Mock()
        line.send.side_effect = OSError("gone")
        netplay_check._tell_other_protocol(line)
        line.send.assert_called_once()

    def test_not_json_or_not_an_object(self):
        self.assertEqual(self._code([b"\xff\xfe\n"]), PROTOCOL_ERROR)
        self.assertEqual(self._code([b"[1, 2]\n"]), PROTOCOL_ERROR)
        self.assertEqual(self._code([b"{nope\n"]), PROTOCOL_ERROR)

    def test_json_nested_too_deep(self):
        # Issue 1314: RecursionError before Python 3.13, ValueError after.
        self.assertEqual(self._code([b"[" * 5000 + b"\n"]), PROTOCOL_ERROR)
        with _json_loads_raises(RecursionError):
            self.assertEqual(self._code([b"[[[[\n"]), PROTOCOL_ERROR)

    def test_a_line_too_long(self):
        self.assertEqual(self._code([b"x" * (netplay_check.MAX_LINE + 4096)]), PROTOCOL_ERROR)
        self.assertEqual(self._code([b"x" * (netplay_check.MAX_LINE + 10) + b"\n"]), PROTOCOL_ERROR)

    def test_the_host_hanging_up(self):
        self.assertEqual(self._code(["close"]), PROTOCOL_ERROR)

    def test_an_offer_that_is_not_one(self):
        hello = {"hello": PROTOCOL, "nonce": "n"}
        bad = [
            "nope",
            {"game": [], "core": {}},
            {"game": {"sha256": "x"}, "core": {}},
            {"game": {"sha256": "zz" * 32}, "core": {}},
            {"game": {"sha256": SHA, "size": -1}, "core": {}},
            {"game": {"sha256": SHA, "size": True}, "core": {}},
            {"game": {"sha256": SHA, "size": 4, "console": 1}, "core": {"filename": "x"}},
            {"game": {"sha256": SHA, "size": 4, "console": "SFC"}, "core": {"filename": "x", "name": 3}},
            {"game": {"sha256": SHA, "size": 4, "console": "SFC", "title": 3}, "core": {"filename": "x"}},
        ]
        for offer in bad:
            self.assertEqual(self._code([hello, "read", {"offer": offer}]), PROTOCOL_ERROR, offer)

    def test_a_wrong_code_after_the_proof(self):
        self.assertEqual(self._code([{"hello": PROTOCOL, "nonce": "n"}, "read", {"error": WRONG_CODE}]), WRONG_CODE)

    def test_the_go_and_what_else_can_come(self):
        start = [{"hello": PROTOCOL, "nonce": "n"}, "read", {"offer": OFFER}, "read"]
        self.assertEqual(self._check(start + [{"go": 55435}]), (OFFER, 55435))
        for final in ({"go": 0}, {"go": True}, {"go": "55435"}, {"error": "other"}):
            self.assertEqual(self._code(start + [final]), PROTOCOL_ERROR, final)
        self.assertEqual(self._code(start + [{"error": HOST_FAILED}]), HOST_FAILED)

    def test_the_proof_is_keyed_by_the_code(self):
        fake = _FakeHost(self, [{"hello": PROTOCOL, "nonce": "abc"}, "read", {"offer": OFFER}, "read", {"go": 1}])
        check_host("h", "k7m-q2p", lambda offer: READY, connect=fake.connect, nick="Ana")
        fake.thread.join(2)
        self.assertEqual(fake.received[0], {"proof": proof_for("K7MQ2P", "abc")})
        self.assertEqual(fake.received[1], {"status": READY, "nick": "Ana"})

    def test_a_host_going_quiet_is_unreachable(self):
        def _connect(_address, timeout=None):
            sock = mock.Mock()
            sock.recv.side_effect = socket.timeout("quiet")
            sock.__enter__ = lambda self: self
            sock.__exit__ = lambda self, *args: None
            return sock

        with self.assertRaises(CheckError) as caught:
            check_host("h", "C", lambda offer: READY, connect=_connect)
        self.assertEqual(caught.exception.code, UNREACHABLE)


class ServerSideTests(unittest.TestCase):
    """``CheckServer.handle`` against a scripted joiner."""

    def _handle(self, script, start_host=lambda nick: 55435):
        joiner_end, host_end = socket.socketpair()
        self.addCleanup(joiner_end.close)
        self.addCleanup(host_end.close)
        joiners = []
        server = CheckServer(OFFER, "K7MQ2P", lambda s, n: joiners.append((s, n)), start_host,
                             nonce=lambda: "abc")
        self.server = server
        reader = netplay_check._Line(joiner_end)
        replies = []

        def _joiner():
            for step in script:
                try:
                    if step == "read":
                        replies.append(reader.receive())
                    else:
                        reader.send(step)
                except (CheckError, OSError):
                    return

        thread = threading.Thread(target=_joiner, daemon=True)
        thread.start()
        host_end.settimeout(2)
        error = None
        try:
            server.handle(netplay_check._Line(host_end))
        except CheckError as exc:
            error = exc.code
        thread.join(2)
        return replies, joiners, error

    def test_an_unknown_status_is_a_protocol_error(self):
        proof = {"proof": proof_for("K7MQ2P", "abc")}
        replies, joiners, error = self._handle(["read", proof, "read", {"status": "maybe"}])
        self.assertEqual(error, PROTOCOL_ERROR)
        self.assertEqual(joiners, [])
        self.assertEqual(replies[1], {"offer": OFFER})

    def test_a_joiner_of_another_protocol_is_no_wrong_code(self):
        # Issue 1284: a newer joiner says so; the Android app's earlier check
        # speaks first with {"t": "hello"}. Neither counts against the code.
        for answer in ({"error": netplay_check.PROTOCOL_MISMATCH, "protocol": PROTOCOL + 1},
                       {"t": "hello", "v": 1, "n": "ff"}):
            replies, joiners, error = self._handle(["read", answer])
            self.assertEqual(joiners, [(netplay_check.PROTOCOL_MISMATCH, "")], answer)
            self.assertEqual(replies, [{"hello": PROTOCOL, "nonce": "abc"}])
            self.assertIsNone(error)

    def test_another_version_is_reported_once(self):
        # It comes before the code: repeating it must not keep the dialog busy.
        joiners = []
        server = CheckServer(OFFER, "K7MQ2P", lambda s, n: joiners.append((s, n)), None, nonce=lambda: "abc")
        for _ in range(3):
            joiner_end, host_end = socket.socketpair()
            with joiner_end, host_end:
                joiner_end.sendall(b'{"t": "hello", "v": 1, "n": "ff"}\n')
                host_end.settimeout(2)
                server.handle(netplay_check._Line(host_end))
        self.assertEqual(joiners, [(netplay_check.PROTOCOL_MISMATCH, "")])
        self.assertEqual(server.failed_proofs, 0)

    def test_some_other_line_is_a_wrong_code(self):
        # Only the shapes the spec names count as another version.
        for answer in ({"t": "ping"}, {"t": "hello"}):
            replies, joiners, _error = self._handle(["read", answer, "read"])
            self.assertEqual(joiners, [], answer)
            self.assertEqual(replies[1], {"error": WRONG_CODE})

    def test_a_proof_of_another_shape_is_a_wrong_code(self):
        # Issue 1314: refused before the compare, and counted like any wrong code.
        right = proof_for("K7MQ2P", "abc")
        for proof in ("\u00e9", "\ud800", "\u00e9" * 64, right.upper(), right[:-1], right + "0",
                      "g" + right[1:], 123, [right], None):
            replies, joiners, error = self._handle(["read", {"proof": proof}, "read"])
            self.assertEqual(replies[1], {"error": WRONG_CODE}, proof)
            self.assertEqual(joiners, [], proof)
            self.assertIsNone(error, proof)
            self.assertEqual(self.server.failed_proofs, 1, proof)

    def test_an_answer_without_a_proof_is_still_a_wrong_code(self):
        replies, joiners, _error = self._handle(["read", {"error": "other"}, "read"])
        self.assertEqual(joiners, [])
        self.assertEqual(replies[1], {"error": WRONG_CODE})

    def test_a_nick_is_cleaned(self):
        proof = {"proof": proof_for("K7MQ2P", "abc")}
        _replies, joiners, _error = self._handle(["read", proof, "read", {"status": CORE_MISSING, "nick": "A\x00na"}])
        self.assertEqual(joiners, [(CORE_MISSING, "Ana")])

    def test_a_joiner_dropping_mid_check_is_only_logged(self):
        server = CheckServer(OFFER, "C", None, None, port=0,
                             listen=lambda port: socket.create_server(("127.0.0.1", port)))
        server.start()
        self.addCleanup(server.stop)
        port = server._sock.getsockname()[1]
        with socket.create_connection(("127.0.0.1", port)) as sock:
            sock.recv(4096)
        # Still serving: a correct joiner gets the wrong-code answer path.
        with self.assertRaises(CheckError):
            check_host("127.0.0.1", "WRONG1", lambda offer: READY, port=port)

    def test_an_idle_wait_keeps_listening(self):
        server = CheckServer(OFFER, "C", None, None)
        sock = mock.Mock()
        sock.accept.side_effect = [socket.timeout("idle"), OSError("closed")]
        server._sock = sock
        server._serve()
        self.assertEqual(sock.accept.call_count, 2)

    def test_a_closed_listener_ends_the_loop(self):
        server = CheckServer(OFFER, "C", None, None)
        sock = mock.Mock()
        sock.accept.side_effect = OSError("closed")
        server._sock = sock
        server._serve()
        server._sock = None
        server._serve()


class _Catalog:
    def __init__(self, installed=(f"snes9x_libretro{CORE_SUFFIX}",), identity=("Snes9x", "1.62")):
        self.installed = set(installed)
        self.identity = identity

    def is_installed(self, filename):
        return filename in self.installed

    def identity_for(self, _filename):
        return self.identity


class JudgingTests(unittest.TestCase):
    ROM = {"name": "Super Game", "path": "/roms/sg.sfc"}

    def _judge(self, catalog, found=(ROM, None), offer=OFFER):
        return judge_offer(offer, [], catalog, find=lambda *args: found)

    def test_the_same_game_and_core(self):
        self.assertEqual(self._judge(_Catalog()), (READY, self.ROM))

    def test_no_game(self):
        self.assertEqual(self._judge(_Catalog(), found=(None, netplay.MISSING_GAME)), (netplay.MISSING_GAME, None))

    def test_the_core_missing_or_not_allowed(self):
        self.assertEqual(self._judge(_Catalog(installed=()))[0], CORE_MISSING)
        other = dict(OFFER, core=dict(OFFER["core"], filename="bsnes_libretro.so"))
        self.assertEqual(self._judge(_Catalog(installed=("bsnes_libretro.so",)), offer=other)[0], CORE_MISSING)

    def test_another_version_or_name(self):
        self.assertEqual(self._judge(_Catalog(identity=("Snes9x", "1.63")))[0], CORE_VERSION)
        self.assertEqual(self._judge(_Catalog(identity=("", "")))[0], CORE_VERSION)

    def test_a_host_on_another_system(self):
        from openemux.core.platform import CORE_SUFFIX

        offer = dict(OFFER, core=dict(OFFER["core"], filename="snes9x_libretro.dll"))
        catalog = _Catalog(installed=(f"snes9x_libretro{CORE_SUFFIX}",))
        self.assertEqual(self._judge(catalog, offer=offer)[0], READY)

    def test_started_from_another_game(self):
        picked = {"name": "Other", "console": "SNES", "path": "/roms/other.sfc"}
        seen = {}

        def find(roms, *args):
            seen["roms"] = roms
            return self.ROM, None

        status, rom = judge_offer(OFFER, [self.ROM, picked], _Catalog(), find=find, picked=picked)
        self.assertEqual((status, rom), (OTHER_GAME, self.ROM))
        # The picked game is searched first and only once.
        self.assertEqual(seen["roms"], [picked, self.ROM])

    def test_started_from_a_game_of_another_console(self):
        picked = {"name": "Other", "console": "MD", "path": "/roms/other.md"}
        seen = {}

        def find(roms, *args):
            seen["roms"] = roms
            return self.ROM, None

        status, _rom = judge_offer(OFFER, [self.ROM], _Catalog(), find=find, picked=picked)
        self.assertEqual(status, OTHER_GAME)
        self.assertEqual(seen["roms"], [self.ROM])

    def test_started_from_the_hosts_game(self):
        status, _rom = judge_offer(OFFER, [self.ROM], _Catalog(), find=lambda *a: (self.ROM, None), picked=self.ROM)
        self.assertEqual(status, READY)

    def test_another_game_is_a_status_the_host_accepts(self):
        self.assertIn(OTHER_GAME, netplay_check.JOINER_STATUSES)

    def test_the_go_wait_outlasts_the_hosts_start(self):
        # netplay_coordinator.HOST_START_TIMEOUT (120 s) plus the port wait.
        self.assertGreater(netplay_check.GO_TIMEOUT, 120 + 60)

    def test_unknown_on_both_sides_counts_as_the_same(self):
        offer = dict(OFFER, core=dict(OFFER["core"], name="", version=""))
        self.assertEqual(self._judge(_Catalog(identity=(None, None)), offer=offer)[0], READY)


class WaitListeningTests(unittest.TestCase):
    def test_a_listening_port_answers(self):
        listener = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(listener.close)
        self.assertTrue(wait_listening(listener.getsockname()[1], attempts=2, delay=0.1))

    def test_nothing_listening_runs_out(self):
        sleeps = []

        def _refuse(*_args, **_kwargs):
            raise OSError("refused")

        self.assertFalse(wait_listening(1, attempts=3, delay=0.5, connect=_refuse, sleep=sleeps.append))
        self.assertEqual(sleeps, [0.5, 0.5, 0.5])

    def test_cancelled(self):
        self.assertFalse(wait_listening(1, connect=lambda *a, **k: self.fail("probed"), stopped=lambda: True))


if __name__ == "__main__":
    unittest.main()
