"""The app's end of the AI agents' bridge, and what the window adds for it (issue 1031)."""

import threading
import unittest
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    from gi.repository import Adw, Gtk

    from openemux.ui import agent_bridge
    from openemux.ui.agent_actions import AgentError
    from openemux.ui.agent_bridge import AgentBridgeHost

    from tests.test_preferences import _PreferencesCase


class _Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


@needs_display
class HostTests(WindowCase):
    def setUp(self):
        super().setUp()
        self.servers = []
        self.clock = _Clock()
        self.host = AgentBridgeHost(
            self.win, server_factory=self._server, idle_add=lambda fn: fn(), clock=self.clock
        )

    def _server(self, handler):
        server = mock.Mock(handler=handler)
        self.servers.append(server)
        return server

    def dispatch(self, tool, **arguments):
        return self.host.dispatch({"tool": tool, "arguments": arguments})

    def test_listening_follows_the_switch(self):
        self.assertFalse(self.host.sync())
        self.assertEqual(self.servers, [])
        self.config.set_ai_agents_enabled(True)
        self.assertTrue(self.host.sync())
        self.assertTrue(self.host.sync())
        self.assertEqual(len(self.servers), 1)
        self.servers[0].start.assert_called_once()
        self.config.set_ai_agents_enabled(False)
        self.assertFalse(self.host.sync())
        self.servers[0].stop.assert_called_once()
        self.host.stop()

    def test_a_channel_that_cannot_open(self):
        self.config.set_ai_agents_enabled(True)
        self.host._server_factory = lambda handler: mock.Mock(start=mock.Mock(side_effect=OSError("busy")))
        with self.assertLogs("openemux.ui.agent_bridge", "WARNING"):
            self.assertFalse(self.host.sync())
        self.assertFalse(self.host.listening)

    def test_a_request_runs_on_the_main_loop(self):
        self.config.set_ai_agents_enabled(True)
        self.assertTrue(self.host.handle({"tool": "list_collections"})["ok"])

    def test_a_main_loop_that_never_gets_to_it(self):
        queued = []
        host = AgentBridgeHost(self.win, server_factory=self._server, idle_add=queued.append)
        with mock.patch.object(agent_bridge, "CALL_TIMEOUT", 0.01):
            answer = host.handle({"tool": "get_status"})
        self.assertEqual(answer["code"], "timeout")
        self.assertIn("did not take the call", answer["error"])
        # When the loop finally gets to it, the call the agent gave up on is dropped.
        with mock.patch.object(host, "dispatch") as dispatch:
            self.assertFalse(queued[0]())
        dispatch.assert_not_called()

    def test_a_call_that_started_but_ran_long(self):
        release = threading.Event()
        self.addCleanup(release.set)
        runner = []
        host = AgentBridgeHost(
            self.win, server_factory=self._server,
            idle_add=lambda fn: runner.append(threading.Thread(target=fn)) or runner[0].start(),
        )
        with mock.patch.object(host, "dispatch", side_effect=lambda request: release.wait(5)):
            with mock.patch.object(agent_bridge, "CALL_TIMEOUT", 0.05):
                answer = host.handle({"tool": "get_status"})
            release.set()
            runner[0].join(5)
        self.assertEqual(answer["code"], "timeout")
        self.assertIn("may still be carried out", answer["error"])

    def test_a_dispatch_that_raises_still_answers(self):
        with mock.patch.object(self.host, "dispatch", side_effect=RuntimeError("boom")):
            with self.assertLogs("openemux.ui.agent_bridge", "ERROR"):
                answer = self.host.handle({"resource": "openemux://library"})
        self.assertEqual(answer["code"], "failed")

    def test_refused_while_off(self):
        with self.assertLogs("openemux.ui.agent_bridge", "INFO"):
            self.assertEqual(self.dispatch("get_status")["code"], "disabled")

    def test_what_is_refused_before_running(self):
        self.config.set_ai_agents_enabled(True)
        self.assertIn("unknown tool", self.dispatch("nope")["error"])
        self.assertIn("unknown resource", self.host.dispatch({"resource": "x://"})["error"])
        self.assertIn("Invalid arguments", self.dispatch("list_games", limit="x")["error"])
        self.assertIn("confirm", self.dispatch("delete_collection", collection="x")["error"])
        self.assertIn("cannot be undone", self.dispatch("delete_collection", collection="x", confirm=False)["error"])
        self.assertTrue(self.host.dispatch({"tool": "get_status", "arguments": None})["ok"])

    def test_failures_are_answers_not_crashes(self):
        self.config.set_ai_agents_enabled(True)
        with mock.patch.object(self.host.actions, "tool_get_status", side_effect=AgentError("no")):
            self.assertEqual(self.dispatch("get_status"), {"ok": False, "code": "failed", "error": "no"})
        with mock.patch.object(self.host.actions, "tool_get_status", side_effect=KeyError("x")):
            with self.assertLogs("openemux.ui.agent_bridge", "ERROR"):
                self.assertIn("log has the details", self.dispatch("get_status")["error"])
        self.assertIsNone(self.win._toast_sink)

    def test_a_reading_raises_no_toast(self):
        self.config.set_ai_agents_enabled(True)
        self.dispatch("list_collections")
        self.assertEqual(self.toasts, [])

    def test_a_change_is_announced_once_in_the_agents_name(self):
        self.config.set_ai_agents_enabled(True)
        with self.assertLogs("openemux.ui.agent_bridge", "INFO") as logged:
            self.dispatch("create_collection", name="Best")
        # The window's own "created" toast, captured and re-worded.
        self.assertEqual(len(self.toasts), 1)
        self.assertTrue(self.toasts[0].startswith(self.win.t("agents.toast.prefix", message="")))
        self.assertIn("Best", self.toasts[0])
        self.assertIn("AI agent: create_collection (name)", "\n".join(logged.output))

    def test_a_change_with_no_toast_of_its_own_gets_its_area(self):
        self.config.set_ai_agents_enabled(True)
        self.dispatch("set_table_columns", columns=["genre"])
        self.assertEqual(
            self.toasts, [self.win.t("agents.toast.prefix", message=self.win.t("agents.toast.view"))]
        )

    def test_a_run_of_changes_replaces_its_toast(self):
        self.config.set_ai_agents_enabled(True)
        dismissed = []
        with mock.patch.object(Adw.Toast, "dismiss", lambda toast: dismissed.append(toast)):
            self.dispatch("set_table_columns", columns=["genre"])
            self.clock.now += 1
            self.dispatch("set_table_columns", columns=["developer"])
            self.assertEqual(len(dismissed), 1)
            self.clock.now += 60
            self.dispatch("set_table_columns", columns=["genre"])
            self.assertEqual(len(dismissed), 1)


@needs_display
class WindowHookTests(WindowCase):
    def test_toasts_go_to_the_sink_while_one_is_set(self):
        self.win._toast_sink = []
        self.win._toast("held")
        self.assertEqual(self.win._toast_sink, ["held"])
        self.assertEqual(self.toasts, [])
        self.win._toast_sink = None
        self.win._toast("shown")
        self.assertEqual(self.toasts, ["shown"])

    def test_the_switch_starts_and_stops_listening(self):
        with mock.patch.object(self.win.agents, "sync", return_value=True) as sync:
            self.assertTrue(self.win.set_ai_agents_enabled(True))
        self.assertTrue(self.config.get_ai_agents_enabled())
        sync.assert_called_once()

    def test_closing_the_window_stops_listening(self):
        with mock.patch.object(self.win.agents, "stop") as stop:
            self.win.emit("close-request")
        stop.assert_called()

    def test_the_collection_dialogs_and_the_agent_share_one_path(self):
        slug = self.win.create_collection("Shared")
        self.assertIn(self.win.t("collections.toast.created", name="Shared"), self.toasts)
        self.win.current_console = self.win.agents.actions.scope_id(f"collection:{slug}")
        with mock.patch.object(self.win, "_update_window_title") as title:
            self.win.rename_collection(slug, "Renamed")
        title.assert_called()
        self.win.delete_collection(slug)
        self.assertIn(self.win.t("collections.toast.deleted", name="Renamed"), self.toasts)


@needs_display
class AgentsPageTests(_PreferencesCase if HAVE_DISPLAY else unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.setUpToastCapture()

    def test_the_page_and_its_switch(self):
        page = self.prefs._pages["agents"]
        self.assertIsInstance(page, Adw.PreferencesPage)
        self.assertFalse(self.prefs._agents_row.get_active())
        with mock.patch.object(self.win, "set_ai_agents_enabled", create=True, return_value=True) as switch:
            self.prefs._agents_row.set_active(True)
            switch.assert_called_once_with(True)
            # Already stored: a second notify changes nothing.
            self.config.set_ai_agents_enabled(True)
            self.prefs._on_agents_allowed_changed(self.prefs._agents_row, None)
            switch.assert_called_once()
        self.assertEqual(self.toasts(), [])

    def test_a_channel_that_would_not_open_is_reported(self):
        with mock.patch.object(self.win, "set_ai_agents_enabled", create=True, return_value=False):
            self.prefs._agents_row.set_active(True)
        self.assertEqual(self.toasts(), ["settings.agents.listen_failed"])
        with mock.patch.object(self.win, "set_ai_agents_enabled", create=True, return_value=False):
            self.config.set_ai_agents_enabled(True)
            self.prefs._agents_row.set_active(False)
        self.assertEqual(len(self.toasts()), 1)

    def test_every_client_has_a_setup_to_copy(self):
        rows = self.prefs._agent_setup_rows
        self.assertEqual(len(rows), 9)
        row, text, copy = rows["claude_code"]
        self.assertIn("claude mcp add", text.get_label())
        with mock.patch.object(Gtk.Widget, "get_clipboard") as clipboard:
            copy.emit("clicked")
        clipboard.return_value.set.assert_called_once_with(text.get_label())
        self.assertEqual(self.toasts(), ["settings.agents.copied"])
        self.assertIsInstance(rows["cursor"][0], Adw.ExpanderRow)

    def test_the_docs_row_opens_the_tool_list(self):
        page = self.prefs._pages["agents"]
        rows = []

        def walk(widget):
            if isinstance(widget, Adw.ActionRow) and widget.get_title() == "settings.agents.docs.title":
                rows.append(widget)
            child = widget.get_first_child()
            while child is not None:
                walk(child)
                child = child.get_next_sibling()

        walk(page)
        with mock.patch.object(self.win, "_open_uri", create=True) as open_uri:
            rows[0].emit("activated")
        open_uri.assert_called_once_with(self.prefs.AGENTS_DOCS_URL)


if __name__ == "__main__":
    unittest.main()
