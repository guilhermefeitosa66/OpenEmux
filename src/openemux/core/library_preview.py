"""What a restore will do to each game, before anything is written (issue 1479).

The restore's dialog lists the games of the backup by title, with their
console and cover, in groups: those already here (with what a merge adds to
each), the new ones, those whose file is not here yet and those another file
has the place of. With Replace it also lists the games here that lose their
library data. :func:`build_preview` gathers all of it from the restore's plan
on the worker thread that made the plan; the dialog only shows it.

What a merge adds comes from :func:`library_merge.changes_by_game`, run on
the stores as they are now: the merge itself runs on the stores as they are
at the next start, the same ones unless the player changes the game before.

Widget-free, one test file.
"""

from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from openemux.core import library_merge, library_stores
from openemux.core.library_backup import KIND_COVER, KIND_LABEL, file_kind
from openemux.core.library_restore import MODE_MERGE
from openemux.core.systems import SYSTEM_IDS

GROUP_CLEARED = "cleared"
GROUP_HERE = "here"
GROUP_NEW = "new"
GROUP_WAITING = "waiting"
GROUP_LEFT_OUT = "left_out"

#: The groups in the order they are listed.
GROUPS = (GROUP_CLEARED, GROUP_HERE, GROUP_NEW, GROUP_WAITING, GROUP_LEFT_OUT)

#: What a merge adds as a picture, beside :mod:`library_merge`'s changes.
CHANGE_COVER = "cover"
CHANGE_LABEL = "label"
_ART_CHANGES = {KIND_COVER: CHANGE_COVER, KIND_LABEL: CHANGE_LABEL}


@dataclass
class PreviewGame:
    """One game as the preview lists it."""

    title: str
    console: str
    #: Its path here, or the one it will have.
    path: str
    #: What the cover is found by here: ``{"path", "console", "name"}``.
    rom: dict
    #: The backup's cover of the game, a member of the archive, if it has one.
    cover_member: str = ""
    #: What a merge adds (``library_merge.changes_by_game``), in order.
    changes: list = field(default_factory=list)


@dataclass
class Preview:
    """The groups of games, by mode."""

    #: The backup file, for the covers only it has.
    archive: Path
    groups: dict = field(default_factory=dict)

    def games(self, mode):
        """``[(group, [PreviewGame])]`` for ``mode``, without empty groups."""
        listed = []
        for group in GROUPS:
            games = self.groups.get(group) or []
            if group == GROUP_CLEARED and mode == MODE_MERGE:
                continue
            if group == GROUP_HERE and mode == MODE_MERGE:
                # The ones a merge adds something to first.
                games = sorted(games, key=lambda game: not game.changes)
            if games:
                listed.append((group, games))
        return listed

    def count(self, group):
        return len(self.groups.get(group) or [])


def build_preview(backup, plan, config, index):
    """The :class:`Preview` of restoring ``backup`` by ``plan``.

    ``index`` is what the scans found (``PlaylistManager.indexed_roms``), as
    for the plan. Reads the stores here, and writes nothing.
    """
    here = _read_here(config)
    paths = {**plan.found, **plan.waiting}
    theirs = library_stores.remap_stores(backup.stores, paths.get)
    merged = library_merge.merge_stores(here, theirs)
    changes = library_merge.changes_by_game(here, merged)
    titles = _titles(merged.get("game_metadata") or {})
    covers = _backup_covers(backup)
    names_here = {path: entry[1] for path, entry in index.items()}
    art = {}
    for file in plan.for_mode(MODE_MERGE).files:
        if file.kind in _ART_CHANGES:
            art.setdefault((file.console, file.target.stem), []).append((_ART_CHANGES[file.kind],))

    def game(number, path):
        entry = backup.games[number]
        name = names_here.get(path) or entry["name"] or Path(path).stem
        listed = PreviewGame(
            title=titles.get(path) or name,
            console=entry["console"],
            path=path,
            rom={"path": path, "console": entry["console"], "name": name},
            cover_member=covers.get((entry["folder"], entry["name"]), ""),
            changes=list(changes.get(path, ())),
        )
        listed.changes += art.get((entry["console"], name), [])
        return listed

    groups = {group: [] for group in GROUPS}
    for number, path in plan.found.items():
        groups[GROUP_HERE if number in plan.matched else GROUP_NEW].append(game(number, path))
    for number, path in plan.waiting.items():
        groups[GROUP_WAITING].append(game(number, path))
    restored = paths.keys()
    for number, entry in backup.games.items():
        if number not in restored and entry["console"] in SYSTEM_IDS:
            groups[GROUP_LEFT_OUT].append(
                PreviewGame(
                    title=_backup_title(backup, number) or entry["name"] or PurePosixPath(entry["path"]).stem,
                    console=entry["console"],
                    path=entry["path"],
                    rom={},
                    cover_member=covers.get((entry["folder"], entry["name"]), ""),
                )
            )
    here_titles = _titles(here.get("game_metadata") or {})
    for path in plan.cleared:
        console, name = (index.get(path) or ("", Path(path).stem))[:2]
        groups[GROUP_CLEARED].append(
            PreviewGame(
                title=here_titles.get(path) or name, console=console, path=path,
                rom={"path": path, "console": console, "name": name} if console else {},
            )
        )
    for games in groups.values():
        games.sort(key=lambda listed: (listed.title.casefold(), listed.console, listed.path))
    return Preview(archive=backup.path, groups=groups)


def _read_here(config):
    """The stores here; one that cannot be read is empty, as the start-up
    would make it."""
    stores = {}
    for name, layout in library_stores.BACKED_UP.items():
        try:
            stores[name] = layout.read(config, name)
        except (OSError, *library_stores.DAMAGED):
            stores[name] = layout.empty()
    return stores


def _titles(metadata):
    return {
        game: entry["title"].strip()
        for game, entry in metadata.items()
        if isinstance(entry, dict) and isinstance(entry.get("title"), str) and entry["title"].strip()
    }


def _backup_title(backup, number):
    entry = (backup.stores.get("game_metadata") or {}).get(number)
    title = entry.get("title") if isinstance(entry, dict) else None
    return title.strip() if isinstance(title, str) else ""


def _backup_covers(backup):
    """``{(folder, game name): member}`` of the covers in the backup."""
    covers = {}
    for file in backup.files:
        console = backup.folders[file["folder"]][0]
        if console in SYSTEM_IDS and file_kind(console, file["path"]) == KIND_COVER:
            covers.setdefault((file["folder"], PurePosixPath(file["path"]).stem), file["member"])
    return covers
