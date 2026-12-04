"""The app's side of the bridge to ``openemux-mcp`` (issue 1031).

:class:`AgentBridgeHost` belongs to the window. It listens while Settings >
AI Agents allows it, and turns every request into a call on
:class:`~openemux.ui.agent_actions.AgentActions` on the GTK main loop -- the
bridge's threads never touch a widget. Each change an agent makes is
announced once: a toast ("AI agent: Sorted by year") and a line in the log.
"""

import logging
import threading
import time

from gi.repository import Adw, GLib

from openemux.core.mcp import catalog
from openemux.core.mcp.bridge import BridgeServer
from openemux.core.mcp.schema import SchemaError, validate
from openemux.ui.agent_actions import AgentActions, AgentError

logger = logging.getLogger(__name__)

#: How long a call may hold the bridge waiting for the main loop. Anything
#: slow (a scan, a sync, a lookup) is started in the background and returns
#: at once, so only a window frozen by something else ever hits this.
CALL_TIMEOUT = 30

#: Agent toasts this close together replace each other instead of queueing:
#: a run of calls ends on one toast, not a minute of them.
TOAST_MERGE_SECONDS = 4


def _error(code, text):
    return {"ok": False, "code": code, "error": text}


class AgentBridgeHost:
    def __init__(self, window, server_factory=BridgeServer, idle_add=GLib.idle_add,
                 clock=time.monotonic):
        self.win = window
        self.actions = AgentActions(window)
        self._server_factory = server_factory
        self._idle_add = idle_add
        self._clock = clock
        self._server = None
        self._last_toast = None
        self._last_toast_at = None

    @property
    def listening(self):
        return self._server is not None

    def enabled(self):
        return self.win.config_manager.get_ai_agents_enabled()

    def sync(self):
        """Listen when the setting allows it, stop when it does not."""
        if self.enabled():
            if self._server is None:
                server = self._server_factory(self.handle)
                try:
                    server.start()
                except OSError as exc:
                    logger.warning("AI agents: could not listen (%s)", exc)
                    return False
                self._server = server
        else:
            self.stop()
        return self.listening

    def stop(self):
        server, self._server = self._server, None
        if server is not None:
            server.stop()

    # ----- a request, from the bridge's thread -----------------------------
    def handle(self, request):
        done = threading.Event()
        lock = threading.Lock()
        box = {}

        def run():
            with lock:
                if box.get("abandoned"):
                    return False  # the agent was already told it timed out
                box["started"] = True
            try:
                box["response"] = self.dispatch(request)
            except Exception:
                logger.exception("AI agent: a call failed")
                box["response"] = _error(
                    "failed", "Something went wrong in OpenEmux; its log has the details."
                )
            finally:
                done.set()
            return False

        self._idle_add(run)
        if done.wait(CALL_TIMEOUT):
            return box["response"]
        with lock:
            box["abandoned"] = True
            started = box.get("started")
        if started:
            return _error(
                "timeout",
                "OpenEmux took too long to answer; the call may still be carried "
                "out. Check before trying again.",
            )
        return _error("timeout", "OpenEmux is busy and did not take the call; try again.")

    # ----- on the main loop -------------------------------------------------
    def dispatch(self, request):
        if not self.enabled():
            logger.info("AI agent: a call was refused, access is off")
            return _error(
                "disabled",
                "OpenEmux does not allow AI agents right now (Settings > AI Agents).",
            )
        if "resource" in request:
            return self._resource(request.get("resource"))
        name = request.get("tool")
        tool = catalog.TOOLS_BY_NAME.get(name)
        if tool is None:
            return _error("invalid", f"unknown tool: {name}")
        arguments = request.get("arguments")
        arguments = {} if arguments is None else arguments
        try:
            validate(tool.input_schema(), arguments)
        except SchemaError as exc:
            return _error("invalid", f"Invalid arguments: {exc}")
        arguments = dict(arguments)
        if tool.destructive and arguments.pop("confirm", None) is not True:
            return _error("invalid", "This cannot be undone: call again with confirm: true.")
        return self._run(tool, arguments)

    def _run(self, tool, arguments):
        method = getattr(self.actions, f"tool_{tool.name}")
        captured = None if tool.read_only else []
        self.win._toast_sink = captured
        try:
            result = method(arguments)
        except AgentError as exc:
            logger.info("AI agent: %s refused: %s", tool.name, exc)
            return _error("failed", str(exc))
        except Exception:
            logger.exception("AI agent: %s failed", tool.name)
            return _error("failed", "Something went wrong in OpenEmux; its log has the details.")
        finally:
            self.win._toast_sink = None
        if not tool.read_only:
            logger.info("AI agent: %s (%s)", tool.name, ", ".join(sorted(arguments)) or "no arguments")
            self._announce(tool, captured)
        return {"ok": True, "result": result}

    def _resource(self, uri):
        method = AgentActions.RESOURCES.get(uri)
        if method is None:
            return _error("invalid", f"unknown resource: {uri}")
        return {"ok": True, "result": getattr(self.actions, method)()}

    def _announce(self, tool, captured):
        what = captured[-1] if captured else self.win.t(f"agents.toast.{tool.area}")
        toast = Adw.Toast(title=self.win.t("agents.toast.prefix", message=what))
        toast.set_timeout(3)
        now = self._clock()
        if (
            self._last_toast is not None
            and self._last_toast_at is not None
            and now - self._last_toast_at < TOAST_MERGE_SECONDS
        ):
            self._last_toast.dismiss()
        self._last_toast, self._last_toast_at = toast, now
        self.win.add_toast(toast)
