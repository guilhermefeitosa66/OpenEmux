"""Where every offered file would go, and whether it goes at all.

The receiver's decisions, made before anything is written: each item of an
offer is mapped to a target path computed here (a name from the wire is only
ever a suffix), checked against what the library already has under the
conflict policy for its kind, and the bytes still to come are checked against
the free space of every filesystem they would land on. Nothing here writes;
``receive.IncomingTransfer`` carries a plan out.

Defaults, per kind (the caller overrides any of them, per kind or per item):

* a ROM the library already has, byte for byte, is skipped; one with the
  same name and other content is kept beside it under a free name;
* a battery save is compared by content, never by date (issue 1222,
  ``save_sync``): identical is skipped, a new one placed, one this device has
  not changed since the last agreement replaced (save history keeps the old
  one), one the sender has not changed skipped, and anything else is a
  conflict the user decides -- keep mine, take theirs or keep both;
* a save state never replaces one here: a different one goes to a free slot,
  and with none free it is skipped;
* the saves and states of a game running here are left alone;
* a cover or label the library already has is skipped: the user's own art wins;
* a BIOS file goes to the console's BIOS folder under the receiver's catalog
  spelling; the same file already there is skipped, and a different one is
  kept -- the local BIOS wins unless the user picks "Replace" (issue 677).
"""

import hashlib
import logging
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from openemux.core import dreamcast_vmu, library_layout
from openemux.core.arcade import is_arcade
from openemux.core.archives import ARCHIVE_EXTENSIONS
from openemux.core.bios_catalog import bios_files_dir
from openemux.core.bios_importer import canonical_bios_names
from openemux.core.save_backup import (
    ON_COLLISION_KEEP_BOTH,
    ON_COLLISION_NEWEST,
    ON_COLLISION_OVERWRITE,
    ON_COLLISION_SKIP,
    SHARE_COLLISION_POLICIES,
    should_replace,
)
from openemux.core.save_states import list_states
from openemux.core.scraper import COVER_ART, LABEL_ART, SUPPORTED_COVER_EXTS, find_local_art
from openemux.core.share import save_sync
from openemux.core.share.manifest import (
    AUTO_SLOT,
    _auto_state,
    is_main_rom,
    is_receivable_name,
    validate_items,
)
from openemux.core.share.protocol import (
    KIND_BATTERY_SAVE,
    KIND_BIOS,
    KIND_COVER,
    KIND_LABEL,
    KIND_ROM,
    KIND_STATE,
    MAX_FILE_NAME_BYTES,
    OUTCOME_IDENTICAL,
    OUTCOME_KEPT_LOCAL,
    OUTCOME_PLACED,
    OUTCOME_REPLACED,
    SkipReason,
)
from openemux.core.systems import SYSTEM_IDS, get_supported_extensions, resolve_system_id

logger = logging.getLogger(__name__)

ACTION_SEND = "send"
ACTION_SKIP = "skip"

#: What the user answers a save conflict with (issue 1222).
CHOICE_KEEP_MINE = "keep_mine"
CHOICE_TAKE_THEIRS = "take_theirs"
#: The more recently saved one is the one the game loads; the other goes
#: into save history. Either way nothing is lost.
CHOICE_KEEP_BOTH = "keep_both"
CHOICES = (CHOICE_KEEP_MINE, CHOICE_TAKE_THEIRS, CHOICE_KEEP_BOTH)
#: A conflict nobody answered yet: never on the wire, the offer cannot be
#: accepted while one is left.
REASON_UNDECIDED = "undecided"

#: Saves and states follow ``save_sync`` and the slot rule, not a policy;
#: theirs are listed for the callers that still pass one per kind.
DEFAULT_POLICIES = {
    KIND_ROM: ON_COLLISION_KEEP_BOTH,
    KIND_BATTERY_SAVE: ON_COLLISION_NEWEST,
    KIND_STATE: ON_COLLISION_KEEP_BOTH,
    KIND_COVER: ON_COLLISION_SKIP,
    KIND_LABEL: ON_COLLISION_SKIP,
    KIND_BIOS: ON_COLLISION_SKIP,
}
#: Kept free on every filesystem after the transfer.
SPACE_RESERVE = 64 * 1024 * 1024
#: Folder names the scanner treats as something else (art, BIOS).
_RESERVED_DIRS = {"covers", "labels", "bios"}
_ART_SUFFIXES = {f".{ext}" for ext in SUPPORTED_COVER_EXTS}
_ART_DIRS = {KIND_COVER: COVER_ART, KIND_LABEL: LABEL_ART}
#: The order a commit places things in; the receive side relies on it.
COMMIT_ORDER = (KIND_ROM, KIND_BATTERY_SAVE, KIND_STATE, KIND_COVER, KIND_LABEL, KIND_BIOS)
STATE_KEEP_BOTH_SLOTS = range(1, 10)
#: What a target name leaves free of the 255 bytes a file name may take: the
#: stage's temporary name (``.<name>.XXXXXXXX.tmp``) adds 14 bytes to it, and
#: a replaced file moved aside (``.<name>.share-old-<offer id>``) 34.
NAME_HEADROOM = 34

ROM_NEW = "new"
ROM_KEPT_BOTH = "kept_both"
ROM_REPLACED = "replaced"
ROM_EXISTING = "existing"
ROM_ABSENT = "absent"
#: ROM outcomes after which the game's metadata is applied in full.
ROM_PLACED = (ROM_NEW, ROM_KEPT_BOTH)


@dataclass
class Decision:
    item_id: str
    kind: str
    action: str
    reason: str = None
    target: Path = None
    policy: str = None
    replaces: Path = None
    size: int = 0
    mtime: float = 0
    sha256: str = None
    name: str = ""
    game_id: str = ""
    #: A battery save's outcome, told to the sender (issue 1222).
    outcome: str = None
    #: Uploaded into save history only: the user kept the save here.
    history_only: bool = False
    #: The save's sync record key, recorded once the transfer succeeds.
    sync_key: str = None


@dataclass
class Conflict:
    """A received save the user has to decide about (issue 1222)."""

    item_id: str
    game_id: str
    title: str
    console: str
    name: str
    #: The save here, or ``None`` (a ROM that only matched by name).
    local: Path
    local_mtime: float
    incoming_mtime: float
    #: The receiver's ROM matched by name only: the save may not load.
    rom_mismatch: bool = False


@dataclass
class PlayTime:
    """A game's play time on both sides of a transfer (issue 1336).

    ``sender`` and ``sender_base`` come from the manifest, ``receiver`` and
    ``receiver_base`` from this device; ``key`` names the game in the sync
    record (``None``: nothing is recorded).
    """

    sender: int
    sender_base: int
    receiver: int
    receiver_base: int
    key: str = None

    def merged(self):
        return save_sync.merge_play_time(self.sender, self.receiver, self.sender_base, self.receiver_base)

    def answer(self, game_id):
        entry = {"id": game_id, "playtime_seconds": self.receiver}
        if self.receiver_base is not None:
            entry["playtime_base_seconds"] = self.receiver_base
        return entry


@dataclass
class GamePlan:
    game_id: str
    console: str
    title: str
    metadata: dict
    rom_status: str = ROM_ABSENT
    rom_path: Path = None
    decisions: list = field(default_factory=list)
    #: Why the rest of the game is skipped when its ROM is ``absent``.
    absent_reason: str = SkipReason.USER_UNCHECKED
    conflicts: list = field(default_factory=list)
    #: A saves-only game whose ROM here matched by name, not content.
    rom_mismatch: bool = False
    #: The sync record's name for the game's ROM, once known.
    identity: str = None
    #: The game's play time, merged once received; ``None`` when it is not.
    play_time: PlayTime = None


def state_compatible(state, catalog):
    """A state loads only in the exact core that made it: name and version, both known."""
    return catalog.find_by_identity(state.get("core", ""), state.get("core_version", "")) is not None


def _fits(name):
    return len(name.encode("utf-8")) + NAME_HEADROOM <= MAX_FILE_NAME_BYTES


def free_stem(stem, paths_for, taken, blocked=None):
    """``stem``, or ``stem (2)``, ``stem (3)``... -- the first whose paths are all free.

    ``paths_for(candidate)`` lists the paths a candidate would occupy; a path
    is free when nothing exists there and no other decision of the same plan
    reserved it, so two incoming games never pick the same name. ``blocked``
    rules a candidate out on its own terms.
    """
    candidate, n = stem, 1
    while True:
        paths = paths_for(candidate)
        free = all(not os.path.lexists(p) and p not in taken for p in paths)
        if free and not (blocked and blocked(candidate)):
            return candidate
        n += 1
        candidate = f"{stem} ({n})"


def free_name(directory, stem, suffix, taken):
    directory = Path(directory)
    return directory / (free_stem(stem, lambda s: [directory / f"{s}{suffix}"], taken) + suffix)


def _same_content(path, item):
    try:
        if path.stat().st_size != item["size"]:
            return False
        if "sha256" not in item:
            return True
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest() == item["sha256"]
    except OSError:
        return False


def _inside(target, base):
    try:
        Path(target).resolve().relative_to(Path(base).resolve())
        return True
    except ValueError:
        return False


class ReceivePlan:
    def __init__(self, games, reserve=SPACE_RESERVE, peer_id=None):
        self.games = games
        self.reserve = reserve
        #: The sender's device id: whose sync record the agreed saves go to.
        self.peer_id = peer_id

    def decisions(self):
        return [decision for game in self.games for decision in game.decisions]

    def to_send(self):
        """The ``send`` decisions, in commit order: ROM parts, saves, states, art."""
        sends = [d for d in self.decisions() if d.action == ACTION_SEND]
        return sorted(sends, key=lambda d: COMMIT_ORDER.index(d.kind))

    def conflicts(self):
        return [conflict for game in self.games for conflict in game.conflicts]

    def undecided(self):
        """The conflicts still without an answer; Accept waits for them."""
        return [d for d in self.decisions() if d.reason == REASON_UNDECIDED]

    def answer_games(self):
        """This device's play time of every game that merges it (issue 1336)."""
        return [game.play_time.answer(game.game_id) for game in self.games if game.play_time is not None]

    def answer_items(self):
        answer = []
        for decision in self.decisions():
            entry = {"id": decision.item_id, "action": decision.action}
            if decision.action == ACTION_SKIP:
                entry["reason"] = decision.reason
            if decision.outcome is not None:
                entry["outcome"] = decision.outcome
            answer.append(entry)
        return answer

    def space_check(self):
        """``[{path, needed, free, ok}]``, one per filesystem the files land on."""
        groups = {}
        for decision in self.to_send():
            ancestor = decision.target.parent
            while not ancestor.exists():
                ancestor = ancestor.parent
            device = os.stat(ancestor).st_dev
            group = groups.setdefault(device, {"path": str(ancestor), "needed": 0})
            group["needed"] += decision.size
        checks = []
        for group in groups.values():
            free = shutil.disk_usage(group["path"]).free
            checks.append({**group, "free": free, "ok": group["needed"] + self.reserve <= free})
        return checks

    def ok_to_accept(self, checks=None):
        return all(check["ok"] for check in (self.space_check() if checks is None else checks))


def find_local_rom(roms_dir, console, match):
    """``(path, exact)`` of this library's copy of a saves-only game, or ``None``.

    Searched in every folder of the console (issue 1147), by content first
    -- same size and SHA-256, whatever the file is called -- then by name
    alone (``exact`` false: another version, the save may not load).
    """
    roms = {ext.lower() for ext in get_supported_extensions(console)} | set(ARCHIVE_EXTENSIONS)
    by_name = None
    for folder in library_layout.console_dirs(roms_dir, console):
        for path in sorted(folder.rglob("*")):
            relative = path.relative_to(folder).parts
            if any(part.startswith(".") or part.lower() in _RESERVED_DIRS for part in relative[:-1]):
                continue
            if path.suffix.lower() not in roms or path.name.startswith(".") or not path.is_file():
                continue
            try:
                if path.stat().st_size == match["size"] and save_sync.file_sha256(path) == match["sha256"]:
                    return path, True
            except OSError:
                continue
            if by_name is None and path.name.lower() == match["name"].lower():
                by_name = path
    return (by_name, False) if by_name is not None else None


def _hash_or_none(path):
    try:
        return save_sync.file_sha256(path)
    except OSError:
        return None


class _Planner:
    def __init__(self, roms_dir, states_dir, catalog, policies, overrides, unchecked,
                 sync=None, peer_id=None, running=(), choices=None, find_rom=None, play_seconds=None):
        self.roms_dir = Path(roms_dir)
        self.play_seconds = play_seconds
        self.states_dir = Path(states_dir)
        self.catalog = catalog
        self.sync = sync
        self.peer_id = peer_id
        self.running = {str(path) for path in running}
        self.choices = {k: v for k, v in (choices or {}).items() if v in CHOICES}
        self.find_rom = find_rom or (lambda console, match: find_local_rom(self.roms_dir, console, match))
        self.policies = dict(DEFAULT_POLICIES)
        self.policies.update({k: v for k, v in (policies or {}).items() if v in SHARE_COLLISION_POLICIES})
        self.overrides = {k: v for k, v in (overrides or {}).items() if v in SHARE_COLLISION_POLICIES}
        self.unchecked = set(unchecked)
        self.taken = set()

    def policy(self, item):
        return self.overrides.get(item["id"], self.policies[item["kind"]])

    def skip(self, plan, item, reason, **extra):
        plan.decisions.append(Decision(
            item["id"], item.get("kind", ""), ACTION_SKIP, reason,
            name=item.get("name", ""), game_id=plan.game_id, sha256=item.get("sha256"), **extra,
        ))

    def send(self, plan, item, target, base, policy=None, replaces=None, **extra):
        if not _fits(target.name) or not _inside(target, base):
            return self.skip(plan, item, SkipReason.INVALID_ITEM)
        if not extra.get("history_only"):
            self.taken.add(target)
        plan.decisions.append(Decision(
            item["id"], item["kind"], ACTION_SEND, None, target, policy, replaces,
            item["size"], item["mtime"], item.get("sha256"), item["name"], plan.game_id, **extra,
        ))

    # -- a game ----------------------------------------------------------

    def plan_game(self, validated):
        console = resolve_system_id(validated.console)
        plan = GamePlan(validated.game_id, console, validated.title, validated.metadata)
        for item_id, reason in validated.rejected.items():
            self.skip(plan, {"id": item_id}, reason)
        items = validated.items
        if console not in SYSTEM_IDS:
            for item in items:
                self.skip(plan, item, SkipReason.UNSUPPORTED_CONSOLE)
            return plan
        if validated.game_id in self.unchecked:
            self.unchecked.update(item["id"] for item in items)
        roms = [item for item in items if item["kind"] == KIND_ROM]
        if not items:
            return plan
        if validated.match is not None:
            found = self.find_rom(console, validated.match)
            if found is None:
                plan.absent_reason = SkipReason.MISSING_GAME
                stem = rom_dir = final_stem = None
            else:
                local, exact = found
                plan.rom_status, plan.rom_path, plan.rom_mismatch = ROM_EXISTING, local, not exact
                if exact:
                    plan.identity = save_sync.rom_identity(local, validated.match["size"], validated.match["sha256"])
                stem, rom_dir, final_stem = Path(validated.match["name"]).stem, local.parent, local.stem
        else:
            main = next(item for item in roms if is_main_rom(item))
            if not self._valid_rom_unit(console, main, roms):
                for item in items:
                    self.skip(plan, item, SkipReason.INVALID_ITEM)
                return plan
            stem, rom_dir, final_stem = self.plan_rom(plan, console, main, roms)
            plan.identity = self._identity(plan, main)
            sender_identity = self._sender_identity(main)
        running = plan.rom_path is not None and str(plan.rom_path) in self.running
        art_title = validated.title
        if plan.rom_status == ROM_KEPT_BOTH and Path(main["name"]).suffix.lower() not in ARCHIVE_EXTENSIONS:
            art_title = final_stem
        for item in items:
            if item["kind"] == KIND_ROM:
                continue
            if item["id"] in self.unchecked:
                self.skip(plan, item, SkipReason.USER_UNCHECKED)
            elif item["kind"] == KIND_BIOS:
                # A console's BIOS is no part of the game: it goes whatever
                # became of the ROM.
                self.plan_bios(plan, console, item)
            elif plan.rom_status == ROM_ABSENT:
                self.skip(plan, item, plan.absent_reason)
            elif running and item["kind"] in (KIND_BATTERY_SAVE, KIND_STATE):
                self.skip(plan, item, SkipReason.GAME_RUNNING)
            elif item["kind"] == KIND_BATTERY_SAVE:
                self.plan_save(plan, console, item, stem, rom_dir, final_stem)
            elif item["kind"] == KIND_STATE and plan.rom_mismatch:
                # Another version of the game here: its states would not load.
                self.skip(plan, item, SkipReason.INCOMPATIBLE_STATE)
            elif item["kind"] == KIND_STATE:
                self.plan_state(plan, console, item, final_stem)
            else:
                self.plan_art(plan, console, item, art_title)
        if validated.match is None and validated.game_id not in self.unchecked and not running:
            plan.play_time = self._play_time(plan, validated.metadata, sender_identity)
        return plan

    @staticmethod
    def _sender_identity(main):
        """The sync record's name for the sender's ROM, or ``None`` when it cannot be told."""
        if main["size"] > save_sync.IDENTITY_HASH_LIMIT or main.get("sha256"):
            return save_sync.rom_identity(Path(main["name"]), main["size"], main.get("sha256"))
        return None

    def _play_time(self, plan, metadata, sender_identity):
        """What merging the game's play time takes, or ``None`` when it is not merged.

        Only a whole game the user takes, whose ROM is here once received,
        with a valid ``playtime_seconds``; a game running here (left out by
        the caller) keeps its own. A file already here is merged only when
        it is the sender's ROM: one that merely shares its name (a collision
        skipped, the ROM unchecked) is another game, and keeps its time.
        """
        sender = metadata.get("playtime_seconds")
        if self.play_seconds is None or plan.rom_path is None or not save_sync.valid_play_seconds(sender):
            return None
        if plan.rom_status == ROM_EXISTING and (sender_identity is None or plan.identity != sender_identity):
            return None
        sender_base = metadata.get("playtime_base_seconds")
        if not save_sync.valid_play_seconds(sender_base):
            sender_base = None
        key = save_sync.play_key(plan.console, plan.identity) if plan.identity else None
        receiver_base = self.sync.play_base(self.peer_id, key) if self.sync is not None and key else None
        receiver = int(self.play_seconds(plan.rom_path))
        return PlayTime(sender, sender_base, receiver, receiver_base, key)

    @staticmethod
    def _identity(plan, main):
        """The sync record's name for the game's ROM, as it is here once received."""
        if plan.rom_path is None:
            return None
        if plan.rom_status in ROM_PLACED + (ROM_REPLACED,):
            # The file here will be the incoming one.
            return _Planner._sender_identity(main)
        try:
            return save_sync.rom_identity(plan.rom_path, plan.rom_path.stat().st_size)
        except OSError:
            return None

    @staticmethod
    def _valid_rom_unit(console, main, roms):
        suffix = Path(main["name"]).suffix.lower()
        role = (main.get("part") or {}).get("role")
        if role == "m3u":
            return suffix == ".m3u"
        accepted = {ext.lower() for ext in get_supported_extensions(console)} | set(ARCHIVE_EXTENSIONS)
        if suffix not in accepted:
            return False
        # A single-file game is its main file alone.
        return main.get("part") is not None or len(roms) == 1

    # -- the ROM unit ----------------------------------------------------

    def plan_rom(self, plan, console, main, roms):
        """Decide every part of the unit as one; returns the names the rest follow."""
        console_dir = self.console_dir(console)
        name = main["name"]
        stem, suffix = Path(name).stem, Path(name).suffix
        multi = main.get("part") is not None
        parts = [item for item in roms if item is not main]
        default_dir = console_dir / stem if multi else console_dir
        candidates = [default_dir / name] + ([console_dir / name] if multi else [])
        existing = next((path for path in candidates if path.is_file()), None)

        def finish(status, rom_path, rom_dir, final_stem):
            plan.rom_status, plan.rom_path = status, rom_path
            return stem, rom_dir, final_stem

        if main["id"] in self.unchecked:
            for item in roms:
                self.skip(plan, item, SkipReason.USER_UNCHECKED)
            if existing is None:
                return finish(ROM_ABSENT, None, None, stem)
            return finish(ROM_EXISTING, existing, existing.parent, stem)

        if existing is not None and all(
            _same_content(existing.parent / item["name"], item) for item in roms
        ):
            for item in roms:
                self.skip(plan, item, SkipReason.EXISTS_SKIP)
            return finish(ROM_EXISTING, existing, existing.parent, stem)

        policy = self.policy(main)
        if is_arcade(console) and policy == ON_COLLISION_KEEP_BOTH:
            # An arcade set cannot take another name: FinalBurn Neo opens it
            # by its set name (issue 1142). The one already here stays.
            policy = ON_COLLISION_SKIP
        taken_here = any(path in self.taken for path in candidates)
        def invalid():
            plan.absent_reason = SkipReason.INVALID_ITEM
            return finish(ROM_ABSENT, None, None, stem)

        if existing is None and not taken_here and not (multi and self._dir_blocked(default_dir, roms)):
            if not self.send_unit(plan, [(item, default_dir / item["name"]) for item in roms],
                                  console_dir, policy):
                return invalid()
            return finish(ROM_NEW, default_dir / name, default_dir, stem)

        if existing is not None and policy != ON_COLLISION_KEEP_BOTH:
            if policy == ON_COLLISION_SKIP or not should_replace(existing, main["mtime"], policy):
                for item in roms:
                    self.skip(plan, item, SkipReason.EXISTS_SKIP)
                return finish(ROM_EXISTING, existing, existing.parent, stem)
            pairs = [(item, existing.parent / item["name"]) for item in roms]
            if not self.send_unit(plan, pairs, console_dir, policy, replacing=True):
                return invalid()
            return finish(ROM_REPLACED, existing, existing.parent, stem)

        if is_arcade(console):
            # Its name is taken by another file of this offer.
            for item in roms:
                self.skip(plan, item, SkipReason.EXISTS_SKIP)
            plan.absent_reason = SkipReason.EXISTS_SKIP
            return finish(ROM_ABSENT, None, None, stem)

        # Keep both: the unit gets a free name; a multi-file unit also a free
        # folder. Its other parts keep their names -- the cue or m3u
        # references them by name.
        if multi:
            final_stem = free_stem(
                stem, lambda s: [console_dir / s, console_dir / f"{s}{suffix}"], self.taken,
                blocked=lambda s: s.lower() in _RESERVED_DIRS,
            )
            rom_dir = console_dir / final_stem
        else:
            final_stem = free_stem(stem, lambda s: [console_dir / f"{s}{suffix}"], self.taken)
            rom_dir = console_dir
        main_target = rom_dir / f"{final_stem}{suffix}"
        pairs = [(main, main_target)] + [(item, rom_dir / item["name"]) for item in parts]
        if not self.send_unit(plan, pairs, console_dir, ON_COLLISION_KEEP_BOTH):
            return invalid()
        if multi:
            self.taken.add(rom_dir)
        return finish(ROM_KEPT_BOTH, main_target, rom_dir, final_stem)

    def send_unit(self, plan, pairs, base, policy, replacing=False):
        """Send every part of a ROM unit, or none of them.

        A cue placed without one of its tracks is a broken game in the
        library, so one part that cannot go makes the whole unit
        ``invalid_item``. Returns whether the unit is sent.
        """
        if not all(_fits(target.name) and _inside(target, base) for _, target in pairs):
            for item, _ in pairs:
                self.skip(plan, item, SkipReason.INVALID_ITEM)
            return False
        for item, target in pairs:
            replaces = target if replacing and target.exists() else None
            self.send(plan, item, target, base, policy, replaces=replaces)
        return True

    def _dir_blocked(self, directory, roms):
        """A unit folder that cannot take this unit as it is named."""
        if directory.name.lower() in _RESERVED_DIRS or directory in self.taken:
            return True
        return any(os.path.lexists(directory / item["name"]) for item in roms)

    # -- saves, states, art ----------------------------------------------

    def console_dir(self, console):
        """Where this device keeps ``console``: its primary folder (issue 1147).

        The wire names the console, never a folder, so a game sent from a
        ``snes/`` folder lands in whatever folder holds Super Nintendo here.
        """
        return library_layout.console_dir(self.roms_dir, console)

    def resolve_conflict(self, plan, item, target, base, existing):
        """Send or skip an item whose target may be taken: a cover or a BIOS.

        ``existing`` is the local file the item would replace (it may sit at
        another path than ``target``: a cover with another extension).
        Keeping both means nothing for either -- the library shows one cover,
        a core loads one BIOS -- so ``keep_both`` skips.
        """
        if existing is None and target not in self.taken:
            return self.send(plan, item, target, base)
        if existing is None:
            return self.skip(plan, item, SkipReason.EXISTS_SKIP)
        policy = self.policy(item)
        if policy == ON_COLLISION_KEEP_BOTH:
            return self.skip(plan, item, SkipReason.EXISTS_SKIP)
        if policy == ON_COLLISION_SKIP or not should_replace(existing, item["mtime"], policy):
            return self.skip(plan, item, SkipReason.EXISTS_SKIP)
        return self.send(plan, item, target, base, policy, replaces=existing)

    def plan_save(self, plan, console, item, stem, rom_dir, final_stem):
        name = item["name"]
        suffix = Path(name).suffix.lower()
        rom_suffixes = {ext.lower() for ext in get_supported_extensions(console)}
        # A Dreamcast memory card is named after the disc, not the ROM
        # (issue 1213): it keeps that name, which is what Flycast looks for.
        card = console == dreamcast_vmu.CONSOLE and dreamcast_vmu.is_card_name(name)
        if (
            not (card or name.startswith(f"{stem}."))
            or suffix in rom_suffixes or suffix in _ART_SUFFIXES or suffix in (".cue", ".m3u")
        ):
            return self.skip(plan, item, SkipReason.INVALID_ITEM)
        if card and not name.startswith(f"{stem}."):
            suffix_here = name
            target = rom_dir / name
        else:
            suffix_here = name[len(stem):]
            target = rom_dir / f"{final_stem}{suffix_here}"
        base = rom_dir
        if target in self.taken:
            return self.skip(plan, item, SkipReason.EXISTS_SKIP)
        existing = target if target.is_file() else None
        sync_key = None
        if plan.identity is not None and not plan.rom_mismatch:
            sync_key = save_sync.record_key(console, plan.identity, suffix_here)
        incoming = item.get("sha256")
        local = _hash_or_none(existing) if existing is not None else None
        if existing is not None and local is None:
            return self.skip(plan, item, SkipReason.INVALID_ITEM)
        agreed = self.sync.base(self.peer_id, sync_key) if self.sync is not None and sync_key else None
        if agreed is None and save_sync.is_sha(item.get("base_sha256")):
            agreed = item["base_sha256"]
        case = save_sync.classify(local, incoming, agreed)
        if plan.rom_mismatch and case != save_sync.CASE_IDENTICAL:
            case = save_sync.CASE_CONFLICT
        sync = {"sync_key": sync_key}
        if case == save_sync.CASE_IDENTICAL:
            return self.skip(plan, item, SkipReason.IDENTICAL, outcome=OUTCOME_IDENTICAL, **sync)
        if case == save_sync.CASE_NEW:
            return self.send(plan, item, target, base, outcome=OUTCOME_PLACED, **sync)
        if case == save_sync.CASE_RECEIVER_UNCHANGED:
            return self.send(plan, item, target, base, replaces=existing, outcome=OUTCOME_REPLACED, **sync)
        if case == save_sync.CASE_SENDER_UNCHANGED:
            return self.skip(plan, item, SkipReason.RECEIVER_NEWER, outcome=OUTCOME_KEPT_LOCAL)
        plan.conflicts.append(Conflict(
            item["id"], plan.game_id, plan.title, console, target.name, existing,
            existing.stat().st_mtime if existing is not None else 0, item["mtime"], plan.rom_mismatch,
        ))
        choice = self.choices.get(item["id"])
        if choice == CHOICE_KEEP_BOTH:
            newer = existing is None or item["mtime"] > existing.stat().st_mtime
            choice = CHOICE_TAKE_THEIRS if newer else CHOICE_KEEP_MINE
        if choice == CHOICE_TAKE_THEIRS:
            outcome = OUTCOME_REPLACED if existing is not None else OUTCOME_PLACED
            return self.send(plan, item, target, base, replaces=existing, outcome=outcome, **sync)
        if choice == CHOICE_KEEP_MINE:
            return self.send(plan, item, target, base, outcome=OUTCOME_KEPT_LOCAL, history_only=True, **sync)
        return self.skip(plan, item, REASON_UNDECIDED)

    def plan_state(self, plan, console, item, final_stem):
        state = item["state"]
        if not state_compatible(state, self.catalog):
            return self.skip(plan, item, SkipReason.INCOMPATIBLE_STATE)
        console_states = self.states_dir / console
        slot = state["slot"]
        target = console_states / _state_name(final_stem, slot)
        # list_states takes a ROM path and keys on its stem; the dummy suffix
        # keeps a stem with dots in it whole.
        local_slots = {s.slot: s.path for s in list_states(console_states, f"{final_stem}.rom")}
        if target.exists():
            existing = target
        elif slot == AUTO_SLOT:
            existing = _auto_state(console_states, final_stem)
        else:
            existing = local_slots.get(slot)
        if existing is None and target not in self.taken:
            return self.send(plan, item, target, console_states)
        # A state never replaces one here (issue 1222): save history keeps
        # in-game saves only, so a replaced state could not come back.
        # The same state in any slot here (an earlier send put it in a free
        # one) is skipped too, or every send would fill another slot.
        here = set(local_slots.values())
        here.update(path for path in (existing, _auto_state(console_states, final_stem)) if path is not None)
        if item.get("sha256") and any(_hash_or_none(path) == item["sha256"] for path in sorted(here)):
            return self.skip(plan, item, SkipReason.IDENTICAL)
        for free in STATE_KEEP_BOTH_SLOTS:
            candidate = console_states / _state_name(final_stem, free)
            if free not in local_slots and not candidate.exists() and candidate not in self.taken:
                return self.send(plan, item, candidate, console_states, ON_COLLISION_KEEP_BOTH)
        return self.skip(plan, item, SkipReason.EXISTS_SKIP)

    def plan_art(self, plan, console, item, title):
        suffix = Path(item["name"]).suffix.lower()
        if suffix not in _ART_SUFFIXES or not is_receivable_name(f"{title}{suffix}"):
            return self.skip(plan, item, SkipReason.INVALID_ITEM)
        art_kind = _ART_DIRS[item["kind"]]
        base = self.console_dir(console) / art_kind
        target = base / f"{title}{suffix}"
        existing = target if target.exists() else find_local_art(self.roms_dir, console, title, art_kind)
        # Keeping both copies of a cover means nothing: the library shows one.
        self.resolve_conflict(plan, item, target, base, existing)


    def plan_bios(self, plan, console, item):
        canonical = canonical_bios_names(console).get(item["name"].lower())
        if canonical is None:
            return self.skip(plan, item, SkipReason.INVALID_ITEM)
        base = bios_files_dir(library_layout.bios_dir(self.roms_dir, console), console)
        target = base / canonical
        if target in self.taken or ("sha256" in item and _same_content(target, item)):
            # The same BIOS is already there (or already coming): nothing to
            # ask about, and nothing to upload. Only a hash says so: a
            # console's BIOS dumps share a size (every PS one is 512 KiB), so
            # one that comes without a hash is a conflict, never a match.
            return self.skip(plan, item, SkipReason.EXISTS_SKIP)
        if os.path.lexists(target) and not target.is_file():
            return self.skip(plan, item, SkipReason.INVALID_ITEM)
        existing = target if target.exists() else None
        # A core opens its BIOS by name: a second copy beside it is useless.
        self.resolve_conflict(plan, item, target, base, existing)


def _state_name(stem, slot):
    if slot == AUTO_SLOT:
        return f"{stem}.state.auto"
    return f"{stem}.state{slot}" if slot else f"{stem}.state"


def plan_receive(manifest, *, roms_dir, states_dir, catalog, policies=None, overrides=None,
                 unchecked=(), reserve=SPACE_RESERVE, sync=None, peer_id=None, running=(),
                 choices=None, find_rom=None, play_seconds=None):
    """Decide every item of ``manifest``; nothing is written.

    ``policies`` (``{kind: policy}``) replaces the defaults for a kind,
    ``overrides`` (``{item_id: policy}``) for one item, and ``unchecked``
    holds the game or item ids the user deselected. Policies are the
    ``save_backup`` ones: ``skip``, ``newest``, ``overwrite``, ``keep_both``;
    battery saves and states follow their own rules instead (issue 1222).

    ``sync`` (a ``save_sync.SyncStore``) and ``peer_id`` say which save
    each battery save was last agreed on; ``running`` names the ROMs whose
    saves are left alone; ``choices`` (``{item_id: CHOICE_*}``) answers the
    conflicts; ``find_rom(console, match)`` finds a saves-only game here.
    ``play_seconds(rom_path)`` reads a game's play time here: with it, each
    whole game's play time is merged once received (issue 1336).
    """
    planner = _Planner(roms_dir, states_dir, catalog, policies, overrides, unchecked,
                       sync, peer_id, running, choices, find_rom, play_seconds)
    games = [planner.plan_game(validated) for validated in validate_items(manifest)]
    return ReceivePlan(games, reserve, peer_id)


__all__ = [
    "ACTION_SEND", "ACTION_SKIP", "CHOICES", "CHOICE_KEEP_BOTH", "CHOICE_KEEP_MINE", "CHOICE_TAKE_THEIRS",
    "Conflict", "DEFAULT_POLICIES", "Decision", "GamePlan", "PlayTime", "ReceivePlan", "REASON_UNDECIDED",
    "ON_COLLISION_KEEP_BOTH", "ON_COLLISION_NEWEST", "ON_COLLISION_OVERWRITE", "ON_COLLISION_SKIP",
    "free_name", "free_stem", "plan_receive", "state_compatible",
]
