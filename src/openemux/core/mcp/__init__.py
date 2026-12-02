"""AI agents driving OpenEmux through the Model Context Protocol (issue 1031).

Two processes meet here. ``openemux-mcp`` is started by the agent (Claude
Code, Codex CLI, Gemini CLI...) and speaks MCP over its own stdin and stdout;
it holds no library and no settings of its own. Every tool call it receives is
forwarded over a user-only local channel (:mod:`.bridge`) to the running
OpenEmux, which carries it out through the same code as its own interface --
so a change shows up live, with a toast and a log line.

Nothing in this package imports GTK: the server process has no display, and
the app side's GTK half lives in ``openemux.ui.agent_bridge``.
"""
