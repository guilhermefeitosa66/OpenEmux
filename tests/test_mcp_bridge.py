"""The private channel between openemux-mcp and the running app (issue 1031)."""

import json
import os
import shutil
import stat
import tempfile
import threading
import time
import unittest
from multiprocessing.connection import AuthenticationError, Client
from pathlib import Path
from unittest import mock

from openemux.core.mcp import bridge
from openemux.core.mcp.bridge import (
    BridgeClient,
    BridgeError,
    BridgeServer,
    decode,
    encode,
    endpoint,
    ensure_token,
    read_token,
    token_path,
)
from openemux.core.paths import display_text
from openemux.core.platform import IS_WINDOWS
from tests.platform_marks import posix_only


class _TempDirs(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="oemcp"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.config_dir = self.tmp / "cfg"
        self.config_dir.mkdir()
        self.runtime = self.tmp / "run"
        self.runtime.mkdir()
        self.environ = {"XDG_RUNTIME_DIR": str(self.runtime)}


class EndpointTests(_TempDirs):
    def test_where_the_channel_lives(self):
        address, family = endpoint(self.config_dir, self.environ, windows=False)
        self.assertEqual(family, "AF_UNIX")
        self.assertEqual(Path(address).parent, self.runtime / "openemux")
        address, _ = endpoint(self.config_dir, dict(self.environ, FLATPAK_ID="app.Id"), windows=False)
        self.assertEqual(Path(address).parent, self.runtime / "app" / "app.Id")
        address, _ = endpoint(self.config_dir, {}, windows=False)
        self.assertEqual(Path(address).parent, self.config_dir / "runtime")
        address, family = endpoint(self.config_dir, {}, windows=True)
        self.assertEqual(family, "AF_PIPE")
        self.assertTrue(address.startswith(r"\\.\pipe\openemux-agents-"))

    def test_each_config_folder_gets_its_own(self):
        other = self.tmp / "other"
        self.assertNotEqual(
            endpoint(self.config_dir, self.environ, windows=False),
            endpoint(other, self.environ, windows=False),
        )

    def test_defaults(self):
        with mock.patch.object(bridge, "default_config_dir", return_value=self.config_dir):
            address, _family = endpoint()
        self.assertIn(bridge._tag(self.config_dir), address)


class EncodeTests(unittest.TestCase):
    """A file name that is not valid UTF-8 (issue 1489) is Python's lone
    surrogate, which UTF-8 cannot write."""

    def test_text_that_utf8_can_write_goes_out_as_it_always_did(self):
        message = {"ok": True, "result": {"id": "SFC/Pokémon 赤 🎮.sfc", "path": "C:\\\\x", "n": [1, None]}}
        self.assertEqual(encode(message), json.dumps(message, ensure_ascii=False).encode("utf-8"))
        self.assertIn("Pokémon 赤 🎮".encode("utf-8"), encode(message))

    def test_a_bad_byte_is_written_as_the_app_shows_it_wherever_it_is(self):
        name = "Caf\udce9 é.sfc"
        message = {name: [name, {"deep": (name,)}], "error": f"No game {name}"}
        shown = display_text(name)
        self.assertEqual(shown, "Caf\\udce9 é.sfc")
        self.assertEqual(
            decode(encode(message)), {shown: [shown, {"deep": [shown]}], "error": f"No game {shown}"}
        )

    def test_what_was_written_once_is_not_changed_by_the_next_hop(self):
        # App to openemux-mcp, openemux-mcp to the agent: the same text on both.
        once = decode(encode({"id": "Caf\udce9.sfc"}))
        self.assertEqual(decode(encode(once)), once)


class TokenTests(_TempDirs):
    def test_made_once_and_read_back(self):
        self.assertIsNone(read_token(self.config_dir))
        token = ensure_token(self.config_dir)
        self.assertEqual(len(token), 64)
        self.assertEqual(ensure_token(self.config_dir), token)
        self.assertEqual(read_token(self.config_dir), token)

    @posix_only("file permission bits")
    def test_only_the_user_can_read_it(self):
        ensure_token(self.config_dir)
        path = token_path(self.config_dir)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)

    def test_an_empty_or_garbled_file_is_no_token(self):
        path = token_path(self.config_dir)
        path.parent.mkdir(parents=True)
        path.write_text("\n", encoding="ascii")
        self.assertIsNone(read_token(self.config_dir))
        path.write_bytes(b"\xff\xfe")
        self.assertIsNone(read_token(self.config_dir))


class MessageTests(unittest.TestCase):
    def test_round_trip(self):
        self.assertEqual(decode(encode({"a": "ç"})), {"a": "ç"})

    def test_only_objects(self):
        with self.assertRaises(ValueError):
            decode(b"[1]")
        with self.assertRaises(ValueError):
            decode(b"not json")


class _Live(_TempDirs):
    def start(self, handler=None):
        handler = handler or (lambda request: {"ok": True, "result": request})
        server = BridgeServer(handler, self.config_dir, self.environ, windows=IS_WINDOWS)
        server.start()
        self.addCleanup(server.stop)
        return server

    def client(self):
        client = BridgeClient(self.config_dir, self.environ, windows=IS_WINDOWS)
        self.addCleanup(client.close)
        return client


class ServerTests(_Live):
    def test_a_request_and_its_answer(self):
        server = self.start()
        self.assertTrue(server.running)
        server.start()  # a second start is a no-op
        client = self.client()
        self.assertTrue(client.available())
        self.assertEqual(client.request({"tool": "x"}), {"ok": True, "result": {"tool": "x"}})
        self.assertEqual(client.request({"tool": "y"})["result"], {"tool": "y"})

    @posix_only("the Unix socket's folder and mode")
    def test_the_socket_is_private_and_a_stale_one_is_replaced(self):
        address, _family = endpoint(self.config_dir, self.environ, windows=False)
        Path(address).parent.mkdir(parents=True)
        Path(address).write_text("left by a crash")
        server = self.start()
        self.assertEqual(stat.S_IMODE(os.stat(server.address).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(Path(server.address).parent.stat().st_mode), 0o700)

    def test_something_that_is_not_json_gets_an_error_back(self):
        server = self.start()
        conn = Client(server.address, family=server._family, authkey=read_token(self.config_dir))
        self.addCleanup(conn.close)
        conn.send_bytes(b"\x00garbage")
        self.assertEqual(decode(conn.recv_bytes())["code"], "invalid")

    def test_a_caller_without_the_token_is_refused(self):
        server = self.start()
        with self.assertLogs("openemux.core.mcp.bridge", "WARNING"):
            with self.assertRaises((AuthenticationError, EOFError, OSError)):
                Client(server.address, family=server._family, authkey=b"guess")
            time.sleep(0.2)

    def test_stop_ends_listening(self):
        server = self.start()
        server.stop()
        server.stop()
        self.assertFalse(server.running)
        self.assertFalse(self.client().available())

    def test_stop_does_not_wake_an_accept_loop_that_already_ended(self):
        # Nobody would answer the wake-up handshake, and the connection would
        # wait in the listener's backlog for good (issue 1092).
        server = self.start()
        server._stopping.set()
        server._thread.join(timeout=5)
        ended = mock.Mock(is_alive=mock.Mock(return_value=False))
        server._thread = ended
        with mock.patch.object(server, "_wake", side_effect=AssertionError("woke a dead loop")):
            server.stop()
        self.assertFalse(server.running)

    def test_a_wake_up_nobody_answers_does_not_hang_stop(self):
        server = self.start()
        release = threading.Event()
        self.addCleanup(release.set)
        stuck = threading.Thread(target=release.wait)
        stuck.start()
        self.addCleanup(stuck.join)
        real_thread = server._thread
        server._thread = stuck
        with mock.patch.object(bridge, "WAKE_SECONDS", 0.05), mock.patch.object(
            server, "_wake", side_effect=lambda: release.wait(5)
        ):
            started = time.monotonic()
            server.stop()
        self.assertLess(time.monotonic() - started, 4)
        release.set()
        real_thread.join(timeout=5)

    def test_accept_loop_edges(self):
        server = BridgeServer(lambda r: r, self.config_dir, self.environ)
        closed = mock.Mock(accept=mock.Mock(side_effect=OSError("closed")))
        server._accept_loop(closed)  # returns instead of spinning
        conn = mock.Mock()
        late = mock.Mock(accept=mock.Mock(side_effect=lambda: server._stopping.set() or conn))
        server._accept_loop(late)
        conn.close.assert_called_once()

    def test_the_paths_a_busy_machine_may_not_take_on_its_own(self):
        # The live tests reach these only when the threads happen to be
        # scheduled that way; on a loaded runner they may not be, and the
        # coverage floor must not depend on it.
        server = BridgeServer(lambda r: {"ok": True}, self.config_dir, self.environ)
        refused = mock.Mock(accept=mock.Mock(
            side_effect=[AuthenticationError("bad token"), OSError("closed")]))
        with self.assertLogs("openemux.core.mcp.bridge", "WARNING"):
            server._accept_loop(refused)  # a refusal is logged and the loop goes on
        self.assertEqual(refused.accept.call_count, 2)
        # An idle client: the poll times out and the loop polls again.
        conn = mock.MagicMock()
        conn.__enter__.return_value = conn
        conn.poll.side_effect = [False, EOFError()]
        server._serve(conn)
        self.assertEqual(conn.poll.call_count, 2)
        # stop() when the connection meant to wake accept() cannot be opened:
        # a pipe that refuses (Windows).
        listener = mock.Mock()
        server._listener = listener
        server._family = "AF_PIPE"
        server._thread = mock.Mock(is_alive=mock.Mock(return_value=True))
        with mock.patch.object(bridge, "Client", side_effect=OSError("refused")) as client:
            server.stop()
        client.assert_called_once()
        listener.close.assert_called_once_with()
        self.assertFalse(server.running)

    @posix_only("a Unix socket; MSYS2's Python has no AF_UNIX")
    def test_a_wake_up_with_nobody_at_the_socket_is_no_error(self):
        server = BridgeServer(lambda r: r, self.config_dir, self.environ, windows=False)
        server._address = str(self.tmp / "nobody.sock")
        server._wake()

    def test_the_wake_up_ends_the_loop_without_a_warning(self):
        server = BridgeServer(lambda r: r, self.config_dir, self.environ)

        def woken():
            server._stopping.set()
            raise EOFError("the wake-up hung up")

        listener = mock.Mock(accept=mock.Mock(side_effect=woken))
        with self.assertNoLogs("openemux.core.mcp.bridge", "WARNING"):
            server._accept_loop(listener)
        listener.accept.assert_called_once_with()

    @posix_only("the bare wake-up connect is the Unix socket's; a pipe has no backlog to hang in")
    def test_stop_never_waits_on_a_loop_that_already_left(self):
        # The loop checks the flag after every connection; a stop() landing
        # right then used to hang on a wake-up nobody would answer.
        server = self.start()
        server._stopping.set()
        conn = Client(server.address, family=server._family, authkey=read_token(self.config_dir))
        conn.close()
        server._thread.join(timeout=5)
        self.assertFalse(server._thread.is_alive())
        server._stopping.clear()
        done = threading.Event()
        threading.Thread(target=lambda: (server.stop(), done.set()), daemon=True).start()
        self.assertTrue(done.wait(10), "stop() hung on its wake-up")

    def test_serve_stops_when_the_answer_cannot_be_sent(self):
        server = BridgeServer(lambda r: {"ok": True}, self.config_dir, self.environ)
        conn = mock.MagicMock()
        conn.__enter__.return_value = conn
        conn.poll.return_value = True
        conn.recv_bytes.return_value = encode({"a": 1})
        conn.send_bytes.side_effect = OSError("gone")
        server._serve(conn)
        conn.send_bytes.assert_called_once()
        # A server that is stopping serves nothing more.
        server._stopping.set()
        conn.reset_mock()
        server._serve(conn)
        conn.recv_bytes.assert_not_called()


class ClientTests(_Live):
    def test_no_app_no_token(self):
        client = self.client()
        self.assertFalse(client.available())
        with self.assertRaises(BridgeError):
            client.request({})
        client.close()

    def test_a_token_but_nobody_listening(self):
        ensure_token(self.config_dir)
        self.assertFalse(self.client().available())

    def test_an_app_that_does_not_answer_in_time(self):
        release = threading.Event()
        self.addCleanup(release.set)
        self.start(lambda request: release.wait(5) and {"ok": True})
        with self.assertRaises(BridgeError) as caught:
            self.client().request({}, timeout=0.2)
        self.assertIn("did not answer", str(caught.exception))

    def test_an_app_that_restarted_is_reached_again(self):
        server = self.start()
        client = self.client()
        self.assertTrue(client.request({"n": 1})["ok"])
        server.stop()
        self.start()
        self.assertEqual(client.request({"n": 2})["result"], {"n": 2})

    def test_a_connection_that_keeps_failing_gives_up(self):
        client = self.client()
        broken = mock.Mock(send_bytes=mock.Mock(side_effect=EOFError))
        broken.poll.return_value = False
        with mock.patch.object(client, "_connect", return_value=broken):
            with self.assertRaises(BridgeError):
                client.request({})
        self.assertEqual(broken.send_bytes.call_count, 2)

    def test_a_closed_connection_is_noticed_before_sending(self):
        client = self.client()
        stale = mock.Mock()
        stale.poll.return_value = True
        fresh = mock.Mock()
        fresh.poll.side_effect = [False, True]
        fresh.recv_bytes.return_value = encode({"ok": True})
        with mock.patch.object(client, "_connect", side_effect=[stale, fresh]):
            self.assertEqual(client.request({}), {"ok": True})
        stale.send_bytes.assert_not_called()
        fresh.send_bytes.assert_called_once()

    def test_a_request_already_sent_is_never_sent_again(self):
        client = self.client()
        conn = mock.Mock()
        conn.poll.side_effect = [False, True]
        conn.recv_bytes.side_effect = EOFError
        with mock.patch.object(client, "_connect", return_value=conn):
            with self.assertRaises(BridgeError) as caught:
                client.request({})
        self.assertIn("may or may not", str(caught.exception))
        conn.send_bytes.assert_called_once()


if __name__ == "__main__":
    unittest.main()
