"""openemux-mcp: the MCP protocol over stdio (issue 1031)."""

import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from openemux.core.mcp import server as server_module
from openemux.core.mcp.bridge import BridgeError
from openemux.core.mcp.server import (
    DISABLED_MESSAGE,
    INTERNAL_ERROR,
    INVALID_PARAMS,
    INVALID_REQUEST,
    METHOD_NOT_FOUND,
    NOT_RUNNING_MESSAGE,
    PARSE_ERROR,
    PROTOCOL_VERSIONS,
    AppBackend,
    McpServer,
    ProtocolError,
    _text_result,
    agents_enabled,
    main,
    serve,
)


class AgentsEnabledTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)

    def write(self, text):
        (self.dir / "config.yaml").write_text(text, encoding="utf-8")

    def test_reading_the_switch_from_the_file(self):
        self.assertFalse(agents_enabled(self.dir))  # no file
        self.write("ai_agents: {enabled: true}\n")
        self.assertTrue(agents_enabled(self.dir))
        self.write("ai_agents: {enabled: 'yes'}\n")
        self.assertFalse(agents_enabled(self.dir))
        self.write("- a list\n")
        self.assertFalse(agents_enabled(self.dir))
        self.write("ai_agents: [\n")
        self.assertFalse(agents_enabled(self.dir))


class _Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class AppBackendTests(unittest.TestCase):
    def backend(self, enabled=True, available=(True,), start_app=None, timeout=2):
        client = mock.Mock()
        client.available.side_effect = list(available)
        clock = _Clock()
        patcher = mock.patch.object(server_module, "agents_enabled", return_value=enabled)
        patcher.start()
        self.addCleanup(patcher.stop)
        backend = AppBackend(
            "/cfg", client=client, start_app=start_app or mock.Mock(),
            clock=clock, sleep=clock.sleep, start_timeout=timeout,
        )
        return backend, client

    def test_turned_off(self):
        backend, client = self.backend(enabled=False)
        with self.assertRaisesRegex(BridgeError, "Settings > AI Agents"):
            backend.call({})
        client.request.assert_not_called()

    def test_running(self):
        backend, client = self.backend()
        client.request.return_value = {"ok": True}
        self.assertEqual(backend.call({"x": 1}), {"ok": True})
        client.request.assert_called_once_with({"x": 1}, timeout=60)
        backend.close()
        client.close.assert_called_once()

    def test_not_running_is_started(self):
        start = mock.Mock()
        backend, client = self.backend(available=(False, False, True), start_app=start)
        backend.call({})
        start.assert_called_once()

    def test_could_not_be_started(self):
        backend, _client = self.backend(available=(False,), start_app=mock.Mock(side_effect=OSError("no")))
        with self.assertLogs("openemux.mcp", "WARNING"):
            with self.assertRaisesRegex(BridgeError, "not running"):
                backend.call({})

    def test_started_but_never_ready(self):
        backend, _client = self.backend(available=[False] * 10, timeout=1)
        with self.assertRaisesRegex(BridgeError, "not ready yet"):
            backend.call({})

    def test_the_default_start_is_the_running_package(self):
        backend = AppBackend("/cfg", client=mock.Mock())
        with mock.patch.object(server_module.launch, "start_app") as start, \
                mock.patch.object(server_module.launch, "package_kind", return_value="source"):
            backend._start_app()
        start.assert_called_once_with("source")


class FakeBackend:
    def __init__(self, response=None, error=None):
        self.response = response if response is not None else {"ok": True, "result": {"done": 1}}
        self.error = error
        self.calls = []

    def call(self, message):
        self.calls.append(message)
        if self.error:
            raise self.error
        return self.response


def rpc(method, params=None, msg_id=1):
    message = {"jsonrpc": "2.0", "id": msg_id, "method": method}
    if params is not None:
        message["params"] = params
    return message


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.backend = FakeBackend()
        self.server = McpServer(self.backend)

    def call(self, method, params=None):
        return self.server.handle(rpc(method, params))

    def test_envelope_errors(self):
        self.assertEqual(self.server.handle([])["error"]["code"], INVALID_REQUEST)
        self.assertEqual(self.server.handle({"jsonrpc": "1.0", "id": 1})["error"]["code"], INVALID_REQUEST)
        self.assertIsNone(self.server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        self.assertEqual(self.server.handle({"jsonrpc": "2.0", "id": 1})["error"]["code"], INVALID_REQUEST)
        self.assertEqual(self.call("ping", [1])["error"]["code"], INVALID_PARAMS)
        self.assertEqual(self.call("nope")["error"]["code"], METHOD_NOT_FOUND)

    def test_a_crash_is_an_internal_error(self):
        with mock.patch.dict(McpServer._METHODS, {"ping": mock.Mock(side_effect=RuntimeError)}):
            with self.assertLogs("openemux.mcp", "ERROR"):
                self.assertEqual(self.call("ping")["error"]["code"], INTERNAL_ERROR)

    def test_initialize(self):
        result = self.call("initialize", {"protocolVersion": "2025-06-18", "clientInfo": {"name": "c"}})["result"]
        self.assertEqual(result["protocolVersion"], "2025-06-18")
        self.assertEqual(result["serverInfo"]["name"], "openemux")
        self.assertIn("tools", result["capabilities"])
        self.assertEqual(self.server.client_info, {"name": "c"})
        self.assertEqual(self.call("initialize", {"protocolVersion": "1999"})["result"]["protocolVersion"],
                         PROTOCOL_VERSIONS[0])
        self.assertEqual(self.call("ping")["result"], {})

    def test_tools_list_needs_no_app(self):
        tools = self.call("tools/list")["result"]["tools"]
        self.assertIn("create_theme", [tool["name"] for tool in tools])
        self.assertEqual(self.backend.calls, [])

    def test_tools_call(self):
        result = self.call("tools/call", {"name": "list_games", "arguments": {"scope": "GBA"}})["result"]
        self.assertFalse(result["isError"])
        self.assertEqual(result["structuredContent"], {"done": 1})
        self.assertEqual(self.backend.calls, [{"tool": "list_games", "arguments": {"scope": "GBA"}}])

    def test_tools_call_refusals(self):
        self.assertEqual(self.call("tools/call", {"name": "nope"})["error"]["code"], INVALID_PARAMS)
        bad = self.call("tools/call", {"name": "list_games", "arguments": {"limit": "x"}})["result"]
        self.assertTrue(bad["isError"])
        self.assertIn("Invalid arguments", bad["content"][0]["text"])
        unconfirmed = self.call(
            "tools/call", {"name": "delete_game", "arguments": {"games": ["a"], "confirm": False}}
        )["result"]
        self.assertTrue(unconfirmed["isError"])
        self.assertIn("Ask the user", unconfirmed["content"][0]["text"])
        self.assertEqual(self.backend.calls, [])

    def test_what_the_app_answers(self):
        self.backend.response = {"ok": False, "error": "No game"}
        self.assertEqual(
            self.call("tools/call", {"name": "get_status"})["result"]["content"][0]["text"], "No game"
        )
        self.backend.response = {"ok": False}
        self.assertIn("refused", self.call("tools/call", {"name": "get_status"})["result"]["content"][0]["text"])
        self.backend.error = BridgeError(DISABLED_MESSAGE)
        result = self.call("tools/call", {"name": "get_status"})["result"]
        self.assertTrue(result["isError"])
        self.assertEqual(result["content"][0]["text"], DISABLED_MESSAGE)

    def test_resources(self):
        uris = [r["uri"] for r in self.call("resources/list")["result"]["resources"]]
        self.assertIn("openemux://library", uris)
        self.assertEqual(self.call("resources/templates/list")["result"], {"resourceTemplates": []})
        self.assertEqual(self.call("resources/read", {"uri": "x://"})["error"]["code"], INVALID_PARAMS)
        reference = self.call("resources/read", {"uri": "openemux://theme-format"})["result"]["contents"][0]
        self.assertEqual(reference["mimeType"], "text/markdown")
        self.assertEqual(self.backend.calls, [])
        library = self.call("resources/read", {"uri": "openemux://library"})["result"]["contents"][0]
        self.assertEqual(json.loads(library["text"]), {"done": 1})
        self.assertEqual(self.backend.calls, [{"resource": "openemux://library"}])

    def test_a_resource_the_app_cannot_give(self):
        self.backend.response = {"ok": False, "error": "off"}
        self.assertEqual(self.call("resources/read", {"uri": "openemux://library"})["error"]["code"], INTERNAL_ERROR)
        self.backend.error = BridgeError(NOT_RUNNING_MESSAGE)
        error = self.call("resources/read", {"uri": "openemux://library"})["error"]
        self.assertEqual(error["message"], NOT_RUNNING_MESSAGE)

    def test_prompts(self):
        self.assertEqual(len(self.call("prompts/list")["result"]["prompts"]), 2)
        self.assertEqual(self.call("prompts/get", {"name": "x"})["error"]["code"], INVALID_PARAMS)
        self.assertEqual(
            self.call("prompts/get", {"name": "design_theme", "arguments": ["x"]})["error"]["code"], INVALID_PARAMS
        )
        self.assertEqual(self.call("prompts/get", {"name": "design_theme"})["error"]["code"], INVALID_PARAMS)
        got = self.call("prompts/get", {"name": "tidy_metadata", "arguments": {"console": "GBA"}})["result"]
        self.assertIn("GBA", got["messages"][0]["content"]["text"])

    def test_a_result_that_is_not_an_object_is_wrapped(self):
        self.assertEqual(_text_result([1])["structuredContent"], {"result": [1]})
        self.assertNotIn("structuredContent", _text_result("plain"))

    def test_protocol_error_carries_its_code(self):
        self.assertEqual(ProtocolError(5, "x").code, 5)


class ServeTests(unittest.TestCase):
    def run_lines(self, *lines):
        out = io.BytesIO()
        serve(McpServer(FakeBackend()), io.BytesIO(b"".join(lines)), out)
        return [json.loads(line) for line in out.getvalue().splitlines()]

    def test_one_answer_per_request_and_none_for_notifications(self):
        answers = self.run_lines(
            b"\n",
            json.dumps(rpc("ping")).encode() + b"\n",
            b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n',
            b"{nope\n",
            b"\xff\n",
            b"[]\n",
        )
        self.assertEqual(answers[0]["result"], {})
        self.assertEqual(answers[1]["error"]["code"], PARSE_ERROR)
        self.assertEqual(answers[2]["error"]["code"], PARSE_ERROR)
        self.assertEqual(answers[3]["error"]["code"], INVALID_REQUEST)
        self.assertEqual(len(answers), 4)


class MainTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        for target in ("openemux.core.portable.apply_portable_environment",
                       "openemux.core.paths.migrate_legacy_config_dir"):
            patcher = mock.patch(target)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(server_module, "default_config_dir", return_value=self.dir)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_answers_on_the_given_streams_and_keeps_stdout_clean(self):
        out = io.BytesIO()
        before = sys.stdout
        self.assertEqual(main([], io.BytesIO(json.dumps(rpc("ping")).encode() + b"\n"), out), 0)
        self.assertEqual(json.loads(out.getvalue())["result"], {})
        self.assertIs(sys.stdout, before)

    def test_a_print_inside_goes_to_stderr(self):
        seen = {}

        def fake_serve(_server, _stdin, _stdout):
            seen["stdout"] = sys.stdout
            raise KeyboardInterrupt

        with mock.patch.object(server_module, "serve", fake_serve):
            self.assertEqual(main([], io.BytesIO(), io.BytesIO()), 0)
        self.assertIs(seen["stdout"], sys.stderr)

    def test_the_process_streams_by_default(self):
        with mock.patch.object(server_module, "serve") as fake_serve:
            main()
        _server, stdin, stdout = fake_serve.call_args.args
        self.assertIs(stdin, sys.stdin.buffer)
        self.assertIs(stdout, sys.stdout.buffer)



class ProcessTests(unittest.TestCase):
    """The real process: started the way every launcher starts it."""

    def test_python_dash_m_answers_without_loading_gtk(self):
        import os
        import subprocess

        src = str(Path(__file__).resolve().parents[1] / "src")
        env = dict(os.environ, PYTHONPATH=src, HOME=tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, env["HOME"], True)
        script = (
            "import sys, runpy\n"
            "try:\n"
            "    runpy.run_module('openemux.core.mcp', run_name='__main__')\n"
            "finally:\n"
            "    print('gi' in sys.modules, file=sys.stderr)\n"
        )
        done = subprocess.run(
            [sys.executable, "-c", script],
            input=json.dumps(rpc("ping")).encode() + b"\n",
            capture_output=True, env=env, timeout=60,
        )
        self.assertEqual(json.loads(done.stdout)["result"], {})
        self.assertEqual(done.stderr.decode().strip().splitlines()[-1], "False")

    def test_the_module_entry_point_imports(self):
        import importlib

        module = importlib.import_module("openemux.core.mcp.__main__")
        self.assertIs(module.main, main)


if __name__ == "__main__":
    unittest.main()
