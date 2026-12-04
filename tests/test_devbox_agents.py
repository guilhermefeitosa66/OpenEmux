"""One devbox per agent (issue 1089): who the agent is, and which display it gets.

These run ``devbox/devbox.sh`` itself, copied into a throwaway checkout, with
its data and X lock directories pointed at temporary ones and stand-ins for
``distrobox`` and ``docker`` on ``PATH``: ``where``, ``list`` and ``down`` never
need a container, so nothing here creates one.
"""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.platform_marks import linux_only

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "devbox" / "devbox.sh"

# A container manager that answers but knows of no container at all, and a
# distrobox to match.
STUB = "#!/bin/sh\n[ \"$1\" = info ] && exit 0\nexit 1\n"
DISTROBOX_STUB = "#!/bin/sh\n[ \"$1\" = list ] && { echo 'ID | NAME | STATUS'; exit 0; }\nexit 1\n"


@linux_only("devbox.sh drives distrobox and reads /proc and the host's /tmp")
@unittest.skipUnless(shutil.which("bash") and shutil.which("flock"), "needs bash and flock")
class DevboxAgentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="devbox-agents-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.data = self.tmp / "data"
        self.xdir = self.tmp / "x"
        (self.xdir / ".X11-unix").mkdir(parents=True)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        for name, body in (("docker", STUB), ("podman", STUB), ("distrobox", DISTROBOX_STUB),
                           ("memoria-livre", "#!/bin/sh\nexit 0\n")):
            path = self.bin / name
            path.write_text(body)
            path.chmod(0o755)
        self.main = self.checkout("OpenEmux", worktree=False)
        self.port_base = self.free_port_base()

    @staticmethod
    def free_port_base():
        """A base whose 64 ports nobody listens on, so the allocator's port check passes."""
        for base in range(41000, 60000, 1000):
            listening = subprocess.run(
                ["ss", "-ltnH", f"( sport >= :{base + 100} and sport <= :{base + 163} )"],
                capture_output=True, text=True,
            ).stdout.strip() if shutil.which("ss") else ""
            if not listening:
                return base
        raise unittest.SkipTest("no free port range for the allocator")

    def checkout(self, name, worktree):
        """A checkout holding devbox.sh: a main one (.git dir) or a worktree (.git file)."""
        root = self.tmp / name
        (root / "devbox").mkdir(parents=True)
        shutil.copy(SCRIPT, root / "devbox" / "devbox.sh")
        (root / "devbox" / "provision.sh").write_text("# provision\n")
        if worktree:
            (root / ".git").write_text("gitdir: /elsewhere\n")
        else:
            (root / ".git").mkdir()
        return root

    def run_box(self, root, *args, **env_extra):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("DEVBOX_", "CLAUDE_"))}
        env.update(
            PATH=f"{self.bin}:{env['PATH']}",
            HOME=str(self.tmp / "home"),
            XDG_DATA_HOME=str(self.data),
            DEVBOX_X_LOCK_DIR=str(self.xdir),
            # A port range nothing on the machine listens on: the real one
            # (16000 + n) is in use whenever an agent's box is up -- inside
            # one, too, since the network is the host's.
            DEVBOX_VNC_PORT_BASE=str(self.port_base),
        )
        env.update(env_extra)
        return subprocess.run(
            ["bash", str(root / "devbox" / "devbox.sh"), *args],
            env=env, capture_output=True, text=True, timeout=60,
        )

    def where(self, root, **env):
        result = self.run_box(root, "where", **env)
        self.assertEqual(result.returncode, 0, result.stderr)
        return dict(line.split("=", 1) for line in result.stdout.splitlines())

    def test_main_checkout_at_a_terminal_is_the_shared_box(self):
        box = self.where(self.main)
        self.assertEqual(box["DEVBOX_AGENT"], "shared")
        self.assertEqual(box["DEVBOX_NAME"], "openemux-devbox")
        self.assertEqual(box["DEVBOX_DISPLAY"], ":77")
        self.assertEqual(box["DEVBOX_VNC_PORT"], "5977")
        self.assertEqual(box["DEVBOX_HOME"], str(self.data / "openemux-devbox" / "home"))
        self.assertFalse((self.data / "openemux-devbox-agents").exists())

    def test_a_claude_session_in_the_main_checkout_gets_its_own_box(self):
        box = self.where(self.main, CLAUDE_CODE_SESSION_ID="9077A4EC-20e6-43f8")
        self.assertEqual(box["DEVBOX_AGENT"], "s-9077a4ec")
        self.assertEqual(box["DEVBOX_NAME"], "openemux-devbox-s-9077a4ec")
        self.assertEqual(box["DEVBOX_DISPLAY"], ":100")
        self.assertEqual(box["DEVBOX_VNC_PORT"], str(self.port_base + 100))

    def test_a_worktree_is_its_own_agent(self):
        wt = self.checkout("dev-1089", worktree=True)
        box = self.where(wt, CLAUDE_CODE_SESSION_ID="abcdef0123")
        self.assertEqual(box["DEVBOX_AGENT"], "dev-1089")
        self.assertEqual(box["DEVBOX_HOME"],
                         str(self.data / "openemux-devbox-agents" / "dev-1089" / "home"))
        self.assertEqual(box["DEVBOX_CHECKOUT"], str(wt))

    def test_devbox_agent_wins_and_is_sanitized(self):
        box = self.where(self.main, DEVBOX_AGENT="Video Rec_1!!")
        self.assertEqual(box["DEVBOX_AGENT"], "video-rec-1")
        self.assertEqual(self.where(self.main, DEVBOX_AGENT="shared")["DEVBOX_DISPLAY"], ":77")

    def test_an_id_with_nothing_usable_is_refused(self):
        result = self.run_box(self.main, "where", DEVBOX_AGENT="___")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("DEVBOX_AGENT", result.stderr)

    def test_two_agents_get_different_displays_and_keep_them(self):
        a = self.where(self.main, DEVBOX_AGENT="a")
        b = self.where(self.main, DEVBOX_AGENT="b")
        self.assertNotEqual(a["DEVBOX_DISPLAY"], b["DEVBOX_DISPLAY"])
        self.assertNotEqual(a["DEVBOX_VNC_PORT"], b["DEVBOX_VNC_PORT"])
        self.assertEqual(self.where(self.main, DEVBOX_AGENT="a"), a)

    def test_a_display_held_by_a_live_x_server_is_skipped(self):
        (self.xdir / ".X100-lock").write_text(f"{os.getpid():>10}\n")
        self.assertEqual(self.where(self.main, DEVBOX_AGENT="a")["DEVBOX_DISPLAY"], ":101")

    def test_a_lone_socket_is_skipped(self):
        (self.xdir / ".X11-unix" / "X100").write_text("")
        self.assertEqual(self.where(self.main, DEVBOX_AGENT="a")["DEVBOX_DISPLAY"], ":101")

    def test_a_lock_left_by_a_dead_server_is_free(self):
        dead = subprocess.Popen(["true"])
        dead.wait()
        (self.xdir / ".X100-lock").write_text(f"{dead.pid:>10}\n")
        (self.xdir / ".X11-unix" / "X100").write_text("")
        self.assertEqual(self.where(self.main, DEVBOX_AGENT="a")["DEVBOX_DISPLAY"], ":100")

    def test_down_removes_only_the_callers_box(self):
        a = self.where(self.main, DEVBOX_AGENT="a")
        b = self.where(self.main, DEVBOX_AGENT="b")
        result = self.run_box(self.main, "down", DEVBOX_AGENT="a")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(Path(a["DEVBOX_HOME"]).parent.exists())
        self.assertTrue(Path(b["DEVBOX_HOME"]).parent.exists())
        # Its display goes back to the pool.
        self.assertEqual(self.where(self.main, DEVBOX_AGENT="c")["DEVBOX_DISPLAY"],
                         a["DEVBOX_DISPLAY"])

    def test_down_keeps_the_record_when_the_container_manager_is_down(self):
        a = self.where(self.main, DEVBOX_AGENT="a")
        # Both, not one: a real podman or docker further down PATH (a CI
        # runner has them) would otherwise answer for the missing stub.
        for name in ("docker", "podman"):
            (self.bin / name).write_text("#!/bin/sh\nexit 1\n")
        result = self.run_box(self.main, "down", DEVBOX_AGENT="a")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("record stays", result.stderr)
        self.assertTrue(Path(a["DEVBOX_HOME"]).parent.exists())

    def test_a_long_name_is_cut_with_a_hash_of_the_whole(self):
        one = self.where(self.main, DEVBOX_AGENT="epic-ux-perf-android-testbook-wave-1-and-more")
        two = self.where(self.main, DEVBOX_AGENT="epic-ux-perf-android-testbook-wave-2-and-more")
        self.assertNotEqual(one["DEVBOX_AGENT"], two["DEVBOX_AGENT"])
        self.assertLessEqual(len(one["DEVBOX_AGENT"]), 40)
        self.assertTrue(one["DEVBOX_AGENT"].startswith("epic-ux-perf-android-testbook"))

    def test_a_hand_made_box_from_before_keeps_its_variables(self):
        box = self.where(self.main, CLAUDE_CODE_SESSION_ID="abcdef0123",
                         DEVBOX_NAME="openemux-devbox-mine", DEVBOX_DISPLAY=":91",
                         DEVBOX_VNC_PORT="5991")
        self.assertEqual(box["DEVBOX_NAME"], "openemux-devbox-mine")
        self.assertEqual(box["DEVBOX_DISPLAY"], ":91")

    def test_looking_at_a_box_reserves_nothing(self):
        self.run_box(self.main, "status", DEVBOX_AGENT="a")
        self.run_box(self.main, "rm", DEVBOX_AGENT="a")
        self.assertFalse((self.data / "openemux-devbox-agents" / "a").exists())

    def test_list_names_every_agent_box(self):
        self.where(self.main, DEVBOX_AGENT="a")
        wt = self.checkout("qa-7", worktree=True)
        self.where(wt)
        shutil.rmtree(wt)
        result = self.run_box(self.main, "list")
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = {line.split()[0]: line for line in result.stdout.splitlines()[1:]}
        self.assertEqual(set(rows), {"a", "qa-7"})
        self.assertIn("absent", rows["a"])
        self.assertIn("(gone)", rows["qa-7"])


if __name__ == "__main__":
    unittest.main()
