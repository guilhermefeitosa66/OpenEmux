"""What vendors/manifest.json promises about the emulator every package ships.

Nothing here downloads anything: these are the invariants that make a fetch
*verifiable*, and each of them has failed in a way that is quiet.

The manifest is the only record of what RetroArch is -- it is redistributed,
not built here -- and until issue #328 the Linux entry had neither a version nor
a URL, because the file was committed and nobody had to say where it came from.
`--verify` was broken in the other direction: it compared an extracted tree's
digest with the archive's sha256 and reported a MISMATCH on a perfectly good
vendors/RetroArch-Win64.
"""

import json
import unittest
import unittest.mock
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = REPO_ROOT / "vendors" / "manifest.json"
SCRIPT_PATH = REPO_ROOT / "scripts" / "vendor_retroarch.py"

#: The suffix of a RetroArch OpenEmux builds from its fork (issue 1556).
OPENEMUX_MARKER = "-openemux."
FORK = "https://github.com/guilhermefeitosa66/openemux-retroarch"

#: Fields without which an artifact cannot be fetched, checked, or explained to
#: whoever has to bump it next.
REQUIRED_FIELDS = (
    "description",
    "kind",
    "version",
    "url",
    "size",
    "sha256",
    "dest",
    "entrypoint",
    "committed",
    "license",
    "source",
)


def _manifest():
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def _artifacts():
    return _manifest()["artifacts"]


def _upstream_version(entry):
    """The libretro version an entry is built on: ``1.22.2-openemux.1`` -> ``1.22.2``."""
    return entry["version"].split("-openemux.")[0]


#: The first build of the fork whose fullscreen toggle keeps a hardware core's
#: context, and with it the core's graphics settings, and that takes
#: SAVE_STATE_SLOT (issue 1530). OpenEmux never relaunches a game for either.
FIRST_BUILD_THAT_KEEPS_THE_CONTEXT = 2


def _openemux_build_number(entry):
    """The fork's build number: ``1.22.2-openemux.2`` -> ``2``."""
    return int(entry["version"].split("-openemux.")[1])


class OurBuildKeepsTheGameOnTheToggleTests(unittest.TestCase):
    def test_every_platform_ships_a_build_that_keeps_the_context(self):
        for name, entry in _artifacts().items():
            with self.subTest(artifact=name):
                self.assertGreaterEqual(
                    _openemux_build_number(entry), FIRST_BUILD_THAT_KEEPS_THE_CONTEXT
                )

    def test_the_flatpak_builds_the_same_tag(self):
        flatpak = (
            Path(__file__).resolve().parents[1]
            / "packaging/flatpak/io.github.guilhermefeitosa66.OpenEmux.yaml"
        ).read_text(encoding="utf-8")
        versions = {entry["version"] for entry in _artifacts().values()}
        self.assertEqual(len(versions), 1)
        self.assertIn(f"tag: v{versions.pop()}\n", flatpak)


class OurBuildHasTheScreenLayoutHotkeyTests(unittest.TestCase):
    def test_every_platform_ships_the_build_the_ds_bar_needs(self):
        # Issue 1574: the DS and 3DS bar's "Screen layout" is a hotkey of ours.
        from openemux.core.retroarch_build import SCREEN_LAYOUT_REVISION

        for name, entry in _artifacts().items():
            with self.subTest(artifact=name):
                self.assertGreaterEqual(_openemux_build_number(entry), SCREEN_LAYOUT_REVISION)


class ProvenanceTests(unittest.TestCase):
    def test_every_artifact_records_where_it_came_from(self):
        for name, entry in _artifacts().items():
            with self.subTest(artifact=name):
                for field in REQUIRED_FIELDS:
                    self.assertIn(field, entry)
                    self.assertIsNotNone(
                        entry[field], f"{name}.{field} is null; it cannot be fetched"
                    )

    def test_the_url_names_the_version_it_claims(self):
        # A recorded version that the URL does not serve is a version nobody
        # can reproduce -- which is what the Linux entry was until issue #328.
        # Ours names the upstream version it is built on (issue 1557).
        for name, entry in _artifacts().items():
            with self.subTest(artifact=name):
                self.assertIn(_upstream_version(entry), entry["url"])

    def test_both_hashes_are_recorded_for_a_tree(self):
        # sha256 pins the download; tree_sha256 pins what unpacking it
        # produced, which is what ships and the only one --verify can still
        # check once the download cache is gone.
        for name, entry in _artifacts().items():
            with self.subTest(artifact=name):
                self.assertRegex(entry["sha256"], r"^[0-9a-f]{64}$")
                self.assertRegex(entry["tree_sha256"], r"^[0-9a-f]{64}$")
                self.assertNotEqual(entry["sha256"], entry["tree_sha256"])

    def test_nothing_is_committed_to_git(self):
        # Both are directory trees of loose binaries -- 29 MiB and 556 MiB --
        # and git history carries them forever, for every clone on every
        # platform (issues #118, #328).
        gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
        for name, entry in _artifacts().items():
            with self.subTest(artifact=name):
                self.assertFalse(entry["committed"])
                self.assertIn(f"{entry['dest']}/", gitignore)


class LinuxArtifactTests(unittest.TestCase):
    """The entry that replaced the committed AppImage (issue #328)."""

    def setUp(self):
        self.entry = _artifacts()["linux-x86_64"]

    def test_it_is_the_upstream_archive_unwrapped(self):
        self.assertEqual(self.entry["kind"], "appimage-in-7z")
        self.assertTrue(self.entry["url"].startswith("https://buildbot.libretro.com/"))
        self.assertIn("/linux/x86_64/", self.entry["url"])

    def test_the_entrypoint_is_the_binary_the_launcher_execs(self):
        from openemux.core.platform import VENDORED_RETROARCH

        vendored = f"{self.entry['dest']}/{self.entry['entrypoint']}"
        # Only meaningful on a Linux x86_64 checkout; elsewhere the app points
        # at that platform's own artifact and this entry is not the one it uses.
        if VENDORED_RETROARCH.startswith("vendors/RetroArch-Linux-x86_64/"):
            self.assertEqual(vendored, VENDORED_RETROARCH)
        self.assertEqual(self.entry["entrypoint"], "usr/bin/retroarch")

    def test_no_appimage_is_vendored_any_more(self):
        # The acceptance criterion of issue #328: no Linux artifact ships one.
        for name, entry in _artifacts().items():
            with self.subTest(artifact=name):
                self.assertFalse(entry["dest"].endswith(".AppImage"))


class WindowsArtifactTests(unittest.TestCase):
    """Windows ships RetroArch with OpenEmux patches (issue 1559)."""

    def setUp(self):
        self.entry = _artifacts()["win64"]

    def test_it_is_openemuxs_build_from_the_fork(self):
        version = self.entry["version"]
        self.assertRegex(version, r"^\d+\.\d+\.\d+-openemux\.\d+$")
        tag = f"v{version}"
        # The release asset of the fork's tag: upstream's RetroArch.7z tree
        # with retroarch.exe swapped, so it unpacks like the buildbot archive.
        self.assertEqual(self.entry["kind"], "archive-7z")
        self.assertEqual(
            self.entry["url"],
            f"{FORK}/releases/download/{tag}/RetroArch-Win64-openemux.7z",
        )
        self.assertEqual(self.entry["license"], "GPL-3.0-or-later")

    def test_it_names_its_corresponding_source(self):
        # GPLv3 section 6: the tag's tree plus the workflow that built it.
        tag = f"v{self.entry['version']}"
        self.assertEqual(self.entry["source"], f"{FORK}/tree/{tag}")
        # Pinned to the commit that built the asset, never a branch: a branch
        # head moves on, and the link in every installer already shipped
        # would stop describing the binary in it.
        self.assertRegex(self.entry["build_recipe"], rf"^{FORK}/blob/[0-9a-f]{{40}}/")
        self.assertTrue(
            self.entry["build_recipe"].endswith("/.github/workflows/openemux-windows.yml")
        )
        self.assertIn("with OpenEmux patches", self.entry["description"])

    def test_the_entrypoint_is_the_exe_the_launcher_runs_on_windows(self):
        vendored = f"{self.entry['dest']}/{self.entry['entrypoint']}"
        source = (REPO_ROOT / "src" / "openemux" / "core" / "platform.py").read_text(
            encoding="utf-8"
        )
        self.assertEqual(vendored, "vendors/RetroArch-Win64/retroarch.exe")
        self.assertIn('"vendors/RetroArch-Win64/retroarch.exe"', source)


class MacosArtifactTests(unittest.TestCase):
    """The RetroArch both macOS .dmg files carry (issues 1110 and 1560)."""

    def setUp(self):
        self.entry = _artifacts()["macos-universal"]

    def test_it_is_openemuxs_universal_build_from_the_fork(self):
        # One bundle for Apple Silicon and Intel (issue 1110): libretro's
        # universal RetroArch_Metal.app with OpenEmux's universal binary in it,
        # re-signed ad hoc, in a .dmg the vendor script unpacks like libretro's.
        version = self.entry["version"]
        self.assertRegex(version, r"^\d+\.\d+\.\d+-openemux\.\d+$")
        self.assertEqual(self.entry["kind"], "app-in-dmg")
        self.assertEqual(
            self.entry["url"],
            f"{FORK}/releases/download/v{version}/RetroArch-macOS-openemux.dmg",
        )
        self.assertEqual(self.entry["license"], "GPL-3.0-or-later")
        self.assertIn("with OpenEmux patches", self.entry["description"])

    def test_it_names_its_corresponding_source(self):
        # GPLv3 section 6: the tag's tree, the workflow that built it, pinned
        # to its commit, and libretro's prebuilt Apple dependencies it links
        # statically, pinned to theirs.
        tag = f"v{self.entry['version']}"
        self.assertEqual(self.entry["source"], f"{FORK}/tree/{tag}")
        self.assertRegex(self.entry["build_recipe"], rf"^{FORK}/blob/[0-9a-f]{{40}}/")
        self.assertTrue(
            self.entry["build_recipe"].endswith("/.github/workflows/openemux-macos.yml")
        )
        self.assertRegex(
            self.entry["build_deps"],
            r"^https://github\.com/libretro/retroarch-apple-deps/tree/[0-9a-f]{40}$",
        )

    def test_it_is_the_same_version_as_the_other_platforms(self):
        # The same upstream release everywhere, patched or not (issue 1557).
        versions = {_upstream_version(entry) for entry in _artifacts().values()}
        self.assertEqual(versions, {_upstream_version(self.entry)})

    def test_the_entrypoint_is_the_binary_the_launcher_execs_on_macos(self):
        # Read from the source rather than imported: platform.py picks the path
        # at import time, for the host the suite runs on.
        vendored = f"{self.entry['dest']}/{self.entry['entrypoint']}"
        source = (REPO_ROOT / "src" / "openemux" / "core" / "platform.py").read_text(
            encoding="utf-8"
        )
        self.assertIn(f'"{vendored}"\n    if IS_MACOS', source)

    def test_the_licence_ships_beside_it_in_the_app(self):
        build = (REPO_ROOT / "packaging" / "macos" / "build.sh").read_text(encoding="utf-8")
        self.assertIn("vendors/RetroArch-COPYING", build)
        self.assertIn(f"VENDORED={self.entry['dest']}/RetroArch.app", build)


class ArchitectureTests(unittest.TestCase):
    def test_there_is_no_arm_artifact_to_fetch(self):
        # libretro publishes none, so `make vendor-retroarch` on a Pi must be a
        # no-op rather than a failure -- and must never fetch the x86_64 one
        # (issue #119).
        self.assertNotIn("linux-aarch64", _artifacts())

    def test_the_default_artifact_is_named_for_this_machine(self):
        # The whole suite runs on Windows and on ARM runners too, so the
        # machine is faked rather than read -- which is also the only way to
        # cover the ARM answer from an x86_64 desktop.
        script = _load_script()

        for machine, expected in (
            ("x86_64", "linux-x86_64"),
            ("aarch64", "linux-aarch64"),
        ):
            with self.subTest(machine=machine):
                with unittest.mock.patch.object(script.sys, "platform", "linux"), \
                        unittest.mock.patch.object(
                            script.platform, "machine", lambda m=machine: m
                        ):
                    self.assertEqual(script.default_artifact_name(), expected)

        with unittest.mock.patch.object(script.sys, "platform", "win32"):
            self.assertEqual(script.default_artifact_name(), "win64")
        # One universal bundle, whichever Mac.
        with unittest.mock.patch.object(script.sys, "platform", "darwin"):
            self.assertEqual(script.default_artifact_name(), "macos-universal")


class OurLinuxBuildTests(unittest.TestCase):
    """Issue 1557: the Linux tree runs RetroArch with OpenEmux patches."""

    FORK = "https://github.com/guilhermefeitosa66/openemux-retroarch"

    def setUp(self):
        self.entry = _artifacts()["linux-x86_64"]
        self.binary = self.entry["patched_binary"]

    def test_the_version_says_it_is_ours(self):
        self.assertRegex(self.entry["version"], r"^\d+\.\d+\.\d+-openemux\.\d+$")
        self.assertIn("with OpenEmux patches", self.entry["description"])

    def test_the_source_is_the_forks_tag_of_that_version(self):
        # GPLv3 corresponding source: the tag the binary was built from.
        tag = f"v{self.entry['version']}"
        self.assertEqual(self.entry["source"], f"{self.FORK}/tree/{tag}")
        self.assertEqual(self.binary["url"],
                         f"{self.FORK}/releases/download/{tag}/retroarch-linux-x86_64")
        self.assertTrue(self.binary["built_by"].startswith(f"{self.FORK}/actions/runs/"))
        # The recipe that built it, pinned to a commit like Windows' one.
        self.assertRegex(self.entry["build_recipe"], rf"^{self.FORK}/blob/[0-9a-f]{{40}}/")
        self.assertTrue(self.entry["build_recipe"].endswith("/.github/workflows/openemux-linux.yml"))

    def test_only_the_binary_is_replaced_and_its_hash_is_pinned(self):
        self.assertEqual(self.binary["path"], self.entry["entrypoint"])
        self.assertRegex(self.binary["sha256"], r"^[0-9a-f]{64}$")
        self.assertGreater(self.binary["size"], 0)
        # The tree is still unpacked from libretro's own archive.
        self.assertTrue(self.entry["url"].startswith("https://buildbot.libretro.com/"))
        self.assertEqual(self.entry["license"], "GPL-3.0-or-later")

    def test_the_licence_ships_unchanged(self):
        licence = _manifest()["retroarch_licence"]
        self.assertTrue(licence["source"].endswith(f"/v{_upstream_version(self.entry)}/COPYING"))

    def test_its_cache_name_differs_from_the_archives(self):
        script = _load_script()
        self.assertNotEqual(script.cache_path("linux-x86_64", self.entry["url"]),
                            script.cache_path("linux-x86_64", self.binary["url"]))


class PatchedBinaryTests(unittest.TestCase):
    """``vendor_retroarch.apply_patched_binary`` against a fake tree and download."""

    def setUp(self):
        import tempfile

        self.script = _load_script()
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        root = Path(self._dir.name)
        self.tree = root / "tree"
        (self.tree / "usr" / "bin").mkdir(parents=True)
        (self.tree / "usr" / "bin" / "retroarch").write_bytes(b"upstream")
        self.ours = b"ours, with the patches"
        import hashlib

        self.entry = {"patched_binary": {
            "path": "usr/bin/retroarch", "url": "https://example.invalid/retroarch-linux-x86_64",
            "size": len(self.ours), "sha256": hashlib.sha256(self.ours).hexdigest()}}
        patcher = unittest.mock.patch.object(self.script, "CACHE_DIR", root / "cache")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.downloads = []

    def fake_download(self, payload=None):
        def download(url, dest, expected_size=None):
            self.downloads.append(url)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(self.ours if payload is None else payload)
            return dest
        return unittest.mock.patch.object(self.script, "download", side_effect=download)

    def test_an_entry_without_one_changes_nothing(self):
        self.assertIsNone(self.script.apply_patched_binary("x", {}, self.tree))
        self.assertEqual((self.tree / "usr/bin/retroarch").read_bytes(), b"upstream")

    def test_the_binary_replaces_upstreams_and_is_executable(self):
        with self.fake_download():
            target = self.script.apply_patched_binary("linux-x86_64", self.entry, self.tree)
        self.assertEqual(target.read_bytes(), self.ours)
        # The mode it is given, asked of chmod: Windows keeps no execute bit
        # to read back, and the Linux tree is never vendored there anyway.
        with self.fake_download(), \
                unittest.mock.patch.object(type(target), "chmod", autospec=True) as chmod:
            self.script.apply_patched_binary("linux-x86_64", self.entry, self.tree)
        chmod.assert_called_once_with(target, 0o755)
        self.assertEqual(self.downloads[0], self.entry["patched_binary"]["url"])

    def test_a_good_cached_copy_is_reused(self):
        with self.fake_download():
            self.script.apply_patched_binary("linux-x86_64", self.entry, self.tree)
            self.script.apply_patched_binary("linux-x86_64", self.entry, self.tree)
        self.assertEqual(len(self.downloads), 1)

    def test_a_download_that_does_not_hash_right_is_refused_and_dropped(self):
        with self.fake_download(b"tampered"), self.assertRaises(self.script.VendorError):
            self.script.apply_patched_binary("linux-x86_64", self.entry, self.tree)
        self.assertEqual((self.tree / "usr/bin/retroarch").read_bytes(), b"upstream")
        cached = self.script.cache_path("linux-x86_64", self.entry["patched_binary"]["url"])
        self.assertFalse(cached.exists())

    def test_no_recorded_hash_is_an_error_never_trust_on_first_use(self):
        del self.entry["patched_binary"]["sha256"]
        with self.fake_download(), self.assertRaises(self.script.VendorError):
            self.script.apply_patched_binary("linux-x86_64", self.entry, self.tree)
        self.assertEqual(self.downloads, [])

    def test_a_tree_without_the_binary_is_an_error(self):
        (self.tree / "usr/bin/retroarch").unlink()
        with self.fake_download(), self.assertRaises(self.script.VendorError):
            self.script.apply_patched_binary("linux-x86_64", self.entry, self.tree)

    def test_fetch_applies_it_before_the_tree_is_hashed(self):
        calls = []
        entry = {"kind": "appimage-in-7z", "url": "https://example.invalid/RetroArch.7z",
                 "dest": "vendors/fake", "committed": False, "description": "fake",
                 "entrypoint": None, "sha256": None, "tree_sha256": None}
        with unittest.mock.patch.object(self.script, "download"), \
                unittest.mock.patch.object(self.script, "sha256_file", return_value="a" * 64), \
                unittest.mock.patch.object(self.script, "extract", side_effect=lambda *a: calls.append("extract")), \
                unittest.mock.patch.object(self.script, "apply_patched_binary",
                                           side_effect=lambda *a: calls.append("patch")), \
                unittest.mock.patch.object(self.script, "sha256_tree",
                                           side_effect=lambda *a: calls.append("hash") or "b" * 64), \
                unittest.mock.patch.object(self.script, "save_manifest"), \
                unittest.mock.patch.object(self.script, "REPO_ROOT", Path(self._dir.name)):
            self.script.fetch("fake", entry, {}, record=True)
        self.assertEqual(calls, ["extract", "patch", "hash"])


class CacheNamingTests(unittest.TestCase):
    def test_each_artifact_caches_its_download_under_its_own_name(self):
        # libretro publishes every platform's archive as RetroArch.7z, so keyed
        # on the URL's basename alone the Windows and Linux downloads are the
        # same file and each fetch overwrites the other.
        script = _load_script()
        paths = {
            name: script.cache_path(name, entry["url"])
            for name, entry in _artifacts().items()
        }
        self.assertEqual(len(set(paths.values())), len(paths))
        for name, path in paths.items():
            with self.subTest(artifact=name):
                self.assertIn(name, path.name)


class VerifyChecksTheRightHashTests(unittest.TestCase):
    """`make verify-vendors` failed on a tree that was exactly right."""

    def test_a_tree_is_checked_against_the_tree_hash(self):
        script = _load_script()
        entry = {"kind": "archive-7z", "sha256": "a" * 64, "tree_sha256": "b" * 64}
        self.assertTrue(script.unpacks_to_a_tree(entry))
        self.assertEqual(script.recorded_digest(entry), "b" * 64)

    def test_a_plain_file_is_still_checked_against_its_own_hash(self):
        script = _load_script()
        entry = {"kind": "file", "sha256": "a" * 64}
        self.assertFalse(script.unpacks_to_a_tree(entry))
        self.assertEqual(script.recorded_digest(entry), "a" * 64)


def _load_script():
    """scripts/vendor_retroarch.py, which is not importable as a package."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("vendor_retroarch", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


if __name__ == "__main__":
    unittest.main()
