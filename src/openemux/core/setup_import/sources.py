"""Where an old RetroArch or ES-DE setup lives (issue 1173).

The usual places are looked in, and each setup's own settings are read for
the folders it moved: RetroArch's ``retroarch.cfg`` and ES-DE's
``es_settings.xml``. A folder the user picks goes through the same code.

Default places:

* RetroArch on Linux: ``$XDG_CONFIG_HOME/retroarch`` (``~/.config/retroarch``)
  and the Flatpak's ``~/.var/app/org.libretro.RetroArch/config/retroarch``
  (EmuDeck uses the Flatpak). Playlists in ``playlists/``; runtime logs in
  ``runtime_log_directory``, or ``playlists/logs`` when that is empty.
* RetroArch on macOS: ``~/Library/Application Support/RetroArch/config``,
  with playlists in ``~/Documents/RetroArch/playlists`` (or under
  Application Support in portable mode, which the Steam build uses).
* ES-DE: ``$ESDE_APPDATA_DIR``, ``~/ES-DE``, and ``~/.emulationstation``
  from before 3.0.
"""

import os
from dataclasses import dataclass
from pathlib import Path

from openemux.core.platform import IS_MACOS
from openemux.core.setup_import import esde, retroarch
from openemux.core.setup_import.model import SOURCE_ESDE, SOURCE_RETROARCH

RETROARCH_FLATPAK = Path(".var/app/org.libretro.RetroArch/config/retroarch")
MACOS_SUPPORT = Path("Library/Application Support/RetroArch")
MACOS_DOCUMENTS = Path("Documents/RetroArch")


@dataclass
class RetroArchSetup:
    root: Path
    playlists: Path = None
    logs: Path = None
    favorites: Path = None
    kind: str = SOURCE_RETROARCH

    def collect(self):
        return retroarch.collect(self)


@dataclass
class EsdeSetup:
    root: Path
    gamelists: Path
    roms: Path = None
    media: Path = None
    kind: str = SOURCE_ESDE

    def collect(self):
        return esde.collect(self)


def default_home():
    """The home folder the usual places are under. Tests that build the
    real window point it at a throwaway one (``tests/isolated_home.py``)."""
    return Path.home()


def default_env():
    """The environment ``XDG_CONFIG_HOME`` and ``ESDE_APPDATA_DIR`` come from."""
    return os.environ


def _existing_dir(path):
    return path if path is not None and path.is_dir() else None


def retroarch_setup(config_dir, default_playlists=()):
    """The RetroArch setup whose ``retroarch.cfg`` is in ``config_dir``.

    ``default_playlists`` are where this platform puts the playlists when
    the config does not say, tried in order; ``config_dir/playlists`` last.
    None when there is neither a playlist folder nor a log folder.
    """
    config_dir = Path(config_dir)
    cfg = retroarch.read_cfg(config_dir / "retroarch.cfg")
    # A configured folder that is not there (a stale path, or ":/playlists"
    # relative to RetroArch's own app folder) falls back to the defaults.
    playlists = _existing_dir(retroarch.cfg_dir(cfg.get("playlist_directory")))
    if playlists is None:
        for candidate in (*default_playlists, config_dir / "playlists"):
            if candidate.is_dir():
                playlists = candidate
                break
    logs = _existing_dir(retroarch.cfg_dir(cfg.get("runtime_log_directory")))
    if logs is None and playlists is not None:
        logs = _existing_dir(playlists / "logs")
    if playlists is None and logs is None:
        return None
    favorites = None
    configured = cfg.get("content_favorites_path", "")
    candidates = [Path(configured).expanduser()] if configured and configured != "default" else []
    if playlists is not None:
        candidates.append(playlists / "builtin" / retroarch.FAVORITES_FILE)
    candidates.append(config_dir / retroarch.FAVORITES_FILE)
    for candidate in candidates:
        if candidate.is_file():
            favorites = candidate
            break
    return RetroArchSetup(config_dir, playlists, logs, favorites)


def esde_setup(data_dir, home=None):
    """The ES-DE setup in ``data_dir``, or None when it has no gamelists."""
    data_dir = Path(data_dir)
    gamelists = _existing_dir(data_dir / "gamelists")
    if gamelists is None:
        return None
    settings = {}
    for candidate in (data_dir / "settings" / "es_settings.xml", data_dir / "es_settings.xml"):
        if candidate.is_file():
            settings = esde.read_settings(candidate)
            break
    home = Path(home) if home is not None else default_home()
    roms = _setting_dir(settings.get("ROMDirectory")) or home / "ROMs"
    media = _setting_dir(settings.get("MediaDirectory")) or data_dir / "downloaded_media"
    return EsdeSetup(data_dir, gamelists, _existing_dir(roms), _existing_dir(media))


def _setting_dir(value):
    """A folder setting of ES-DE, or None for the default or one relative to
    ES-DE's own program folder (``%ESPATH%``), which cannot be known here."""
    value = (value or "").strip()
    if not value or "%ESPATH%" in value:
        return None
    return Path(value).expanduser()


def setup_from_folder(folder, home=None):
    """The setup in a folder the user picked, or None.

    ES-DE's data folder has ``gamelists``. A RetroArch folder has
    ``retroarch.cfg`` or ``playlists``, or is itself the playlist folder.
    """
    folder = Path(folder)
    found = esde_setup(folder, home)
    if found is not None:
        return found
    if (folder / "retroarch.cfg").is_file() or (folder / "playlists").is_dir():
        return retroarch_setup(folder)
    if any(folder.glob("*" + retroarch.PLAYLIST_SUFFIX)) or (folder / "logs").is_dir():
        return retroarch_setup(folder, default_playlists=(folder,))
    return None


def find_setups(home=None, env=None, macos=IS_MACOS):
    """Every setup found in the usual places, each folder once."""
    home = Path(home) if home is not None else default_home()
    env = default_env() if env is None else env
    found = []
    config_home = Path(env.get("XDG_CONFIG_HOME") or home / ".config")
    # Both: inside OpenEmux's own Flatpak, XDG_CONFIG_HOME is the sandbox's
    # config folder, and a native RetroArch's is still ~/.config/retroarch.
    candidates = [
        (retroarch_setup, (config_home / "retroarch",)),
        (retroarch_setup, (home / ".config" / "retroarch",)),
        (retroarch_setup, (home / RETROARCH_FLATPAK,)),
    ]
    if macos:
        candidates.append(
            (
                retroarch_setup,
                (
                    home / MACOS_SUPPORT / "config",
                    (home / MACOS_DOCUMENTS / "playlists", home / MACOS_SUPPORT / "playlists"),
                ),
            )
        )
    esde_dirs = [home / "ES-DE", home / ".emulationstation"]
    if env.get("ESDE_APPDATA_DIR"):
        esde_dirs.insert(0, Path(env["ESDE_APPDATA_DIR"]).expanduser())
    candidates.extend((esde_setup, (folder, home)) for folder in esde_dirs)
    seen = set()
    for make, args in candidates:
        setup = make(*args)
        if setup is None:
            continue
        key = os.path.realpath(setup.root)
        if key in seen:
            continue
        seen.add(key)
        found.append(setup)
    return found
