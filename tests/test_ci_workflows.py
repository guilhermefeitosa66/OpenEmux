"""The workflows in .github/ are release infrastructure, so the suite guards them.

Nothing here runs CI; these are cheap structural assertions about the workflow
files themselves, which no other check covers. The one they exist for: for a
year no job ever built a package, so a broken .deb/.rpm/AppImage/Flatpak was
only discovered on release day, with the release already half-done (issue #241).
"""

import re
import unittest
from pathlib import Path

import yaml

from tests.test_msys2_packages import load_msys2_packages

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_DIR = REPO_ROOT / ".github/workflows"

msys2 = load_msys2_packages()


def _workflow(name):
    text = (WORKFLOW_DIR / name).read_text(encoding="utf-8")
    # PyYAML reads the `on:` key as the boolean True (YAML 1.1); keep the raw
    # text around for the assertions that care about it.
    return yaml.safe_load(text), text


class PackagesWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.data, self.text = _workflow("packages.yml")

    def test_every_format_the_release_ships_is_built(self):
        # Derived from the tree, not from a list kept here: a seventh format
        # added under packaging/ with no CI job should fail this.
        formats = {
            path.parent.name
            for path in (REPO_ROOT / "packaging").glob("*/build.sh")
        }
        # The one recipe that is not a release format: the AUR's openemux-git
        # builds from GitHub, ships nothing in dist/ and is published by hand
        # (issue #986). Named here so an eighth directory still fails.
        self.assertIn("aur", formats)
        formats.discard("aur")
        # The macOS .dmg is built by macos.yml, dispatched by hand at release
        # time, and never here (issue 1110): see MacosWorkflowTests.
        self.assertIn("macos", formats)
        formats.discard("macos")
        self.assertEqual(
            formats, {"appimage", "deb", "rpm", "arch", "flatpak", "windows"}
        )
        for fmt in sorted(formats):
            with self.subTest(format=fmt):
                self.assertIn(f'"{fmt}"', self.text)

    def _plan(self, event, choice=""):
        """Run the plan step's own script, the way the workflow runs it."""
        import json
        import subprocess
        import textwrap

        marker = 'python3 - "$EVENT" "$CHOICE" <<\'PY\' >> "$GITHUB_OUTPUT"\n'
        body = self.text.split(marker)[1].split("\n          PY\n")[0]
        result = subprocess.run(
            ["python3", "-c", textwrap.dedent(body), event, choice],
            capture_output=True, text=True, check=True,
        )
        line = next(l for l in result.stdout.splitlines() if l.startswith("jobs="))
        return [(j["target"], j["arch"]) for j in json.loads(line[len("jobs="):])]

    def test_pull_requests_build_the_two_cheap_formats_on_both_arches(self):
        # The ARM leg especially: nobody builds it by hand, so it is the one
        # that would regress in silence (issue #119).
        self.assertEqual(
            sorted(self._plan("pull_request")),
            [("deb", "aarch64"), ("deb", "x86_64"),
             ("rpm", "aarch64"), ("rpm", "x86_64")],
        )

    def test_the_scheduled_run_builds_every_format_for_every_architecture(self):
        planned = sorted(self._plan("schedule"))
        self.assertEqual(planned, sorted([
            ("appimage", "x86_64"), ("appimage", "aarch64"),
            ("deb", "x86_64"), ("deb", "aarch64"),
            ("flatpak", "x86_64"), ("flatpak", "aarch64"),
            ("rpm", "x86_64"), ("rpm", "aarch64"),
            # x86_64 only: the official archlinux image is amd64-only, and
            # nothing cross-builds a Windows bundle from ARM.
            ("arch", "x86_64"),
            ("windows", "x86_64"),
        ]))
        self.assertIn("schedule", self.text)

    def test_there_is_no_windows_bundle_for_arm(self):
        # Out of scope in the issue, and nothing cross-builds one from ARM.
        for event, choice in (("schedule", ""), ("workflow_dispatch", "all"),
                              ("workflow_dispatch", "aarch64")):
            with self.subTest(event=event, choice=choice):
                self.assertNotIn(("windows", "aarch64"), self._plan(event, choice))

    def test_there_is_no_arch_package_for_arm(self):
        # The PKGBUILD itself declares aarch64 and `makepkg` builds it on Arch
        # Linux ARM; what does not exist is a container to build it in --
        # the official `archlinux` image publishes amd64 only.
        for event, choice in (("schedule", ""), ("workflow_dispatch", "all"),
                              ("workflow_dispatch", "aarch64")):
            with self.subTest(event=event, choice=choice):
                self.assertNotIn(("arch", "aarch64"), self._plan(event, choice))

    def test_a_dispatch_can_ask_for_arm_alone(self):
        self.assertEqual(
            sorted(self._plan("workflow_dispatch", "aarch64")),
            [("appimage", "aarch64"), ("deb", "aarch64"),
             ("flatpak", "aarch64"), ("rpm", "aarch64")],
        )

    def test_the_arm_jobs_run_on_an_arm_runner(self):
        # A "build ARM on ARM" job scheduled onto an x86_64 runner produces an
        # x86_64 package with an ARM name, which is the worst of both.
        self.assertIn("ubuntu-24.04-arm", self.text)
        self.assertEqual(self.data["jobs"]["build"]["runs-on"],
                         "${{ matrix.runs-on }}")

    def test_every_bundled_emulator_is_fetched_first(self):
        # Nothing is committed to git: the Windows bundle needs a 193 MiB
        # download and the three x86_64 Linux formats a 171 MiB one, so each of
        # them needs a step before packaging/build.sh. Without it the build
        # stops at that script's guard, after the Docker image has been built
        # (issues #118, #328).
        steps = self.data["jobs"]["build"]["steps"]
        names = [step.get("name", "") for step in steps]
        fetch = next(
            (step for step in steps if "vendor-retroarch" in str(step.get("run", ""))),
            None,
        )
        self.assertIsNotNone(fetch, "nothing fetches the vendored RetroArch")
        # Named, not inferred. `make vendor-retroarch` takes the artifact for
        # the host it runs on, and every runner here is Linux -- so the Windows
        # leg has to ask for win64 by name or it fetches the Linux tree and
        # stops at its own guard twenty seconds later.
        self.assertIn("vendor-retroarch-win64", str(fetch["run"]))
        self.assertIn("make vendor-retroarch\n", str(fetch["run"]))
        build = next(
            index for index, step in enumerate(steps)
            if "./packaging/build.sh" in str(step.get("run", ""))
        )
        self.assertLess(names.index(fetch["name"]), build)

    def test_the_formats_that_bundle_nothing_skip_the_download(self):
        # The Flatpak launches the host's org.libretro.RetroArch, and libretro
        # publishes no ARM build at all -- so neither has anything to fetch,
        # and a 171 MiB download on those legs would be pure waste.
        steps = self.data["jobs"]["build"]["steps"]
        decide = next(
            step for step in steps if step.get("id") == "bundles"
        )
        run = str(decide["run"])
        self.assertIn("windows:*", run)
        self.assertIn("appimage:x86_64|deb:x86_64|rpm:x86_64", run)
        for step in steps:
            if "vendor-retroarch" in str(step.get("run", "")) or step.get("id") == "bundles":
                continue
            if "7zip" in str(step.get("run", "")) or "actions/cache" in str(step.get("uses", "")):
                self.assertEqual(
                    step.get("if"), "steps.bundles.outputs.artifact != ''",
                    f"{step.get('name')} runs on legs that bundle no emulator",
                )

    def test_make_windows_fetches_what_it_needs(self):
        # Same trap, on the maintainer's side: the docs said `make
        # vendor-retroarch` before `make windows`, which on Linux fetches the
        # wrong artifact. The dependency makes the build self-serve.
        makefile = (REPO_ROOT / "Makefile").read_text(encoding="utf-8")
        self.assertIn("windows: vendor-retroarch-win64", makefile)
        self.assertIn("vendor_retroarch.py win64", makefile)

    def test_one_broken_format_does_not_hide_the_others(self):
        self.assertIs(self.data["jobs"]["build"]["strategy"]["fail-fast"], False)

    def test_the_artifacts_are_uploaded(self):
        steps = self.data["jobs"]["build"]["steps"]
        upload = [s for s in steps if str(s.get("uses", "")).startswith("actions/upload-artifact")]
        self.assertTrue(upload, "a CI build nobody can download is a build nobody tests")
        # A *successful* build that produced nothing is a broken job, and must
        # say so. A failed one legitimately has nothing to hand back, and
        # turning that into a second error would bury the first.
        self.assertIn("'error'", str(upload[0]["with"]["if-no-files-found"]))
        self.assertEqual(upload[0].get("if"), "always()",
                         "an artifact thrown away on failure is a diagnosis "
                         "nobody can make")

    def test_the_build_goes_through_the_shared_entry_point(self):
        # packaging/build.sh is what a maintainer runs locally, so CI running
        # anything else would test a path no release ever takes.
        steps = self.data["jobs"]["build"]["steps"]
        self.assertTrue(
            any("./packaging/build.sh" in str(step.get("run", "")) for step in steps)
        )


class MacosWorkflowTests(unittest.TestCase):
    """The macOS beta's own workflow (issue 1110).

    macOS runners are the costly ones and nobody on the project can look at
    what they produce, so the .dmg files are built once per release, when the
    maintainer dispatches this workflow, and at no other time.
    """

    def setUp(self):
        self.data, self.text = _workflow("macos.yml")
        # PyYAML reads `on:` as True (YAML 1.1).
        self.triggers = self.data.get("on", self.data.get(True))

    def test_only_a_manual_dispatch_starts_it(self):
        self.assertEqual(set(self.triggers), {"workflow_dispatch"})
        inputs = self.triggers["workflow_dispatch"]["inputs"]
        self.assertEqual(set(inputs), {"release_tag"})
        self.assertEqual(inputs["release_tag"]["default"], "")

    def test_no_other_workflow_starts_a_macos_runner(self):
        for path in sorted(WORKFLOW_DIR.glob("*.yml")):
            if path.name == "macos.yml":
                continue
            with self.subTest(workflow=path.name):
                text = path.read_text(encoding="utf-8")
                self.assertNotIn("make dmg", text)
                self.assertNotIn("build.sh macos", text)
                if path.name == "macos-toolchain.yml":
                    # The Intel toolchain is built on a macOS runner too, and
                    # MacosToolchainWorkflowTests holds it to a manual dispatch.
                    continue
                self.assertNotRegex(text, r"macos-\d", "a macOS runner outside macos.yml")

    def test_only_the_intel_leg_takes_the_prebuilt_toolchain(self):
        steps = self.data["jobs"]["build"]["steps"]
        macports = next(s for s in steps if "(MacPorts)" in s.get("name", ""))
        self.assertEqual(macports["if"], "matrix.deps == 'macports'")
        self.assertEqual(macports["run"].strip(), "packaging/macos/macports-toolchain.sh install")
        self.assertEqual(macports["env"]["GH_TOKEN"], "${{ github.token }}")
        # Every version pin lives in install-macports.sh, which the key hashes:
        # a pin in the workflow would build something the key does not describe.
        self.assertNotIn("MACPORTS_VERSION", self.text)
        legs = {leg["arch"]: leg["deps"] for leg in self.data["jobs"]["build"]["strategy"]["matrix"]["include"]}
        self.assertEqual(legs, {"arm64": "homebrew", "x86_64": "macports"})

    def test_the_log_lists_the_bundled_libraries(self):
        steps = self.data["jobs"]["build"]["steps"]
        listing = next(s for s in steps if s.get("name") == "List the bundled libraries")
        self.assertEqual(listing["if"], "always()")
        self.assertIn("OpenEmux.app -name '*.dylib'", listing["run"])

    def test_packages_yml_has_no_macos_target(self):
        _, text = _workflow("packages.yml")
        self.assertNotIn("macos", text.lower())
        self.assertNotIn("release_tag", text)

    def test_both_architectures_are_built_on_their_own_runner(self):
        build = self.data["jobs"]["build"]
        self.assertFalse(build["strategy"]["fail-fast"])
        legs = {leg["arch"]: leg["runner"] for leg in build["strategy"]["matrix"]["include"]}
        # macos-15 is the oldest Apple Silicon image left; macos-15-intel the only
        # Intel one left. Each sets the oldest macOS its .dmg runs on.
        self.assertEqual(legs, {"arm64": "macos-15", "x86_64": "macos-15-intel"})
        self.assertEqual(build["runs-on"], "${{ matrix.runner }}")

    def test_the_build_checks_out_the_release_tag(self):
        steps = self.data["jobs"]["build"]["steps"]
        checkout = next(s for s in steps if str(s.get("uses", "")).startswith("actions/checkout"))
        self.assertEqual(checkout["with"]["ref"], "${{ inputs.release_tag }}")

    def test_the_build_fetches_retroarch_and_requires_it(self):
        steps = self.data["jobs"]["build"]["steps"]
        runs = [str(s.get("run", "")) for s in steps]
        fetch = next(i for i, r in enumerate(runs) if "make vendor-retroarch" in r)
        build = next(i for i, r in enumerate(runs) if "make dmg" in r)
        self.assertLess(fetch, build)
        self.assertEqual(steps[build]["env"]["OPENEMUX_REQUIRE_RETROARCH"], "1")

    def test_each_architecture_uploads_its_dmg(self):
        steps = self.data["jobs"]["build"]["steps"]
        upload = next(s for s in steps if str(s.get("uses", "")).startswith("actions/upload-artifact"))
        self.assertEqual(upload["with"]["name"], "openemux-macos-${{ matrix.arch }}")
        self.assertEqual(upload["with"]["path"], "dist/*.dmg")
        self.assertIn("'error'", str(upload["with"]["if-no-files-found"]))

    def test_only_the_attach_job_can_write_to_the_release(self):
        self.assertEqual(self.data["permissions"], {"contents": "read"})
        self.assertNotIn("permissions", self.data["jobs"]["build"])
        attach = self.data["jobs"]["attach"]
        self.assertEqual(attach["permissions"], {"contents": "write"})
        self.assertEqual(attach["needs"], "build")
        self.assertEqual(attach["if"], "inputs.release_tag != ''")
        self.assertNotIn("uses", "".join(str(s) for s in attach["steps"]),
                         "the job holding contents: write runs no third-party action")

    def test_attach_uploads_both_dmgs_with_a_sha256sums_that_lists_them_once(self):
        run = "\n".join(str(step.get("run", "")) for step in self.data["jobs"]["attach"]["steps"])
        for arch in ("arm64", "x86_64"):
            with self.subTest(arch=arch):
                self.assertIn(f"--name openemux-macos-{arch}", run)
                self.assertIn(f'"dist/OpenEmux-${{TAG#v}}-macos-{arch}.dmg"', run)
        self.assertIn("for arch in arm64 x86_64", run)
        self.assertIn("gh release download \"$TAG\" --pattern SHA256SUMS", run)
        self.assertIn("grep -v", run)
        self.assertIn("SHA256SUMS --clobber", run)

    def test_the_sha256sums_update_replaces_and_appends(self):
        # Run the step's own shell with gh and the dist/ files faked: a re-run
        # must list each .dmg once, and the Linux lines must survive.
        import shutil
        import subprocess
        import tempfile

        import sys

        # The step runs on ubuntu-latest; MSYS2's bash does not take this PATH.
        if sys.platform == "win32" or not shutil.which("bash") or not shutil.which("sha256sum"):
            self.skipTest("runs the step's shell as on its Linux runner")
        step = next(
            s for s in self.data["jobs"]["attach"]["steps"] if "SHA256SUMS" in str(s.get("run", ""))
        )
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            bindir = tmp / "bin"
            bindir.mkdir()
            (tmp / "dist").mkdir()
            for arch in ("arm64", "x86_64"):
                (tmp / "dist" / f"OpenEmux-9.9.9-macos-{arch}.dmg").write_bytes(arch.encode())
            old = (
                "aaaa  OpenEmux-9.9.9-x86_64.AppImage\n"
                "bbbb  OpenEmux-9.9.9-macos-arm64.dmg\n"
            )
            # gh: `release download` writes the old SHA256SUMS, `release upload`
            # records its arguments.
            (bindir / "gh").write_text(
                "#!/bin/sh\n"
                'if [ "$2" = download ]; then printf "%s" "$OLD" > sums/SHA256SUMS; fi\n'
                'if [ "$2" = upload ]; then echo "$@" > uploaded; fi\n'
            )
            (bindir / "gh").chmod(0o755)
            env = {
                "PATH": f"{bindir}:/usr/bin:/bin",
                "TAG": "v9.9.9",
                "OLD": old,
            }
            subprocess.run(["bash", "-e", "-c", step["run"]], cwd=tmp, env=env, check=True,
                           capture_output=True)
            sums = (tmp / "SHA256SUMS").read_text().splitlines()
            names = [line.split("  ", 1)[1] for line in sums]
            self.assertEqual(
                names,
                [
                    "OpenEmux-9.9.9-macos-arm64.dmg",
                    "OpenEmux-9.9.9-macos-x86_64.dmg",
                    "OpenEmux-9.9.9-x86_64.AppImage",
                ],
            )
            self.assertNotIn("bbbb  OpenEmux-9.9.9-macos-arm64.dmg", sums)
            uploaded = (tmp / "uploaded").read_text()
            self.assertIn("--clobber", uploaded)
            self.assertIn("macos-x86_64.dmg", uploaded)

    def test_every_job_has_a_time_limit(self):
        for job_id, job in self.data["jobs"].items():
            with self.subTest(job=job_id):
                self.assertIsInstance(job.get("timeout-minutes"), int)


class MacosToolchainWorkflowTests(unittest.TestCase):
    """The prebuilt Intel toolchain (issue 1407): /opt/local compiled once.

    Dispatched by hand like macos.yml, and the archive it publishes is used
    only when it matches the hash pinned in the repository.
    """

    def setUp(self):
        self.data, self.text = _workflow("macos-toolchain.yml")
        self.triggers = self.data.get("on", self.data.get(True))

    def test_only_a_manual_dispatch_starts_it(self):
        self.assertEqual(set(self.triggers), {"workflow_dispatch"})
        self.assertFalse(self.triggers["workflow_dispatch"], "it takes no input")

    def test_it_builds_on_the_runner_of_the_intel_leg(self):
        _, macos = _workflow("macos.yml")
        macos = yaml.safe_load(macos)
        intel = next(
            leg for leg in macos["jobs"]["build"]["strategy"]["matrix"]["include"]
            if leg["arch"] == "x86_64"
        )
        self.assertEqual(self.data["jobs"]["build"]["runs-on"], intel["runner"])

    def test_it_compiles_with_the_same_recipe_and_packs_it(self):
        runs = [str(s.get("run", "")) for s in self.data["jobs"]["build"]["steps"]]
        compile_ = next(i for i, r in enumerate(runs) if "make install-sys-deps-macports" in r)
        pack = next(i for i, r in enumerate(runs) if "macports-toolchain.sh pack" in r)
        self.assertLess(compile_, pack)
        self.assertNotIn("MACPORTS_VERSION", self.text)
        self.assertEqual(
            self.data["jobs"]["build"]["outputs"]["key"], "${{ steps.key.outputs.key }}"
        )

    def test_only_the_publish_job_can_write_to_a_release(self):
        self.assertEqual(self.data["permissions"], {"contents": "read"})
        self.assertNotIn("permissions", self.data["jobs"]["build"])
        publish = self.data["jobs"]["publish"]
        # actions: read lets it download the build job's artifact.
        self.assertEqual(publish["permissions"], {"actions": "read", "contents": "write"})
        self.assertEqual(publish["needs"], "build")
        self.assertTrue(publish["runs-on"].startswith("ubuntu"))
        self.assertNotIn("uses", "".join(str(s) for s in publish["steps"]),
                         "the job holding contents: write runs no third-party action")

    def test_it_publishes_a_pre_release_that_is_never_latest_or_replaced(self):
        run = "\n".join(str(s.get("run", "")) for s in self.data["jobs"]["publish"]["steps"])
        self.assertIn('TAG="macos-toolchain-$KEY"', run)
        self.assertIn("--prerelease --latest=false", run)
        self.assertIn('sha256sum -c "$ASSET.sha256"', run)
        self.assertIn('gh release view "$TAG"', run)
        self.assertNotIn("--clobber", run)
        self.assertIn("GITHUB_STEP_SUMMARY", run)

    def test_every_job_has_a_time_limit(self):
        for job_id, job in self.data["jobs"].items():
            with self.subTest(job=job_id):
                self.assertIsInstance(job.get("timeout-minutes"), int)


class MacportsToolchainScriptTests(unittest.TestCase):
    """packaging/macos/macports-toolchain.sh, run for real against a fake root.

    `gh` and the from-source installer are faked; tar and zstd are the real
    ones. The case the script exists for: an archive whose hash is not the one
    pinned in the repository is never unpacked.
    """

    SCRIPT = REPO_ROOT / "packaging/macos/macports-toolchain.sh"

    def setUp(self):
        import shutil
        import sys
        import tempfile

        if sys.platform == "win32" or not shutil.which("sh") or not shutil.which("zstd") \
                or not shutil.which("tar"):
            self.skipTest("runs the script as on its macOS runner: needs sh, tar and zstd")
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.root = self.tmp / "root"
        self.lock = self.tmp / "toolchain.lock"
        self.releases = self.tmp / "releases"
        self.releases.mkdir()
        # gh release download <tag> --pattern <name> --dir <dir>: copies from
        # releases/<tag>/<name>, fails when there is none, logs its call.
        (self.bin / "gh").write_text(
            "#!/bin/sh\n"
            'echo "$@" >> "$FAKE_LOG"\n'
            'cp "$FAKE_RELEASES/$3/$5" "$7/$5"\n'
        )
        self.from_source = self.tmp / "from-source.sh"
        self.from_source.write_text('#!/bin/sh\necho compiled >> "$FAKE_LOG"\n')
        for exe in (self.bin / "gh", self.from_source):
            exe.chmod(0o755)
        self.log = self.tmp / "log"

    def _run(self, *args, check=True, **extra):
        import os
        import subprocess

        env = {
            "PATH": f"{self.bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
            "MACPORTS_ROOT": str(self.root),
            "MACPORTS_TOOLCHAIN_LOCK": str(self.lock),
            "MACPORTS_FROM_SOURCE": str(self.from_source),
            "MACPORTS_ARCH": "x86_64",
            "MACPORTS_MACOS_MAJOR": "15",
            "SUDO": "",
            "FAKE_LOG": str(self.log),
            "FAKE_RELEASES": str(self.releases),
        }
        env.update(extra)
        return subprocess.run(
            ["sh", str(self.SCRIPT), *args], env=env, capture_output=True, text=True, check=check
        )

    def _log(self):
        return self.log.read_text() if self.log.exists() else ""

    def _key(self, **extra):
        return self._run("key", **extra).stdout.strip()

    def _packed(self):
        """A fake /opt/local packed by the script; returns (key, archive, sha)."""
        prefix = self.root / "opt/local"
        (prefix / "bin").mkdir(parents=True)
        (prefix / "bin/port").write_text("#!/bin/sh\n")
        (prefix / "bin/port").chmod(0o755)
        (prefix / "lib").mkdir()
        (prefix / "lib/libgtk-4.1.dylib").write_bytes(b"gtk")
        for scratch in ("distfiles", "build"):
            (prefix / "var/macports" / scratch).mkdir(parents=True)
            (prefix / "var/macports" / scratch / "junk").write_bytes(b"x" * 100)
        out = self.tmp / "out"
        printed = self._run("pack", str(out)).stdout
        key = self._key()
        archive = out / f"openemux-macports-{key}.tar.zst"
        sha = archive.with_name(archive.name + ".sha256").read_text().split()[0]
        self.assertIn(f"key={key}\n", printed)
        self.assertIn(f"sha256={sha}\n", printed)
        import shutil

        shutil.rmtree(self.root)
        return key, archive, sha

    def _publish(self, key, archive):
        release = self.releases / f"macos-toolchain-{key}"
        release.mkdir()
        (release / archive.name).write_bytes(archive.read_bytes())

    def _pin(self, key, sha):
        self.lock.write_text(f"# comment\nkey={key}\nsha256={sha}\n")

    def test_the_key_names_the_arch_the_macos_and_the_recipe(self):
        key = self._key()
        self.assertRegex(key, r"^x86_64-macos15-[0-9a-f]{12}$")
        self.assertEqual(self._key(), key, "the same recipe gives the same key")
        self.assertNotEqual(self._key(MACPORTS_MACOS_MAJOR="16"), key)
        self.assertNotEqual(self._key(MACPORTS_PORTS_REF="0" * 40), key)
        self.assertNotEqual(self._key(MACPORTS_VERSION="9.9.9"), key)

    def test_the_recipe_pins_the_ports_tree_to_a_commit(self):
        recipe = (REPO_ROOT / "packaging/macos/install-macports.sh").read_text()
        self.assertRegex(recipe, r'MACPORTS_PORTS_REF="\$\{MACPORTS_PORTS_REF:-[0-9a-f]{40}\}"')
        self.assertNotIn("refs/heads/master", recipe)
        # A tree indexed from another commit is fetched again, not reused.
        self.assertIn('"$(cat "$PORTS_MARK" 2>/dev/null)" != "$MACPORTS_PORTS_REF"', recipe)
        self.assertIn('| sudo tee "$PORTS_MARK"', recipe)
        self.assertRegex(recipe, r'MACPORTS_VERSION="\$\{MACPORTS_VERSION:-\d+\.\d+\.\d+\}"')

    def test_pack_leaves_the_build_scratch_out_and_writes_a_checkable_hash(self):
        import subprocess

        key, archive, sha = self._packed()
        listing = subprocess.run(
            f"zstd -dc '{archive}' | tar -tf -", shell=True, capture_output=True, text=True,
            check=True,
        ).stdout
        self.assertIn("opt/local/lib/libgtk-4.1.dylib", listing)
        self.assertNotIn("distfiles", listing)
        self.assertNotIn("var/macports/build", listing)
        self.assertRegex(sha, r"^[0-9a-f]{64}$")
        if __import__("shutil").which("sha256sum"):
            subprocess.run(["sha256sum", "-c", archive.name + ".sha256"], cwd=archive.parent,
                           check=True, capture_output=True)

    def test_pack_needs_a_macports_prefix(self):
        result = self._run("pack", str(self.tmp / "out"), check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no MacPorts", result.stderr)

    def test_install_unpacks_the_pinned_toolchain_without_compiling(self):
        key, archive, sha = self._packed()
        self._publish(key, archive)
        self._pin(key, sha)
        github_path = self.tmp / "github_path"
        result = self._run("install", GITHUB_PATH=str(github_path))
        self.assertEqual((self.root / "opt/local/lib/libgtk-4.1.dylib").read_bytes(), b"gtk")
        self.assertNotIn("compiled", self._log())
        self.assertIn(f"release download macos-toolchain-{key} --pattern {archive.name}", self._log())
        self.assertIn("SHA256 checked against the lock", result.stdout)
        self.assertEqual(
            github_path.read_text().split(),
            [f"{self.root}/opt/local/bin", f"{self.root}/opt/local/sbin"],
        )

    def test_install_never_unpacks_an_archive_the_lock_does_not_pin(self):
        key, archive, sha = self._packed()
        self._publish(key, archive)
        self._pin(key, "0" * 64)
        result = self._run("install", check=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn("::error", result.stdout)
        self.assertFalse((self.root / "opt/local").exists(), "nothing unpacked")
        self.assertNotIn("compiled", self._log(), "and nothing compiled over it")

    def test_install_compiles_when_the_lock_is_empty(self):
        self.lock.write_text("key=\nsha256=\n")
        result = self._run("install")
        self.assertIn("::warning", result.stdout)
        self.assertIn("lock is empty", result.stdout)
        self.assertEqual(self._log(), "compiled\n", "no download attempted")

    def test_install_compiles_when_the_lock_is_for_another_recipe(self):
        self._pin("x86_64-macos15-000000000000", "a" * 64)
        result = self._run("install")
        self.assertIn(f"this recipe is {self._key()}", result.stdout)
        self.assertEqual(self._log(), "compiled\n")

    def test_install_compiles_when_the_toolchain_cannot_be_downloaded(self):
        key = self._key()
        self._pin(key, "a" * 64)
        result = self._run("install")
        self.assertIn("Could not download", result.stdout)
        self.assertTrue(self._log().endswith("compiled\n"))
        self.assertFalse((self.root / "opt/local").exists())

    def test_it_says_how_to_use_it(self):
        result = self._run("nonsense", check=False)
        self.assertEqual(result.returncode, 2)
        self.assertIn("usage:", result.stderr)

    def test_the_lock_starts_with_its_two_keys(self):
        lock = (REPO_ROOT / "packaging/macos/macports-toolchain.lock").read_text()
        keys = [line.split("=", 1)[0] for line in lock.splitlines()
                if line and not line.startswith("#")]
        self.assertEqual(keys, ["key", "sha256"])


class TestsWorkflowTests(unittest.TestCase):
    """One Python version and no smoke test let two failure classes pass green."""

    def setUp(self):
        self.data, self.text = _workflow("tests.yml")

    def test_the_suite_also_runs_on_windows(self):
        # Path assumptions are invisible on Linux. Before this job the only way
        # to find one was to build the bundle and run the app by hand, which
        # happened on release day or not at all (issue #118).
        job = self.data["jobs"].get("windows")
        self.assertIsNotNone(job, "nothing runs the suite on Windows")
        self.assertEqual(job["runs-on"], "windows-latest")
        self.assertTrue(
            any("scripts/run_tests.py" in str(step.get("run", "")) for step in job["steps"]),
            "the Windows job does not run the suite",
        )

    def test_the_linux_suite_runs_sharded_under_coverage(self):
        # One runner for CI, `make test` and the devbox (issue 1094): the
        # shards, their displays and the combined coverage floor live there.
        runs = [str(step.get("run", "")) for step in self.data["jobs"]["unittest"]["steps"]]
        suite = [run for run in runs if "scripts/run_tests.py" in run]
        self.assertEqual(len(suite), 1, "the Linux job does not run the suite through the runner")
        self.assertIn("--coverage", suite[0])
        self.assertNotIn("unittest discover", "\n".join(runs))

    def _windows_setup(self):
        job = self.data["jobs"]["windows"]
        return next(
            step for step in job["steps"]
            if str(step.get("uses", "")).startswith("msys2/setup-msys2")
        )

    def test_the_windows_job_uses_the_stack_the_bundle_ships(self):
        # Running against some other Python would test a stack no user has:
        # the bundle is MSYS2's UCRT64 packages, and PyGObject cannot be
        # pip-built under it anyway. Every bundle root is installed, not a
        # hand-picked few, so the WebP and SVG loaders the tests read are the
        # ones users get (issue #527).
        setup = self._windows_setup()
        self.assertEqual(setup["with"]["msystem"], msys2.ENVIRONMENT.upper())
        installed = setup["with"]["install"].split()
        for package in msys2.ROOT_PACKAGES:
            with self.subTest(package=package):
                self.assertIn(package, installed)

    def test_the_windows_job_installs_nothing_from_another_environment(self):
        installed = self._windows_setup()["with"]["install"].split()
        for package in installed:
            with self.subTest(package=package):
                self.assertTrue(
                    package == "make" or package.startswith(msys2.PACKAGE_PREFIX),
                    f"{package} is not a {msys2.ENVIRONMENT} package",
                )

    def test_the_windows_job_cannot_pass_with_a_failed_step(self):
        # A package that cannot be installed has to turn the job red: that is
        # the only reason the two-week MINGW64 outage was visible at all.
        job = self.data["jobs"]["windows"]
        self.assertNotIn("continue-on-error", job)
        for step in job["steps"]:
            with self.subTest(step=step.get("name")):
                self.assertNotIn("continue-on-error", step)

    def test_the_windows_job_installs_the_cairo_the_bundle_ships(self):
        # This job takes MSYS2's updates, and cairo 1.18.6-1 once aborted GTK 4
        # at the first window it presented -- exit code 3, no failing test, a
        # third of the way into the suite, on every branch at once. It installs
        # the cairo named by the bundle's lock instead: one version rather than
        # two that can drift, and it moves the day the lock moves.
        job = self.data["jobs"]["windows"]
        run = " ".join(str(step.get("run", "")) for step in job["steps"])
        self.assertIn("packaging/windows/packages.lock", run)
        self.assertIn(msys2.PACKAGE_PREFIX + "cairo", run)
        self.assertIn("pacman -U", run)

    def test_the_matrix_covers_every_supported_python(self):
        # pyproject promises >= 3.10 and the .rpm requires python3 >= 3.10;
        # CI ran 3.12 alone, so the floor the project advertises was never
        # exercised and the maintainer's own 3.10 venv broke on code CI liked.
        pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('requires-python = ">=3.10"', pyproject)
        versions = self.data["jobs"]["unittest"]["strategy"]["matrix"]["python-version"]
        self.assertEqual(versions, ["3.10", "3.11", "3.12", "3.13"])

    def test_one_python_version_failing_does_not_cancel_the_rest(self):
        self.assertIs(self.data["jobs"]["unittest"]["strategy"]["fail-fast"], False)

    def test_only_one_version_publishes_the_badge(self):
        # Four jobs computing and uploading the same payload would race for no
        # gain. Every badge step in the matrix job carries the condition, not
        # just the first one.
        steps = self.data["jobs"]["unittest"]["steps"]
        badge = [s for s in steps if "badge" in s["name"].lower()]
        self.assertTrue(badge, "nothing in the test job produces the badge data")
        for step in badge:
            with self.subTest(step=step["name"]):
                self.assertIn("matrix.python-version == '3.12'", step["if"])

    def test_the_workflow_is_read_only_by_default(self):
        # Stated in the file rather than inherited from a repository setting
        # somebody could flip without touching this workflow.
        self.assertEqual(self.data["permissions"], {"contents": "read"})

    def test_the_badge_push_does_not_share_a_job_with_the_test_run(self):
        # `contents: write` used to sit on the whole unittest job, so the token
        # that can force-push to this repository was held while that job
        # installed the pull request's dependencies and ran its test suite. A
        # fork gets a read-only token whatever the workflow asks for, but an
        # internal branch does not, and there is no reason to run anybody's
        # code next to a write token. The push now lives in a job that checks
        # nothing out and never runs on a pull request.
        jobs = self.data["jobs"]
        self.assertNotIn(
            "write",
            str(jobs["unittest"].get("permissions", "")),
            "the job that runs the suite must not hold a write token",
        )

        badge = jobs["badge"]
        self.assertEqual(badge["permissions"], {"contents": "write"})
        self.assertIn("github.event_name == 'push'", badge["if"])
        self.assertIn("refs/heads/develop", badge["if"])
        self.assertFalse(
            any("actions/checkout" in str(s.get("uses", "")) for s in badge["steps"]),
            "the badge job must not check the repository out",
        )

    def test_the_badge_data_reaches_the_job_that_pushes_it(self):
        # The two halves are joined by an artifact name; a rename on one side
        # alone would leave the badge silently frozen at its last value.
        upload = next(
            s for s in self.data["jobs"]["unittest"]["steps"]
            if str(s.get("uses", "")).startswith("actions/upload-artifact")
        )
        download = next(
            s for s in self.data["jobs"]["badge"]["steps"]
            if str(s.get("uses", "")).startswith("actions/download-artifact")
        )
        self.assertEqual(upload["with"]["name"], download["with"]["name"])
        # It may need more than the tests (the site-only gate, #487), but
        # never less: the artifact only exists once they ran.
        needs = self.data["jobs"]["badge"]["needs"]
        self.assertIn("unittest", [needs] if isinstance(needs, str) else needs)

    def test_the_badge_has_a_band_that_reports_a_problem(self):
        # The ladder bottomed out at orange, so however far coverage fell the
        # badge could never say so.
        self.assertIn("color=red", self.text)

    def test_coverage_has_a_floor(self):
        pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn("[tool.coverage.report]", pyproject)
        floor = next(
            int(line.split("=")[1])
            for line in pyproject.splitlines()
            if line.startswith("fail_under")
        )
        self.assertGreaterEqual(floor, 53, "the floor is a ratchet; it does not go down")

    def test_something_actually_starts_the_app(self):
        smoke = self.data["jobs"]["smoke"]
        run = " ".join(str(step.get("run", "")) for step in smoke["steps"])
        self.assertIn("xvfb-run", run)
        self.assertIn("scripts/smoke_start.py", run)
        self.assertTrue((REPO_ROOT / "scripts/smoke_start.py").exists())

    # Issue 1093: bounded jobs, a bounded apt, a readable Windows log and a
    # slowest-tests table.

    def _steps(self):
        for job_id, job in self.data["jobs"].items():
            for step in job.get("steps", []):
                yield job_id, step

    def test_every_job_has_a_time_limit(self):
        # Without one a stuck step holds the runner, and the pull request's
        # required check, for GitHub's six-hour default.
        for job_id, job in self.data["jobs"].items():
            with self.subTest(job=job_id):
                limit = job.get("timeout-minutes")
                self.assertIsInstance(limit, int)
                self.assertGreater(limit, 0)
                self.assertLessEqual(limit, 60)

    def test_apt_is_bounded_and_retried(self):
        # A trickling mirror once held the install for 31 min. Every step that
        # reaches apt has a limit of its own, kills an attempt that runs past
        # it and tries again.
        apt_steps = [
            (job_id, step) for job_id, step in self._steps()
            if re.search(r"install-sys-deps|apt(-get)? ", str(step.get("run", "")))
        ]
        self.assertEqual(
            sorted(job_id for job_id, _ in apt_steps), ["smoke", "unittest"],
            "apt runs where it was not expected, or not where it was",
        )
        for job_id, step in apt_steps:
            with self.subTest(job=job_id):
                run = step["run"]
                self.assertIsInstance(step.get("timeout-minutes"), int)
                self.assertIn("for attempt in 1 2 3; do", run)
                self.assertRegex(run, r"timeout (--kill-after=\S+ )?\d+ make install-sys-deps")
                self.assertIn("dpkg --configure -a", run)
                self.assertIn("Acquire::Retries", run)
                self.assertIn("Acquire::http::Timeout", run)
                # An apt that outlived its killed attempt must not fail the next
                # one on the dpkg lock.
                self.assertIn("DPkg::Lock::Timeout", run)
                self.assertTrue(run.rstrip().endswith("exit 1"),
                                "running out of attempts must fail the step")

    def test_the_windows_log_drops_only_the_gi_events_warning(self):
        # PyGObject's gi/events.py printed the same DeprecationWarning ~20,000
        # times. `default` keeps every other warning, as unittest would do on
        # its own without PYTHONWARNINGS.
        step = next(
            step for step in self.data["jobs"]["windows"]["steps"]
            if "scripts/run_tests.py" in str(step.get("run", ""))
        )
        filters = step["env"]["PYTHONWARNINGS"].split(",")
        self.assertEqual(filters[0], "default")
        self.assertIn("ignore::DeprecationWarning:gi.events", filters)
        self.assertNotIn("ignore::DeprecationWarning", filters,
                         "every DeprecationWarning would go, not just that one")

    def test_the_legs_that_can_print_their_slowest_tests_do(self):
        windows = " ".join(
            str(step.get("run", "")) for step in self.data["jobs"]["windows"]["steps"]
        )
        self.assertIn("--durations 25", windows)
        linux = next(
            step["run"] for step in self.data["jobs"]["unittest"]["steps"]
            if "scripts/run_tests.py" in str(step.get("run", ""))
        )
        # unittest has --durations from 3.12 on; 3.10 and 3.11 reject it, so
        # each shard decides from its interpreter (tests/run_shard.py) and
        # every leg can pass the flag (issue 1094).
        self.assertIn("--durations 25", linux)

    def test_the_required_checks_keep_their_names(self):
        # The ruleset on develop and main lists these by name; a renamed job
        # reports under a new name and every pull request waits forever for
        # the old one. ("Static analysis & dependency audit" is security.yml's.)
        jobs = self.data["jobs"]
        names = {jobs[job_id]["name"] for job_id in ("lint", "windows", "smoke")}
        names |= {
            jobs["unittest"]["name"].replace("${{ matrix.python-version }}", version)
            for version in jobs["unittest"]["strategy"]["matrix"]["python-version"]
        }
        self.assertEqual(names, {
            "Lint",
            "Unit tests (Python 3.10)",
            "Unit tests (Python 3.11)",
            "Unit tests (Python 3.12)",
            "Unit tests (Python 3.13)",
            "Unit tests (Windows / MSYS2)",
            "Headless start-up",
        })


class SmokeScriptTests(unittest.TestCase):
    """The script is CI's only guard on start-up; a few properties are load-bearing."""

    def setUp(self):
        self.text = (REPO_ROOT / "scripts/smoke_start.py").read_text(encoding="utf-8")

    def test_it_never_writes_to_the_real_config_dir(self):
        # A smoke test that seeded a bootstrap into the developer's own
        # ~/.openemux would be worse than no smoke test.
        self.assertIn('os.environ["HOME"] = str(home)', self.text)
        self.assertIn("shutil.rmtree(home", self.text)

    def test_it_does_not_download_every_libretro_core(self):
        self.assertIn("finish_bootstrap_success", self.text)

    def test_it_says_the_check_could_not_be_made_rather_than_passing(self):
        # Exit 2 without a display: absence of evidence is not evidence that
        # the app starts.
        self.assertIn("return 2", self.text)


class SecurityWorkflowTests(unittest.TestCase):
    """Scanning main only meant develop -- where all the work lands -- was unaudited."""

    def setUp(self):
        self.data, self.text = _workflow("security.yml")

    def test_it_runs_for_develop_too(self):
        # PyYAML reads the `on:` key as the boolean True (YAML 1.1).
        triggers = self.data[True]
        self.assertIn("develop", triggers["push"]["branches"])
        self.assertIn("develop", triggers["pull_request"]["branches"])
        self.assertIn("main", triggers["push"]["branches"])

    def test_it_audits_both_what_ships_and_what_is_installed(self):
        runs = " ".join(str(s.get("run", "")) for s in self.data["jobs"]["scan"]["steps"])
        self.assertIn("pip-audit -r requirements.lock", runs)
        self.assertIn("pip-audit -r requirements-dev.lock", runs)


class SupplyChainTests(unittest.TestCase):
    """A mutable tag and an un-audited install are the same class of hole."""

    ACTION_REF = re.compile(r"uses:\s*(?P<action>[^@\s]+)@(?P<ref>\S+)")

    def _all_uses(self):
        for path in sorted(WORKFLOW_DIR.glob("*.yml")):
            for number, line in enumerate(
                path.read_text(encoding="utf-8").splitlines(), start=1
            ):
                match = self.ACTION_REF.search(line)
                if match:
                    yield f"{path.name}:{number}", match.group("action"), match.group("ref")

    def test_there_are_actions_to_check(self):
        self.assertTrue(list(self._all_uses()))

    def test_every_action_is_pinned_to_a_commit(self):
        # A tag is mutable: whoever can move `v4` runs their own code in the
        # test job, which holds `contents: write` for the badge push.
        for where, action, ref in self._all_uses():
            with self.subTest(action=action, where=where):
                self.assertRegex(
                    ref, r"^[0-9a-f]{40}$", f"{action} is pinned to a mutable ref"
                )

    def test_dependabot_watches_both_ecosystems(self):
        config = yaml.safe_load((REPO_ROOT / ".github/dependabot.yml").read_text())
        ecosystems = {entry["package-ecosystem"] for entry in config["updates"]}
        self.assertEqual(ecosystems, {"github-actions", "pip"})

    def test_the_dev_lock_is_a_superset_of_the_runtime_lock(self):
        # It is generated *from* the runtime lock, so the shipped pins and the
        # installed pins can never drift apart.
        def pins(name):
            return {
                line.strip()
                for line in (REPO_ROOT / name).read_text(encoding="utf-8").splitlines()
                if line.strip() and not line.startswith("#")
            }

        runtime = pins("requirements.lock")
        self.assertTrue(runtime)
        self.assertLessEqual(runtime, pins("requirements-dev.lock"))

    def test_the_makefile_never_calls_the_venv_pip_script(self):
        # A console script bakes the absolute path of the interpreter it was
        # installed against into its shebang, so moving the checkout breaks it
        # -- which is the state this repo was in: .venv/bin/pip still pointed
        # at .../pessoal/opemux/.venv and every recipe using it failed with
        # "bad interpreter".
        makefile = (REPO_ROOT / "Makefile").read_text(encoding="utf-8")
        self.assertIn("PIP := $(PYTHON) -m pip", makefile)
        self.assertNotIn("$(VENV)/bin/pip", makefile)

    def test_setup_installs_what_the_audit_reads(self):
        makefile = (REPO_ROOT / "Makefile").read_text(encoding="utf-8")
        self.assertIn("$(PIP) install -r requirements.lock", makefile)
        self.assertIn("$(PIP) install -r requirements-dev.lock", makefile)


class LintGateTests(unittest.TestCase):
    """Correctness rules only -- this project has no formatter and keeps none."""

    def setUp(self):
        self.pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")

    def test_ruff_is_configured_for_correctness_not_style(self):
        self.assertIn("[tool.ruff.lint]", self.pyproject)
        selected = next(
            line for line in self.pyproject.splitlines() if line.startswith("select =")
        )
        for rule in ("F", "E9", "PLE"):
            self.assertIn(f'"{rule}"', selected)
        # The formatting families, none of which belong here.
        for style in ("E1", "E2", "E3", "W", "I", "Q", "COM", "ANN", "D"):
            self.assertNotIn(f'"{style}"', selected)

    def test_ci_gates_on_it(self):
        data, _ = _workflow("tests.yml")
        runs = " ".join(str(s.get("run", "")) for s in data["jobs"]["lint"]["steps"])
        self.assertIn("ruff check", runs)


class HeadlessHostRunTests(unittest.TestCase):
    """A host test run never draws on the developer's screen (issue #528)."""

    def setUp(self):
        self.makefile = (REPO_ROOT / "Makefile").read_text(encoding="utf-8")

    def recipe(self, target):
        match = re.search(rf"^{target}:\n((?:\t.*\n)+)", self.makefile, re.M)
        self.assertIsNotNone(match, f"no {target} target")
        return match.group(1)

    def test_test_and_coverage_go_through_the_launcher(self):
        # The runner gives every shard a private X server (issue 1094) and
        # reports the combined coverage itself.
        self.assertIn("$(PYTHON) scripts/run_tests.py", self.recipe("test"))
        self.assertIn("$(PYTHON) scripts/run_tests.py --coverage", self.recipe("coverage"))
        self.assertIn("$(PYTHON) scripts/run_tests.py --affected", self.recipe("test-affected"))
        self.assertTrue((REPO_ROOT / "scripts/run_tests.py").exists())

    def test_install_sys_deps_installs_xvfb(self):
        self.assertRegex(self.recipe("install-sys-deps"), r"\bxvfb\b")

    def test_the_devbox_marks_its_display_as_private(self):
        script = (REPO_ROOT / "devbox/bin/devbox-tests").read_text(encoding="utf-8")
        self.assertIn("export OPENEMUX_TESTS_PRIVATE_DISPLAY=1", script)
        driver = (REPO_ROOT / "devbox/devbox.sh").read_text(encoding="utf-8")
        self.assertIn("inside env OPENEMUX_TESTS_PRIVATE_DISPLAY=1 devbox-tests", driver)
        # Not on every command: `exec` keeps the host's DISPLAY.
        self.assertNotIn("-- env OPENEMUX_TESTS_PRIVATE_DISPLAY=1 \"$@\"", driver)


class WindowsPackageSetTests(unittest.TestCase):
    """CI, the bundle and the developer setup install one MSYS2 set (#527).

    The bundle's roots in ``msys2_packages.py`` are the reference. The CI job
    is checked above; the two developer entry points are checked here. Each
    may install more (make, git, coverage, 7zip), never less.
    """

    def test_make_install_sys_deps_windows_holds_every_bundle_root(self):
        makefile = (REPO_ROOT / "Makefile").read_text(encoding="utf-8")
        recipe = makefile.split("install-sys-deps-windows:\n", 1)[1].split("\n\n", 1)[0]
        installed = recipe.replace("\\", " ").split()
        for package in msys2.ROOT_PACKAGES:
            with self.subTest(package=package):
                self.assertIn(package, installed)

    def test_setup_dev_ps1_holds_every_bundle_root(self):
        script = (REPO_ROOT / "scripts/windows/setup-dev.ps1").read_text(
            encoding="utf-8"
        )
        self.assertIn(f'"{msys2.PACKAGE_PREFIX}$_"', script)
        self.assertIn(f"$Msystem = '{msys2.ENVIRONMENT.upper()}'", script)
        listed = script.split("$MingwPackages = @(", 1)[1].split("\n)", 1)[0]
        names = {msys2.PACKAGE_PREFIX + name for name in re.findall(r"'([^']+)'", listed)}
        for package in msys2.ROOT_PACKAGES:
            with self.subTest(package=package):
                self.assertIn(package, names)

    def test_dev_shell_opens_the_same_environment(self):
        script = (REPO_ROOT / "scripts/windows/dev-shell.cmd").read_text(
            encoding="utf-8"
        )
        self.assertIn(f"msys2_shell.cmd\" -{msys2.ENVIRONMENT} ", script)

    def test_nothing_left_points_at_mingw64(self):
        # MSYS2 no longer ships GTK 4 or libadwaita for MINGW64, so any
        # reference left in the build, CI or the setup scripts is a step that
        # will fail -- or, worse, install a stack nothing else tests.
        roots = [
            REPO_ROOT / ".github/workflows",
            REPO_ROOT / "packaging/windows",
            REPO_ROOT / "packaging/docker/windows.Dockerfile",
            REPO_ROOT / "scripts/windows",
            REPO_ROOT / "scripts/vendor_retroarch.py",
            REPO_ROOT / "Makefile",
            REPO_ROOT / "THIRD_PARTY_NOTICES.md",
        ]
        stale = re.compile(r"mingw64|mingw-w64-x86_64-", re.IGNORECASE)
        for root in roots:
            files = [root] if root.is_file() else sorted(
                path for path in root.rglob("*")
                if path.is_file() and path.suffix != ".pyc"
            )
            for path in files:
                text = path.read_text(encoding="utf-8", errors="replace")
                with self.subTest(path=str(path.relative_to(REPO_ROOT))):
                    self.assertIsNone(stale.search(text))


if __name__ == "__main__":
    unittest.main()
