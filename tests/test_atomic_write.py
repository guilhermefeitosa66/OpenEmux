import io
import os
import stat
import sys
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import yaml

from openemux.core.atomic_write import (
    DEFAULT_FILE_MODE,
    _fsync_directory,
    atomic_write_lines,
    atomic_write_text,
    stage_stream,
)
from openemux.core.config import ConfigManager
from openemux.core.playlist_manager import PlaylistManager
from openemux.core.platform import IS_WINDOWS
from tests import fast_io
from tests.platform_marks import posix_only

# Durability is this module's subject: the real fsync, whatever the test run
# switched off for everybody else (tests/fast_io.py, issue 1094).
_durable = fast_io.durable()


def setUpModule():
    _durable.start()


def tearDownModule():
    _durable.stop()


def _mode_of(path):
    return stat.S_IMODE(os.stat(path).st_mode)


def _leftovers(directory):
    """Anything the helper created and did not clean up."""
    return sorted(p.name for p in Path(directory).iterdir() if p.name.endswith(".tmp"))


class AtomicWriteTextTests(unittest.TestCase):
    def test_writes_the_content(self):
        with TemporaryDirectory() as tmp_dir:
            target = Path(tmp_dir) / "state.yaml"
            atomic_write_text(target, "roms_path: /games\n")
            self.assertEqual(target.read_text(encoding="utf-8"), "roms_path: /games\n")

    def test_creates_the_parent_directory(self):
        with TemporaryDirectory() as tmp_dir:
            target = Path(tmp_dir) / "playlists" / "collections" / "rpg.list"
            atomic_write_text(target, "x\n")
            self.assertTrue(target.is_file())

    def test_leaves_no_temporary_file_behind(self):
        with TemporaryDirectory() as tmp_dir:
            atomic_write_text(Path(tmp_dir) / "state.yaml", "a: 1\n")
            self.assertEqual(_leftovers(tmp_dir), [])

    @posix_only("a file mode of 0o644; NTFS has no such bit")
    def test_a_new_file_is_readable_by_the_user_tooling(self):
        # mkstemp opens 0600; a config only root-and-owner can read would be a
        # regression against the plain open() this replaced.
        with TemporaryDirectory() as tmp_dir:
            target = Path(tmp_dir) / "config.yaml"
            atomic_write_text(target, "a: 1\n")
            self.assertEqual(_mode_of(target), DEFAULT_FILE_MODE)

    @posix_only("a file mode carried across a replace")
    def test_an_existing_file_keeps_its_permissions(self):
        with TemporaryDirectory() as tmp_dir:
            target = Path(tmp_dir) / "config.yaml"
            target.write_text("a: 1\n", encoding="utf-8")
            os.chmod(target, 0o600)
            atomic_write_text(target, "a: 2\n")
            self.assertEqual(_mode_of(target), 0o600)

    @posix_only("an explicit POSIX file mode")
    def test_an_explicit_mode_wins(self):
        with TemporaryDirectory() as tmp_dir:
            target = Path(tmp_dir) / "cheevos.config"
            atomic_write_text(target, "{}", mode=0o600)
            self.assertEqual(_mode_of(target), 0o600)

    def test_a_failed_write_leaves_the_previous_file_untouched(self):
        with TemporaryDirectory() as tmp_dir:
            target = Path(tmp_dir) / "config.yaml"
            target.write_text("roms_path: /games\n", encoding="utf-8")

            with patch("openemux.core.atomic_write.os.replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    atomic_write_text(target, "roms_path: /elsewhere\n")

            self.assertEqual(target.read_text(encoding="utf-8"), "roms_path: /games\n")
            self.assertEqual(_leftovers(tmp_dir), [])

    def test_a_crash_mid_write_never_exposes_a_partial_file(self):
        # The point of the whole helper: a reader that opens the target at the
        # worst possible moment sees the old content, not half the new one.
        with TemporaryDirectory() as tmp_dir:
            target = Path(tmp_dir) / "config.yaml"
            target.write_text("roms_path: /games\n", encoding="utf-8")
            seen = []

            real_replace = os.replace

            def _peek_then_replace(src, dst):
                seen.append(Path(dst).read_text(encoding="utf-8"))
                return real_replace(src, dst)

            with patch("openemux.core.atomic_write.os.replace", _peek_then_replace):
                atomic_write_text(target, "roms_path: /elsewhere\n")

            self.assertEqual(seen, ["roms_path: /games\n"])
            self.assertEqual(target.read_text(encoding="utf-8"), "roms_path: /elsewhere\n")


class AReplaceWindowsRefusesTests(unittest.TestCase):
    """Another handle on the target makes Windows deny the rename (issue 1092)."""

    def _denied(self, times):
        from openemux.core import atomic_write as module

        real_replace = os.replace
        calls = {"n": 0}

        def _replace(source, target):
            calls["n"] += 1
            if calls["n"] <= times:
                raise PermissionError(13, "Access is denied")
            return real_replace(source, target)

        return module, patch.object(module.os, "replace", _replace), calls

    def test_on_windows_a_brief_denial_is_waited_out(self):
        module, replace, calls = self._denied(2)
        with TemporaryDirectory() as tmp_dir:
            target = Path(tmp_dir) / "config.yaml"
            with replace, patch.object(module, "_RETRY_DENIED_REPLACE", True), patch.object(
                module.time, "sleep"
            ) as sleep:
                atomic_write_text(target, "roms_path: /games\n")
            self.assertEqual(target.read_text(encoding="utf-8"), "roms_path: /games\n")
            self.assertEqual(calls["n"], 3)
            self.assertEqual(sleep.call_count, 2)
            self.assertEqual(_leftovers(tmp_dir), [])

    def test_on_windows_a_denial_that_lasts_still_fails(self):
        attempts = 4
        module, replace, calls = self._denied(attempts)
        with TemporaryDirectory() as tmp_dir:
            target = Path(tmp_dir) / "config.yaml"
            with replace, patch.object(module, "_RETRY_DENIED_REPLACE", True), patch.object(
                module, "_REPLACE_ATTEMPTS", attempts
            ), patch.object(module.time, "sleep"):
                with self.assertRaises(PermissionError):
                    atomic_write_text(target, "x")
            self.assertEqual(calls["n"], attempts)
            self.assertEqual(_leftovers(tmp_dir), [])

    def test_elsewhere_a_denied_rename_fails_at_once(self):
        module, replace, calls = self._denied(1)
        with TemporaryDirectory() as tmp_dir:
            target = Path(tmp_dir) / "config.yaml"
            with replace, patch.object(module, "_RETRY_DENIED_REPLACE", False):
                with self.assertRaises(PermissionError):
                    atomic_write_text(target, "x")
            self.assertEqual(calls["n"], 1)


class AtomicWriteLinesTests(unittest.TestCase):
    def test_writes_one_newline_terminated_line_each(self):
        with TemporaryDirectory() as tmp_dir:
            target = Path(tmp_dir) / "FAVORITES.list"
            atomic_write_lines(target, ["/roms/a.sfc", "/roms/b.sfc"])
            self.assertEqual(
                target.read_text(encoding="utf-8"), "/roms/a.sfc\n/roms/b.sfc\n"
            )

    def test_an_empty_list_writes_an_empty_file(self):
        with TemporaryDirectory() as tmp_dir:
            target = Path(tmp_dir) / "FAVORITES.list"
            atomic_write_lines(target, [])
            self.assertEqual(target.read_text(encoding="utf-8"), "")


class ConfigAtomicSaveTests(unittest.TestCase):
    def test_a_failed_save_keeps_the_previous_config(self):
        with TemporaryDirectory() as tmp_dir:
            config_file = Path(tmp_dir) / "config.yaml"
            manager = ConfigManager(config_file=config_file)
            manager.set_roms_path("/games/roms")
            before = config_file.read_text(encoding="utf-8")

            with patch("openemux.core.atomic_write.os.replace", side_effect=OSError("disk full")):
                # save_config swallows write errors -- the app carries on with
                # the in-memory config -- but the file must not be damaged.
                manager.set_roms_path("/somewhere/else")

            self.assertEqual(config_file.read_text(encoding="utf-8"), before)
            self.assertEqual(_leftovers(tmp_dir), [])

    def test_concurrent_saves_never_expose_a_truncated_config(self):
        with TemporaryDirectory() as tmp_dir:
            config_file = Path(tmp_dir) / "config.yaml"
            manager = ConfigManager(config_file=config_file)
            stop = threading.Event()
            failures = []

            def _reader():
                while not stop.is_set():
                    try:
                        loaded = yaml.safe_load(config_file.read_text(encoding="utf-8"))
                    except PermissionError:
                        # Windows refuses to open a file while os.replace is
                        # swapping it: the config is never seen truncated,
                        # just not seen at that instant. A loaded runner
                        # (parallel shards) hits that window often.
                        if IS_WINDOWS:
                            continue
                        failures.append("PermissionError")  # pragma: no cover - the bug
                        return  # pragma: no cover - the bug
                    except Exception as exc:  # pragma: no cover - the bug
                        failures.append(repr(exc))
                        return
                    if not isinstance(loaded, dict) or "roms_path" not in loaded:
                        failures.append(f"partial config: {loaded!r}")
                        return

            def _writer(index):
                for step in range(10):
                    manager.set_roms_path(f"/games/{index}/{step}")

            reader = threading.Thread(target=_reader, daemon=True)
            reader.start()
            writers = [threading.Thread(target=_writer, args=(i,)) for i in range(3)]
            for writer in writers:
                writer.start()
            for writer in writers:
                writer.join()
            stop.set()
            reader.join(timeout=5)

            self.assertEqual(failures, [])
            self.assertEqual(_leftovers(tmp_dir), [])


class _StubScanner:
    def __init__(self, roms):
        self.roms = roms

    def scan_console(self, console):
        return self.roms

    def fingerprint(self, console):
        # The directory stamps a rebuild records (issue 901); none here.
        return {}


class _StubConfigManager:
    def __init__(self, playlists_dir):
        self._playlists_dir = Path(playlists_dir)

    def get_playlists_dir(self):
        return self._playlists_dir


class PlaylistAtomicWriteTests(unittest.TestCase):
    def _manager(self, tmp_dir, roms=()):
        return PlaylistManager(_StubConfigManager(tmp_dir), _StubScanner(list(roms)))

    def test_a_rebuild_never_exposes_a_half_written_playlist(self):
        with TemporaryDirectory() as tmp_dir:
            manager = self._manager(
                tmp_dir, [{"name": "A", "path": "/roms/a.sfc"}, {"name": "B", "path": "/roms/b.sfc"}]
            )
            manager.scan_and_rebuild_playlist("SFC")
            playlist = Path(tmp_dir) / "SFC.list"
            self.assertEqual(
                playlist.read_text(encoding="utf-8"), "/roms/a.sfc\n/roms/b.sfc\n"
            )

            manager.scanner.roms = [{"name": "C", "path": "/roms/c.sfc"}]
            seen = []
            real_replace = os.replace

            def _peek_then_replace(src, dst):
                seen.append(Path(dst).read_text(encoding="utf-8"))
                return real_replace(src, dst)

            with patch("openemux.core.atomic_write.os.replace", _peek_then_replace):
                manager.scan_and_rebuild_playlist("SFC")

            # Two files go through the swap: the list, then its index sidecar
            # (issue 901); each is complete before it replaces the old one.
            self.assertEqual(seen[0], "/roms/a.sfc\n/roms/b.sfc\n")
            self.assertEqual(len(seen), 2)
            self.assertIn('"/roms/a.sfc"', seen[1])
            self.assertEqual(playlist.read_text(encoding="utf-8"), "/roms/c.sfc\n")

    def test_a_failed_favorite_toggle_keeps_the_favorites_file(self):
        with TemporaryDirectory() as tmp_dir:
            manager = self._manager(tmp_dir)
            manager.toggle_favorite({"path": "/roms/a.sfc"})
            favorites = Path(tmp_dir) / "FAVORITES.list"
            before = favorites.read_text(encoding="utf-8")

            with patch("openemux.core.atomic_write.os.replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    manager.toggle_favorite({"path": "/roms/b.sfc"})

            self.assertEqual(favorites.read_text(encoding="utf-8"), before)
            self.assertEqual(_leftovers(tmp_dir), [])

    def test_concurrent_favorite_toggles_do_not_lose_edits(self):
        with TemporaryDirectory() as tmp_dir:
            manager = self._manager(tmp_dir)
            roms = [{"path": f"/roms/{index}.sfc"} for index in range(24)]
            threads = [
                threading.Thread(target=manager.toggle_favorite, args=(rom,))
                for rom in roms
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

            self.assertEqual(len(manager.list_favorite_paths()), len(roms))


class TheWriteReachesTheDiskTests(unittest.TestCase):
    """The fsync path runs here even in a run that skips it elsewhere (issue 1094)."""

    def test_a_durable_write_fsyncs_the_content(self):
        with TemporaryDirectory() as tmp_dir:
            with patch("openemux.core.atomic_write.os.fsync", wraps=os.fsync) as fsync:
                atomic_write_text(Path(tmp_dir) / "config.yaml", "a: 1\n")
            # The content, and the directory entry where a directory can be
            # opened for it (not on Windows).
            self.assertEqual(fsync.call_count, 1 if os.name == "nt" else 2)

    def test_a_write_that_need_not_last_skips_it(self):
        with TemporaryDirectory() as tmp_dir:
            with patch("openemux.core.atomic_write.os.fsync") as fsync:
                atomic_write_text(Path(tmp_dir) / "session.json", "{}", durable=False)
            fsync.assert_not_called()


@posix_only("it opens a directory for fsync")
class ADirectoryThatCannotBeSyncedTests(unittest.TestCase):
    def test_a_write_that_worked_is_not_failed_over_the_sync(self):
        # Some filesystems refuse to open a directory at all. The file is
        # already renamed into place by then; only the durability is lost.
        with TemporaryDirectory() as tmp_dir:
            with patch(
                "openemux.core.atomic_write.os.open", side_effect=OSError("no")
            ):
                self.assertIsNone(_fsync_directory(Path(tmp_dir)))



class StagedWriteTests(unittest.TestCase):
    """The two-phase write a Share nearby transfer commits at the end (issue #588)."""

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.target = self.dir / "sub" / "Game.sfc"

    def stage(self, data=b"rom bytes", **kwargs):
        return stage_stream(self.target, io.BytesIO(data), chunk_size=4, **kwargs)

    def test_nothing_appears_until_the_commit(self):
        chunks = []
        staged = self.stage(on_chunk=chunks.append)
        self.assertFalse(self.target.exists())
        self.assertEqual((staged.size, sum(chunks)), (9, 9))
        self.assertTrue(staged.tmp_path.name.startswith(".Game.sfc."))
        self.assertEqual(staged.commit(replace=False), self.target)
        self.assertEqual(self.target.read_bytes(), b"rom bytes")
        self.assertEqual(_leftovers(self.target.parent), [])

    def test_commit_with_replace_overwrites(self):
        self.target.parent.mkdir()
        self.target.write_bytes(b"old")
        self.stage().commit(replace=True)
        self.assertEqual(self.target.read_bytes(), b"rom bytes")

    def test_commit_without_replace_refuses_an_existing_target(self):
        staged = self.stage()
        self.target.write_bytes(b"arrived meanwhile")
        with self.assertRaises(FileExistsError):
            staged.commit(replace=False)
        self.assertEqual(self.target.read_bytes(), b"arrived meanwhile")
        self.assertEqual(_leftovers(self.target.parent), [])

    def test_discard_is_idempotent(self):
        staged = self.stage()
        staged.discard()
        staged.discard()
        self.assertEqual(_leftovers(self.target.parent), [])
        committed = self.stage()
        committed.commit()
        committed.discard()
        self.assertTrue(self.target.exists())

    def test_a_raising_callback_leaves_no_temp_file(self):
        def stop(_):
            raise RuntimeError("cancelled")

        with self.assertRaises(RuntimeError):
            self.stage(on_chunk=stop)
        self.assertEqual(_leftovers(self.target.parent), [])

    def test_link_fallback_without_hard_links(self):
        with patch("openemux.core.atomic_write.os.link", side_effect=PermissionError("no links")):
            self.stage().commit(replace=False)
            self.assertEqual(self.target.read_bytes(), b"rom bytes")
            staged = self.stage(b"other")
            with self.assertRaises(FileExistsError):
                staged.commit(replace=False)
        self.assertEqual(self.target.read_bytes(), b"rom bytes")
        self.assertEqual(_leftovers(self.target.parent), [])


if __name__ == "__main__":
    unittest.main()
