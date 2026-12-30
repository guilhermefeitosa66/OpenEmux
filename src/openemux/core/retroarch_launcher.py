import ctypes
import os
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
import logging

from openemux.core import bezels, cheats, core_options, gc_ipl, hw_driver, overlay_bar, retroachievements, retroarch_build
from openemux.core import port_remap, retroarch_user_layer, rom_patches, save_states, system_packs, wii_controllers
from openemux.core.appimage_env import host_env
from openemux.core.arcade import is_arcade
from openemux.core.audio_driver import resolve_audio_driver
from openemux.core.bios_catalog import core_reads_bios_folder
from openemux.core.bios_manager import find_missing_required_for_core, get_console_bios_dir
from openemux.core.cores import CoreCatalog, core_search_dirs
from openemux.core.disc_header import read_wii_game_id
from openemux.core import input_baseline, input_tuning
from openemux.core.input_actions import (
    conflicting_stock_hotkeys,
    to_retroarch_overrides,
    with_dpad_as_analog,
)
from openemux.core.input_profiles import (
    EXTRA_PORT_DEVICE_IDS,
    PLAYER1_DEVICE_IDS,
    controller_type_core,
    device_type_for,
    normalize_analog_dpad_mode,
    normalize_controller_type,
    normalize_turbo_settings,
    player_for_device,
)
from openemux.core.paths import PATH_ERRORS
from openemux.core.platform import (
    IS_MACOS,
    IS_WINDOWS,
    MACHINE,
    MACOS_RETROARCH_SUPPORT,
    VENDORED_RETROARCH,
    cfg_path,
    installed_retroarch_apps,
    popen_kwargs,
)
from openemux.core.retroarch_buildbot_updater import has_menu_assets, menu_assets_dir
from openemux.core.retroarch_command import uses_stdin_channel
from openemux.core.shaders import ShaderCatalog, normalize_shader_id
from openemux.core.systems import (
    SYSTEM_IDS,
    get_runtime_core_candidates,
    get_supported_extensions,
    resolve_system_id,
)
from openemux.core.video_driver import (
    AUTO as VIDEO_DRIVER_AUTO,
    effective_video_driver,
    preset_backends,
    resolve_video_driver,
)

logger = logging.getLogger(__name__)


#: The AppImage runtime's own "do not mount me" switch.
APPIMAGE_EXTRACT_AND_RUN = "--appimage-extract-and-run"


def is_appimage(binary_path):
    """Is this path a (type-2) AppImage rather than a plain binary?"""
    return str(binary_path).lower().endswith(".appimage")


def appimage_flags(binary_path, libfuse_available=None, force=False):
    """The flags an AppImage needs to run on *this* host, if any.

    OpenEmux no longer ships one -- the vendored RetroArch is a plain binary in
    a portable tree since issue #328 -- but ``runtime.retroarch.binary`` may
    still name an AppImage the user downloaded themselves, and that is the case
    every line below exists for.

    ``--appimage-extract-and-run`` unpacks the image to a temp dir instead of
    mounting it, which is slower but needs no FUSE at all. Only used when
    ``libfuse.so.2`` is genuinely missing: on a host that has it, mounting is
    both faster and what the AppImage is built to do (issue #226).

    ``force`` is the retry after a launch that died mounting anyway. The
    ``libfuse.so.2`` probe answers "can this library be loaded", which is not
    the same question as "can this host mount a FUSE filesystem": a machine
    with the library but no ``/dev/fuse``, no ``fusermount``, or a
    ``fusermount`` that is not setuid passes the probe and still fails at the
    mount. That failure is only visible after the fact, in the launch log,
    so the retry is the only thing that can act on it (issue #248).
    """
    if not is_appimage(binary_path):
        return []
    if force:
        logger.info(
            "retrying the AppImage with --appimage-extract-and-run after a FUSE failure"
        )
        return [APPIMAGE_EXTRACT_AND_RUN]
    if libfuse_available is None:
        libfuse_available = RetroArchLauncher.libfuse2_available()
    if libfuse_available:
        return []
    logger.info(
        "libfuse.so.2 is missing; running the AppImage with --appimage-extract-and-run"
    )
    return [APPIMAGE_EXTRACT_AND_RUN]


# A RetroArch installed as a Flatpak keeps its cores here; still worth searching.
RETROARCH_FLATPAK_ID = "org.libretro.RetroArch"

DEFAULT_CORE_CANDIDATES = {system_id: get_runtime_core_candidates(system_id) for system_id in SYSTEM_IDS}

# Runtime OSD policy:
# - Hide startup/runtime noise (content/core/autoconfig/override/remap/etc).
# - Keep only save/load state and fast-forward notifications enabled.
DEFAULT_NOTIFICATION_OVERRIDES = {
    "menu_show_load_content_animation": '"false"',
    "notification_show_autoconfig": '"false"',
    "notification_show_autoconfig_fails": '"false"',
    "notification_show_remap_load": '"false"',
    "notification_show_cheats_applied": '"false"',
    "notification_show_patch_applied": '"false"',
    "notification_show_config_override_load": '"false"',
    "notification_show_set_initial_disk": '"false"',
    "notification_show_disk_control": '"false"',
    "notification_show_refresh_rate": '"false"',
    "notification_show_netplay_extra": '"false"',
    "notification_show_when_menu_is_alive": '"false"',
    "notification_show_save_state": '"true"',
    "notification_show_fast_forward": '"true"',
}

#: Consoles whose save states are too large, or whose cores too heavy, for
#: rewind to stay smooth: RetroArch snapshots the whole state every frame to
#: rewind, which on these costs frames and memory. Rewind is left as the
#: user's retroarch.cfg has it there (off unless they turned it on). Flycast
#: (DC) cannot rewind at all, so turning it on there would only cost memory.
REWIND_HEAVY_SYSTEMS = frozenset({"N64", "PS", "PS2", "SATURN", "DC", "GC", "WII", "PSP", "NDS", "N3DS"})


def x11_display_available(env=None):
    """Is there an X display RetroArch can be put on (XWayland included)?

    Wherever there is, RetroArch runs as an X client (issue #469): that is
    what the in-game bar was validated on -- the X input driver delivers its
    clicks -- and the only place OpenEmux can retitle its window
    (``window_title``). Without one (a Wayland session with no XWayland)
    RetroArch is left to pick its own backend.
    """
    # macOS: a DISPLAY there means XQuartz, and RetroArch.app is a Cocoa app
    # that never draws on it.
    if IS_WINDOWS or IS_MACOS:
        return False
    return bool(((env if env is not None else os.environ).get("DISPLAY") or "").strip())


#: A Wayland socket name nothing listens on: what RetroArch is told to connect
#: to so that it cannot (see ``x11_only_env``).
NO_WAYLAND_DISPLAY = "openemux-no-wayland"


def x11_only_env(env):
    """A copy of ``env`` in which no Wayland connection can succeed.

    ``WAYLAND_DISPLAY`` is pointed at a socket that does not exist, not
    removed: with it unset, ``wl_display_connect(NULL)`` tries ``wayland-0``,
    which is the session's real socket on several desktops, and the game came
    up as a native Wayland window with no title bar (issue #1398).
    ``WAYLAND_SOCKET``, an already connected descriptor, outranks the name and
    goes. ``SDL_VIDEODRIVER`` only goes when it names wayland: a user who set
    it to ``x11`` already agrees with us, and unsetting it would just make SDL
    guess again.
    """
    cleaned = dict(env)
    cleaned["WAYLAND_DISPLAY"] = NO_WAYLAND_DISPLAY
    cleaned.pop("WAYLAND_SOCKET", None)
    if (cleaned.get("SDL_VIDEODRIVER") or "").strip().lower() == "wayland":
        cleaned.pop("SDL_VIDEODRIVER", None)
    return cleaned


class RetroArchLauncher:
    def __init__(self, project_root, config_manager, core_catalog=None, shader_catalog=None):
        self.project_root = Path(project_root).expanduser()
        self.config_manager = config_manager
        # The window's own catalog when it has one (issue 904): one preset
        # index per process, cached on disk, instead of a walk over the
        # shader packs at the first launch.
        self.shader_catalog = shader_catalog or ShaderCatalog(
            runtime_dir=self.config_manager.get_runtime_dir(),
            project_root=self.project_root,
        )
        #: Set while the window is in Big Picture (issue 914): a game opened
        #: from the couch fills the screen whatever the desktop setting says.
        self.force_fullscreen = False
        #: The window mode of the next launch, over both of those, or
        #: ``None``: a relaunch after RetroArch's fullscreen toggle comes back
        #: in the mode the player toggled to (issue 1530). Set and cleared
        #: around that one launch by the game session.
        self.next_fullscreen = None
        #: The next launch loads the automatic state the one before saved on
        #: exit: it is a relaunch carrying the game across (issue 1530). Set
        #: and cleared around that one launch, like ``next_fullscreen``.
        self.next_auto_load = False
        #: What the last launch does with the automatic state, or ``None``:
        #: ``{"states_dir", "rom_path", "held"}`` when it saves one on exit
        #: (``_auto_state_carry``). Handed to the process as
        #: ``_openemux_auto_state``.
        self.last_auto_state = None
        #: The user's ``retroarch.cfg`` as last read, with the file's stamp:
        #: the override note re-reads it only when the file changed (issue 904).
        self._user_cfg_cache = None
        # The window hands its own catalog in, so the process scans the core
        # directories once rather than once per holder (issue 908).
        self.core_catalog = core_catalog or CoreCatalog(project_root=self.project_root)
        #: Why the last launch has no shader, or ``None``. Set on every launch
        #: so the UI can say it out loud instead of leaving the only trace in a
        #: log file (issue #366).
        self.last_shader_notice = None
        #: The whole ``--appendconfig`` of the last launch, so its log can name
        #: the user's input keys it overrode (issue #759).
        self.last_runtime_overrides = {}
        #: Which of them OpenEmux keeps, and the file before the game's own
        #: RetroArch changes went over it (issue 1567).
        self.last_runtime_owned = frozenset()
        self.last_runtime_baseline = {}
        #: The options file the last launch pointed RetroArch at, as a
        #: ``core_options.LaunchOptionsFile``, or ``None``: the end of the game
        #: keeps what the user changed in it (issue 1434).
        self.last_core_options = None

    def _launch_prefix(self, force_extract=False):
        """Return (argv_prefix, error).

        Resolve a native/vendored RetroArch binary. Inside the OpenEmux
        Flatpak that is the RetroArch it bundles, at the vendored path under
        ``/app``, run as a child of the app in the same sandbox (issue 1558):
        nothing goes through ``flatpak-spawn`` any more.
        """
        retroarch_path = self._resolve_retroarch_binary()
        if not retroarch_path:
            # Last resort before giving up: a RetroArch Flatpak on this same
            # machine. The message that follows is what the user sees, so it
            # names every way out rather than only the vendored one.
            flatpak_prefix = self._flatpak_fallback_prefix()
            if flatpak_prefix:
                return flatpak_prefix, None
            return None, (
                "RetroArch was not found. Install it from your distribution, "
                "or with `flatpak install flathub org.libretro.RetroArch`, or "
                "set runtime.retroarch.binary to a RetroArch of your own."
            )
        return [retroarch_path, *appimage_flags(retroarch_path, force=force_extract)], None

    def _reserves_viewport(self, launch_prefix):
        """Whether the RetroArch ``launch_prefix`` runs is ours (issue 1557).

        Ours reads each bar page's ``viewport_reserve_bottom`` and fits the
        picture above the bar itself; any other build gets the margin pass.
        Told apart by the version it prints and nothing else
        (``retroarch_build``), probed with the environment the launch uses.
        """
        version = retroarch_build.version_of(launch_prefix, env=host_env(os.environ))
        reserve = retroarch_build.is_openemux_build(version)
        logger.info(
            "retroarch: version=%s in-game bar=%s",
            version or "unknown",
            "viewport reserve" if reserve else "margin pass",
        )
        return reserve

    def launches_an_appimage(self):
        """Would a launch right now go through an AppImage?

        Asked before retrying a failed launch unpacked: outside an AppImage
        there is nothing to unpack, so a FUSE-looking line in the log (a
        wrapper script echoing one, say) must not buy a second launch
        (issue #248). False for everything OpenEmux ships since issue #328;
        true when the user pointed the setting at an AppImage of their own.
        """
        return is_appimage(self._resolve_retroarch_binary() or "")

    @staticmethod
    def libfuse2_available(loader=None):
        """Whether the AppImage runtime's ``libfuse.so.2`` can be loaded.

        A type-2 AppImage mounts itself with FUSE 2. Several current
        distributions ship only FUSE 3 (or nothing), and there a RetroArch
        AppImage *starts* -- Popen succeeds -- and its runtime exits within a
        second with ``dlopen(): error loading libfuse.so.2`` written only to
        the launch log. Every launch died instantly and the app just said
        "finished (exit code 1)" (issue #226). That was the vendored AppImage
        then; since issue #328 it can only be a user's own.

        Asked the same way the runtime asks: by name, not by guessing from a
        package list. libfuse3 does not answer to this name and must not, or
        we would skip the fallback on a host that needs it.
        """
        loader = loader or ctypes.CDLL
        try:
            loader("libfuse.so.2")
            return True
        except OSError:
            return False

    def _resolve_retroarch_binary(self):
        configured = self.config_manager.get_retroarch_binary()
        configured_path = Path(configured).expanduser()

        if configured_path.is_absolute():
            if configured_path.exists():
                return str(configured_path)
        else:
            project_relative = self.project_root / configured_path
            if project_relative.exists():
                return str(project_relative)
            if configured_path.exists():
                return str(configured_path)

        resolved = shutil.which(configured)
        if resolved:
            return resolved

        vendor_candidates = [
            # The vendored build for this platform comes first. Both are
            # portable trees fetched by scripts/vendor_retroarch.py: on Windows
            # retroarch.exe beside its DLLs, on Linux usr/bin/retroarch beside
            # the libraries it finds through RUNPATH (issue #328).
            self.project_root / VENDORED_RETROARCH,
            self.project_root / "vendors" / "retroarch.AppImage",
            self.project_root / "vendors" / "retroarch-assets" / "bin" / "retroarch",
        ]
        for candidate in vendor_candidates:
            if candidate.exists():
                return str(candidate)

        # Nothing vendored. On x86_64 that means `make vendor-retroarch` has
        # not run yet in this checkout; libretro publishes no ARM build at all,
        # so on aarch64 it is the normal case and dead-ending here would mean an
        # install that can never launch a game (issue #119). Both of these are
        # real RetroArch installs a user is likely to already have, and both
        # are how the ARM packages are expected to work until there is a
        # vendored build for them.
        packaged = shutil.which("retroarch")
        if packaged:
            return packaged
        # macOS: a RetroArch.app the user installed is never on PATH.
        apps = installed_retroarch_apps()
        return str(apps[0]) if apps else None

    def _flatpak_fallback_prefix(self):
        """``flatpak run org.libretro.RetroArch``, when that is all there is.

        OpenEmux running natively (a source run, an ARM package) with no
        RetroArch of its own, on a machine where the only one installed is a
        Flatpak -- never the OpenEmux Flatpak, which bundles its own and has
        no ``flatpak`` command inside (issue 1558). That is the shape
        likely on aarch64, where libretro publishes no binary and
        ``org.libretro.RetroArch`` is on Flathub.
        """
        if not shutil.which("flatpak"):
            return None
        try:
            # host_env, like the launch itself (issue #249). This runs the
            # *host's* flatpak, and inheriting the bundle's LD_LIBRARY_PATH
            # resolves its libraries against Ubuntu noble's. Measured from
            # inside the 1.13.0 AppImage on Arch, `flatpak --version` alone
            # produced three loader errors --
            #   libcrypto.so.3: version `OPENSSL_3.4.0' not found
            #     (required by /usr/lib/libostree-1.so.1)
            # -- so this probe exited non-zero and the app said "RetroArch was
            # not found" on a machine with the RetroArch Flatpak installed.
            listed = subprocess.run(
                ["flatpak", "info", RETROARCH_FLATPAK_ID],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                env=host_env(os.environ),
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if listed.returncode != 0:
            return None
        return ["flatpak", "run", "--die-with-parent", RETROARCH_FLATPAK_ID]

    def _core_search_dirs(self):
        # The pickers' list too (cores.core_search_dirs): a second copy here is
        # how they once disagreed about the machine's multiarch directory.
        return [str(p) for p in core_search_dirs(self.project_root)]

    def _resolve_core_name(self, core_filename):
        """Find an installed core by its bare filename, or ``None``."""
        if not core_filename:
            return None
        for core_dir in self._core_search_dirs():
            candidate = Path(core_dir) / core_filename
            if candidate.exists():
                return str(candidate)
        return None

    def _resolve_core_hint(self, hint):
        """A config hint is either a path (historical) or a bare core filename."""
        if not hint:
            return None
        hint_path = Path(hint).expanduser()
        if hint_path.is_absolute() or len(hint_path.parts) > 1:
            resolved = hint_path if hint_path.is_absolute() else self.project_root / hint_path
            if resolved.exists():
                return str(resolved)
            if hint_path.exists():
                return str(hint_path)
            return None
        return self._resolve_core_name(hint)

    def resolve_core_file(self, core_filename):
        """Where an installed core with this bare filename is, or ``None``."""
        return self._resolve_core_name(core_filename)

    def resolve_core_path(self, console, rom_path=None):
        """The core a launch of ``rom_path`` would run, or ``None``.

        Share nearby (issue #588) tags a save state with the core that made it.
        """
        return self._find_core_path(console, rom_path)

    def _find_core_path(self, console, rom_path=None):
        system_id = resolve_system_id(console)

        # 1. Per-ROM override. A stale override (its core uninstalled) must not
        #    fail the launch: fall through to the console/automatic choice.
        if rom_path and hasattr(self.config_manager, "get_rom_core_override"):
            rom_core = self.config_manager.get_rom_core_override(rom_path)
            resolved = self._resolve_core_name(rom_core)
            if resolved:
                return resolved

        # 2. Per-console override (config hint: a path, or a bare filename).
        for hint in self.config_manager.get_retroarch_core_hints(system_id):
            resolved = self._resolve_core_hint(hint)
            if resolved:
                return resolved

        # 3. Automatic: the curated candidate list, first installed wins.
        for name in DEFAULT_CORE_CANDIDATES.get(system_id, []):
            resolved = self._resolve_core_name(name)
            if resolved:
                return resolved
        return None

    def _ui_flag(self, key):
        """A boolean UI setting, off when the config has no UI settings."""
        get_ui = getattr(self.config_manager, "get_ui_settings", None)
        return bool(get_ui and get_ui().get(key, False))

    def _translucent_bar(self):
        """Whether the in-game bar is drawn see-through (#477), above the game."""
        return self._ui_flag("translucent_game_bar")

    def _start_fullscreen(self):
        """Whether games open filling the screen rather than windowed (#505)."""
        if self.next_fullscreen is not None:
            return bool(self.next_fullscreen)
        return self.force_fullscreen or self._ui_flag("start_games_fullscreen")

    def _launch_mode_overrides(self):
        """Windowed or fullscreen, as the app's setting says (issue #505).

        Written both ways, so a ``video_fullscreen`` in the user's
        retroarch.cfg does not decide it. It is windowed fullscreen -- the
        bar's overrides keep ``video_windowed_fullscreen`` on, since exclusive
        fullscreen loses its clicks -- and the fullscreen hotkey still toggles
        it in-game.

        The fullscreen size is the screen's own (0 x 0): it is what windowed
        fullscreen fills anyway, and with it RetroArch logs the build as
        "fullscreen", which is how a toggle is told from a resize (issue 1530).
        """
        return {
            "video_fullscreen": '"true"' if self._start_fullscreen() else '"false"',
            "video_fullscreen_x": '"0"',
            "video_fullscreen_y": '"0"',
        }

    def _rewind_overrides(self, console):
        """Turn rewind on, so the rewind hotkey (W by default) does something.

        RetroArch ships with ``rewind_enable`` off, and the hotkey is a dead key
        until it is on. Not on the heavy consoles (see
        ``REWIND_HEAVY_SYSTEMS``), and not under RetroAchievements hardcore,
        which forbids rewinding. Netplay turns it off again for a session: its
        overrides are written last.
        """
        if resolve_system_id(console) in REWIND_HEAVY_SYSTEMS:
            return {}
        if retroachievements.hardcore_in_effect(
            getattr(self.config_manager, "achievements", None)
        ):
            return {}
        return {"rewind_enable": '"true"'}

    def _arcade_overrides(self, console):
        """What an arcade launch needs on top of a console's (issue 1142).

        A vertical game (most shooters) asks RetroArch to turn the picture by
        90 degrees: ``video_allow_rotate`` lets it, and the core's own aspect
        gives the turned picture its tall shape instead of stretching it to
        4:3. The bar's overrides set the same aspect for their own reason;
        it is written here too, so a vertical game does not hang on that.

        ``libretro_log_level`` at INFO keeps the lines FinalBurn Neo writes
        while it loads a set in the log, whatever the user's retroarch.cfg
        says: they are how a set it cannot run is told apart from a game the
        user quit (``retroarch_log.arcade_set_problem``).
        """
        if not is_arcade(resolve_system_id(console)):
            return {}
        return {
            "video_allow_rotate": '"true"',
            "aspect_ratio_index": '"22"',
            "libretro_log_level": '"1"',
        }

    def _bezel_overlay(self, console, overlay_dir, shader_dir, reserve=False):
        """The bar with the console's bezel under it, or ``None`` (issue #507).

        The bezel shrinks with the game wherever the game is kept above the
        bar. On our RetroArch (``reserve``) that is every console, since its
        pages reserve the strip themselves (issue 1557). Elsewhere it is where
        the margin pass runs: a shader pipeline to run it in (``shader_dir``)
        and a console that keeps the strip (``overlay_bar.keeps_strip``), with
        the opaque and the semi-transparent bar alike (issue 1546).
        """
        get_settings = getattr(self.config_manager, "get_bezel_settings", None)
        if get_settings is None:
            return None
        if Path(overlay_dir) == overlay_bar.OVERLAY_DIR:
            # stage_assets could not copy the bar and fell back to the
            # package's own folder: the bezel's files are never written there.
            return None
        settings = get_settings()
        image = bezels.resolve_image(console, settings)
        if image is None:
            return None
        translucent = self._translucent_bar()
        margin_active = reserve or (shader_dir is not None
                                    and overlay_bar.keeps_strip(console))
        logger.info(
            "bezel: console=%s mode=%s image=%s margin=%s",
            console,
            settings["console_overrides"].get(console),
            image.name,
            margin_active,
        )
        return overlay_bar.write_bezel_overlay(
            overlay_dir, image, translucent=translucent, margin_active=margin_active
        )

    def _netplay_overlay(self, overlay_dir, overlay_cfg, netplay):
        """The launch's bar without the buttons a session forbids, or ``None``."""
        if overlay_cfg is None:
            if Path(overlay_dir) == overlay_bar.OVERLAY_DIR:
                # The package's own folder: nothing is written there.
                return None
            name = (overlay_bar.TRANSLUCENT_CFG if self._translucent_bar() else overlay_bar.OVERLAY_CFG).name
            overlay_cfg = Path(overlay_dir) / name
        return overlay_bar.write_netplay_overlay(overlay_cfg, client=netplay.is_client)

    def _write_runtime_override(self, console, core_filename=None, shader_path=None, shader_enabled=False, state_slot=None, network_cmd_port=None, shader_dir=None, video_driver=None, overlay_dir=overlay_bar.OVERLAY_DIR, overlay_cfg=None, resume=True, rom_path=None, netplay=None, launch_prefix=None, patch_save_dir=None, entry=None, bench=None, capture=False):
        """Assemble this launch's ``--appendconfig`` file and return its path.

        ``capture``: RetroArch runs on a copy of the user's ``retroarch.cfg``
        and saves into it at exit, so the end of the game can keep what the
        user changed in RetroArch (issue 1567).

        Seven concerns, one file. They used to be one 170-line function whose
        every block carried its own comment explaining which concern it was --
        which is structure standing in for a name (issue #238). Each is a
        helper returning a dict now, and this is the thin writer that merges
        them, in the order a later key should win.
        """
        runtime_dir = self.config_manager.get_runtime_dir()
        runtime_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        self.last_auto_state = None

        # Save states live in OpenEmux's own per-console tree (issue #73), so
        # the app can list and manage them.
        states_dir = self.config_manager.get_console_states_dir(console)
        states_dir.mkdir(parents=True, exist_ok=True)
        # Screenshots likewise (issue 1133). It must exist before RetroArch
        # reads its config: a screenshot_directory that does not is dropped.
        shots_dir = self.config_manager.get_console_screenshots_dir(console)
        shots_dir.mkdir(parents=True, exist_ok=True)

        # RetroArch's own default for every input key comes first, so nothing
        # input-related is left for the user's retroarch.cfg to fill in, and
        # every layer below wins over it (issue #759).
        overrides = input_baseline.baseline_overrides()
        overrides.update(self._input_overrides(console))
        overrides.update(self._wii_controller_overrides(console, rom_path, overrides))
        overrides.update(self._port_device_overrides(console, core_filename))
        overrides.update(self._joypad_driver_overrides())
        overrides.update(self._desktop_ui_overrides())
        overrides.update(DEFAULT_NOTIFICATION_OVERRIDES)
        overrides.update(self._asset_overrides(launch_prefix))
        overrides.update(self._bios_overrides(console, core_filename))
        self._place_system_pack(console, core_filename, launch_prefix)
        overrides.update(self._shader_overrides(shader_path, shader_enabled))
        overrides.update(self._session_overrides(network_cmd_port))
        overrides.update(self._av_overrides())
        overrides.update(self._volume_overrides())
        if video_driver:
            # The driver this core will make RetroArch switch to, started on
            # so nothing switches (see hw_driver).
            overrides["video_driver"] = f'"{video_driver}"'
        auto_resume = bool(
            getattr(self.config_manager, "get_auto_resume", lambda: False)()
        )
        carry, carry_load = self._auto_state_carry(
            console, core_filename, states_dir, rom_path, auto_resume,
            netplay=netplay, entry=entry, bench=bench,
        )
        overrides.update(
            self._savestate_overrides(
                states_dir, state_slot, auto_resume=auto_resume, resume=resume,
                carry=carry, carry_load=carry_load,
            )
        )
        if patch_save_dir is not None:
            overrides.update(self._patch_save_overrides(patch_save_dir))
        if entry is not None:
            if rom_path:
                # A starting point's states go to its sandbox (issue 1215).
                entry.stage(entry.states_dir(states_dir), rom_path)
            # After a patch's save folder: a starting point of a patch keeps
            # its saves in the sandbox too (issue 1315).
            overrides.update(entry.overrides())
        overrides.update(self._screenshot_overrides(shots_dir))
        overrides.update(self._window_overrides())
        overrides.update(self._launch_mode_overrides())
        rewind = self._rewind_overrides(console)
        overrides.update(rewind)
        # The game's controls are drawn by RetroArch itself (issue #469).
        # With a bezel, the bar's pages with it drawn under them (issue #507).
        overrides.update(overlay_bar.runtime_overrides(
            overlay_dir, self._translucent_bar(), overlay_cfg=overlay_cfg))
        arcade = self._arcade_overrides(console)
        overrides.update(arcade)
        if shader_dir:
            # Where the bar's hide/show buttons' "next shader" looks.
            overrides["video_shader_dir"] = f'"{cfg_path(shader_dir)}"'
        # RetroAchievements does its own work inside RetroArch; what it needs
        # from us is the account (issue #300).
        overrides.update(
            retroachievements.runtime_overrides(
                getattr(self.config_manager, "achievements", None)
            )
        )
        # The game's enabled cheats (issue 1042), as the cheat file RetroArch
        # reads for this content when it loads, unless hardcore is in effect.
        # Netplay turns cheats off by itself; none are loaded for a session.
        if netplay is None:
            overrides.update(self._cheat_overrides(console, core_filename, rom_path, runtime_dir, timestamp))

        # Core options live in their own file, not in the config, so
        # --appendconfig cannot carry them (issue #296). What it can carry is
        # the path RetroArch reads them from.
        options_path = self._write_core_options(
            console, core_filename, runtime_dir, timestamp,
            extra=self._gc_ipl_options(console, core_filename, launch_prefix, netplay),
            launch_prefix=launch_prefix,
            # A game's own Graphics values, never in a session: both players
            # run the host's console settings (issue 1530).
            rom_path=rom_path if netplay is None else None,
            bench=bench,
        )
        if options_path:
            overrides["core_options_path"] = f'"{cfg_path(options_path)}"'
            # RetroArch reads core_options_path only with its global options
            # file on; otherwise it reads its own per-core .opt and ignores
            # ours (issue #1134). Ours already carries that .opt's values.
            overrides["global_core_options"] = '"true"'
        if entry is not None and entry.hardcore_off:
            # The user agreed to play this starting point without hardcore:
            # RetroArch refuses every state in hardcore (issue 1215).
            overrides[retroachievements.CHEEVOS_HARDCORE_KEY] = '"false"'
        if bench is not None:
            # A measuring run of "Find the best settings" (issue 1530):
            # uncapped, silent, and touching nothing of the player's.
            overrides.update(bench.overrides())
        if netplay is not None:
            # Last, so nothing above can undo a session's privacy settings
            # or give back an action that breaks it (issue 1075).
            overrides.update(netplay.runtime_overrides())

        if capture:
            # Into the launch's own copy, never the user's file (issue 1567).
            overrides["config_save_on_exit"] = '"true"'
        # Every key above is OpenEmux's, except rewind and the arcade aspect:
        # there the user's choice in RetroArch wins (issue 1567).
        self.last_runtime_owned = frozenset(set(overrides) - (set(rewind) | set(arcade)))
        self.last_runtime_baseline = dict(overrides)
        if netplay is None and bench is None:
            overrides.update(self._user_layer_overrides(rom_path, self.last_runtime_owned))

        override_path = runtime_dir / f"runtime_{resolve_system_id(console).lower()}_{timestamp}.cfg"
        if bench is not None:
            bench.files.append(override_path)
            if options_path:
                bench.files.append(Path(options_path))

        lines = [f"{key} = {value}" for key, value in sorted(overrides.items())]
        override_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        # Kept so the launch can say which of the user's keys this overrode.
        self.last_runtime_overrides = overrides
        return str(override_path)

    # ----- the pieces of the override file --------------------------------

    def _user_layer(self, rom_path, kind):
        """The game's values of ``kind`` the user changed in RetroArch (issue 1567)."""
        store = getattr(self.config_manager, "retroarch_user", None)
        if store is None or not rom_path:
            return {}
        return store.get(rom_path, kind)

    def _user_layer_overrides(self, rom_path, owned):
        """The game's RetroArch settings, over OpenEmux's where they may be (issue 1567)."""
        layer = {
            key: f'"{value}"'
            for key, value in self._user_layer(rom_path, retroarch_user_layer.CONFIG).items()
            if key not in owned and not retroarch_user_layer.is_owned_key(key)
        }
        if layer:
            logger.info("retroarch changes applied: rom=%s keys=%s", rom_path, ",".join(sorted(layer)))
        return layer

    def _capture_base(self, system_id, launch_prefix, extra_flags, rom_path, netplay, bench):
        """A copy of the user's ``retroarch.cfg`` for RetroArch to save into (issue 1567).

        ``(path, values)``, or ``None`` for a launch that keeps today's way:
        no game, a netplay session or a measuring run, a ``--config`` the
        user passes themselves, or no ``retroarch.cfg`` yet -- RetroArch
        writes a complete one the first time it runs without ``-c``, and the
        next launch has something to compare against.
        """
        if not rom_path or netplay is not None or bench is not None:
            return None
        flags = list(extra_flags or [])
        if any(flag in ("-c", "--config") or flag.startswith("--config=") for flag in flags):
            return None
        source = self._user_retroarch_cfg(launch_prefix, flags)
        if not source.is_file():
            return None
        runtime_dir = self.config_manager.get_runtime_dir()
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        copy = runtime_dir / f"base_{system_id.lower()}_{timestamp}.cfg"
        try:
            runtime_dir.mkdir(parents=True, exist_ok=True)
            values = core_options.read_options_file(source)
            shutil.copyfile(source, copy)
            # It may hold the user's RetroAchievements token: theirs only.
            copy.chmod(0o600)
        except (OSError, ValueError) as exc:
            logger.warning("retroarch changes: cannot copy %s, not keeping them this time: %s", source, exc)
            return None
        return copy, values

    def _config_capture(self, base, rom_path, system_id):
        """What the end of the game compares the saved copy with (issue 1567)."""
        copy, values = base
        unquote = retroarch_user_layer.unquote
        final = {key: unquote(value) for key, value in self.last_runtime_overrides.items()}
        without_layer = {key: unquote(value) for key, value in self.last_runtime_baseline.items()}
        return retroarch_user_layer.ConfigCapture(
            copy,
            {**values, **final},
            {**values, **without_layer},
            self.last_runtime_owned,
            rom_path,
            system_id,
        )

    def _cheat_overrides(self, console, core_filename, rom_path, runtime_dir, timestamp):
        """The cheat file of this launch and the two keys that load it (issue 1042)."""
        store = getattr(self.config_manager, "cheats", None)
        if store is None or not rom_path:
            return {}
        core_name, _version = self.core_catalog.identity_for(core_filename)
        return cheats.launch_overrides(
            store,
            rom_path,
            console,
            core_name,
            runtime_dir,
            timestamp,
            hardcore=retroachievements.hardcore_in_effect(
                getattr(self.config_manager, "achievements", None)
            ),
        )

    def _input_overrides(self, console):
        """Bindings, hotkeys, analog modes, controller types, tuning, turbo.

        Everything that comes out of the console's input profile, for every
        port it covers.
        """
        profile = self.config_manager.get_input_profile(console)
        devices = profile.get("devices", {}) or {}
        # A pad's D-pad can stand in for the left stick (issue #156).
        dpad_as_analog = bool(profile.get("dpad_drives_analog"))

        def _bindings_for(device, device_type):
            bindings = device.get("bindings", {})
            # Gamepads only: a keyboard already has the stick on i/j/k/l, and
            # pointing the arrows at it too would just be noise (issue #158).
            if dpad_as_analog and device_type == "gamepad":
                return with_dpad_as_analog(bindings)
            return bindings

        def _enabled_extra_ports():
            for device_id in EXTRA_PORT_DEVICE_IDS:
                extra = devices.get(device_id) or {}
                if extra.get("enabled"):
                    yield device_id, extra

        overrides = {}
        # Port 1 gets *both* device maps, not just the "active" one.
        #
        # RetroArch keeps keyboard and joypad binds under separate keys --
        # input_player1_a vs input_player1_a_btn, input_enable_hotkey vs
        # input_enable_hotkey_btn -- so they never collide and both can be
        # live at once. Emitting only the active device meant a plugged-in
        # pad got none of OpenEmux's configuration: not the hotkeys, not the
        # analog stick axes. It still appeared to work because RetroArch's
        # own autoconfig maps the buttons, which is what made it so hard to
        # notice (issue #150).
        for device_id in PLAYER1_DEVICE_IDS:
            device = devices.get(device_id) or {}
            device_type = device_type_for(device_id)
            overrides.update(
                to_retroarch_overrides(
                    _bindings_for(device, device_type),
                    device_type,
                    console=console,
                )
            )
        # Ports 2-4 are opt-in; when none is enabled the output is unchanged.
        for device_id, extra in _enabled_extra_ports():
            extra_type = extra.get("type", "gamepad")
            overrides.update(
                to_retroarch_overrides(
                    _bindings_for(extra, extra_type),
                    extra_type,
                    console=console,
                    player=player_for_device(device_id),
                )
            )
        # This file is appended to RetroArch's own config, so a stock hotkey
        # sitting on a key we just bound would still fire alongside ours --
        # `m` would mute and cycle the shader at the same time (issue #146).
        overrides.update(conflicting_stock_hotkeys(overrides))

        # Fold the analog stick onto the D-pad where the console wants it
        # (issue #71): RetroArch's native analog_dpad_mode, per port, so both
        # the stick and the D-pad steer without re-remapping.
        analog_mode = normalize_analog_dpad_mode(
            profile.get("analog_dpad_mode"), console
        )
        overrides["input_player1_analog_dpad_mode"] = f'"{analog_mode}"'
        for device_id, _extra in _enabled_extra_ports():
            player = player_for_device(device_id)
            overrides[f"input_player{player}_analog_dpad_mode"] = f'"{analog_mode}"'

        # Which controller the core is told is in each port (issue #151).
        # Left out entirely when unset, so the core keeps its own default --
        # PlayStation boots as a digital pad, and an analog game needs
        # DualShock chosen here just as it does in RetroArch.
        # RetroArch reads these from a remap file only, which
        # _port_device_overrides writes (issue 1526).
        controller_type = normalize_controller_type(
            profile.get("controller_type"), console
        )
        if controller_type is not None:
            overrides["input_libretro_device_p1"] = f'"{controller_type}"'
            for device_id, _extra in _enabled_extra_ports():
                player = player_for_device(device_id)
                overrides[f"input_libretro_device_p{player}"] = f'"{controller_type}"'

        # Deadzone, sensitivity, rumble, latency (issues #154, #155). Global
        # rather than per console: a worn stick drifts the same everywhere.
        # Only values that differ from RetroArch's own defaults are written.
        overrides.update(
            input_tuning.to_retroarch_overrides(self.config_manager.get_input_tuning())
        )

        # Turbo timing (issue #72): global RetroArch knobs; the turbo modifier
        # itself is a normal binding ("turbo" action) emitted per port above,
        # so without one bound these just restate the defaults.
        turbo = normalize_turbo_settings(profile.get("turbo"))
        overrides["input_turbo_period"] = f'"{turbo["period"]}"'
        overrides["input_turbo_duty_cycle"] = f'"{turbo["duty_cycle"]}"'
        overrides["input_turbo_mode"] = f'"{turbo["mode"]}"'

        # Select doubles as the gamepad hotkey modifier (issue #124), so a
        # *tap* has to still reach the game as Select while a *hold* opens a
        # hotkey. This is how many frames RetroArch waits before deciding;
        # without it Select feels unresponsive in games that use it.
        overrides["input_hotkey_block_delay"] = '"5"'
        return overrides

    def _wii_controller_overrides(self, console, rom_path, overrides):
        """The Wii controller dolphin is given, and the D-pad it needs.

        Unlike every other console, the Wii's device is always written, even
        when the profile names none (issue 1513): the core's own default is
        the upright Wii Remote, which a game played on its side or with a
        Nunchuk reads wrong. No choice means Automatic, the device the game
        table gives the disc's game id (``wii_controllers``). A remote held
        the other way from the game's has its D-pad turned in the binds this
        launch writes, so the keyboard and every pad press what they show.
        The devices also go into the remap file RetroArch reads them from
        (``port_remap``).
        """
        if resolve_system_id(console) != "WII":
            return {}
        profile = self.config_manager.get_input_profile(console)
        game_id = read_wii_game_id(rom_path) if rom_path else None
        device = wii_controllers.device(profile.get("controller_type"), game_id)
        result = {"input_libretro_device_p1": f'"{device}"'}
        turn = wii_controllers.dpad_turn(device, game_id)
        result.update(wii_controllers.turned_dpad(overrides, turn))
        devices = profile.get("devices", {}) or {}
        for device_id in EXTRA_PORT_DEVICE_IDS:
            if (devices.get(device_id) or {}).get("enabled"):
                player = player_for_device(device_id)
                result[f"input_libretro_device_p{player}"] = f'"{device}"'
                # Players 2-4 hold the same remote, so theirs turns too.
                result.update(wii_controllers.turned_dpad(overrides, turn, player=player))
        # RetroArch reads the devices above from a remap file only: without
        # it dolphin keeps the upright remote whatever is written here.
        result.update(
            port_remap.write(
                self.config_manager.get_runtime_dir(), wii_controllers.LIBRARY_NAME, result
            )
        )
        return result

    def _port_device_overrides(self, console, core_filename):
        """The remap file that carries the console's controller type (issue 1526).

        ``_input_overrides`` writes the chosen device into the appended config,
        where RetroArch never reads it: a port's device comes from a remap file
        only (``port_remap``). So a launch with a controller type writes one,
        for port 1 and every enabled extra port, under the core's own name. A
        core whose ids were not read (``CONTROLLER_TYPE_CORES``) is not handed
        one: the same number can be another controller to it. No choice writes
        nothing, and the Wii has its own (``_wii_controller_overrides``).
        """
        if resolve_system_id(console) == "WII" or not core_filename:
            return {}
        profile = self.config_manager.get_input_profile(console)
        device = normalize_controller_type(profile.get("controller_type"), console)
        if device is None:
            return {}
        library_name = controller_type_core(console, core_filename, device)
        if library_name is None:
            logger.info(
                "launch: controller type %s not sent to %s: its device ids are not known",
                device, Path(str(core_filename)).name,
            )
            return {}
        lines = {"input_libretro_device_p1": f'"{device}"'}
        devices = profile.get("devices", {}) or {}
        for device_id in EXTRA_PORT_DEVICE_IDS:
            if (devices.get(device_id) or {}).get("enabled"):
                lines[f"input_libretro_device_p{player_for_device(device_id)}"] = f'"{device}"'
        return port_remap.write(self.config_manager.get_runtime_dir(), library_name, lines)

    def _asset_overrides(self, launch_prefix=None):
        """Point RetroArch at the fonts and icons OpenEmux downloaded.

        The vendored Linux RetroArch carries no ``assets/``, and its default
        ``assets_directory`` (``~/.config/retroarch/assets``) is empty unless
        the user once updated a stock RetroArch's assets. With no Ozone faces
        there, every notification -- achievement popups included -- and the
        menu fell back to RetroArch's bitmap font, pixelated and out of
        proportion with the window (issue 1108). With them, the widgets scale
        with the window's diagonal, as in a stock RetroArch.

        Only for the vendored RetroArch, and only once the subset is on
        disk, so a launch before the download names nothing, as before. A
        RetroArch the user installed (a distribution package, a binary named
        in ``runtime.retroarch.binary``, the RetroArch Flatpak) keeps its own
        assets -- other XMB themes and the menu sounds included. Never on
        Windows, whose portable tree reads its own ``assets/``.
        """
        if IS_WINDOWS or not self._launches_vendored_retroarch(launch_prefix):
            return {}
        assets_dir = menu_assets_dir(self.config_manager.get_runtime_dir())
        if not has_menu_assets(assets_dir):
            return {}
        return {"assets_directory": f'"{cfg_path(assets_dir)}"'}

    def _launches_vendored_retroarch(self, launch_prefix):
        """Whether ``launch_prefix`` runs the RetroArch OpenEmux vendors."""
        if not launch_prefix:
            return False
        vendored = Path(os.path.abspath(self.project_root / VENDORED_RETROARCH))
        return Path(os.path.abspath(launch_prefix[0])) == vendored

    def _bios_overrides(self, console, core_filename):
        """Point the core at this console's BIOS folder, if it reads one there.

        Optional files as well as required ones: without the folder the core
        looks in RetroArch's own system folder, where the files the user
        imported are not (issue 1156).
        """
        if not core_filename or not core_reads_bios_folder(console, core_filename):
            return {}
        bios_dir = self.config_manager.get_console_bios_dir(console)
        # It must exist before RetroArch reads its config, like the states
        # folder: a system_directory that does not is dropped. Console folders
        # are made on demand (issue 1147), and with only optional files nothing
        # has made this one yet.
        try:
            bios_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            logger.warning("launch: cannot create the BIOS folder %s: %s", bios_dir, exc)
        return {"system_directory": f'"{cfg_path(bios_dir)}"'}

    @staticmethod
    def _shader_overrides(shader_path, shader_enabled):
        """Turn the console's shader on, or say plainly that there is none."""
        if shader_enabled and shader_path:
            return {
                "video_shader_enable": '"true"',
                "video_shader": f'"{cfg_path(shader_path)}"',
            }
        return {"video_shader_enable": '"false"'}

    def _command_channel_overrides(self, network_cmd_port):
        """Open this launch's command channel, and only that one.

        stdin wherever RetroArch has it; UDP only on Windows, whose build does
        not. See ``retroarch_command`` for why: RetroArch binds the UDP socket
        on every interface, not on loopback.
        """
        if uses_stdin_channel():
            # Off, not merely unset: a user's own retroarch.cfg can have it on
            # -- OpenEmux itself wrote it there on every launch until 1.11.2
            # stopped RetroArch saving the launch's settings on exit -- and
            # then this game would be on the network all the same.
            return {"stdin_cmd_enable": '"true"', "network_cmd_enable": '"false"'}
        # The port is the caller's: it is picked per launch so a standalone
        # RetroArch cannot share it with us (issue #227), and both sides of
        # the channel have to agree on the same number.
        if network_cmd_port is None:
            network_cmd_port = self.config_manager.get_network_cmd_port()
        return {
            "network_cmd_enable": '"true"',
            "network_cmd_port": f'"{int(network_cmd_port)}"',
        }

    def _session_overrides(self, network_cmd_port):
        """The command channel, and keeping this launch's own.

        The command channel (issue #69) is how the app reaches the running
        game: QUIT when it is closed from the app, and the save-state slots
        the state manager and the input hot-apply use.
        """
        return {
            **self._command_channel_overrides(network_cmd_port),
            # Nothing this file injects may outlive the launch that asked for
            # it. RetroArch saves its configuration on exit by default, and by
            # then the --appendconfig values *are* the configuration: every
            # OpenEmux launch was quietly writing its own launch-scoped
            # settings into the user's retroarch.cfg. That is how the game
            # window's borderless override made every later standalone
            # RetroArch window borderless, how the fullscreen hotkey ended up
            # permanently unbound ("nul"), and how OpenEmux's save-state
            # directory became RetroArch's own. Core options, remaps, saves,
            # states and playlists live in their own files and are unaffected
            # -- only the global settings this launch imposes stop being
            # written back.
            "config_save_on_exit": '"false"',
            # ...and what makes the QUIT command on that channel actually
            # quit. RetroArch defaults quit_press_twice to true, and the
            # network QUIT goes through the very same "quit key" path as the
            # hotkey: the first one only arms a two-second "press again to
            # exit" window, so the command the app sends when it closes the
            # game was a no-op and the game kept playing. Measured against
            # RetroArch 1.22.2: with the default, a single QUIT datagram
            # leaves the process alive; with this override it exits cleanly
            # (0), flushing battery saves on the way. The stock RetroArch
            # config is untouched -- this is per launch.
            "quit_press_twice": '"false"',
            # A core that asks to be shut down -- FinalBurn Neo after its own
            # error screen for a set it cannot run, once the player presses
            # Start -- ends the launch (issue 1372). RetroArch's default loads
            # its dummy core instead and opens its "No Core" menu in the game
            # window, while the app still treats the game as running. Quitting
            # gives the normal end of a game: the bar closes, and the log's
            # account of the set is shown (issue 1142).
            "load_dummy_on_core_shutdown": '"false"',
        }

    @staticmethod
    def _joypad_driver_overrides():
        """Pin the joypad driver on Windows so both ends agree on the numbers.

        A binding token is an *index* -- ``"3"`` is "the fourth button as this
        driver counts them" -- so the driver that produced it and the driver
        that reads it have to be the same one. On Linux they already are:
        OpenEmux reads evdev with udev's numbering and RetroArch defaults to
        its ``udev`` joypad driver.

        On Windows RetroArch defaults to ``xinput``, whose button order is its
        own, while OpenEmux reads the pad through SDL2 (``gamepad_sdl``). Left
        alone, a remap captured in OpenEmux would bind a different button in
        the game. Naming the driver here costs nothing when the numbering
        happens to agree and is the difference between working and silently
        wrong when it does not.

        Launch-scoped like every other value in this file: ``--appendconfig``
        with ``config_save_on_exit = false``, so a user's own RetroArch keeps
        whatever driver they chose (issue #118).
        """
        if not IS_WINDOWS:
            return {}
        return {"input_joypad_driver": '"sdl2"'}

    @staticmethod
    def _desktop_ui_overrides():
        """Keep RetroArch's own desktop UI out of a game OpenEmux launched.

        On Windows the win32 UI companion starts with every launch and draws a
        menu bar across the game's window, and the Qt "WIMP" desktop menu is
        initialised behind it. Both are on by default -- the vendored build's
        own retroarch.default.cfg documents `ui_companion_start_on_boot = true`
        and `desktop_menu_enable = true` -- and OpenEmux never said otherwise,
        so a game opened from the library came up wearing the emulator's
        interface (issue #367).

        Windows-only for the same reason the joypad driver above is: the
        vendored Linux build has no WIMP UI to start, so writing it there would
        be a line that reads as if it were load-bearing and is not.

        This is not the in-game bar (``overlay_bar``), which RetroArch draws
        on every platform. This only stops RetroArch from putting its own
        desktop menu in front of the game.

        Launch-scoped like everything else in this file: ``--appendconfig``
        with ``config_save_on_exit = false``, so a user's own RetroArch keeps
        whatever they chose.
        """
        if not IS_WINDOWS:
            return {}
        return {
            "ui_companion_start_on_boot": '"false"',
            "desktop_menu_enable": '"false"',
        }

    def _volume_overrides(self):
        """Start the game at the volume the last one ended at (issue 939).

        The volume comes from the previous launch's log (see
        RuntimeManager._remember_volume); with none remembered yet nothing is
        named and the user's own retroarch.cfg value applies. Mute is never
        carried over: RetroArch keeps it as runtime state without logging it,
        a game must never start silent with no sign of why, and the bar's
        mute button always starts on its unmuted page.

        Launch-scoped like everything else in this file: ``--appendconfig``
        with ``config_save_on_exit = false``, so a user's own RetroArch keeps
        its own volume.
        """
        overrides = {"audio_mute_enable": '"false"'}
        get_volume = getattr(self.config_manager, "get_game_volume_db", None)
        volume = get_volume() if get_volume else None
        if volume is not None:
            overrides["audio_volume"] = f'"{volume:.1f}"'
        return overrides

    def _av_overrides(self):
        """Which audio and video drivers RetroArch is told to use.

        Audio (issue #176): the global retroarch.cfg may name one the RetroArch
        we launch was not built with -- "pipewire" is the common case, and the
        vendored build has no such driver. RetroArch then falls back to alsa,
        which fails on a PipeWire host, and audio never starts. That reads to
        the user as *speed*, not silence: emulation is paced off the audio
        clock, so without it the game runs at the display's refresh rate.

        Video (issue #366): naming the driver is what lets the shader backend
        follow it. Only ``gl`` loads .glslp and only the Vulkan-era drivers
        load .slangp, so a preset resolved without knowing the driver is a
        shader RetroArch drops without a word -- which is what every Windows
        launch did. Written on Windows, where the answer is d3d11; left unsaid
        on Linux, where it is gl and saying so would restate a default.
        """
        overrides = {}
        audio_driver = resolve_audio_driver(
            self.config_manager.get_retroarch_audio_driver()
        )
        if audio_driver:
            overrides["audio_driver"] = f'"{audio_driver}"'
        video_driver = resolve_video_driver(self._video_driver_setting())
        if video_driver:
            overrides["video_driver"] = f'"{video_driver}"'
        return overrides

    def _shader_notice(self, shader_id, shader_path, video_driver):
        """Why this launch has no shader, as a message the UI can show.

        ``None`` when there is nothing to say -- the shader is off, or a preset
        was found. Otherwise a translation key and its arguments: core has no
        locale (issue #232), so it names the string rather than writing it.

        Two different "no": a driver with no shader pipeline at all can never
        have one, while a driver that reads presets simply has none installed
        for this shader -- most likely because the buildbot pack for its
        backend did not arrive at first boot.
        """
        if shader_id == "disabled" or shader_path:
            return None
        label = self.shader_catalog.label_for_shader(shader_id)
        if not preset_backends(video_driver):
            key = "toast.shader.driver_has_no_presets"
        else:
            key = "toast.shader.preset_missing"
        return key, {"shader": label, "driver": video_driver}

    @staticmethod
    def _user_retroarch_cfg(launch_prefix, extra_flags=None):
        """The ``retroarch.cfg`` the launched RetroArch appends our file to.

        Read only, to name what the input baseline overrode (issue #759):
        a ``--config`` among the user's extra flags names it outright, the
        RetroArch Flatpak keeps its own under ``~/.var/app``, the Windows
        build is portable and reads the one beside ``retroarch.exe``, and any
        other RetroArch reads the XDG one.
        """
        flags = list(extra_flags or [])
        for index, flag in enumerate(flags):
            if flag.startswith("--config="):
                return Path(flag.split("=", 1)[1]).expanduser()
            if flag in ("--config", "-c") and index + 1 < len(flags):
                return Path(flags[index + 1]).expanduser()
        prefix = list(launch_prefix or [])
        if RETROARCH_FLATPAK_ID in prefix:
            return (
                Path.home() / ".var" / "app" / RETROARCH_FLATPAK_ID
                / "config" / "retroarch" / "retroarch.cfg"
            )
        if IS_WINDOWS and prefix:
            return Path(prefix[0]).parent / "retroarch.cfg"
        if IS_MACOS:
            return Path(MACOS_RETROARCH_SUPPORT).expanduser() / "config" / "retroarch.cfg"
        config_home = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
        return Path(config_home) / "retroarch" / "retroarch.cfg"

    def _input_override_note(self, launch_prefix, extra_flags=None):
        """The launch-log line naming the user's input keys this launch overrode.

        Names only, never values: the line exists so a "my pad stopped being
        player 1" report can be answered from the log a user attaches.
        """
        user_cfg = self._user_retroarch_cfg(launch_prefix, extra_flags)
        names = input_baseline.overridden_user_keys(
            self._user_cfg_values(user_cfg),
            self.last_runtime_overrides,
        )
        if names:
            logger.info(
                "input baseline: %d input keys from %s overridden: %s",
                len(names), user_cfg, ", ".join(names),
            )
        listed = ", ".join(names) if names else "none"
        return f"[openemux] input overrides from {cfg_path(user_cfg)}: {listed}\n"

    def _user_cfg_values(self, user_cfg):
        """The user's cfg as ``{key: value}``, parsed again only when it changed."""
        try:
            info = Path(user_cfg).stat()
            stamp = (str(user_cfg), info.st_mtime_ns, info.st_size)
        except OSError:
            stamp = (str(user_cfg), None, None)
        cached = self._user_cfg_cache
        if cached is not None and cached[0] == stamp:
            return cached[1]
        values = input_baseline.read_cfg_values(user_cfg)
        self._user_cfg_cache = (stamp, values)
        return values

    @staticmethod
    def _log_header(console, video_driver, shader_id, shader_path):
        """The line OpenEmux writes at the top of a launch log."""
        if shader_id == "disabled":
            shader = "disabled"
        elif shader_path:
            shader = f"{shader_id} -> {shader_path}"
        else:
            shader = f"{shader_id} -> no preset for this driver"
        return (
            f"[openemux] console={console} video_driver={video_driver} "
            f"shader={shader}\n"
        )

    def _video_driver_setting(self):
        """The raw ``runtime.retroarch.video_driver`` setting.

        Read through getattr because the launcher is handed stub config
        managers in the suite, and a missing accessor means "auto" rather than
        a launch that raises.
        """
        getter = getattr(self.config_manager, "get_retroarch_video_driver", None)
        return getter() if callable(getter) else VIDEO_DRIVER_AUTO

    @staticmethod
    def _savestate_overrides(states_dir, state_slot, auto_resume=False, resume=True, carry=False, carry_load=False):
        """Park the states in OpenEmux's own tree, on the asked-for slot.

        Thumbnails give the state manager something to show. The slot is the
        one the save/load hotkeys start on: a "load this save" launch names
        it; every other launch starts at 0 and moves from there with the slot
        hotkeys, which is why the setting that used to pin it is gone
        (issue #198).

        ``auto_resume`` is the "Resume where I left off" setting (issue
        910): RetroArch saves a ``.state.auto`` on exit and loads it on the
        next start. ``resume=False`` is "Start fresh": the state is still
        saved on exit, but not loaded now.

        ``carry`` saves that state on exit whatever the setting says: it is
        how the game is carried across a relaunch (issue 1530), since the
        RetroArch we ship has no command that saves into a named slot.
        ``carry_load`` is the relaunch itself, which loads it back.
        """
        overrides = {
            "savestate_directory": f'"{cfg_path(states_dir)}"',
            "savestate_thumbnail_enable": '"true"',
            "state_slot": f'"{int(state_slot or 0)}"',
        }
        if auto_resume or carry or carry_load:
            overrides["savestate_auto_save"] = '"true"'
            load = carry_load or (auto_resume and resume)
            overrides["savestate_auto_load"] = '"true"' if load else '"false"'
        return overrides

    def _auto_state_carry(self, console, core_filename, states_dir, rom_path, auto_resume, netplay=None, entry=None, bench=None):
        """Whether this launch saves an automatic state to carry the game across.

        ``(carry, carry_load)``. A relaunch is how a running game takes in
        what only a new process reads: a remap, a Graphics setting, the
        window mode after RetroArch's fullscreen toggle rebuilt a 3D core's
        context (issue 1530). Its state goes across as the automatic state
        RetroArch saves on exit and loads on start -- the one way into a known
        file that RetroArch 1.22.2 has, ours included (``SAVE_STATE_SLOT``
        came after it) -- so a launch that may need that turns the save on:
        every one of a core with Graphics settings, which are the ones
        relaunched for them. ``next_auto_load`` is the relaunch, which loads
        it back: the launch before it's ``last_auto_state``, whose hold it
        takes over. Those cores all save states; a launch of any other core,
        "Resume" on or not, is carried by a scratch slot.

        Never a session, a starting point or a test run, which are never
        relaunched. With the setting off, the user's own automatic state is
        set aside for the session (``save_states.hold_auto_state``) and the
        end of the game puts it back; if it cannot be, nothing is saved over
        it. ``last_auto_state`` says what the launch did, for the process.
        """
        previous = self.next_auto_load
        carry_load = bool(previous)
        if rom_path and not carry_load:
            # A hold the app was killed in the middle of (issue 1530).
            save_states.recover_held_auto_state(states_dir, rom_path)
        if netplay is not None or entry is not None or bench is not None or not rom_path:
            return False, False
        carry = carry_load or bool(
            core_filename and core_options.graphics_options(core_filename, console)
        )
        if not carry:
            return False, False
        if isinstance(previous, dict):
            # The session's hold goes on, whatever the setting says now.
            held = bool(previous.get("held"))
        else:
            held = not auto_resume
        if held and not carry_load and not save_states.hold_auto_state(states_dir, rom_path):
            return False, False
        self.last_auto_state = {
            "states_dir": str(states_dir),
            "rom_path": rom_path,
            "held": held,
        }
        return True, carry_load

    @staticmethod
    def _patch_save_overrides(save_dir):
        """A ROM patch's battery save beside the patch file (issue 1169).

        RetroArch writes it beside the content file when no save folder is
        set, and a patched game's content file is a link in the runtime
        folder. So this one launch names the folder, unsorted, and the save
        lands where a ROM's would: ``Hack.bps.srm`` beside ``Hack.bps``.
        """
        return {
            "savefile_directory": f'"{cfg_path(save_dir)}"',
            "sort_savefiles_enable": '"false"',
            "sort_savefiles_by_content_enable": '"false"',
            "savefiles_in_content_dir": '"false"',
        }

    @staticmethod
    def _screenshot_overrides(shots_dir):
        """Screenshots in OpenEmux's own tree, named after the game (issue 1133).

        RetroArch names each one ``<content stem>-YYMMDD-HHMMSS.png``, which
        is how the app matches it back to its game. The other three are stated
        because the user's own retroarch.cfg may change them: sorting adds the
        ROM's parent folder (not the game), "in content dir" puts the file
        next to the ROM, and a fixed name overwrites the last one.
        """
        return {
            "screenshot_directory": f'"{cfg_path(shots_dir)}"',
            "sort_screenshots_by_content_enable": '"false"',
            "screenshots_in_content_dir": '"false"',
            "auto_screenshot_filename": '"true"',
        }

    @staticmethod
    def _window_overrides():
        """RetroArch's own window, decorated, and our log kept ours.

        The game always plays in RetroArch's own window (issue #469). The
        first two are stated rather than left alone, because the game window
        OpenEmux used to wrap RetroArch in leaked its overrides into users'
        own retroarch.cfg: a game came up borderless and never paused when it
        lost focus. Writing RetroArch's defaults back heals a config that was
        already polluted.
        """
        overrides = {
            "video_window_show_decorations": '"true"',
            "pause_nonactive": '"true"',
            # Keep RetroArch's output in the log file the launcher opened for
            # it. With log_to_file on, RetroArch writes to its own file
            # instead, and the failure reasons read back from our log (a core
            # that would not load, an AppImage that could not mount) are lost.
            "log_to_file": '"false"',
        }
        if x11_display_available():
            # A Wayland socket it cannot connect to (see x11_only_env) is what
            # lands RetroArch on X11/XWayland: the probe tries wayland, fails,
            # and goes on to X. A retroarch.cfg that *names* a context would
            # skip the probe. Empty is RetroArch's own written default and means
            # "probe" -- so this neutralizes a saved pin without imposing one.
            # Not "x11": that is not a registered ident (the real one is "x"),
            # and naming a context a build lacks would leave the game with no
            # video at all.
            overrides["video_context_driver"] = '""'
            # The in-game bar is clicked with the mouse, and the X input
            # driver is what delivers those clicks from the X server. "udev"
            # -- which a retroarch.cfg may name -- reads the mouse from
            # /dev/input instead, which most users cannot open, and the bar
            # would sit there unclickable. Keyboard only: the pad has its own
            # input_joypad_driver, untouched.
            overrides["input_driver"] = '"x"'
        return overrides

    def _gc_ipl_options(self, console, core_filename, launch_prefix, netplay):
        """The core options that boot an imported GameCube IPL (issue 1163).

        Only for Dolphin, and not in netplay: the two sides would boot
        differently. ``gc_ipl`` copies the dump where Dolphin looks for it, in
        RetroArch's system folder, and says whether one is in place.
        """
        if resolve_system_id(console) != "GC" or netplay is not None:
            return {}
        if not gc_ipl.is_dolphin(core_filename):
            return {}
        bios_dir = get_console_bios_dir(self.config_manager, console)
        return gc_ipl.launch_options(bios_dir, self._retroarch_system_dir(launch_prefix))

    def _place_system_pack(self, console, core_filename, launch_prefix):
        """Put the system files the core reads where it reads them (issue 1359).

        PPSSPP's ``PPSSPP/`` folder, downloaded by the updater, goes into the
        system folder this launch hands the core: the console's BIOS folder
        when ``_bios_overrides`` points it there, RetroArch's own otherwise.
        A folder the user put there is left alone (``system_packs.place``),
        and a copy that cannot be made leaves the launch as it was.
        """
        pack = system_packs.pack_for(console, core_filename)
        if pack is None:
            return None
        if core_reads_bios_folder(console, core_filename):
            system_dir = self.config_manager.get_console_bios_dir(console)
        else:
            system_dir = self._retroarch_system_dir(launch_prefix)
        try:
            outcome = system_packs.place(pack, self.config_manager.get_runtime_dir(), system_dir)
        except OSError as exc:
            logger.warning("launch: %s system files not placed in %s: %s", pack.name, system_dir, exc)
            return None
        logger.info("launch: %s system files in %s: %s", pack.name, system_dir, outcome)
        return outcome

    def _retroarch_system_dir(self, launch_prefix):
        """The system folder the launched RetroArch hands its cores.

        Its ``system_directory`` from the user's ``retroarch.cfg`` when set
        (``~`` is the home folder; a leading ``:`` is the folder of the
        executable, as in the Windows portable build), otherwise RetroArch's
        own default: ``system`` beside the config folder.
        """
        user_cfg, folder = self._user_cfg_folder(launch_prefix, "system_directory")
        if folder is not None:
            return folder
        # macOS keeps retroarch.cfg in config/ under the support folder, and
        # system/ beside config/.
        base = user_cfg.parent.parent if IS_MACOS else user_cfg.parent
        return base / "system"

    def _retroarch_options_dir(self, launch_prefix):
        """The folder the launched RetroArch keeps each core's options file in.

        Its ``rgui_config_directory`` from the user's ``retroarch.cfg`` when
        set, otherwise RetroArch's own default: ``config`` in its config
        folder (on macOS, the folder ``retroarch.cfg`` itself is in). The
        default ignores a ``--config`` flag: RetroArch derives it from where
        it is installed, not from the file it was told to read.
        """
        _user_cfg, folder = self._user_cfg_folder(launch_prefix, "rgui_config_directory")
        if folder is not None:
            return folder
        default_cfg = self._user_retroarch_cfg(launch_prefix)
        return default_cfg.parent if IS_MACOS else default_cfg.parent / "config"

    def _user_cfg_folder(self, launch_prefix, key):
        """The user's ``retroarch.cfg``, and the folder its ``key`` names or ``None``.

        ``~`` is the home folder; a leading ``:`` is the folder of the
        executable, as in the Windows portable build. ``default`` or nothing
        means RetroArch's own default, which is the caller's to work out, and
        so does ``:`` for the RetroArch Flatpak: its prefix starts with
        ``flatpak``, not the executable, and the folder that names is inside
        the sandbox.
        """
        extra_flags = list(getattr(self.config_manager, "get_retroarch_extra_flags", lambda: [])() or [])
        user_cfg = self._user_retroarch_cfg(launch_prefix, extra_flags)
        value = self._user_cfg_values(user_cfg).get(key, "")
        if not value or value == "default":
            return user_cfg, None
        if value.startswith(":") and launch_prefix:
            if RETROARCH_FLATPAK_ID in launch_prefix:
                return user_cfg, None
            return user_cfg, Path(launch_prefix[0]).parent / value[1:].lstrip("/\\")
        return user_cfg, Path(value).expanduser()

    def _write_core_options(
        self, console, core_filename, runtime_dir, timestamp, extra=None, launch_prefix=None,
        rom_path=None, bench=None,
    ):
        """This launch's core-options file, or ``None`` when there is nothing to say.

        Written only when the user actually chose something, or OpenEmux sets
        an option itself (``core_options.fixed_options``: Flycast's per-game
        memory card, issue 1213; ``extra``: what this launch needs, the
        GameCube IPL, issue 1163; ``core_options.launch_defaults``: the DS
        and 3DS touchscreen, issues 1306 and 1392): pointing RetroArch at our file replaces the
        one it would have read, and doing that for a console nobody configured
        would quietly drop whatever they set inside RetroArch itself. What
        they set there is carried over anyway -- ours go on top of it, not
        instead of it.

        RetroArch saves the options to our file, not to its own ``.opt``:
        ``last_core_options`` says what was written, so the end of the game
        can keep what the user changed in RetroArch's menu (issue 1434).

        ``rom_path`` adds the game's own Graphics values over the console's
        (issue 1530); ``bench`` (a ``graphics_bench.BenchLaunch``) puts the
        candidate being measured over both.
        """
        self.last_core_options = None
        if not core_filename:
            return None
        store = getattr(self.config_manager, "core_options", None)
        chosen = (
            store.effective(rom_path, resolve_system_id(console), core_filename)
            if store is not None else {}
        )
        # The user's choices in OpenEmux, which a change made in RetroArch
        # for this game wins over; and OpenEmux's own, which nothing does.
        users = core_options.expand(core_filename, chosen, console) if rom_path and bench is None else {}
        pinned = {
            **(bench.options if bench is not None else {}),
            **core_options.fixed_options(core_filename, console),
            **(extra or {}),
        }
        chosen = {**chosen, **pinned}
        # The game's own changes made in RetroArch (issue 1567); never in a
        # measuring run.
        layer = self._user_layer(rom_path, retroarch_user_layer.CORE_OPTIONS) if bench is None else {}
        if not chosen and not layer and not core_options.has_launch_defaults(core_filename, console):
            return None
        opt_path, inherited = self._core_options_file(core_filename, launch_prefix)
        # OpenEmux's own: written again on every launch, whatever the game
        # left in the file.
        owned = core_options.expand(core_filename, chosen, console)
        pinned_keys = set(core_options.expand(core_filename, pinned, console))
        layer = {key: value for key, value in layer.items() if key not in pinned_keys}
        # The DS touchscreen under the pointer, unless the user chose another
        # mode inside RetroArch (issue 1306).
        defaults = core_options.launch_defaults(core_filename, console, inherited)
        without_layer = {**inherited, **defaults, **owned}
        chosen = {**defaults, **owned, **layer}
        if not chosen:
            return None
        path = runtime_dir / f"coreopts_{resolve_system_id(console).lower()}_{timestamp}.cfg"
        try:
            path.write_text(
                core_options.render_options_file(chosen, inherited), encoding="utf-8"
            )
        except OSError as exc:
            logger.warning("core options: cannot write %s: %s", path, exc)
            return None
        logger.info(
            "core options written: console=%s core=%s count=%d path=%s",
            console, core_filename, len(chosen), path,
        )
        user_keys = (set(users) | set(layer)) - pinned_keys
        self.last_core_options = core_options.LaunchOptionsFile(
            str(path), {**inherited, **chosen}, owned, opt_path,
            user_keys=user_keys,
            baseline={key: without_layer[key] for key in user_keys if key in without_layer},
            rom_path=rom_path,
            console=resolve_system_id(console),
        )
        return str(path)

    def _inherited_core_options(self, core_filename, launch_prefix=None):
        """What the user already configured for this core inside RetroArch.

        RetroArch files those per core under ``<options folder>/<Core
        Name>/<Core Name>.opt``, the folder being the launched RetroArch's own
        (``_retroarch_options_dir``: the Flatpak's, ``$XDG_CONFIG_HOME``'s,
        the one ``rgui_config_directory`` names; issue 1317). The display
        name is its own lookup -- but every
        option a core owns is prefixed with the core's own name, so the file
        can be recognised by its contents instead.

        Only that per-core file counts. The same folder also holds per-game
        and per-folder overrides (``Gambatte/Alleyway.opt``), and since
        ``global_core_options`` makes RetroArch read the file we write, one
        game's override taken as the base would reach every game.
        """
        return self._core_options_file(core_filename, launch_prefix)[1]

    def _core_options_file(self, core_filename, launch_prefix=None):
        """The core's own ``.opt`` and what it says, as ``(path, values)``.

        Found as ``_inherited_core_options`` describes. With none there yet,
        the path is where RetroArch would put it, for a core whose folder is
        known (``core_options.OPTIONS_FOLDERS``), and ``None`` for any other:
        the folder is the core's display name, which only the file found
        tells. Also ``None`` when RetroArch's options folder does not exist,
        or when it or the core's file is there but cannot be read: the end of
        the game must not write the core's defaults over the user's own.
        """
        prefix = core_options.option_prefix(core_filename)
        if not prefix:
            return None, {}
        config_root = self._retroarch_options_dir(launch_prefix)
        if not config_root.is_dir():
            return None, {}
        # A core whose keys a sibling core shares is found by its folder
        # (``core_options.OPTIONS_FOLDERS``, issue 1306).
        folder = core_options.options_folder(core_filename)
        fallback = config_root / folder / f"{folder}.opt" if folder is not None else None
        try:
            candidates = sorted(config_root.glob("*/*.opt"))
        except OSError:
            # Nothing read, so nothing to write back over: a file that is
            # there would get the core's defaults in place of the user's.
            return None, {}
        for candidate in candidates:
            if candidate.stem != candidate.parent.name:
                continue
            if folder is not None and candidate.parent.name != folder:
                continue
            try:
                values = core_options.read_options_file(candidate)
            except ValueError as exc:  # not UTF-8: neither read nor rewritten
                logger.warning("core options: cannot read %s: %s", candidate, exc)
                continue
            # A known folder is the core's file whatever it holds: dolphin's
            # prefix is its one option's whole key, which an older build's
            # file does not have (issue 1513).
            if folder is not None or any(key.startswith(prefix) for key in values):
                return candidate, values
        if fallback is not None and fallback.exists():
            # There, but unreadable: the same as a folder that cannot be
            # listed, it is not a file the end of the game may rewrite.
            return None, {}
        return fallback, {}

    def launch_process(
        self, rom_path, console, state_slot=None, network_cmd_port=None,
        force_extract=False, resume=True,
        check_bios=True, netplay=None, patch=None, entry=None, bench=None,
    ):
        """Start the game, or say why it could not start.

        ``bench`` (a ``graphics_bench.BenchLaunch``) is one measuring run of
        "Find the best settings" (issue 1530): its options over the game's,
        its overrides, ``--max-frames``, and every file the launch writes
        listed in ``bench.files`` for the test to remove.

        ``patch`` is a ROM patch's ``rom["patch"]`` (issue 1169): ``rom_path``
        is then the patch file, and its base ROM is what RetroArch plays.

        ``check_bios=False`` is "Launch anyway" (issue 904): the UI already
        told the user which system files are missing and they chose to let
        RetroArch try without them.

        Everything before the ``Popen`` writes to disk -- the states dir, the
        runtime dir, the ``--appendconfig`` override, an input profile being
        normalised on load -- and none of it used to be guarded. A full disk or
        a read-only home raised out of here into the GTK click handler, where
        PyGObject prints a traceback and swallows it: the button simply did
        nothing, with no toast (issue #226). Every failure has to come back as
        a message, because a message is the only thing the caller can show.
        """
        try:
            return self._launch_process(
                rom_path, console, state_slot, network_cmd_port, force_extract, resume,
                check_bios=check_bios, netplay=netplay, patch=patch, entry=entry, bench=bench,
            )
        except Exception as exc:
            logger.exception("retroarch launch failed before starting the process")
            return None, f"Could not start the game: {exc}"

    def _launch_process(
        self, rom_path, console, state_slot=None, network_cmd_port=None,
        force_extract=False, resume=True,
        check_bios=True, netplay=None, patch=None, entry=None, bench=None,
    ):
        """``netplay`` is one side of a two-player session (issue 1075): the
        session's core, settings and bar, and RetroArch's host/connect flags.

        ``entry`` (an :class:`EntryLaunch`) starts the game in a save state,
        loaded by RetroArch before the first frame (issue 1215)."""
        # This launch's alone, even one that fails before writing it (issue 1530).
        self.last_auto_state = None
        system_id = resolve_system_id(console)
        launch_prefix, prefix_error = self._launch_prefix(force_extract=force_extract)
        if prefix_error:
            return None, prefix_error

        if netplay is not None:
            # Both players run the host's core, whatever this game is set to.
            core_path = self._resolve_core_name(netplay.core_filename)
            if not core_path:
                return None, f"The core {netplay.core_filename} is not installed."
        elif entry is not None and entry.core_filename:
            # A starting point made with another core, which the user chose
            # to play it with this once (issue 1215).
            core_path = self._resolve_core_name(entry.core_filename)
            if not core_path:
                return None, f"The core {entry.core_filename} is not installed."
        else:
            core_path = self._find_core_path(system_id, rom_path=rom_path)
        if not core_path:
            candidates = ", ".join(DEFAULT_CORE_CANDIDATES.get(system_id, []))
            message = (
                f"No RetroArch core found for {system_id}. "
                f"Tried common core dirs and these core names: {candidates}."
            )
            if MACHINE == "x86_64":
                message += " Configure runtime.retroarch.cores in config.yaml."
            else:
                # The buildbot builds 153 cores for aarch64 against 217 for
                # x86_64, so on ARM "not installed" and "does not exist" look
                # identical from here -- and telling somebody to configure a
                # core that was never built for their machine sends them
                # looking for a file they cannot get (issue #119).
                message += (
                    f" The libretro buildbot builds fewer cores for {MACHINE}"
                    " than for x86_64, so this console may have none at all."
                    " Settings \u2192 Cores lists what is installed."
                )
            return None, message
        core_filename = Path(core_path).name
        self.last_core_path = core_path
        missing_bios = (
            find_missing_required_for_core(self.config_manager, system_id, core_filename)
            if check_bios
            else []
        )
        if missing_bios:
            bios_dir = self.config_manager.get_console_bios_dir(system_id)
            missing_str = ", ".join(missing_bios)
            return None, (
                f"Missing required BIOS for {system_id} ({core_filename}): {missing_str}. "
                f"Place BIOS files in: {bios_dir}"
            )

        content_path, patch_args, patch_save_dir = rom_path, [], None
        if patch is not None:
            try:
                plan = rom_patches.plan_launch(
                    rom_path, patch.get("base"), core_path,
                    self.config_manager.get_runtime_dir(),
                    get_supported_extensions(system_id),
                )
            except rom_patches.PatchError as exc:
                logger.info("patched launch refused: rom=%s reason=%s detail=%s", rom_path, exc.key, exc)
                return None, exc.key
            content_path, patch_args, patch_save_dir = str(plan.content), plan.args, plan.save_dir
        elif rom_patches.BLOCK_SAME_NAME_PATCH:
            # The ROM itself, never a same-name patch beside it: that one has
            # an entry of its own (issue 1169).
            patch_args = ["--no-patch"]

        shader_id = "disabled"
        if hasattr(self.config_manager, "get_shader_for_rom"):
            # Per-ROM override wins, falling back to the console setting.
            shader_id = normalize_shader_id(self.config_manager.get_shader_for_rom(rom_path, system_id))
        elif hasattr(self.config_manager, "get_shader_for_console"):
            shader_id = normalize_shader_id(self.config_manager.get_shader_for_console(system_id))
        # The driver decides which preset format is loadable at all, so it is
        # resolved before the preset and not after (issue #366) -- and it is
        # the driver the *core* will end up on, which for a GPU core is not
        # always the configured one (issue #471).
        configured_driver = effective_video_driver(self._video_driver_setting())
        hw_memory = hw_driver.HwDriverMemory(self.config_manager.get_runtime_dir())
        core_driver = hw_driver.predicted_driver(core_path, hw_memory)
        video_driver = core_driver or configured_driver
        if core_driver and core_driver != configured_driver:
            logger.info(
                "video driver: %s asks for %s; starting there instead of %s",
                core_filename, core_driver, configured_driver,
            )
        shader_path = self.shader_catalog.resolve_shader_path(
            shader_id, video_driver=video_driver
        )
        self.last_shader_notice = self._shader_notice(
            shader_id, shader_path, video_driver
        )
        # The bar needs the bottom of the screen kept clear while it is shown,
        # and given back to the game when it is hidden: a pair of presets,
        # with and without the margin pass, after the console's own shader if
        # it has one (issue #469).
        # The console's own preset is kept apart: it is what the launch log
        # reports, since the pair below is always there.
        console_preset = shader_path
        # RetroArch reads the bar from a copy beside the --appendconfig file,
        # not from the package, which a RetroArch Flatpak cannot see (#482).
        overlay_dir = overlay_bar.stage_assets(self.config_manager.get_runtime_dir())
        # Our RetroArch keeps the bar's strip clear itself, through the
        # viewport the pointer is mapped to: no margin pass, and no console
        # left out of it (issue 1557).
        reserve = self._reserves_viewport(launch_prefix)
        shader_path, shader_dir = overlay_bar.prepare_shaders(
            console_preset,
            video_driver,
            self.config_manager.get_runtime_dir(),
            overlay_dir,
            # A touchscreen needs the picture where the pointer maps to it,
            # which the margin pass breaks.
            keep_strip=overlay_bar.keeps_strip(system_id) and not reserve,
        )
        overlay_cfg = self._bezel_overlay(system_id, overlay_dir, shader_dir, reserve=reserve)
        if netplay is not None:
            overlay_cfg = self._netplay_overlay(overlay_dir, overlay_cfg, netplay) or overlay_cfg

        extra_flags = list(self.config_manager.get_retroarch_extra_flags())
        capture_base = self._capture_base(system_id, launch_prefix, extra_flags, rom_path, netplay, bench)
        cmd = [*launch_prefix]
        if capture_base is not None:
            cmd.extend(["-c", str(capture_base[0])])
        cmd.extend(["-L", core_path])
        runtime_override = self._write_runtime_override(
            system_id,
            core_filename=core_filename,
            shader_path=shader_path,
            shader_enabled=bool(shader_path),
            state_slot=state_slot,
            network_cmd_port=network_cmd_port,
            shader_dir=shader_dir,
            video_driver=video_driver if video_driver != configured_driver else None,
            overlay_dir=overlay_dir,
            overlay_cfg=overlay_cfg,
            resume=resume,
            rom_path=rom_path,
            netplay=netplay,
            launch_prefix=launch_prefix,
            patch_save_dir=patch_save_dir,
            entry=entry,
            bench=bench,
            capture=capture_base is not None,
        )
        config_capture = (
            self._config_capture(capture_base, rom_path, system_id) if capture_base is not None else None
        )
        cmd.extend(["--appendconfig", runtime_override])
        cmd.extend(patch_args)
        if shader_path:
            cmd.extend(["--set-shader", shader_path])
        elif self.last_shader_notice:
            # A warning, not an info line: a console configured with a shader
            # that launches without one is a failure the user can see on screen
            # and could not previously see anywhere else (issue #366).
            logger.warning(
                "no shader preset for this video driver, running without one: "
                "console=%s shader=%s video_driver=%s",
                system_id,
                shader_id,
                video_driver,
            )
        if "--verbose" not in extra_flags and "-v" not in extra_flags:
            extra_flags.append("--verbose")
        cmd.extend(extra_flags)
        if netplay is not None:
            cmd.extend(netplay.cli_args())
        if entry is not None and entry.uses_entry_slot:
            cmd.extend(["--entryslot", str(int(entry.slot))])
        if bench is not None:
            cmd.extend(bench.cli_args())
        cmd.append(content_path)

        log_handle = None
        try:
            runtime_dir = self.config_manager.get_runtime_dir()
            runtime_dir.mkdir(parents=True, exist_ok=True)
            timestamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
            log_path = runtime_dir / f"retroarch_{resolve_system_id(console).lower()}_{timestamp}.log"
            cmd_path = runtime_dir / f"retroarch_{resolve_system_id(console).lower()}_{timestamp}.cmd"
            if bench is not None:
                bench.files.extend([cmd_path, log_path])
                bench.log_path = log_path
            cmd_path.write_text(" ".join(cmd), encoding="utf-8", errors=PATH_ERRORS)
            log_handle = open(log_path, "w", encoding="utf-8")
            # One line of ours above RetroArch's own, naming the driver and
            # what was resolved for it. Issue #366 was diagnosed from a launch
            # log with no shader line in it at all -- not a load, not a
            # failure, nothing -- so "what did OpenEmux ask for" was the one
            # question the log could not answer. Now it can.
            log_handle.write(
                self._log_header(system_id, video_driver, shader_id, console_preset)
            )
            log_handle.write(self._input_override_note(launch_prefix, extra_flags))
            log_handle.flush()
            # The session's environment, not this process's. Running from an
            # AppImage, everything started under $APPDIR -- and the vendored
            # RetroArch is -- is handed the bundle's loader path, LD_PRELOAD,
            # PYTHONHOME and GTK/GI/pixbuf caches, so RetroArch resolved its
            # libraries against the stack bundled for a GTK4 app rather than
            # its own (issue #249). Outside an AppImage this is a plain copy.
            # LD_LIBRARY_PATH outranks RUNPATH, and RUNPATH is how the vendored
            # tree finds its own 56 libraries, so dropping it is what keeps the
            # unwrapped RetroArch loading its own (issue #328).
            env = host_env(os.environ)
            # On a Wayland session RetroArch would pick its native wayland
            # driver. With no Wayland socket it can connect to, it falls back
            # to X11 and lands on XWayland, where the window manager draws the
            # title bar and the bar's clicks and the window title work the way
            # they were validated (issues #469, #1398).
            if x11_display_available(env):
                env = x11_only_env(env)
            proc = subprocess.Popen(
                cmd,
                cwd=os.getcwd(),
                env=env,
                # The command channel, where RetroArch has one on stdin: a
                # pipe only this process holds the other end of, instead of a
                # UDP port the whole network can reach (see retroarch_command).
                # AppImage runtimes, `flatpak run` and flatpak-spawn all pass
                # it through to RetroArch.
                stdin=subprocess.PIPE if uses_stdin_channel() else None,
                stdout=log_handle,
                stderr=subprocess.STDOUT,
                # CREATE_NO_WINDOW on Windows, nothing on Linux: without it a
                # console window flashes up behind the game on every launch.
                **popen_kwargs(),
            )
            # Keep a reference attached to process object to avoid GC closing the file descriptor too early.
            proc._openemux_log_handle = log_handle
            proc._openemux_log_path = str(log_path)
            # Which core ran, so the end of the game can record the video
            # driver it made RetroArch switch to (hw_driver).
            proc._openemux_core_path = core_path
            # The options file RetroArch saves to, so the end of the game can
            # keep what the user changed in it (issue 1434).
            proc._openemux_core_options = self.last_core_options
            # Whether a quit saves the game to carry it across a relaunch, and
            # whose automatic state is set aside meanwhile (issue 1530).
            proc._openemux_auto_state = self.last_auto_state
            # ...and the copy of retroarch.cfg it saves into (issue 1567).
            proc._openemux_config_capture = config_capture
            logger.info(
                "retroarch launch started: console=%s core=%s rom=%s log=%s cmd_file=%s",
                system_id,
                core_filename,
                rom_path,
                log_path,
                cmd_path,
            )
            return proc, None
        except Exception as exc:
            # Popen raising (the binary vanished, ENOEXEC) left this handle
            # open: one leaked descriptor per failed launch.
            if log_handle is not None:
                try:
                    log_handle.close()
                except Exception:
                    pass
            logger.warning("retroarch launch failed: error=%s", exc)
            return None, f"Failed to launch RetroArch: {exc}"

    # -- stopping a launched game ------------------------------------------
    # Two steps a caller escalates through (see RuntimeManager.stop_active),
    # here rather than there because what a signal actually reaches depends on
    # how the process was launched, which is this module's business.
    def terminate_process(self, proc):
        """SIGTERM the launched process; True when the signal went out.

        On Windows ``terminate()`` is ``TerminateProcess``, which is immediate
        and gives RetroArch no chance to flush a battery save -- there is no
        SIGTERM to deliver. That is survivable because this is not the first
        thing tried: ``RuntimeManager.stop_active`` sends the ``QUIT``
        command first (the runtime override opens the command channel, UDP on
        Windows), which exits RetroArch cleanly with saves written. This stays
        the escalation for a game that ignored it.
        """
        try:
            proc.terminate()
            return True
        except Exception as exc:  # noqa: BLE001 - a dead process must not raise
            logger.warning("failed to terminate RetroArch: %s", exc)
            return False

    def kill_process(self, proc):
        """Last resort, for a game that ignored both QUIT and SIGTERM.

        The handle is RetroArch itself on every package, the Flatpak
        included since it runs RetroArch in its own sandbox (issue 1558).
        """
        try:
            proc.kill()
            return True
        except Exception as exc:  # noqa: BLE001 - a dead process must not raise
            logger.warning("failed to kill RetroArch: %s", exc)
            return False
