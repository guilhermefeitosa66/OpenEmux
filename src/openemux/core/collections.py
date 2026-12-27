"""User-defined collections: named lists of games that span consoles.

Favorites already proved the mechanic -- a flat file of absolute ROM paths,
console resolved from the path, missing files skipped on load. This generalises
it from one hard-coded bucket to as many named ones as the user wants.

Each collection is a ``<slug>.list`` file under ``playlists/collections/``; an
``collections.yaml`` index maps slug -> display name and keeps the sidebar
order stable, so a rename never has to move a file and names are free to hold
characters a filename could not.

A smart playlist (issue 1170) has a ``<slug>.rules.yaml`` instead of a list:
the definition ``core.smart_collections`` evaluates. Its games are whatever
the injected ``smart_resolver`` says match right now, so it is never added to
or removed from by hand, and a renamed or deleted ROM leaves it alone. The
index marks it ``kind: smart``; the rules file is the other proof, because an
older OpenEmux rewrites the index with only slug and name -- the rules file
survives that downgrade, and the playlist is smart again on the way back.
"""

import logging
import re
from pathlib import Path

import yaml

from openemux.core.atomic_write import atomic_write_text
from openemux.core.paths import read_path_lines, write_path_lines
from openemux.core.smart_collections import parse_definition
from openemux.core.state_recovery import quarantine_state_file

logger = logging.getLogger(__name__)

INDEX_FILENAME = "collections.yaml"
RULES_SUFFIX = ".rules.yaml"

#: ``list_collections()``'s ``kind``: a hand-made list or a smart playlist.
KIND_LIST = "list"
KIND_SMART = "smart"


def _name_from_slug(slug):
    """A readable name for a slug whose display name was lost."""
    return " ".join(part.capitalize() for part in str(slug).split("-") if part) or str(slug)


def slugify(name):
    """A filesystem-safe slug for a collection name (may be empty)."""
    text = (name or "").strip().lower()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    return text.strip("-")


class CollectionManager:
    def __init__(self, collections_dir, entries_loader=None, smart_resolver=None):
        """``entries_loader(paths)`` turns a list of ROM paths into rom entries.

        Injected so this module stays free of the playlist/scanner machinery and
        stays testable; the window wires in ``PlaylistManager.entries_for_paths``.

        ``smart_resolver(slug, definition)`` returns the rom entries a smart
        playlist holds right now (issue 1170); the window wires in its
        library-wide evaluation. Without one a smart playlist is empty.
        """
        self.collections_dir = Path(collections_dir)
        self._entries_loader = entries_loader
        self.smart_resolver = smart_resolver

    # -- index -------------------------------------------------------------
    @property
    def index_path(self):
        return self.collections_dir / INDEX_FILENAME

    def _load_index(self):
        if not self.index_path.exists():
            # A missing index is the same loss as an unreadable one: the
            # <slug>.list files are still there, and returning [] would let
            # the next mutation write an index that orphans all of them.
            return self._rebuild_index_from_list_files()
        try:
            raw = yaml.safe_load(self.index_path.read_text(encoding="utf-8")) or {}
            if not isinstance(raw, dict):
                raise ValueError(f"not a mapping: {type(raw).__name__}")
            entries = raw.get("collections", []) or []
        except Exception as exc:
            # An empty list here was the worst answer available: every
            # mutation is load -> mutate -> save, so creating one collection
            # after a bad read wrote an index holding only that one and
            # orphaned every existing <slug>.list for good. Keep the broken
            # index and rebuild what the directory can still prove (#209).
            quarantine_state_file(self.index_path, exc)
            rebuilt = self._rebuild_index_from_list_files()
            if rebuilt:
                logger.warning(
                    "collections index rebuilt from the list files: %s",
                    ", ".join(entry["slug"] for entry in rebuilt),
                )
            return rebuilt

        result = []
        seen = set()
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            slug = str(entry.get("slug") or "").strip()
            name = str(entry.get("name") or "").strip()
            if not slug or not name or slug in seen:
                continue
            seen.add(slug)
            kept = {"slug": slug, "name": name}
            if entry.get("kind") == KIND_SMART:
                kept["kind"] = KIND_SMART
            result.append(kept)
        return result

    def _rebuild_index_from_list_files(self):
        """The collections the ``<slug>.list`` and rules files on disk prove exist.

        The display name is the one casualty -- only the index knew it -- so
        the slug is turned back into something readable ("best-of-snes" ->
        "Best Of Snes"). The user renames it; the games are all still there.
        """
        try:
            list_slugs = [path.stem for path in self.collections_dir.glob("*.list")]
            smart_slugs = [
                path.name[: -len(RULES_SUFFIX)]
                for path in self.collections_dir.glob(f"*{RULES_SUFFIX}")
            ]
        except OSError:
            return []
        smart = set(smart_slugs)
        result = []
        for slug in sorted(set(list_slugs) | smart):
            if not slug:
                continue
            entry = {"slug": slug, "name": _name_from_slug(slug)}
            if slug in smart:
                entry["kind"] = KIND_SMART
            result.append(entry)
        return result

    def _save_index(self, collections):
        payload = {"version": 1, "collections": collections}
        atomic_write_text(
            self.index_path,
            yaml.safe_dump(payload, sort_keys=False, allow_unicode=True),
        )

    # -- queries -----------------------------------------------------------
    def list_collections(self):
        """Collections in sidebar order: ``[{"slug", "name", "kind"}, ...]``."""
        return [
            {
                "slug": entry["slug"],
                "name": entry["name"],
                "kind": KIND_SMART if self._entry_is_smart(entry) else KIND_LIST,
            }
            for entry in self._load_index()
        ]

    def list_slugs(self, kind=None):
        """The slugs in sidebar order; only those of ``kind`` when given."""
        return [
            entry["slug"]
            for entry in self.list_collections()
            if kind is None or entry["kind"] == kind
        ]

    def _entry_is_smart(self, entry):
        return entry.get("kind") == KIND_SMART or self._rules_file(entry["slug"]).exists()

    def is_smart(self, slug):
        """Whether ``slug`` is a smart playlist (issue 1170)."""
        for entry in self._load_index():
            if entry["slug"] == slug:
                return self._entry_is_smart(entry)
        return False

    def get_name(self, slug):
        for entry in self._load_index():
            if entry["slug"] == slug:
                return entry["name"]
        return None

    def exists_name(self, name):
        target = (name or "").strip().casefold()
        return any(entry["name"].casefold() == target for entry in self._load_index())

    def _list_file(self, slug):
        return self.collections_dir / f"{slug}.list"

    def _rules_file(self, slug):
        return self.collections_dir / f"{slug}{RULES_SUFFIX}"

    def paths(self, slug):
        """The collection's ROM paths; a smart playlist's are its matches now."""
        if self.is_smart(slug):
            return [str(rom.get("path", "")) for rom in self._resolve(slug)]
        return self._list_paths(slug)

    def _list_paths(self, slug):
        list_file = self._list_file(slug)
        if not list_file.exists():
            return []
        out = []
        seen = set()
        for value in read_path_lines(list_file):
            if value not in seen:
                seen.add(value)
                out.append(value)
        return out

    def contains(self, slug, rom_path):
        return str(Path(rom_path)) in set(self.paths(slug))

    def load_entries(self, slug):
        if self.is_smart(slug):
            return self._resolve(slug)
        if self._entries_loader is None:
            return []
        return self._entries_loader(self._list_paths(slug))

    # -- smart playlists (issue 1170) ---------------------------------------
    def rules(self, slug):
        """A smart playlist's definition, None for a hand-made list.

        A rules file that cannot be read is set aside, and the playlist reads
        as having no rules -- it stays a smart playlist, empty until its rules
        are set again, and nothing else is lost (#209).
        """
        if not self.is_smart(slug):
            return None
        rules_file = self._rules_file(slug)
        if not rules_file.exists():
            return parse_definition(None)
        try:
            raw = yaml.safe_load(rules_file.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError(f"not a mapping: {type(raw).__name__}")
        except Exception as exc:
            quarantine_state_file(rules_file, exc)
            # The rules file may have been the only proof it is smart (an
            # index an older version rewrote): the index says so from now on.
            self._mark_smart(slug)
            return parse_definition(None)
        return parse_definition(raw)

    def _mark_smart(self, slug):
        collections = self._load_index()
        for entry in collections:
            if entry["slug"] == slug and entry.get("kind") != KIND_SMART:
                entry["kind"] = KIND_SMART
                self._save_index(collections)
                return

    def _resolve(self, slug):
        if self.smart_resolver is None:
            return []
        return list(self.smart_resolver(slug, self.rules(slug)))

    def _write_rules(self, slug, definition):
        payload = {"version": 1, **parse_definition(definition)}
        self.collections_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_text(
            self._rules_file(slug),
            yaml.safe_dump(payload, sort_keys=False, allow_unicode=True),
        )

    def create_smart(self, name, definition):
        """Create a smart playlist, returning its slug. Raises ``ValueError``."""
        slug = self._add_to_index(name, kind=KIND_SMART)
        self._write_rules(slug, definition)
        return slug

    def set_rules(self, slug, definition):
        """Replace a smart playlist's rules. Raises ``ValueError`` for a list."""
        if not self.is_smart(slug):
            raise ValueError("not a smart playlist")
        self._write_rules(slug, definition)

    def convert_to_list(self, slug):
        """Freeze a smart playlist into a hand-made one with today's games.

        Returns how many games it kept. The rules are gone afterwards.
        """
        if not self.is_smart(slug):
            raise ValueError("not a smart playlist")
        paths = self.paths(slug)
        self.collections_dir.mkdir(parents=True, exist_ok=True)
        self._write_paths(slug, paths)
        collections = self._load_index()
        for entry in collections:
            if entry["slug"] == slug:
                entry.pop("kind", None)
        self._save_index(collections)
        rules_file = self._rules_file(slug)
        if rules_file.exists():
            rules_file.unlink()
        return len(paths)

    # -- mutations ---------------------------------------------------------
    def create(self, name):
        """Create a collection, returning its slug. Raises ``ValueError``.

        Names must be non-empty and unique case-insensitively; the slug is made
        unique by suffixing so two names that slugify the same still coexist.
        """
        slug = self._add_to_index(name)
        # A rules file left by a smart playlist an older version deleted (it
        # only knew the list file) would make this new list smart.
        stale_rules = self._rules_file(slug)
        if stale_rules.exists():
            stale_rules.unlink()
        # Touch the list file so the collection exists even while empty.
        self.collections_dir.mkdir(parents=True, exist_ok=True)
        self._list_file(slug).touch(exist_ok=True)
        return slug

    def _add_to_index(self, name, kind=None):
        name = (name or "").strip()
        if not name:
            raise ValueError("empty name")
        if self.exists_name(name):
            raise ValueError("duplicate name")
        collections = self._load_index()
        slug = self._unique_slug(slugify(name) or "collection", {c["slug"] for c in collections})
        entry = {"slug": slug, "name": name}
        if kind is not None:
            entry["kind"] = kind
        collections.append(entry)
        self._save_index(collections)
        return slug

    def _unique_slug(self, base, taken):
        if base not in taken:
            return base
        index = 2
        while f"{base}-{index}" in taken:
            index += 1
        return f"{base}-{index}"

    def rename(self, slug, name):
        name = (name or "").strip()
        if not name:
            raise ValueError("empty name")
        collections = self._load_index()
        for entry in collections:
            if entry["slug"] != slug and entry["name"].casefold() == name.casefold():
                raise ValueError("duplicate name")
        found = False
        for entry in collections:
            if entry["slug"] == slug:
                entry["name"] = name
                found = True
        if not found:
            raise ValueError("unknown collection")
        self._save_index(collections)

    def delete(self, slug):
        collections = [c for c in self._load_index() if c["slug"] != slug]
        self._save_index(collections)
        for path in (self._list_file(slug), self._rules_file(slug)):
            if path.exists():
                path.unlink()

    def replace_all(self, entries):
        """Make ``entries`` the only collections, in their order (issue 1461).

        Each is ``{"slug", "name", "kind"}`` with ``games`` (ROM paths) or, for
        a smart playlist, ``rules``. A slug is kept where it can be, since
        smart rules name collections by it. The files of the collections that
        go are deleted last, after the new index is written.
        """
        index = []
        taken = set()
        for entry in entries:
            name = entry["name"].strip()
            if not name:
                continue
            slug = slugify(entry["slug"]) or slugify(name) or "collection"
            slug = self._unique_slug(slug, taken)
            taken.add(slug)
            kept = {"slug": slug, "name": name}
            if entry.get("kind") == KIND_SMART:
                kept["kind"] = KIND_SMART
                self._write_rules(slug, entry.get("rules"))
                self._list_file(slug).unlink(missing_ok=True)
            else:
                self._write_paths(slug, entry.get("games", []))
                self._rules_file(slug).unlink(missing_ok=True)
            index.append(kept)
        if not index and not self.collections_dir.is_dir():
            return
        self._save_index(index)
        for suffix in (".list", RULES_SUFFIX):
            for path in list(self.collections_dir.glob(f"*{suffix}")):
                if path.name[: -len(suffix)] not in taken:
                    path.unlink()

    def _write_paths(self, slug, paths):
        # A collection is a bag of ROM paths, so it needs the same
        # surrogate-safe encoding the playlists use (issue #214), and the same
        # relative form inside a portable folder (issue #767).
        write_path_lines(self._list_file(slug), paths)

    def add(self, slug, rom_paths):
        """Add ROM paths, skipping duplicates. Returns how many were new.

        A smart playlist takes nothing by hand: 0.
        """
        if self.is_smart(slug):
            return 0
        existing = self._list_paths(slug)
        seen = set(existing)
        added = 0
        for rom_path in rom_paths:
            value = str(Path(rom_path))
            if value not in seen:
                seen.add(value)
                existing.append(value)
                added += 1
        if added:
            self._write_paths(slug, existing)
        return added

    def remove(self, slug, rom_paths):
        if self.is_smart(slug):
            return 0
        targets = {str(Path(p)) for p in rom_paths}
        existing = self._list_paths(slug)
        kept = [p for p in existing if p not in targets]
        removed = len(existing) - len(kept)
        if removed:
            self._write_paths(slug, kept)
        return removed

    def all_paths(self):
        """Every game in any collection, smart playlists aside (issue 1209)."""
        paths = set()
        for slug in self.list_slugs(KIND_LIST):
            paths.update(self._list_paths(slug))
        return paths

    def repath_rom(self, old_path, new_path):
        """Follow a renamed ROM across every collection."""
        old_line = str(Path(old_path))
        new_line = str(Path(new_path))
        for slug in self.list_slugs(KIND_LIST):
            paths = self._list_paths(slug)
            if old_line not in paths:
                continue
            self._write_paths(slug, [new_line if p == old_line else p for p in paths])

    def forget_rom(self, rom_path):
        """Drop a deleted ROM from every collection."""
        line = str(Path(rom_path))
        for slug in self.list_slugs(KIND_LIST):
            paths = self._list_paths(slug)
            if line in paths:
                self._write_paths(slug, [p for p in paths if p != line])
