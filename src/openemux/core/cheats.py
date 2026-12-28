"""Cheats, per game (issue 1042).

OpenEmux keeps each game's cheat list -- a name, one or more codes and an
on/off switch per cheat -- and RetroArch applies them. Nothing here emulates
anything: the codes go to the core through RetroArch's own cheat manager.

Two formats meet here:

* the store, ``cheats.json``, keyed by ROM path like ``game_metadata.json``:
  what the dialog edits, in the user's order;
* RetroArch's ``.cht`` file: what a launch hands to RetroArch, and what import
  and export read and write, so a list can be shared and moved to the Android
  app, which reads the same file.

At launch, a game with enabled cheats gets them written where RetroArch looks
for a game's own cheat file when content loads --
``<cheat_database_path>/<core library name>/<content name>.cht``, built by
``cheat_manager_get_game_specific_filename()`` -- with
``apply_cheats_after_load`` on, so they are active from the first frame. The
directory is launch-scoped, under the runtime dir, like the other files of a
launch. A game with nothing enabled gets no file and no key at all.

RetroAchievements hardcore and cheats cannot be on together. RetroArch's own
answer is to pause hardcore when a cheat is applied; OpenEmux's is to leave
the cheats out of the launch while hardcore is in effect, since hardcore is a
choice the user made on purpose (the Cheats dialog says so).
"""

import json
import logging
import re
import threading
from pathlib import Path

from openemux.core.atomic_write import atomic_write_text
from openemux.core.paths import STORE_FILENAMES, from_stored_path, store_path, with_stored_keys
from openemux.core.platform import cfg_path
from openemux.core.rom_patches import save_stem
from openemux.core.state_recovery import quarantine_state_file
from openemux.core.systems import resolve_system_id

logger = logging.getLogger(__name__)

DEFAULT_CHEATS_FILE = store_path("cheats")

#: Caps that keep a hand-edited or imported file from growing without bound.
#: The code caps fit 99.98% of libretro's cheat database (issue 1214): its
#: PSP codes are CWCheat lines in one string and its DS codes run long, and a
#: code cut short is a broken code, so what would not fit is never added.
MAX_NAME_LENGTH = 200
MAX_CODE_LENGTH = 1000
MAX_CODES_PER_CHEAT = 256
MAX_CHEATS_PER_GAME = 500

#: How RetroArch's ``.cht`` joins the codes of one cheat; the cores split on it.
CODE_SEPARATOR = "+"

#: The two keys a launch with cheats adds to its ``--appendconfig`` file.
CHEAT_DATABASE_KEY = "cheat_database_path"
APPLY_AFTER_LOAD_KEY = "apply_cheats_after_load"

#: The code formats each console's cores accept, for the editor's hint. Names
#: of products, so never translated. A console missing here gets a generic hint.
_NES_FORMATS = ("Game Genie", "Pro Action Replay", "raw")
_SEGA_FORMATS = ("Game Genie", "Action Replay")
CODE_FORMATS = {
    "FC": _NES_FORMATS,
    "FDS": _NES_FORMATS,
    "SFC": ("Game Genie", "Pro Action Replay", "raw"),
    "GB": ("Game Genie", "GameShark"),
    "GBC": ("Game Genie", "GameShark"),
    "GBA": ("GameShark", "Action Replay", "CodeBreaker"),
    "MD": _SEGA_FORMATS,
    "MCD": _SEGA_FORMATS,
    "S32X": _SEGA_FORMATS,
    "SMS": _SEGA_FORMATS,
    "GG": _SEGA_FORMATS,
    "SG1000": _SEGA_FORMATS,
    "PS": ("GameShark", "Game Buster", "Xploder"),
    "SATURN": ("Action Replay",),
    "N64": ("GameShark",),
    "NDS": ("Action Replay",),
    "PSP": ("CWCheat",),
}


#: Consoles whose core takes no cheats from RetroArch, so the app offers none:
#: Azahar's (``cheats = "false"`` in its ``.info``, issue 1392), and pcsx2's,
#: which reads only its own patch files (issue 1415). The Wii and the Pokémon
#: Mini have no cheat database the app could offer (issue 1513).
NO_CHEAT_CONSOLES = frozenset({"N3DS", "PS2", "WII", "POKEMINI"})


def offered(console):
    """Whether games of ``console`` can have cheats."""
    return resolve_system_id(console) not in NO_CHEAT_CONSOLES


class CheatFileError(Exception):
    """A ``.cht`` file that cannot be read or written."""


def code_formats(console):
    """The code formats ``console``'s cores accept, or ``()`` when unknown."""
    return CODE_FORMATS.get(resolve_system_id(console) or "", ())


# ----- one cheat -------------------------------------------------------------
def split_codes(text):
    """The codes in ``text``: one per line or ``+``-joined, stripped, capped."""
    if not isinstance(text, str):
        return []
    codes = []
    for line in text.replace("\r", "\n").split("\n"):
        for code in line.split(CODE_SEPARATOR):
            code = _clean_text(code, MAX_CODE_LENGTH)
            if code:
                codes.append(code)
    return codes[:MAX_CODES_PER_CHEAT]


def _clean_text(value, limit):
    """A single line of text RetroArch's config parser can carry.

    It has no escaping, so a double quote would end the value early: it
    becomes a single one.
    """
    text = value if isinstance(value, str) else ("" if value is None else str(value))
    text = " ".join(text.replace('"', "'").split())
    return text[:limit]


def fits(codes_text):
    """Whether every code of ``codes_text`` survives the caps uncut.

    ``codes_text`` is a ``.cht`` code value (``+``-joined) or the editor's
    text. A cheat that does not fit would be stored cut short, which breaks
    it: the database page offers it as "too long" instead (issue 1214).
    """
    if not isinstance(codes_text, str):
        return False
    codes = [
        " ".join(code.replace('"', "'").split())
        for line in codes_text.replace("\r", "\n").split("\n")
        for code in line.split(CODE_SEPARATOR)
    ]
    codes = [code for code in codes if code]
    return 0 < len(codes) <= MAX_CODES_PER_CHEAT and all(len(code) <= MAX_CODE_LENGTH for code in codes)


def make_cheat(name, codes, enabled=True):
    """A cheat as the store keeps it: ``{"name", "codes", "enabled"}``.

    ``codes`` is a list or a text (one per line or ``+``-joined).
    """
    if isinstance(codes, str):
        codes = split_codes(codes)
    else:
        codes = split_codes("\n".join(c for c in (codes or ()) if isinstance(c, str)))
    return {
        "name": _clean_text(name, MAX_NAME_LENGTH),
        "codes": codes,
        "enabled": bool(enabled),
    }


def clean_cheats(raw):
    """The valid cheats of ``raw`` (a list of dicts), cleaned. Never raises.

    A cheat with no code is dropped: there is nothing for the core to apply.
    """
    if not isinstance(raw, list):
        return []
    cheats = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        cheat = make_cheat(item.get("name"), item.get("codes"), item.get("enabled", True) is True)
        if cheat["codes"]:
            cheats.append(cheat)
    return cheats[:MAX_CHEATS_PER_GAME]


# ----- the .cht file ---------------------------------------------------------
_CHT_LINE = re.compile(r'^\s*([A-Za-z0-9_]+)\s*=\s*(.*?)\s*$')
_CHT_KEY = re.compile(r"^cheat(\d+)_(desc|code|enable)$")


_QUOTED = re.compile(r'^"([^"]*)"\s*(?:#.*)?$')


def _unquote(value):
    quoted = _QUOTED.match(value)
    if quoted:
        return quoted.group(1)
    # Unquoted: a trailing comment is not part of the value.
    return value.split("#", 1)[0].strip()


def parse_cht(text):
    """The cheats in a RetroArch ``.cht`` text: ``(cheats, skipped)``.

    Reads ``cheatN_desc``, ``cheatN_code`` and ``cheatN_enable`` in index
    order; every other key (the ``cheats`` count, RetroArch's memory-search
    fields) is ignored. An entry with no code -- a memory-search cheat, which
    only RetroArch's own handler can apply -- is counted in ``skipped``.
    """
    entries = {}
    declared = None
    for line in (text or "").splitlines():
        if line.lstrip().startswith("#"):
            continue
        match = _CHT_LINE.match(line)
        if not match:
            continue
        if match.group(1) == "cheats":
            try:
                declared = int(_unquote(match.group(2)))
            except ValueError:
                declared = None
            continue
        key = _CHT_KEY.match(match.group(1))
        if not key:
            continue
        entries.setdefault(int(key.group(1)), {})[key.group(2)] = _unquote(match.group(2))
    cheats, skipped = [], 0
    for index in sorted(entries):
        if declared is not None and index >= declared:
            # RetroArch loads only the first ``cheats`` entries: leftovers
            # past the count are not part of the file's list.
            continue
        entry = entries[index]
        cheat = make_cheat(
            entry.get("desc", ""),
            entry.get("code", ""),
            entry.get("enable", "false").strip().lower() in ("true", "1"),
        )
        if not cheat["codes"]:
            skipped += 1
            continue
        if not cheat["name"]:
            cheat["name"] = f"Cheat {index + 1}"
        cheats.append(cheat)
    return cheats[:MAX_CHEATS_PER_GAME], skipped


def format_cht(cheats):
    """The ``.cht`` text for ``cheats``: what RetroArch and the Android app read."""
    cheats = clean_cheats(cheats)
    lines = [f"cheats = {len(cheats)}", ""]
    for index, cheat in enumerate(cheats):
        lines.append(f'cheat{index}_desc = "{cheat["name"]}"')
        lines.append(f'cheat{index}_code = "{CODE_SEPARATOR.join(cheat["codes"])}"')
        lines.append(f'cheat{index}_enable = {"true" if cheat["enabled"] else "false"}')
        lines.append("")
    return "\n".join(lines)


def read_cht(path):
    """``parse_cht`` of a file; :class:`CheatFileError` when it cannot be read."""
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise CheatFileError(str(exc)) from exc
    return parse_cht(text)


def write_cht(path, cheats):
    """Write ``cheats`` as a ``.cht`` file; :class:`CheatFileError` on failure."""
    try:
        atomic_write_text(Path(path), format_cht(cheats))
    except OSError as exc:
        raise CheatFileError(str(exc)) from exc


# ----- the store -------------------------------------------------------------
class CheatStore:
    """Every game's cheats, persisted as JSON. Safe to use from two threads."""

    def __init__(self, cheats_file=DEFAULT_CHEATS_FILE, picks_file=None):
        self.cheats_file = Path(cheats_file)
        # Beside the cheats unless told otherwise, so a store pointed at a
        # temporary directory keeps both there.
        self.picks_file = (
            Path(picks_file) if picks_file is not None
            else self.cheats_file.with_name(STORE_FILENAMES["cheat_picks"])
        )
        self._lock = threading.RLock()
        self._entries = self._load()
        self._picks = self._load_picks()

    @staticmethod
    def _read_object(path):
        """A JSON object file's contents; ``{}`` when missing or unreadable."""
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            if not isinstance(data, dict):
                raise ValueError(f"not an object: {type(data).__name__}")
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            # The only copy of what the user chose: keep it aside.
            quarantine_state_file(path, exc)
            return {}
        return data

    def _load_picks(self):
        return {
            from_stored_path(str(path)): name.strip()
            for path, name in self._read_object(self.picks_file).items()
            if isinstance(name, str) and name.strip()
        }

    def _load(self):
        data = self._read_object(self.cheats_file)
        entries = {}
        for path, raw in data.items():
            cheats = clean_cheats(raw)
            if cheats:
                entries[from_stored_path(str(path))] = cheats
        return entries

    def save(self):
        # Written under the lock too, so two saves cannot land out of order.
        with self._lock:
            text = json.dumps(with_stored_keys(self._entries), indent=2, sort_keys=True)
            try:
                atomic_write_text(self.cheats_file, text)
            except OSError as exc:
                logger.warning("cheats not saved: %s", exc)

    def _save_picks(self):
        with self._lock:
            text = json.dumps(with_stored_keys(self._picks), indent=2, sort_keys=True)
            try:
                atomic_write_text(self.picks_file, text)
            except OSError as exc:
                logger.warning("cheat database picks not saved: %s", exc)

    def pick(self, rom_path):
        """The cheat database game picked by hand for a ROM, or None."""
        with self._lock:
            return self._picks.get(str(rom_path))

    def set_pick(self, rom_path, game):
        """Remember ``game`` for a ROM; a falsy ``game`` forgets the pick."""
        key = str(rom_path)
        game = game.strip() if isinstance(game, str) else ""
        with self._lock:
            if game:
                if self._picks.get(key) == game:
                    return
                self._picks[key] = game
            elif self._picks.pop(key, None) is None:
                return
        self._save_picks()

    def get(self, rom_path):
        """A game's cheats, in order (copies: editing them changes nothing)."""
        with self._lock:
            return [dict(c, codes=list(c["codes"])) for c in self._entries.get(str(rom_path), [])]

    def enabled(self, rom_path):
        """The cheats of a game that are switched on."""
        return [cheat for cheat in self.get(rom_path) if cheat["enabled"]]

    def counts(self, rom_path):
        """``(total, enabled)`` for a game."""
        cheats = self.get(rom_path)
        return len(cheats), sum(1 for cheat in cheats if cheat["enabled"])

    def set(self, rom_path, cheats):
        """Replace a game's cheats; an empty list removes the game's entry."""
        key = str(rom_path)
        cleaned = clean_cheats(cheats)
        with self._lock:
            if cleaned:
                if self._entries.get(key) == cleaned:
                    return
                self._entries[key] = cleaned
            elif self._entries.pop(key, None) is None:
                return
        self.save()

    def paths(self):
        """Every game with cheats (issue 1209)."""
        with self._lock:
            return list(self._entries)

    def repath(self, old_path, new_path):
        """Follow a renamed ROM, so its cheats and pick are not orphaned."""
        with self._lock:
            entry = self._entries.pop(str(old_path), None)
            if entry is not None:
                self._entries[str(new_path)] = entry
            picked = self._picks.pop(str(old_path), None)
            if picked is not None:
                self._picks[str(new_path)] = picked
        if entry is not None:
            self.save()
        if picked is not None:
            self._save_picks()

    def forget(self, rom_path):
        """Drop a game's cheats and pick (the file was deleted)."""
        with self._lock:
            entry = self._entries.pop(str(rom_path), None)
            picked = self._picks.pop(str(rom_path), None)
        if entry is not None:
            self.save()
        if picked is not None:
            self._save_picks()


# ----- the launch ------------------------------------------------------------
def launch_overrides(store, rom_path, console, core_name, runtime_dir, timestamp, hardcore=False):
    """Write a launch's cheat file and return its ``--appendconfig`` keys.

    ``{}`` -- and nothing written -- when the game has no enabled cheat, when
    RetroAchievements hardcore is in effect, or when the core's library name
    is unknown (RetroArch files the cheat under it, so a guess would be a
    file nobody reads).
    """
    if store is None or not rom_path:
        return {}
    cheats = store.enabled(rom_path)
    if not cheats:
        return {}
    if hardcore:
        logger.info(
            "cheats not applied: RetroAchievements hardcore is on (rom=%s, enabled=%d)",
            rom_path, len(cheats),
        )
        return {}
    if not core_name or core_name in (".", "..") or "/" in core_name or "\\" in core_name:
        logger.warning(
            "cheats not applied: the core's library name is unknown (rom=%s)", rom_path
        )
        return {}
    system = (resolve_system_id(console) or "game").lower()
    database = Path(runtime_dir) / f"cheats_{system}_{timestamp}"
    # RetroArch's content basename: the launched file's name, no extension.
    # A ROM patch is launched under its whole file name (issue 1169).
    path = database / core_name / f"{save_stem(rom_path)}.cht"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(format_cht(cheats), encoding="utf-8")
    except OSError as exc:
        logger.warning("cheats not applied: cannot write %s: %s", path, exc)
        return {}
    logger.info("cheats written: count=%d path=%s", len(cheats), path)
    return {
        CHEAT_DATABASE_KEY: f'"{cfg_path(database)}"',
        APPLY_AFTER_LOAD_KEY: '"true"',
    }
