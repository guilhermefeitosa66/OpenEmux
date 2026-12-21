"""Optional cores from openemux-cores: catalog, manifest, download and verify (issue 1025)."""

import hashlib
import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from openemux.core import extra_cores
from openemux.core.extra_cores import (
    CANCELLED,
    FAILED,
    MANIFEST_URL,
    MISMATCH,
    READY,
    UNAVAILABLE,
    ExtraCoreInstaller,
    ManifestError,
    extra_core_name,
    extra_cores_for_console,
    is_extra_core,
    parse_manifest,
)
from openemux.core.platform import BUILDBOT_OS, CORE_SUFFIX, MACHINE

CORE_BYTES = b"\x7fELF pretend core"
INFO_BYTES = b'corename = "PokeDaisy (Game Boy Advance)"\n'


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _manifest(core_sha=None, info_sha=None, release="pokedaisy-v1.6.2.2-b1", os_name=BUILDBOT_OS, arch=MACHINE, info=True):
    data = {
        "schema": 1,
        "release": release,
        "upstream": {"tag": "v1.6.2.2"},
        "info": {},
        "cores": [
            {"core": "pokedaisy_gbc_libretro", "os": "other", "arch": arch, "asset": "x", "sha256": "0"},
            {
                "core": "pokedaisy_gba_libretro",
                "os": os_name,
                "arch": arch,
                "asset": f"pokedaisy_gba_libretro-{os_name}-{arch}{CORE_SUFFIX}",
                "sha256": core_sha or _sha(CORE_BYTES),
            },
            "not a dict",
        ],
    }
    if info:
        data["info"]["pokedaisy_gba_libretro"] = {
            "asset": "pokedaisy_gba_libretro.info",
            "sha256": info_sha or _sha(INFO_BYTES),
        }
    return data


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


class _Config:
    def __init__(self, enabled=True):
        self.enabled = enabled

    def get_retroarch_updater_settings(self):
        return {"enabled": self.enabled, "request_timeout_sec": 2}


class _Net:
    """Serves the manifest and the assets; records what was asked for."""

    def __init__(self, manifest, core=CORE_BYTES, info=INFO_BYTES, fail=()):
        self.manifest = manifest
        self.core = core
        self.info = info
        self.fail = set(fail)
        self.urls = []

    def __call__(self, url, timeout=None):
        self.urls.append(url)
        if any(part in url for part in self.fail):
            raise OSError(f"offline: {url}")
        if url == MANIFEST_URL:
            raw = self.manifest if isinstance(self.manifest, bytes) else json.dumps(self.manifest).encode()
            return _Response(raw)
        if url.endswith(".info"):
            return _Response(self.info)
        return _Response(self.core)


class CatalogTests(unittest.TestCase):
    def test_extra_cores_are_known_by_either_extension(self):
        self.assertTrue(is_extra_core("pokedaisy_gba_libretro.so"))
        self.assertTrue(is_extra_core("pokedaisy_gba_libretro.dll"))
        self.assertFalse(is_extra_core("mgba_libretro.so"))
        self.assertFalse(is_extra_core(None))
        self.assertFalse(is_extra_core(""))

    def test_names(self):
        self.assertEqual(extra_core_name("pokedaisy_ds_libretro.so"), "PokeDaisy (Nintendo DS)")
        self.assertEqual(extra_core_name("snes9x_libretro.so"), "")

    def test_cores_per_console_with_this_platforms_extension(self):
        self.assertEqual(extra_cores_for_console("GB"), ["pokedaisy_gbc_libretro" + CORE_SUFFIX])
        self.assertEqual(extra_cores_for_console("GBC"), ["pokedaisy_gbc_libretro" + CORE_SUFFIX])
        self.assertEqual(extra_cores_for_console("GBA"), ["pokedaisy_gba_libretro" + CORE_SUFFIX])
        self.assertEqual(extra_cores_for_console("NDS"), ["pokedaisy_ds_libretro" + CORE_SUFFIX])
        self.assertEqual(extra_cores_for_console("SFC"), [])

    def test_never_an_automatic_candidate(self):
        from openemux.core.systems import curated_core_filenames

        self.assertFalse([name for name in curated_core_filenames() if is_extra_core(name)])

    def test_attribution_is_the_notice_text_verbatim(self):
        self.assertEqual(
            extra_cores.POKEDAISY_ATTRIBUTION,
            "Based on PokeDaisy by Lidor Itzhari - https://github.com/lidor30/pokedaisy",
        )


class ParseManifestTests(unittest.TestCase):
    def test_a_good_manifest(self):
        data = parse_manifest(json.dumps(_manifest()).encode())
        self.assertEqual(data["release"], "pokedaisy-v1.6.2.2-b1")

    def test_refusals(self):
        bad = [
            b"{not json",
            None,
            b"[]",
            json.dumps(dict(_manifest(), schema=2)).encode(),
            json.dumps(dict(_manifest(), release="")).encode(),
            json.dumps(dict(_manifest(), cores={})).encode(),
            json.dumps(dict(_manifest(), info=[])).encode(),
        ]
        for raw in bad:
            with self.subTest(raw=raw), self.assertRaises(ManifestError):
                parse_manifest(raw)


class InstallerTestBase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.core_dir = self.root / "cores"
        self.record = self.root / "extra_cores.json"
        flatpak = mock.patch("openemux.core.extra_cores.is_running_in_flatpak", return_value=False)
        flatpak.start()
        self.addCleanup(flatpak.stop)

    def installer(self, net, enabled=True):
        return ExtraCoreInstaller(_Config(enabled), self.core_dir, record_file=self.record, opener=net)


class InstallTests(InstallerTestBase):
    def test_installs_the_core_and_its_info_after_checking_both(self):
        net = _Net(_manifest())
        events = []
        state = self.installer(net).install("pokedaisy_gba_libretro" + CORE_SUFFIX, on_progress=events.append)
        self.assertEqual(state, READY)
        self.assertEqual((self.core_dir / ("pokedaisy_gba_libretro" + CORE_SUFFIX)).read_bytes(), CORE_BYTES)
        self.assertEqual((self.core_dir / "pokedaisy_gba_libretro.info").read_bytes(), INFO_BYTES)
        self.assertEqual([e["current"] for e in events], [1, 2])
        self.assertIn("/releases/download/pokedaisy-v1.6.2.2-b1/pokedaisy_gba_libretro-", net.urls[1])
        record = json.loads(self.record.read_text())
        self.assertEqual(record["cores"]["pokedaisy_gba_libretro"]["sha256"], _sha(CORE_BYTES))
        self.assertEqual(list(self.core_dir.glob("*.part")), [])

    def test_a_manifest_without_info_installs_the_core_alone(self):
        state = self.installer(_Net(_manifest(info=False))).install("pokedaisy_gba_libretro.so")
        self.assertEqual(state, READY)
        self.assertFalse((self.core_dir / "pokedaisy_gba_libretro.info").exists())

    def test_a_checksum_mismatch_installs_nothing(self):
        state = self.installer(_Net(_manifest(core_sha="ab" * 32))).install("pokedaisy_gba_libretro.so")
        self.assertEqual(state, MISMATCH)
        self.assertEqual(list(self.core_dir.iterdir()), [])
        self.assertFalse(self.record.exists())

    def test_a_tampered_info_stops_the_install(self):
        state = self.installer(_Net(_manifest(info_sha="cd" * 32))).install("pokedaisy_gba_libretro.so")
        self.assertEqual(state, MISMATCH)
        self.assertFalse((self.core_dir / "pokedaisy_gba_libretro.info").exists())
        # The verified core is not moved into place without its .info either.
        self.assertEqual(list(self.core_dir.iterdir()), [])
        self.assertFalse(self.record.exists())

    def test_offline_manifest_fails(self):
        net = _Net(_manifest(), fail=["manifest.json"])
        self.assertEqual(self.installer(net).install("pokedaisy_gba_libretro.so"), FAILED)

    def test_a_broken_asset_download_fails(self):
        net = _Net(_manifest(), fail=["/releases/download/"])
        self.assertEqual(self.installer(net).install("pokedaisy_gba_libretro.so"), FAILED)
        self.assertEqual(list(self.core_dir.glob("*")), [])

    def test_cancelled_midway(self):
        cancel = threading.Event()
        cancel.set()
        state = self.installer(_Net(_manifest())).install("pokedaisy_gba_libretro.so", cancel_event=cancel)
        self.assertEqual(state, CANCELLED)
        self.assertEqual(list(self.core_dir.glob("*")), [])

    def test_no_build_for_this_platform(self):
        net = _Net(_manifest(arch="mips"))
        self.assertEqual(self.installer(net).install("pokedaisy_gba_libretro.so"), UNAVAILABLE)

    def test_not_an_optional_core(self):
        net = _Net(_manifest())
        self.assertEqual(self.installer(net).install("mgba_libretro.so"), FAILED)
        self.assertEqual(net.urls, [])

    def test_updater_off_or_flatpak_downloads_nothing(self):
        net = _Net(_manifest())
        self.assertEqual(self.installer(net, enabled=False).install("pokedaisy_gba_libretro.so"), UNAVAILABLE)
        with mock.patch("openemux.core.extra_cores.is_running_in_flatpak", return_value=True):
            self.assertEqual(self.installer(net).install("pokedaisy_gba_libretro.so"), UNAVAILABLE)
        self.assertEqual(net.urls, [])

    def test_the_real_opener_sends_a_user_agent(self):
        installer = ExtraCoreInstaller(_Config(), self.core_dir, record_file=self.record)
        with mock.patch("urllib.request.urlopen", return_value=_Response(b"{}")) as urlopen:
            installer._open("https://example.invalid/x")
        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_header("User-agent"), "OpenEmux")
        self.assertEqual(urlopen.call_args.kwargs["timeout"], 5)

    def test_a_bad_timeout_in_the_config_falls_back(self):
        class _Odd(_Config):
            def get_retroarch_updater_settings(self):
                return {"enabled": True, "request_timeout_sec": "30s"}

        installer = ExtraCoreInstaller(_Odd(), self.core_dir, record_file=self.record, opener=_Net(_manifest()))
        self.assertEqual(installer.timeout, 30)

    def test_two_installs_of_one_core_take_turns(self):
        first = self.installer(_Net(_manifest()))
        lock = extra_cores._INSTALL_LOCKS.setdefault("pokedaisy_gba_libretro", threading.Lock())
        results = []
        with lock:
            worker = threading.Thread(target=lambda: results.append(first.install("pokedaisy_gba_libretro.so")))
            worker.start()
            worker.join(0.2)
            self.assertTrue(worker.is_alive())
        worker.join(5)
        self.assertEqual(results, [READY])

    def test_default_record_file_is_the_store(self):
        installer = ExtraCoreInstaller(_Config(), self.core_dir)
        self.assertEqual(installer.record_file.name, "extra_cores.json")

    def test_a_record_that_cannot_be_written_still_installs(self):
        with mock.patch("openemux.core.extra_cores.atomic_write_text", side_effect=OSError("read-only")):
            state = self.installer(_Net(_manifest())).install("pokedaisy_gba_libretro.so")
        self.assertEqual(state, READY)


class RecordAndUpdateTests(InstallerTestBase):
    def _install(self, sha=None):
        core = self.core_dir / ("pokedaisy_gba_libretro" + CORE_SUFFIX)
        core.parent.mkdir(parents=True, exist_ok=True)
        core.write_bytes(b"old build")
        self.record.write_text(
            json.dumps({"version": 1, "cores": {"pokedaisy_gba_libretro": {"release": "old", "sha256": sha or _sha(b"old build")}}})
        )
        return core

    def test_record_survives_garbage(self):
        installer = self.installer(_Net(_manifest()))
        self.assertEqual(installer.load_record(), {})
        self.record.write_text("{nope")
        self.assertEqual(installer.load_record(), {})
        self.record.write_text(json.dumps({"cores": []}))
        self.assertEqual(installer.load_record(), {})
        self.record.write_text(json.dumps({"cores": {"a": {"sha256": "1"}, "b": "x"}}))
        self.assertEqual(installer.load_record(), {"a": {"sha256": "1"}})

    def test_outdated_lists_installed_cores_with_another_build(self):
        self._install()
        installer = self.installer(_Net(_manifest()))
        self.assertEqual(installer.outdated(_manifest()), ["pokedaisy_gba_libretro" + CORE_SUFFIX])
        self.assertEqual(installer.outdated(_manifest(core_sha=_sha(b"old build"))), [])
        self.assertEqual(installer.outdated(_manifest(arch="mips")), [])

    def test_outdated_skips_a_core_no_longer_on_disk(self):
        self._install().unlink()
        self.assertEqual(self.installer(_Net(_manifest())).outdated(_manifest()), [])

    def test_update_installed_replaces_the_old_build(self):
        core = self._install()
        net = _Net(_manifest())
        updated = self.installer(net).update_installed()
        self.assertEqual(updated, ["pokedaisy_gba_libretro" + CORE_SUFFIX])
        self.assertEqual(core.read_bytes(), CORE_BYTES)
        self.assertEqual(sum(url == MANIFEST_URL for url in net.urls), 1)

    def test_update_installed_keeps_a_build_that_fails_its_checksum(self):
        core = self._install()
        updated = self.installer(_Net(_manifest(), core=b"tampered")).update_installed()
        self.assertEqual(updated, [])
        self.assertEqual(core.read_bytes(), b"old build")

    def test_update_asks_nothing_when_none_is_installed_or_downloads_are_off(self):
        net = _Net(_manifest())
        self.assertEqual(self.installer(net).update_installed(), [])
        self._install()
        self.assertEqual(self.installer(net, enabled=False).update_installed(), [])
        self.assertEqual(net.urls, [])

    def test_update_offline_is_quiet(self):
        self._install()
        net = _Net(_manifest(), fail=["manifest.json"])
        self.assertEqual(self.installer(net).update_installed(), [])



class WeeklyUpdateCheck(InstallerTestBase):
    """At most once a week, and never while GitHub asked to wait (issue 1423)."""

    def setUp(self):
        super().setUp()
        from openemux.core.check_schedule import CheckSchedule

        self.schedule = CheckSchedule(self.root / "online_checks.json")
        core = self.core_dir / ("pokedaisy_gba_libretro" + CORE_SUFFIX)
        core.parent.mkdir(parents=True, exist_ok=True)
        core.write_bytes(CORE_BYTES)
        self.record.write_text(
            json.dumps({"version": 1, "cores": {"pokedaisy_gba_libretro": {"release": "r", "sha256": _sha(CORE_BYTES)}}})
        )

    def installer(self, net, enabled=True):
        return ExtraCoreInstaller(
            _Config(enabled), self.core_dir, record_file=self.record, opener=net, schedule=self.schedule
        )

    def test_a_second_start_within_the_week_asks_nothing(self):
        net = _Net(_manifest())
        self.assertEqual(self.installer(net).update_installed(), [])
        self.assertEqual(self.installer(net).update_installed(), [])
        self.assertEqual(net.urls, [MANIFEST_URL])

    def test_a_failed_check_also_waits_the_week(self):
        net = _Net(_manifest(), fail=["manifest.json"])
        with self.assertLogs("openemux.core.extra_cores", level="INFO"):
            self.installer(net).update_installed()
        self.installer(net).update_installed()
        self.assertEqual(net.urls, [MANIFEST_URL])

    def test_a_429_holds_even_a_download_the_player_asked_for(self):
        import email.message
        import urllib.error

        headers = email.message.Message()
        headers["Retry-After"] = "3600"

        def rate_limited(url, timeout=None):
            raise urllib.error.HTTPError(url, 429, "Too Many Requests", headers, io.BytesIO(b""))

        with self.assertLogs("openemux", level="INFO"):
            self.assertEqual(self.installer(rate_limited).update_installed(), [])
        self.assertIsNotNone(self.schedule.blocked_until("optional_cores"))
        net = _Net(_manifest())
        with self.assertRaises(ManifestError) as caught:
            self.installer(net).fetch_manifest()
        self.assertIn("retry after", str(caught.exception))
        self.assertEqual(net.urls, [])


if __name__ == "__main__":
    unittest.main()
