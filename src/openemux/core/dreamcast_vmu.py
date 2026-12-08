"""One Dreamcast memory card per game (issue 1213).

Every Dreamcast launch asks Flycast for a card of the game's own in slot A1
(``reicast_per_content_vmus = "VMU A1"``); the other seven cards stay shared
in the BIOS folder's ``dc/``. Flycast writes the game's card in RetroArch's
save directory -- the game's own folder, since ``savefile_directory`` is
left at its default -- and names it after the disc's product id
(``T-8101N.A1.bin``), or after the ROM file when the disc has none. Every
disc of a multi-disc game shares one id, so they share one card.

The product id is in the disc's header, which OpenEmux cannot read from a
``.chd``. So the card is learned from the session instead: Flycast creates or
opens its card when the game loads, and the card that appeared or changed in
the game's folder while it ran is the game's. :class:`VmuCardStore` keeps
that link per ROM path, for save history, Share Nearby and a rename to find.

The saves already on the shared card (everything played before this) are
carried over once per game: before the game's first launch with a card of
its own, the shared card is copied beside it under the ROM's name. Flycast
reads a card under that name when none under the product id exists, writes
it out under the product id and deletes the old name (``getVmuPath`` in its
``shell/libretro/oslib.cpp``, the VMU setup in ``core/hw/maple/
maple_devs.cpp``). A game that already has a card keeps it, and the unused
copy is removed after the session. The shared card itself is never changed.

Widget-free, one test file: the repo's core-module convention.
"""

import hashlib
import json
import logging
import threading
from dataclasses import dataclass, field
from pathlib import Path

from openemux.core.atomic_write import atomic_write_bytes, atomic_write_text
from openemux.core.bios_catalog import bios_files_dir
from openemux.core.disc_sheets import same_file_key
from openemux.core.paths import from_stored_path, with_stored_keys
from openemux.core.state_recovery import quarantine_state_file
from openemux.core.systems import resolve_system_id

logger = logging.getLogger(__name__)

CONSOLE = "DC"
#: Flycast still names its options ``reicast_*`` (``CORE_OPTION_NAME`` in
#: ``libretro_core_option_defines.h``); values ``disabled``, ``VMU A1`` and
#: ``All VMUs``, read from ``libretro_core_options.h``.
PER_GAME_OPTION = "reicast_per_content_vmus"
PER_GAME_VALUE = "VMU A1"
CARD_SUFFIX = ".A1.bin"
SHARED_CARD = "vmu_save_A1.bin"
#: A VMU's flash: 128 KiB. A shared card larger than this is not one.
CARD_SIZE = 128 * 1024

STORE_VERSION = 1


def is_card_name(name):
    """Is ``name`` a per-game A1 card's file name (``<id>.A1.bin``)?"""
    name = str(name)
    return (
        len(name) > len(CARD_SUFFIX)
        and name.endswith(CARD_SUFFIX)
        and "/" not in name
        and "\\" not in name
        and not name.startswith(".")
    )


def stem_card_name(rom_path):
    """The card Flycast reads under the ROM's own name: ``<stem>.A1.bin``."""
    return f"{Path(rom_path).stem}{CARD_SUFFIX}"


def shared_card(bios_dir):
    """The shared A1 card Flycast keeps in the console's BIOS folder."""
    return bios_files_dir(Path(bios_dir), CONSOLE) / SHARED_CARD


def _holds_saves(path):
    """Does the card at ``path`` hold anything? An all-zero card is blank:
    Flycast formats it on load (the ``sum == 0`` check in its VMU setup)."""
    try:
        with open(path, "rb") as handle:
            data = handle.read(CARD_SIZE + 1)
    except OSError:
        return None
    if not data or len(data) > CARD_SIZE or not any(data):
        return None
    return data


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _file_digest(path):
    try:
        return _digest(Path(path).read_bytes())
    except OSError:
        return ""


def _cards(folder):
    """``{name: (size, mtime_ns)}`` of the A1 cards in ``folder``."""
    found = {}
    try:
        entries = list(Path(folder).iterdir())
    except OSError:
        return found
    for entry in entries:
        if not is_card_name(entry.name):
            continue
        try:
            stat = entry.stat()
        except OSError:
            continue
        if entry.is_file():
            found[entry.name] = (stat.st_size, stat.st_mtime_ns)
    return found


@dataclass
class CardSession:
    """What :meth:`VmuCardStore.prepare` saw before a launch."""

    rom_path: str
    folder: Path
    before: dict = field(default_factory=dict)
    #: The copy of the shared card put beside the game, if one was.
    seed: Path = None
    seed_digest: str = ""


class VmuCardStore:
    """Which card in its folder is each Dreamcast game's, in ``vmu_cards.json``.

    ``{"version": 1, "games": {rom path: {"card": name, "seeded": bool}}}``.
    ``card`` is the product-id card the game was seen to use; a card under
    the ROM's own name is never stored, since it is found by name anyway and
    a rename carries it. ``seeded`` is set once the shared card was copied
    for the game, so it is never copied twice.

    The launch worker, the poll, the share threads and the main loop all
    reach it: one lock around every read and write.
    """

    def __init__(self, path):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._games = self._load()

    # -- persistence -----------------------------------------------------
    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("games", {}), dict):
                raise ValueError("not a card store")
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            # The links come back after each game's next session, but the
            # "seeded" marks do not: keep the file for a look (issue #209).
            quarantine_state_file(self.path, exc)
            return {}
        games = {}
        for key, entry in data.get("games", {}).items():
            if not isinstance(entry, dict):
                continue
            card = entry.get("card")
            clean = {
                "card": card if isinstance(card, str) and is_card_name(card) else "",
                "seeded": entry.get("seeded") is True,
            }
            if clean["card"] or clean["seeded"]:
                games[from_stored_path(str(key))] = clean
        return games

    def _save(self):
        payload = {"version": STORE_VERSION, "games": with_stored_keys(self._games)}
        try:
            atomic_write_text(self.path, json.dumps(payload, indent=2, sort_keys=True))
        except OSError as exc:
            logger.warning("vmu cards not saved: %s", exc)

    def _set(self, rom_path, **changes):
        key = str(rom_path)
        entry = dict(self._games.get(key, {"card": "", "seeded": False}))
        entry.update(changes)
        if entry["card"] or entry["seeded"]:
            self._games[key] = entry
        else:
            self._games.pop(key, None)
        self._save()

    # -- queries ---------------------------------------------------------
    def card_name(self, rom_path):
        """The product-id card stored for the game, or ``""``."""
        with self._lock:
            return self._games.get(str(rom_path), {}).get("card", "")

    def seeded(self, rom_path):
        with self._lock:
            return self._games.get(str(rom_path), {}).get("seeded", False)

    def card_for(self, rom_path):
        """The game's card on disk, or ``None``: the stored one, else the
        one under the ROM's own name."""
        rom_path = Path(rom_path)
        stored = self.card_name(rom_path)
        for name in (stored, stem_card_name(rom_path)):
            if name and (rom_path.parent / name).is_file():
                return rom_path.parent / name
        return None

    def card_paths(self, rom_path):
        """``[card]`` or ``[]``: the shape Share Nearby takes."""
        card = self.card_for(rom_path)
        return [card] if card is not None else []

    def save_card_names(self, rom_path, console):
        """The card file names a game's save-history set follows (issue 1168).

        Only the stored product-id card: one under the ROM's name is already
        one of the game's same-stem saves.
        """
        if resolve_system_id(console) != CONSOLE:
            return ()
        name = self.card_name(rom_path)
        if name and name != stem_card_name(rom_path):
            return (name,)
        return ()

    def card_owners(self, card_path):
        """The games whose stored card is ``card_path``, sorted."""
        card_path = Path(card_path)
        # One spelling for both folders: on MSYS2 a listed path and a stored
        # one differ in their separators.
        folder = same_file_key(card_path.parent)
        with self._lock:
            return sorted(
                key for key, entry in self._games.items()
                if entry.get("card") == card_path.name and same_file_key(Path(key).parent) == folder
            )

    # -- writing ---------------------------------------------------------
    def link(self, rom_path, card_path):
        """Remember ``card_path`` as the game's card (a received one, a learned one)."""
        name = Path(card_path).name
        if not is_card_name(name):
            return
        if name == stem_card_name(rom_path):
            name = ""
        with self._lock:
            if self.card_name(rom_path) != name:
                self._set(rom_path, card=name)

    def repath(self, old_path, new_path):
        """Follow a renamed or moved game (#134, #1147, #1209)."""
        with self._lock:
            entry = self._games.pop(str(old_path), None)
            if entry is None:
                return
            self._games[str(new_path)] = entry
            self._save()

    def forget(self, rom_path):
        """Drop a deleted game's link. Its card stays: another disc may use it."""
        with self._lock:
            if self._games.pop(str(rom_path), None) is not None:
                self._save()

    def paths(self):
        """Every game with a stored link or a copied card."""
        with self._lock:
            return list(self._games)

    # -- around a session ------------------------------------------------
    def prepare(self, rom_path, bios_dir):
        """Before a launch: note the folder's cards, copy the shared card in
        if this game is owed it. Never raises; returns a :class:`CardSession`.
        """
        rom_path = Path(rom_path)
        session = CardSession(str(rom_path), rom_path.parent, _cards(rom_path.parent))
        try:
            with self._lock:
                if self.seeded(rom_path) or self.card_for(rom_path) is not None:
                    return session
                data = _holds_saves(shared_card(bios_dir))
                if data is None:
                    return session
                seed = rom_path.parent / stem_card_name(rom_path)
                atomic_write_bytes(seed, data)
                session.seed = seed
                session.seed_digest = _digest(data)
                self._set(rom_path, seeded=True)
                logger.info("vmu: shared card copied for %s -> %s", rom_path, seed)
        except OSError as exc:
            logger.warning("vmu: shared card not copied for %s: %s", rom_path, exc)
        return session

    def abandon(self, session):
        """The launch never started: undo the copy, so the next one makes it."""
        if session is None or session.seed is None:
            return
        with self._lock:
            if _file_digest(session.seed) == session.seed_digest:
                _remove(session.seed)
            self._set(session.rom_path, seeded=False)

    def settle(self, session):
        """After the session: learn the game's card, drop an unused copy.

        Returns the card's name, or ``""`` when nothing says which it is.
        """
        if session is None:
            return ""
        after = _cards(session.folder)
        seed_name = session.seed.name if session.seed is not None else None
        # A card another game is linked to is that game's, even when it
        # changed during this session (one received over Share Nearby, one
        # copied in by hand): taking it would put the other game's saves in
        # this one's history, where a restore would overwrite them.
        others = self._owned_by_others(session)
        changed = sorted(
            (name for name, seen in after.items()
             if name != seed_name and name not in others
             and session.before.get(name) != seen),
            key=lambda name: (after[name][1], name),
            reverse=True,
        )
        card = changed[0] if changed else ""
        if seed_name is not None and seed_name in after:
            if _file_digest(session.seed) == session.seed_digest:
                # Nothing wrote the copy: Flycast used a card of the game's
                # own (an earlier disc's), or the game saved nothing. It is
                # the shared card's bytes, which stay in the BIOS folder, so
                # it goes and the next launch copies it again. Kept, it would
                # pass for the game's card in its history and Share Nearby.
                with self._lock:
                    _remove(session.seed)
                    if not changed:
                        self._set(session.rom_path, seeded=False)
            else:
                # Flycast read and wrote the copy itself: a disc with no
                # product id, whose card is named after the ROM. Flycast
                # writes no other A1 card in a session, so this one wins
                # over anything else that changed in the folder.
                card = seed_name
        if card:
            self.link(session.rom_path, session.folder / card)
            logger.info("vmu: %s uses card %s", session.rom_path, card)
        return card

    def _owned_by_others(self, session):
        """Card names in the session's folder linked to another game."""
        folder = Path(session.folder)
        with self._lock:
            return {
                entry["card"] for key, entry in self._games.items()
                if entry.get("card") and key != session.rom_path and Path(key).parent == folder
            }

def _remove(path):
    try:
        Path(path).unlink()
    except FileNotFoundError:
        pass
    except OSError as exc:
        logger.warning("vmu: unused card copy left at %s: %s", path, exc)
