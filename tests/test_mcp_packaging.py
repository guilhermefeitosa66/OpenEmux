"""Every package ships openemux-mcp, and each build checks it (issue 1031)."""

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.platform_marks import linux_only

ROOT = Path(__file__).resolve().parents[1]
PACKAGING = ROOT / "packaging"


def _read(relative):
    return (ROOT / relative).read_text(encoding="utf-8")


def _has_yaml(python):
    return subprocess.run([python, "-c", "import yaml"], capture_output=True).returncode == 0


class NativePackageTests(unittest.TestCase):
    def test_the_tree_installs_the_server_launcher(self):
        stage = _read("packaging/common/stage_tree.sh")
        self.assertIn(
            'install -Dm755 "$ROOT_DIR/packaging/common/openemux-mcp-launcher.sh" "$DESTDIR/usr/bin/openemux-mcp"',
            stage,
        )

    def test_the_rpm_lists_it(self):
        files = _read("packaging/rpm/openemux.spec").split("%files", 1)[1]
        self.assertIn("\n/usr/bin/openemux-mcp\n", files)

    def test_every_native_build_pings_the_installed_server(self):
        for fmt in ("deb", "rpm", "arch", "aur"):
            build = _read(f"packaging/{fmt}/build.sh")
            with self.subTest(fmt=fmt):
                self.assertIn("test -x /usr/bin/openemux-mcp", build)
                self.assertIn("| timeout 20 openemux-mcp)", build)

    @linux_only("a POSIX shell launcher")
    @unittest.skipUnless(Path("/usr/bin/python3").exists() and _has_yaml("/usr/bin/python3"),
                         "the distro python3 with PyYAML is what the launcher looks for")
    def test_the_launcher_starts_the_server_on_an_interpreter_with_yaml(self):
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, True)
        env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), HOME=home)
        env.pop("PYTHONHOME", None)
        done = subprocess.run(
            ["sh", str(PACKAGING / "common" / "openemux-mcp-launcher.sh")],
            input=b'{"jsonrpc":"2.0","id":7,"method":"ping"}\n',
            capture_output=True, env=env, timeout=60,
        )
        self.assertEqual(json.loads(done.stdout), {"jsonrpc": "2.0", "id": 7, "result": {}})


class AppImageTests(unittest.TestCase):
    def test_the_bundle_self_check_pings_the_server(self):
        selftest = _read("packaging/appimage/selftest.py")
        self.assertIn('check("openemux-mcp", mcp_server_answers)', selftest)

    def test_the_aur_appimage_package_wraps_the_switch(self):
        pkgbuild = _read("packaging/aur/openemux-appimage/PKGBUILD")
        self.assertIn("OpenEmux.AppImage --mcp", pkgbuild)
        self.assertIn('"$pkgdir/usr/bin/$_pkgname-mcp"', pkgbuild)


class FlatpakTests(unittest.TestCase):
    def test_pip_installs_the_console_script(self):
        # The Flatpak installs with pip, so the script entry is /app/bin/openemux-mcp.
        scripts = _read("pyproject.toml").split("[project.scripts]", 1)[1].split("\n[", 1)[0]
        self.assertRegex(scripts, r'(?m)^openemux-mcp = "openemux\.core\.mcp\.server:main"$')


class WindowsTests(unittest.TestCase):
    def test_the_launcher_has_a_console_build(self):
        source = _read("packaging/windows/openemux-launcher.c")
        console = source.split("#ifdef OPENEMUX_CONSOLE", 1)[1].split("#else", 1)[0]
        self.assertIn('L"python.exe"', console)
        self.assertIn('L"openemux.core.mcp"', console)
        self.assertIn("int wmain(void)", source)

    def test_the_build_makes_and_checks_it(self):
        build = _read("packaging/windows/build.sh")
        compile_step = re.search(r"-DOPENEMUX_CONSOLE[\s\S]*?-o \"\$BUNDLE/openemux-mcp\.exe\"", build)
        self.assertIsNotNone(compile_step)
        self.assertNotIn("-mwindows", compile_step.group(0))
        phase5 = build.split("phase 5", 1)[1]
        self.assertIn('test -f "$BUNDLE/openemux-mcp.exe"', phase5)
        self.assertIn('"openemux-mcp.exe is not a console program"', phase5)


if __name__ == "__main__":
    unittest.main()
