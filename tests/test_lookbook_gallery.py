"""The lookbook galleries' bookkeeping (issue 1246).

``tools/lookbook_gallery.py`` and ``tools/lookbook_scenes.py`` render the
desktop and Big Picture images in the devbox, and ``tools/lookbook_android.py``
copies the Compose previews in. Rendering needs the devbox (its fonts are what
the committed images were drawn with), so it is run by ``make lookbook-shots``
and checked by ``make lookbook-check``, not here. What is checked here is
everything around it: file names, the manifest, the comparison, the scene list
against the pages, the refusal to draw on anybody's screen and the Android copy.
"""

import contextlib
import importlib.util
import io
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
DESIGN = REPO / "docs" / "design"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, REPO / "tools" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gallery = _load("lookbook_gallery")
scenes = _load("lookbook_scenes")
android = _load("lookbook_android")


class NamesTests(unittest.TestCase):
    def test_dark_is_the_base_image_and_other_themes_are_variants(self):
        self.assertEqual(gallery.variant_name("desktop/toast", "dark"), "desktop/toast.webp")
        self.assertEqual(gallery.variant_name("desktop/toast", "light"), "desktop/toast.light.webp")
        self.assertEqual(gallery.variant_name("big-picture/shelf", "nord"), "big-picture/shelf.nord.webp")

    def test_select_by_glob(self):
        everything = gallery.select(scenes.SCENES, [])
        self.assertEqual(len(everything), len(scenes.SCENES))
        some = gallery.select(scenes.SCENES, ["big-picture/games-*"])
        self.assertTrue(some)
        self.assertTrue(all(s.slug.startswith("big-picture/games-") for s in some))


class SceneListTests(unittest.TestCase):
    def test_slugs_are_unique_and_every_scene_draws_an_image_a_page_uses(self):
        slugs = [s.slug for s in scenes.SCENES]
        self.assertEqual(len(slugs), len(set(slugs)))
        used = set()
        for page in DESIGN.glob("*.md"):
            used |= set(re.findall(r"\]\((img/[^)\s]+)\.webp\)", page.read_text(encoding="utf-8")))
        for slug in slugs:
            with self.subTest(scene=slug):
                self.assertIn(f"img/{slug}", used)

    def test_every_desktop_and_big_picture_image_has_a_scene_or_says_why_not(self):
        manifest = json.loads((DESIGN / "img" / "gallery.json").read_text(encoding="utf-8"))["images"]
        slugs = {s.slug for s in scenes.SCENES}
        for name, info in manifest.items():
            if name.startswith("android/"):
                continue
            with self.subTest(image=name):
                if info["generator"] == "gallery":
                    self.assertIn(info["scene"], slugs)
                else:
                    self.assertEqual(info["generator"], "capture")

    def test_scenes_import_nothing_of_the_app_at_module_level(self):
        # The gallery points HOME at a throwaway folder before the app is
        # imported: a module-level import would read the real home.
        source = (REPO / "tools" / "lookbook_scenes.py").read_text(encoding="utf-8")
        self.assertNotRegex(source, r"(?m)^(from openemux|import openemux)")


class ManifestTests(unittest.TestCase):
    def test_record_and_write_round_trip_sorted(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "gallery.json"
            self.assertEqual(gallery.load_manifest(path), {"images": {}})
            manifest = {"images": {"z.webp": {"generator": "capture"}}}
            scene = scenes.Scene("desktop/toast", None, state="toast")
            gallery.record(manifest, "desktop/toast", "light", scene)
            gallery.write_manifest(manifest, path)
            data = gallery.load_manifest(path)
            self.assertEqual(list(data["images"]), ["desktop/toast.light.webp", "z.webp"])
            self.assertEqual(data["images"]["desktop/toast.light.webp"],
                             {"generator": "gallery", "scene": "desktop/toast", "theme": "light",
                              "state": "toast", "surface": "desktop"})


class CompareTests(unittest.TestCase):
    def test_identical_and_antialiasing_are_the_same(self):
        a = bytes([10, 10, 10, 255] * 1000)
        self.assertFalse(gallery.differs(a, a))
        b = bytearray(a)
        b[0] = 30  # one channel, within the tolerance
        self.assertFalse(gallery.differs(a, bytes(b)))
        b[0] = 200  # one pixel in a thousand, under the share
        self.assertFalse(gallery.differs(a, bytes(b), share=0.002))

    def test_a_real_change_or_another_size_differs(self):
        a = bytes([10, 10, 10, 255] * 1000)
        b = bytes([200, 10, 10, 255] * 10 + [10, 10, 10, 255] * 990)
        self.assertTrue(gallery.differs(a, b))
        self.assertTrue(gallery.differs(a, a[:-4]))


class WorkerTests(unittest.TestCase):
    """The parent restarts a worker that dies, after the job it died on."""

    class Worker:
        def __init__(self, lines, code):
            self.stdout = iter(lines)
            self.returncode = code

        def wait(self):
            return self.returncode

    def jobs(self):
        return [(scenes.Scene(f"desktop/s{i}", None), "dark") for i in range(4)]

    def test_a_crash_fails_one_job_and_a_new_worker_takes_the_rest(self):
        commands = []
        runs = iter([
            self.Worker(["ok desktop/s0@dark\n", "fail desktop/s1@dark Boom()\n"], -11),
            self.Worker(["ok desktop/s3@dark\n"], 0),
        ])

        def spawn(command, **kwargs):
            commands.append(command)
            return next(runs)

        with contextlib.redirect_stdout(io.StringIO()) as out:
            done, failures = gallery.run_jobs(self.jobs(), Path("/out"), spawn=spawn)
        self.assertEqual([s.slug for s, _ in done], ["desktop/s0", "desktop/s3"])
        self.assertEqual([s.slug for s, _ in failures], ["desktop/s1", "desktop/s2"])
        self.assertIn("the worker died (exit -11)", out.getvalue())
        self.assertIn("--worker", commands[0])
        self.assertEqual(commands[1][-2:], ["--job", "desktop/s3@dark"])

    def test_a_worker_that_exits_cleanly_with_work_left_fails_the_rest(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            done, failures = gallery.run_jobs(
                self.jobs(), Path("/out"), spawn=lambda *a, **k: self.Worker(["ok desktop/s0@dark\n"], 0))
        self.assertEqual(len(done), 1)
        self.assertEqual([s.slug for s, _ in failures], ["desktop/s1", "desktop/s2", "desktop/s3"])
        self.assertIn("ended without rendering it", out.getvalue())


class DisplayGuardTests(unittest.TestCase):
    def test_it_refuses_without_the_devbox_display(self):
        env = {k: v for k, v in os.environ.items() if k not in ("DEVBOX_DISPLAY", "LOOKBOOK_DISPLAY")}
        with mock.patch.dict(os.environ, env, clear=True):
            with self.assertRaises(SystemExit) as raised:
                gallery.require_private_display()
        self.assertIn("devbox", str(raised.exception))

    def test_it_takes_the_box_display_and_drops_wayland(self):
        with mock.patch.dict(os.environ, {"DEVBOX_DISPLAY": ":123", "WAYLAND_DISPLAY": "wayland-0",
                                          "DISPLAY": ":0"}):
            gallery.require_private_display()
            self.assertEqual(os.environ["DISPLAY"], ":123")
            self.assertNotIn("WAYLAND_DISPLAY", os.environ)
            self.assertEqual(os.environ["GDK_BACKEND"], "x11")

    def test_list_needs_no_display(self):
        out = io.StringIO()
        saved = list(sys.path)
        try:
            with contextlib.redirect_stdout(out):
                self.assertEqual(gallery.main(["--list"]), 0)
        finally:
            sys.path[:] = saved
        self.assertIn("desktop/window-overview", out.getvalue())


class AndroidCheckoutTests(unittest.TestCase):
    def test_from_a_worktree_it_finds_the_main_checkout(self):
        done = mock.Mock(stdout="/home/u/projects/OpenEmux/.git\n")
        with mock.patch.object(android.subprocess, "run", return_value=done):
            self.assertEqual(android._main_checkout(), Path("/home/u/projects/OpenEmux"))
        self.assertEqual(android.ANDROID.name, "openemux-android")

    def test_without_git_it_falls_back_to_this_checkout(self):
        with mock.patch.object(android.subprocess, "run", side_effect=OSError):
            self.assertEqual(android._main_checkout(), android.REPO)


class AndroidCopyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.android = root / "android"
        out = self.android / android.OUTPUT
        out.mkdir(parents=True)
        (out / "primary-button.png").write_bytes(b"png")
        (out / "primary-button.pad.light.png").write_bytes(b"png")
        (out / "confirm-dialog.png").write_bytes(b"png")
        (out / "manifest.json").write_text(json.dumps({"entries": [
            {"file": "primary-button.png", "slug": "primary-button", "component": "PrimaryButton",
             "state": "default", "theme": "dark", "layout": "phone", "source": "ui/Components.kt"},
            {"file": "primary-button.pad.light.png", "slug": "primary-button", "state": "pad",
             "theme": "light"},
            {"file": "confirm-dialog.png", "slug": "confirm-dialog"},
        ]}), encoding="utf-8")
        self.img = root / "img"
        self.manifest = self.img / "gallery.json"
        self.img.mkdir()
        self.manifest.write_text('{"images": {"android/shelf-phone.webp": {"generator": "capture"}}}',
                                 encoding="utf-8")
        self.converted = []

    def convert(self, source, target):
        self.converted.append((source.name, target.relative_to(self.img).as_posix()))

    def test_copies_records_and_skips(self):
        written = android.copy(self.android, self.img, self.manifest, convert=self.convert)
        self.assertEqual(written, ["android/primary-button.webp", "android/primary-button.pad.light.webp"])
        self.assertEqual(self.converted[0], ("primary-button.png", "android/primary-button.webp"))
        data = json.loads(self.manifest.read_text(encoding="utf-8"))["images"]
        self.assertEqual(data["android/shelf-phone.webp"], {"generator": "capture"})
        self.assertEqual(data["android/primary-button.webp"]["component"], "PrimaryButton")
        self.assertEqual(data["android/primary-button.pad.light.webp"]["generator"], "compose")
        self.assertNotIn("android/confirm-dialog.webp", data)

    def test_a_plain_list_manifest_and_no_gallery_json(self):
        out = self.android / android.OUTPUT
        (out / "manifest.json").write_text(json.dumps([{"file": "primary-button.png"}]), encoding="utf-8")
        self.manifest.unlink()
        self.assertEqual(android.copy(self.android, self.img, self.manifest, convert=self.convert),
                         ["android/primary-button.webp"])

    def test_names_and_build_command(self):
        self.assertEqual(android.webp_name("a.light.png"), "a.light.webp")
        self.assertEqual(android.webp_name("a.webp"), "a.webp")
        self.assertIn("--no-daemon", android.gradle_command())
        calls = []
        with mock.patch.object(android.shutil, "which", return_value="/usr/bin/memoria-livre"):
            android.build(self.android, run=lambda cmd, **kw: calls.append((cmd, kw.get("cwd"))))
        self.assertEqual(calls[0][0][0], "memoria-livre")
        self.assertEqual(calls[1], (android.gradle_command(), self.android / android.PROJECT))

    def test_main_refuses_a_folder_without_the_project(self):
        with self.assertRaises(SystemExit):
            android.main(["--repo", self.tmp.name, "--no-build"])

    def test_main_build_only_copies_nothing(self):
        with mock.patch.object(android, "build") as build, mock.patch.object(android, "copy") as copy:
            self.assertEqual(android.main(["--repo", str(self.android), "--build-only"]), 0)
        build.assert_called_once()
        copy.assert_not_called()


if __name__ == "__main__":
    unittest.main()
