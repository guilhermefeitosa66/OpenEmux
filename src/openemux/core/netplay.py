"""Playing a two-player game with someone on the same network (issue 1075).

RetroArch already has netplay; this is what OpenEmux puts around it so two
people can use it safely without knowing RetroArch's menus:

* an allowlist of consoles and cores proven to stay in sync (the study in
  issue 830, section 2), kept here rather than read from the cores' ``.info``
  files, since a core that merely declares nothing passes that gate;
* the settings every session is forced onto -- never announced to the public
  lobby (RetroArch's default is to announce), no relay, no NAT traversal, one
  connection, no RetroArch password (the check decides who gets in: a stock
  RetroArch client always asks the person for one when the host sets it,
  issue 1105), and the actions that would break the session unbound;
* the one-time code both people type, and this computer's address;
* finding the same file in the joiner's library by its SHA-256;
* reading RetroArch's launch log while the session runs, since the log is
  the only place RetroArch says that the other player joined or left.

The exchange that checks the game before RetroArch connects lives in
``netplay_check``. Nothing here imports GTK.
"""

import hashlib
import logging
import os
import re
import secrets
import socket
from dataclasses import dataclass
from pathlib import Path

from openemux.core.platform import CORE_SUFFIX, core_stem
from openemux.core.systems import resolve_system_id

logger = logging.getLogger(__name__)

#: RetroArch's own netplay port, and the check channel's, right above it.
NETPLAY_PORT = 55435
CHECK_PORT = NETPLAY_PORT + 1

HOST = "host"
CLIENT = "client"

#: The consoles and cores that may be played together in v1: the ones the
#: study ran in a real session and saw stay connected (issue 830, section 2).
#: Core file stems, so the same table serves ``.so`` and ``.dll``.
ALLOWED_CORES = {
    "FC": ("nestopia_libretro", "fceumm_libretro", "mesen_libretro"),
    "SFC": ("snes9x_libretro",),
    "MD": ("genesis_plus_gx_libretro", "picodrive_libretro"),
    "SMS": ("genesis_plus_gx_libretro", "gearsystem_libretro"),
}

#: The one-time code: no 0/O, 1/I/L, so it reads back without doubt.
CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
CODE_LENGTH = 6

#: RetroArch's nickname field holds 32 bytes, the terminator included.
NICK_MAX = 31

#: The hotkeys whose actions break a session or are refused in one. Each is
#: unbound on the keyboard, the gamepad buttons, the axes and the mouse.
_BLOCKED_HOTKEYS = (
    "input_pause_toggle",
    "input_toggle_fast_forward",
    "input_hold_fast_forward",
    "input_toggle_slowmotion",
    "input_hold_slowmotion",
    "input_rewind",
)
#: Loading a state on the client throws that player out of the session (the
#: server refuses it and hangs up); on the host it is sent to the client.
_CLIENT_BLOCKED_HOTKEYS = ("input_load_state",)
_HOTKEY_VARIANTS = ("", "_btn", "_axis", "_mbtn")


def console_allowed(console):
    """Can games of ``console`` be played together at all?"""
    return resolve_system_id(console) in ALLOWED_CORES


#: The Android app names a core's file ``<stem>_android.so``
#: (``snes9x_libretro_android.so``); the stem is what both apps compare.
ANDROID_CORE_SUFFIX = "_android"


def core_id_stem(core_filename):
    """The core's platform-neutral stem: ``snes9x_libretro`` for every OS's file.

    The extension goes (``.so``, ``.dll``, ``.dylib``) and so does the Android
    app's ``_android`` after ``_libretro`` (``docs/NETPLAY_PROTOCOL.md``).
    """
    stem = core_stem(Path(core_filename or "").name)
    if stem.endswith("_libretro" + ANDROID_CORE_SUFFIX):
        stem = stem[: -len(ANDROID_CORE_SUFFIX)]
    return stem


def core_allowed(console, core_filename):
    """Is ``core_filename`` one of the cores ``console`` may be played on?"""
    if not core_filename:
        return False
    stems = ALLOWED_CORES.get(resolve_system_id(console), ())
    return core_id_stem(core_filename) in stems


def local_core_filename(core_filename):
    """The same core as this platform names its file: the host may run another OS, or Android."""
    return f"{core_id_stem(core_filename)}{CORE_SUFFIX}"


def allowed_core_names(console, display_name):
    """The allowed cores of ``console``, as ``display_name(filename)`` names them."""
    stems = ALLOWED_CORES.get(resolve_system_id(console), ())
    return [display_name(f"{stem}.so") for stem in stems]


# -- the one-time code ---------------------------------------------------------
def new_code(choice=secrets.choice):
    """A fresh code, ``CODE_LENGTH`` characters of ``CODE_ALPHABET``."""
    return "".join(choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


def normalize_code(text):
    """What was typed, as the code compares: upper case, no spaces or dashes."""
    return re.sub(r"[\s\-]", "", str(text or "")).upper()


def format_code(code):
    """The code as shown, in two groups of three: ``K7M-Q2P``."""
    code = normalize_code(code)
    half = len(code) // 2
    return f"{code[:half]}-{code[half:]}" if half else code


def mask_code(text):
    """What the code field shows for ``text``: ``K7P-4Q`` (issue 1105).

    Capitals, only the code's own characters, six at most, and a dash once
    there is a fourth -- so typing, deleting and pasting all read alike.
    """
    kept = [c for c in str(text or "").upper() if c in CODE_ALPHABET][:CODE_LENGTH]
    half = CODE_LENGTH // 2
    if len(kept) > half:
        kept.insert(half, "-")
    return "".join(kept)


def default_nick(hostname=socket.gethostname):
    """The name the other player sees: this computer's name, kept short and plain."""
    try:
        name = hostname()
    except OSError:
        name = ""
    name = re.sub(r"[^A-Za-z0-9 ._-]", "", name or "").strip()
    return (name or "OpenEmux")[:NICK_MAX]


def clean_nick(text):
    """A nickname that came over the network, made safe to show."""
    name = re.sub(r"[\x00-\x1f\x7f]", "", str(text or "")).strip()
    return name[:NICK_MAX]


# -- this computer's address ---------------------------------------------------
def _primary_address(socket_factory=socket.socket):
    """The address the default route leaves from; nothing is sent.

    A UDP ``connect`` only picks the route and the local address for it.
    """
    try:
        sock = socket_factory(socket.AF_INET, socket.SOCK_DGRAM)
    except OSError:
        return None
    try:
        sock.connect(("192.0.2.1", 9))
        address = sock.getsockname()[0]
    except OSError:
        return None
    finally:
        sock.close()
    if not address or address.startswith("127.") or address == "0.0.0.0":  # nosec B104 - a comparison; nothing binds here
        return None
    return address


def local_addresses(primary=_primary_address, others=None):
    """This computer's IPv4 addresses, the one to type first; ``[]`` if unknown."""
    if others is None:
        from openemux.core.share.discovery import local_ipv4_addresses

        others = local_ipv4_addresses
    found = []
    first = primary()
    if first:
        found.append(first)
    for address in others():
        if address not in found and not address.startswith("169.254."):
            found.append(address)
    return found


# -- the game file ---------------------------------------------------------------
def file_sha256(path, chunk_size=1 << 20):
    """SHA-256 of the file as it is on disk, the way both players must have it."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


#: Why the joiner's library has no game to join with.
MISSING_GAME = "missing_game"
DIFFERENT_GAME = "different_game"


def _title_key(text):
    return re.sub(r"[^a-z0-9]", "", str(text or "").lower())


def find_matching_rom(roms, sha256, size, title, digest=file_sha256):
    """``(rom, None)`` for the library entry with this exact file, else ``(None, reason)``.

    Only files of the same size are hashed, so a large library costs one or
    two reads. ``reason`` is ``DIFFERENT_GAME`` when a game of the same name is
    there in another version, ``MISSING_GAME`` otherwise.
    """
    for rom in roms:
        path = rom.get("path")
        try:
            if not path or os.path.getsize(path) != size:
                continue
            if digest(path) == sha256:
                return rom, None
        except OSError:
            continue
    wanted = _title_key(title)
    for rom in roms:
        names = (rom.get("name"), Path(rom.get("path") or "").stem)
        if wanted and any(_title_key(name) == wanted for name in names):
            return None, DIFFERENT_GAME
    return None, MISSING_GAME


# -- the launch ------------------------------------------------------------------
@dataclass(frozen=True)
class NetplayLaunch:
    """One side of a session, as the launcher needs it."""

    role: str
    code: str
    nick: str
    core_filename: str
    address: str = ""
    port: int = NETPLAY_PORT
    #: The host only: the joiner's name, as the check vouched for it.
    peer_nick: str = ""

    @property
    def is_client(self):
        return self.role == CLIENT

    def cli_args(self):
        """RetroArch's own flags for this side: ``--host`` or ``--connect``."""
        side = ["--connect", self.address] if self.is_client else ["--host"]
        return [*side, "--port", str(int(self.port)), "--nick", self.nick]

    def runtime_overrides(self):
        """The settings every session is forced onto, merged last into ``--appendconfig``."""
        overrides = {
            # RetroArch announces a hosted session to the public lobby by
            # default, with the game and the nickname, over plain HTTP.
            "netplay_public_announce": '"false"',
            "netplay_use_mitm_server": '"false"',
            "netplay_nat_traversal": '"false"',
            "netplay_max_connections": '"1"',
            "netplay_allow_slaves": '"false"',
            "netplay_start_as_spectator": '"false"',
            "netplay_allow_pausing": '"false"',
            # No password: a stock RetroArch client opens its own "Enter
            # netplay server password" dialog whenever the host demands one,
            # whatever the client's config says (issue 1105). The check
            # (the code) gates the host's game instead, and one connection
            # is allowed.
            "netplay_password": '""',
            "netplay_spectate_password": '""',
            "netplay_nickname": _quoted(self.nick),
            "netplay_ip_port": f'"{int(self.port)}"',
            "rewind_enable": '"false"',
            # RetroAchievements are out of scope for v1, and hardcore against
            # an older peer is paused by the protocol anyway.
            "cheevos_enable": '"false"',
            # A state loaded at start on the client is a load from the client.
            "savestate_auto_load": '"false"',
            "autosave_interval": '"0"',
        }
        blocked = _BLOCKED_HOTKEYS + (_CLIENT_BLOCKED_HOTKEYS if self.is_client else ())
        for hotkey in blocked:
            for variant in _HOTKEY_VARIANTS:
                overrides[f"{hotkey}{variant}"] = '"nul"'
        return overrides


def _quoted(value):
    """A cfg string value; quotes and line breaks cannot reach the file."""
    return '"' + re.sub(r'["\r\n]', "", str(value)) + '"'


# -- what RetroArch says during the session ---------------------------------
JOINED = "joined"
PEER_LEFT = "peer_left"
WRONG_PASSWORD = "wrong_password"
CONNECT_FAILED = "connect_failed"
#: On the host: someone other than the player the check let through joined.
INTRUDER = "intruder"

#: RetroArch 1.22.2's own lines (``intl/msg_hash_us.h``), as ``[Netplay] ...``
#: in the launch log. "You have joined" is said on both sides: on the host it
#: is the host taking player 1, so it only counts for the client.
_SELF_JOINED = re.compile(r"\[Netplay\] You have joined as player \d+")
_PEER_JOINED = re.compile(r"\[Netplay\] (?!You have)(.+) has joined as player \d+")
#: RetroArch renames a player whose name is the host's: ``name (2)``, the
#: name cut so the whole still fits the nickname field (``select_nickname``).
_RENAMED = re.compile(r"^(.*) \((\d+)\)$")


def same_player(reported, expected):
    """Is ``reported`` (RetroArch's name for who joined) the player named ``expected``?"""
    if reported == expected:
        return True
    renamed = _RENAMED.match(reported)
    if not renamed:
        return False
    base = renamed.group(1)
    return base == expected or (expected.startswith(base) and len(reported) == NICK_MAX)


_HOST_HANGUP = re.compile(
    r"\[Netplay\] (?:.+ has disconnected|A netplay client has disconnected"
    r"|Player .+ has left the game)"
)
_CLIENT_HANGUP = re.compile(r"\[Netplay\] Netplay disconnected")
_WRONG_PASSWORD = re.compile(r"\[Netplay\] Incorrect password")
_CONNECT_FAILED = re.compile(
    r"\[Netplay\] (?:Failed to connect to host|Failed to initialize netplay)"
)

#: Read at most this much new log per poll.
WATCH_CHUNK = 64 * 1024


class NetplayLogWatcher:
    """Turns new lines of a running launch's log into session events.

    Read incrementally, from where the last poll stopped. On the host, a
    hangup before anyone joined is not the other player leaving: it is the
    readiness probe, or someone with a wrong password, and is ignored.

    ``peer_nick`` (the host) is the name the check vouched for: a player
    joining under another name is someone else on the network who got to
    the open port first, reported as ``INTRUDER``. This is a tripwire, not
    a lock: RetroArch has no password here (issue 1105), so someone on the
    same network who guesses the joiner's name and connects in the seconds
    between the check and the real joiner is not told apart; the real
    joiner then finds the one slot taken. That is the same trust in one's
    own network the check itself rests on (``netplay_check``).
    """

    def __init__(self, log_path, role, peer_nick=""):
        self.log_path = log_path
        self.role = role
        self.peer_nick = clean_nick(peer_nick)
        self.joined = False
        self._offset = 0
        self._partial = ""

    def poll(self):
        """The events since the last call, in order; ``[]`` when nothing happened."""
        try:
            with open(self.log_path, "r", encoding="utf-8", errors="replace") as handle:
                handle.seek(self._offset)
                text = handle.read(WATCH_CHUNK)
                self._offset = handle.tell()
        except (OSError, TypeError):
            return []
        text = self._partial + text
        lines = text.split("\n")
        self._partial = lines.pop()
        events = []
        for line in lines:
            event = self._event(line)
            if event:
                events.append(event)
        return events

    def _event(self, line):
        if self.role == CLIENT:
            if _SELF_JOINED.search(line):
                self.joined = True
                return JOINED
            if _CLIENT_HANGUP.search(line):
                return PEER_LEFT if self.joined else CONNECT_FAILED
            if _WRONG_PASSWORD.search(line):
                return WRONG_PASSWORD
            if _CONNECT_FAILED.search(line):
                return CONNECT_FAILED
            return None
        joined = _PEER_JOINED.search(line)
        if joined:
            if self.peer_nick and not same_player(clean_nick(joined.group(1)), self.peer_nick):
                return INTRUDER
            self.joined = True
            return JOINED
        if self.joined and _HOST_HANGUP.search(line):
            return PEER_LEFT
        if _CONNECT_FAILED.search(line):
            return CONNECT_FAILED
        return None
