"""
Destructive, file-level operations on a ROM: send to trash, rename.

Neither is just a file operation. A ROM's *display name* is the key for its
cover art, its cartridge composite and the playlists that index it, so renaming
or removing the file has to carry those along or the library ends up pointing
at names that no longer exist. That bookkeeping lives here, widget-free, so it
can be tested without a display.

Playlists are not touched from here: they belong to PlaylistManager, which the
UI already owns, and it is called right after these.
"""

import logging
from pathlib import Path

from openemux.core import artwork_sources, cartridge_render, rom_patches, save_states, screenshots
from openemux.core.arcade import is_arcade
from openemux.core.file_trash import move_to_trash
from openemux.core.archives import (
    archive_entries,
    is_archive,
    rename_archive_rom_entry,
)
from openemux.core.save_backup import save_name_matcher
from openemux.core.scraper import SUPPORTED_COVER_EXTS, rename_local_art
from openemux.core.disc_sheets import folder_listed_files, is_sheet, same_file_key, sheet_references
from openemux.core.systems import get_supported_extensions

logger = logging.getLogger(__name__)

# Characters that cannot appear in a file name, plus the two names that would
# escape the ROM's own folder.
#
# Every control character, not just NUL: playlists are newline-delimited path
# lists, so a name carrying an embedded \n -- a paste accident is all it takes
# -- serialized as two broken lines and the game vanished from the library
# (issue #234). \r would split them just as effectively on the way back in.
_FORBIDDEN = ("/", "\\")
_RESERVED = (".", "..")


class RomActionError(RuntimeError):
    """A rename or delete could not be carried out."""


def sanitize_rom_name(name):
    """Validate a user-typed ROM name, or raise RomActionError."""
    cleaned = (name or "").strip()
    if not cleaned:
        raise RomActionError("empty name")
    if cleaned in _RESERVED or any(char in cleaned for char in _FORBIDDEN):
        raise RomActionError(f"invalid name: {name!r}")
    if any(ord(char) < 32 or ord(char) == 127 for char in cleaned):
        raise RomActionError(f"invalid name: {name!r}")
    return cleaned


# One trash helper for ROMs, save states and screenshots (issue 1133), so a
# fix to one (a volume with no trash, say) reaches all of them.
_gio_trash = move_to_trash


def delete_rom(roms_dir, rom, trash=_gio_trash, cache_dir=None):
    """Send a ROM to the trash and drop what was rendered from it.

    The cover art is deliberately left alone: it is the user's own file when it
    was picked by hand, and it costs nothing to keep. The cartridge composite
    *is* dropped, since it is a derived file that would otherwise linger for a
    ROM that no longer exists.
    """
    path = Path(rom["path"])
    if not path.exists():
        raise RomActionError(f"{path} is no longer on disk")
    tracks = _own_tracks(path)
    if not trash(path):
        raise RomActionError(f"{path} could not be moved to the trash")
    for track in tracks:
        if not trash(track):
            logger.warning("rom_actions track left behind: %s", track)

    cartridge_render.drop_cached(rom["console"], rom["name"], cache_dir)
    logger.info("rom_actions trashed: console=%s rom=%s path=%s", rom["console"], rom["name"], path)
    return True


def _own_tracks(sheet):
    """The track files ``sheet`` lists that no other sheet beside it lists.

    A ``.gdi`` or ``.cue`` game is its sheet plus these, which the library
    never shows on their own: left behind by a delete, gigabytes of them
    would stay on disk where nothing shows them (issue 1141). An ``.m3u``'s
    discs are games of their own once it is gone, so it takes none along.
    """
    if not is_sheet(sheet) or sheet.suffix.lower() == ".m3u":
        return []
    own = same_file_key(sheet)
    try:
        # By key: on MSYS2 the listed entry and the game's own path differ in
        # their separators, and the sheet would count as one of the others.
        others = [
            entry for entry in sheet.parent.iterdir()
            if same_file_key(entry) != own and is_sheet(entry) and entry.is_file()
        ]
    except OSError:
        logger.warning("rom_actions folder unreadable, tracks kept: %s", sheet.parent)
        return []
    shared = set()
    for other in others:
        names = sheet_references(other)
        if names is None:
            # What it shares cannot be known: keep every track rather than
            # trash one another game still needs.
            logger.warning("rom_actions unreadable sheet beside, tracks kept: %s", other)
            return []
        shared.update(same_file_key(other.parent / name) for name in names)
    seen = {own}
    tracks = []
    # The paths as the sheet spells them: a key is only for comparing, being
    # lower-cased and re-separated on Windows. Only plain names in the
    # sheet's own folder: a "../" or an absolute path from an old rip tool
    # would send some other game's file, or anybody's, to the trash.
    for name in sheet_references(sheet) or ():
        if not _is_plain_name(name):
            continue
        track = sheet.parent / name
        key = same_file_key(track)
        if key in seen or key in shared or not track.is_file():
            continue
        seen.add(key)
        tracks.append(track)
    return tracks


def _is_plain_name(name):
    return bool(name) and "/" not in name and "\\" not in name and name not in (".", "..") \
        and not Path(name).is_absolute() and ":" not in name


def _rename_sibling_saves(old_path, new_path, console, folder=None):
    """Carry the battery saves and other core companions along (#134).

    RetroArch's default ``savefile_directory`` puts the in-game save --
    ``.srm``, ``.rtc`` and whatever else the core invents, including
    multi-dotted shapes like ``.data.szsnes`` -- next to the content file
    under the same stem. Matching on "same stem, not a ROM, not artwork" is
    safer than a fixed extension list. Another ROM sharing the stem
    (``Game.sfc`` next to ``Game.smc``) is its own game and stays put, and
    an existing target is never overwritten.

    ``folder`` is where the saves are, the old path's own by default; a game
    renamed in the file manager has them beside its new path (issue 1209).
    """
    folder = old_path.parent if folder is None else folder
    # Disc tracks are content too: a .gdi names its tracks by file name, so
    # renaming them along with the sheet would break the game. A file of a
    # track extension no sheet names is a save (a Flycast memory card the disc
    # had no product id for, so it is named Game.A1.bin; issue 1213).
    rom_extensions = set(get_supported_extensions(console))
    listed = folder_listed_files(folder)
    art_extensions = {f".{ext.lower().lstrip('.')}" for ext in SUPPORTED_COVER_EXTS}
    # A ROM patch's saves carry its whole file name (issue 1169), so a ROM
    # rename leaves a patch beside it and the patch's saves alone.
    old_stem = rom_patches.save_stem(old_path)
    new_stem = rom_patches.save_stem(new_path)
    siblings = [path for path in sorted(folder.iterdir()) if path not in (old_path, new_path)]
    # Never another game's save whose name starts with this one's (issue 1308).
    is_own = save_name_matcher(old_stem, siblings, console)
    moved = 0
    for sibling in siblings:
        if not sibling.is_file() or not is_own(sibling.name) or rom_patches.is_patch(sibling):
            continue
        suffix = sibling.suffix.lower()
        if suffix in rom_extensions or suffix in art_extensions or same_file_key(sibling) in listed:
            continue
        remainder = sibling.name[len(old_stem):]
        if rom_patches.names_a_patch_save(remainder):
            # ``Game.bps.srm``: the save of the patch beside the ROM.
            continue
        target = new_path.with_name(f"{new_stem}{remainder}")
        if target.exists():
            logger.warning(
                "rom_actions sibling save skipped, target exists: %s -> %s",
                sibling, target,
            )
            continue
        try:
            sibling.rename(target)
            moved += 1
        except OSError as exc:
            logger.warning(
                "rom_actions sibling save rename failed: path=%s error=%s", sibling, exc
            )
    if moved:
        logger.info(
            "rom_actions sibling saves renamed: old=%s new=%s files=%d",
            old_stem, new_stem, moved,
        )
    return moved


def follow_moved_rom(
    roms_dir, move, cache_dir=None, states_dir=None, screenshots_dir=None
):
    """What a rename in the app carries along, for a game renamed outside it.

    ``move`` is a :class:`openemux.core.game_relink.Move` (issue 1209). Within
    one console only: the save states, screenshots and artwork live in the
    console's own folders. When the file's name changed, its states and
    screenshots take the new name, and so do the battery saves beside it --
    unless another game still answers to the old name there, and never over
    a save the new name already has. When the display name changed, the
    artwork follows, never over art the new name already has. Returns how
    many battery saves were renamed.
    """
    if move.old_console != move.new_console:
        logger.info("rom_actions moved across consoles, companions stay: %s", move.new_path)
        return 0
    console = move.new_console
    old_path, new_path = Path(move.old_path), Path(move.new_path)
    moved = 0
    if old_path.stem != new_path.stem:
        rom_extensions = {ext.lower() for ext in get_supported_extensions(console)}
        folder = new_path.parent
        try:
            namesakes = [
                sibling
                for sibling in folder.iterdir()
                if sibling.stem == old_path.stem and sibling.suffix.lower() in rom_extensions
            ]
            if not namesakes:
                moved = _rename_sibling_saves(old_path, new_path, console, folder=folder)
        except OSError as exc:
            logger.warning("rom_actions moved saves not followed: %s: %s", new_path, exc)
        if states_dir is not None:
            save_states.rename_states(states_dir, old_path.stem, new_path.stem)
        if screenshots_dir is not None:
            screenshots.rename_screenshots(screenshots_dir, old_path.stem, new_path.stem)
    if move.old_name and move.new_name and move.old_name != move.new_name:
        # Never over art the new name already has: unlike a rename in the
        # app, the new name was a game of its own in the last scan.
        rename_local_art(roms_dir, console, move.old_name, move.new_name, overwrite=False)
        artwork_sources.rename(roms_dir, console, move.old_name, move.new_name, overwrite=False)
        cartridge_render.drop_cached(console, move.old_name, cache_dir)
    return moved


def can_rename(rom):
    """Whether the game's file may be renamed at all.

    Not an arcade set (issue 1142): FinalBurn Neo opens it by its exact set
    name, so ``sf2.zip`` under any other name is a game that no longer starts.
    Its title can still change, since that is stored apart from the file.
    """
    return not is_arcade(rom.get("console"))


def rename_rom(roms_dir, rom, new_name, cache_dir=None, states_dir=None, screenshots_dir=None):
    """Rename a ROM and everything keyed on its name.

    The file keeps its extension; artwork, the cartridge composite, the
    save states under ``states_dir`` and the battery saves next to the file
    follow the new name (#134). Returns the updated rom dict (a copy) so
    the caller can re-index it.

    For an archive holding several ROMs the *display name* cannot change --
    the card is named after the entry inside, which stays as it is -- so
    everything keyed on the display name deliberately stays put; only the
    container file and its stem-keyed companions move.
    """
    if not can_rename(rom):
        raise RomActionError("an arcade set keeps its name: FinalBurn Neo opens it by that name")
    new_name = sanitize_rom_name(new_name)
    console = rom["console"]
    old_name = rom["name"]
    old_path = Path(rom["path"])
    if not old_path.exists():
        raise RomActionError(f"{old_path} is no longer on disk")

    new_path = old_path.with_name(f"{new_name}{old_path.suffix}")
    if new_path != old_path and new_path.exists():
        raise RomActionError(f"{new_path.name} already exists")

    # An archive shows the name of the ROM *inside* it, not its own, so
    # renaming only the container would leave the card unchanged. With
    # several entries there is no single card to follow: the display name
    # keeps the inner entry's name (#134).
    display_name = new_name
    if is_archive(old_path):
        extensions = get_supported_extensions(console)
        if len(archive_entries(old_path, extensions)) == 1:
            rename_archive_rom_entry(old_path, new_name, extensions)
        else:
            display_name = old_name

    if new_path != old_path:
        old_path.rename(new_path)
        _rename_sibling_saves(old_path, new_path, console)
        if states_dir is not None:
            # States are keyed on the content file stem (#73), so they move
            # with the file, not with the display name.
            save_states.rename_states(
                states_dir, save_states.rom_state_stem(old_path), save_states.rom_state_stem(new_path)
            )
        if screenshots_dir is not None:
            # Screenshots carry the same stem in their names (issue 1133).
            screenshots.rename_screenshots(
                screenshots_dir, save_states.rom_state_stem(old_path), save_states.rom_state_stem(new_path)
            )

    if display_name != old_name:
        rename_local_art(roms_dir, console, old_name, display_name)
        artwork_sources.rename(roms_dir, console, old_name, display_name)
        cartridge_render.drop_cached(console, old_name, cache_dir)

    logger.info(
        "rom_actions renamed: console=%s old=%s new=%s display=%s path=%s",
        console,
        old_name,
        new_name,
        display_name,
        new_path,
    )
    renamed = dict(rom)
    renamed["name"] = display_name
    renamed["path"] = str(new_path)
    return renamed
