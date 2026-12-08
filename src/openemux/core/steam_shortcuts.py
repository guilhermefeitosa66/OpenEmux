"""Games in Steam's library as non-Steam shortcuts (issue 1164).

Steam keeps the shortcuts of an account in
``<Steam>/userdata/<account>/config/shortcuts.vdf`` (binary VDF, see
:mod:`openemux.core.steam_vdf`) and their artwork in ``config/grid/``, named
after the shortcut's app id. This module finds Steam and its accounts, builds
the command Steam runs for the package the user has, and writes the file.

Two rules hold for every write:

* **Only OpenEmux's own shortcuts change.** The caller passes the shortcuts
  OpenEmux made before (their app ids, by key); every other entry is written
  back exactly as it was read.
* **Steam is closed.** Steam reads the file when it starts and writes it back
  while it runs, so a change made under it can be lost. The caller asks the
  user, then :func:`shutdown_steam`; nothing here ever kills Steam.

Linux only for now (``SUPPORTED``). Steam keeps the same file on Windows and
macOS; what is missing there is telling whether Steam runs and closing it.

Widget-free, one test file: the repo's core-module convention.
"""

import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import zlib
from pathlib import Path

from openemux.core import steam_vdf
from openemux.core.atomic_write import atomic_write_bytes, atomic_write_text
from openemux.core.paths import get_project_root, get_real_home
from openemux.core.platform import IS_MACOS, IS_WINDOWS
from openemux.core.state_recovery import quarantine_state_file

logger = logging.getLogger(__name__)

#: Where "Add to Steam" is offered. Windows and macOS lack the running check
#: and the clean shutdown; the file and the command would be the same.
SUPPORTED = not IS_WINDOWS and not IS_MACOS

#: The tag every shortcut OpenEmux writes carries, so the user can tell them
#: apart in Steam.
TAG = "OpenEmux"

#: The owned-list key of the shortcut that opens OpenEmux itself.
APP_KEY = "openemux"

FLATPAK_STEAM_ID = "com.valvesoftware.Steam"
APP_ID = "io.github.guilhermefeitosa66.OpenEmux"

#: SteamID64 of account 0; an account id is the SteamID64 minus this.
STEAMID64_BASE = 76561197960265728

#: How long :func:`shutdown_steam` waits for Steam to exit (BoilR waits 20 s).
SHUTDOWN_WAIT_S = 20
SHUTDOWN_POLL_S = 0.5

#: Each artwork slot, and the suffix Steam reads it under in ``config/grid``.
ART_SUFFIXES = {
    "portrait": "p",
    "wide": "",
    "hero": "_hero",
    "logo": "_logo",
    "icon": "_icon",
}
ART_SLOTS = tuple(ART_SUFFIXES)

#: What Steam reads for artwork; anything else is converted to PNG first.
STEAM_IMAGE_EXTS = (".png", ".jpg", ".jpeg")
_ALL_ART_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".tga", ".ico")


class SteamError(Exception):
    """Steam's files could not be read or written."""


# ----- where Steam is --------------------------------------------------------

class SteamInstall:
    """A Steam folder, and whether it belongs to the Flatpak of Steam."""

    def __init__(self, root, flatpak=False):
        self.root = Path(root)
        self.flatpak = bool(flatpak)

    def __eq__(self, other):
        return isinstance(other, SteamInstall) and (self.root, self.flatpak) == (other.root, other.flatpak)

    def __repr__(self):
        return f"SteamInstall({str(self.root)!r}, flatpak={self.flatpak})"


def default_home():
    """The home Steam is looked for in: the user's real one, even in a Flatpak.

    One function so a test can point it at a throwaway folder: the suite
    must never read, let alone write, the developer's own Steam.
    """
    return get_real_home()


def _steam_root_candidates(home):
    home = Path(home)
    flatpak_home = home / ".var" / "app" / FLATPAK_STEAM_ID
    return (
        (home / ".steam" / "steam", False),
        (home / ".local" / "share" / "Steam", False),
        (flatpak_home / ".steam" / "steam", True),
        (flatpak_home / ".local" / "share" / "Steam", True),
    )


def find_installs(home):
    """Every Steam on this machine with a ``userdata`` folder, native first.

    ``~/.steam/steam`` is usually a link to ``~/.local/share/Steam``; the two
    are one install, listed once.
    """
    found, seen = [], set()
    for root, flatpak in _steam_root_candidates(home):
        if not (root / "userdata").is_dir():
            continue
        real = root.resolve()
        if real in seen:
            continue
        seen.add(real)
        found.append(SteamInstall(root, flatpak))
    return found


class Account:
    """A Steam account that signed in on this machine."""

    def __init__(self, account_id, name="", most_recent=False):
        self.id = str(account_id)
        self.name = name or self.id
        self.most_recent = bool(most_recent)

    def __repr__(self):
        return f"Account({self.id!r}, {self.name!r}, most_recent={self.most_recent})"


def list_accounts(install):
    """The accounts of ``install``: the last one signed in first.

    The folders under ``userdata`` are the accounts (``0`` is not one);
    ``config/loginusers.vdf`` gives their names and which signed in last.
    """
    userdata = install.root / "userdata"
    try:
        ids = sorted(p.name for p in userdata.iterdir() if p.is_dir() and p.name.isdigit() and p.name != "0")
    except OSError:
        return []
    names, recent = {}, set()
    try:
        text = (install.root / "config" / "loginusers.vdf").read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    users = steam_vdf.loads_text(text).get("users", {})
    for steamid, info in users.items() if isinstance(users, dict) else ():
        if not steamid.isdigit() or not isinstance(info, dict):
            continue
        account_id = str(int(steamid) - STEAMID64_BASE)
        names[account_id] = info.get("PersonaName") or info.get("AccountName") or ""
        if str(info.get("MostRecent", "0")) == "1":
            recent.add(account_id)
    accounts = [Account(i, names.get(i, ""), i in recent) for i in ids]
    accounts.sort(key=lambda a: not a.most_recent)
    return accounts


def pick_account(accounts, wanted=None):
    """The account to write to: ``wanted`` when it is there, else the last signed in."""
    for account in accounts:
        if account.id == str(wanted or ""):
            return account
    return accounts[0] if accounts else None


# ----- app ids ---------------------------------------------------------------

def shortcut_id(exe, name):
    """The app id Steam ROM Manager and BoilR give a shortcut: unsigned 32-bit.

    The same game always gets the same id, which is what lets artwork find
    its shortcut. ``exe`` is the entry's ``Exe`` as written, quotes included.
    """
    return zlib.crc32((exe + name).encode("utf-8")) | 0x80000000


def signed(appid):
    """``appid`` as the signed int32 the file stores."""
    appid = int(appid) & 0xFFFFFFFF
    return appid - 2 ** 32 if appid >= 2 ** 31 else appid


def unsigned(appid):
    return int(appid) & 0xFFFFFFFF


def rungameid(appid):
    """What ``steam://rungameid/`` takes to start the shortcut."""
    return (unsigned(appid) << 32) | 0x02000000


# ----- the command Steam runs ------------------------------------------------

_PLAIN_ARG = re.compile(r"^[A-Za-z0-9_@%+=:,./-]+$")


def quote_arg(arg):
    """One argument of Steam's launch options: bare when safe, else double-quoted."""
    arg = str(arg)
    if arg and _PLAIN_ARG.match(arg):
        return arg
    escaped = re.sub(r'(["\\$`])', r"\\\1", arg)
    return f'"{escaped}"'


class Launch:
    """What a shortcut runs: ``Exe``, ``StartDir`` and ``LaunchOptions``."""

    def __init__(self, exe, args=(), start_dir=None):
        self.program = str(exe)
        self.args = [str(a) for a in args]
        self.start_dir = str(start_dir) if start_dir else str(Path(self.program).parent)

    @property
    def exe(self):
        return f'"{self.program}"'

    @property
    def start_dir_value(self):
        return f'"{self.start_dir}"'

    @property
    def options(self):
        return " ".join(quote_arg(a) for a in self.args)

    def __eq__(self, other):
        return isinstance(other, Launch) and (self.exe, self.options, self.start_dir) == (
            other.exe, other.options, other.start_dir
        )

    def __repr__(self):
        return f"Launch({self.program!r}, {self.args!r}, {self.start_dir!r})"


def host_command(kind, environ=None, project_root=None, python=None, which=shutil.which):
    """``argv`` that starts this OpenEmux, as a program outside any sandbox sees it.

    The Flatpak is ``flatpak run``; the AppImage is the file itself, wherever
    it is today; a .deb/.rpm/AUR install is ``openemux`` on the PATH; a source
    checkout is Python with the checkout on ``PYTHONPATH`` (``env`` sets it,
    since Steam has no field for it).
    """
    from openemux.core.mcp import launch

    environ = os.environ if environ is None else environ
    if kind == launch.FLATPAK:
        return [which("flatpak") or "/usr/bin/flatpak", "run", APP_ID]
    if kind == launch.APPIMAGE and environ.get("APPIMAGE"):
        return [environ["APPIMAGE"]]
    if kind == launch.SYSTEM:
        return [which("openemux") or "/usr/bin/openemux"]
    root = Path(project_root if project_root is not None else get_project_root())
    return [
        which("env") or "/usr/bin/env",
        f"PYTHONPATH={root / 'src'}",
        python or sys.executable,
        "-m",
        "openemux.main",
    ]


def launch_for(argv, steam_flatpak=False):
    """The :class:`Launch` for ``argv``; a Flatpak Steam reaches the host through ``flatpak-spawn``.

    A Flatpak Steam can only run a host program with ``flatpak-spawn --host``,
    and only once the user lets it talk to Flatpak (the dialog says how).
    """
    argv = [str(a) for a in argv]
    if steam_flatpak:
        return Launch("/usr/bin/flatpak-spawn", ["--host", *argv], start_dir=Path.home())
    return Launch(argv[0], argv[1:])


def flatpak_steam_override():
    """The command a Flatpak Steam needs once before it can start OpenEmux."""
    return shlex.join(
        ["flatpak", "override", "--user", "--talk-name=org.freedesktop.Flatpak", FLATPAK_STEAM_ID]
    )


# ----- Steam running ---------------------------------------------------------

def _host_prefix(in_flatpak):
    return ["flatpak-spawn", "--host"] if in_flatpak else []


def steam_running(in_flatpak=False, proc=Path("/proc"), runner=subprocess.run):
    """Whether a Steam client process is running on this machine.

    A process named ``steam`` -- the client, native or the Flatpak's, which
    the host sees too. From inside OpenEmux's own Flatpak the sandbox sees
    none of the host's processes, so the host's ``pgrep`` answers.
    """
    if in_flatpak:
        try:
            result = runner(
                ["flatpak-spawn", "--host", "pgrep", "-x", "steam"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10, check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            logger.info("steam: running check failed: %s", exc)
            return False
        return result.returncode == 0
    try:
        entries = list(Path(proc).iterdir())
    except OSError:
        return False
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            if (entry / "comm").read_text().strip() == "steam":
                return True
        except OSError:
            continue
    return False


def steam_command(install, args=(), in_flatpak=False):
    """``argv`` that runs Steam's own client with ``args``."""
    if install.flatpak:
        base = ["flatpak", "run", FLATPAK_STEAM_ID]
    else:
        base = ["steam"]
    return [*_host_prefix(in_flatpak), *base, *args]


def shutdown_steam(install, in_flatpak=False, runner=subprocess.run, is_running=None,
                   sleep=time.sleep, wait_s=SHUTDOWN_WAIT_S):
    """Ask Steam to exit with ``steam -shutdown`` and wait for it. True once it is gone.

    Valve's documented way out. Never a signal: a Steam killed mid-write can
    leave the very file this module is about to change half written.
    """
    if is_running is None:
        def is_running():
            return steam_running(in_flatpak)
    try:
        runner(
            steam_command(install, ["-shutdown"], in_flatpak),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("steam: -shutdown failed: %s", exc)
        return False
    waited = 0.0
    while is_running():
        if waited >= wait_s:
            logger.warning("steam: still running %ss after -shutdown", wait_s)
            return False
        sleep(SHUTDOWN_POLL_S)
        waited += SHUTDOWN_POLL_S
    logger.info("steam: closed")
    return True


def start_steam(install, in_flatpak=False, popen=subprocess.Popen):
    """Start Steam again, detached, its output nowhere near ours."""
    try:
        popen(
            steam_command(install, (), in_flatpak),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            close_fds=True, start_new_session=True,
        )
    except OSError as exc:
        logger.warning("steam: could not be started again: %s", exc)
        return False
    return True


# ----- the shortcuts file ----------------------------------------------------

class Shortcut:
    """A shortcut OpenEmux wants in Steam.

    ``key`` is what the owned list remembers it by (the ROM's path, or
    :data:`APP_KEY`); ``art`` maps slots of :data:`ART_SLOTS` to image files.
    ``keep_only`` means "update it if it is still there": a game the user
    removed from Steam by hand is not put back by an update.
    """

    def __init__(self, key, name, launch, art=None, keep_only=False):
        self.key = str(key)
        # A NUL ends a string in the file: never part of a name.
        self.name = str(name).replace("\x00", "")
        self.launch = launch
        self.art = dict(art or {})
        self.keep_only = bool(keep_only)

    @property
    def appid(self):
        return shortcut_id(self.launch.exe, self.name)


def copy_image(source, target_stem):
    """Copy an image Steam can read; the path written.

    Raises :class:`SteamError` for a format Steam cannot read: the UI passes
    a converter of its own for those.
    """
    source = Path(source)
    ext = source.suffix.lower()
    if ext not in STEAM_IMAGE_EXTS:
        raise SteamError(f"Steam cannot read {ext} images")
    target = target_stem.with_name(target_stem.name + (".jpg" if ext == ".jpeg" else ext))
    shutil.copyfile(source, target)
    return target


class Report:
    """What a write did: shortcuts added, updated and removed; art that failed."""

    def __init__(self):
        self.added = []
        self.updated = []
        self.removed = []
        self.art_failed = []

    def __repr__(self):
        return (f"Report(added={self.added}, updated={self.updated}, "
                f"removed={self.removed}, art_failed={self.art_failed})")


#: The fields of a new shortcut, in the order Steam itself writes them.
def _new_entry(shortcut, appid):
    nodes = [
        steam_vdf.Node(steam_vdf.INT32, "appid", signed(appid)),
        steam_vdf.Node(steam_vdf.STRING, "AppName", shortcut.name),
        steam_vdf.Node(steam_vdf.STRING, "Exe", shortcut.launch.exe),
        steam_vdf.Node(steam_vdf.STRING, "StartDir", shortcut.launch.start_dir_value),
        steam_vdf.Node(steam_vdf.STRING, "icon", ""),
        steam_vdf.Node(steam_vdf.STRING, "ShortcutPath", ""),
        steam_vdf.Node(steam_vdf.STRING, "LaunchOptions", shortcut.launch.options),
        steam_vdf.Node(steam_vdf.INT32, "IsHidden", 0),
        steam_vdf.Node(steam_vdf.INT32, "AllowDesktopConfig", 1),
        steam_vdf.Node(steam_vdf.INT32, "AllowOverlay", 1),
        steam_vdf.Node(steam_vdf.INT32, "OpenVR", 0),
        steam_vdf.Node(steam_vdf.INT32, "Devkit", 0),
        steam_vdf.Node(steam_vdf.STRING, "DevkitGameID", ""),
        steam_vdf.Node(steam_vdf.INT32, "DevkitOverrideAppID", 0),
        steam_vdf.Node(steam_vdf.INT32, "LastPlayTime", 0),
        steam_vdf.Node(steam_vdf.STRING, "FlatpakAppID", ""),
        steam_vdf.Node(steam_vdf.STRING, "sortas", ""),
        steam_vdf.Node(steam_vdf.MAP, "tags", [steam_vdf.Node(steam_vdf.STRING, "0", TAG)]),
    ]
    return nodes


def _entry_appid(entry):
    value = steam_vdf.get(entry, "appid")
    return unsigned(value) if isinstance(value, int) else None


def _update_entry(entry, shortcut, appid):
    """Point an entry of ours at ``shortcut``; the user's own switches stay."""
    steam_vdf.put(entry, "appid", steam_vdf.INT32, signed(appid))
    steam_vdf.put(entry, "AppName", steam_vdf.STRING, shortcut.name)
    steam_vdf.put(entry, "Exe", steam_vdf.STRING, shortcut.launch.exe)
    steam_vdf.put(entry, "StartDir", steam_vdf.STRING, shortcut.launch.start_dir_value)
    steam_vdf.put(entry, "LaunchOptions", steam_vdf.STRING, shortcut.launch.options)
    tags = steam_vdf.find(entry, "tags")
    if tags is None or tags.kind != steam_vdf.MAP:
        steam_vdf.put(entry, "tags", steam_vdf.MAP, [steam_vdf.Node(steam_vdf.STRING, "0", TAG)])
    elif TAG not in [n.value for n in tags.value]:
        tags.value.append(steam_vdf.Node(steam_vdf.STRING, str(len(tags.value)), TAG))


class SteamLibrary:
    """One account's shortcuts file and artwork folder.

    ``convert(source, target_stem)`` writes an image Steam can read and
    returns its path; the default copies PNG and JPEG and refuses the rest.
    """

    def __init__(self, install, account_id, convert=copy_image):
        self.install = install
        self.account_id = str(account_id)
        self.convert = convert
        self.config_dir = install.root / "userdata" / self.account_id / "config"
        self.path = self.config_dir / "shortcuts.vdf"
        self.grid_dir = self.config_dir / "grid"

    def read(self):
        """The file's top-level nodes; an empty ``shortcuts`` map when there is no file."""
        try:
            data = self.path.read_bytes()
        except FileNotFoundError:
            return [steam_vdf.Node(steam_vdf.MAP, "shortcuts", [])]
        except OSError as exc:
            raise SteamError(f"{self.path} could not be read: {exc}") from exc
        try:
            nodes = steam_vdf.loads(data)
        except steam_vdf.VdfError as exc:
            raise SteamError(f"{self.path} is not a shortcuts file: {exc}") from exc
        if steam_vdf.find(nodes, "shortcuts") is None:
            nodes.append(steam_vdf.Node(steam_vdf.MAP, "shortcuts", []))
        return nodes

    def entries(self):
        """The shortcut maps, each a list of nodes."""
        return [n.value for n in steam_vdf.find(self.read(), "shortcuts").value if n.kind == steam_vdf.MAP]

    def present_ids(self):
        """The app ids in the file, unsigned."""
        return {i for i in (_entry_appid(e) for e in self.entries()) if i is not None}

    def write(self, nodes):
        """Write ``nodes`` atomically, keeping the previous file as ``.backup``."""
        self.config_dir.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            shutil.copyfile(self.path, self.path.with_name(self.path.name + ".backup"))
        atomic_write_bytes(self.path, steam_vdf.dumps(nodes))

    # -- artwork --------------------------------------------------------------
    def art_files(self, appid):
        """Every artwork file in ``grid`` for ``appid``."""
        appid = unsigned(appid)
        names = {f"{appid}{suffix}" for suffix in ART_SUFFIXES.values()}
        try:
            files = list(self.grid_dir.iterdir())
        except OSError:
            return []
        out = []
        for path in files:
            if path.suffix.lower() in _ALL_ART_EXTS and path.stem in names:
                out.append(path)
            elif path.name == f"{appid}.json":
                # The logo's position, which Steam writes beside it.
                out.append(path)
        return sorted(out)

    def remove_art(self, appid):
        """Every artwork file of ``appid``, gone."""
        for path in self.art_files(appid):
            try:
                path.unlink()
            except OSError as exc:
                logger.info("steam: art not removed: %s: %s", path, exc)

    def write_art(self, appid, slot, source):
        """Put ``source`` in ``grid`` as ``slot`` of ``appid``; its path there."""
        self.grid_dir.mkdir(parents=True, exist_ok=True)
        stem = self.grid_dir / f"{unsigned(appid)}{ART_SUFFIXES[slot]}"
        written = Path(self.convert(Path(source), stem))
        for path in self.art_files(appid):
            # By name: on MSYS2 a listed path and a joined one differ in their
            # separators, and the file just written would count as the old one.
            # Images only: ``<appid>.json`` (the logo position) shares the stem.
            if (path.stem == stem.name and path.name != written.name
                    and path.suffix.lower() in _ALL_ART_EXTS):
                path.unlink()
        return written

    # -- the write ------------------------------------------------------------
    def apply(self, shortcuts=(), remove_keys=(), owned=None):
        """Add or update ``shortcuts``, remove ``remove_keys``; ``(owned, Report)``.

        ``owned`` maps the key of each shortcut OpenEmux made to its app id;
        the returned copy is what the caller stores. Entries whose id is not
        in it are never touched.
        """
        owned = {str(k): unsigned(v) for k, v in (owned or {}).items()}
        report = Report()
        nodes = self.read()
        shortcuts_node = steam_vdf.find(nodes, "shortcuts")
        children = shortcuts_node.value
        ours = set(owned.values())
        by_id = {}
        for child in children:
            if child.kind == steam_vdf.MAP:
                appid = _entry_appid(child.value)
                if appid in ours:
                    by_id[appid] = child

        for key in remove_keys:
            appid = owned.pop(str(key), None)
            if appid is None:
                continue
            child = by_id.pop(appid, None)
            if child is not None:
                children.remove(child)
                report.removed.append(str(key))
            self.remove_art(appid)

        for shortcut in shortcuts:
            appid = shortcut.appid
            old_id = owned.get(shortcut.key)
            child = by_id.get(old_id) if old_id is not None else None
            if child is None and shortcut.keep_only:
                # Removed from Steam by hand: forgotten, not put back.
                owned.pop(shortcut.key, None)
                if old_id is not None:
                    self.remove_art(old_id)
                continue
            if child is None:
                child = steam_vdf.Node(steam_vdf.MAP, "", _new_entry(shortcut, appid))
                children.append(child)
                report.added.append(shortcut.key)
            else:
                _update_entry(child.value, shortcut, appid)
                report.updated.append(shortcut.key)
            if old_id is not None and old_id != appid:
                # A new name or a moved AppImage is a new id: the art follows.
                self._move_art(old_id, appid)
                by_id.pop(old_id, None)
            by_id[appid] = child
            owned[shortcut.key] = appid
            self._write_shortcut_art(child.value, shortcut, appid, report)

        for index, child in enumerate(children):
            child.key = str(index)
        self.write(nodes)
        logger.info("steam: shortcuts written: %r", report)
        return owned, report

    def _move_art(self, old_id, new_id):
        old, new = str(unsigned(old_id)), str(unsigned(new_id))
        for path in self.art_files(old_id):
            target = path.with_name(new + path.name[len(old):])
            try:
                path.replace(target)
            except OSError as exc:
                logger.info("steam: art not moved: %s: %s", path, exc)

    def _write_shortcut_art(self, entry, shortcut, appid, report):
        for slot, source in shortcut.art.items():
            if not source or not Path(source).is_file():
                continue
            try:
                written = self.write_art(appid, slot, source)
            except (OSError, SteamError, ValueError) as exc:
                logger.info("steam: art not written: %s %s: %s", shortcut.key, slot, exc)
                report.art_failed.append((shortcut.key, slot))
                continue
            if slot == "icon":
                steam_vdf.put(entry, "icon", steam_vdf.STRING, str(written))


# ----- what OpenEmux remembers -----------------------------------------------

class SteamStore:
    """The shortcuts OpenEmux made and the account they went to: ``steam.json``.

    ``shortcuts`` maps each key (a ROM path, or :data:`APP_KEY`) to its app
    id; ``art`` maps a ROM path to the SteamGridDB game and images chosen for
    it, so an update reuses them without searching again.
    """

    def __init__(self, path):
        self.path = Path(path)

    def load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError(f"not an object: {type(data).__name__}")
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            quarantine_state_file(self.path, exc)
            return {}
        return data

    def save(self, data):
        atomic_write_text(self.path, json.dumps(data, indent=2, sort_keys=True))

    def _section(self, data, name):
        value = data.get(name)
        return dict(value) if isinstance(value, dict) else {}

    # -- owned shortcuts --------------------------------------------------------
    def owned(self):
        shortcuts = self._section(self.load(), "shortcuts")
        return {str(k): unsigned(v) for k, v in shortcuts.items() if isinstance(v, int)}

    def set_owned(self, owned):
        data = self.load()
        data["shortcuts"] = {str(k): unsigned(v) for k, v in owned.items()}
        self.save(data)

    def is_added(self, key):
        return str(key) in self.owned()

    # -- the account -------------------------------------------------------------
    def account(self):
        return str(self.load().get("account") or "")

    def set_account(self, account_id):
        """Write to ``account_id`` from now on; each account keeps its own shortcuts.

        The owned list is the current account's: the one being left is put
        aside under ``other_accounts`` and the one chosen comes back from it,
        so its shortcuts can still be updated and removed after a switch.
        """
        data = self.load()
        new, old = str(account_id or ""), str(data.get("account") or "")
        if new != old:
            others = self._section(data, "other_accounts")
            if old:
                others[old] = self._section(data, "shortcuts")
                data["shortcuts"] = others.pop(new, {})
            data["other_accounts"] = others
        data["account"] = new
        self.save(data)

    # -- SteamGridDB choices -----------------------------------------------------
    def art_choice(self, key):
        choice = self._section(self.load(), "art").get(str(key))
        return dict(choice) if isinstance(choice, dict) else {}

    def set_art_choice(self, key, choice):
        data = self.load()
        art = self._section(data, "art")
        if choice:
            art[str(key)] = dict(choice)
        else:
            art.pop(str(key), None)
        data["art"] = art
        self.save(data)

    # -- a game renamed or moved ----------------------------------------------------
    def repath(self, old_path, new_path):
        """Follow a ROM to its new path: the next write updates its shortcut."""
        data = self.load()
        changed = False
        for name in ("shortcuts", "art"):
            section = self._section(data, name)
            if str(old_path) in section:
                section[str(new_path)] = section.pop(str(old_path))
                data[name] = section
                changed = True
        if changed:
            self.save(data)
        return changed
