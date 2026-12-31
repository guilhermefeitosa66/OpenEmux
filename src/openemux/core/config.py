import copy
import logging
import os
import re
import shlex
import shutil
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

from openemux.i18n import detect_system_locale, normalize_locale
from openemux.core import achievements_order, bezels, wallpapers
from openemux.core.atomic_write import atomic_write_text
from openemux.core.platform import (
    BUILDBOT_ARCH,
    BUILDBOT_OS,
    BUILDBOT_TREES,
    LEGACY_VENDORED_RETROARCH,
    VENDORED_RETROARCH,
)
from openemux.core.state_recovery import quarantine_state_file
from openemux.core.library_view import (
    DEFAULT_SORT_ORDER,
    DEFAULT_VIEW_MODE,
    VIEW_MODES,
    DEFAULT_ZOOM,
    DISPLAY_KEYS,
    normalize_display_value,
    normalize_sort_order,
    normalize_table_art,
    DEFAULT_TABLE_COLUMNS,
    normalize_table_columns,
    normalize_table_widths,
    normalize_view_mode,
    normalize_zoom,
    renders_cartridge,
    resolve_display_settings,
    view_mode_from_legacy,
)
from openemux.core.input_profiles import InputProfileManager
from openemux.core.paths import (
    default_config_dir,
    default_roms_path,
    from_stored_path,
    store_path,
    to_stored_path,
)
from openemux.core.console_order import normalize_console_order
from openemux.core.metadata_sources import SOURCE_SCREENSCRAPER, normalize_metadata_sources
from openemux.core.cores import CoreConfigStore
from openemux.core.cartridge_colors import CartridgeColorStore
from openemux.core.cheats import CheatStore
from openemux.core.core_options import CoreOptionsStore
from openemux.core.retroarch_user_layer import UserLayerStore
from openemux.core.dreamcast_vmu import VmuCardStore
from openemux.core.retroachievements import AchievementsStore
from openemux.core.retroarch_log import clamp_volume_db
from openemux.core.session_store import SessionStore
from openemux.core.shaders import ShaderConfigStore
from openemux.core import library_layout
from openemux.core.library_match import WaitingGames
from openemux.core.systems import LEGACY_ID_MAP, SYSTEM_IDS, resolve_system_id
from openemux.core.custom_themes import ThemeStore
from openemux.core.theme import (
    DEFAULT_THEME, NEW_INSTALL_THEMES, SLOTS, THEME_DARK, THEME_LIGHT, THEME_SYSTEM, normalize_slot,
    normalize_theme,
)
from openemux.core.pause_trigger import normalize_mode as normalize_pause_trigger
from openemux.core.update_checker import (
    DEFAULT_API_URL as DEFAULT_UPDATE_API_URL,
    DEFAULT_DOWNLOAD_URL as DEFAULT_UPDATE_DOWNLOAD_URL,
    DEFAULT_TIMEOUT as DEFAULT_UPDATE_TIMEOUT,
)

logger = logging.getLogger(__name__)


def _utc_stamp():
    """An ISO-8601 UTC timestamp ending in ``Z``.

    ``datetime.utcnow()`` returned a naive value that the callers labelled UTC
    by appending the ``Z`` themselves; it is deprecated since Python 3.12 --
    the version CI runs and the one Ubuntu 24.04 and Fedora 40 ship -- and is
    slated for removal (issue #235). The string is byte-for-byte what the old
    call produced, so timestamps already written to config.yaml keep parsing.
    """
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _try_mkdir(directory, failures):
    """Create ``directory``; record it in ``failures`` if that is not possible.

    The library layout is 93 directories on a path the user chooses, which
    can be a read-only mount, a full disk, or a drive that went away. None of
    that is a reason for the app to stop (issue #234).
    """
    try:
        directory.mkdir(parents=True, exist_ok=True)
        return True
    except OSError as exc:
        logger.warning("directory not created: path=%s error=%s", directory, exc)
        failures.append(directory)
        return False

# Private app data lives under ~/.openemux; the ROM library under ~/games/roms
# (both inside the folder of a portable Windows install, issue #766).
# Derived from paths.store_path, which is the one place that knows where the
# config directory is -- see the note there (issue #239).
DEFAULT_CONFIG_DIR = default_config_dir()
DEFAULT_CONFIG_FILE = store_path("config")
DEFAULT_ROMS_PATH = default_roms_path()
DEFAULT_PLAYLISTS_DIR = store_path("playlists")
DEFAULT_INPUT_DIR = store_path("input")
DEFAULT_RUNTIME_DIR = store_path("runtime")
# Save states live under OpenEmux's own tree (issue #73), one directory per
# console, so the app can list and manage them instead of RetroArch's default.
DEFAULT_STATES_DIR = store_path("states")
MIGRATION_VERSION = 2

# The buildbot serves cores per platform *and* per architecture: .so under
# nightly/linux/x86_64, .dll under nightly/windows/x86_64, and a smaller set of
# .so under nightly/linux/aarch64. One constant rather than the three copies of
# this literal that used to live in DEFAULT_CONFIG, the migration and the
# getter -- three copies of a platform-dependent value is three chances to fix
# only two of them. The info/shader URLs below are platform-neutral.
BUILDBOT_CORES_URL = "https://buildbot.libretro.com/nightly/{os}/{arch}/latest/"

DEFAULT_CORES_BASE_URL = BUILDBOT_CORES_URL.format(os=BUILDBOT_OS, arch=BUILDBOT_ARCH)

#: Every buildbot cores URL this project has ever written as a default. A
#: stored URL that is one of these was not chosen by anybody -- it is the
#: default of whatever machine wrote the config -- so it may be corrected to
#: this machine's. Anything else is the user's own and is left alone.
KNOWN_CORES_BASE_URLS = frozenset(
    BUILDBOT_CORES_URL.format(os=os_name, arch=arch)
    for os_name, arch in BUILDBOT_TREES
)


def migrate_cores_base_url(stored):
    """Point a config at this machine's cores, or leave it alone.

    A library copied from an x86_64 desktop to a Pi -- or a config written
    before OpenEmux knew about ARM at all -- names the x86_64 tree, and cores
    from it download perfectly and then fail to load, with nothing in the UI to
    say why (issue #119). The same applies in reverse, and between Linux and
    Windows.

    Only a URL this project itself would have written is replaced. A user who
    pointed the updater at their own mirror keeps it: that is a choice, and
    silently overwriting it would be the worse bug.
    """
    if not stored:
        return DEFAULT_CORES_BASE_URL
    if stored in KNOWN_CORES_BASE_URLS and stored != DEFAULT_CORES_BASE_URL:
        return DEFAULT_CORES_BASE_URL
    return stored


def migrate_retroarch_binary(stored):
    """Point a config at the vendored RetroArch as it is shipped now.

    Every install created before issue #328 has ``runtime.retroarch.binary``
    naming the vendored *AppImage*, which the update replaces with the portable
    tree it always contained. The file is gone after the update -- removed by
    dpkg/rpm, or by the pull in a checkout -- so a config still naming it
    resolves to nothing and every launch falls through to a distribution
    RetroArch or to the error, on a machine that has a perfectly good one
    bundled.

    Only a path this project itself would have written is replaced, and only
    the relative one it wrote: a user who pointed the setting at an AppImage of
    their own keeps it, and keeps the ``--appimage-extract-and-run`` handling
    that goes with it.
    """
    if not stored:
        return VENDORED_RETROARCH
    if stored in LEGACY_VENDORED_RETROARCH:
        return VENDORED_RETROARCH
    return stored


#: Everything the RetroArch buildbot updater needs, in one place.
#:
#: These URLs and timeouts used to be spelled out three times over -- in
#: DEFAULT_CONFIG, in the setdefault calls of _migrate_runtime_config, and in
#: the fallbacks of get_retroarch_updater_settings. Changing a URL meant
#: changing it in triplicate, or the copies drifted apart in silence
#: (issue #239).
#:
#: ``enabled`` is on everywhere, the Flatpak included since it bundles its own
#: RetroArch (issue 1558; before that a fresh Flatpak config turned it off,
#: and the Flatpak migration turns it on once, see first_boot). A config that
#: predates the key is read as on -- which is what it was.
#:
#: ``parallel_downloads`` ships at the ceiling the updater allows itself,
#: ``MAX_PARALLEL_DOWNLOADS``. It sat at 4 while the cap was already 8, so
#: every first boot spent twice as long as the code was willing to go: the
#: full 238-artifact sweep measured 110.0 s at four workers and 44.4 s at
#: eight, for the same bytes and the same requests (issue #442). Four is not a
#: politeness the buildbot asked for -- the cap is where that judgement lives,
#: and it has not moved.
UPDATER_DEFAULTS = {
    "mode": "buildbot_all_cores",
    "enabled": True,
    "core_dir": None,
    "cores_base_url": DEFAULT_CORES_BASE_URL,
    "core_info_base_url": "https://buildbot.libretro.com/assets/frontend/info.zip",
    "shader_glsl_url": "https://buildbot.libretro.com/assets/frontend/shaders_glsl.zip",
    "shader_slang_url": "https://buildbot.libretro.com/assets/frontend/shaders_slang.zip",
    # RetroArch's fonts and icons; only the subset the notifications and the
    # menus read is kept (issue 1108).
    "assets_url": "https://buildbot.libretro.com/assets/frontend/assets.zip",
    # The system files a core reads from RetroArch's system folder, one zip
    # per folder ("{name}" is the folder: PPSSPP), placed at launch (issue 1359).
    "system_pack_url": "https://buildbot.libretro.com/assets/system/{name}.zip",
    # libretro's cheat database, fetched only when the Cheats dialog's "Find
    # codes" page is asked to (issue 1214).
    "cheats_url": "https://buildbot.libretro.com/assets/frontend/cheats.zip",
    "request_timeout_sec": 30,
    "retries": 3,
    "parallel_downloads": 8,
    # The deferred sweep after the first boot fetches only the cores some
    # picker would list -- the curated ones and those whose .info names a
    # supported system (issue 908). The other ~200 the buildbot builds are
    # an opt-in, from Preferences.
    "download_all_cores": False,
}

# Bumped when a UI default changes in a way that should reach configs written
# before it. Only the switch to the new default is forced, once: whatever the
# user picks in Preferences afterwards sticks.
UI_SETTINGS_VERSION = 1

# Cover art source selection, the enum the provider list below replaced (issue
# #76). Still read to migrate a config that predates the list: "libretro", its
# default, meant libretro thumbnails only, with ScreenScraper off. A new config
# never goes through it (issue #455).
COVER_SOURCE_LIBRETRO = "libretro"
COVER_SOURCE_LIBRETRO_THEN_SCREENSCRAPER = "libretro_then_screenscraper"
COVER_SOURCE_SCREENSCRAPER = "screenscraper"
COVER_SOURCES = (
    COVER_SOURCE_LIBRETRO,
    COVER_SOURCE_LIBRETRO_THEN_SCREENSCRAPER,
    COVER_SOURCE_SCREENSCRAPER,
)
DEFAULT_COVER_SOURCE = COVER_SOURCE_LIBRETRO

COVER_ART_TYPE_BOXART = "boxart"
COVER_ART_TYPE_CARTRIDGE_LABEL = "cartridge_label"
COVER_ART_TYPES = (COVER_ART_TYPE_BOXART, COVER_ART_TYPE_CARTRIDGE_LABEL)
DEFAULT_COVER_ART_TYPE = COVER_ART_TYPE_BOXART

# Artwork providers as an ordered list (issue #76). Order is precedence: the
# topmost enabled provider serving a kind is tried first, the rest are
# fallbacks. What each provider *can* serve is fixed here; what it is *asked*
# to serve is the per-provider "kinds" selection in the config.
ARTWORK_PROVIDER_IDS = ("libretro", "screenscraper", "openemux")
ARTWORK_PROVIDER_KINDS_AVAILABLE = {
    "libretro": (COVER_ART_TYPE_BOXART,),
    "screenscraper": (COVER_ART_TYPE_BOXART, COVER_ART_TYPE_CARTRIDGE_LABEL),
    "openemux": (COVER_ART_TYPE_BOXART,),
}
# Fresh-install precedence: libretro first (no account, no quota),
# ScreenScraper second (matches by ROM hash and is the only source of
# cartridge labels, but quota'd), the project's own mirror closing the chain.
# All three on (issue #455). This is the list a *new* config starts from --
# see ConfigManager.create_default_config; a config that predates the
# provider list keeps the order its old cover_source enum meant.
DEFAULT_ARTWORK_PROVIDERS = [
    {"id": "libretro", "enabled": True, "kinds": [COVER_ART_TYPE_BOXART]},
    {
        "id": "screenscraper",
        "enabled": True,
        "kinds": [COVER_ART_TYPE_BOXART, COVER_ART_TYPE_CARTRIDGE_LABEL],
    },
    {"id": "openemux", "enabled": True, "kinds": [COVER_ART_TYPE_BOXART]},
]


def normalize_artwork_providers(value):
    """Coerce a stored provider list to a full, valid, ordered configuration.

    Configured order and enabled flags win; unknown ids are dropped;
    providers the config does not mention (a fresh id shipped in an update)
    are appended with their defaults, so a new provider shows up without a
    migration. ``kinds`` always equals the provider's capabilities: an
    enabled provider serves everything it can (per-kind opt-outs were dropped
    from the UI), so a stored partial selection must not silently linger.
    """
    defaults_by_id = {entry["id"]: entry for entry in DEFAULT_ARTWORK_PROVIDERS}
    normalized = []
    seen = set()
    for raw in value or []:
        if not isinstance(raw, dict):
            continue
        provider_id = raw.get("id")
        if provider_id not in defaults_by_id or provider_id in seen:
            continue
        normalized.append(
            {
                "id": provider_id,
                "enabled": bool(raw.get("enabled", True)),
                "kinds": list(ARTWORK_PROVIDER_KINDS_AVAILABLE[provider_id]),
            }
        )
        seen.add(provider_id)
    for entry in DEFAULT_ARTWORK_PROVIDERS:
        if entry["id"] not in seen:
            normalized.append({k: (list(v) if isinstance(v, list) else v) for k, v in entry.items()})
    return normalized


def migrate_cover_source_to_providers(cover_source, cover_art_type=None):
    """Derive the provider list an existing ``cover_source`` config meant.

    The old enum picked which sources ran and in what order: order/enabled
    carry over, the project mirror closes the chain exactly as it already
    did. Kinds are not migrated -- an enabled provider serves everything it
    can (``cover_art_type`` is accepted for the call site's sake and
    ignored).
    """
    source = normalize_cover_source(cover_source)

    libretro = {"id": "libretro", "enabled": True, "kinds": [COVER_ART_TYPE_BOXART]}
    screenscraper = {
        "id": "screenscraper",
        "enabled": source != COVER_SOURCE_LIBRETRO,
        "kinds": [COVER_ART_TYPE_BOXART, COVER_ART_TYPE_CARTRIDGE_LABEL],
    }
    openemux = {"id": "openemux", "enabled": True, "kinds": [COVER_ART_TYPE_BOXART]}

    if source == COVER_SOURCE_SCREENSCRAPER:
        libretro["enabled"] = False
        return [screenscraper, libretro, openemux]
    return [libretro, screenscraper, openemux]


def normalize_cover_source(value):
    return value if value in COVER_SOURCES else DEFAULT_COVER_SOURCE


def normalize_cover_art_type(value):
    return value if value in COVER_ART_TYPES else DEFAULT_COVER_ART_TYPE

#: The settings that hold a path. A portable Windows install writes the ones
#: inside its folder relative to it, so the folder can move to another drive
#: letter (issue #767); see ``paths.to_stored_path``. Everywhere else the
#: conversion is the identity and ``config.yaml`` reads as it always did.
PATH_SETTINGS = (
    ("roms_path",),
    ("library", "playlists_dir"),
    ("covers", "dir"),
    ("runtime", "retroarch", "updater", "core_dir"),
)


def _convert_path_settings(config, convert):
    """A deep copy of ``config`` with every :data:`PATH_SETTINGS` value converted.

    A missing section or an empty value is left as it is: the defaults fill
    the first in, and ``None`` is how ``core_dir`` says "the default".
    """
    converted = copy.deepcopy(config)
    for keys in PATH_SETTINGS:
        section = converted
        for key in keys[:-1]:
            section = section.get(key)
            if not isinstance(section, dict):
                break
        else:
            value = section.get(keys[-1])
            if isinstance(value, str) and value:
                section[keys[-1]] = convert(value)
    return converted


def stored_config(config):
    """``config`` the way ``config.yaml`` holds it."""
    return _convert_path_settings(config, to_stored_path)


def loaded_config(config):
    """``config`` read from ``config.yaml``, with every path absolute again."""
    return _convert_path_settings(config, from_stored_path)


#: Settings that belonged to the game window, dropped from a config on load:
#: the window that captured RetroArch's is gone, and so is its volume slider
#: -- the controls are RetroArch's own now (issue #469).
RETIRED_RUNTIME_KEYS = ("game_window", "master_volume_db")

#: What a RetroArch audio or video driver name looks like ("pulse", "d3d11",
#: "sdl2"...): it is written into the game's appendconfig, so nothing else.
RETROARCH_DRIVER_NAME = re.compile(r"^[a-z0-9_]{1,32}$")

DEFAULT_CONFIG = {
    # Placeholder only: until the user picks a language from the menu, the
    # locale is resolved from the desktop's on every load (see
    # _migrate_runtime_config). "locale_selected_by_user" is deliberately
    # absent, like "ui.version": _merge_defaults would stamp it on every config
    # it touches and the migration could no longer tell an older one apart.
    "locale": "en",
    "roms_path": str(DEFAULT_ROMS_PATH),
    "consoles": list(SYSTEM_IDS),
    "runtime": {
        "mode": "retroarch_wrapper",
        # RetroArch's UDP command channel (issue #69), on Windows only -- a
        # Linux launch talks to the game through its stdin and opens no port
        # (see retroarch_command). 0 picks a free port per launch, which is
        # the only way to be sure the commands reach *our* RetroArch and not a
        # standalone one the user is also running (issue #227). A non-zero
        # value pins the port.
        "network_cmd_port": 0,
        "console_backend": {system_id: "retroarch_wrapper" for system_id in SYSTEM_IDS},
        "retroarch": {
            "binary": VENDORED_RETROARCH,
            "extra_flags": [],
            # Which audio driver RetroArch is told to use (issue #176).
            # "auto" picks one the host actually offers, because the global
            # retroarch.cfg may name a driver the bundled build lacks --
            # which kills audio, and with it the clock RetroArch paces
            # emulation by. "inherit" restores the pre-#176 behaviour; any
            # other value is passed through for deliberate JACK/ALSA setups.
            "audio_driver": "auto",
            # Which video driver RetroArch is told to use (issue #366).
            # "auto" names d3d11 on Windows -- the driver RetroArch picks for
            # itself there -- and writes nothing on Linux, where the default is
            # gl. It matters because a shader preset belongs to a driver:
            # .glslp is gl-only and .slangp is for the Vulkan-era drivers, so a
            # backend picked without knowing the driver is a shader that never
            # loads and never says why. Any other value is passed through, for
            # a deliberate vulkan/glcore setup.
            "video_driver": "auto",
            "cores": {system_id: [] for system_id in SYSTEM_IDS},
            "updater": {
                **UPDATER_DEFAULTS,
                "enabled": True,
            },
        },
    },
    "controls": {
        "profiles": {system_id: {} for system_id in SYSTEM_IDS}
    },
    "ui": {
        # "version" is deliberately absent here: _merge_defaults would stamp it
        # on every config it touches and the one-time switch below would never
        # see an older one. The migration owns that key.
        "render_cartridge_overlay": True,
        "show_tips": True,
        "gamepad_navigation": True,
        # Light, dark, or whatever the desktop is doing (issue #198).
        "theme": DEFAULT_THEME,
        # What "System" shows while the desktop asks for light, and for dark.
        "theme_light": THEME_LIGHT,
        "theme_dark": THEME_DARK,
        # The user's own order for the console rows (issue #386). Empty means
        # the canonical order (systems.CONSOLE_ORDER, issue 1420).
        "console_order": [],
        # The in-game bar drawn over the game, see-through, instead of in a
        # strip of its own below it (issue #477).
        "translucent_game_bar": False,
        # Games open filling the screen instead of in a window (issue #505).
        "start_games_fullscreen": False,
        # A click on a game opens its details; off, it plays (issue 1072).
        "click_opens_details": True,
        # Saving Game details renames the file after the metadata (issue
        # 1086): the title, region and versions, No-Intro style.
        "rename_on_save": True,
        # The first session and RetroAchievements awards set a game's play
        # status when the user has not chosen one (issue 1171).
        "play_status_suggestions": True,
        # The couch layout: whether OpenEmux opens in it, and how big its
        # text is drawn, as a percentage of the design's.
        "big_picture": {"start": False, "text_size": 100},
        # Big Picture's own view mode and the in-game pause menu's gesture
        # (issue 957) live in the same mapping, read with their defaults.
    },
    # A picture beside 4:3 games on a wide window, per console (issue #507).
    # A console absent from console_overrides has none; custom_names keeps
    # the name of the file a custom image was copied from, for display.
    "bezels": {"console_overrides": {}, "custom_names": {}},
    # AI agents driving the app through openemux-mcp (issue 1031). Off until
    # the user turns it on in Settings > AI Agents: offline-first and private.
    "ai_agents": {"enabled": False},
    # Automatic save history (issue 1168): copies of each game's in-game save
    # after every session that changed it. On by default -- a lost save is
    # the worst thing that can happen to a player, and copies are small.
    "save_history": {"enabled": True},
    "updates": {
        "check_on_startup": True,
        "api_url": DEFAULT_UPDATE_API_URL,
        "download_url": DEFAULT_UPDATE_DOWNLOAD_URL,
        "timeout_seconds": DEFAULT_UPDATE_TIMEOUT,
    },
    "covers": {
        "providers": ["libretro_thumbnails"],
        "preferred_ext_order": ["png", "jpg", "webp"],
        "sync": {
            "provider": "libretro_thumbnails",
            "policy": "missing_only",
            "matching_mode": "normalized_region_priority",
            "region_priority": ["USA", "World", "Europe", "Japan"],
            "name_cleanup": True,
            # Cover source order. "libretro" (default) preserves the historical
            # behavior exactly; the ScreenScraper options are opt-in and need
            # the user's own credentials (see core/screenscraper.py).
            "cover_source": DEFAULT_COVER_SOURCE,
            "cover_art_type": DEFAULT_COVER_ART_TYPE,
            "screenscraper_user": "",
            "screenscraper_password": "",
            "screenscraper_devid": "",
            "screenscraper_devpassword": "",
        },
    },
    "library": {
        "playlists_dir": str(DEFAULT_PLAYLISTS_DIR),
        "auto_scan_on_first_open": True,
        # How an imported ROM gets into the library: a copy, or a symbolic
        # link to where it already lives (issue #298).
        "import_mode": "copy",
        "migration": {"version": 0},
    },
    "setup": {
        "bootstrap": {
            "version": 1,
            "status": "pending",
            "started_at": None,
            "finished_at": None,
            "completed_steps": [],
            "failed_step": None,
            "last_error": None,
            "retry_count": 0,
            "retry_requested": False,
        }
    },
}


#: Big Picture's "Text size": a percentage of the design's, in whole steps.
DEFAULT_BIG_PICTURE_TEXT_SIZE = 100
MIN_BIG_PICTURE_TEXT_SIZE = 80
MAX_BIG_PICTURE_TEXT_SIZE = 150
BIG_PICTURE_TEXT_SIZE_STEP = 10


def normalize_big_picture_view_mode(value):
    """Big Picture's view mode: one of the library's, cartridges by default."""
    return value if value in VIEW_MODES else DEFAULT_VIEW_MODE


def normalize_big_picture_text_size(value):
    """A stored text size back into its range, rounded to a step."""
    try:
        size = float(value)
    except (TypeError, ValueError):
        return DEFAULT_BIG_PICTURE_TEXT_SIZE
    size = max(MIN_BIG_PICTURE_TEXT_SIZE, min(MAX_BIG_PICTURE_TEXT_SIZE, size))
    return int(round(size / BIG_PICTURE_TEXT_SIZE_STEP) * BIG_PICTURE_TEXT_SIZE_STEP)


def _merge_defaults(defaults, data):
    # Deep copy, not dict(): a shallow copy hands out the very dicts and lists
    # inside DEFAULT_CONFIG, so writing to the loaded config (a migration
    # stamping a version, a setter) would edit the defaults for the whole
    # process and leak into every config built afterwards.
    merged = copy.deepcopy(defaults)
    for key, value in (data or {}).items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge_defaults(merged[key], value)
        else:
            merged[key] = value
    return merged


def _mapping(value):
    """``value`` when it is a dict, otherwise an empty one."""
    return value if isinstance(value, dict) else {}


#: How often, and how far apart, a read that Windows refuses is tried again.
#: Only there: elsewhere a denied read is a real permission problem.
_RETRY_DENIED_READ = os.name == "nt"
_READ_ATTEMPTS = 10
_READ_RETRY_DELAY = 0.05


def _read_config_text(path):
    """The text of ``path``, waiting out a writer that is swapping it.

    On Windows, opening a file while another handle replaces it with
    ``os.replace`` is a sharing violation (``PermissionError``), not a
    partial file: the swap is atomic and the next open sees the whole new
    config. Quarantining the file over it would set a healthy config aside
    and start from the defaults, so the read is tried again for a moment
    first (issue 1092). A denial that outlasts that is treated as before.
    """
    attempts = _READ_ATTEMPTS if _RETRY_DENIED_READ else 1
    for attempt in range(attempts):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return f.read()
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(_READ_RETRY_DELAY)


def normalize_background_strength(value):
    """A background-picture strength as a whole percent, 0-100; 100 when unreadable.

    100 is the picture as the theme sets it; less fades it further toward the
    area's color (``theming``), never past what the theme allows.
    """
    try:
        value = float(value)
    except (TypeError, ValueError):
        return 100
    if value != value:  # NaN
        return 100
    return int(round(min(100.0, max(0.0, value))))


class ConfigManager:
    def __init__(self, config_file=DEFAULT_CONFIG_FILE):
        self.config_file = Path(config_file)
        # Every store sits beside config.yaml, wherever that is. They used to
        # default to ~/.openemux independently of it, so a ConfigManager
        # pointed elsewhere -- as every test points it -- still read and wrote
        # input profiles, shaders, per-ROM cores, cartridge colours and play
        # history under the user's real home (issue #239).
        self.config_dir = self.config_file.parent
        # One writer at a time: save_config runs from the GTK main thread, the
        # volume-persist timer, the bootstrap worker and atexit (issue #208).
        self._save_lock = threading.RLock()
        # The debounced write (issue 905): a timer that saves on a worker
        # thread, and whether anything is waiting for it.
        self._save_timer = None
        self._save_pending = False
        self.input_profiles = InputProfileManager(self.store_path("input"))
        self.shaders = ShaderConfigStore(self.store_path("shaders"))
        self.cores = CoreConfigStore(self.store_path("cores"))
        self.cartridge_colors = CartridgeColorStore(self.store_path("cartridge_colors"))
        # Per-console core options (issue #296), beside the per-console core
        # and shader choices they sit next to in the UI.
        self.core_options = CoreOptionsStore(self.store_path("core_options"))
        # What the user changed inside RetroArch, per game (issue 1567).
        self.retroarch_user = UserLayerStore(self.store_path("retroarch_user"))
        self.core_options.on_choice = self.retroarch_user.drop_core_options
        # The RetroAchievements account (issue #300). Its own file, owner-only:
        # it holds a token, and config.yaml is not a credential store.
        self.achievements = AchievementsStore(self.store_path("achievements"))
        # Each game's cheats (issue 1042), applied by the launcher.
        self.cheats = CheatStore(self.store_path("cheats"), self.store_path("cheat_picks"))
        # Which memory card is each Dreamcast game's (issue 1213), learned
        # by the runtime around each session.
        self.vmu_cards = VmuCardStore(self.store_path("vmu_cards"))
        # The games of a restored backup whose files are not here yet
        # (issue 1461): the scan that finds one gives it its data.
        self.waiting_games = WaitingGames(self.store_path("library_restore") / "waiting.json")
        # Which view the library was left on (issue #383). Its own file: it is
        # rewritten on every navigation, and config.yaml holds the settings.
        self.session = SessionStore(self.store_path("session"))
        # The user's own themes (issue 1011): a folder each, read on demand.
        self.themes = ThemeStore(self.store_path("themes"))
        self.config = self.load_config()
        self._register_library_layout()

    def store_path(self, name):
        """The default path of one store, beside this manager's config file.

        ``name`` is a key of :data:`openemux.core.paths.STORE_FILENAMES`.
        """
        return store_path(name, config_dir=self.config_dir)

    def get_play_history_file(self):
        """Where the last-played timestamps live (issue #239).

        On the manager rather than as a module default, so a history opened
        against a throwaway config directory stays in it.
        """
        return self.store_path("play_history")

    def get_play_sessions_file(self):
        """Where the log of play sessions lives (issue 1457)."""
        return self.store_path("play_sessions")

    def get_game_metadata_file(self):
        """Where each game's metadata lives (issue 1023)."""
        return self.store_path("game_metadata")

    def load_config(self):
        """Read ``config.yaml``, keeping it if it cannot be read.

        A YAML syntax error or a file that parses to something that is not a
        mapping used to end in ``create_default_config()``, which writes the
        defaults straight over the broken file: the ROM path, the credentials,
        the locale and the per-console cores destroyed by the recovery rather
        than by whatever damaged the file. The unreadable file is set aside as
        ``config.yaml.broken-<timestamp>`` first, so it can still be opened
        and read back (issue #209).
        """
        if not self.config_file.exists():
            return self.create_default_config()

        try:
            raw = yaml.safe_load(_read_config_text(self.config_file)) or {}
            if not isinstance(raw, dict):
                # A scalar or a list: _merge_defaults would raise on it, and
                # there is nothing here to merge. Corrupt, not empty.
                raise ValueError(f"config.yaml is not a mapping: {type(raw).__name__}")
            config = _merge_defaults(DEFAULT_CONFIG, loaded_config(raw))
            config = self._migrate_runtime_config(config)
            # Compared in the form the file holds: a portable install keeps
            # relative paths on disk and absolute ones in memory, and comparing
            # those would rewrite the file on every start.
            if stored_config(config) != raw:
                self.save_config(config)
            return config
        except Exception as e:
            logger.error("config unreadable: %s", e)
            quarantine_state_file(self.config_file, e)
            return self.create_default_config()

    def create_default_config(self):
        config = _merge_defaults(DEFAULT_CONFIG, {})
        # Only here, not in DEFAULT_CONFIG: _merge_defaults would hand the
        # list to every existing config that lacks it, and a pre-1.9 config
        # must keep the order its cover_source enum meant. Without it, a new
        # config took that same migration path and came out with ScreenScraper
        # off, the enum's old default (issue #455).
        config["covers"]["sync"]["providers"] = copy.deepcopy(DEFAULT_ARTWORK_PROVIDERS)
        # The same for the theme (issue 1597): a new install starts on
        # OpenEmux, while an existing config lacking a key keeps meaning
        # System and plain Light and Dark, as it did when it was written.
        config["ui"].update(NEW_INSTALL_THEMES)
        config = self._migrate_runtime_config(config)
        self.save_config(config)
        return config

    def _migrate_runtime_config(self, config):
        runtime = config.get("runtime", {})
        runtime.setdefault("mode", "retroarch_wrapper")
        for key in RETIRED_RUNTIME_KEYS:
            runtime.pop(key, None)
        # 55355 is RetroArch's own default, which is exactly the port a
        # standalone RetroArch is already listening on -- both bind it and the
        # kernel decides which one hears us. Nobody chose that number, so it
        # migrates to "pick a free one per launch" (issue #227). A port the
        # user actually set is left alone.
        from openemux.core.retroarch_command import (
            AUTO_NETWORK_CMD_PORT,
            DEFAULT_NETWORK_CMD_PORT,
        )

        if runtime.get("network_cmd_port") == DEFAULT_NETWORK_CMD_PORT:
            runtime["network_cmd_port"] = AUTO_NETWORK_CMD_PORT
        runtime.setdefault("console_backend", {})
        runtime.setdefault("retroarch", {})
        # Not a setdefault: the key is present and names a file this version no
        # longer ships (issue #328).
        runtime["retroarch"]["binary"] = migrate_retroarch_binary(
            runtime["retroarch"].get("binary")
        )
        runtime["retroarch"].setdefault("extra_flags", [])
        runtime["retroarch"].setdefault("cores", {})
        updater = runtime["retroarch"].setdefault("updater", {})
        for key, value in UPDATER_DEFAULTS.items():
            updater.setdefault(key, value)
        # Not a setdefault: the key is present and wrong, naming another
        # architecture's cores (issue #119).
        updater["cores_base_url"] = migrate_cores_base_url(updater.get("cores_base_url"))

        migrated_backend = {}
        for key, mode in runtime.get("console_backend", {}).items():
            canonical = resolve_system_id(key)
            if canonical in SYSTEM_IDS:
                migrated_backend[canonical] = mode
        runtime["console_backend"] = migrated_backend

        migrated_cores = {}
        for key, hints in runtime["retroarch"].get("cores", {}).items():
            canonical = resolve_system_id(key)
            if canonical in SYSTEM_IDS:
                migrated_cores[canonical] = hints
        runtime["retroarch"]["cores"] = migrated_cores

        for system_id in SYSTEM_IDS:
            runtime["console_backend"].setdefault(system_id, "retroarch_wrapper")
            runtime["retroarch"]["cores"].setdefault(system_id, [])

        config["runtime"] = runtime

        controls = config.get("controls", {})
        controls.setdefault("profiles", {})
        migrated_profiles = {}
        for key, profile in controls["profiles"].items():
            canonical = resolve_system_id(key)
            if canonical in SYSTEM_IDS:
                migrated_profiles[canonical] = profile
        controls["profiles"] = migrated_profiles
        for system_id in SYSTEM_IDS:
            controls["profiles"].setdefault(system_id, {})
        config["controls"] = controls

        ui = config.get("ui", {})
        if int(ui.get("version", 0) or 0) < UI_SETTINGS_VERSION:
            # The cartridge look shipped off while it was beta and is the
            # default now, so a config written before that switches over once.
            ui["render_cartridge_overlay"] = True
            ui["version"] = UI_SETTINGS_VERSION
        ui.setdefault("render_cartridge_overlay", True)
        ui.setdefault("show_tips", True)
        ui.setdefault("gamepad_navigation", True)
        # The view mode supersedes the cartridge switch, which could only say
        # "cartridge or plain cover". A config written before it carries its
        # choice over. Like "version", the key is absent from DEFAULT_CONFIG so
        # _merge_defaults cannot stamp it and hide the older config.
        if "view_mode" not in ui:
            ui["view_mode"] = view_mode_from_legacy(ui["render_cartridge_overlay"])
        ui["view_mode"] = normalize_view_mode(ui["view_mode"])
        # Kept in step so anything still reading the old key sees the truth.
        ui["render_cartridge_overlay"] = renders_cartridge(ui["view_mode"])
        ui["zoom"] = normalize_zoom(ui.get("zoom", DEFAULT_ZOOM))
        ui["sort_order"] = normalize_sort_order(ui.get("sort_order", DEFAULT_SORT_ORDER))
        config["ui"] = ui

        updates = config.get("updates", {})
        updates.setdefault("check_on_startup", True)
        updates.setdefault("api_url", DEFAULT_UPDATE_API_URL)
        updates.setdefault("download_url", DEFAULT_UPDATE_DOWNLOAD_URL)
        updates.setdefault("timeout_seconds", DEFAULT_UPDATE_TIMEOUT)
        config["updates"] = updates

        # Language precedence: the user's own choice, then the desktop's
        # locale, then English.
        chosen = config.get("locale_selected_by_user")
        if chosen is None:
            # Config written before the flag existed. A non-English locale in
            # there can only have come from the language menu, so it counts as
            # a choice; one still sitting on the old "en" default never had a
            # choice made and starts following the desktop.
            chosen = normalize_locale(config.get("locale", "en")) != "en"
        config["locale_selected_by_user"] = bool(chosen)
        config["locale"] = (
            normalize_locale(config.get("locale", "en"))
            if chosen
            else detect_system_locale()
        )
        config["consoles"] = [system_id for system_id in config.get("consoles", SYSTEM_IDS) if resolve_system_id(system_id) in SYSTEM_IDS]
        if not config["consoles"]:
            config["consoles"] = list(SYSTEM_IDS)
        else:
            config["consoles"] = [resolve_system_id(system_id) for system_id in config["consoles"]]

        covers = config.get("covers", {})
        covers.setdefault("sync", {})
        covers["sync"].setdefault("provider", "libretro_thumbnails")
        covers["sync"].setdefault("policy", "missing_only")
        covers["sync"].setdefault("matching_mode", "normalized_region_priority")
        covers["sync"].setdefault("region_priority", ["USA", "World", "Europe", "Japan"])
        covers["sync"].setdefault("name_cleanup", True)
        # Added after 1.2.0. Existing configs get the libretro-only default, so
        # nothing changes for them until the user opts in.
        covers["sync"].setdefault("cover_source", DEFAULT_COVER_SOURCE)
        covers["sync"]["cover_source"] = normalize_cover_source(covers["sync"]["cover_source"])
        covers["sync"].setdefault("cover_art_type", DEFAULT_COVER_ART_TYPE)
        covers["sync"]["cover_art_type"] = normalize_cover_art_type(covers["sync"]["cover_art_type"])
        covers["sync"].setdefault("screenscraper_user", "")
        covers["sync"].setdefault("screenscraper_password", "")
        covers["sync"].setdefault("screenscraper_devid", "")
        covers["sync"].setdefault("screenscraper_devpassword", "")
        # Issue #76: the provider list replaces the cover_source enum. A config
        # that predates it gets the list its enum meant; the enum keys stay so
        # a downgrade still finds them.
        if "providers" not in covers["sync"]:
            covers["sync"]["providers"] = migrate_cover_source_to_providers(
                covers["sync"].get("cover_source"),
                covers["sync"].get("cover_art_type"),
            )
        covers["sync"]["providers"] = normalize_artwork_providers(covers["sync"]["providers"])
        config["covers"] = covers

        library = config.get("library", {})
        library.setdefault("playlists_dir", str(DEFAULT_PLAYLISTS_DIR))
        library.setdefault("auto_scan_on_first_open", True)
        library.setdefault("import_mode", "copy")
        library.setdefault("migration", {})
        library["migration"].setdefault("version", 0)
        config["library"] = library

        setup = config.get("setup", {})
        setup.setdefault("bootstrap", {})
        bootstrap = setup["bootstrap"]
        bootstrap.setdefault("version", 1)
        bootstrap.setdefault("status", "pending")
        bootstrap.setdefault("started_at", None)
        bootstrap.setdefault("finished_at", None)
        bootstrap.setdefault("completed_steps", [])
        bootstrap.setdefault("failed_step", None)
        bootstrap.setdefault("last_error", None)
        bootstrap.setdefault("retry_count", 0)
        bootstrap.setdefault("retry_requested", False)
        if not isinstance(bootstrap.get("completed_steps"), list):
            bootstrap["completed_steps"] = []
        setup["bootstrap"] = bootstrap
        config["setup"] = setup
        return config

    def save_config(self, config=None):
        """Persist the config, atomically and one writer at a time.

        Two things used to go wrong here (issue #208). A crash mid-write left
        a truncated ``config.yaml`` behind, taking the ROM path, the
        credentials and the bootstrap state with it -- ``atomic_write_text``
        answers that. And ``save_config`` is called from four threads (the GTK
        main thread on every preference change, the volume-persist timer, the
        bootstrap worker, the atexit flush), so two dumps could interleave
        into the same file and ``yaml.safe_dump`` could iterate ``self.config``
        while another thread mutated it. The lock serialises the writers, and
        the snapshot is taken under it so the dump reads a dict nobody else
        holds.
        """
        with self._save_lock:
            if config:
                self.config = config
            self._cancel_save_timer()
            self._save_pending = False
            snapshot = stored_config(self.config)
            try:
                atomic_write_text(self.config_file, yaml.safe_dump(snapshot))
            except Exception as e:
                logger.error("config not saved: %s", e)

    #: How long a setting change may wait before it reaches the disk. Ten
    #: zoom steps inside this window are one YAML dump and two fsyncs, not
    #: twenty; a crash inside it loses at most these settings and never the
    #: file, which is still written atomically.
    SAVE_DEBOUNCE_S = 0.4

    def save_config_soon(self):
        """Save on a worker thread, after the changes stop for a moment.

        For the settings the user changes with a key or a click while
        looking at the result -- zoom, view mode, sort order, theme, the log
        panel -- where the in-memory config is what the UI reads and the disk
        can wait (issue 905). :meth:`flush` writes at once; the window flushes
        on close and before a launch, and :meth:`save_config` itself flushes
        whatever is pending along with its own write.
        """
        with self._save_lock:
            self._save_pending = True
            self._cancel_save_timer()
            timer = threading.Timer(self.SAVE_DEBOUNCE_S, self._save_from_timer)
            timer.daemon = True
            timer.name = "openemux-config-save"
            self._save_timer = timer
            timer.start()

    def _cancel_save_timer(self):
        timer, self._save_timer = self._save_timer, None
        if timer is not None:
            timer.cancel()

    def _save_from_timer(self):
        with self._save_lock:
            if not self._save_pending:
                return
            self.save_config()

    def has_pending_save(self):
        return self._save_pending

    def flush(self):
        """Write a debounced save now, if one is waiting. Returns whether it did."""
        with self._save_lock:
            if not self._save_pending:
                self._cancel_save_timer()
                return False
            self.save_config()
            return True

    def get_roms_path(self):
        return Path(self.config.get("roms_path", DEFAULT_ROMS_PATH))

    def set_roms_path(self, path_value):
        new_path = Path(path_value).expanduser()
        self.config["roms_path"] = str(new_path)
        self.save_config()
        self._register_library_layout()

    def get_locale(self):
        return normalize_locale(self.config.get("locale", "en"))

    def set_locale(self, locale):
        self.config["locale"] = normalize_locale(locale)
        # An explicit pick from the language menu outranks the desktop locale
        # from here on, including on the next launch.
        self.config["locale_selected_by_user"] = True
        self.save_config()

    def get_console_dir(self, system_id):
        """The console's primary folder (issue 1147); it may not exist yet."""
        return library_layout.console_dir(self.get_roms_path(), system_id)

    def ensure_console_dir(self, system_id, sub=None):
        """The console's primary folder (or its ``sub`` folder), created now."""
        return library_layout.ensure_console_dir(self.get_roms_path(), system_id, sub)

    # -- Console folders (issue 1147) ---------------------------------------

    def _library_folder_settings(self):
        library = self.config.get("library", {})
        if not isinstance(library, dict):
            library = {}
        return library_layout.normalize_folder_config(
            library.get("folders"), library.get("detected_folders"), library.get("ignored_folders")
        )

    def _register_library_layout(self):
        library_layout.configure(self.get_roms_path(), *self._library_folder_settings())

    def _store_library_folder_settings(self, folders, detected, ignored):
        library = self.config.setdefault("library", {})
        for key, value in (
            ("folders", folders),
            ("detected_folders", detected),
            ("ignored_folders", ignored),
        ):
            if value:
                library[key] = value
            else:
                library.pop(key, None)
        self.save_config()
        self._register_library_layout()

    def library_layout(self, refresh=False):
        """The ROM root as the library sees it: each folder and its console."""
        return library_layout.layout_for(self.get_roms_path(), refresh=refresh)

    def refresh_library_layout(self):
        """Read the ROM root again, keeping what inference found for good.

        An inferred folder is written down the first time, so it stays with
        the console it was seen as while files come and go.
        """
        layout = self.library_layout(refresh=True)
        if layout.new_detections:
            folders, detected, ignored = self._library_folder_settings()
            detected.update(layout.new_detections)
            self._store_library_folder_settings(folders, detected, ignored)
            layout = self.library_layout()
        return layout

    def assign_console_folder(self, name, console):
        """Make folder ``name`` hold ``console`` (``None``: not a console folder)."""
        folders, detected, ignored = self._library_folder_settings()
        for names in folders.values():
            if name in names:
                names.remove(name)
        folders = {key: value for key, value in folders.items() if value}
        detected.pop(name, None)
        ignored = [entry for entry in ignored if entry != name]
        if console is None:
            ignored.append(name)
        else:
            system_id = resolve_system_id(console)
            names = folders.setdefault(system_id, [])
            if not names:
                # The console's current primary stays the primary: assigning
                # a second folder must not redirect where imports go.
                current = self.library_layout().entries_for(system_id)
                if current and current[0].name != name:
                    names.append(current[0].name)
            names.append(name)
        self._store_library_folder_settings(folders, detected, ignored)

    def follow_console_folder_move(self, console, old, new, was_primary, old_remains):
        """The settings after folder ``old`` of ``console`` became ``new``.

        ``new`` takes ``old``'s place: the primary folder if ``old`` was, one
        more folder of the console otherwise. ``old_remains`` is a merge
        that left clashing files behind, so ``old`` is still a folder of the
        console; else it leaves the settings.
        """
        system_id = resolve_system_id(console)
        folders, detected, ignored = self._library_folder_settings()
        before = folders.get(system_id, [])
        current = [entry.name for entry in self.library_layout().entries_for(system_id)]
        names = [entry for entry in before if entry not in (old, new)]
        if was_primary or (current and current[0] == new):
            # ``old`` was the primary, or was merged into it: the primary
            # stays the primary.
            names.insert(0, new)
        else:
            if not names:
                # The primary is a folder named by id or alias, not written
                # down: written now, so it stays ahead of ``new``.
                names.extend([name for name in current if name not in (old, new)][:1])
            names.append(new)
        if old_remains and old in before:
            names.append(old)
        folders[system_id] = names
        detected.pop(new, None)
        if not old_remains:
            detected.pop(old, None)
        ignored = [entry for entry in ignored if entry != new]
        self._store_library_folder_settings(folders, detected, ignored)

    def get_console_bios_dir(self, system_id):
        """The console's ``bios/``: the first of its folders that has one."""
        return library_layout.bios_dir(self.get_roms_path(), resolve_system_id(system_id))

    def get_covers_dir(self):
        covers_cfg = self.config.get("covers", {}).get("dir")
        if covers_cfg:
            return Path(covers_cfg)
        return self.get_roms_path()

    def get_cover_sync_settings(self):
        sync = self.config.get("covers", {}).get("sync", {})
        return {
            "matching_mode": sync.get("matching_mode", "normalized_region_priority"),
            "region_priority": sync.get("region_priority", ["USA", "World", "Europe", "Japan"]),
            "name_cleanup": bool(sync.get("name_cleanup", True)),
            "cover_source": normalize_cover_source(sync.get("cover_source", DEFAULT_COVER_SOURCE)),
            "cover_art_type": normalize_cover_art_type(sync.get("cover_art_type", DEFAULT_COVER_ART_TYPE)),
            "screenscraper_user": str(sync.get("screenscraper_user", "") or ""),
            "screenscraper_password": str(sync.get("screenscraper_password", "") or ""),
            "screenscraper_devid": str(sync.get("screenscraper_devid", "") or ""),
            "screenscraper_devpassword": str(sync.get("screenscraper_devpassword", "") or ""),
            "providers": normalize_artwork_providers(sync.get("providers")),
            # The metadata lookup reads its sources from the same settings,
            # beside the ScreenScraper account it shares (issue 1217).
            "metadata_sources": self.get_metadata_sources(),
        }

    def get_metadata_sources(self):
        """The ordered game info source list (issue 1217), always normalized.

        A config from before it has none: ScreenScraper starts on when it is
        on for artwork, whose switch was the lookup's until then.
        """
        metadata = self.config.get("metadata")
        stored = metadata.get("sources") if isinstance(metadata, dict) else None
        screenscraper_on = any(
            entry["id"] == SOURCE_SCREENSCRAPER and entry["enabled"] for entry in self.get_artwork_providers()
        )
        return normalize_metadata_sources(stored, screenscraper_default=screenscraper_on)

    def set_metadata_sources(self, sources):
        """Persist the whole game info source list (order and switches)."""
        normalized = normalize_metadata_sources(sources)
        metadata = self.config.get("metadata")
        if not isinstance(metadata, dict):
            metadata = self.config["metadata"] = {}
        metadata["sources"] = normalized
        self.save_config()
        return normalized

    def get_artwork_providers(self):
        """The ordered artwork provider list (issue #76), always normalized."""
        sync = self.config.get("covers", {}).get("sync", {})
        return normalize_artwork_providers(sync.get("providers"))

    def set_artwork_providers(self, providers):
        """Persist the whole provider list (order, enabled flags, kinds)."""
        normalized = normalize_artwork_providers(providers)
        covers = self.config.setdefault("covers", {})
        covers.setdefault("sync", {})["providers"] = normalized
        self.save_config()
        return normalized

    def set_cover_sync_setting(self, key, value):
        """Persist a single cover-sync setting, normalizing the known enums."""
        if key == "cover_source":
            value = normalize_cover_source(value)
        elif key == "cover_art_type":
            value = normalize_cover_art_type(value)
        covers = self.config.setdefault("covers", {})
        covers.setdefault("sync", {})[key] = value
        self.save_config()

    def get_ui_settings(self):
        ui = self.config.get("ui", {})
        view_mode = normalize_view_mode(ui.get("view_mode"))
        return {
            "view_mode": view_mode,
            "zoom": normalize_zoom(ui.get("zoom", DEFAULT_ZOOM)),
            "sort_order": normalize_sort_order(ui.get("sort_order", DEFAULT_SORT_ORDER)),
            # Derived, not stored twice: the view mode is the source of truth.
            "render_cartridge_overlay": renders_cartridge(view_mode),
            "show_tips": bool(ui.get("show_tips", True)),
            "show_log_panel": bool(ui.get("show_log_panel", False)),
            "gamepad_navigation": bool(ui.get("gamepad_navigation", True)),
            "show_welcome_on_startup": bool(ui.get("show_welcome_on_startup", True)),
            "theme": normalize_theme(ui.get("theme", DEFAULT_THEME)),
            "theme_light": normalize_slot(ui.get("theme_light", THEME_LIGHT), THEME_LIGHT),
            "theme_dark": normalize_slot(ui.get("theme_dark", THEME_DARK), THEME_DARK),
            "translucent_game_bar": bool(ui.get("translucent_game_bar", False)),
            "start_games_fullscreen": bool(ui.get("start_games_fullscreen", False)),
            "click_opens_details": bool(ui.get("click_opens_details", True)),
            "rename_on_save": bool(ui.get("rename_on_save", True)),
            "background_picture": bool(ui.get("background_picture", True)),
            "background_strength": normalize_background_strength(
                ui.get("background_strength", 100)
            ),
        }

    def set_background_picture(self, enabled):
        """Whether a theme's background picture is shown at all."""
        ui = self.config.setdefault("ui", {})
        ui["background_picture"] = bool(enabled)
        self.save_config_soon()

    def set_background_strength(self, strength):
        """How much of a theme's picture shows, 0-100 (100: as the theme has it)."""
        ui = self.config.setdefault("ui", {})
        ui["background_strength"] = normalize_background_strength(strength)
        self.save_config_soon()
        return ui["background_strength"]

    # -- Wallpapers (issue 1235) ----------------------------------------------
    # A built-in or ready-made theme's own picture, swapped for the person's:
    # the file is ``store_path("wallpapers")/<id>.png`` (core.wallpapers), the
    # transparency ``ui.wallpapers: {id: {"dim": percent}}``. An entry is only
    # a wallpaper while its file is there.

    def _wallpaper_entries(self):
        raw = self.config.get("ui", {}).get("wallpapers")
        entries = {}
        if not isinstance(raw, dict):
            return entries
        for theme_id, entry in raw.items():
            if not wallpapers.holds_override(theme_id) or not isinstance(entry, dict):
                continue
            dim = wallpapers.snap_dim(entry.get("dim"))
            if dim is not None:
                entries[theme_id] = dim
        return entries

    def wallpaper(self, theme_id):
        """(picture path, dim percent) of ``theme_id``'s wallpaper, or None."""
        dim = self._wallpaper_entries().get(theme_id)
        if dim is None:
            return None
        path = wallpapers.picture_path(self.store_path("wallpapers"), theme_id)
        return (path, dim) if path.is_file() else None

    def set_wallpaper_dim(self, theme_id, dim):
        """Note ``theme_id``'s wallpaper at ``dim`` percent; the dim kept."""
        if not wallpapers.holds_override(theme_id):
            raise ValueError(f"no wallpaper for {theme_id!r}")
        dim = wallpapers.snap_dim(dim, wallpapers.base_dim(THEME_DARK))
        ui = self.config.setdefault("ui", {})
        entries = {key: {"dim": value} for key, value in self._wallpaper_entries().items()}
        entries[theme_id] = {"dim": dim}
        ui["wallpapers"] = entries
        self.save_config_soon()
        return dim

    def clear_wallpaper(self, theme_id):
        """Forget ``theme_id``'s wallpaper: its entry and its file."""
        ui = self.config.setdefault("ui", {})
        entries = {key: {"dim": value} for key, value in self._wallpaper_entries().items()
                   if key != theme_id}
        if entries:
            ui["wallpapers"] = entries
        else:
            ui.pop("wallpapers", None)
        if wallpapers.holds_override(theme_id):
            wallpapers.remove_picture(self.store_path("wallpapers"), theme_id)
        self.save_config_soon()

    def set_theme(self, theme):
        ui = self.config.setdefault("ui", {})
        ui["theme"] = normalize_theme(theme)
        self.save_config_soon()
        return ui["theme"]

    def set_theme_slot(self, slot, theme):
        """Fill System mode's ``light`` or ``dark`` slot; returns what was stored."""
        if slot not in (THEME_LIGHT, THEME_DARK):
            raise ValueError(f"no theme slot {slot!r}")
        ui = self.config.setdefault("ui", {})
        key = f"theme_{slot}"
        ui[key] = normalize_slot(theme, slot)
        self.save_config_soon()
        return ui[key]

    def theme_on_screen(self, theme_id):
        """Whether ``theme_id`` is what the app paints: the theme in use, or
        one of System mode's slots while System is in use."""
        ui = self.get_ui_settings()
        if ui["theme"] == theme_id:
            return True
        return ui["theme"] == THEME_SYSTEM and theme_id in (ui[f"theme_{slot}"] for slot in SLOTS)

    def delete_theme(self, theme_id):
        """Delete the user's theme ``theme_id`` and every setting that names it.

        The theme in use goes back to System, and a slot that held it to its
        own default. Returns whether the screen has to be painted again.
        Raises ``OSError`` when the theme's folder cannot be removed; nothing
        in the config has changed then.
        """
        repaint = self.theme_on_screen(theme_id)
        self.themes.delete(theme_id)
        ui = self.get_ui_settings()
        for slot in SLOTS:
            if ui[f"theme_{slot}"] == theme_id:
                self.set_theme_slot(slot, slot)
        if ui["theme"] == theme_id:
            self.set_theme(THEME_SYSTEM)
        return repaint

    def get_update_settings(self):
        updates = self.config.get("updates", {})
        try:
            timeout = int(updates.get("timeout_seconds", DEFAULT_UPDATE_TIMEOUT))
        except (TypeError, ValueError):
            timeout = DEFAULT_UPDATE_TIMEOUT
        return {
            "check_on_startup": bool(updates.get("check_on_startup", True)),
            "api_url": str(updates.get("api_url") or DEFAULT_UPDATE_API_URL),
            "download_url": str(updates.get("download_url") or DEFAULT_UPDATE_DOWNLOAD_URL),
            "timeout_seconds": timeout,
        }

    def set_update_check_on_startup(self, enabled):
        """Whether the app looks for a new release when it starts."""
        updates = self.config.setdefault("updates", {})
        updates["check_on_startup"] = bool(enabled)
        self.save_config()
        return updates["check_on_startup"]

    # ----- AI agents (issue 1031) ------------------------------------------
    def get_ai_agents_enabled(self):
        """Whether Settings > AI Agents lets openemux-mcp drive the app."""
        section = self.config.get("ai_agents")
        return isinstance(section, dict) and section.get("enabled") is True

    def get_save_history_enabled(self):
        """Whether a copy of each game's save is kept after a session (issue 1168)."""
        section = self.config.get("save_history")
        return not isinstance(section, dict) or section.get("enabled") is not False

    def set_save_history_enabled(self, enabled):
        section = self.config.get("save_history")
        if not isinstance(section, dict):
            section = self.config["save_history"] = {}
        section["enabled"] = bool(enabled)
        self.save_config()
        return section["enabled"]

    def get_save_history_dir(self):
        """Where the save history's copies live (issue 1168), beside the config."""
        return self.store_path("save_history")

    def set_ai_agents_enabled(self, enabled):
        section = self.config.get("ai_agents")
        if not isinstance(section, dict):
            section = self.config["ai_agents"] = {}
        section["enabled"] = bool(enabled)
        # Immediately, not debounced: openemux-mcp reads this file to tell
        # "turned off" from "not running".
        self.save_config()
        return section["enabled"]

    def get_portable_import_dismissed(self):
        """Whether the first-start offer to import the profile was declined.

        Off ``DEFAULT_CONFIG`` on purpose: only a portable install that was
        asked ever has the section (issue #768).
        """
        portable = self.config.get("portable")
        return isinstance(portable, dict) and bool(portable.get("import_offer_dismissed"))

    def set_portable_import_dismissed(self, dismissed=True):
        portable = self.config.get("portable")
        if not isinstance(portable, dict):
            portable = self.config["portable"] = {}
        portable["import_offer_dismissed"] = bool(dismissed)
        self.save_config()

    def get_view_mode(self):
        return normalize_view_mode(self.config.get("ui", {}).get("view_mode"))

    def set_view_mode(self, view_mode):
        ui = self.config.setdefault("ui", {})
        ui["view_mode"] = normalize_view_mode(view_mode)
        ui["render_cartridge_overlay"] = renders_cartridge(ui["view_mode"])
        self.save_config_soon()

    def get_zoom(self):
        return normalize_zoom(self.config.get("ui", {}).get("zoom", DEFAULT_ZOOM))

    def set_zoom(self, zoom):
        ui = self.config.setdefault("ui", {})
        ui["zoom"] = normalize_zoom(zoom)
        self.save_config_soon()

    def get_sort_order(self):
        return normalize_sort_order(self.config.get("ui", {}).get("sort_order"))

    def set_sort_order(self, order):
        ui = self.config.setdefault("ui", {})
        ui["sort_order"] = normalize_sort_order(order)
        self.save_config_soon()

    def get_table_columns(self):
        """The Table view's visible columns, besides the title (issue 1023).

        One list for the whole library: it is what the user wants to read
        about their games, not a layout a console page diverges on. A config
        with no choice yet gets ``DEFAULT_TABLE_COLUMNS``; an empty list the
        user left is kept.
        """
        ui = self.config.get("ui", {})
        if "table_columns" not in ui:
            return normalize_table_columns(DEFAULT_TABLE_COLUMNS)
        return normalize_table_columns(ui.get("table_columns"))

    def set_table_columns(self, columns):
        ui = self.config.setdefault("ui", {})
        ui["table_columns"] = normalize_table_columns(columns)
        self.save_config_soon()

    def get_table_art(self):
        """What the Table's art column shows: cover, cartridge or none (issue
        1039). A config from before it has no key and keeps the cover."""
        return normalize_table_art(self.config.get("ui", {}).get("table_art"))

    def set_table_art(self, art):
        ui = self.config.setdefault("ui", {})
        ui["table_art"] = normalize_table_art(art)
        self.save_config_soon()

    def get_table_widths(self):
        """The Table columns the user resized, ``{column: px}`` (issue 1039)."""
        return normalize_table_widths(self.config.get("ui", {}).get("table_column_widths"))

    def set_table_width(self, column, width):
        """Save one column's width; ``None`` puts it back to its default."""
        widths = self.get_table_widths()
        widths.pop(column, None)
        if width is not None:
            widths[column] = width
        ui = self.config.setdefault("ui", {})
        ui["table_column_widths"] = normalize_table_widths(widths)
        self.save_config_soon()
        return ui["table_column_widths"]

    def ensure_metadata_lookup_since(self, clock=time.time):
        """When this version first ran, stamping it on the first call.

        The automatic metadata lookup only asks about games added after it
        (issue 1024), so upgrading with a large library spends none of the
        user's ScreenScraper quota on its own.
        """
        metadata = self.config.get("metadata")
        if not isinstance(metadata, dict):
            metadata = self.config["metadata"] = {}
        try:
            since = float(metadata.get("lookup_since") or 0.0)
        except (TypeError, ValueError):
            since = 0.0
        if since <= 0:
            since = float(clock())
            metadata["lookup_since"] = since
            self.save_config_soon()
        return since

    def set_render_cartridge_overlay(self, enabled):
        """Legacy entry point: the cartridge frame is a view mode now."""
        self.set_view_mode(view_mode_from_legacy(bool(enabled)))

    # ----- per-scope layout overrides -------------------------------------
    def get_scope_overrides(self):
        """Clean map of scope -> partial {view_mode?, sort_order?, zoom?}."""
        raw = self.config.get("ui", {}).get("scope_overrides", {}) or {}
        cleaned = {}
        for scope, override in raw.items():
            if not isinstance(override, dict):
                continue
            entry = {}
            for key in DISPLAY_KEYS:
                if override.get(key) is not None:
                    entry[key] = normalize_display_value(key, override[key])
            if entry:
                cleaned[str(scope)] = entry
        return cleaned

    def get_display_settings(self, scope):
        """Resolved view_mode/sort_order/zoom for a scope, global as the base."""
        resolved = resolve_display_settings(
            self.get_ui_settings(), self.get_scope_overrides(), scope
        )
        resolved["render_cartridge_overlay"] = renders_cartridge(resolved["view_mode"])
        return resolved

    def has_scope_override(self, scope):
        return scope in self.get_scope_overrides()

    def set_scope_display(self, scope, key, value):
        """Override one display key for a scope (used once it diverges)."""
        if key not in DISPLAY_KEYS:
            return
        overrides = self.config.setdefault("ui", {}).setdefault("scope_overrides", {})
        entry = overrides.setdefault(str(scope), {})
        entry[key] = normalize_display_value(key, value)
        self.save_config_soon()

    def enable_scope_override(self, scope):
        """Start a scope's own layout, seeded from the current global values."""
        base = self.get_ui_settings()
        overrides = self.config.setdefault("ui", {}).setdefault("scope_overrides", {})
        overrides[str(scope)] = {key: base[key] for key in DISPLAY_KEYS}
        self.save_config_soon()

    def clear_scope_override(self, scope):
        """Drop a scope's override so it follows the global layout again."""
        overrides = self.config.setdefault("ui", {}).setdefault("scope_overrides", {})
        if overrides.pop(str(scope), None) is not None:
            self.save_config_soon()

    def set_show_tips(self, enabled):
        ui = self.config.setdefault("ui", {})
        ui["show_tips"] = bool(enabled)
        self.save_config()

    def set_translucent_game_bar(self, enabled):
        """See-through in-game bar over the game; read at the next launch."""
        ui = self.config.setdefault("ui", {})
        ui["translucent_game_bar"] = bool(enabled)
        self.save_config()

    def set_start_games_fullscreen(self, enabled):
        """Games open fullscreen rather than windowed; read at the next launch."""
        ui = self.config.setdefault("ui", {})
        ui["start_games_fullscreen"] = bool(enabled)
        self.save_config()

    def get_bezel_settings(self):
        """Every console's bezel choice, and where custom images are kept."""
        # Anything that is not a mapping -- a hand-edited ``bezels:`` left
        # empty or given a scalar -- reads as no bezels rather than crashing
        # every launch and the Video page, as the setters already tolerate.
        section = _mapping(self.config.get("bezels"))
        overrides = {}
        for console, mode in _mapping(section.get("console_overrides")).items():
            mode = bezels.normalize_mode(mode)
            if mode != bezels.NONE:
                overrides[resolve_system_id(console)] = mode
        names = {
            resolve_system_id(console): str(name)
            for console, name in _mapping(section.get("custom_names")).items()
            if name
        }
        return {
            "console_overrides": overrides,
            "custom_names": names,
            "custom_dir": self.store_path("bezels"),
        }

    def get_bezel_for_console(self, console):
        return self.get_bezel_settings()["console_overrides"].get(
            resolve_system_id(console), bezels.NONE
        )

    def get_custom_bezel_name(self, console):
        """The file name a console's custom bezel came from, or ``None``."""
        return self.get_bezel_settings()["custom_names"].get(resolve_system_id(console))

    def _bezel_section(self):
        """The ``bezels`` section to write into, made a mapping if it is not.

        A hand-edited ``bezels:`` left empty loads as ``None``, which the
        getters read as no bezels; the setters must not crash on it either.
        """
        section = self.config.get("bezels")
        if not isinstance(section, dict):
            section = self.config["bezels"] = {}
        return section

    def set_bezel_for_console(self, console, mode):
        """Store a console's bezel; "none" drops the key. Read at each launch."""
        section = self._bezel_section()
        overrides = section.get("console_overrides")
        if not isinstance(overrides, dict):
            overrides = section["console_overrides"] = {}
        console = resolve_system_id(console)
        mode = bezels.normalize_mode(mode)
        if mode == bezels.NONE:
            overrides.pop(console, None)
        else:
            overrides[console] = mode
        self.save_config()

    def set_custom_bezel(self, console, source_path):
        """Import ``source_path`` as the console's bezel and select it.

        ``None`` on success, otherwise the error key of
        ``bezels.validate_png`` (``"unreadable"`` also covers a copy that
        failed), and nothing is changed.
        """
        error = bezels.validate_png(source_path)
        if error:
            return error
        try:
            bezels.import_custom(console, source_path, self.store_path("bezels"))
        except OSError as exc:
            logger.warning("bezel: cannot import %s: %s", source_path, exc)
            return "unreadable"
        section = self._bezel_section()
        names = section.get("custom_names")
        if not isinstance(names, dict):
            names = section["custom_names"] = {}
        names[resolve_system_id(console)] = Path(source_path).name
        self.set_bezel_for_console(console, bezels.CUSTOM)
        return None

    def get_auto_resume(self):
        """Whether a launch loads the game's automatic save state (issue 910)."""
        return bool(self.config.get("runtime", {}).get("retroarch", {}).get("auto_resume", False))

    def set_auto_resume(self, enabled):
        retroarch = self.config.setdefault("runtime", {}).setdefault("retroarch", {})
        retroarch["auto_resume"] = bool(enabled)
        self.save_config()
        return retroarch["auto_resume"]

    def get_game_volume_db(self):
        """The volume the last game ended at, in dB, or ``None`` (issue 939).

        ``None`` until a game has changed the volume once: then no launch
        names one, and the user's own retroarch.cfg value still applies.
        Deliberately not ``master_volume_db``, which belonged to the retired
        game window and is dropped on load (RETIRED_RUNTIME_KEYS).
        """
        value = self.config.get("runtime", {}).get("retroarch", {}).get("game_volume_db")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return clamp_volume_db(value)

    def set_game_volume_db(self, value):
        """Remember ``value`` (dB) for the next launch; saves only on a change."""
        value = round(clamp_volume_db(value), 1)
        retroarch = self.config.setdefault("runtime", {}).setdefault("retroarch", {})
        if retroarch.get("game_volume_db") == value:
            return value
        retroarch["game_volume_db"] = value
        self.save_config()
        return value

    def set_show_log_panel(self, enabled):
        ui = self.config.setdefault("ui", {})
        ui["show_log_panel"] = bool(enabled)
        self.save_config_soon()

    def set_gamepad_navigation(self, enabled):
        ui = self.config.setdefault("ui", {})
        ui["gamepad_navigation"] = bool(enabled)
        self.save_config()

    # ----- the controller's button labels (issue 914) ----------------------
    def get_controller_glyph_family(self):
        """``"auto"`` or a family name: which pad's letters the hint bar draws."""
        value = str(self.config.get("ui", {}).get("controller_glyphs", "auto") or "auto")
        return value if value in ("auto", "xbox", "playstation", "nintendo", "generic") else "auto"

    def set_controller_glyph_family(self, family):
        ui = self.config.setdefault("ui", {})
        ui["controller_glyphs"] = str(family or "auto")
        self.save_config()

    def get_click_opens_details(self):
        """Whether a click on a game opens its details rather than playing it
        (issue 1072). Read at every click, so a change needs no rebuild."""
        return bool(self.config.get("ui", {}).get("click_opens_details", True))

    def set_click_opens_details(self, enabled):
        ui = self.config.setdefault("ui", {})
        ui["click_opens_details"] = bool(enabled)
        self.save_config()
        return ui["click_opens_details"]

    def get_rename_on_save(self):
        """Whether saving Game details renames the file after the metadata
        (issue 1086). On by default; off for files other programs share."""
        return bool(self.config.get("ui", {}).get("rename_on_save", True))

    def set_rename_on_save(self, enabled):
        ui = self.config.setdefault("ui", {})
        ui["rename_on_save"] = bool(enabled)
        self.save_config()
        return ui["rename_on_save"]

    def get_achievements_order(self):
        """How a game's full achievement list is sorted (issue 1380): one
        choice for every game, "recent" until the user picks another."""
        return achievements_order.normalize_order(self.config.get("ui", {}).get("achievements_order"))

    def set_achievements_order(self, order):
        ui = self.config.setdefault("ui", {})
        ui["achievements_order"] = achievements_order.normalize_order(order)
        self.save_config_soon()
        return ui["achievements_order"]

    def get_play_status_suggestions(self):
        """Whether the first session and RetroAchievements awards may set a
        game's play status (issue 1171). Never one the user chose."""
        return bool(self.config.get("ui", {}).get("play_status_suggestions", True))

    def set_play_status_suggestions(self, enabled):
        ui = self.config.setdefault("ui", {})
        ui["play_status_suggestions"] = bool(enabled)
        self.save_config()
        return ui["play_status_suggestions"]

    def get_swap_confirm_cancel(self):
        return bool(self.config.get("ui", {}).get("swap_confirm_cancel", False))

    def set_swap_confirm_cancel(self, enabled):
        ui = self.config.setdefault("ui", {})
        ui["swap_confirm_cancel"] = bool(enabled)
        self.save_config()

    def get_console_order(self):
        """The user's console order, cleaned (issue #386).

        A list of console ids. Empty means the canonical order (``CONSOLE_ORDER``, grouped by
        maker), which is still the right default.
        """
        return normalize_console_order(self.config.get("ui", {}).get("console_order"))

    def set_console_order(self, order):
        """Store the console order; returns what was actually kept.

        Written once per drop, not once per motion event: the caller decides
        when the arrangement has settled.
        """
        cleaned = normalize_console_order(order)
        ui = self.config.setdefault("ui", {})
        ui["console_order"] = list(cleaned)
        self.save_config()
        return cleaned

    def clear_console_order(self):
        """Back to the canonical order ("Restore default order")."""
        ui = self.config.setdefault("ui", {})
        ui["console_order"] = []
        self.save_config()

    def get_show_welcome_on_startup(self):
        return bool(self.config.get("ui", {}).get("show_welcome_on_startup", True))

    def set_show_welcome_on_startup(self, enabled):
        ui = self.config.setdefault("ui", {})
        ui["show_welcome_on_startup"] = bool(enabled)
        self.save_config()

    def get_big_picture_settings(self):
        """The couch layout's own settings: opening in it, and its text size."""
        big_picture = _mapping(self.config.get("ui", {}).get("big_picture"))
        return {
            "start": bool(big_picture.get("start", False)),
            "text_size": normalize_big_picture_text_size(
                big_picture.get("text_size", DEFAULT_BIG_PICTURE_TEXT_SIZE)
            ),
            "view_mode": normalize_big_picture_view_mode(big_picture.get("view_mode")),
            "pause_trigger": normalize_pause_trigger(big_picture.get("pause_trigger")),
        }

    def set_big_picture_view_mode(self, mode):
        """Big Picture's games view (issue 957); the desktop's scopes keep theirs."""
        big_picture = self.config.setdefault("ui", {}).setdefault("big_picture", {})
        big_picture["view_mode"] = normalize_big_picture_view_mode(mode)
        self.save_config_soon()
        return big_picture["view_mode"]

    def set_big_picture_pause_trigger(self, mode):
        """What opens the pause menu during a game (issue 957)."""
        big_picture = self.config.setdefault("ui", {}).setdefault("big_picture", {})
        big_picture["pause_trigger"] = normalize_pause_trigger(mode)
        self.save_config_soon()
        return big_picture["pause_trigger"]

    def set_big_picture_start(self, enabled):
        big_picture = self.config.setdefault("ui", {}).setdefault("big_picture", {})
        big_picture["start"] = bool(enabled)
        self.save_config_soon()

    def set_big_picture_text_size(self, size):
        big_picture = self.config.setdefault("ui", {}).setdefault("big_picture", {})
        big_picture["text_size"] = normalize_big_picture_text_size(size)
        self.save_config_soon()
        return big_picture["text_size"]

    def get_share_device_name(self):
        """The name Share nearby shows to other devices (issue #587).

        Empty means "use the hostname" -- the default is resolved by
        ``core.share.identity``, not frozen in here, so a renamed machine
        follows.
        """
        share = self.config.get("share")
        name = share.get("device_name", "") if isinstance(share, dict) else ""
        return name if isinstance(name, str) else ""

    def set_share_device_name(self, name):
        share = self.config.get("share")
        if not isinstance(share, dict):
            share = self.config["share"] = {}
        share["device_name"] = (name or "").strip()
        self.save_config()

    #: Longer than any host name or IPv6 address with a zone.
    NETPLAY_ADDRESS_MAX = 255

    def get_netplay_last_address(self):
        """The address of the last host the joiner reached (issue 1105); "" when none."""
        netplay = self.config.get("netplay")
        address = netplay.get("last_address", "") if isinstance(netplay, dict) else ""
        if not isinstance(address, str):
            return ""
        return address.strip()[: self.NETPLAY_ADDRESS_MAX]

    def set_netplay_last_address(self, address):
        netplay = self.config.get("netplay")
        if not isinstance(netplay, dict):
            netplay = self.config["netplay"] = {}
        netplay["last_address"] = str(address or "").strip()[: self.NETPLAY_ADDRESS_MAX]
        self.save_config()

    def get_netplay_internet_ok(self):
        """Has this computer accepted the warning about playing over the internet (issue 1283)?"""
        netplay = self.config.get("netplay")
        return isinstance(netplay, dict) and netplay.get("internet_ok") is True

    def set_netplay_internet_ok(self, accepted=True):
        netplay = self.config.get("netplay")
        if not isinstance(netplay, dict):
            netplay = self.config["netplay"] = {}
        netplay["internet_ok"] = bool(accepted)
        self.save_config()

    def get_runtime_mode(self):
        return self.config.get("runtime", {}).get("mode", "retroarch_wrapper")

    def get_runtime_mode_for_console(self, console):
        canonical = resolve_system_id(console)
        runtime = self.config.get("runtime", {})
        per_console = runtime.get("console_backend", {})
        return per_console.get(canonical, runtime.get("mode", "retroarch_wrapper"))

    def get_playlists_dir(self):
        return Path(self.config.get("library", {}).get("playlists_dir", DEFAULT_PLAYLISTS_DIR))

    def get_input_dir(self):
        return DEFAULT_INPUT_DIR

    def get_runtime_dir(self):
        return DEFAULT_RUNTIME_DIR

    def get_states_dir(self):
        return DEFAULT_STATES_DIR

    def get_console_states_dir(self, console):
        return DEFAULT_STATES_DIR / resolve_system_id(console)

    def get_screenshots_dir(self):
        """Where in-game screenshots land (issue 1133), beside the config."""
        return self.store_path("screenshots")

    def get_console_screenshots_dir(self, console):
        return self.get_screenshots_dir() / resolve_system_id(console)

    def get_starting_points_dir(self):
        """Where starting points live (issue 1215), beside the config."""
        return self.store_path("starting_points")

    def get_network_cmd_port(self):
        """The pinned UDP command port (Windows), or 0 for a free one per launch."""
        try:
            return int(self.config.get("runtime", {}).get("network_cmd_port", 0))
        except (TypeError, ValueError):
            return 0

    # -- global input tuning (issues #154, #155) ---------------------------
    def get_input_tuning(self):
        """Every tuning value, clamped, with RetroArch's defaults filled in."""
        from openemux.core import input_tuning

        stored = self.config.get("input", {}) or {}
        return {
            name: input_tuning.clamp(name, stored.get(name, input_tuning.default_for(name)))
            for name in input_tuning.INPUT_TUNING
        }

    def get_input_tuning_value(self, name):
        return self.get_input_tuning()[name]

    def set_input_tuning_value(self, name, value):
        from openemux.core import input_tuning

        section = self.config.setdefault("input", {})
        section[name] = input_tuning.clamp(name, value)
        self.save_config()
        return section[name]

    def auto_scan_on_first_open(self):
        return bool(self.config.get("library", {}).get("auto_scan_on_first_open", True))

    def get_import_mode(self):
        """``copy`` or ``link`` -- how an import puts a ROM in the library."""
        from openemux.core.rom_importer import normalize_import_mode

        return normalize_import_mode(
            self.config.get("library", {}).get("import_mode", "copy")
        )

    def set_import_mode(self, mode):
        from openemux.core.rom_importer import normalize_import_mode

        library = self.config.setdefault("library", {})
        library["import_mode"] = normalize_import_mode(mode)
        self.save_config()
        return library["import_mode"]

    def get_controls_profile(self, console):
        canonical = resolve_system_id(console)
        return self.config.get("controls", {}).get("profiles", {}).get(canonical, {})

    def get_input_profile(self, console):
        return self.input_profiles.load_profile(console)

    def save_input_profile(self, console, profile):
        return self.input_profiles.save_profile(console, profile)

    def reset_input_profile(self, console):
        return self.input_profiles.reset_console(console)

    def ensure_input_profiles(self):
        self.input_profiles.ensure_default_profiles(SYSTEM_IDS)

    def get_retroarch_binary(self):
        return self.config.get("runtime", {}).get("retroarch", {}).get("binary", "retroarch")

    def get_retroarch_extra_flags(self):
        """The extra RetroArch arguments, always a list of strings (issue #1439).

        The value is only ever set by editing config.yaml by hand, so it may be
        empty (YAML null), one string of arguments, or a list with stray items.
        """
        value = self.config.get("runtime", {}).get("retroarch", {}).get("extra_flags")
        if isinstance(value, str):
            try:
                return shlex.split(value)
            except ValueError:
                logger.warning("ignoring runtime.retroarch.extra_flags: %r", value)
                return []
        if isinstance(value, list):
            flags = []
            for item in value:
                if isinstance(item, bool):
                    # YAML reads an unquoted true/false as a bool: give the
                    # word back the way it was written.
                    flags.append("true" if item else "false")
                elif isinstance(item, (str, int, float)):
                    # An unquoted number is a flag's value (``--max-frames,
                    # 600``): dropping it would shift the next argument into
                    # its place.
                    flags.append(str(item))
                else:
                    logger.warning(
                        "ignoring an item of runtime.retroarch.extra_flags: %r", item
                    )
            return flags
        return []

    def get_retroarch_audio_driver(self):
        """The raw ``audio_driver`` setting; see core/audio_driver.py (#176)."""
        return (
            self.config.get("runtime", {})
            .get("retroarch", {})
            .get("audio_driver", "auto")
        )

    def get_retroarch_video_driver(self):
        """The raw ``video_driver`` setting; see core/video_driver.py (#366)."""
        return (
            self.config.get("runtime", {})
            .get("retroarch", {})
            .get("video_driver", "auto")
        )

    def set_retroarch_audio_driver(self, driver):
        """``auto``, ``inherit`` or a RetroArch driver name (issue 1031)."""
        return self._set_retroarch_driver("audio_driver", driver)

    def set_retroarch_video_driver(self, driver):
        """``auto`` or a RetroArch driver name (issue 1031)."""
        return self._set_retroarch_driver("video_driver", driver)

    def _set_retroarch_driver(self, key, driver):
        value = str(driver or "").strip().lower()
        if not RETROARCH_DRIVER_NAME.match(value):
            raise ValueError(f"not a driver name: {driver!r}")
        retroarch = self.config.setdefault("runtime", {}).setdefault("retroarch", {})
        retroarch[key] = value
        self.save_config()
        return value

    def get_retroarch_core_hints(self, console):
        canonical = resolve_system_id(console)
        return self.config.get("runtime", {}).get("retroarch", {}).get("cores", {}).get(canonical, [])

    def get_console_core_override(self, console):
        """The per-console core the user pinned, or ``None`` for Automatic."""
        hints = self.get_retroarch_core_hints(console)
        return hints[0] if hints else None

    def set_console_core_override(self, console, core_filename):
        """Pin a console's core (a bare filename), or clear it with ``None``."""
        canonical = resolve_system_id(console)
        if canonical not in SYSTEM_IDS:
            return
        cores = self.config.setdefault("runtime", {}).setdefault("retroarch", {}).setdefault("cores", {})
        cores[canonical] = [core_filename] if core_filename else []
        self.save_config()

    def get_rom_core_override(self, rom_path):
        return self.cores.get_rom_core(rom_path)

    def set_rom_core(self, rom_path, core_filename):
        return self.cores.set_rom_core(rom_path, core_filename)

    def repath_rom_core(self, old_path, new_path):
        return self.cores.repath_rom(old_path, new_path)

    def forget_rom_core(self, rom_path):
        return self.cores.forget_rom(rom_path)

    def get_retroarch_updater_settings(self):
        """The updater's settings, with :data:`UPDATER_DEFAULTS` behind them."""
        updater = self.config.get("runtime", {}).get("retroarch", {}).get("updater", {})
        resolved = {
            key: updater.get(key, value) for key, value in UPDATER_DEFAULTS.items()
        }
        # The three the caller relies on being the right type: a hand-edited
        # config can put a string where a number belongs.
        resolved["enabled"] = bool(resolved["enabled"])
        resolved["download_all_cores"] = bool(resolved["download_all_cores"])
        for key in ("request_timeout_sec", "retries", "parallel_downloads"):
            resolved[key] = int(resolved[key])
        return resolved

    def set_download_all_cores(self, enabled):
        """Opt in to (or out of) the full core sweep after the first boot.

        Turning it on owes the sweep again, so the next start fetches what
        the pickable-only sweep left out (issue 908).
        """
        updater = (
            self.config.setdefault("runtime", {})
            .setdefault("retroarch", {})
            .setdefault("updater", {})
        )
        updater["download_all_cores"] = bool(enabled)
        if enabled:
            self.mark_deferred_assets_pending()
        self.save_config()
        return updater["download_all_cores"]

    def get_shaders_config_file(self):
        return self.shaders.config_file

    def get_shader_settings(self):
        return self.shaders.get_settings()

    def get_shader_for_console(self, console):
        return self.shaders.get_console_shader(console)

    def set_shader_for_console(self, console, shader_id):
        return self.shaders.set_console_shader(console, shader_id)

    def get_shader_for_rom(self, rom_path, console):
        return self.shaders.get_effective_shader(rom_path, console)

    def get_rom_shader_override(self, rom_path):
        return self.shaders.get_rom_shader(rom_path)

    def set_rom_shader(self, rom_path, console, shader_id):
        return self.shaders.set_rom_shader(rom_path, console, shader_id)

    def repath_rom_shader(self, old_path, new_path):
        return self.shaders.repath_rom(old_path, new_path)

    def forget_rom_shader(self, rom_path):
        return self.shaders.forget_rom(rom_path)

    def set_show_all_shaders(self, enabled):
        return self.shaders.set_show_all_shaders(enabled)

    # -- cartridge shell colors (issue #79): same shape as the shader overrides
    def get_cartridge_color_for_console(self, console):
        return self.cartridge_colors.get_console_color(console)

    def set_cartridge_color_for_console(self, console, color_id):
        return self.cartridge_colors.set_console_color(console, color_id)

    def get_cartridge_color_for_rom(self, rom_path, console):
        return self.cartridge_colors.get_effective_color(rom_path, console)

    def get_rom_cartridge_color_override(self, rom_path):
        return self.cartridge_colors.get_rom_color(rom_path)

    def set_rom_cartridge_color(self, rom_path, console, color_id):
        return self.cartridge_colors.set_rom_color(rom_path, console, color_id)

    def repath_rom_cartridge_color(self, old_path, new_path):
        return self.cartridge_colors.repath_rom(old_path, new_path)

    def forget_rom_cartridge_color(self, rom_path):
        return self.cartridge_colors.forget_rom(rom_path)

    def reset_shader_defaults(self):
        return self.shaders.reset_defaults()

    def get_bootstrap_state(self):
        return self.config.get("setup", {}).get("bootstrap", {})

    def bootstrap_needs_run(self):
        state = self.get_bootstrap_state()
        status = state.get("status", "pending")
        return bool(state.get("retry_requested", False)) or status in ("pending", "running")

    def start_bootstrap_run(self):
        bootstrap = self.config.setdefault("setup", {}).setdefault("bootstrap", {})
        bootstrap["status"] = "running"
        bootstrap["started_at"] = _utc_stamp()
        bootstrap["finished_at"] = None
        bootstrap["failed_step"] = None
        bootstrap["last_error"] = None
        bootstrap["retry_requested"] = False
        self.save_config()

    def mark_bootstrap_step_completed(self, step_id):
        bootstrap = self.config.setdefault("setup", {}).setdefault("bootstrap", {})
        completed_steps = bootstrap.setdefault("completed_steps", [])
        if step_id not in completed_steps:
            completed_steps.append(step_id)
        self.save_config()

    def deferred_assets_pending(self):
        """Whether the cores and shaders the first boot left for later are owed.

        The first boot waits only for what makes every console playable and
        hands the rest to a background download once the window is up (issue
        #442). Persisted, so closing the app halfway resumes the sweep at the
        next launch. A config that predates the key reads as not pending: the
        first boot that wrote it already downloaded everything.
        """
        return self.get_bootstrap_state().get("deferred_assets") == "pending"

    def mark_deferred_assets_pending(self):
        self._set_deferred_assets("pending")

    def mark_deferred_assets_done(self):
        self._set_deferred_assets("done")

    def _set_deferred_assets(self, value):
        bootstrap = self.config.setdefault("setup", {}).setdefault("bootstrap", {})
        bootstrap["deferred_assets"] = value
        self.save_config()

    def get_flatpak_migration(self):
        """What the Flatpak's copy from Flathub's RetroArch did (issue 1558), or ``None``.

        ``{"status", "copied", "kept", "error", "at", "announced"}``, as
        ``flatpak_migration.MigrationResult.to_state`` stores it; ``None`` until
        the step has run once.
        """
        stored = self.config.get("setup", {}).get("flatpak_retroarch_migration")
        return dict(stored) if isinstance(stored, dict) else None

    def set_flatpak_migration(self, state):
        setup = self.config.setdefault("setup", {})
        setup["flatpak_retroarch_migration"] = {**state, "at": _utc_stamp(), "announced": False}
        self.save_config()

    def mark_flatpak_migration_announced(self):
        stored = self.config.get("setup", {}).get("flatpak_retroarch_migration")
        if isinstance(stored, dict):
            stored["announced"] = True
            self.save_config()

    def enable_retroarch_updater(self):
        """Turn the core updater on (the Flatpak migration, issue 1558)."""
        retroarch = self.config.setdefault("runtime", {}).setdefault("retroarch", {})
        retroarch.setdefault("updater", {})["enabled"] = True
        self.save_config()

    def get_unavailable_cores(self):
        """The curated cores the buildbot did not list, and for which version.

        Some cores are not built for every architecture; remembering them keeps
        the start-up check from asking the buildbot for them on every launch
        (issue #512). A config without the key reads as none.
        """
        stored = self.get_bootstrap_state().get("cores_unavailable")
        if not isinstance(stored, dict):
            return {"version": None, "names": []}
        names = stored.get("names")
        return {
            "version": stored.get("version"),
            "names": [str(name) for name in names] if isinstance(names, list) else [],
        }

    def set_unavailable_cores(self, version, names):
        bootstrap = self.config.setdefault("setup", {}).setdefault("bootstrap", {})
        bootstrap["cores_unavailable"] = {"version": version, "names": sorted(names)}
        self.save_config()

    def finish_bootstrap_success(self):
        bootstrap = self.config.setdefault("setup", {}).setdefault("bootstrap", {})
        bootstrap["status"] = "completed"
        bootstrap["finished_at"] = _utc_stamp()
        bootstrap["failed_step"] = None
        bootstrap["last_error"] = None
        bootstrap["retry_requested"] = False
        self.save_config()

    def finish_bootstrap_failure(self, step_id, error_message):
        bootstrap = self.config.setdefault("setup", {}).setdefault("bootstrap", {})
        bootstrap["status"] = "failed"
        bootstrap["finished_at"] = _utc_stamp()
        bootstrap["failed_step"] = step_id
        bootstrap["last_error"] = str(error_message)
        bootstrap["retry_requested"] = False
        self.save_config()

    def request_bootstrap_retry(self):
        bootstrap = self.config.setdefault("setup", {}).setdefault("bootstrap", {})
        bootstrap["retry_requested"] = True
        bootstrap["status"] = "pending"
        bootstrap["retry_count"] = int(bootstrap.get("retry_count", 0)) + 1
        self.save_config()

    def ensure_rom_directories(self):
        """Lay out the library: the ROM root and the app's own folders.

        Returns the paths it could not create. Every call site can carry on
        without them -- the app shows an empty library rather than failing --
        and one of them is the "change ROMs folder" handler, where the
        exception escaped into the GTK main loop and took the window's
        callback down with it (issue #234). A folder the user picked on an
        unwritable disk is a thing to report, not to crash on.

        The loop used to run twice, before and after the migration; the
        migration creates whatever it moves into, so once, after it, is
        enough.
        """
        base_path = self.get_roms_path()
        failed = []
        _try_mkdir(self.get_playlists_dir(), failed)
        _try_mkdir(self.get_runtime_dir(), failed)

        try:
            self._run_library_migration_if_needed(base_path)
        except OSError as exc:
            logger.warning("library migration could not run: error=%s", exc)
            failed.append(base_path)

        # The ROM root only (issue 1147). Console folders, and their covers/,
        # labels/ and bios/, are made when the first file goes into them: a
        # library used to start as 93 empty folders, most of them for
        # consoles the user will never own a game of.
        _try_mkdir(base_path, failed)

        try:
            self.ensure_input_profiles()
        except OSError as exc:
            logger.warning("input profiles could not be seeded: error=%s", exc)

        if failed:
            logger.warning(
                "library layout incomplete: unwritable=%d first=%s",
                len(failed),
                failed[0],
            )
        return failed

    def _run_library_migration_if_needed(self, base_path):
        migration = self.config.setdefault("library", {}).setdefault("migration", {})
        if int(migration.get("version", 0)) >= MIGRATION_VERSION:
            return

        playlists_dir = self.get_playlists_dir()
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_dir = playlists_dir / f"_migration_backup_{timestamp}"
        backup_created = False

        for old_id_raw, new_id in LEGACY_ID_MAP.items():
            old_id = old_id_raw.lower()
            old_playlist = playlists_dir / f"{old_id}.list"
            new_playlist = playlists_dir / f"{new_id}.list"
            if old_playlist.exists():
                if not backup_created:
                    backup_dir.mkdir(parents=True, exist_ok=True)
                    backup_created = True
                shutil.copy2(old_playlist, backup_dir / old_playlist.name)
                if not new_playlist.exists():
                    shutil.copy2(old_playlist, new_playlist)

            # The old ``nes``/``snes``/``gba`` console folders are no longer
            # moved into the ids (issue 1147): those names are recognised
            # where they are, and a move here -- this runs on any config that
            # lacks the migration version -- would undo a user's rename.
            legacy_covers_dir = base_path / "covers" / old_id
            if legacy_covers_dir.exists():
                new_dir = library_layout.console_dir(base_path, new_id)
                self._move_tree_contents(legacy_covers_dir, new_dir / "covers")
                self._remove_empty_tree(legacy_covers_dir)

        legacy_global_covers = base_path / "covers"
        self._remove_empty_tree(legacy_global_covers)

        migration["version"] = MIGRATION_VERSION
        self.save_config()

    def _move_tree_contents(self, src_dir, dst_dir):
        src_dir = Path(src_dir)
        dst_dir = Path(dst_dir)
        if not src_dir.exists() or not src_dir.is_dir():
            return

        dst_dir.mkdir(parents=True, exist_ok=True)

        for entry in src_dir.iterdir():
            target = dst_dir / entry.name
            if target.exists():
                if entry.is_dir():
                    self._move_tree_contents(entry, target)
                    self._remove_empty_tree(entry)
                continue

            shutil.move(str(entry), str(target))

    def _remove_empty_tree(self, path):
        path = Path(path)
        if not path.exists() or not path.is_dir():
            return
        for child in list(path.iterdir()):
            if child.is_dir():
                self._remove_empty_tree(child)
        if not any(path.iterdir()):
            path.rmdir()
