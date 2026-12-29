import logging
from dataclasses import dataclass

from openemux import __version__
from openemux.core.cores import core_search_dirs, pickable_core_filenames
from openemux.core import flatpak_migration
from openemux.core.paths import (
    flatpak_retroarch_dir,
    get_project_root,
    get_real_home,
    is_running_in_flatpak,
)
from openemux.core.platform import CORE_SUFFIX, IS_WINDOWS, VENDORED_RETROARCH
from openemux.core.playlist_manager import PlaylistManager
from openemux.core.retroarch_buildbot_updater import (
    SHADER_PACKS,
    RetroArchBuildbotUpdater,
    has_menu_assets,
    menu_assets_dir,
    shader_pack_for,
)
from openemux.core.scanner import RomScanner
from openemux.core import system_packs
from openemux.core.systems import (
    SYSTEM_IDS,
    curated_core_filenames,
    get_downloadable_core_candidates,
    opt_in_core_filenames,
)

logger = logging.getLogger(__name__)


def vendored_retroarch_present():
    """Whether this install carries the RetroArch OpenEmux vendors."""
    return (get_project_root() / VENDORED_RETROARCH).exists()


def menu_assets_apply():
    """Whether this install is one that needs RetroArch's assets fetched.

    Only where the game runs in the vendored Linux RetroArch, which has no
    ``assets/`` (issue 1108). Not on Windows, whose portable tree carries its
    own beside ``retroarch.exe``; not where no RetroArch is vendored (the ARM
    packages), since the distribution's RetroArch has its own and the
    launcher would not point it at ours. The Flatpak is a vendored install
    here: it bundles RetroArch at the vendored path (issue 1558).
    """
    return not IS_WINDOWS and vendored_retroarch_present()


def menu_assets_owed(config_manager):
    """Whether RetroArch's fonts and icons are still to be fetched (issue 1108).

    True on an install whose first boot predates them, too: the deferred
    sweep may be long done, and this is what brings them down at the next
    start without a reinstall. Never with the updater turned off. Cheap
    enough for the main loop: three ``stat`` calls.
    """
    if not menu_assets_apply():
        return False
    if not config_manager.get_retroarch_updater_settings().get("enabled", True):
        return False
    return not has_menu_assets(menu_assets_dir(config_manager.get_runtime_dir()))


#: The id of the Flatpak's one-time copy from Flathub's RetroArch (issue 1558).
FLATPAK_MIGRATION_STEP = "flatpak_retroarch_migration"


def flatpak_migration_owed(config_manager):
    """Whether the Flatpak still has to copy the Flathub RetroArch's files.

    Only inside the Flatpak, and until a run of the step ended in a final
    status: a full disk or a write error leaves it owed for the next start,
    up to ``flatpak_migration.MAX_ATTEMPTS`` runs in all.
    """
    if not is_running_in_flatpak():
        return False
    stored = config_manager.get_flatpak_migration()
    if stored is None:
        return True
    return stored.get("status") not in flatpak_migration.FINAL_STATUSES and not flatpak_migration.gave_up(stored)


@dataclass
class BootstrapStep:
    step_id: str
    label_key: str
    handler: callable


def _first_failure_reason(*summaries):
    """The first real reason out of the download summaries, for the message.

    "Something failed" is not an error a user can act on; "URLError: Network
    is unreachable" is (issue #211).
    """
    for summary in summaries:
        for failure in summary.get("failures") or []:
            artifact = failure.get("artifact") or "?"
            error = failure.get("error") or "unknown error"
            return f"{artifact}: {error}"
    return "no details reported"


class FirstBootBootstrapper:
    def __init__(self, config_manager):
        self.config_manager = config_manager
        self.scanner = RomScanner(self.config_manager.get_roms_path())
        self.playlist_manager = PlaylistManager(self.config_manager, self.scanner)
        self.updater = RetroArchBuildbotUpdater(self.config_manager)

    def needs_bootstrap(self):
        # An existing Flatpak install's first start after issue 1558 opens the
        # first-boot window once more, for the copy alone.
        return self.config_manager.bootstrap_needs_run() or flatpak_migration_owed(self.config_manager)

    def run(self, on_event=None):
        steps = [
            BootstrapStep("openemux_config_files", "bootstrap.step.config", self._step_config_files),
            BootstrapStep("openemux_directories", "bootstrap.step.directories", self._step_directories),
            BootstrapStep("input_profiles_seed", "bootstrap.step.input_profiles", self._step_input_profiles),
            BootstrapStep("playlists_seed", "bootstrap.step.playlists", self._step_playlists),
            BootstrapStep("retroarch_environment", "bootstrap.step.retroarch_env", self._step_retroarch_env),
        ]
        if is_running_in_flatpak():
            steps.append(
                BootstrapStep(FLATPAK_MIGRATION_STEP, "bootstrap.step.flatpak_migration", self._step_flatpak_migration)
            )
        steps += [
            # The id predates issue #442 and no longer means "all": it is kept
            # because it is persisted in every config's completed_steps.
            BootstrapStep("retroarch_download_all_cores", "bootstrap.step.retroarch_cores", self._step_retroarch_cores),
        ]
        total_steps = len(steps)
        state = self.config_manager.get_bootstrap_state()
        completed_steps = set(state.get("completed_steps", []))
        if flatpak_migration_owed(self.config_manager):
            # A run cut short by a full disk is listed as done: it is not.
            completed_steps.discard(FLATPAK_MIGRATION_STEP)

        self.config_manager.start_bootstrap_run()
        if on_event:
            on_event({"type": "bootstrap_started", "total_steps": total_steps})

        for index, step in enumerate(steps, start=1):
            if step.step_id in completed_steps:
                if on_event:
                    on_event(
                        {
                            "type": "step_skipped",
                            "step_id": step.step_id,
                            "label_key": step.label_key,
                            "index": index,
                            "total_steps": total_steps,
                        }
                    )
                continue

            if on_event:
                on_event(
                    {
                        "type": "step_started",
                        "step_id": step.step_id,
                        "label_key": step.label_key,
                        "index": index,
                        "total_steps": total_steps,
                    }
                )
            try:
                detail = step.handler(on_event=on_event)
                self.config_manager.mark_bootstrap_step_completed(step.step_id)
                if on_event:
                    on_event(
                        {
                            "type": "step_completed",
                            "step_id": step.step_id,
                            "label_key": step.label_key,
                            "index": index,
                            "total_steps": total_steps,
                            "detail": detail,
                        }
                    )
            except Exception as exc:
                self.config_manager.finish_bootstrap_failure(step.step_id, str(exc))
                logger.exception("first boot step failed: step=%s", step.step_id)
                if on_event:
                    on_event(
                        {
                            "type": "bootstrap_failed",
                            "step_id": step.step_id,
                            "label_key": step.label_key,
                            "error": str(exc),
                            "index": index,
                            "total_steps": total_steps,
                        }
                    )
                return {
                    "success": False,
                    "failed_step": step.step_id,
                    "error": str(exc),
                }

        self.config_manager.finish_bootstrap_success()
        if on_event:
            on_event({"type": "bootstrap_completed", "total_steps": total_steps})
        return {"success": True}

    def _step_config_files(self, on_event=None):
        # Persist merged defaults, including setup metadata.
        self.config_manager.save_config()
        config_path = getattr(self.config_manager, "config_file", None)
        return {"config": str(config_path) if config_path else "managed"}

    def _step_directories(self, on_event=None):
        self.config_manager.ensure_rom_directories()
        return {"roms_path": str(self.config_manager.get_roms_path())}

    def _step_input_profiles(self, on_event=None):
        self.config_manager.ensure_input_profiles()
        return {"total_consoles": len(SYSTEM_IDS)}

    def _step_playlists(self, on_event=None):
        created = 0
        for index, console in enumerate(SYSTEM_IDS, start=1):
            if on_event:
                on_event(
                    {
                        "type": "step_progress",
                        "step_id": "playlists_seed",
                        "current": index,
                        "total": len(SYSTEM_IDS),
                        "message": console,
                    }
                )
            if self.playlist_manager.ensure_playlist(console):
                created += 1
        return {"created": created, "total_consoles": len(SYSTEM_IDS)}

    def _step_retroarch_env(self, on_event=None):
        return self.updater.ensure_environment()

    def _step_flatpak_migration(self, on_event=None):
        """Copy the Flathub RetroArch's files into the bundled one's (issue 1558).

        Copies, never moves (``flatpak_migration``). The first run also turns
        the core updater on: the Flatpak used to write it off, with no control
        anywhere to change that, so the value was a default and nobody's
        choice. An install whose first boot is long done has its cores owed
        again, and they come down under the window's banner.
        """
        previous = self.config_manager.get_flatpak_migration()
        first = previous is None
        result = flatpak_migration.migrate(
            flatpak_migration.legacy_dir(get_real_home()), flatpak_retroarch_dir()
        )
        attempts = 1 if first else int(previous.get("attempts") or 1) + 1
        self.config_manager.set_flatpak_migration({**result.to_state(), "attempts": attempts})
        if first:
            self.config_manager.enable_retroarch_updater()
            self.updater.settings = self.config_manager.get_retroarch_updater_settings()
            self.config_manager.mark_deferred_assets_pending()
        return result.to_state()

    def _step_retroarch_cores(self, on_event=None):
        """Owe every download to the background; the window opens at once.

        This step used to hold the first-boot window on the curated cores,
        the core info and a shader pack (issue #442: still 35 requests and
        minutes on a slow line), and raised when offline with nothing local,
        so the app would not open at all without a connection. Now nothing
        is fetched here (issue 909): the whole set is recorded as owed and
        ``download_deferred_assets`` brings it down under the window's banner,
        playable set first; a game whose core has not arrived yet fetches it
        on launch. Offline, the debt simply stays owed for the next start.
        """
        if self.updater.settings.get("enabled", True):
            self.config_manager.mark_deferred_assets_pending()
        return {"deferred": True, "cores": {}, "shaders": {}, "warning": None}

    def _primary_shader_pack(self):
        return shader_pack_for(self.config_manager.get_retroarch_video_driver())

    def _core_info_dirs(self):
        """Where the ``.info`` files may be: the updater's core dir first."""
        dirs = [self.updater.core_dir]
        dirs.extend(core_search_dirs(get_project_root()))
        return dirs

    def download_deferred_assets(self, on_progress=None, cancel_event=None):
        """Fetch everything the first boot owes, the playable set first.

        Run from a background thread once the main window is up (issue 909):
        the curated cores, the core info and the shader pack the video driver
        reads come first, since they are what makes every console playable;
        the other cores a picker lists and the other pack follow. The debt is
        cleared only by a sweep that finished clean; a failure or a
        cancellation leaves it owed, and the next launch tries again. Never
        raises, for the same reason ``download_all`` does not.
        """
        primary_pack = self._primary_shader_pack()
        curated = curated_core_filenames()
        playable_summary = self.updater.download_all(
            on_progress=on_progress, only=curated, cancel_event=cancel_event
        )
        cancelled = bool(cancel_event is not None and cancel_event.is_set())
        if not cancelled:
            info_summary = self.updater.install_core_info(on_progress=on_progress)
            if info_summary.get("failed"):
                # Not counted as a failure: without the .info files the
                # pickers name cores after their filenames, as they always did.
                logger.warning(
                    "continuing without core info: %s", _first_failure_reason(info_summary)
                )
        if self.updater.settings.get("download_all_cores"):
            wanted = None
        else:
            # Only what some picker would list: the cores whose .info names
            # a supported system, from the info files just installed. The
            # ~200 others are an opt-in (issue 908).
            wanted = [
                name
                for name in pickable_core_filenames(self._core_info_dirs())
                if name not in set(curated)
            ]
        if cancelled:
            cores_summary = {"total": 0, "downloaded": 0, "failed": 0, "failures": [], "cancelled": 0}
        else:
            cores_summary = self.updater.download_all(
                on_progress=on_progress,
                only=wanted,
                # The opt-in cores stay out even with "download every core"
                # on: they come only from "Cores per Console" (issue 1142).
                skip=curated + opt_in_core_filenames(),
                cancel_event=cancel_event,
            )
        cancelled = cancelled or bool(cancel_event is not None and cancel_event.is_set())
        if cancelled:
            shaders_summary = {"total": 0, "downloaded": 0, "failed": 0, "failures": []}
        else:
            # The pack the driver reads first, then the other one.
            packs = ([primary_pack] if primary_pack else []) + [
                pack for pack in SHADER_PACKS.values() if pack != primary_pack
            ]
            shaders_summary = self.updater.download_shader_packs_if_missing(
                on_progress=on_progress, packs=packs
            )
        if cancelled or not menu_assets_apply():
            assets_summary = {"total": 0, "downloaded": 0, "failed": 0, "failures": []}
        else:
            # RetroArch's fonts and icons, without which its notifications
            # and menu draw a bitmap font (issue 1108).
            assets_summary = self.updater.download_menu_assets_if_missing(
                on_progress=on_progress, cancel_event=cancel_event
            )
        cancelled = cancelled or bool(assets_summary.get("cancelled"))
        if cancelled:
            packs_summary = {"total": 0, "downloaded": 0, "failed": 0, "failures": []}
        else:
            # The system files a core reads beside it: PPSSPP's (issue 1359).
            packs_summary = self.updater.download_system_packs_if_missing(
                on_progress=on_progress, cancel_event=cancel_event
            )
        failed = (
            int(playable_summary.get("failed", 0))
            + int(cores_summary.get("failed", 0))
            + int(shaders_summary.get("failed", 0))
            + int(assets_summary.get("failed", 0))
            + int(packs_summary.get("failed", 0))
        )
        cancelled = (
            cancelled
            or bool(cores_summary.get("cancelled"))
            or bool(playable_summary.get("cancelled"))
            or bool(packs_summary.get("cancelled"))
        )
        if not failed and not cancelled:
            self.config_manager.mark_deferred_assets_done()
        else:
            logger.warning(
                "deferred asset download left owed: failed=%d cancelled=%s first=%s",
                failed,
                cancelled,
                _first_failure_reason(
                    playable_summary, cores_summary, shaders_summary, assets_summary, packs_summary
                ),
            )
        return {
            "playable": playable_summary,
            "cores": cores_summary,
            "shaders": shaders_summary,
            "assets": assets_summary,
            "packs": packs_summary,
            "failed": failed,
            "cancelled": cancelled,
        }

    def download_menu_assets(self, on_progress=None, cancel_event=None):
        """Fetch only what a sweep already done still owes.

        RetroArch's fonts and icons (issue 1108) and the system files a core
        reads (issue 1359), each only where it applies. Shaped like
        ``download_deferred_assets``'s summary, so the window's done handler
        reads either one.
        """
        empty = {"total": 0, "downloaded": 0, "failed": 0, "failures": []}
        assets_summary = empty
        if menu_assets_apply():
            assets_summary = self.updater.download_menu_assets_if_missing(
                on_progress=on_progress, cancel_event=cancel_event
            )
        packs_summary = empty
        cancelled = bool(assets_summary.get("cancelled"))
        if not cancelled:
            packs_summary = self.updater.download_system_packs_if_missing(
                on_progress=on_progress, cancel_event=cancel_event
            )
        return {
            "assets_only": True,
            "assets": assets_summary,
            "packs": packs_summary,
            "failed": int(assets_summary.get("failed", 0)) + int(packs_summary.get("failed", 0)),
            "cancelled": cancelled or bool(packs_summary.get("cancelled")),
        }

    def download_system_pack(self, console, core_filename, on_progress=None, cancel_event=None):
        """Fetch the system files ``core_filename`` reads, for a launch (issue 1359).

        ``"ready"`` when there is nothing to fetch (no pack for this console
        and core, the pack already here, the updater off, a
        launch's try that failed minutes ago) or it just came down,
        ``"cancelled"`` when the event was set, ``"failed"`` otherwise: the
        launch goes on either way, without them. One try, no retries: the
        game is waiting.
        """
        pack = system_packs.pack_for(console, core_filename)
        if pack is None or pack not in system_packs.owed_packs(self.config_manager):
            return "ready"
        if not system_packs.launch_fetch_due(pack):
            logger.info("launch: %s system files failed recently, not tried again yet", pack.name)
            return "ready"
        summary = self.updater.download_system_packs_if_missing(
            on_progress=on_progress, cancel_event=cancel_event, packs=[pack], quick=True
        )
        if summary.get("cancelled") or (cancel_event is not None and cancel_event.is_set()):
            return "cancelled"
        failed = bool(summary.get("failed"))
        system_packs.note_launch_fetch(pack, failed)
        return "failed" if failed else "ready"

    def download_console_core(self, console, on_progress=None, cancel_event=None):
        """Fetch the cores ``console`` names, for a launch that found none (issue 909).

        ``"ready"`` when one came down, ``"cancelled"`` when the event was
        set, ``"failed"`` otherwise; ``"ready"`` at once with the updater
        off, where the launcher is the one to say what is missing.
        """
        if not self.updater.settings.get("enabled", True):
            return "ready"
        candidates = get_downloadable_core_candidates(console)
        if not candidates:
            # Only an opt-in core runs it (issue 1142): the user fetches that
            # one on purpose, so there is nothing to download here.
            return "failed"
        summary = self.updater.download_all(
            on_progress=on_progress,
            only=candidates,
            cancel_event=cancel_event,
        )
        if cancel_event is not None and cancel_event.is_set():
            return "cancelled"
        return "ready" if int(summary.get("downloaded", 0)) > 0 else "failed"

    def download_cores(self, filenames, on_progress=None, cancel_event=None):
        """Fetch ``filenames``, the cores a library offer lists (issue 1394).

        The cores of a console with games and none, or of every such console.
        Shaped like :meth:`repair_missing_cores`' summary, so the window says
        the outcome the same way; the ``.info`` files come along when anything
        came down, so the pickers name the new cores. Never raises.
        """
        summary = {
            "wanted": list(filenames or []),
            "downloaded": 0,
            "failed": 0,
            "failures": [],
            "cancelled": False,
            "disabled": False,
            "unlisted": [],
        }
        if not self.updater.settings.get("enabled", True):
            summary["disabled"] = True
            return summary
        if not summary["wanted"]:
            return summary
        try:
            result = self.updater.download_all(
                on_progress=on_progress, only=summary["wanted"], cancel_event=cancel_event
            )
            summary["downloaded"] = int(result.get("downloaded", 0))
            summary["failed"] = int(result.get("failed", 0))
            summary["failures"] = list(result.get("failures") or [])
            # Not built for this machine: remembered, as the repair does, so
            # no offer lists it again in this version; not a failure.
            unlisted = list(result.get("unlisted") or [])
            summary["unlisted"] = unlisted
            if unlisted:
                stored = self.config_manager.get_unavailable_cores()
                known = set(stored["names"]) if stored["version"] == __version__ else set()
                self.config_manager.set_unavailable_cores(__version__, known | set(unlisted))
            summary["cancelled"] = bool(
                result.get("cancelled") or (cancel_event is not None and cancel_event.is_set())
            )
            if summary["downloaded"]:
                self.updater.install_core_info()
        except Exception as exc:
            logger.exception("core download crashed")
            summary["failed"] = max(1, summary["failed"])
            summary["failures"] = [{"artifact": "cores", "error": str(exc)}]
        logger.info(
            "offered cores download finished: wanted=%d downloaded=%d failed=%d cancelled=%s",
            len(summary["wanted"]),
            summary["downloaded"],
            summary["failed"],
            summary["cancelled"],
        )
        return summary

    def download_opt_in_core(self, filename, on_progress=None, cancel_event=None):
        """Fetch one opt-in core the user chose in "Cores per Console" (issue 1142).

        The only way such a core comes down (``systems.OPT_IN_CORES``).
        ``"ready"`` once it is on disk, ``"cancelled"`` or ``"failed"``
        otherwise, and ``"unavailable"`` with the updater off, where OpenEmux
        downloads no core at all.
        """
        if not self.updater.settings.get("enabled", True):
            return "unavailable"
        summary = self.updater.download_all(
            on_progress=on_progress, only=[filename], cancel_event=cancel_event
        )
        if cancel_event is not None and cancel_event.is_set():
            return "cancelled"
        if int(summary.get("downloaded", 0)) > 0:
            # The picker names it from its .info, which the sweep may not
            # have brought down yet.
            self.updater.install_core_info()
            return "ready"
        return "failed"

    def missing_curated_cores(self, ignore_unavailable=True):
        """The cores some console names that no searched directory holds.

        A completed first boot is not proof the cores are still there: the
        Windows zip keeps them inside the app folder, so replacing that folder
        with a new release drops every one while the config still says the
        step is done (issue #512). Looked up through the same directories the
        launcher resolves Automatic through, so a core it could run -- bundled,
        from the distribution or from the user's own RetroArch -- is never
        missing. ``ignore_unavailable`` leaves out the names this version
        already learned the buildbot does not build for this machine.
        """
        dirs = core_search_dirs(get_project_root())
        missing = [
            name
            for name in curated_core_filenames()
            if not any((directory / name).exists() for directory in dirs)
        ]
        if ignore_unavailable:
            stored = self.config_manager.get_unavailable_cores()
            if stored["version"] == __version__:
                unavailable = set(stored["names"])
                missing = [name for name in missing if name not in unavailable]
        return missing

    def repair_missing_cores(self, on_progress=None, cancel_event=None, manual=False, on_missing=None):
        """Download the curated cores that went missing, and nothing else.

        The bootstrap stays completed and no setting is touched. When the
        download folder came back with no core at all, the rest are owed again
        so the deferred sweep refetches them. ``manual`` re-checks the names
        remembered as unavailable. ``on_missing`` is told the missing names
        before any download starts, so a caller can show progress only when
        there is something to fetch. Never raises.
        """
        summary = {
            "missing": [],
            "downloaded": 0,
            "failed": 0,
            "failures": [],
            "cancelled": False,
            "disabled": False,
            "unlisted": [],
        }
        try:
            missing = self.missing_curated_cores(ignore_unavailable=not manual)
            summary["missing"] = missing
            if not missing:
                return summary
            if not self.updater.settings.get("enabled", True):
                summary["disabled"] = True
                return summary
            if on_missing:
                on_missing(missing)
            core_dir = self.updater.core_dir
            had_cores = core_dir.is_dir() and any(core_dir.glob("*_libretro" + CORE_SUFFIX))
            cores_summary = self.updater.download_all(
                on_progress=on_progress, only=missing, cancel_event=cancel_event
            )
            summary["downloaded"] = int(cores_summary.get("downloaded", 0))
            summary["failed"] = int(cores_summary.get("failed", 0))
            summary["failures"] = list(cores_summary.get("failures") or [])
            summary["cancelled"] = bool(
                cores_summary.get("cancelled")
                or (cancel_event is not None and cancel_event.is_set())
            )
            summary["unlisted"] = list(cores_summary.get("unlisted") or [])
            if summary["downloaded"]:
                # The .info files lived in the same folder that was wiped.
                self.updater.install_core_info()
            if not summary["failed"]:
                # Only a listing that answered says what is not built here.
                # The start-up check never asked about the names it already
                # knew, so it keeps them; the manual check asked about all.
                unavailable = set(summary["unlisted"])
                stored = self.config_manager.get_unavailable_cores()
                if not manual and stored["version"] == __version__:
                    unavailable.update(stored["names"])
                self.config_manager.set_unavailable_cores(__version__, unavailable)
            if not had_cores:
                self.config_manager.mark_deferred_assets_pending()
        except Exception as exc:
            logger.exception("core repair crashed")
            summary["failed"] = max(1, summary["failed"])
            summary["failures"] = [{"artifact": "repair", "error": str(exc)}]
        logger.info(
            "core repair finished: missing=%d downloaded=%d failed=%d cancelled=%s",
            len(summary["missing"]),
            summary["downloaded"],
            summary["failed"],
            summary["cancelled"],
        )
        return summary
