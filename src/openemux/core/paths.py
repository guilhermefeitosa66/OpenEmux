import functools
import os
import shutil
from pathlib import Path
from urllib.parse import quote

from openemux.core.atomic_write import atomic_write_lines, atomic_write_text
from openemux.core.platform import IS_WINDOWS

#: How the ``.list`` files encode a ROM path.
#:
#: A filename is bytes, not text. Old dumps routinely carry cp437 or Shift-JIS
#: names, and Python hands those back decoded with ``surrogateescape`` --
#: ``'bad\udcffname.nes'``. Writing that through a strict UTF-8 encoder raises
#: ``UnicodeEncodeError: surrogates not allowed`` *mid-file*, which is what
#: killed the scan worker outright and left scanning disabled for the rest of
#: the session (issue #214). The same handler on the way back out turns the
#: bytes into exactly the name the filesystem has, so such a ROM round-trips
#: and plays like any other.
PATH_ERRORS = "surrogateescape"


def display_text(value):
    """``value`` rendered as text GTK can actually take.

    GTK strings must be valid UTF-8. A filename carrying a non-UTF-8 byte
    reaches us as a lone surrogate, and handing that to a label or a tooltip
    raises ``UnicodeEncodeError`` deep inside PyGObject -- which took the whole
    console page down with it: selecting the console rendered nothing at all
    (issue #214). The offending bytes are shown escaped instead. The name stays
    recognisable, and the path itself is never touched, so the game launches.
    """
    return str(value).encode("utf-8", "backslashreplace").decode("utf-8")

# Pre-rename data dir. The app was renamed Opemux -> OpenEmux; existing installs
# keep their config, library index, playlists and input profiles under this path.
LEGACY_CONFIG_DIR_NAME = ".opemux"
CONFIG_DIR_NAME = ".openemux"

#: Names of the per-store files that sit beside ``config.yaml``. Every one of
#: them used to be spelled out as ``Path.home() / ".openemux" / ...`` in the
#: module that owned it -- nine independent derivations of the same directory
#: (issue #239). A ``ConfigManager`` pointed elsewhere, as the tests point it,
#: still read and wrote play history and per-ROM core overrides under the
#: *real* home; they follow the chosen config dir now.
STORE_FILENAMES = {
    "config": "config.yaml",
    "playlists": "playlists",
    "input": "input",
    "runtime": "runtime",
    "states": "states",
    # Copies of each game's in-game save, one folder per game (issue 1168).
    "save_history": "save-history",
    # Screenshots taken in game (issue 1133), one folder per console.
    "screenshots": "screenshots",
    # Save states pinned under their game with a name (issue 1215).
    "starting_points": "starting-points",
    "bios": "bios",
    "shaders": "shaders.config",
    "cores": "cores.config",
    # Which optional cores (issue 1025) came from which openemux-cores
    # release, and their SHA-256: how a start knows one is out of date.
    "extra_cores": "extra_cores.json",
    # When each automatic online check last ran, and any Retry-After a
    # server asked for (issue 1423): a start asks again only once a week.
    "online_checks": "online_checks.json",
    "cartridge_colors": "cartridge_colors.config",
    "core_options": "core_options.config",
    # What the user changed inside RetroArch, per game (issue 1567).
    "retroarch_user": "retroarch_user.config",
    "achievements": "cheevos.config",
    # The Steam shortcuts OpenEmux made (issue 1164), and the SteamGridDB
    # API key, owner-only, kept apart from everything else.
    "steam": "steam.json",
    "steamgriddb": "steamgriddb.config",
    # What the library shows of RetroAchievements (issue 1026): hashes, the
    # consoles' game lists and the user's progress. Rebuilt from the network.
    "achievements_cache": "achievements.json",
    # Achievement badge images, downloaded on demand (issue 1026).
    "achievement_badges": "cache/achievement-badges",
    "play_history": "play_history.json",
    # When each session started and how long it lasted (issue 1457).
    "play_sessions": "play_sessions.json",
    # What the user knows about each game (issue 1023): the user's own
    # local game database, documented in docs/game-metadata.md.
    "game_metadata": "game_metadata.json",
    # Each game's cheats (issue 1042): name, codes and on/off, in order.
    "cheats": "cheats.json",
    # What is known about each game's file (issue 1272): the dump check's
    # checksums and, for the games holding the user's data, the fingerprint
    # that finds one moved in the file manager (issue 1209).
    "rom_files": "rom_files.json",
    # The two stores rom_files.json replaced, read once to migrate them.
    "rom_fingerprints": "rom_fingerprints.json",
    # Which memory card in its folder is each Dreamcast game's (issue 1213).
    "vmu_cards": "vmu_cards.json",
    # The game in libretro's cheat database the user picked by hand for a
    # ROM the automatic match got wrong (issue 1214).
    "cheat_picks": "cheat_picks.json",
    # The base ROM the user picked for each ROM patch (issue 1169).
    "rom_patch_bases": "rom_patch_bases.json",
    # Where the library was left (issue #383). Its own file because it is
    # written on every view change; config.yaml is not.
    "session": "session.json",
    # The journal of each console-folder rename or merge (issue 1147): what
    # finishes one a crash interrupted, and what undoes one.
    "folder_ops": "folder-ops",
    "artwork_index": "artwork-index",
    # The No-Intro / Redump dump list, extracted from the package (issue 1211).
    "identity_index": "identity-index",
    "rom_identity": "rom_identity.json",
    "cartridge_cache": "cache/cartridges",
    # Shells generated for a custom cartridge color (issue 983), one per
    # console and color. Not under cache/: housekeeping prunes that by age,
    # and a pruned shell is a fresh render on the main thread.
    "cartridge_frames": "cartridge_frames",
    # The user's own themes, one folder each (issue 1011).
    "themes": "themes",
    # Theme backgrounds, dimmed and blurred for the screen (issue 1012):
    # rebuilt from the theme's own image whenever missing, so pruning is safe.
    "theme_backgrounds": "cache/theme-backgrounds",
    # Wallpapers: the person's own picture behind a built-in or ready-made
    # theme's library, one per theme id (issue 1235).
    "wallpapers": "wallpapers",
    # Custom bezel images, one per console (issue #507).
    "bezels": "bezels",
    # Share nearby's device identity: id, key and certificate (issue #587).
    "share": "share",
    # AI agents' access to the running app (issue 1031): the token that
    # proves an ``openemux-mcp`` process is this user's.
    "agents": "agents",
    # A restored library backup (issue 1461): what the next start swaps in,
    # what "Undo the last restore" brings back, and the games still waited for.
    "library_restore": "library-restore",
}


#: The file the Windows portable ``.zip`` ships beside ``OpenEmux.exe`` and the
#: installer never does (issue #766). Its presence is the whole question.
PORTABLE_MARKER = "portable.txt"

#: The folder, beside the marker, that holds everything a portable install
#: writes. One name so a user can see -- and back up, or wipe -- all of it.
PORTABLE_DATA_DIR = "data"


def portable_root():
    """The folder of a portable Windows install, or ``None``.

    Portable means the ``.zip``: :data:`PORTABLE_MARKER` sits in the project
    root, which the launcher exports as the folder holding ``OpenEmux.exe``.
    Without it -- the installer, a source checkout under MSYS2 -- the app keeps
    the user-profile paths it always had. Linux never asks the disk at all.
    """
    if not IS_WINDOWS:
        return None
    return _portable_root_at(str(get_project_root()))


@functools.lru_cache(maxsize=None)
def _portable_root_at(root):
    """Looked up once per process: the marker does not come and go mid-run."""
    root = Path(root)
    return root if (root / PORTABLE_MARKER).is_file() else None


def portable_data_dir(name):
    """``<portable root>/data/<name>``, or ``None`` off a portable install."""
    root = portable_root()
    if root is None:
        return None
    return root / PORTABLE_DATA_DIR / name


def to_stored_path(path):
    """``path`` the way a store writes it to disk.

    A USB stick gets whatever drive letter Windows hands it, so a portable
    install writes a path inside its own folder relative to it, with forward
    slashes -- ``data/roms/SFC/game.sfc`` -- and :func:`from_stored_path` puts
    it back under wherever the folder is today (issue #767). A path outside the
    folder (ROMs on another disk) stays absolute. Everywhere else this is
    ``str(path)``, so the installer and Linux write exactly what they always
    wrote.
    """
    return _to_stored(path, portable_root())


def _to_stored(path, root):
    """:func:`to_stored_path` against an already looked-up ``root``.

    The batch helpers below look the root up once per file: it is
    ``get_project_root()`` underneath, a ``resolve()`` per call, and a
    playlist holds one path per ROM.
    """
    text = str(path)
    if root is None or not text:
        return text
    candidate = Path(text)
    if not candidate.is_absolute():
        return text
    try:
        relative = candidate.relative_to(root)
    except ValueError:
        return text
    if ".." in relative.parts:
        return text
    return relative.as_posix()


def from_stored_path(value):
    """A path read from a store, as the absolute path the app works with.

    The other half of :func:`to_stored_path`: a relative value resolves against
    the current portable root. An absolute one written before paths were
    stored relative still points at the folder's old location; when that
    location is gone (or is another portable folder this one was copied from)
    and the same ``data/...`` tail exists under the current root, the current
    one is returned, so a config written by the first portable release
    survives the move too. Outside portable mode the value
    comes back untouched.
    """
    return _from_stored(value, portable_root())


def _from_stored(value, root):
    """:func:`from_stored_path` against an already looked-up ``root``."""
    if root is None or not value:
        return value
    text = str(value)
    candidate = Path(text)
    if not candidate.is_absolute():
        return str(root / candidate)
    try:
        candidate.relative_to(root)
    except ValueError:
        return _relocated(candidate, root) or text
    return text


def _relocated(path, root):
    """``path`` moved under ``root``, if it lived in a portable folder now gone.

    Split at a ``data`` component: what is before it is where the portable
    folder used to be, what follows is where the file sits inside it. Only
    when the file is there under the current folder and the old one is gone,
    or is itself a portable folder -- a copy made while the old stick was
    still plugged in follows the copy, not the original. A ROM folder that
    merely has ``data`` in its name, on a disk that is still there, is left
    alone.
    """
    parts = path.parts
    for index in range(1, len(parts)):
        if parts[index].casefold() != PORTABLE_DATA_DIR:
            continue
        old_root = Path(*parts[:index])
        moved = root.joinpath(*parts[index:])
        if not moved.exists():
            continue
        if not old_root.exists() or (old_root / PORTABLE_MARKER).is_file():
            return str(moved)
    return None


def with_stored_keys(mapping):
    """A copy of ``mapping`` whose keys -- ROM paths -- are in stored form.

    For the stores keyed by ROM path (per-game cores, shaders, cartridge
    colours, play history): in memory the keys stay the scanner's absolute
    paths, on disk they go through :func:`to_stored_path`.
    """
    root = portable_root()
    return {_to_stored(key, root): value for key, value in mapping.items()}


def read_path_lines(list_file):
    """The paths in a ``.list`` file, one per line, as absolute paths.

    Blank lines are skipped and order and duplicates are kept: each caller
    decides what a duplicate means. Raises ``OSError`` like ``open`` does.
    """
    root = portable_root()
    with open(list_file, "r", encoding="utf-8", errors=PATH_ERRORS) as handle:
        lines = [line.strip() for line in handle]
    return [_from_stored(line, root) for line in lines if line]


def write_path_lines(list_file, paths):
    """Write ``paths`` to a ``.list`` file in their stored form, atomically."""
    root = portable_root()
    atomic_write_lines(
        list_file, [_to_stored(path, root) for path in paths], errors=PATH_ERRORS
    )


def default_config_dir():
    """Where the app keeps its own data.

    The one place that answers it. ``XDG_CONFIG_HOME`` and ``XDG_DATA_HOME``
    are deliberately *not* consulted yet -- moving an existing install's data
    is a migration, not a rename -- but when they are, this is the single site
    that changes, and ``migrate_legacy_config_dir`` above is the pattern. A
    portable Windows install keeps it inside its own folder (issue #766).
    """
    portable = portable_data_dir("openemux")
    if portable is not None:
        return portable
    return profile_config_dir()


def profile_config_dir():
    """The config dir in the user profile, where the installer keeps it.

    What :func:`default_config_dir` answers off a portable install. A portable
    one asks for it to offer bringing that data along (issue #768).
    """
    return Path.home() / CONFIG_DIR_NAME


def profile_roms_dir():
    """The default ROM folder in the user profile, portable install or not."""
    return get_real_home() / "games" / "roms"


def default_roms_path():
    """The ROM folder a fresh config starts with.

    ``~/games/roms`` in the *real* home (a Flatpak's ``$HOME`` is its sandbox),
    or the portable folder's own ``data/roms``.
    """
    portable = portable_data_dir("roms")
    if portable is not None:
        return portable
    return profile_roms_dir()


def store_path(name, config_dir=None):
    """The default path of one store, under ``config_dir`` or the app's own.

    ``name`` is a key of :data:`STORE_FILENAMES`; an unknown one is a typo,
    and raising beats silently writing to a path nobody meant.
    """
    base = Path(config_dir) if config_dir is not None else default_config_dir()
    return base / STORE_FILENAMES[name]


def sqlite_readonly_uri(path):
    """The ``uri=True`` name that opens the SQLite file at ``path`` read-only.

    The path is percent-escaped. Pasted in raw, a ``#`` or ``?`` in a folder
    name ends the path early, ``mode=ro`` is lost with the rest, and SQLite
    creates the shortened path read-write beside the real one (issue 1435).
    """
    return _sqlite_readonly_uri(Path(path).absolute())


def _sqlite_readonly_uri(absolute_path):
    """The URI of an absolute path, always with an empty authority.

    ``Path.as_uri()`` turns a Windows share (``\\\\nas\\home\\x.db``) into
    ``file://nas/home/x.db``, and SQLite refuses any authority but an empty
    one or ``localhost`` ("invalid uri authority"). Written after ``file://``
    with a leading ``/``, a share keeps its server in the path
    (``file:////nas/home/x.db``) and a drive reads ``file:///C:/x.db``.
    """
    posix = absolute_path.as_posix()
    if not posix.startswith("/"):
        posix = "/" + posix
    return f"file://{quote(posix, safe='/:')}?mode=ro"


def bytecode_cache_dir():
    """Where an install that cannot write beside its own sources caches bytecode.

    Deliberately not under :func:`default_config_dir`, and deliberately not
    under :func:`get_real_home`. This is derived data: rebuilt from the sources
    whenever it is missing, correct to delete at any moment, and worthless to
    back up -- which is the definition of ``XDG_CACHE_HOME``. Inside a Flatpak
    that resolves to the sandbox's own cache, so ``flatpak uninstall
    --delete-data`` takes it away with everything else the app left behind,
    and no bytecode of a sandboxed install is left sitting in the real home.
    """
    return user_cache_dir() / "openemux" / "bytecode"


def user_cache_dir():
    """The per-user cache root: ``%LOCALAPPDATA%``, ``$XDG_CACHE_HOME`` or ``~/.cache``.

    A portable install's is ``data/cache`` inside its folder, which is also
    what ``main.prepare_process`` points ``XDG_CACHE_HOME`` at, so GLib's
    answer and this one agree.
    """
    portable = portable_data_dir("cache")
    if portable is not None:
        return portable
    if IS_WINDOWS:
        base = os.environ.get("LOCALAPPDATA")
        return Path(base) if base else Path.home() / "AppData" / "Local"
    base = os.environ.get("XDG_CACHE_HOME")
    return Path(base) if base else Path.home() / ".cache"


def migrate_legacy_config_dir():
    """One-time migration of the pre-rename ``~/.opemux`` data dir to ``~/.openemux``.

    Runs on startup before anything touches the config directory, so an install
    that predates the OpenEmux rename keeps its library, playlists, input
    profiles and config. Uses ``Path.home()`` to match
    :func:`default_config_dir`.

    Two steps: (1) move the whole data dir when only the legacy one exists;
    (2) repair absolute paths baked into ``config.yaml`` that still point at the
    legacy dir (e.g. ``library.playlists_dir``), so a moved install resolves its
    data under the new location instead of recreating an empty legacy dir.

    Not for a portable install: its data was never in the profile, and moving
    a folder there is exactly what it promises not to do (issue #766).
    """
    if portable_root() is not None:
        return
    home = Path.home()
    legacy = home / LEGACY_CONFIG_DIR_NAME
    current = home / CONFIG_DIR_NAME
    if legacy.is_dir() and not current.exists():
        try:
            legacy.rename(current)
        except OSError:
            shutil.move(str(legacy), str(current))
    _repair_legacy_paths_in_config(legacy, current)


def _repair_legacy_paths_in_config(legacy, current):
    """Rewrite absolute ``legacy`` paths stored inside ``current/config.yaml``.

    ``.opemux`` is not a substring of ``.openemux``, so a plain text replace of
    the legacy dir prefix is unambiguous and idempotent (no-op once repaired).
    """
    config_file = current / "config.yaml"
    if not config_file.is_file():
        return
    try:
        text = config_file.read_text(encoding="utf-8")
    except OSError:
        return
    needle = str(legacy)
    if needle not in text:
        return
    atomic_write_text(config_file, text.replace(needle, str(current)))


def is_running_in_appimage():
    return bool(os.environ.get("APPIMAGE") or os.environ.get("APPDIR"))


def is_running_in_flatpak():
    """True when running inside a Flatpak sandbox."""
    return bool(os.environ.get("FLATPAK_ID")) or os.path.exists("/.flatpak-info")


def flatpak_retroarch_dir():
    """RetroArch's own data folder inside the OpenEmux Flatpak, or ``None`` elsewhere.

    The Flatpak bundles RetroArch and runs it in the same sandbox (issue
    1558), where it keeps its config, cores and system folder under
    ``$XDG_CONFIG_HOME/retroarch``: the sandbox's own
    ``~/.var/app/<app id>/config/retroarch``, which is RetroArch's default
    there. Not ``Path.home() / ".config"``: inside a Flatpak that is a
    different folder from ``XDG_CONFIG_HOME``.
    """
    if not is_running_in_flatpak():
        return None
    config_home = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(config_home) / "retroarch"


def get_real_home():
    """The user's real home directory.

    Inside a Flatpak sandbox ``$HOME`` points at the per-app private dir
    (``~/.var/app/<id>``), while the user's real home — where the ROM library
    and ``~/.openemux`` live — is the passwd entry, reachable
    because the manifest grants ``--filesystem=home``. Outside Flatpak this
    equals ``Path.home()``.
    """
    if is_running_in_flatpak():
        try:
            import pwd

            pw = pwd.getpwuid(os.getuid())
            if pw and pw.pw_dir:
                return Path(pw.pw_dir)
        except Exception:
            pass
    return Path.home()


def get_project_root():
    env_root = os.environ.get("OPENEMUX_PROJECT_ROOT")
    if env_root:
        return Path(env_root).expanduser().resolve()

    appdir = os.environ.get("APPDIR")
    if appdir:
        bundled_root = Path(appdir) / "usr" / "lib" / "openemux"
        if bundled_root.exists():
            return bundled_root.resolve()

    if is_running_in_flatpak():
        return Path("/app")

    return Path(__file__).resolve().parents[3]


def resolve_project_path(path_value):
    path = Path(path_value).expanduser()
    if path.is_absolute():
        return path
    return get_project_root() / path
