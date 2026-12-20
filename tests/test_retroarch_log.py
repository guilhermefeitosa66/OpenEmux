"""Reading a finished RetroArch log to say why a launch died (issues #226, #248)."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from openemux.core.retroarch_log import (
    ARCADE_MISMATCH,
    ARCADE_MISSING,
    ARCADE_NOT_WORKING,
    ARCADE_UNKNOWN,
    arcade_set_problem,
    clamp_volume_db,
    read_arcade_set_problem,
    failure_key,
    failure_reason,
    is_fuse_failure,
    last_volume_db,
    read_failure_key,
    read_failure_reason,
    read_is_fuse_failure,
    read_last_volume_db,
)

class FailureReasonTests(unittest.TestCase):
    """Why a launch died, out of the log it left behind (issue #226)."""

    def test_the_missing_libfuse_case_is_explained_in_words(self):
        # The raw dlopen line means nothing to a user; the sentence does.
        reason = failure_reason("dlopen(): error loading libfuse.so.2\n")
        self.assertIn("libfuse2", reason)
        self.assertNotIn("dlopen", reason)

    def test_the_appimage_runtimes_own_wording_is_recognised_too(self):
        reason = failure_reason("AppImages require FUSE to run.\n")
        self.assertIn("libfuse2", reason)

    def test_a_healthy_x11_run_has_no_reason_to_report(self):
        # The trap this module exists for: a good run logs a Wayland error on
        # its way to X11. That must never be reported as a failure.
        healthy = (
            '[ERROR] [Wayland]: Failed to connect to Wayland server.\n'
            '[INFO] [GL] Found GL context: "x".\n'
            "[INFO] [Video]: Started video\n"
        )
        self.assertIsNone(failure_reason(healthy))

    def test_a_real_error_line_is_reported_verbatim(self):
        reason = failure_reason("[INFO] fine\n[ERROR] Failed to open libretro core: /x/y.so\n")
        self.assertEqual(reason, "[ERROR] Failed to open libretro core: /x/y.so")

    def test_the_last_error_wins_over_an_earlier_one(self):
        reason = failure_reason("[ERROR] first thing\n[ERROR] the thing that killed it\n")
        self.assertEqual(reason, "[ERROR] the thing that killed it")

    def test_an_empty_log_says_nothing(self):
        self.assertIsNone(failure_reason(""))
        self.assertIsNone(failure_reason(None))

    def test_a_very_long_line_is_trimmed(self):
        reason = failure_reason("[ERROR] " + "x" * 500)
        self.assertLessEqual(len(reason), 200)


class FuseFailureTests(unittest.TestCase):
    """Which deaths are worth a second, unpacked attempt (issue #248)."""

    def test_the_loader_wording_counts(self):
        self.assertTrue(is_fuse_failure("dlopen(): error loading libfuse.so.2"))

    def test_the_runtimes_own_wording_counts(self):
        self.assertTrue(is_fuse_failure("AppImages require FUSE to run."))
        self.assertTrue(
            is_fuse_failure("Cannot mount AppImage, please check your FUSE setup.")
        )

    def test_a_kernel_without_dev_fuse_counts(self):
        # libfuse2 loads fine here -- the probe says yes and the mount still
        # fails, which is the whole reason the retry exists.
        self.assertTrue(is_fuse_failure("fuse: device not found, try 'modprobe fuse' first"))

    def test_a_missing_fusermount_counts(self):
        self.assertTrue(is_fuse_failure("fusermount3: not found"))

    def test_an_ordinary_failure_is_not_a_mount_failure(self):
        self.assertFalse(
            is_fuse_failure("[ERROR] Failed to open libretro core: no such file")
        )

    def test_a_healthy_log_is_not_a_mount_failure(self):
        self.assertFalse(is_fuse_failure('[INFO] [Video]: Found display server: "x11".'))

    def test_no_log_is_not_a_reason_to_retry(self):
        self.assertFalse(is_fuse_failure(""))
        self.assertFalse(is_fuse_failure(None))


class ReadIsFuseFailureTests(unittest.TestCase):
    def test_it_reads_the_tail_of_a_finished_log(self):
        with TemporaryDirectory() as tmp_dir:
            log_path = Path(tmp_dir) / "launch.log"
            log_path.write_text(
                "[INFO] noise\n" * 5000 + "AppImages require FUSE to run.\n",
                encoding="utf-8",
            )
            self.assertTrue(read_is_fuse_failure(log_path))

    def test_an_unreadable_log_is_not_a_reason_to_retry(self):
        with TemporaryDirectory() as tmp_dir:
            self.assertFalse(read_is_fuse_failure(Path(tmp_dir) / "gone.log"))
        self.assertFalse(read_is_fuse_failure(None))


class ReadFailureReasonTests(unittest.TestCase):
    def test_it_reads_the_tail_of_a_file(self):
        with TemporaryDirectory() as tmp_dir:
            log_path = Path(tmp_dir) / "launch.log"
            log_path.write_text(
                "[INFO] noise\n" * 5000 + "dlopen(): error loading libfuse.so.2\n",
                encoding="utf-8",
            )
            self.assertIn("libfuse2", read_failure_reason(log_path))

    def test_a_missing_log_is_not_an_error(self):
        with TemporaryDirectory() as tmp_dir:
            self.assertIsNone(read_failure_reason(Path(tmp_dir) / "nope.log"))
        self.assertIsNone(read_failure_reason(None))


_EXECSTACK_LINE = (
    "Error(s): /cores/melonds_libretro.so: cannot enable executable stack "
    "as shared object requires: Invalid argument\n"
)


class FailureKeyTests(unittest.TestCase):
    """A core the loader refuses, named in the user's words (issue 1304)."""

    def test_a_core_that_needs_an_executable_stack_cannot_run(self):
        self.assertEqual(failure_key(_EXECSTACK_LINE), "launch_failure.core_cannot_run")

    def test_the_loaders_line_is_still_the_reason_for_the_log(self):
        # The key replaces it on screen only; the log keeps what glibc said.
        self.assertIn("executable stack", failure_reason(_EXECSTACK_LINE))

    def test_another_library_refused_the_same_way_is_not_the_cores_fault(self):
        # Only the core's own line blames the core (review of issue 1304).
        self.assertIsNone(
            failure_key(
                "Error(s): /usr/lib/libsomeplugin.so: cannot enable executable stack "
                "as shared object requires: Invalid argument\n"
            )
        )

    def test_any_other_failure_has_no_key(self):
        self.assertIsNone(failure_key("dlopen(): error loading libfuse.so.2\n"))
        self.assertIsNone(failure_key("[ERROR] Failed to open libretro core: /x/y.so\n"))
        self.assertIsNone(failure_key(""))
        self.assertIsNone(failure_key(None))

    def test_it_reads_the_tail_of_a_file(self):
        with TemporaryDirectory() as tmp_dir:
            log_path = Path(tmp_dir) / "launch.log"
            log_path.write_text("[INFO] noise\n" * 5000 + _EXECSTACK_LINE, encoding="utf-8")
            self.assertEqual(read_failure_key(log_path), "launch_failure.core_cannot_run")

    def test_a_missing_log_has_no_key(self):
        with TemporaryDirectory() as tmp_dir:
            self.assertIsNone(read_failure_key(Path(tmp_dir) / "nope.log"))
        self.assertIsNone(read_failure_key(None))


class TheVolumeAGameEndedAtTests(unittest.TestCase):
    """The last volume change in a finished log is the next game's (issue 939)."""

    def test_a_game_that_never_touched_the_volume_has_none(self):
        self.assertIsNone(last_volume_db(["[INFO] [Audio] Started synchronous audio driver.\n"]))

    def test_another_line_that_mentions_db_is_not_a_volume(self):
        self.assertIsNone(last_volume_db(["[INFO] [Video] Gamma: 2.2 dB. (not audio)\n"]))

    def test_the_line_retroarch_writes_is_read(self):
        self.assertEqual(last_volume_db(["[INFO] [Audio] Audio volume: -3.0 dB.\n"]), -3.0)

    def test_the_last_change_wins(self):
        lines = [
            "[INFO] [Audio] Audio volume: -0.5 dB.\n",
            "[INFO] [Video] something else\n",
            "[INFO] [Audio] Audio volume: -1.0 dB.\n",
            "[INFO] [Audio] Audio volume: 1.5 dB.\n",
        ]
        self.assertEqual(last_volume_db(lines), 1.5)

    def test_a_translated_label_and_a_decimal_comma_are_read_too(self):
        # The label is RetroArch's MSG_AUDIO_VOLUME in the user's language.
        self.assertEqual(last_volume_db(["[INFO] [Audio] Volume do áudio: -2,5 dB.\n"]), -2.5)

    def test_a_value_outside_retroarchs_range_is_clamped(self):
        self.assertEqual(last_volume_db(["[INFO] [Audio] Audio volume: -99.0 dB.\n"]), -80.0)
        self.assertEqual(last_volume_db(["[INFO] [Audio] Audio volume: 20.0 dB.\n"]), 12.0)
        self.assertEqual(clamp_volume_db("3"), 3.0)

    def test_a_finished_log_is_read_from_disk(self):
        with TemporaryDirectory() as tmp_dir:
            log_path = Path(tmp_dir) / "launch.log"
            log_path.write_text(
                "[INFO] starting\n[INFO] [Audio] Audio volume: -4.5 dB.\n[INFO] quit\n",
                encoding="utf-8",
            )
            self.assertEqual(read_last_volume_db(log_path), -4.5)

    def test_no_log_or_an_unreadable_one_has_no_volume(self):
        self.assertIsNone(read_last_volume_db(None))
        with TemporaryDirectory() as tmp_dir:
            self.assertIsNone(read_last_volume_db(Path(tmp_dir) / "gone.log"))


if __name__ == "__main__":
    unittest.main()


#: What FinalBurn Neo logs while it loads a set (libretro FBNeo, libretro.cpp).
_RUNNING = "[libretro INFO] [FBNeo] Running v1.0.0.03 \n"
_NAMED = "[libretro INFO] [FBNeo] Romset name: mslug\n"


def _search(name, found):
    lines = f"[libretro INFO] [FBNeo] Searching all possible locations for romset {name}\n"
    where = f"/roms/ARCADE/{name}"
    if found:
        return lines + f"[libretro INFO] [FBNeo] Romset found at {where}\n"
    return lines + f"[libretro INFO] [FBNeo] No romset found at {where}\n"


_REQUIRED = "[libretro ERROR] [FBNeo] ROM at index 3 with name 201-v1.v1 and CRC 0x23d84a7a is required\n"


class ArcadeSetProblemTests(unittest.TestCase):
    """Issue 1142: FinalBurn Neo keeps running over a set it cannot run."""

    def test_a_set_that_runs_has_nothing_to_say(self):
        log = _RUNNING + _NAMED + _search("mslug", True) + _search("neogeo", True)
        self.assertIsNone(arcade_set_problem(log))

    def test_a_missing_parent_is_no_problem_when_every_rom_was_found(self):
        # A non-merged clone carries its parent's files itself.
        log = _RUNNING + _NAMED + _search("mslug", True) + _search("neogeo", False)
        self.assertIsNone(arcade_set_problem(log))

    def test_the_set_files_found_nowhere_are_named(self):
        log = _RUNNING + _NAMED + _search("mslug", True) + _search("neogeo", False) + _REQUIRED
        problem = arcade_set_problem(log)
        self.assertEqual(problem.kind, ARCADE_MISSING)
        self.assertEqual(problem.sets, ("neogeo.zip",))

    def test_no_archive_anywhere_names_them_all(self):
        log = (
            _RUNNING + _NAMED + _search("mslug", False) + _search("neogeo", False)
            + "[libretro ERROR] [FBNeo] None of those archives was found in your paths\n"
        )
        self.assertEqual(arcade_set_problem(log).sets, ("mslug.zip", "neogeo.zip"))

    def test_every_file_there_but_roms_that_differ_is_a_mismatch(self):
        log = _RUNNING + _NAMED + _search("mslug", True) + _REQUIRED
        self.assertEqual(arcade_set_problem(log).kind, ARCADE_MISMATCH)

    def test_a_set_the_core_never_names_is_unknown(self):
        self.assertEqual(arcade_set_problem(_RUNNING).kind, ARCADE_UNKNOWN)

    def test_a_set_marked_not_working_says_so(self):
        log = _RUNNING + _NAMED + "[libretro ERROR] [FBNeo] This romset is known but marked as not working\n"
        self.assertEqual(arcade_set_problem(log).kind, ARCADE_NOT_WORKING)

    def test_a_log_without_finalburn_neo_says_nothing(self):
        self.assertIsNone(arcade_set_problem(""))
        self.assertIsNone(arcade_set_problem("[INFO] another core\n"))

    def test_it_reads_the_start_of_a_finished_log(self):
        with TemporaryDirectory() as tmp_dir:
            log_path = Path(tmp_dir) / "launch.log"
            log_path.write_text(_RUNNING + "[INFO] noise\n" * 5000, encoding="utf-8")
            self.assertEqual(read_arcade_set_problem(log_path).kind, ARCADE_UNKNOWN)
            self.assertIsNone(read_arcade_set_problem(Path(tmp_dir) / "gone.log"))
        self.assertIsNone(read_arcade_set_problem(None))
