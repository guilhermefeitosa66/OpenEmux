"""Which package is running, and the setup each agent client needs (issue 1031)."""

import json
import os
import subprocess
import sys
import unittest
from unittest import mock

from openemux.core.mcp import launch
from openemux.core.mcp.launch import (
    APP_ID,
    APPIMAGE,
    FLATPAK,
    MACOS,
    SOURCE,
    SYSTEM,
    WINDOWS,
    ServerCommand,
    app_command,
    client_setup,
    client_setups,
    package_kind,
    server_command,
    start_app,
)
from tests.platform_marks import pin_not_macos

# Written as "windows=False means Linux"; macOS has its own tests.
setUpModule, tearDownModule = pin_not_macos("openemux.core.mcp.launch")


class PackageKindTests(unittest.TestCase):
    def test_windows(self):
        self.assertEqual(package_kind({"OPENEMUX_PACKAGED": "1"}, windows=True), WINDOWS)
        self.assertEqual(package_kind({}, windows=True), SOURCE)

    def test_the_macos_app_is_recognised_by_its_hook(self):
        self.assertEqual(package_kind({"OPENEMUX_PACKAGED": "1"}, windows=False, macos=True), MACOS)
        self.assertEqual(package_kind({}, windows=False, macos=True), SOURCE)

    def test_linux_packages(self):
        self.assertEqual(package_kind({"FLATPAK_ID": APP_ID}, windows=False), FLATPAK)
        self.assertEqual(package_kind({"APPIMAGE": "/x.AppImage"}, windows=False), APPIMAGE)
        self.assertEqual(package_kind({}, windows=False, project_root="/opt/openemux"), SYSTEM)
        self.assertEqual(package_kind({}, windows=False, project_root="/usr/share/openemux"), SYSTEM)
        self.assertEqual(package_kind({}, windows=False, project_root="/home/me/OpenEmux"), SOURCE)

    def test_the_process_environment_also_asks_the_path_helpers(self):
        with mock.patch.object(launch, "is_running_in_flatpak", return_value=True):
            self.assertEqual(package_kind(windows=False), FLATPAK)
        with mock.patch.object(launch, "is_running_in_flatpak", return_value=False), \
                mock.patch.object(launch, "is_running_in_appimage", return_value=True), \
                mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("FLATPAK_ID", None)
            self.assertEqual(package_kind(windows=False), APPIMAGE)
        with mock.patch.object(launch, "is_running_in_flatpak", return_value=False), \
                mock.patch.object(launch, "is_running_in_appimage", return_value=False), \
                mock.patch.object(launch, "get_project_root", return_value="/home/me/src"), \
                mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("FLATPAK_ID", None)
            os.environ.pop("APPIMAGE", None)
            self.assertEqual(package_kind(windows=False), SOURCE)


class ServerCommandTests(unittest.TestCase):
    def test_each_package(self):
        self.assertEqual(
            server_command(FLATPAK, {}, "/r"),
            ServerCommand("flatpak", ["run", "--command=openemux-mcp", APP_ID]),
        )
        self.assertEqual(
            server_command(APPIMAGE, {"APPIMAGE": "/a/OpenEmux.AppImage"}, "/r"),
            ServerCommand("/a/OpenEmux.AppImage", ["--mcp"]),
        )
        self.assertEqual(server_command(APPIMAGE, {}, "/r").command, "OpenEmux.AppImage")
        # The frozen app's executable is the server too.
        self.assertEqual(
            server_command(MACOS, {}, "/r", python="/A/OpenEmux.app/Contents/MacOS/OpenEmux"),
            ServerCommand("/A/OpenEmux.app/Contents/MacOS/OpenEmux", ["--mcp"]),
        )
        self.assertEqual(server_command(SYSTEM, {}, "/r"), ServerCommand("openemux-mcp"))
        self.assertTrue(server_command(WINDOWS, {}, "/r").command.endswith("openemux-mcp.exe"))
        source = server_command(SOURCE, {}, "/r", python="/usr/bin/python3")
        self.assertEqual(source.argv(), ["/usr/bin/python3", "-m", "openemux.core.mcp"])
        self.assertEqual(source.env, {"PYTHONPATH": os.path.join("/r", "src")})

    def test_defaults_come_from_the_running_process(self):
        command = server_command(SOURCE)
        self.assertEqual(command.command, sys.executable)

    def test_equality_and_repr(self):
        self.assertNotEqual(ServerCommand("a"), "a")
        self.assertIn("'a'", repr(ServerCommand("a", ["b"])))


class AppCommandTests(unittest.TestCase):
    def test_each_package(self):
        env = {"PATH": "/bin"}
        self.assertEqual(app_command(FLATPAK, env, "/r")[0], ["openemux"])
        argv, appimage_env = app_command(APPIMAGE, {"APPIMAGE": "/a.AppImage", "PATH": "/bin"}, "/r")
        self.assertEqual(argv, ["/a.AppImage"])
        self.assertIn("PATH", appimage_env)
        self.assertEqual(app_command(SYSTEM, env, "/r", which=lambda _n: None)[0], ["/usr/bin/openemux"])
        self.assertEqual(app_command(SYSTEM, env, "/r", which=lambda _n: "/bin/openemux")[0], ["/bin/openemux"])
        self.assertTrue(app_command(WINDOWS, env, "/r")[0][0].endswith("OpenEmux.exe"))
        self.assertEqual(
            app_command(MACOS, env, "/r", python="/A/OpenEmux.app/Contents/MacOS/OpenEmux")[0],
            ["/A/OpenEmux.app/Contents/MacOS/OpenEmux"],
        )

    def test_source_and_an_appimage_without_its_path(self):
        argv, env = app_command(SOURCE, {"PYTHONPATH": "/extra"}, "/r", python="py")
        self.assertEqual(argv, ["py", "-m", "openemux.main"])
        self.assertEqual(env["PYTHONPATH"], os.pathsep.join([os.path.join("/r", "src"), "/extra"]))
        argv, env = app_command(APPIMAGE, {}, "/r", python="py")
        self.assertEqual(argv[-1], "openemux.main")
        self.assertEqual(env["PYTHONPATH"], os.path.join("/r", "src"))

    def test_defaults(self):
        argv, _env = app_command(SOURCE)
        self.assertEqual(argv[0], sys.executable)

    def test_start_app_detaches_with_nothing_on_our_stdout(self):
        popen = mock.Mock()
        start_app(SOURCE, popen=popen, environ={}, project_root="/r", python="py")
        argv, options = popen.call_args.args[0], popen.call_args.kwargs
        self.assertEqual(argv, ["py", "-m", "openemux.main"])
        self.assertEqual(options["stdout"], subprocess.DEVNULL)
        self.assertEqual(options["stdin"], subprocess.DEVNULL)
        if launch.IS_WINDOWS:
            self.assertIn("creationflags", options)
        else:
            self.assertTrue(options["start_new_session"])


class ClientSetupTests(unittest.TestCase):
    FLATPAK_CMD = ServerCommand("flatpak", ["run", "--command=openemux-mcp", APP_ID])
    SOURCE_CMD = ServerCommand("python3", ["-m", "openemux.core.mcp"], {"PYTHONPATH": "/r/src"})

    def test_command_line_clients(self):
        self.assertEqual(
            client_setup("claude_code", self.FLATPAK_CMD, windows=False),
            f"claude mcp add --scope user openemux -- flatpak run --command=openemux-mcp {APP_ID}",
        )
        self.assertEqual(
            client_setup("codex", self.SOURCE_CMD, windows=False),
            "codex mcp add openemux --env PYTHONPATH=/r/src -- python3 -m openemux.core.mcp",
        )
        self.assertEqual(
            client_setup("gemini", self.FLATPAK_CMD, windows=False),
            f"gemini mcp add --scope user openemux flatpak -- run --command=openemux-mcp {APP_ID}",
        )
        self.assertEqual(
            client_setup("gemini", ServerCommand("openemux-mcp"), windows=False),
            "gemini mcp add --scope user openemux openemux-mcp",
        )
        self.assertIn("-e PYTHONPATH=/r/src", client_setup("claude_code", self.SOURCE_CMD, windows=False))
        self.assertEqual(
            client_setup("gemini", self.SOURCE_CMD, windows=False),
            "gemini mcp add --scope user openemux python3 -e PYTHONPATH=/r/src -- -m openemux.core.mcp",
        )

    def test_windows_quoting(self):
        command = ServerCommand(r"C:\Program Files\OpenEmux\openemux-mcp.exe")
        text = client_setup("claude_code", command, windows=True)
        self.assertTrue(text.endswith(r'-- "C:\Program Files\OpenEmux\openemux-mcp.exe"'))

    def test_snippets(self):
        desktop = json.loads(client_setup("claude_desktop", self.SOURCE_CMD))
        self.assertEqual(
            desktop["mcpServers"]["openemux"],
            {"command": "python3", "args": ["-m", "openemux.core.mcp"], "env": {"PYTHONPATH": "/r/src"}},
        )
        vscode = json.loads(client_setup("vscode", self.FLATPAK_CMD))
        self.assertEqual(vscode["servers"]["openemux"]["type"], "stdio")
        self.assertNotIn("env", vscode["servers"]["openemux"])
        zed = json.loads(client_setup("zed", self.FLATPAK_CMD))
        self.assertEqual(zed["context_servers"]["openemux"]["command"], "flatpak")

    def test_an_unknown_client(self):
        with self.assertRaises(KeyError):
            client_setup("grok", self.FLATPAK_CMD)

    def test_every_client_in_order_with_its_file(self):
        linux = client_setups(self.FLATPAK_CMD, windows=False)
        self.assertEqual([entry["id"] for entry in linux], [c[0] for c in launch.CLIENTS])
        by_id = {entry["id"]: entry for entry in linux}
        self.assertIsNone(by_id["claude_code"]["file"])
        self.assertEqual(by_id["cursor"]["file"], "~/.cursor/mcp.json")
        windows = {e["id"]: e for e in client_setups(self.FLATPAK_CMD, windows=True)}
        self.assertTrue(windows["cursor"]["file"].startswith("%USERPROFILE%"))


if __name__ == "__main__":
    unittest.main()
