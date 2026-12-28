"""The system files a core reads from RetroArch's system folder (issue 1359).

The libretro PPSSPP core reads ``<system folder>/PPSSPP/``: ``compat.ini``
(its per-game fixes), ``ppge_atlas.zim`` (the font of the PSP's own dialogs:
saving, loading, messages), ``flash0/font/*.pgf`` (stand-ins for the PSP's
system fonts), ``lang/`` and ``shaders/``. Without ``compat.ini`` it starts
every game saying "Core system files missing, expect bugs.". The buildbot
publishes the folder as ``assets/system/PPSSPP.zip``, built from PPSSPP's own
``assets/`` (its own fonts and atlas: no Sony file is in it).

Where that folder has to be depends on which RetroArch launches and on its
``retroarch.cfg``, which only the launch knows. So the updater downloads the
pack once into OpenEmux's runtime folder (``system-packs/PPSSPP/``), and a
launch with the core puts it in the system folder it hands the core, the way
``gc_ipl`` places the GameCube IPL.

Only a copy OpenEmux put there is ever replaced: it carries
:data:`MARKER`, holding the SHA-256 of the zip it came from. A ``PPSSPP/``
folder without the marker is the user's: one that has ``compat.ini`` is left
exactly as it is; one that has not (empty, or started by hand) only gets the
files missing from it, nothing overwritten, and stays without the marker.

Dolphin's pack (issue 1513) is the buildbot's ``Dolphin.zip``, whose top
folder is ``dolphin-emu/``: ``Sys/`` holds the Gecko code handler
(``codehandler.bin``, without which RetroArch stops a Wii or GameCube game
with "Core file codehandler.bin missing!"), the game settings and title
databases, and Dolphin's own free stand-ins for the GameCube DSP ROMs and
fonts. No Nintendo file is in it. The same folder holds the GameCube IPL the
launch copies there (``gc_ipl``) and whatever the user adds, so a newer
Dolphin pack is copied over the old one instead of replacing the folder.

The OpenEmux Flatpak downloads the packs too: the RetroArch Flatpak it runs
brings its cores but not these files, and the sandbox may write its system
folder (``~/.var/app/org.libretro.RetroArch/config/retroarch/system``, in the
manifest). With no pack downloaded, a launch places nothing. No GTK.
"""

import hashlib
import logging
import os
import shutil
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from openemux.core import gc_ipl
from openemux.core.core_options import core_stem
from openemux.core.systems import resolve_system_id

logger = logging.getLogger(__name__)

#: The folder under OpenEmux's runtime folder the packs are kept in.
PACKS_DIRNAME = "system-packs"

#: In a pack OpenEmux installed: the SHA-256 of the zip it came from.
MARKER = ".openemux-pack"

#: What :func:`place` did.
INSTALLED = "installed"  # no folder there: ours copied in
UPDATED = "updated"  # our older copy there: ours copied over it
CURRENT = "current"  # our copy there, the same one: nothing to do
FILLED = "filled"  # the user's partial folder: only what it lacked copied
USER = "user"  # the user's own folder: left alone
ABSENT = "absent"  # no pack downloaded: nothing to place

_HASH_CHUNK = 1024 * 1024

#: Held while a pack is downloaded into the runtime folder and while a launch
#: copies it out, so neither sees the other's half-done folder.
PACK_LOCK = threading.Lock()

#: After a launch's download of a pack fails, the launches of the next ten
#: minutes do not wait on another try: offline, each would wait for nothing.
#: The start-up pass and the sweep still try.
LAUNCH_RETRY_SECONDS = 600

_launch_failures = {}


@dataclass(frozen=True)
class SystemPack:
    """One pack: the buildbot's ``assets/system/<name>.zip``, whose single
    top folder (``folder``, ``<name>/`` when not given) the core reads from
    its system folder."""

    name: str
    consoles: tuple
    core_stem: str
    #: The files a whole pack has, inside its folder; the first one is also
    #: what makes a folder without the marker the user's own.
    required: tuple
    folder: str = ""
    #: A newer pack is copied over the old copy, which keeps the files that
    #: are not the pack's, instead of replacing the folder whole.
    keeps_other_files: bool = False

    @property
    def top(self):
        """The folder of the zip, and of the core's system folder, it fills."""
        return self.folder or self.name


PPSSPP = SystemPack(
    name="PPSSPP",
    consoles=("PSP",),
    core_stem="ppsspp",
    required=("compat.ini", "ppge_atlas.zim"),
)

DOLPHIN = SystemPack(
    name="Dolphin",
    consoles=("GC", "WII"),
    core_stem="dolphin",
    required=("Sys/codehandler.bin", "Sys/GC/font_western.bin"),
    folder="dolphin-emu",
    keeps_other_files=True,
)

PACKS = (PPSSPP, DOLPHIN)


def packs_dir(runtime_dir):
    """The folder the downloaded packs are kept in."""
    return Path(runtime_dir) / PACKS_DIRNAME


def pack_dir(runtime_dir, pack):
    """The downloaded copy of ``pack``."""
    return packs_dir(runtime_dir) / pack.name


def has_pack(directory, pack):
    """Whether ``directory`` holds the files a whole ``pack`` has."""
    return all((Path(directory) / name).is_file() for name in pack.required)


def pack_ready(runtime_dir, pack):
    """Whether the downloaded copy of ``pack`` is whole and marked."""
    directory = pack_dir(runtime_dir, pack)
    return has_pack(directory, pack) and read_stamp(directory) is not None


def owed_packs(config_manager):
    """The packs still to download: none with the updater off.

    An install that predates them owes them too, and so does one whose copy
    was deleted: the start-up pass brings them down, like RetroArch's menu
    assets (issue 1108). A few ``stat`` calls, cheap enough for the main loop.
    """
    if not config_manager.get_retroarch_updater_settings().get("enabled", True):
        return []
    runtime_dir = config_manager.get_runtime_dir()
    return [pack for pack in PACKS if not pack_ready(runtime_dir, pack)]


def pack_for(console, core_filename):
    """The pack ``core_filename`` reads when it runs ``console``, or ``None``."""
    system_id = resolve_system_id(console) if console else None
    stem = core_stem(core_filename)
    for pack in PACKS:
        if system_id in pack.consoles and stem == pack.core_stem:
            return pack
    return None


def packs_of_cores(core_filenames):
    """The packs the cores named read, in :data:`PACKS` order."""
    stems = {core_stem(name) for name in core_filenames}
    return [pack for pack in PACKS if pack.core_stem in stems]


def launch_fetch_due(pack, now=None):
    """Whether a launch should try to download ``pack`` now."""
    failed_at = _launch_failures.get(pack.name)
    now = time.monotonic() if now is None else now
    return failed_at is None or now - failed_at >= LAUNCH_RETRY_SECONDS


def note_launch_fetch(pack, failed, now=None):
    """Remember how a launch's download of ``pack`` went."""
    if failed:
        _launch_failures[pack.name] = time.monotonic() if now is None else now
    else:
        _launch_failures.pop(pack.name, None)


def file_sha256(path):
    """The SHA-256 of ``path``, in hex: the stamp a pack's marker holds."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(_HASH_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_stamp(directory):
    """The stamp in ``directory``'s marker, or ``None`` without one."""
    try:
        return (Path(directory) / MARKER).read_text(encoding="utf-8").strip() or None
    except (OSError, UnicodeDecodeError):
        return None


def write_stamp(directory, stamp):
    """Mark ``directory`` as a pack OpenEmux installed, from ``stamp``."""
    # Bytes, not text: the same file on Windows, with no "\r".
    (Path(directory) / MARKER).write_bytes(f"{stamp}\n".encode("ascii"))


def _copy_files(source, target, overwrite):
    """Copy every file of ``source`` but the marker into ``target``.

    ``overwrite`` off copies only the files ``target`` lacks. Returns how
    many were copied.
    """
    copied = 0
    for folder, _dirs, files in os.walk(source):
        relative = Path(folder).relative_to(source)
        for name in files:
            if name == MARKER and relative == Path("."):
                continue
            destination = target / relative / name
            if not overwrite and destination.exists():
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(Path(folder) / name, destination)
            copied += 1
    return copied


def place(pack, runtime_dir, system_dir):
    """Put the downloaded ``pack`` in ``system_dir``, where its core reads it.

    Returns one of the outcomes above. An ``OSError`` (a read-only folder, a
    full disk) is the caller's: a launch logs it and goes on.
    """
    with PACK_LOCK:
        return _place(pack, runtime_dir, Path(system_dir))


def _place(pack, runtime_dir, system_dir):
    source = pack_dir(runtime_dir, pack)
    stamp = read_stamp(source)
    if stamp is None or not has_pack(source, pack):
        return ABSENT
    target = system_dir / pack.top
    if not target.exists():
        _swap_in(source, target, stamp)
        return INSTALLED
    if not target.is_dir():
        return USER
    current = read_stamp(target)
    if current == stamp:
        return CURRENT
    if current is not None:
        if pack.keeps_other_files:
            # Ours, but with files that are not the pack's (Dolphin's: the
            # IPL copies, the user's own): the new pack over the old one.
            _copy_files(source, target, overwrite=True)
            write_stamp(target, stamp)
            return UPDATED
        # Ours, from an older pack: replaced whole, so a file the new pack
        # dropped goes with the old copy.
        _swap_in(source, target, stamp)
        return UPDATED
    if (target / pack.required[0]).exists():
        return USER
    adopt = pack.keeps_other_files and _only_ipl_copies(target)
    _copy_files(source, target, overwrite=False)
    if adopt:
        # Started only by the GameCube IPL copies before the pack came:
        # marked now, so a newer pack reaches it too. A folder with anything
        # else in it was started by hand and stays the user's.
        write_stamp(target, stamp)
    return FILLED


#: What ``gc_ipl`` writes in ``dolphin-emu/``: the IPL copies and their record.
_IPL_COPIES = frozenset(
    {f"Sys/GC/{gc_ipl.RECORD_NAME}"}
    | {f"Sys/GC/{folder}/{gc_ipl.IPL_NAME}" for folder in gc_ipl.FOLDERS}
)


def _only_ipl_copies(target):
    """Whether every file in ``target`` is one ``gc_ipl`` wrote there."""
    for folder, _dirs, files in os.walk(target):
        relative = Path(folder).relative_to(target)
        for name in files:
            if (relative / name).as_posix() not in _IPL_COPIES:
                return False
    return True


def _swap_in(source, target, stamp):
    """Make ``target`` a whole, marked copy of ``source``.

    Built beside it and renamed into place: a copy cut half-way must not
    leave a folder that looks like the user's (``compat.ini`` and no marker).
    An older copy of ours is moved aside first and removed after.
    """
    staging = target.with_name(f".{target.name}.openemux-part")
    old = target.with_name(f".{target.name}.openemux-old")
    for leftover in (staging, old):
        shutil.rmtree(leftover, ignore_errors=True)
    try:
        staging.mkdir(parents=True)
        _copy_files(source, staging, overwrite=True)
        write_stamp(staging, stamp)
        if target.exists():
            target.replace(old)
        staging.replace(target)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
        shutil.rmtree(old, ignore_errors=True)
