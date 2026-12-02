"""``openemux-mcp``: the MCP server an AI agent starts (issue 1031).

MCP over stdio is JSON-RPC 2.0, one message per line on stdin and stdout.
This answers the handful of methods a tool server needs -- ``initialize``,
``ping``, ``tools/*``, ``resources/*``, ``prompts/*`` -- by itself, without
the official SDK and the web stack it brings (docs/PRODUCT.md, non-goals).

Everything that touches the library or the settings is forwarded to the
running app (:class:`AppBackend`); what this process answers alone is the
catalog and the theme reference, so an agent can see the tools before the
user has turned access on.

Stdout belongs to the protocol: a stray print would corrupt the stream, so
:func:`main` points ``sys.stdout`` at stderr and writes messages to the
original stream itself.
"""

import json
import logging
import sys
import time

from openemux import __version__
from openemux.core.mcp import catalog, launch
from openemux.core.mcp.bridge import BridgeClient, BridgeError
from openemux.core.mcp.schema import SchemaError, validate
from openemux.core.mcp.theme_reference import theme_reference
from openemux.core.paths import default_config_dir, store_path

log = logging.getLogger("openemux.mcp")

#: Newest first; the first is what a client that asks for something else gets.
PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603

INSTRUCTIONS = (
    "OpenEmux is the user's emulator frontend: a library of their own games by "
    "console. These tools act on the running app, and every change shows up in "
    "its window. Games are named by their path in the ROMs folder, as "
    "list_games gives it. Ask the user before any tool that needs confirm: "
    "true. OpenEmux never downloads ROMs or BIOS files; do not offer to find "
    "them."
)

DISABLED_MESSAGE = (
    "OpenEmux does not allow AI agents right now. The user can turn it on in "
    "OpenEmux: Settings > AI Agents > \"Allow AI agents to control OpenEmux\"."
)
NOT_RUNNING_MESSAGE = (
    "OpenEmux is not running and could not be started. Ask the user to open "
    "it, then try again."
)

#: How long a started app gets to open its window and start listening.
START_TIMEOUT = 30


def agents_enabled(config_dir=None):
    """Whether config.yaml allows agents, read without the app."""
    import yaml

    try:
        with open(store_path("config", config_dir), encoding="utf-8") as handle:
            data = yaml.safe_load(handle)
    except (OSError, yaml.YAMLError, UnicodeDecodeError):
        return False
    section = data.get("ai_agents") if isinstance(data, dict) else None
    return isinstance(section, dict) and section.get("enabled") is True


class AppBackend:
    """Reaches the running app, starting it when it is allowed and not running."""

    def __init__(self, config_dir=None, client=None, start_app=None, clock=time.monotonic,
                 sleep=time.sleep, start_timeout=START_TIMEOUT):
        self._config_dir = config_dir
        self._client = client or BridgeClient(config_dir)
        self._start_app = start_app or (lambda: launch.start_app(launch.package_kind()))
        self._clock = clock
        self._sleep = sleep
        self._start_timeout = start_timeout

    def _reach(self):
        if not agents_enabled(self._config_dir):
            raise BridgeError(DISABLED_MESSAGE)
        if self._client.available():
            return
        try:
            self._start_app()
        except OSError as exc:
            log.warning("could not start OpenEmux: %s", exc)
            raise BridgeError(NOT_RUNNING_MESSAGE) from exc
        deadline = self._clock() + self._start_timeout
        while self._clock() < deadline:
            self._sleep(0.5)
            if self._client.available():
                return
        raise BridgeError(
            "OpenEmux was started but is not ready yet (it may still be setting "
            "itself up on its first start). Try again in a moment."
        )

    def call(self, message, timeout=60):
        """The app's answer to ``message``; :class:`BridgeError` when unreachable."""
        self._reach()
        return self._client.request(message, timeout=timeout)

    def close(self):
        self._client.close()


class ProtocolError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _text_result(payload, is_error=False):
    if isinstance(payload, str):
        result = {"content": [{"type": "text", "text": payload}]}
    else:
        result = {
            "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}],
            "structuredContent": payload if isinstance(payload, dict) else {"result": payload},
        }
    result["isError"] = is_error
    return result


class McpServer:
    """Turns one JSON-RPC message into its response (``None`` for a notification)."""

    def __init__(self, backend):
        self.backend = backend
        self.client_info = None

    def handle(self, message):
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return self._error(None, INVALID_REQUEST, "not a JSON-RPC 2.0 message")
        method = message.get("method")
        msg_id = message.get("id")
        if "id" not in message:
            return None  # a notification: initialized, cancelled... nothing to answer
        if not isinstance(method, str):
            return self._error(msg_id, INVALID_REQUEST, "no method")
        params = message.get("params") or {}
        if not isinstance(params, dict):
            return self._error(msg_id, INVALID_PARAMS, "params must be an object")
        handler = self._METHODS.get(method)
        if handler is None:
            return self._error(msg_id, METHOD_NOT_FOUND, f"unknown method: {method}")
        try:
            result = handler(self, params)
        except ProtocolError as exc:
            return self._error(msg_id, exc.code, str(exc))
        except Exception:
            log.exception("%s failed", method)
            return self._error(msg_id, INTERNAL_ERROR, "internal error")
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    @staticmethod
    def _error(msg_id, code, text):
        return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": text}}

    # ----- lifecycle ----------------------------------------------------------
    def _initialize(self, params):
        requested = params.get("protocolVersion")
        version = requested if requested in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
        self.client_info = params.get("clientInfo")
        return {
            "protocolVersion": version,
            "capabilities": {
                "tools": {"listChanged": False},
                "resources": {"listChanged": False, "subscribe": False},
                "prompts": {"listChanged": False},
            },
            "serverInfo": {"name": "openemux", "title": "OpenEmux", "version": __version__},
            "instructions": INSTRUCTIONS,
        }

    def _ping(self, _params):
        return {}

    # ----- tools --------------------------------------------------------------
    def _tools_list(self, _params):
        return {"tools": [tool.describe() for tool in catalog.TOOLS]}

    def _tools_call(self, params):
        name = params.get("name")
        tool = catalog.TOOLS_BY_NAME.get(name)
        if tool is None:
            raise ProtocolError(INVALID_PARAMS, f"unknown tool: {name}")
        arguments = params.get("arguments") or {}
        try:
            validate(tool.input_schema(), arguments)
        except SchemaError as exc:
            return _text_result(f"Invalid arguments: {exc}", is_error=True)
        if tool.destructive and arguments.get("confirm") is not True:
            return _text_result(
                "Not done: this cannot be undone. Ask the user, then call again with confirm: true.",
                is_error=True,
            )
        return self._forward({"tool": name, "arguments": arguments})

    def _forward(self, message):
        try:
            response = self.backend.call(message)
        except BridgeError as exc:
            return _text_result(str(exc), is_error=True)
        if response.get("ok"):
            return _text_result(response.get("result"))
        return _text_result(str(response.get("error") or "OpenEmux refused the call."), is_error=True)

    # ----- resources ----------------------------------------------------------
    def _resources_list(self, _params):
        return {"resources": [resource.describe() for resource in catalog.RESOURCES]}

    def _resources_templates(self, _params):
        return {"resourceTemplates": []}

    def _resources_read(self, params):
        uri = params.get("uri")
        resource = catalog.RESOURCES_BY_URI.get(uri)
        if resource is None:
            raise ProtocolError(INVALID_PARAMS, f"unknown resource: {uri}")
        if uri == "openemux://theme-format":
            text = theme_reference()
        else:
            try:
                response = self.backend.call({"resource": uri})
            except BridgeError as exc:
                raise ProtocolError(INTERNAL_ERROR, str(exc)) from exc
            if not response.get("ok"):
                raise ProtocolError(INTERNAL_ERROR, str(response.get("error")))
            text = json.dumps(response.get("result"), ensure_ascii=False, indent=2)
        return {"contents": [{"uri": uri, "mimeType": resource.mime_type, "text": text}]}

    # ----- prompts ------------------------------------------------------------
    def _prompts_list(self, _params):
        return {"prompts": [prompt.describe() for prompt in catalog.PROMPTS]}

    def _prompts_get(self, params):
        prompt = catalog.PROMPTS_BY_NAME.get(params.get("name"))
        if prompt is None:
            raise ProtocolError(INVALID_PARAMS, f"unknown prompt: {params.get('name')}")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            raise ProtocolError(INVALID_PARAMS, "arguments must be an object")
        try:
            return prompt.render(arguments)
        except ValueError as exc:
            raise ProtocolError(INVALID_PARAMS, str(exc)) from exc

    _METHODS = {
        "initialize": _initialize,
        "ping": _ping,
        "tools/list": _tools_list,
        "tools/call": _tools_call,
        "resources/list": _resources_list,
        "resources/templates/list": _resources_templates,
        "resources/read": _resources_read,
        "prompts/list": _prompts_list,
        "prompts/get": _prompts_get,
    }


def serve(server, stdin, stdout):
    """Answer every line of ``stdin`` until it closes."""
    for raw in stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except (ValueError, UnicodeDecodeError):
            response = McpServer._error(None, PARSE_ERROR, "parse error")
        else:
            if isinstance(message, list):
                # Batches were dropped from MCP in 2025-06-18; no client sends one.
                response = McpServer._error(None, INVALID_REQUEST, "batches are not supported")
            else:
                response = server.handle(message)
        if response is not None:
            stdout.write(json.dumps(response, ensure_ascii=False).encode("utf-8") + b"\n")
            stdout.flush()


def main(argv=None, stdin=None, stdout=None):
    """The ``openemux-mcp`` entry point."""
    from openemux.core.paths import migrate_legacy_config_dir
    from openemux.core.portable import apply_portable_environment

    logging.basicConfig(
        stream=sys.stderr, level=logging.WARNING, format="openemux-mcp: %(levelname)s %(message)s"
    )
    apply_portable_environment()
    migrate_legacy_config_dir()
    protocol_in = stdin if stdin is not None else sys.stdin.buffer
    protocol_out = stdout if stdout is not None else sys.stdout.buffer
    # Anything that prints by mistake lands on stderr, not in the protocol.
    real_stdout, sys.stdout = sys.stdout, sys.stderr
    backend = AppBackend(default_config_dir())
    try:
        serve(McpServer(backend), protocol_in, protocol_out)
    except KeyboardInterrupt:
        pass
    finally:
        backend.close()
        sys.stdout = real_stdout
    return 0
