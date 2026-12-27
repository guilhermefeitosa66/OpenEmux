"""What a selection of games becomes on the wire, and the receiver's first look.

The sending side turns rom dicts (the scanner's ``{name, path, console}``)
into the manifest of ``docs/share-protocol.md`` section 10: every file a game
needs to be played on the other device, with the source path of each item
kept aside for the upload. The receiving side checks each game and item
beyond the envelope :func:`protocol.validate_manifest` already checked, so one
bad item is answered ``skip`` rather than failing the whole offer.

Pure apart from reading the files it describes; no GTK, no network.
"""

import hashlib
import logging
from dataclasses import dataclass, field
from pathlib import Path

from openemux.core import library_layout
from openemux.core.bios_catalog import bios_files_dir
from openemux.core.bios_importer import canonical_bios_names
from openemux.core.game_metadata import clean_fields
from openemux.core.save_backup import is_battery_save, save_name_matcher
from openemux.core.save_states import list_states
from openemux.core.disc_sheets import cue_references, folder_listed_files, gdi_references, m3u_entries
from openemux.core.scraper import COVER_ART, LABEL_ART, find_local_art
from openemux.core.share import save_sync
from openemux.core.share.protocol import (
    ITEM_KINDS,
    KIND_BATTERY_SAVE,
    KIND_BIOS,
    KIND_COVER,
    KIND_LABEL,
    KIND_ROM,
    KIND_STATE,
    MAIN_ROLES,
    MAX_ITEMS,
    PART_ROLES,
    ErrorCode,
    ShareError,
    SkipReason,
    is_hex,
    is_safe_file_name,
)
from openemux.core.systems import SYSTEM_IDS, resolve_system_id

logger = logging.getLogger(__name__)

#: Items up to this size carry a sha256. Bigger ones (disc images) rely on TLS
#: and an exact Content-Length: hashing a CHD of several GB before every send
#: would double the time.
HASH_LIMIT = 64 * 1024 * 1024
HASH_CHUNK = 1024 * 1024
#: Suffixes that make up a unit rather than a core's save beside it.
_UNIT_SUFFIXES = (".cue", ".gdi", ".m3u")
STATE_SLOTS = range(10)
AUTO_SLOT = "auto"


@dataclass
class Unit:
    """A ROM's files: the main one first, each with its role."""

    main: Path
    parts: list

    @property
    def multi(self):
        return len(self.parts) > 1


@dataclass
class BuiltManifest:
    manifest: dict
    sources: dict = field(default_factory=dict)
    excluded: list = field(default_factory=list)
    #: ``{game id: main file}``: what each game was built from. A saves-only
    #: game has no ROM item to say so.
    keys: dict = field(default_factory=dict)
    #: ``{item id: SaveSource}`` for every battery save, for the sync record.
    saves: dict = field(default_factory=dict)
    #: ``{item id: sync record key}``, once :func:`save_sync_keys` ran.
    save_keys: dict = field(default_factory=dict)
    #: ``{game id: play time record key}`` for every game whose play time
    #: travels (issue 1336), once :func:`save_sync_keys` ran.
    play_keys: dict = field(default_factory=dict)


@dataclass
class SaveSource:
    """Where a battery save item comes from: its game's console and ROM."""

    console: str
    rom: Path
    suffix: str


@dataclass
class ValidatedGame:
    """A manifest game after the receiver's structural check.

    ``items`` are the well-formed ones; ``rejected`` maps every other item id
    to the reason it is answered ``skip``.
    """

    game_id: str
    console: str
    title: str
    metadata: dict
    items: list
    rejected: dict
    #: A saves-only game (issue 1222): ``{name, size, sha256}`` of the
    #: sender's main ROM, which the receiver finds in its own library.
    match: dict = None


# -- units ---------------------------------------------------------------

def _is_bare(name):
    return bool(name) and "/" not in name and "\\" not in name and name not in (".", "..")


def _referenced(directory, names, role, parts):
    """Append ``names`` to ``parts``; ``False`` when one leaves the directory or is missing."""
    for name in names:
        path = directory / name
        if not _is_bare(name) or not path.is_file():
            return False
        if all(existing != path for existing, _ in parts):
            parts.append((path, role))
    return True


def collect_unit(rom):
    """The files a ROM is made of, or ``None`` when one is missing.

    A ``.cue`` brings every file it references (role ``bin``), and so does a
    Dreamcast ``.gdi`` (its main file has the role ``main``, the protocol
    having no ``gdi`` one); an ``.m3u`` brings its discs (role ``disc``) and
    each disc's own sheet references. A
    reference that leaves the cue's directory cannot travel without breaking
    the cue, so such a unit is not offered.
    """
    main = Path(rom["path"])
    if not main.is_file():
        return None
    suffix = main.suffix.lower()
    directory = main.parent
    if suffix == ".cue":
        parts = [(main, "cue")]
        names = cue_references(main)
        if names is None or not _referenced(directory, names, "bin", parts):
            return None
        return Unit(main, parts)
    if suffix == ".gdi":
        parts = [(main, "main")]
        names = gdi_references(main)
        if names is None or not _referenced(directory, names, "bin", parts):
            return None
        return Unit(main, parts)
    if suffix == ".m3u":
        parts = [(main, "m3u")]
        discs = m3u_entries(main)
        if discs is None or not _referenced(directory, discs, "disc", parts):
            return None
        readers = {".cue": cue_references, ".gdi": gdi_references}
        for disc in discs:
            reader = readers.get(Path(disc).suffix.lower())
            if reader is not None:
                names = reader(directory / disc)
                if names is None or not _referenced(directory, names, "bin", parts):
                    return None
        return Unit(main, parts)
    return Unit(main, [(main, "main")])


# -- the sending side ----------------------------------------------------

def battery_saves(unit, console, cards=()):
    """The core saves beside the unit's main file: same stem, then a dot.

    Plus ``cards``, the game's saves named otherwise: a Dreamcast memory
    card, named after the disc (issue 1213).
    """
    taken = {path for path, _ in unit.parts}
    listed = folder_listed_files(unit.main.parent)
    siblings = sorted(unit.main.parent.iterdir())
    # Never another game's save whose name starts with this one's (issue 1308).
    is_own = save_name_matcher(unit.main.stem, [path for path in siblings if path not in taken], console)
    saves = []
    for sibling in siblings:
        if sibling in taken or not is_own(sibling.name):
            continue
        if sibling.suffix.lower() in _UNIT_SUFFIXES:
            continue
        if is_battery_save(sibling, console, listed):
            saves.append(sibling)
    # By name, the cards being beside the game: on MSYS2 a listed path and a
    # joined one differ in their separators and never compare equal.
    names = {path.name for path in saves} | {path.name for path in taken}
    for card in cards:
        card = Path(card)
        if card.name not in names and is_battery_save(card, console, listed):
            saves.append(card)
            names.add(card.name)
    return saves


def _auto_state(console_states, stem):
    """The newest ``<stem>.state.auto``, in the console dir or a per-core one."""
    if not console_states.is_dir():
        return None
    candidates = [console_states / f"{stem}.state.auto"]
    candidates += [entry / f"{stem}.state.auto" for entry in console_states.iterdir() if entry.is_dir()]
    found = [path for path in candidates if path.is_file()]
    return max(found, key=lambda path: path.stat().st_mtime) if found else None


def state_core(state_path, console_states, effective):
    """``(core, core_version)`` a state belongs to.

    A state filed in a per-core subdirectory (``sort_savestates_enable``)
    belongs to the core named after it; any other to the game's effective
    core. A version nobody knows is ``""``, which never matches on the
    receiver.
    """
    if state_path.parent != console_states:
        name = state_path.parent.name
        return name, effective["catalog_version"](name)
    return effective["core"], effective["version"]


def _metadata(rom_path, config, playlists, catalog, game_info=None, play_history=None):
    metadata = {}
    if play_history is not None:
        # Whole seconds, 0 included: the receiver answers with its own time,
        # and the two merge it (issue 1336).
        metadata["playtime_seconds"] = int(play_history.play_seconds(rom_path))
    # What the user knows about the game (issue 1023): only the fields that
    # have a value, cleaned and capped as the store keeps them.
    info = clean_fields(game_info.get(rom_path)) if game_info is not None else {}
    if info:
        metadata["info"] = info
    if playlists is not None and playlists.is_favorite(rom_path):
        metadata["favorite"] = True
    color = config.get_rom_cartridge_color_override(rom_path)
    if color:
        metadata["cartridge_color"] = color
    core_name, _ = catalog.identity_for(config.get_rom_core_override(rom_path))
    if core_name:
        metadata["core"] = core_name
    shader = config.get_rom_shader_override(rom_path)
    if shader:
        metadata["shader"] = shader
    return metadata


def _game_files(rom, unit, console, roms_dir, states_dir, catalog, resolve_core, saves_only=False,
                save_cards=None):
    """``[(kind, path, extra)]`` for one game, in manifest order.

    ``saves_only`` leaves out the ROM, the art (and so the BIOS, by the
    caller): the game's saves and states alone (issue 1222).
    """
    files = [] if saves_only else [(KIND_ROM, path, {"role": role}) for path, role in unit.parts]
    cards = save_cards(rom["path"]) if save_cards is not None else ()
    files += [(KIND_BATTERY_SAVE, path, {}) for path in battery_saves(unit, console, cards)]

    console_states = Path(states_dir) / console
    core_path = resolve_core(console, rom["path"])
    core_name, version = catalog.identity_for(Path(core_path).name if core_path else None)

    def catalog_version(name):
        core = catalog.find_by_name(name)
        return core.version if core else ""

    effective = {"core": core_name, "version": version, "catalog_version": catalog_version}
    states = [(state.path, state.slot) for state in list_states(console_states, unit.main)]
    auto = _auto_state(console_states, unit.main.stem)
    if auto is not None:
        states.append((auto, AUTO_SLOT))
    for path, slot in states:
        core, core_version = state_core(path, console_states, effective)
        files.append((KIND_STATE, path, {"state": {"core": core, "core_version": core_version, "slot": slot}}))
    if saves_only:
        return files

    title = rom.get("name") or unit.main.stem
    for kind, art_kind in ((KIND_COVER, COVER_ART), (KIND_LABEL, LABEL_ART)):
        art = find_local_art(Path(roms_dir), console, title, art_kind)
        if art is not None:
            files.append((kind, art, {}))
    return files


def bios_files(roms_dir, console):
    """``[(name, path)]``: the catalog BIOS of ``console`` this device has.

    Read from the first of the console's folders that has a ``bios/`` --
    the folder ``ConfigManager.get_console_bios_dir`` names, or the subfolder
    of it the console's core reads (``bios_catalog.bios_files_dir``) -- and matched against the
    console's catalog without regard to case; ``name`` is the catalog's
    spelling, which is what a core opens. A file with the exact spelling wins
    over a case variant. Nothing else in the folder is ever offered.
    """
    expected = canonical_bios_names(console)
    directory = bios_files_dir(library_layout.bios_dir(roms_dir, console), console)
    found = {}
    try:
        entries = sorted(directory.iterdir())
    except OSError:
        return []
    for entry in entries:
        canonical = expected.get(entry.name.lower())
        if canonical is None or not entry.is_file():
            continue
        if canonical not in found or entry.name == canonical:
            found[canonical] = entry
    return sorted(found.items())


def _bios_entries(roms_dir, console):
    """``[((kind, path, extra), stat)]`` of the console's BIOS, or ``None`` when one cannot be read.

    Each file is opened here: the hashing that follows the build is not
    guarded, so a BIOS it could not read would fail the whole send.
    """
    entries = []
    try:
        for name, path in bios_files(roms_dir, console):
            with open(path, "rb"):
                pass
            entries.append(((KIND_BIOS, path, {"name": name}), path.stat()))
    except OSError as exc:
        logger.warning("share manifest: %s BIOS left for a later game: %s", console, exc)
        return None
    return entries


def _sendable_name(name):
    return is_safe_file_name(name) and not name.startswith(".")


def _sha256(path, on_bytes, cancel):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            if cancel is not None and cancel.is_set():
                raise ShareError(ErrorCode.CANCELLED, "cancelled while hashing")
            chunk = handle.read(HASH_CHUNK)
            if not chunk:
                break
            digest.update(chunk)
            on_bytes(len(chunk))
    return digest.hexdigest()


def build_manifest(roms, *, roms_dir, states_dir, catalog, resolve_core, config, playlists=None,
                   hash_limit=HASH_LIMIT, on_progress=None, cancel=None, game_info=None,
                   save_cards=None, saves_only=(), play_history=None):
    """The manifest for ``roms``, the source of every item, and what was left out.

    ``game_info`` is the sender's ``MetadataStore``: each game's metadata
    travels in ``metadata.info`` (issue 1023). ``save_cards(rom_path)`` lists
    a game's saves not named after it (``VmuCardStore.card_paths``: a
    Dreamcast memory card, issue 1213). ``play_history`` (the sender's
    ``PlayHistory``) puts each game's play time in
    ``metadata.playtime_seconds`` (issue 1336).

    ``saves_only`` names (by path) the games that go as their saves alone
    (issue 1222): no ROM, art, BIOS or details, and a ``match`` describing
    the ROM -- hashed whatever its size, since the receiver finds its own
    copy by content. One with no save or state is left out (``no_save``).
    Battery saves and states are always hashed when anything is.

    ``resolve_core(console, rom_path)`` is the launcher's core resolution
    (``RetroArchLauncher.resolve_core_path``). Hashing reads every file up to
    ``hash_limit``, so this runs off the UI thread: ``on_progress(done,
    total)`` reports the hashed bytes and setting ``cancel`` (an Event) stops
    it with ``ShareError(cancelled)``.
    """
    built = BuiltManifest({"games": [], "total_size": 0, "file_count": 0})
    count = 0
    pending = []
    #: Consoles whose BIOS a game already carries: they travel once.
    carried = set()
    saves_only = {str(path) for path in saves_only}
    matches = []
    for rom in roms:
        console = resolve_system_id(rom.get("console", ""))
        if console not in SYSTEM_IDS:
            built.excluded.append({"rom": rom, "reason": SkipReason.UNSUPPORTED_CONSOLE})
            continue
        if rom.get("patch"):
            # Patched games are not shared yet (issue 1169).
            built.excluded.append({"rom": rom, "reason": SkipReason.ROM_PATCH})
            continue
        unit = collect_unit(rom)
        if unit is None:
            built.excluded.append({"rom": rom, "reason": SkipReason.UNIT_INCOMPLETE})
            continue
        only_saves = str(rom["path"]) in saves_only
        try:
            files = _game_files(
                rom, unit, console, roms_dir, states_dir, catalog, resolve_core, only_saves, save_cards
            )
            stats = [path.stat() for _, path, _ in files]
            main_size = unit.main.stat().st_size
        except OSError as exc:
            logger.warning("share manifest: %s left out: %s", rom.get("path"), exc)
            built.excluded.append({"rom": rom, "reason": SkipReason.UNIT_INCOMPLETE})
            continue
        if not all(_sendable_name(path.name) for _, path, _ in files):
            built.excluded.append({"rom": rom, "reason": SkipReason.INVALID_ITEM})
            continue
        if only_saves and not files:
            built.excluded.append({"rom": rom, "reason": SkipReason.NO_SAVE})
            continue
        if count + len(files) > MAX_ITEMS:
            built.excluded.append({"rom": rom, "reason": SkipReason.TOO_MANY_ITEMS})
            continue
        if console not in carried and not only_saves:
            # The BIOS never cost the game its place: one that cannot be read
            # is left for the next game of the console, and ones that do not
            # fit stay out -- the room left only shrinks from game to game.
            bios = _bios_entries(roms_dir, console)
            if bios is not None:
                carried.add(console)
                if len(bios) <= MAX_ITEMS - count - len(files):
                    files += [entry for entry, _ in bios]
                    stats += [stat for _, stat in bios]
        count += len(files)

        game_id = f"g{len(built.manifest['games']) + 1}"
        game = {"id": game_id, "console": console, "title": rom.get("name") or unit.main.stem, "items": []}
        built.keys[game_id] = str(unit.main)
        metadata = None if only_saves else _metadata(
            rom["path"], config, playlists, catalog, game_info, play_history)
        if metadata:
            game["metadata"] = metadata
        if only_saves:
            game["match"] = {"name": unit.main.name, "size": main_size}
            if hash_limit >= 0:
                matches.append((game["match"], unit.main, main_size))
        for index, ((kind, path, extra), stat) in enumerate(zip(files, stats), start=1):
            item = {"id": f"{game_id}i{index}", "kind": kind, "name": extra.get("name", path.name),
                    "size": stat.st_size, "mtime": int(stat.st_mtime)}
            if kind == KIND_ROM and unit.multi:
                item["part"] = {"unit": game_id, "role": extra["role"]}
            if "state" in extra:
                item["state"] = extra["state"]
            if kind == KIND_BATTERY_SAVE:
                # A Dreamcast card named after the disc is keyed by its whole
                # name, as the receiver keys it (issue 1213).
                stem = unit.main.stem
                suffix = path.name[len(stem):] if path.name.startswith(f"{stem}.") else path.name
                built.saves[item["id"]] = SaveSource(console, unit.main, suffix)
            game["items"].append(item)
            built.sources[item["id"]] = path
            built.manifest["total_size"] += stat.st_size
            if stat.st_size <= hash_limit or (hash_limit >= 0 and kind in (KIND_BATTERY_SAVE, KIND_STATE)):
                pending.append(item)
        built.manifest["games"].append(game)
    built.manifest["file_count"] = count

    total = sum(item["size"] for item in pending) + sum(size for _, _, size in matches)
    done = [0]

    def on_bytes(n):
        done[0] += n
        if on_progress is not None:
            on_progress(done[0], total)

    for item in pending:
        item["sha256"] = _sha256(built.sources[item["id"]], on_bytes, cancel)
    for match, path, _size in matches:
        match["sha256"] = _sha256(path, on_bytes, cancel)
    return built


# -- the receiving side --------------------------------------------------

def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def is_receivable_name(name):
    """A bare file name the receiver will write: never a path, never a dotfile."""
    return is_safe_file_name(name) and not name.startswith(".")


def _item_problem(item):
    """Why a manifest item cannot be used as it is, or ``None``."""
    if item.get("kind") not in ITEM_KINDS:
        return SkipReason.INVALID_ITEM
    if not is_receivable_name(item.get("name")):
        return SkipReason.INVALID_ITEM
    if not _is_int(item.get("size")) or item["size"] < 0 or not _is_number(item.get("mtime")):
        return SkipReason.INVALID_ITEM
    if "sha256" in item and not is_hex(item["sha256"], 64):
        return SkipReason.INVALID_ITEM
    part = item.get("part")
    if part is not None and (
        item["kind"] != KIND_ROM or not isinstance(part, dict)
        or not isinstance(part.get("unit"), str) or part.get("role") not in PART_ROLES
    ):
        return SkipReason.INVALID_ITEM
    if item["kind"] == KIND_STATE and not _valid_state(item.get("state")):
        return SkipReason.INVALID_ITEM
    return None


def _valid_state(state):
    if not isinstance(state, dict):
        return False
    if not isinstance(state.get("core"), str) or not isinstance(state.get("core_version"), str):
        return False
    slot = state.get("slot")
    return slot == AUTO_SLOT or (_is_int(slot) and slot in STATE_SLOTS)


def parse_match(match):
    """A saves-only game's ``match``, or ``None`` when it is not a usable one."""
    if not isinstance(match, dict):
        return None
    if not is_receivable_name(match.get("name")) or not _is_int(match.get("size")) or match["size"] < 0:
        return None
    if not is_hex(match.get("sha256"), 64):
        return None
    return {"name": match["name"], "size": match["size"], "sha256": match["sha256"]}


def is_main_rom(item):
    part = item.get("part")
    return part is None or part["role"] in MAIN_ROLES


def validate_items(manifest):
    """Every game of ``manifest``, its usable items and why the others are not.

    A game needs exactly one main ROM item (a single file, or a unit's cue,
    m3u or main part); without one nothing of it can be placed, and every
    item is rejected. A game with no ROM item at all and a usable ``match``
    is a saves-only one (issue 1222): only its battery saves and states are
    kept. Items without a string id cannot even be answered, so they are
    dropped.
    """
    games = []
    for game in manifest.get("games", []):
        items, rejected = [], {}
        for item in game.get("items", []):
            if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                continue
            problem = _item_problem(item)
            if problem:
                rejected[item["id"]] = problem
            else:
                items.append(item)
        mains = [item for item in items if item["kind"] == KIND_ROM and is_main_rom(item)]
        match = None
        if not any(item["kind"] == KIND_ROM for item in items):
            match = parse_match(game.get("match"))
        if match is not None:
            kept = [item for item in items if item["kind"] in (KIND_BATTERY_SAVE, KIND_STATE)]
            rejected.update({item["id"]: SkipReason.INVALID_ITEM for item in items if item not in kept})
            items = kept
        elif len(mains) != 1:
            rejected.update({item["id"]: SkipReason.INVALID_ITEM for item in items})
            items = []
        metadata = game.get("metadata")
        games.append(ValidatedGame(
            game_id=str(game.get("id", "")),
            console=str(game.get("console", "")),
            title=str(game.get("title", "")),
            metadata=metadata if isinstance(metadata, dict) else {},
            items=items,
            rejected=rejected,
            match=match,
        ))
    return games


def save_sync_keys(built, sync, peer_id):
    """Give every battery save of ``built`` its sync record key and ``base_sha256``.

    Run on the real send, once the receiver is known: ``base_sha256`` is the
    hash this device last agreed on with ``peer_id`` for that save. A ROM
    that cannot be read leaves its saves without a key, which only means
    the receiver asks the user.

    A game whose play time travels gets its play time key the same way, and
    ``metadata.playtime_base_seconds``, the play time last agreed on with
    ``peer_id`` (issue 1336). Without a key it carries no base, and the two
    sides merge by the larger value.
    """
    identities = {}
    roms = {}
    for game in built.manifest["games"]:
        main = next((item for item in game["items"] if item["kind"] == KIND_ROM and is_main_rom(item)), None)
        if main is not None:
            roms[game["id"]] = (main["size"], main.get("sha256"))
        elif "match" in game:
            roms[game["id"]] = (game["match"]["size"], game["match"].get("sha256"))

    def identity_of(game, rom):
        path = str(rom)
        if path not in identities:
            size, sha = roms.get(game["id"], (None, None))
            try:
                if size is None:
                    size = rom.stat().st_size
                identities[path] = save_sync.rom_identity(rom, size, sha)
            except OSError as exc:
                logger.warning("share: no sync key for %s: %s", path, exc)
                identities[path] = None
        return identities[path]

    for game in built.manifest["games"]:
        metadata = game.get("metadata") or {}
        if "playtime_seconds" in metadata and game["id"] in built.keys:
            identity = identity_of(game, Path(built.keys[game["id"]]))
            if identity is not None:
                key = save_sync.play_key(game["console"], identity)
                built.play_keys[game["id"]] = key
                base = sync.play_base(peer_id, key) if sync is not None else None
                if base is not None:
                    metadata["playtime_base_seconds"] = base
        for item in game["items"]:
            source = built.saves.get(item["id"])
            if source is None:
                continue
            identity = identity_of(game, source.rom)
            if identity is None:
                continue
            key = save_sync.record_key(source.console, identity, source.suffix)
            built.save_keys[item["id"]] = key
            base = sync.base(peer_id, key) if sync is not None else None
            if base is not None:
                item["base_sha256"] = base
