"""Which OpenEmux is running, and how an agent starts its server (issue 1031).

The answer differs per package, and an agent's setup only works when it names
the command of the package the user actually has: ``flatpak run
--command=openemux-mcp ...`` is no use to someone on the AppImage. Both
processes ask here -- the AI Agents settings page to show the right setup,
``openemux-mcp`` to start the app when it is not running.
"""

import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from openemux.core.paths import get_project_root, is_running_in_appimage, is_running_in_flatpak
from openemux.core.platform import IS_MACOS, IS_WINDOWS

APP_ID = "io.github.guilhermefeitosa66.OpenEmux"
SERVER_NAME = "openemux"

FLATPAK = "flatpak"
APPIMAGE = "appimage"
SYSTEM = "system"
WINDOWS = "windows"
MACOS = "macos"
SOURCE = "source"
PACKAGE_KINDS = (FLATPAK, APPIMAGE, SYSTEM, WINDOWS, MACOS, SOURCE)

#: A project root under one of these is a .deb, .rpm or Arch install.
SYSTEM_PREFIXES = ("/opt/", "/usr/")

#: The setups the AI Agents page shows, in its order. ``kind`` is "command"
#: for a line to run in a terminal, "snippet" for JSON to paste in a file.
CLIENTS = (
    ("claude_code", "Claude Code", "command"),
    ("codex", "Codex CLI", "command"),
    ("gemini", "Gemini CLI", "command"),
    ("claude_desktop", "Claude Desktop", "snippet"),
    ("cursor", "Cursor", "snippet"),
    ("vscode", "VS Code (Copilot)", "snippet"),
    ("windsurf", "Windsurf", "snippet"),
    ("zed", "Zed", "snippet"),
    ("antigravity", "Antigravity", "snippet"),
)

#: Where each snippet goes, per platform.
SNIPPET_FILES = {
    "claude_desktop": {
        "linux": "~/.config/Claude/claude_desktop_config.json",
        "windows": r"%APPDATA%\Claude\claude_desktop_config.json",
    },
    "cursor": {"linux": "~/.cursor/mcp.json", "windows": r"%USERPROFILE%\.cursor\mcp.json"},
    "vscode": {"linux": "mcp.json (MCP: Open User Configuration)", "windows": "mcp.json (MCP: Open User Configuration)"},
    "windsurf": {
        "linux": "~/.codeium/windsurf/mcp_config.json",
        "windows": r"%USERPROFILE%\.codeium\windsurf\mcp_config.json",
    },
    "zed": {"linux": "~/.config/zed/settings.json", "windows": r"%APPDATA%\Zed\settings.json"},
    "antigravity": {
        "linux": "~/.gemini/antigravity/mcp_config.json",
        "windows": r"%USERPROFILE%\.gemini\antigravity\mcp_config.json",
    },
}


def package_kind(environ=None, windows=IS_WINDOWS, project_root=None, macos=None):
    """One of :data:`PACKAGE_KINDS` for the running process."""
    environ = os.environ if environ is None else environ
    macos = IS_MACOS if macos is None else macos
    if windows:
        return WINDOWS if environ.get("OPENEMUX_PACKAGED") else SOURCE
    if macos:
        # OPENEMUX_PACKAGED is set by the app bundle's runtime hook.
        return MACOS if environ.get("OPENEMUX_PACKAGED") else SOURCE
    if environ.get("FLATPAK_ID") or (environ is os.environ and is_running_in_flatpak()):
        return FLATPAK
    if environ.get("APPIMAGE") or (environ is os.environ and is_running_in_appimage()):
        return APPIMAGE
    root = str(project_root if project_root is not None else get_project_root())
    if root.startswith(SYSTEM_PREFIXES):
        return SYSTEM
    return SOURCE


class ServerCommand:
    """How a client starts ``openemux-mcp``: a program, its arguments, its env."""

    def __init__(self, command, args=(), env=None):
        self.command = command
        self.args = list(args)
        self.env = dict(env or {})

    def argv(self):
        return [self.command, *self.args]

    def __eq__(self, other):
        return isinstance(other, ServerCommand) and (
            (self.command, self.args, self.env) == (other.command, other.args, other.env)
        )

    def __repr__(self):
        return f"ServerCommand({self.command!r}, {self.args!r}, {self.env!r})"


def server_command(kind, environ=None, project_root=None, python=None):
    """The :class:`ServerCommand` for a package of ``kind``."""
    environ = os.environ if environ is None else environ
    root = Path(project_root if project_root is not None else get_project_root())
    if kind == FLATPAK:
        return ServerCommand("flatpak", ["run", "--command=openemux-mcp", APP_ID])
    if kind == APPIMAGE:
        return ServerCommand(environ.get("APPIMAGE") or "OpenEmux.AppImage", ["--mcp"])
    if kind == SYSTEM:
        return ServerCommand("openemux-mcp")
    if kind == WINDOWS:
        return ServerCommand(str(root / "openemux-mcp.exe"))
    if kind == MACOS:
        # The app's own executable serves MCP with --mcp (packaging/macos/entry.py).
        return ServerCommand(python or sys.executable, ["--mcp"])
    return ServerCommand(
        python or sys.executable,
        ["-m", "openemux.core.mcp"],
        {"PYTHONPATH": str(root / "src")},
    )


def app_command(kind, environ=None, project_root=None, python=None, which=shutil.which):
    """``(argv, env)`` that starts the app itself, from ``openemux-mcp``.

    The server runs inside the same package as the app -- the same sandbox, the
    same AppImage, the same Windows folder -- so this is the app's launcher as
    seen from in there.
    """
    environ = os.environ if environ is None else environ
    root = Path(project_root if project_root is not None else get_project_root())
    env = dict(environ)
    if kind == FLATPAK:
        return ["openemux"], env
    if kind == APPIMAGE and environ.get("APPIMAGE"):
        from openemux.core.appimage_env import host_env

        return [environ["APPIMAGE"]], host_env(env, True)
    if kind == SYSTEM:
        return [which("openemux") or "/usr/bin/openemux"], env
    if kind == WINDOWS:
        return [str(root / "OpenEmux.exe")], env
    if kind == MACOS:
        return [python or sys.executable], env
    env["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(root / "src"), env.get("PYTHONPATH", "")) if part
    )
    return [python or sys.executable, "-m", "openemux.main"], env


def start_app(kind, popen=subprocess.Popen, **kwargs):
    """Start the app detached, its output nowhere near our stdout."""
    argv, env = app_command(kind, **kwargs)
    options = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "env": env,
        "close_fds": True,
    }
    if IS_WINDOWS:  # pragma: no cover - the flag only exists on Windows
        options["creationflags"] = subprocess.DETACHED_PROCESS
    else:
        options["start_new_session"] = True
    return popen(argv, **options)


# ----- the setups the AI Agents page shows ----------------------------------

def _shell_join(argv, windows):
    if windows:
        return subprocess.list2cmdline(argv)
    return shlex.join(argv)


def _env_flags(flag, env):
    flags = []
    for key, value in sorted(env.items()):
        flags += [flag, f"{key}={value}"]
    return flags


def _server_entry(command, with_type=False):
    entry = {}
    if with_type:
        entry["type"] = "stdio"
    entry["command"] = command.command
    entry["args"] = command.args
    if command.env:
        entry["env"] = command.env
    return entry


def client_setup(client_id, command, windows=IS_WINDOWS):
    """The text for one client: a command line, or a JSON snippet."""
    if client_id == "claude_code":
        argv = ["claude", "mcp", "add", "--scope", "user", SERVER_NAME]
        argv += _env_flags("-e", command.env) + ["--", *command.argv()]
        return _shell_join(argv, windows)
    if client_id == "codex":
        argv = ["codex", "mcp", "add", SERVER_NAME]
        argv += _env_flags("--env", command.env) + ["--", *command.argv()]
        return _shell_join(argv, windows)
    if client_id == "gemini":
        # -e takes every word after it, so it goes after the name and command.
        argv = ["gemini", "mcp", "add", "--scope", "user", SERVER_NAME, command.command]
        argv += _env_flags("-e", command.env)
        if command.args:
            # Without the separator, an argument such as --mcp would be read
            # as one of gemini's own options.
            argv += ["--", *command.args]
        return _shell_join(argv, windows)
    if client_id == "vscode":
        snippet = {"servers": {SERVER_NAME: _server_entry(command, with_type=True)}}
    elif client_id == "zed":
        snippet = {"context_servers": {SERVER_NAME: _server_entry(command)}}
    elif client_id in SNIPPET_FILES:
        snippet = {"mcpServers": {SERVER_NAME: _server_entry(command)}}
    else:
        raise KeyError(client_id)
    return json.dumps(snippet, indent=2)


def client_setups(command, windows=IS_WINDOWS):
    """Every client's setup: ``[{id, name, kind, text, file}]``."""
    platform = "windows" if windows else "linux"
    return [
        {
            "id": client_id,
            "name": name,
            "kind": kind,
            "text": client_setup(client_id, command, windows),
            "file": SNIPPET_FILES.get(client_id, {}).get(platform),
        }
        for client_id, name, kind in CLIENTS
    ]
