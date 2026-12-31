import hashlib
import io
import threading
import time
import unittest
import urllib.error
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from openemux.core import retroarch_buildbot_updater, system_packs
from openemux.core.platform import CORE_SUFFIX
from openemux.core.retroarch_buildbot_updater import RetroArchBuildbotUpdater
from openemux.core.shaders import ShaderCatalog

from tests.platform_marks import pin_not_macos

# Written as "IS_WINDOWS False means Linux"; macOS has its own tests.
setUpModule, tearDownModule = pin_not_macos("openemux.core.video_driver")


class _FakeConfigManager:
    def __init__(self, base_dir, parallel_downloads=1, retries=1):
        self._runtime_dir = Path(base_dir) / "runtime"
        self._core_dir = Path(base_dir) / "cores"
        self._parallel_downloads = parallel_downloads
        self._retries = retries

    def get_retroarch_updater_settings(self):
        return {
            "mode": "buildbot_all_cores",
            "enabled": True,
            "core_dir": str(self._core_dir),
            "cores_base_url": "https://example.invalid/buildbot/",
            "core_info_base_url": "https://example.invalid/info.zip",
            "shader_glsl_url": "https://example.invalid/shaders_glsl.zip",
            "shader_slang_url": "https://example.invalid/shaders_slang.zip",
            "request_timeout_sec": 5,
            "retries": self._retries,
            "parallel_downloads": self._parallel_downloads,
        }

    def get_runtime_dir(self):
        return self._runtime_dir


class _FakeResponse(io.BytesIO):
    """A response that behaves like the stream the updater now copies from.

    Artifacts are streamed into place rather than read into a bytes object
    (issue #240), so ``read`` has to take a size the way a real one does.
    """

    def __init__(self, payload):
        super().__init__(payload)
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class RetroArchBuildbotUpdaterTests(unittest.TestCase):
    def test_fetch_manifest_filters_core_files(self):
        with TemporaryDirectory() as tmp_dir:
            updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
            listing = (
                f'<a href="mgba_libretro{CORE_SUFFIX}.zip">mgba</a>'
                '<a href="README.txt">readme</a>'
                f'<a href="snes9x_libretro{CORE_SUFFIX}.zip">snes9x</a>'
            ).encode("utf-8")
            with patch(
                "urllib.request.urlopen",
                return_value=_FakeResponse(listing),
            ):
                manifest = updater.fetch_manifest()

        self.assertEqual(len(manifest), 2)
        self.assertEqual(manifest[0]["filename"], f"mgba_libretro{CORE_SUFFIX}.zip")
        self.assertEqual(manifest[1]["filename"], f"snes9x_libretro{CORE_SUFFIX}.zip")

    def test_download_all_extracts_core_archive(self):
        with TemporaryDirectory() as tmp_dir:
            updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
            updater.ensure_environment()

            manifest_html = f'<a href="mgba_libretro{CORE_SUFFIX}.zip">mgba</a>'.encode("utf-8")
            zip_buffer = io.BytesIO()
            with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr(f"mgba_libretro{CORE_SUFFIX}", b"core-binary")
            zip_bytes = zip_buffer.getvalue()

            def _fake_urlopen(url, timeout=5):
                if str(url).endswith("/buildbot/"):
                    return _FakeResponse(manifest_html)
                if str(url).endswith(f"mgba_libretro{CORE_SUFFIX}.zip"):
                    return _FakeResponse(zip_bytes)
                raise AssertionError(f"unexpected url: {url}")

            with patch("urllib.request.urlopen", side_effect=_fake_urlopen):
                summary = updater.download_all()

            core_path = updater.core_dir / f"mgba_libretro{CORE_SUFFIX}"
            self.assertEqual(summary["downloaded"], 1)
            self.assertEqual(summary["failed"], 0)
            self.assertTrue(core_path.exists())
            self.assertEqual(core_path.read_bytes(), b"core-binary")
            # The download is thrown away once extracted: nothing reads the
            # cache back, and a full sweep left hundreds of megabytes of core
            # archives behind forever (issue #221).
            self.assertEqual(list(updater.cache_dir.iterdir()), [])

    def test_a_failed_core_download_leaves_no_archive_behind(self):
        with TemporaryDirectory() as tmp_dir:
            updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
            updater.ensure_environment()

            manifest_html = '<a href="mgba_libretro.so.zip">mgba</a>'.encode("utf-8")

            def _fake_urlopen(url, timeout=5):
                if str(url).endswith("/buildbot/"):
                    return _FakeResponse(manifest_html)
                # Not a zip: extraction raises after the bytes hit the cache.
                return _FakeResponse(b"not-a-zip")

            with patch("urllib.request.urlopen", side_effect=_fake_urlopen):
                summary = updater.download_all()

            self.assertEqual(summary["failed"], 1)
            self.assertEqual(list(updater.cache_dir.iterdir()), [])

    def test_an_offline_manifest_is_a_counted_failure_not_a_crash(self):
        # The whole point: the bootstrap step above decides whether to fall
        # back to the bundled cores, and it only gets to decide if this
        # returns instead of raising (issue #211).
        with TemporaryDirectory() as tmp_dir:
            updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
            with patch(
                "urllib.request.urlopen",
                side_effect=urllib.error.URLError("Network is unreachable"),
            ):
                summary = updater.download_all()

        self.assertEqual(summary["failed"], 1)
        self.assertEqual(summary["total"], 0)
        self.assertEqual(summary["downloaded"], 0)
        self.assertEqual(summary["failures"][0]["artifact"], "manifest")
        self.assertIn("unreachable", summary["failures"][0]["error"])

    def test_an_empty_core_listing_is_a_failure(self):
        # A page whose layout changed under the scraper reads as "no cores to
        # download", which used to be recorded as a completed step -- and a
        # completed step is never re-run.
        with TemporaryDirectory() as tmp_dir:
            updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
            with patch(
                "urllib.request.urlopen",
                return_value=_FakeResponse(b"<html><body>nothing here</body></html>"),
            ):
                summary = updater.download_all()

        self.assertEqual(summary["failed"], 1)
        self.assertEqual(summary["failures"][0]["artifact"], "listing")

    def test_no_configured_url_is_a_failure_too(self):
        with TemporaryDirectory() as tmp_dir:
            config = _FakeConfigManager(tmp_dir)
            settings = config.get_retroarch_updater_settings()
            settings["cores_base_url"] = ""
            config.get_retroarch_updater_settings = lambda: settings
            updater = RetroArchBuildbotUpdater(config)

            summary = updater.download_all()

        self.assertEqual(summary["failed"], 1)
        self.assertIn("cores_base_url", summary["failures"][0]["error"])

    def test_a_disabled_updater_is_still_not_a_failure(self):
        with TemporaryDirectory() as tmp_dir:
            config = _FakeConfigManager(tmp_dir)
            settings = config.get_retroarch_updater_settings()
            settings["enabled"] = False
            config.get_retroarch_updater_settings = lambda: settings
            updater = RetroArchBuildbotUpdater(config)

            summary = updater.download_all()

        self.assertEqual(summary["failed"], 0)
        self.assertTrue(summary["skipped"])

    def test_download_shader_packs_extracts_presets(self):
        with TemporaryDirectory() as tmp_dir:
            updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
            updater.ensure_environment()

            glsl_zip_buffer = io.BytesIO()
            with zipfile.ZipFile(glsl_zip_buffer, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("shaders_glsl/handheld/dot.glslp", b"dot")
            glsl_zip_bytes = glsl_zip_buffer.getvalue()

            slang_zip_buffer = io.BytesIO()
            with zipfile.ZipFile(slang_zip_buffer, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("shaders_slang/crt/geom.slangp", b"geom")
            slang_zip_bytes = slang_zip_buffer.getvalue()

            def _fake_urlopen(url, timeout=5):
                url_str = str(url)
                if url_str.endswith("shaders_glsl.zip"):
                    return _FakeResponse(glsl_zip_bytes)
                if url_str.endswith("shaders_slang.zip"):
                    return _FakeResponse(slang_zip_bytes)
                raise AssertionError(f"unexpected url: {url}")

            with patch("urllib.request.urlopen", side_effect=_fake_urlopen):
                summary = updater.download_shader_packs_if_missing()

            self.assertEqual(summary["downloaded"], 2)
            self.assertEqual(summary["failed"], 0)
            self.assertTrue((updater.shader_glsl_dir / "handheld" / "dot.glslp").exists())
            self.assertTrue((updater.shader_slang_dir / "crt" / "geom.slangp").exists())
            # Two shader packs, tens of megabytes each, and neither zip is
            # ever read again (issue #221).
            self.assertEqual(list(updater.cache_dir.iterdir()), [])

    def test_a_real_shaped_slang_pack_reaches_the_catalogue(self):
        """Download, extract, resolve -- the whole chain, on this platform.

        Issue #366 had two candidate causes, and one of them was "the pack
        never extracted on Windows": the member-name guard from #222 is written
        against POSIX paths, and the buildbot's slang pack nests presets six
        directories deep with names far longer than the glsl one. This test
        runs wherever the suite runs, which since #118 includes the Windows
        job -- so the answer for Windows is measured there rather than inferred
        from Linux.
        """
        deep = (
            "shaders_slang/crt/shaders/crt-royale/src/"
            "crt-royale-first-pass-linearize-and-bloom-horizontal.slangp"
        )
        with TemporaryDirectory() as tmp_dir:
            updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
            updater.ensure_environment()

            glsl_zip_buffer = io.BytesIO()
            with zipfile.ZipFile(glsl_zip_buffer, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("shaders_glsl/handheld/dot.glslp", b"dot")
            glsl_zip_bytes = glsl_zip_buffer.getvalue()

            slang_zip_buffer = io.BytesIO()
            with zipfile.ZipFile(slang_zip_buffer, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("shaders_slang/handheld/dot.slangp", b"dot")
                archive.writestr(deep, b"royale")
                # A directory entry, which the buildbot packs do carry.
                archive.writestr("shaders_slang/crt/", b"")
            slang_zip_bytes = slang_zip_buffer.getvalue()

            def _fake_urlopen(url, timeout=5):
                url_str = str(url)
                if url_str.endswith("shaders_glsl.zip"):
                    return _FakeResponse(glsl_zip_bytes)
                if url_str.endswith("shaders_slang.zip"):
                    return _FakeResponse(slang_zip_bytes)
                raise AssertionError(f"unexpected url: {url}")

            with patch("openemux.core.retroarch_buildbot_updater.urllib.request.urlopen", side_effect=_fake_urlopen):
                summary = updater.download_shader_packs_if_missing()

            self.assertEqual(summary["failed"], 0)
            landed = updater.shader_slang_dir.joinpath(
                "crt/shaders/crt-royale/src/"
                "crt-royale-first-pass-linearize-and-bloom-horizontal.slangp"
            )
            self.assertTrue(landed.exists(), f"{landed} did not extract")

            # And the catalogue finds it for a driver that reads slang, which
            # is the half of the chain issue #366 actually fixed.
            catalog = ShaderCatalog(runtime_dir=updater.runtime_dir)
            self.assertEqual(
                catalog.resolve_shader_path("dot", video_driver="d3d11"),
                str(updater.shader_slang_dir / "handheld" / "dot.slangp"),
            )
            self.assertEqual(
                catalog.resolve_shader_path("dot", video_driver="gl"),
                str(updater.shader_glsl_dir / "handheld" / "dot.glslp"),
            )

    def test_shader_archive_refuses_members_that_escape_the_target(self):
        # Zip-slip: a member name is attacker-controlled data, and the three
        # shapes below all used to land outside the shader directory (issue
        # #222).
        with TemporaryDirectory() as tmp_dir:
            updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
            updater.ensure_environment()
            outside = Path(tmp_dir) / "outside.txt"
            absolute_member = str(Path(tmp_dir) / "absolute.txt").lstrip("/")

            zip_buffer = io.BytesIO()
            with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("shaders_glsl/handheld/dot.glslp", b"dot")
                archive.writestr("shaders_glsl/../outside.txt", b"leading")
                archive.writestr("shaders_glsl/nested/../../../outside.txt", b"embedded")
                archive.writestr(f"/{absolute_member}", b"absolute")
            glsl_zip_bytes = zip_buffer.getvalue()

            slang_zip_buffer = io.BytesIO()
            with zipfile.ZipFile(slang_zip_buffer, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("shaders_slang/crt/geom.slangp", b"geom")
            slang_zip_bytes = slang_zip_buffer.getvalue()

            def _fake_urlopen(url, timeout=5):
                if str(url).endswith("shaders_slang.zip"):
                    return _FakeResponse(slang_zip_bytes)
                return _FakeResponse(glsl_zip_bytes)

            with patch(
                "urllib.request.urlopen",
                side_effect=_fake_urlopen,
            ):
                summary = updater.download_shader_packs_if_missing()

            self.assertEqual(summary["failed"], 0)
            self.assertTrue((updater.shader_glsl_dir / "handheld" / "dot.glslp").exists())
            self.assertFalse(outside.exists())
            self.assertFalse((Path(tmp_dir) / "absolute.txt").exists())

    def test_safe_destination_accepts_only_paths_under_the_target(self):
        with TemporaryDirectory() as tmp_dir:
            target = Path(tmp_dir) / "shaders"
            safe = RetroArchBuildbotUpdater._safe_destination

            self.assertEqual(
                safe(target, "crt/geom.glslp"), target / "crt" / "geom.glslp"
            )
            self.assertEqual(
                safe(target, "crt/./geom.glslp"), target / "crt" / "geom.glslp"
            )
            for hostile in (
                "",
                ".",
                "..",
                "../evil.glslp",
                "a/../../evil.glslp",
                "a/b/../../../evil.glslp",
                str(Path(tmp_dir) / "evil.glslp"),
                "/etc/evil.glslp",
            ):
                with self.subTest(member=hostile):
                    self.assertIsNone(safe(target, hostile))

    def test_has_local_runtime_assets_uses_runtime_dirs(self):
        with TemporaryDirectory() as tmp_dir:
            updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
            updater.ensure_environment()
            (updater.core_dir / f"mgba_libretro{CORE_SUFFIX}").write_bytes(b"core")
            (updater.shader_glsl_dir / "crt").mkdir(parents=True, exist_ok=True)
            (updater.shader_glsl_dir / "crt" / "geom.glslp").write_bytes(b"shader")

            self.assertTrue(updater.has_local_runtime_assets())


if __name__ == "__main__":
    unittest.main()


class WhatTheListingIsMadeOfTests(unittest.TestCase):
    """The manifest is scraped off an Apache index page."""

    def _manifest(self, tmp_dir, html):
        updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
        with patch(
            "urllib.request.urlopen", return_value=_FakeResponse(html.encode("utf-8"))
        ):
            return updater.fetch_manifest()

    def test_empty_and_directory_links_are_not_cores(self):
        with TemporaryDirectory() as tmp_dir:
            manifest = self._manifest(
                tmp_dir,
                '<a href="">nothing</a>'
                '<a href="   ">blank</a>'
                '<a href="subdir/">a folder</a>'
                f'<a href="mgba_libretro{CORE_SUFFIX}.zip">mgba</a>',
            )
        self.assertEqual(
            [entry["filename"] for entry in manifest],
            [f"mgba_libretro{CORE_SUFFIX}.zip"],
        )

    def test_the_same_core_listed_twice_is_downloaded_once(self):
        with TemporaryDirectory() as tmp_dir:
            manifest = self._manifest(
                tmp_dir,
                f'<a href="mgba_libretro{CORE_SUFFIX}.zip">mgba</a>'
                f'<a href="mgba_libretro{CORE_SUFFIX}.zip">mgba again</a>',
            )
        self.assertEqual(len(manifest), 1)

    def test_a_core_served_unzipped_is_taken_as_it_is(self):
        with TemporaryDirectory() as tmp_dir:
            manifest = self._manifest(
                tmp_dir, f'<a href="mgba_libretro{CORE_SUFFIX}">mgba</a>'
            )
        self.assertEqual(manifest[0]["type"], "raw")
        self.assertEqual(manifest[0]["core_name"], f"mgba_libretro{CORE_SUFFIX}")


class AnUnzippedCoreTests(unittest.TestCase):
    def test_it_is_streamed_straight_into_the_core_directory(self):
        with TemporaryDirectory() as tmp_dir:
            updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
            updater.ensure_environment()
            manifest_html = f'<a href="mgba_libretro{CORE_SUFFIX}">mgba</a>'.encode("utf-8")

            def _fake_urlopen(url, timeout=5):
                if str(url).endswith("/buildbot/"):
                    return _FakeResponse(manifest_html)
                return _FakeResponse(b"core-binary")

            with patch("urllib.request.urlopen", side_effect=_fake_urlopen):
                summary = updater.download_all()

            core_path = updater.core_dir / f"mgba_libretro{CORE_SUFFIX}"
            self.assertEqual(summary["downloaded"], 1)
            self.assertEqual(core_path.read_bytes(), b"core-binary")
            self.assertEqual(list(updater.cache_dir.iterdir()), [])

    def test_a_cache_file_that_will_not_delete_is_not_a_failed_install(self):
        with TemporaryDirectory() as tmp_dir:
            updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
            updater.ensure_environment()
            leftover = updater.cache_dir / "leftover.zip"
            leftover.write_bytes(b"x")
            with patch.object(Path, "unlink", side_effect=OSError("read-only")):
                updater._discard(leftover)
            self.assertTrue(leftover.exists())


class ACoreArchiveWithNoCoreInItTests(unittest.TestCase):
    def test_the_resource_forks_are_not_mistaken_for_the_core(self):
        with TemporaryDirectory() as tmp_dir:
            updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
            updater.ensure_environment()
            archive_path = Path(tmp_dir) / "mgba.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("__MACOSX/._mgba_libretro" + CORE_SUFFIX, b"fork")
                archive.writestr("readme/", b"")
                archive.writestr("readme.txt", b"nothing here")

            with self.assertRaises(RuntimeError):
                updater._extract_zip_core(archive_path, "mgba_libretro")


class TheShaderPacksTests(unittest.TestCase):
    """One zip per backend, fetched only when the presets are not there."""

    def _pack_zip(self, pack_name, extension, with_presets=True):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            if with_presets:
                archive.writestr(f"{pack_name}/crt/crt-geom{extension}", b"preset")
            else:
                archive.writestr(f"{pack_name}/readme.txt", b"nothing playable")
        return buffer.getvalue()

    def _download(self, tmp_dir, payloads):
        updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
        updater.ensure_environment()

        def _fake_urlopen(url, timeout=5):
            for marker, payload in payloads.items():
                if marker in str(url):
                    return _FakeResponse(payload)
            raise AssertionError(f"unexpected url: {url}")

        with patch("urllib.request.urlopen", side_effect=_fake_urlopen):
            return updater, updater.download_shader_packs_if_missing()

    def test_both_packs_are_fetched_and_extracted(self):
        with TemporaryDirectory() as tmp_dir:
            updater, summary = self._download(
                tmp_dir,
                {
                    "shaders_glsl": self._pack_zip("shaders_glsl", ".glslp"),
                    "shaders_slang": self._pack_zip("shaders_slang", ".slangp"),
                },
            )
            self.assertEqual(summary["downloaded"], 2)
            self.assertEqual(summary["failed"], 0)
            self.assertTrue(list(updater.shader_glsl_dir.rglob("*.glslp")))
            self.assertEqual(list(updater.cache_dir.iterdir()), [])

    def test_a_pack_that_is_already_there_is_not_fetched_again(self):
        with TemporaryDirectory() as tmp_dir:
            updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
            updater.ensure_environment()
            for directory, extension in (
                (updater.shader_glsl_dir, ".glslp"),
                (updater.shader_slang_dir, ".slangp"),
            ):
                directory.mkdir(parents=True, exist_ok=True)
                (directory / f"crt-geom{extension}").write_text("preset")

            with patch("urllib.request.urlopen", side_effect=AssertionError("no request")):
                summary = updater.download_shader_packs_if_missing()

            self.assertEqual(summary["skipped"], 2)
            self.assertEqual(summary["downloaded"], 0)

    def test_a_pack_that_carries_no_presets_is_a_failure(self):
        with TemporaryDirectory() as tmp_dir:
            _updater, summary = self._download(
                tmp_dir,
                {
                    "shaders_glsl": self._pack_zip(
                        "shaders_glsl", ".glslp", with_presets=False
                    ),
                    "shaders_slang": self._pack_zip(
                        "shaders_slang", ".slangp", with_presets=False
                    ),
                },
            )
            self.assertEqual(summary["failed"], 2)
            self.assertEqual(
                [failure["artifact"] for failure in summary["failures"]],
                ["shaders_glsl", "shaders_slang"],
            )

    def test_an_empty_archive_is_refused(self):
        with TemporaryDirectory() as tmp_dir:
            updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
            updater.ensure_environment()
            archive_path = Path(tmp_dir) / "shaders_glsl.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("shaders_glsl/", b"")

            with self.assertRaises(RuntimeError):
                updater._extract_shader_archive(
                    archive_path, "shaders_glsl", updater.shader_glsl_dir
                )


class WhereCoresAreDownloadedToTests(unittest.TestCase):
    """Never into a RetroArch the user installed themselves (issue #118)."""

    class _NoCoreDir(_FakeConfigManager):
        def get_retroarch_updater_settings(self):
            settings = super().get_retroarch_updater_settings()
            settings.pop("core_dir")
            return settings

    def _updater(self, tmp_dir, home, bundled=None, flatpak=None):
        with patch.object(
            retroarch_buildbot_updater, "platform_bundled_core_dir", return_value=bundled
        ), patch.object(
            retroarch_buildbot_updater, "flatpak_retroarch_dir", return_value=flatpak
        ), patch.object(Path, "home", classmethod(lambda _cls: home)):
            return RetroArchBuildbotUpdater(self._NoCoreDir(tmp_dir))

    def test_the_flatpak_downloads_into_its_own_retroarchs_folder(self):
        # Never the Flathub RetroArch's, whose cores are another runtime's
        # (issue 1558), even when that folder is there.
        with TemporaryDirectory() as tmp_dir:
            home = Path(tmp_dir) / "home"
            (home / ".config" / "retroarch" / "cores").mkdir(parents=True)
            own = Path(tmp_dir) / "sandbox" / "config" / "retroarch"
            updater = self._updater(tmp_dir, home, flatpak=own)
        self.assertEqual(updater.core_dir, own / "cores")

    def test_the_windows_bundle_keeps_its_cores_beside_the_executable(self):
        with TemporaryDirectory() as tmp_dir:
            bundled = Path(tmp_dir) / "vendors" / "RetroArch-Win64" / "cores"
            updater = self._updater(tmp_dir, Path(tmp_dir) / "home", bundled=bundled)
        self.assertEqual(updater.core_dir, bundled)

    def test_an_existing_retroarch_configuration_is_used_where_it_is(self):
        with TemporaryDirectory() as tmp_dir:
            home = Path(tmp_dir) / "home"
            existing = home / ".config" / "retroarch" / "cores"
            existing.mkdir(parents=True)
            updater = self._updater(tmp_dir, home)
        self.assertEqual(updater.core_dir, existing)

    def test_with_no_retroarch_anywhere_the_standard_path_is_taken(self):
        with TemporaryDirectory() as tmp_dir:
            home = Path(tmp_dir) / "home"
            updater = self._updater(tmp_dir, home)
        self.assertEqual(updater.core_dir, home / ".config" / "retroarch" / "cores")


class WhatIsAlreadyInstalledTests(unittest.TestCase):
    def test_a_directory_that_is_not_there_holds_no_cores(self):
        with TemporaryDirectory() as tmp_dir:
            updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
            self.assertFalse(updater.has_local_core_assets())

    def test_a_directory_with_no_core_in_it_holds_no_cores(self):
        with TemporaryDirectory() as tmp_dir:
            updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
            updater.core_dir.mkdir(parents=True, exist_ok=True)
            (updater.core_dir / "readme.txt").write_text("nothing here")
            self.assertFalse(updater.has_local_core_assets())


class DownloadPacingTests(unittest.TestCase):
    """Retries back off, and only happen when another try could differ (#240)."""

    def test_retries_wait_longer_each_time(self):
        with TemporaryDirectory() as tmp_dir:
            updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir, retries=3))
            updater.ensure_environment()
            with (
                patch("openemux.core.retroarch_buildbot_updater.time.sleep") as sleep_mock,
                patch(
                    "urllib.request.urlopen",
                    side_effect=urllib.error.URLError("Connection reset"),
                ) as open_mock,
            ):
                with self.assertRaises(RuntimeError):
                    updater._download_file_with_retries(
                        "https://example.invalid/x.zip", updater.cache_dir / "x.zip"
                    )
        self.assertEqual(open_mock.call_count, 4)  # the first try plus three
        delays = [call.args[0] for call in sleep_mock.call_args_list]
        self.assertEqual(delays, [1.0, 2.0, 4.0])

    def test_the_backoff_stops_growing(self):
        with TemporaryDirectory() as tmp_dir:
            updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir, retries=8))
            updater.ensure_environment()
            with (
                patch("openemux.core.retroarch_buildbot_updater.time.sleep") as sleep_mock,
                patch(
                    "urllib.request.urlopen",
                    side_effect=urllib.error.URLError("nope"),
                ),
            ):
                with self.assertRaises(RuntimeError):
                    updater._download_file_with_retries(
                        "https://example.invalid/x.zip", updater.cache_dir / "x.zip"
                    )
        delays = [call.args[0] for call in sleep_mock.call_args_list]
        self.assertTrue(
            all(d <= retroarch_buildbot_updater.MAX_RETRY_DELAY_SECONDS for d in delays),
            delays,
        )

    def test_an_artifact_the_buildbot_does_not_have_is_not_retried(self):
        """Waiting seven seconds to hear "404" three more times costs a boot."""
        error = urllib.error.HTTPError("https://example.invalid/x.zip", 404, "no", {}, None)
        with TemporaryDirectory() as tmp_dir:
            updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir, retries=3))
            updater.ensure_environment()
            with (
                patch("openemux.core.retroarch_buildbot_updater.time.sleep") as sleep_mock,
                patch(
                    "urllib.request.urlopen",
                    side_effect=error,
                ) as open_mock,
            ):
                with self.assertRaises(RuntimeError):
                    updater._download_file_with_retries(
                        "https://example.invalid/x.zip", updater.cache_dir / "x.zip"
                    )
        self.assertEqual(open_mock.call_count, 1)
        self.assertEqual(sleep_mock.call_count, 0)

    def test_a_rate_limit_still_is_retried(self):
        error = urllib.error.HTTPError("https://example.invalid/x.zip", 503, "later", {}, None)
        with TemporaryDirectory() as tmp_dir:
            updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir, retries=2))
            updater.ensure_environment()
            with (
                patch("openemux.core.retroarch_buildbot_updater.time.sleep"),
                patch(
                    "urllib.request.urlopen",
                    side_effect=error,
                ) as open_mock,
            ):
                with self.assertRaises(RuntimeError):
                    updater._download_file_with_retries(
                        "https://example.invalid/x.zip", updater.cache_dir / "x.zip"
                    )
        self.assertEqual(open_mock.call_count, 3)


class StreamingTests(unittest.TestCase):
    """Artifacts are copied, never held (#240).

    A MAME-class core is hundreds of megabytes; reading the archive into a
    bytes object and then the decompressed core into another one spiked peak
    memory by the size of the biggest artifact, twice.
    """

    class _RecordingResponse(io.BytesIO):
        def __init__(self, payload, sizes):
            super().__init__(payload)
            self._sizes = sizes

        def read(self, size=-1):
            self._sizes.append(size)
            return super().read(size)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def test_the_artifact_is_read_in_chunks(self):
        sizes = []
        payload = b"x" * (1024 * 1024)
        with TemporaryDirectory() as tmp_dir:
            updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
            updater.ensure_environment()
            target = updater.cache_dir / "core.bin"
            with patch(
                "urllib.request.urlopen",
                side_effect=lambda url, timeout=5: self._RecordingResponse(payload, sizes),
            ):
                updater._download_file_with_retries("https://example.invalid/x", target)
            self.assertEqual(target.read_bytes(), payload)
        # Never "give me all of it": every read asked for a bounded chunk.
        self.assertTrue(sizes)
        self.assertTrue(all(0 < size <= retroarch_buildbot_updater.DOWNLOAD_CHUNK_BYTES
                            for size in sizes), sizes)

    def test_a_failed_copy_leaves_no_part_file(self):
        class _Exploding(io.BytesIO):
            def read(self, size=-1):
                raise OSError("connection reset")

        with TemporaryDirectory() as tmp_dir:
            updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
            updater.ensure_environment()
            target = updater.core_dir / "core.bin"
            with self.assertRaises(OSError):
                updater._stream_to_file(_Exploding(b""), target)
            self.assertFalse(target.exists())
            self.assertEqual(list(updater.core_dir.iterdir()), [])


class ParallelDownloadTests(unittest.TestCase):
    """``parallel_downloads`` was a knob that changed nothing (#240)."""

    def _manifest(self, count):
        return "".join(
            f'<a href="core{i}_libretro{CORE_SUFFIX}.zip">c{i}</a>' for i in range(count)
        ).encode("utf-8")

    def _zip_bytes(self, name):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(f"{name}_libretro{CORE_SUFFIX}", b"core-binary")
        return buffer.getvalue()

    def _run(self, parallel, count=8, on_progress=None):
        peak = {"now": 0, "value": 0}
        lock = threading.Lock()

        def _fake_urlopen(url, timeout=5):
            if str(url).endswith("/buildbot/"):
                return _FakeResponse(self._manifest(count))
            name = Path(str(url)).name.split("_libretro")[0]
            with lock:
                peak["now"] += 1
                peak["value"] = max(peak["value"], peak["now"])
            time.sleep(0.05)
            with lock:
                peak["now"] -= 1
            return _FakeResponse(self._zip_bytes(name))

        with TemporaryDirectory() as tmp_dir:
            updater = RetroArchBuildbotUpdater(
                _FakeConfigManager(tmp_dir, parallel_downloads=parallel)
            )
            updater.ensure_environment()
            with patch(
                "urllib.request.urlopen",
                side_effect=_fake_urlopen,
            ):
                summary = updater.download_all(on_progress=on_progress)
        return summary, peak["value"]

    def test_the_setting_actually_downloads_in_parallel(self):
        summary, peak = self._run(parallel=4)
        self.assertEqual(summary["downloaded"], 8)
        self.assertEqual(summary["failed"], 0)
        self.assertGreater(peak, 1)

    def test_one_worker_is_still_one_at_a_time(self):
        summary, peak = self._run(parallel=1)
        self.assertEqual(summary["downloaded"], 8)
        self.assertEqual(peak, 1)

    def test_the_pool_is_capped(self):
        with TemporaryDirectory() as tmp_dir:
            updater = RetroArchBuildbotUpdater(
                _FakeConfigManager(tmp_dir, parallel_downloads=500)
            )
            self.assertEqual(
                updater._download_workers(),
                retroarch_buildbot_updater.MAX_PARALLEL_DOWNLOADS,
            )

    def test_a_nonsense_setting_falls_back_to_one_worker_at_least(self):
        with TemporaryDirectory() as tmp_dir:
            for value in (0, -3, "many", None):
                updater = RetroArchBuildbotUpdater(
                    _FakeConfigManager(tmp_dir, parallel_downloads=value)
                )
                self.assertGreaterEqual(updater._download_workers(), 1, value)

    def test_a_settings_dict_without_the_key_still_fills_the_pool(self):
        """The missing-key fallback is the cap, not a second copy of the default.

        It was a literal 4, written when 4 was what ``UPDATER_DEFAULTS`` said.
        The default moved to 8 (issue #442) and a fallback with a number of its
        own would have quietly kept halving the sweep for any caller whose
        settings dict predates the key.
        """
        with TemporaryDirectory() as tmp_dir:
            config = _FakeConfigManager(tmp_dir)
            settings = config.get_retroarch_updater_settings()
            del settings["parallel_downloads"]
            config.get_retroarch_updater_settings = lambda: dict(settings)
            updater = RetroArchBuildbotUpdater(config)
            self.assertEqual(
                updater._download_workers(),
                retroarch_buildbot_updater.MAX_PARALLEL_DOWNLOADS,
            )

    def test_progress_only_ever_grows(self):
        """Out-of-order completions must not walk the counter backwards."""
        events = []
        summary, _peak = self._run(parallel=4, on_progress=events.append)
        self.assertEqual(summary["downloaded"], 8)
        self.assertEqual([e["current"] for e in events], list(range(1, 9)))
        self.assertTrue(all(e["total"] == 8 for e in events))


def _zip_bytes(members):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, payload in members.items():
            archive.writestr(name, payload)
    return buffer.getvalue()


def _core(stem):
    return f"{stem}_libretro{CORE_SUFFIX}"


class ASweepOverPartOfTheListingTests(unittest.TestCase):
    """The first boot waits for some cores and leaves the rest (issue #442)."""

    LISTED = ("mgba", "snes9x", "stella")

    def _sweep(self, tmp_dir, **kwargs):
        updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
        listing = "".join(
            f'<a href="{_core(stem)}.zip">{stem}</a>' for stem in self.LISTED
        ).encode("utf-8")
        fetched = []

        def _fake_urlopen(url, timeout=5):
            if str(url).endswith("/buildbot/"):
                return _FakeResponse(listing)
            name = str(url).rsplit("/", 1)[-1][: -len(".zip")]
            fetched.append(name)
            return _FakeResponse(_zip_bytes({name: b"core"}))

        with patch("urllib.request.urlopen", side_effect=_fake_urlopen):
            summary = updater.download_all(**kwargs)
        return updater, summary, sorted(fetched)

    def test_only_fetches_just_the_named_cores(self):
        with TemporaryDirectory() as tmp_dir:
            _, summary, fetched = self._sweep(tmp_dir, only=[_core("snes9x"), _core("stella")])
        self.assertEqual(fetched, [_core("snes9x"), _core("stella")])
        self.assertEqual((summary["total"], summary["downloaded"]), (2, 2))

    def test_a_named_core_the_buildbot_does_not_list_is_not_a_failure(self):
        # Some cores are not built for every architecture; the console says so.
        with TemporaryDirectory() as tmp_dir:
            _, summary, fetched = self._sweep(tmp_dir, only=[_core("snes9x"), _core("dolphin")])
        self.assertEqual(fetched, [_core("snes9x")])
        self.assertEqual(summary["failed"], 0)
        # Named, so the missing-core repair stops asking for it (#512).
        self.assertEqual(summary["unlisted"], [_core("dolphin")])

    def test_a_sweep_without_only_lists_nothing_as_unlisted(self):
        with TemporaryDirectory() as tmp_dir:
            _, summary, _ = self._sweep(tmp_dir, skip=[_core("snes9x")])
        self.assertEqual(summary["unlisted"], [])

    def test_skip_fetches_everything_else(self):
        with TemporaryDirectory() as tmp_dir:
            _, summary, fetched = self._sweep(tmp_dir, skip=[_core("snes9x")])
        self.assertEqual(fetched, [_core("mgba"), _core("stella")])
        self.assertEqual(summary["downloaded"], 2)

    def test_a_filter_that_keeps_nothing_is_done_not_failed(self):
        with TemporaryDirectory() as tmp_dir:
            _, summary, fetched = self._sweep(tmp_dir, only=[])
        self.assertEqual(fetched, [])
        self.assertEqual((summary["total"], summary["failed"]), (0, 0))

    def test_an_empty_listing_still_fails_whatever_the_filter(self):
        with TemporaryDirectory() as tmp_dir:
            updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
            with patch("urllib.request.urlopen", return_value=_FakeResponse(b"<html></html>")):
                summary = updater.download_all(only=[_core("snes9x")])
        self.assertEqual(summary["failed"], 1)
        self.assertEqual(summary["failures"][0]["artifact"], "listing")

    def test_a_cancelled_sweep_starts_nothing_and_fails_nothing(self):
        cancel = threading.Event()
        cancel.set()
        with TemporaryDirectory() as tmp_dir:
            updater, summary, fetched = self._sweep(tmp_dir, cancel_event=cancel)
            self.assertEqual(list(updater.core_dir.glob("*" + CORE_SUFFIX)), [])
        self.assertEqual(fetched, [])
        self.assertEqual(summary["cancelled"], 3)
        self.assertEqual((summary["downloaded"], summary["failed"]), (0, 0))

    def test_an_unset_cancel_event_changes_nothing(self):
        with TemporaryDirectory() as tmp_dir:
            _, summary, _ = self._sweep(tmp_dir, cancel_event=threading.Event())
        self.assertEqual((summary["downloaded"], summary["cancelled"]), (3, 0))


class OneShaderPackOfTwoTests(unittest.TestCase):
    def test_packs_limits_the_run_to_the_named_pack(self):
        with TemporaryDirectory() as tmp_dir:
            updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
            urls = []

            def _fake_urlopen(url, timeout=5):
                urls.append(str(url))
                return _FakeResponse(_zip_bytes({"shaders_glsl/handheld/dot.glslp": b"dot"}))

            with patch("urllib.request.urlopen", side_effect=_fake_urlopen):
                summary = updater.download_shader_packs_if_missing(packs=["shaders_glsl"])

            self.assertEqual(urls, ["https://example.invalid/shaders_glsl.zip"])
            self.assertEqual((summary["total"], summary["downloaded"]), (1, 1))
            self.assertEqual(summary["targets"], [str(updater.shader_glsl_dir)])

    def test_no_packs_means_nothing_to_do(self):
        with TemporaryDirectory() as tmp_dir:
            updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
            with patch("urllib.request.urlopen", side_effect=AssertionError("no fetch")):
                summary = updater.download_shader_packs_if_missing(packs=[])
        self.assertEqual((summary["total"], summary["failed"]), (0, 0))

    def test_each_pack_reports_its_progress(self):
        with TemporaryDirectory() as tmp_dir:
            updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
            events = []

            def _fake_urlopen(url, timeout=5):
                return _FakeResponse(_zip_bytes({"shaders_glsl/handheld/dot.glslp": b"dot"}))

            with patch("urllib.request.urlopen", side_effect=_fake_urlopen):
                updater.download_shader_packs_if_missing(on_progress=events.append, packs=["shaders_glsl"])

        self.assertEqual(
            events,
            [{"type": "download_progress", "current": 1, "total": 1, "core_name": "shaders_glsl"}],
        )

    def test_a_disabled_updater_fetches_no_pack(self):
        with TemporaryDirectory() as tmp_dir:
            updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
            updater.settings["enabled"] = False
            with patch("urllib.request.urlopen", side_effect=AssertionError("no fetch")):
                summary = updater.download_shader_packs_if_missing()
        self.assertTrue(summary["disabled"])
        self.assertEqual((summary["total"], summary["downloaded"]), (0, 0))


class WhichShaderPackTheDriverReadsTests(unittest.TestCase):
    def test_gl_reads_glsl(self):
        self.assertEqual(retroarch_buildbot_updater.shader_pack_for("gl"), "shaders_glsl")

    def test_the_vulkan_era_drivers_read_slang(self):
        for driver in ("vulkan", "glcore", "d3d11"):
            with self.subTest(driver=driver):
                self.assertEqual(
                    retroarch_buildbot_updater.shader_pack_for(driver), "shaders_slang"
                )

    def test_auto_follows_the_platform_default(self):
        with patch("openemux.core.video_driver.IS_WINDOWS", False):
            self.assertEqual(retroarch_buildbot_updater.shader_pack_for("auto"), "shaders_glsl")
        with patch("openemux.core.video_driver.IS_WINDOWS", True):
            self.assertEqual(retroarch_buildbot_updater.shader_pack_for("auto"), "shaders_slang")

    def test_a_driver_with_no_shader_pipeline_reads_neither(self):
        self.assertIsNone(retroarch_buildbot_updater.shader_pack_for("sdl2"))


class TheCoreInfoFilesTests(unittest.TestCase):
    """``core_info_base_url`` was configured and never read (issue #442)."""

    def _install(self, tmp_dir, payload=None, error=None):
        updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
        urls = []

        def _fake_urlopen(url, timeout=5):
            urls.append(str(url))
            if error:
                raise error
            return _FakeResponse(payload)

        events = []
        with patch("urllib.request.urlopen", side_effect=_fake_urlopen):
            summary = updater.install_core_info(on_progress=events.append)
        return updater, summary, urls, events

    def test_the_info_files_land_beside_the_cores(self):
        payload = _zip_bytes(
            {
                "snes9x_libretro.info": 'corename = "Snes9x"',
                "mgba_libretro.info": 'corename = "mGBA"',
                "core_info.refresh": "",
            }
        )
        with TemporaryDirectory() as tmp_dir:
            updater, summary, urls, events = self._install(tmp_dir, payload)
            installed = sorted(path.name for path in updater.core_dir.iterdir())
            cache = list(updater.cache_dir.iterdir())

        self.assertEqual(urls, ["https://example.invalid/info.zip"])
        self.assertEqual(installed, ["mgba_libretro.info", "snes9x_libretro.info"])
        self.assertEqual((summary["installed"], summary["failed"]), (2, 0))
        self.assertEqual(events[0]["core_name"], "core_info")
        self.assertEqual(cache, [])

    def test_a_member_name_cannot_steer_the_write_outside_the_core_dir(self):
        payload = _zip_bytes({"../../escape_libretro.info": "x", "nested/a_libretro.info": "y"})
        with TemporaryDirectory() as tmp_dir:
            updater, summary, _, _ = self._install(tmp_dir, payload)
            installed = sorted(path.name for path in updater.core_dir.iterdir())
            escaped = (Path(tmp_dir) / "escape_libretro.info").exists()

        self.assertEqual(installed, ["a_libretro.info", "escape_libretro.info"])
        self.assertFalse(escaped)
        self.assertEqual(summary["installed"], 2)

    def test_an_archive_with_no_info_files_is_a_failure(self):
        with TemporaryDirectory() as tmp_dir:
            _, summary, _, _ = self._install(tmp_dir, _zip_bytes({"README": "x"}))
        self.assertEqual(summary["failed"], 1)
        self.assertIn("no .info", summary["failures"][0]["error"])

    def test_a_download_failure_is_reported_not_raised(self):
        with TemporaryDirectory() as tmp_dir:
            updater, summary, _, _ = self._install(
                tmp_dir, error=urllib.error.HTTPError("u", 404, "gone", None, None)
            )
            cache = list(updater.cache_dir.iterdir())
        self.assertEqual(summary["failed"], 1)
        self.assertEqual(summary["failures"][0]["artifact"], "core_info")
        self.assertEqual(cache, [])

    def test_no_url_is_a_failure_without_a_request(self):
        with TemporaryDirectory() as tmp_dir:
            updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
            updater.settings["core_info_base_url"] = ""
            with patch("urllib.request.urlopen", side_effect=AssertionError("no fetch")):
                summary = updater.install_core_info()
        self.assertEqual(summary["failures"], [{"artifact": "core_info", "error": "missing url"}])

    def test_a_disabled_updater_installs_nothing(self):
        with TemporaryDirectory() as tmp_dir:
            updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
            updater.settings["enabled"] = False
            with patch("urllib.request.urlopen", side_effect=AssertionError("no fetch")):
                summary = updater.install_core_info()
        self.assertTrue(summary["disabled"])
        self.assertEqual((summary["total"], summary["failed"]), (0, 0))


#: A miniature of the buildbot's assets.zip: the subset, and what is left out.
_ASSETS_ZIP_MEMBERS = {
    "COPYING": b"cc-by",
    "ozone/regular.ttf": b"regular",
    "ozone/bold.ttf": b"bold",
    "ozone/png/icons/default.png": b"icon",
    "xmb/monochrome/png/menu_check.png": b"check",
    "xmb/monochrome/font.ttf": b"xmb font",
    "xmb/flatui/png/menu_check.png": b"other theme",
    "glui/png/settings.png": b"glui",
    "pkg/osd-font.ttf": b"osd",
    "pkg/wiiu/cap32.png": b"console port art",
    "sounds/ok.ogg": b"sound",
    "rgui/wallpaper.png": b"rgui",
}


class TheMenuAssetsTests(unittest.TestCase):
    """RetroArch's fonts and icons, the subset its widgets and menus read (issue 1108)."""

    def _updater(self, tmp_dir):
        updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
        updater.settings["assets_url"] = "https://example.invalid/assets.zip"
        return updater

    def _download(self, updater, members=None, **kwargs):
        payload = _zip_bytes(_ASSETS_ZIP_MEMBERS if members is None else members)
        urls = []

        def _fake_urlopen(url, timeout=5):
            urls.append(str(url))
            return _FakeResponse(payload)

        with patch("urllib.request.urlopen", side_effect=_fake_urlopen):
            summary = updater.download_menu_assets_if_missing(**kwargs)
        return summary, urls

    def test_only_the_subset_is_extracted_and_the_zip_is_removed(self):
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir)
            events = []
            summary, urls = self._download(updater, on_progress=events.append)

            root = updater.menu_assets_dir
            kept = sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())
            self.assertEqual(urls, ["https://example.invalid/assets.zip"])
            self.assertEqual((summary["downloaded"], summary["failed"]), (1, 0))
            self.assertEqual(
                kept,
                [
                    "COPYING",
                    "glui/png/settings.png",
                    "ozone/bold.ttf",
                    "ozone/png/icons/default.png",
                    "ozone/regular.ttf",
                    "pkg/osd-font.ttf",
                    "xmb/monochrome/font.ttf",
                    "xmb/monochrome/png/menu_check.png",
                ],
            )
            self.assertEqual(list(updater.cache_dir.iterdir()), [])
            self.assertFalse(root.with_name("retroarch_assets.part").exists())
            self.assertTrue(retroarch_buildbot_updater.has_menu_assets(root))
        self.assertEqual(
            events,
            [{"type": "download_progress", "current": 1, "total": 1, "core_name": "retroarch_assets"}],
        )

    def test_assets_already_there_are_not_fetched_again(self):
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir)
            self._download(updater)
            with patch("urllib.request.urlopen", side_effect=AssertionError("no fetch")):
                summary = updater.download_menu_assets_if_missing()
        self.assertEqual((summary["skipped"], summary["downloaded"]), (1, 0))

    def test_a_disabled_updater_fetches_nothing(self):
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir)
            updater.settings["enabled"] = False
            with patch("urllib.request.urlopen", side_effect=AssertionError("no fetch")):
                summary = updater.download_menu_assets_if_missing()
        self.assertTrue(summary["disabled"])
        self.assertEqual((summary["total"], summary["failed"]), (0, 0))

    def test_a_cancelled_run_starts_nothing_and_fails_nothing(self):
        cancel = threading.Event()
        cancel.set()
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir)
            with patch("urllib.request.urlopen", side_effect=AssertionError("no fetch")):
                summary = updater.download_menu_assets_if_missing(cancel_event=cancel)
        self.assertEqual(summary["cancelled"], 1)
        self.assertEqual(summary["failed"], 0)

    def test_an_unset_cancel_event_changes_nothing(self):
        with TemporaryDirectory() as tmp_dir:
            summary, _ = self._download(self._updater(tmp_dir), cancel_event=threading.Event())
        self.assertEqual(summary["downloaded"], 1)

    def test_no_url_is_a_failure(self):
        with TemporaryDirectory() as tmp_dir:
            updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
            with patch("urllib.request.urlopen", side_effect=AssertionError("no fetch")):
                summary = updater.download_menu_assets_if_missing()
        self.assertEqual(summary["failed"], 1)
        self.assertEqual(summary["failures"][0]["error"], "missing url")

    def test_a_failed_download_leaves_nothing_behind(self):
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir)
            error = urllib.error.HTTPError("https://example.invalid/assets.zip", 404, "gone", None, None)
            with patch("urllib.request.urlopen", side_effect=error):
                summary = updater.download_menu_assets_if_missing()
            self.assertFalse(updater.menu_assets_dir.exists())
            self.assertEqual(list(updater.cache_dir.iterdir()), [])
        self.assertEqual(summary["failed"], 1)
        self.assertIn("404", summary["failures"][0]["error"])

    def test_an_archive_without_the_fonts_installs_nothing_and_keeps_what_was_there(self):
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir)
            # An earlier, incomplete install: one face, no icons.
            leftover = updater.menu_assets_dir / "ozone" / "regular.ttf"
            leftover.parent.mkdir(parents=True)
            leftover.write_bytes(b"old")
            summary, _ = self._download(updater, members={"ozone/regular.ttf": b"new", "sounds/ok.ogg": b"x"})
            self.assertEqual(leftover.read_bytes(), b"old")
            self.assertFalse(updater.menu_assets_dir.with_name("retroarch_assets.part").exists())
        self.assertEqual(summary["failed"], 1)
        self.assertIn("no Ozone fonts", summary["failures"][0]["error"])

    def test_a_complete_download_replaces_an_incomplete_install(self):
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir)
            stale = updater.menu_assets_dir / "ozone" / "stale.ttf"
            stale.parent.mkdir(parents=True)
            stale.write_bytes(b"old")
            summary, _ = self._download(updater)
            self.assertFalse(stale.exists())
            self.assertTrue(retroarch_buildbot_updater.has_menu_assets(updater.menu_assets_dir))
        self.assertEqual(summary["downloaded"], 1)

    def test_a_member_escaping_the_folder_is_skipped(self):
        members = dict(_ASSETS_ZIP_MEMBERS)
        members["ozone/../../escaped.ttf"] = b"evil"
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir)
            with self.assertLogs("openemux.core.retroarch_buildbot_updater", level="WARNING") as logs:
                summary, _ = self._download(updater, members=members)
            self.assertFalse((updater.runtime_dir / "escaped.ttf").exists())
            self.assertFalse((Path(tmp_dir) / "escaped.ttf").exists())
        self.assertEqual(summary["downloaded"], 1)
        self.assertIn("unsafe member", "\n".join(logs.output))

    def test_a_cancel_during_the_download_stops_it_and_leaves_nothing(self):
        cancel = threading.Event()
        payload = _zip_bytes(_ASSETS_ZIP_MEMBERS)

        class _CancelledMidway(_FakeResponse):
            def read(self, size=-1):
                cancel.set()  # the user clicks Cancel after the first chunk
                return super().read(size)

        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir)
            with patch("urllib.request.urlopen", return_value=_CancelledMidway(payload)) as urlopen:
                summary = updater.download_menu_assets_if_missing(cancel_event=cancel)
            self.assertEqual(urlopen.call_count, 1)  # never retried
            self.assertFalse(updater.menu_assets_dir.exists())
            self.assertEqual(list(updater.cache_dir.iterdir()), [])
        self.assertEqual((summary["cancelled"], summary["failed"]), (1, 0))

    def test_a_cancel_during_the_extraction_stops_it_and_leaves_nothing(self):
        cancel = threading.Event()
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir)
            real_download = updater._download_file_with_retries

            def _download_then_cancel(url, destination, cancel_event=None):
                real_download(url, destination)
                cancel.set()

            updater._download_file_with_retries = _download_then_cancel
            summary, _ = self._download(updater, cancel_event=cancel)
            self.assertFalse(updater.menu_assets_dir.exists())
            self.assertFalse(updater.menu_assets_dir.with_name("retroarch_assets.part").exists())
        self.assertEqual((summary["cancelled"], summary["failed"]), (1, 0))

    def test_which_members_belong_to_the_subset(self):
        is_menu_asset = retroarch_buildbot_updater.is_menu_asset
        self.assertTrue(is_menu_asset("COPYING"))
        self.assertTrue(is_menu_asset("ozone/png/icons/default.png"))
        self.assertTrue(is_menu_asset("pkg/osd-font.ttf"))
        self.assertFalse(is_menu_asset("pkg/wiiu/cap32.png"))
        self.assertFalse(is_menu_asset("xmb/flatui/png/menu_check.png"))
        self.assertFalse(is_menu_asset("sounds/ok.ogg"))


def _crc(payload):
    import zlib

    return format(zlib.crc32(payload) & 0xFFFFFFFF, "08x")


class UpdatingTheInstalledCoresTests(unittest.TestCase):
    """Installed cores were never replaced, so PPSSPP 2.0 never arrived (issue 1360)."""

    OLD = b"old build"
    NEW = b"new build"

    def _index_line(self, stem, payload, date="2026-12-11"):
        return f"{date} {_crc(payload)} {_core(stem)}.zip"

    def _updater(self, tmp_dir, installed=None):
        updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
        updater.core_dir.mkdir(parents=True, exist_ok=True)
        for name, payload in (installed or {}).items():
            (updater.core_dir / name).write_bytes(payload)
        return updater

    def _serve(self, index_text, cores=None, listing=None, failing=()):
        """A fake buildbot: the index, the listing and each core's zip."""
        cores = cores or {}
        fetched = []
        if listing is None:
            listing = "".join(f'<a href="{name}.zip">{name}</a>' for name in cores)

        def _fake_urlopen(url, timeout=5):
            url = str(url)
            if url.endswith("/.index-extended"):
                if isinstance(index_text, Exception):
                    raise index_text
                return _FakeResponse(index_text.encode("utf-8"))
            if url.endswith("/buildbot/"):
                return _FakeResponse(listing.encode("utf-8"))
            if url.endswith("info.zip"):
                return _FakeResponse(_zip_bytes({"ppsspp_libretro.info": 'corename = "PPSSPP"'}))
            name = url.rsplit("/", 1)[-1][: -len(".zip")]
            fetched.append(name)
            if name in failing:
                raise urllib.error.HTTPError(url, 404, "gone", None, None)
            return _FakeResponse(_zip_bytes({name: cores[name]}))

        return fetched, patch("urllib.request.urlopen", side_effect=_fake_urlopen)

    # -- the index -------------------------------------------------------
    def test_the_index_is_read_from_beside_the_listing(self):
        text = "\n".join(
            [
                self._index_line("ppsspp", self.NEW),
                "2026-12-11 0000abcd mgba_libretro" + CORE_SUFFIX + ".zip",
                "a malformed line",
                "2026-12-11 zzzzzzzz snes9x_libretro" + CORE_SUFFIX + ".zip",
                "2026-12-11 12345678 ppsspp_libretro" + CORE_SUFFIX + ".sig",
                "2026-12-11 12345678 readme.zip",
                "",
            ]
        )
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir)
            urls = []

            def _fake_urlopen(url, timeout=5):
                urls.append(str(url))
                return _FakeResponse(text.encode("utf-8"))

            with patch("urllib.request.urlopen", side_effect=_fake_urlopen):
                index = updater.fetch_core_index()
        self.assertEqual(urls, ["https://example.invalid/buildbot/.index-extended"])
        self.assertEqual(index, {_core("ppsspp"): _crc(self.NEW), _core("mgba"): "0000abcd"})

    def test_an_index_with_no_core_is_an_error(self):
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir)
            with patch("urllib.request.urlopen", return_value=_FakeResponse(b"<html></html>")):
                with self.assertRaisesRegex(RuntimeError, "lists no cores"):
                    updater.fetch_core_index()

    def test_no_listing_url_is_an_error(self):
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir)
            updater.settings = dict(updater.settings, cores_base_url="")
            with self.assertRaisesRegex(RuntimeError, "no cores_base_url"):
                updater.fetch_core_index()

    def test_a_retry_after_holds_the_index_the_player_asked_for_too(self):
        # Issue 1423: a 429 with Retry-After is recorded, and nothing is
        # asked of the buildbot before that time.
        import email.message
        import io

        from openemux.core.check_schedule import CheckSchedule, RateLimited

        headers = email.message.Message()
        headers["Retry-After"] = "3600"
        refused = urllib.error.HTTPError("u", 429, "Too Many Requests", headers, io.BytesIO(b""))
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir)
            updater.schedule = CheckSchedule(Path(tmp_dir) / "online_checks.json")
            updater.schedule.record("core_index", result={"index": [], "outdated": []})
            with patch("urllib.request.urlopen", side_effect=refused), self.assertLogs(
                "openemux.core.check_schedule", level="INFO"
            ):
                with self.assertRaises(urllib.error.HTTPError):
                    updater.fetch_core_index()
            # What the last good check found is kept.
            self.assertEqual(updater.schedule.result("core_index"), {"index": [], "outdated": []})
            with patch("urllib.request.urlopen") as urlopen:
                with self.assertRaises(RateLimited):
                    updater.fetch_core_index()
            urlopen.assert_not_called()
            # A failure without Retry-After is only raised.
            updater.schedule.record("core_index")
            with patch("urllib.request.urlopen", side_effect=OSError("offline")):
                with self.assertRaises(OSError):
                    updater.fetch_core_index()
            self.assertIsNone(updater.schedule.blocked_until("core_index"))

    # -- what is outdated -----------------------------------------------------
    def test_only_a_listed_core_whose_build_changed_is_outdated(self):
        installed = {
            _core("ppsspp"): self.OLD,  # changed upstream
            _core("mgba"): self.NEW,  # current
            _core("stella"): self.OLD,  # not built here any more
            _core("pokedaisy_gbc"): self.OLD,  # OpenEmux's own optional core
            "ppsspp_libretro.info": b"info",
        }
        index = {
            _core("ppsspp"): _crc(self.NEW),
            _core("mgba"): _crc(self.NEW),
            _core("pokedaisy_gbc"): _crc(self.NEW),
        }
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir, installed)
            (updater.core_dir / "nested").mkdir()
            self.assertEqual(updater.outdated_cores(dict(index, nested="0")), [_core("ppsspp")])

    def test_no_core_folder_has_nothing_outdated(self):
        with TemporaryDirectory() as tmp_dir:
            updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
            self.assertEqual(updater.outdated_cores({_core("ppsspp"): "0"}), [])

    def test_a_second_check_reads_no_core_again(self):
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir, {_core("ppsspp"): self.OLD})
            index = {_core("ppsspp"): _crc(self.NEW)}
            self.assertEqual(updater.outdated_cores(index), [_core("ppsspp")])
            with patch("builtins.open", side_effect=AssertionError("core read again")):
                self.assertEqual(updater.outdated_cores(index), [_core("ppsspp")])

    def test_a_core_that_changed_on_disk_is_read_again(self):
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir, {_core("ppsspp"): self.OLD})
            index = {_core("ppsspp"): _crc(self.NEW)}
            self.assertEqual(updater.outdated_cores(index), [_core("ppsspp")])
            (updater.core_dir / _core("ppsspp")).write_bytes(self.NEW + b"")
            # Same size: only the mtime tells, so make sure it moved.
            import os

            path = updater.core_dir / _core("ppsspp")
            stat = path.stat()
            os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
            self.assertEqual(updater.outdated_cores(index), [])

    def test_a_corrupt_checksum_file_is_set_aside_and_rebuilt(self):
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir, {_core("ppsspp"): self.NEW})
            updater.runtime_dir.mkdir(parents=True, exist_ok=True)
            checksums = updater.runtime_dir / retroarch_buildbot_updater.CORE_CHECKSUMS_FILE
            checksums.write_text("{not json", encoding="utf-8")
            self.assertEqual(updater.outdated_cores({_core("ppsspp"): _crc(self.NEW)}), [])
            self.assertIn(_core("ppsspp"), checksums.read_text(encoding="utf-8"))

    def test_a_checksum_file_of_the_wrong_shape_is_ignored(self):
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir)
            updater.runtime_dir.mkdir(parents=True, exist_ok=True)
            checksums = updater.runtime_dir / retroarch_buildbot_updater.CORE_CHECKSUMS_FILE
            checksums.write_text("[1, 2]", encoding="utf-8")
            self.assertEqual(updater._load_checksums(), {})
            checksums.write_text('{"a": 1, "b": {"crc": "x"}}', encoding="utf-8")
            self.assertEqual(updater._load_checksums(), {"b": {"crc": "x"}})

    def test_checksums_that_cannot_be_saved_cost_only_a_warning(self):
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir, {_core("ppsspp"): self.OLD})
            with patch.object(
                retroarch_buildbot_updater, "atomic_write_text", side_effect=OSError("read-only")
            ), self.assertLogs("openemux.core.retroarch_buildbot_updater", "WARNING"):
                self.assertEqual(
                    updater.outdated_cores({_core("ppsspp"): _crc(self.NEW)}), [_core("ppsspp")]
                )

    def test_a_core_that_cannot_be_read_is_left_out(self):
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir, {_core("ppsspp"): self.OLD})
            with patch.object(updater, "local_core_crc", side_effect=OSError("unreadable")):
                self.assertEqual(updater.outdated_cores({_core("ppsspp"): _crc(self.NEW)}), [])

    def test_a_cancelled_check_stops_reading(self):
        cancel = threading.Event()
        cancel.set()
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir, {_core("ppsspp"): self.OLD})
            index = {_core("ppsspp"): _crc(self.NEW)}
            self.assertEqual(updater.outdated_cores(index, cancel_event=cancel), [])

    # -- the update -----------------------------------------------------------
    def test_an_outdated_core_is_replaced_and_its_info_refreshed(self):
        installed = {_core("ppsspp"): self.OLD, _core("mgba"): self.NEW}
        index = "\n".join(
            [self._index_line("ppsspp", self.NEW), self._index_line("mgba", self.NEW)]
        )
        told = []
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir, installed)
            fetched, fake = self._serve(index, {_core("ppsspp"): self.NEW, _core("mgba"): self.NEW})
            with fake:
                summary = updater.update_installed_cores(on_outdated=told.append)
            core = (updater.core_dir / _core("ppsspp")).read_bytes()
            info = (updater.core_dir / "ppsspp_libretro.info").exists()
            # The new build is recorded, so the next check reads nothing.
            with fake, patch("builtins.open", side_effect=AssertionError("core read again")):
                again = updater.check_core_updates()
        self.assertEqual(fetched, [_core("ppsspp")])
        self.assertEqual(core, self.NEW)
        self.assertTrue(info)
        self.assertEqual(told, [[_core("ppsspp")]])
        self.assertEqual(summary["outdated"], [_core("ppsspp")])
        self.assertEqual((summary["downloaded"], summary["failed"]), (1, 0))
        self.assertEqual(again, [])

    def test_an_updated_core_fetches_its_system_files_again(self):
        # A newer dolphin may want newer Sys files (issue 1513); mGBA has none.
        installed = {_core("ppsspp"): self.OLD, _core("mgba"): self.OLD}
        index = "\n".join(
            [self._index_line("ppsspp", self.NEW), self._index_line("mgba", self.NEW)]
        )
        for only, expected in (([_core("ppsspp")], [system_packs.PPSSPP]), ([_core("mgba")], None)):
            with self.subTest(only=only), TemporaryDirectory() as tmp_dir:
                updater = self._updater(tmp_dir, installed)
                _fetched, fake = self._serve(index, {_core("ppsspp"): self.NEW, _core("mgba"): self.NEW})
                with fake, patch.object(
                    updater, "download_system_packs_if_missing", return_value={"downloaded": 1}
                ) as packs:
                    summary = updater.update_installed_cores(only=only)
                if expected is None:
                    packs.assert_not_called()
                    self.assertNotIn("packs", summary)
                else:
                    packs.assert_called_once_with(cancel_event=None, packs=expected, refresh=True)
                    self.assertEqual(summary["packs"], {"downloaded": 1})

    def test_only_limits_the_update_to_those_cores(self):
        # A console page updates its own cores (issue 1394).
        installed = {_core("ppsspp"): self.OLD, _core("mgba"): self.OLD}
        index = "\n".join(
            [self._index_line("ppsspp", self.NEW), self._index_line("mgba", self.NEW)]
        )
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir, installed)
            fetched, fake = self._serve(index, {_core("ppsspp"): self.NEW, _core("mgba"): self.NEW})
            with fake:
                summary = updater.update_installed_cores(only=[_core("mgba")])
            ppsspp = (updater.core_dir / _core("ppsspp")).read_bytes()
        self.assertEqual(fetched, [_core("mgba")])
        self.assertEqual(summary["outdated"], [_core("mgba")])
        self.assertEqual(ppsspp, self.OLD)

    def test_up_to_date_cores_download_nothing(self):
        told = []
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir, {_core("ppsspp"): self.NEW})
            fetched, fake = self._serve(self._index_line("ppsspp", self.NEW), {_core("ppsspp"): self.NEW})
            with fake:
                summary = updater.update_installed_cores(on_outdated=told.append)
        self.assertEqual(fetched, [])
        self.assertEqual(told, [])
        self.assertEqual((summary["outdated"], summary["downloaded"]), ([], 0))

    def test_a_failed_download_keeps_the_old_core(self):
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir, {_core("ppsspp"): self.OLD})
            _, fake = self._serve(
                self._index_line("ppsspp", self.NEW),
                {_core("ppsspp"): self.NEW},
                failing={_core("ppsspp")},
            )
            with fake:
                summary = updater.update_installed_cores()
            core = (updater.core_dir / _core("ppsspp")).read_bytes()
            leftovers = [p.name for p in updater.core_dir.iterdir() if p.name.endswith(".part")]
        self.assertEqual(core, self.OLD)
        self.assertEqual(leftovers, [])
        self.assertEqual((summary["downloaded"], summary["failed"]), (0, 1))
        self.assertEqual(summary["failures"][0]["artifact"], _core("ppsspp") + ".zip")

    def test_a_cancel_before_the_downloads_keeps_every_core(self):
        cancel = threading.Event()
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir, {_core("ppsspp"): self.OLD})
            fetched, fake = self._serve(self._index_line("ppsspp", self.NEW), {_core("ppsspp"): self.NEW})
            with fake:
                summary = updater.update_installed_cores(on_outdated=lambda _o: cancel.set(), cancel_event=cancel)
            core = (updater.core_dir / _core("ppsspp")).read_bytes()
        self.assertEqual(fetched, [])
        self.assertEqual(core, self.OLD)
        self.assertTrue(summary["cancelled"])
        self.assertEqual(summary["downloaded"], 0)

    def test_a_cancel_during_the_check_downloads_nothing(self):
        cancel = threading.Event()
        cancel.set()
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir, {_core("ppsspp"): self.OLD})
            fetched, fake = self._serve(self._index_line("ppsspp", self.NEW), {_core("ppsspp"): self.NEW})
            with fake:
                summary = updater.update_installed_cores(cancel_event=cancel)
        self.assertEqual(fetched, [])
        self.assertTrue(summary["cancelled"])

    def test_an_index_that_cannot_be_read_downloads_nothing(self):
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir, {_core("ppsspp"): self.OLD})
            fetched, fake = self._serve(urllib.error.URLError("offline"))
            with fake:
                summary = updater.update_installed_cores()
        self.assertEqual(fetched, [])
        self.assertIn("offline", summary["error"])
        self.assertEqual(summary["downloaded"], 0)

    def test_turned_off_downloads_nothing(self):
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir, {_core("ppsspp"): self.OLD})
            updater.settings = dict(updater.settings, enabled=False)
            fetched, fake = self._serve(self._index_line("ppsspp", self.NEW))
            with fake:
                summary = updater.update_installed_cores()
        self.assertEqual(fetched, [])
        self.assertTrue(summary["disabled"])

    def test_a_replaced_core_that_cannot_be_read_back_is_forgotten(self):
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir, {_core("ppsspp"): self.OLD})
            _, fake = self._serve(self._index_line("ppsspp", self.NEW), {_core("ppsspp"): self.NEW})
            real = updater.local_core_crc
            calls = []

            def _crc_then_fail(path, checksums):
                calls.append(path.name)
                if len(calls) > 1:
                    raise OSError("gone")
                return real(path, checksums)

            with fake, patch.object(updater, "local_core_crc", side_effect=_crc_then_fail):
                summary = updater.update_installed_cores()
            recorded = updater._load_checksums()
        self.assertEqual(summary["downloaded"], 1)
        self.assertNotIn(_core("ppsspp"), recorded)

    def test_an_outdated_core_missing_from_the_listing_is_a_failure(self):
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir, {_core("ppsspp"): self.OLD})
            fetched, fake = self._serve(self._index_line("ppsspp", self.NEW), listing="<html></html>"
                                        + f'<a href="{_core("mgba")}.zip">x</a>')
            with fake:
                summary = updater.update_installed_cores()
        self.assertEqual(fetched, [])
        self.assertEqual((summary["downloaded"], summary["failed"]), (0, 1))
        self.assertEqual(
            summary["failures"], [{"artifact": _core("ppsspp"), "error": "not in the core listing"}]
        )


    # -- an index that does not describe the served file (issue 1370) --------
    WRONG = "0494dfd7"

    def _wrong_line(self, stem, crc=None, date="2026-12-11"):
        return f"{date} {crc or self.WRONG} {_core(stem)}.zip"

    def test_a_core_updated_against_a_wrong_index_entry_is_not_offered_again(self):
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir, {_core("ppsspp"): self.OLD})
            fetched, fake = self._serve(self._wrong_line("ppsspp"), {_core("ppsspp"): self.NEW})
            with fake, self.assertLogs("openemux.core.retroarch_buildbot_updater", "WARNING") as logs:
                summary = updater.update_installed_cores()
            with fake:
                again = updater.check_core_updates()
                second = updater.update_installed_cores()
            recorded = updater._load_checksums()[_core("ppsspp")]
        self.assertEqual(summary["downloaded"], 1)
        self.assertEqual(fetched, [_core("ppsspp")])
        self.assertEqual(again, [])
        self.assertEqual((second["outdated"], second["downloaded"]), ([], 0))
        self.assertEqual(recorded["index_crc"], self.WRONG)
        self.assertEqual(recorded["crc"], _crc(self.NEW))
        mismatch = [line for line in logs.output if "does not match the buildbot index" in line]
        self.assertEqual(len(mismatch), 1)
        self.assertIn(_core("ppsspp"), mismatch[0])
        self.assertIn(f"index_crc={self.WRONG}", mismatch[0])
        self.assertIn(f"actual_crc={_crc(self.NEW)}", mismatch[0])

    def test_a_new_index_entry_is_offered_again(self):
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir, {_core("ppsspp"): self.OLD})
            _, fake = self._serve(self._wrong_line("ppsspp"), {_core("ppsspp"): self.NEW})
            with fake, self.assertLogs("openemux.core.retroarch_buildbot_updater", "WARNING"):
                updater.update_installed_cores()
            # Only the date moved: the same entry, still current.
            self.assertEqual(
                updater.outdated_cores({_core("ppsspp"): self.WRONG}), []
            )
            self.assertEqual(
                updater.outdated_cores({_core("ppsspp"): "1234abcd"}), [_core("ppsspp")]
            )

    def test_a_record_stops_counting_once_the_core_file_changes(self):
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir, {_core("ppsspp"): self.OLD})
            _, fake = self._serve(self._wrong_line("ppsspp"), {_core("ppsspp"): self.NEW})
            with fake, self.assertLogs("openemux.core.retroarch_buildbot_updater", "WARNING"):
                updater.update_installed_cores()
            (updater.core_dir / _core("ppsspp")).write_bytes(b"replaced by hand")
            self.assertEqual(
                updater.outdated_cores({_core("ppsspp"): self.WRONG}), [_core("ppsspp")]
            )

    def test_a_core_whose_download_failed_gets_no_record(self):
        installed = {_core("ppsspp"): self.OLD, _core("mgba"): self.OLD}
        index = "\n".join([self._wrong_line("ppsspp"), self._index_line("mgba", self.NEW)])
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir, installed)
            _, fake = self._serve(
                index,
                {_core("ppsspp"): self.NEW, _core("mgba"): self.NEW},
                failing={_core("ppsspp")},
            )
            with fake:
                summary = updater.update_installed_cores()
            recorded = updater._load_checksums()
            with fake:
                again = updater.check_core_updates()
        self.assertEqual((summary["downloaded"], summary["failed"]), (1, 1))
        self.assertNotIn("index_crc", recorded[_core("ppsspp")])
        self.assertEqual(recorded[_core("mgba")]["index_crc"], _crc(self.NEW))
        self.assertEqual(again, [_core("ppsspp")])

    def test_a_record_survives_a_new_timestamp_on_the_same_file(self):
        import os

        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir, {_core("ppsspp"): self.OLD})
            _, fake = self._serve(self._wrong_line("ppsspp"), {_core("ppsspp"): self.NEW})
            with fake, self.assertLogs("openemux.core.retroarch_buildbot_updater", "WARNING"):
                updater.update_installed_cores()
            path = updater.core_dir / _core("ppsspp")
            stat = path.stat()
            os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
            self.assertEqual(updater.outdated_cores({_core("ppsspp"): self.WRONG}), [])
            self.assertEqual(updater._load_checksums()[_core("ppsspp")]["index_crc"], self.WRONG)

    def test_a_check_beside_an_update_keeps_the_record_the_update_wrote(self):
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(
                tmp_dir, {_core("ppsspp"): self.NEW, _core("mgba"): self.NEW}
            )
            index = {_core("ppsspp"): self.WRONG, _core("mgba"): _crc(self.NEW)}
            real_load = updater._load_checksums
            loads = []

            def _load_then_record():
                # The check's own snapshot comes first; an update records the
                # index entry before the check saves.
                result = real_load()
                loads.append(1)
                if len(loads) == 1:
                    recorded = real_load()
                    updater.local_core_crc(updater.core_dir / _core("ppsspp"), recorded)
                    updater.local_core_crc(updater.core_dir / _core("mgba"), recorded)
                    recorded[_core("ppsspp")]["index_crc"] = self.WRONG
                    updater._save_checksums(recorded)
                return result

            with patch.object(updater, "_load_checksums", side_effect=_load_then_record):
                self.assertEqual(updater.outdated_cores(index), [_core("ppsspp")])
            saved = updater._load_checksums()
            self.assertEqual(saved[_core("ppsspp")]["index_crc"], self.WRONG)
            self.assertNotIn("index_crc", saved[_core("mgba")])
            self.assertEqual(updater.outdated_cores(index), [])

    def test_the_update_reads_the_index_once(self):
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir, {_core("ppsspp"): self.OLD})
            _, fake = self._serve(self._index_line("ppsspp", self.NEW), {_core("ppsspp"): self.NEW})
            with fake as urlopen:
                updater.update_installed_cores()
            asked = [str(call.args[0]) for call in urlopen.call_args_list]
        self.assertEqual([url for url in asked if url.endswith(".index-extended")], [
            "https://example.invalid/buildbot/.index-extended"
        ])


_PPSSPP_ZIP_MEMBERS = {
    "PPSSPP/": b"",
    "PPSSPP/compat.ini": b"[ForceUMDDelay]\n",
    "PPSSPP/ppge_atlas.zim": b"ZIMG",
    "PPSSPP/flash0/font/ltn0.pgf": b"PGF0",
    "PPSSPP/lang/en_US.ini": b"[Dialog]\n",
    "README.txt": b"outside the folder",
}


class TheSystemPacksTests(unittest.TestCase):
    """PPSSPP's system files, downloaded into the runtime folder (issue 1359)."""

    def _updater(self, tmp_dir):
        updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
        updater.settings["system_pack_url"] = "https://example.invalid/system/{name}.zip"
        return updater

    def _download(self, updater, members=None, **kwargs):
        payload = _zip_bytes(_PPSSPP_ZIP_MEMBERS if members is None else members)
        urls = []

        def _fake_urlopen(url, timeout=5):
            urls.append(str(url))
            return _FakeResponse(payload)

        kwargs.setdefault("packs", [system_packs.PPSSPP])
        with patch("urllib.request.urlopen", side_effect=_fake_urlopen):
            summary = updater.download_system_packs_if_missing(**kwargs)
        return summary, urls, payload

    def test_the_folder_is_extracted_marked_and_the_zip_removed(self):
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir)
            events = []
            summary, urls, payload = self._download(updater, on_progress=events.append)
            root = system_packs.pack_dir(updater.runtime_dir, system_packs.PPSSPP)
            kept = sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())
            stamp = system_packs.read_stamp(root)
            self.assertEqual(list(updater.cache_dir.iterdir()), [])
            self.assertFalse(root.with_name("PPSSPP.part").exists())
        self.assertEqual(urls, ["https://example.invalid/system/PPSSPP.zip"])
        self.assertEqual((summary["downloaded"], summary["failed"]), (1, 0))
        self.assertEqual(
            kept,
            [".openemux-pack", "compat.ini", "flash0/font/ltn0.pgf", "lang/en_US.ini", "ppge_atlas.zim"],
        )
        self.assertEqual(stamp, hashlib.sha256(payload).hexdigest())
        self.assertEqual(
            events, [{"type": "download_progress", "current": 1, "total": 1, "core_name": "PPSSPP"}]
        )

    def test_a_pack_already_there_is_not_fetched_again(self):
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir)
            self._download(updater)
            with patch("urllib.request.urlopen", side_effect=AssertionError("no fetch")):
                summary = updater.download_system_packs_if_missing(packs=[system_packs.PPSSPP])
        self.assertEqual((summary["skipped"], summary["downloaded"]), (1, 0))

    def test_a_disabled_updater_fetches_nothing(self):
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir)
            updater.settings["enabled"] = False
            with patch("urllib.request.urlopen", side_effect=AssertionError("no fetch")):
                summary = updater.download_system_packs_if_missing(packs=[system_packs.PPSSPP])
        self.assertTrue(summary["disabled"])
        self.assertEqual((summary["total"], summary["failed"]), (0, 0))

    def test_a_cancelled_run_starts_nothing_and_fails_nothing(self):
        cancel = threading.Event()
        cancel.set()
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir)
            with patch("urllib.request.urlopen", side_effect=AssertionError("no fetch")):
                summary = updater.download_system_packs_if_missing(cancel_event=cancel, packs=[system_packs.PPSSPP])
        self.assertEqual((summary["cancelled"], summary["failed"]), (1, 0))

    def test_no_url_is_a_failure(self):
        with TemporaryDirectory() as tmp_dir:
            updater = RetroArchBuildbotUpdater(_FakeConfigManager(tmp_dir))
            with patch("urllib.request.urlopen", side_effect=AssertionError("no fetch")):
                summary = updater.download_system_packs_if_missing(packs=[system_packs.PPSSPP])
        self.assertEqual(summary["failed"], 1)
        self.assertEqual(summary["failures"], [{"artifact": "PPSSPP", "error": "missing url"}])

    def test_a_failed_download_leaves_nothing_behind(self):
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir)
            error = urllib.error.HTTPError("https://example.invalid/PPSSPP.zip", 404, "gone", None, None)
            with patch("urllib.request.urlopen", side_effect=error), self.assertLogs(
                "openemux.core.retroarch_buildbot_updater", level="WARNING"
            ):
                summary = updater.download_system_packs_if_missing(packs=[system_packs.PPSSPP])
            self.assertFalse(system_packs.pack_dir(updater.runtime_dir, system_packs.PPSSPP).exists())
            self.assertEqual(list(updater.cache_dir.iterdir()), [])
        self.assertEqual(summary["failed"], 1)
        self.assertIn("404", summary["failures"][0]["error"])

    def test_an_archive_without_the_required_files_keeps_what_was_there(self):
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir)
            root = system_packs.pack_dir(updater.runtime_dir, system_packs.PPSSPP)
            root.mkdir(parents=True)
            (root / "compat.ini").write_bytes(b"old")
            with self.assertLogs("openemux.core.retroarch_buildbot_updater", level="WARNING"):
                summary, _, _ = self._download(updater, members={"PPSSPP/lang/en_US.ini": b"x"})
            self.assertEqual((root / "compat.ini").read_bytes(), b"old")
            self.assertFalse(root.with_name("PPSSPP.part").exists())
        self.assertEqual(summary["failed"], 1)
        self.assertIn("no PPSSPP/compat.ini", summary["failures"][0]["error"])

    def test_a_complete_download_replaces_an_unmarked_copy(self):
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir)
            root = system_packs.pack_dir(updater.runtime_dir, system_packs.PPSSPP)
            root.mkdir(parents=True)
            for name in ("compat.ini", "ppge_atlas.zim", "stale.ini"):
                (root / name).write_bytes(b"old")
            summary, _, _ = self._download(updater)
            self.assertFalse((root / "stale.ini").exists())
            self.assertTrue(system_packs.pack_ready(updater.runtime_dir, system_packs.PPSSPP))
        self.assertEqual(summary["downloaded"], 1)

    def test_a_member_escaping_the_folder_is_skipped(self):
        members = dict(_PPSSPP_ZIP_MEMBERS)
        members["PPSSPP/../../escaped.ini"] = b"evil"
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir)
            with self.assertLogs("openemux.core.retroarch_buildbot_updater", level="WARNING") as logs:
                summary, _, _ = self._download(updater, members=members)
            self.assertFalse((updater.runtime_dir / "escaped.ini").exists())
            self.assertFalse((Path(tmp_dir) / "escaped.ini").exists())
        self.assertEqual(summary["downloaded"], 1)
        self.assertIn("unsafe member", "\n".join(logs.output))

    def test_a_cancel_during_the_extraction_stops_it_and_leaves_nothing(self):
        cancel = threading.Event()
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir)
            real_download = updater._download_file_with_retries

            def _download_then_cancel(url, destination, cancel_event=None, retries=None):
                real_download(url, destination)
                cancel.set()

            updater._download_file_with_retries = _download_then_cancel
            summary, _, _ = self._download(updater, cancel_event=cancel)
            root = system_packs.pack_dir(updater.runtime_dir, system_packs.PPSSPP)
            self.assertFalse(root.exists())
            self.assertFalse(root.with_name("PPSSPP.part").exists())
        self.assertEqual((summary["cancelled"], summary["failed"]), (1, 0))

    def test_a_quick_fetch_tries_once(self):
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir)
            error = urllib.error.HTTPError("https://example.invalid/PPSSPP.zip", 503, "busy", None, None)
            with patch("urllib.request.urlopen", side_effect=error) as urlopen, self.assertLogs(
                "openemux.core.retroarch_buildbot_updater", level="WARNING"
            ):
                summary = updater.download_system_packs_if_missing(quick=True, packs=[system_packs.PPSSPP])
        self.assertEqual(urlopen.call_count, 1)
        self.assertEqual(summary["failed"], 1)

    def test_a_pack_that_arrived_while_waiting_is_not_fetched_again(self):
        # The start-up pass finished it while a launch waited on the lock.
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir)
            ready = iter([False, True])
            with patch.object(system_packs, "pack_ready", side_effect=lambda *_a: next(ready)), \
                    patch("urllib.request.urlopen", side_effect=AssertionError("no fetch")):
                summary = updater.download_system_packs_if_missing(packs=[system_packs.PPSSPP])
        self.assertEqual((summary["skipped"], summary["downloaded"]), (1, 0))

    def test_every_pack_by_default(self):
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir)
            with patch("urllib.request.urlopen", side_effect=AssertionError("no fetch")), \
                    patch.object(updater, "_download_system_pack") as download:
                summary = updater.download_system_packs_if_missing()
        self.assertEqual([c.args[0] for c in download.call_args_list], list(system_packs.PACKS))
        self.assertEqual(summary["downloaded"], len(system_packs.PACKS))

    def test_dolphins_pack_is_its_dolphin_emu_folder(self):
        # Dolphin.zip holds dolphin-emu/, not Dolphin/ (issue 1513).
        members = {
            "dolphin-emu/Sys/codehandler.bin": b"GECKO",
            "dolphin-emu/Sys/GC/font_western.bin": b"FONT",
            "dolphin-emu/Sys/wiitdb-en.txt": b"TITLES",
            "dolphin-emu/license.txt": b"GPL",
            "Dolphin/Sys/codehandler.bin": b"not this one",
        }
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir)
            summary, urls, _ = self._download(updater, members=members, packs=[system_packs.DOLPHIN])
            root = system_packs.pack_dir(updater.runtime_dir, system_packs.DOLPHIN)
            kept = sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())
            code = (root / "Sys/codehandler.bin").read_bytes()
        self.assertEqual(urls, ["https://example.invalid/system/Dolphin.zip"])
        self.assertEqual(summary["downloaded"], 1)
        self.assertEqual(
            kept,
            [".openemux-pack", "Sys/GC/font_western.bin", "Sys/codehandler.bin", "Sys/wiitdb-en.txt", "license.txt"],
        )
        self.assertEqual(code, b"GECKO")

    def test_a_refresh_fetches_a_pack_already_there_again(self):
        with TemporaryDirectory() as tmp_dir:
            updater = self._updater(tmp_dir)
            self._download(updater)
            first = system_packs.read_stamp(system_packs.pack_dir(updater.runtime_dir, system_packs.PPSSPP))
            members = dict(_PPSSPP_ZIP_MEMBERS, **{"PPSSPP/compat.ini": b"[Newer]\n"})
            summary, urls, _ = self._download(updater, members=members, refresh=True)
            second = system_packs.read_stamp(system_packs.pack_dir(updater.runtime_dir, system_packs.PPSSPP))
        self.assertEqual((summary["downloaded"], summary["skipped"]), (1, 0))
        self.assertEqual(len(urls), 1)
        self.assertNotEqual(first, second)
