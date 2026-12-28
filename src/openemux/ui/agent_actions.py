"""What each MCP tool does in the running app (issue 1031).

One method per tool of :mod:`openemux.core.mcp.catalog`, named ``tool_<name>``,
and one per resource. Every method runs on the GTK main loop (the bridge host
puts it there) and goes through the window's own methods -- the ones its
menus, dialogs and Settings call -- so a change made by an agent is the same
change a click makes, refreshed on screen the same way.

Arguments have already passed the catalog's schema; what is checked here is
what only the app knows (a game that is not in the library, a theme that does
not exist). Those raise :class:`AgentError`, whose text goes back to the agent.

Nothing returned here carries a password, a token or a path outside the
library and the OpenEmux folders.
"""

import logging
import re
from pathlib import Path, PurePosixPath

from openemux import __version__
from openemux.core import save_history, save_states, smart_collections
from openemux.core.bezels import CUSTOM
from openemux.core.bios_manager import scan_all_bios_status, scan_console_bios_status
from openemux.core.cartridge_colors import CARTRIDGE_COLOR_TABLE, parse_hex
from openemux.core.collections import KIND_SMART
from openemux.core.config import ARTWORK_PROVIDER_IDS
from openemux.core.core_options import options_for_core
from openemux.core.cover_sync import (
    COVER_ART_TYPE_BOXART,
    COVER_ART_TYPE_CARTRIDGE_LABEL,
    build_artwork_passes,
)
from openemux.core import cartridge_render
from openemux.core.rom_actions import can_rename
from openemux.core.custom_themes import KEYS_BY_NAME, clean_name, validate_value
from openemux.core.game_metadata import display_title
from openemux.core.input_actions import get_actions_for_console, retroarch_key_token
from openemux.core.library_search import fold, matches, parse_query
from openemux.core.library_view import (
    SORT_ORDERS,
    normalize_sort_order,
    normalize_table_columns,
    parse_metadata_sort,
)
from openemux.core.mcp.launch import package_kind
from openemux.core.mcp.theme_reference import agent_keys
from openemux.core import rom_patches
from openemux.core.paths import display_text
from openemux.core.rom_importer import collect_ambiguous_extensions
from openemux.core.scraper import COVER_ART, LABEL_ART, SUPPORTED_COVER_EXTS
from openemux.core.systems import SYSTEM_IDS, get_system_display_name, resolve_system_id
from openemux.core.theme import READY_MADE, THEMES
from openemux.ui.scopes import (
    ALL_CONSOLES_ID,
    FAVORITES_ID,
    HIDDEN_ID,
    RECENT_ID,
    collection_scope,
    collection_slug,
    is_collection_scope,
)

logger = logging.getLogger(__name__)

#: The artwork sync's pass for each kind an agent names.
#: What a keyboard binding may be once translated: RetroArch's key names are
#: plain words (``a``, ``f1``, ``kp_plus``), and anything else -- a newline
#: above all -- would reach the --appendconfig file as text of its own.
KEY_TOKEN = re.compile(r"[a-z0-9_]{1,24}")

PASS_TYPES = {"cover": COVER_ART_TYPE_BOXART, "label": COVER_ART_TYPE_CARTRIDGE_LABEL}

#: How many games list_games returns when the agent names no limit.
DEFAULT_LIMIT = 200


class AgentError(Exception):
    """A call the app cannot carry out; the message is the agent's answer."""


def _kind(name):
    return LABEL_ART if name == "label" else COVER_ART


#: What parts a game's id when it is looked up.
_SEPARATORS = re.compile(r"[\\/]+")


def _spelling(name):
    """``name`` in the one form every way of writing a game's id comes down to.

    An agent reads a byte that is not valid UTF-8 as ``\\udce9`` (issue 1489).
    It may send that back as it is, with the backslash doubled as the JSON text
    of an answer has it, or as the surrogate the escape stands for; and any
    ``/`` may come as a Windows ``\\``.
    """
    return _SEPARATORS.sub("/", display_text(name))


class AgentActions:
    def __init__(self, window):
        self.win = window

    @property
    def config(self):
        return self.win.config_manager

    # ----- games -------------------------------------------------------------
    def game_id(self, rom):
        """A game's name for an agent: its path in the ROMs folder.

        Exact, so two games never share one in here; what UTF-8 cannot write
        is escaped on the way out (``bridge.encode``).
        """
        path = Path(rom["path"])
        try:
            return PurePosixPath(*path.relative_to(Path(self.win.roms_path)).parts).as_posix()
        except ValueError:
            return str(path)

    def library(self):
        """Every game of every console in the library, by id; the hidden ones
        too, which an id still finds (issue 1459)."""
        games = {}
        for console in self.win.library_consoles:
            for rom in self.win.playlist_manager.load_playlist(console):
                games[self.game_id(rom)] = rom
        return games

    def names(self):
        """The library by :func:`_spelling`: each game under its id and its
        full path, as ``(name, rom)`` with the name an agent reads."""
        names = {}
        for game_id, rom in self.library().items():
            for name in {game_id, str(rom["path"])}:
                names.setdefault(_spelling(name), []).append((display_text(name), rom))
        return names

    @staticmethod
    def _find(game, names):
        """The game called ``game``, or ``None``.

        A name written exactly as the agent read it wins. Any other spelling
        (the backslash doubled, separators turned) only finds a game when no
        other one shares it: ``\\udce9`` turned into ``/udce9`` is also the
        path of a file in a subfolder, and picking that one could delete the
        wrong game. Refused, too, when the exact name fits two files: one whose
        name has a bad byte, one whose name really is the escape.
        """
        found = names.get(_spelling(game), [])
        shown = display_text(game)
        roms = [rom for name, rom in found if name == shown] or [rom for _name, rom in found]
        roms = list({id(rom): rom for rom in roms}.values())
        if len(roms) > 1:
            raise AgentError(
                f"{game!r} fits {len(roms)} games in the library, and OpenEmux cannot "
                "tell which one is meant. Ask the user to rename one of them in OpenEmux."
            )
        return roms[0] if roms else None

    def resolve(self, game, names=None):
        names = self.names() if names is None else names
        rom = self._find(game, names) or self._resolve_by_console_id(game, names)
        if rom is None:
            raise AgentError(f"No game {game!r} in the library. Use list_games to find it.")
        return rom

    def _resolve_by_console_id(self, game, names):
        """``SFC/Game.sfc`` after the folder was renamed to ``snes`` (issue 1147).

        Ids an agent kept from before a rename name the console id as the
        folder; tried against every folder of that console.
        """
        parts = PurePosixPath(_spelling(game)).parts
        if len(parts) < 2:
            return None
        console = resolve_system_id(parts[0])
        if console not in SYSTEM_IDS:
            return None
        rest = PurePosixPath(*parts[1:]).as_posix()
        for folder in self.config.library_layout().entries_for(console):
            rom = self._find(f"{folder.name}/{rest}", names)
            if rom is not None:
                return rom
        return None

    def resolve_many(self, games):
        names = self.names()
        return [self.resolve(game, names) for game in games]

    def summary(self, rom):
        return {
            "id": self.game_id(rom),
            "name": rom["name"],
            "console": rom["console"],
            "favorite": self.win.playlist_manager.is_favorite(rom["path"]),
            **self._patch_summary(rom),
        }

    def _patch_summary(self, rom):
        """A ROM patch's base and status (issue 1169); nothing for a ROM."""
        status = rom_patches.patch_status(rom)
        if status is None:
            return {}
        base = rom["patch"].get("base") or ""
        return {
            "patch": {
                "format": rom["patch"].get("format"),
                "status": status,
                "base": self.game_id({"path": base}) if base else None,
            }
        }

    # ----- scopes --------------------------------------------------------------
    def scope_id(self, scope):
        """The UI's scope id for an agent's scope word."""
        if scope in (None, "all"):
            return ALL_CONSOLES_ID
        if scope == "favorites":
            return FAVORITES_ID
        if scope == "recent":
            return RECENT_ID
        if scope == "hidden":
            return HIDDEN_ID
        if scope.startswith("collection:"):
            slug = scope[len("collection:"):]
            if self.win.collection_manager.get_name(slug) is None:
                raise AgentError(f"No collection {slug!r}. Use list_collections.")
            return collection_scope(slug)
        if scope in SYSTEM_IDS:
            return scope
        raise AgentError(
            f"Unknown scope {scope!r}: use all, favorites, recent, hidden, a console id or collection:<id>."
        )

    def scope_word(self, scope_id):
        if scope_id == ALL_CONSOLES_ID:
            return "all"
        if scope_id == FAVORITES_ID:
            return "favorites"
        if scope_id == RECENT_ID:
            return "recent"
        if scope_id == HIDDEN_ID:
            return "hidden"
        if is_collection_scope(scope_id):
            return f"collection:{collection_slug(scope_id)}"
        return scope_id

    def scope_games(self, scope_id, with_hidden=False):
        """The games of a scope. Hidden ones are in "hidden" alone, unless
        ``with_hidden``: a cover sync or a lookup covers them (issue 1459)."""
        library = self.library()
        hidden = self.win.hidden_games.paths()
        if scope_id == HIDDEN_ID:
            return [rom for rom in library.values() if str(rom["path"]) in hidden]
        if not with_hidden:
            library = {key: rom for key, rom in library.items() if str(rom["path"]) not in hidden}
        if scope_id == ALL_CONSOLES_ID:
            return list(library.values())
        if scope_id == FAVORITES_ID:
            return [rom for rom in library.values() if self.win.playlist_manager.is_favorite(rom["path"])]
        by_path = {str(rom["path"]): rom for rom in library.values()}
        if scope_id == RECENT_ID:
            paths = self.win.play_history.recent()
        elif is_collection_scope(scope_id):
            paths = self.win.collection_manager.paths(collection_slug(scope_id))
        else:
            return [rom for rom in library.values() if rom["console"] == scope_id]
        return [by_path[str(path)] for path in paths if str(path) in by_path]

    # ----- status --------------------------------------------------------------
    def tool_get_status(self, _args):
        runtime = self.win.runtime_manager
        playing = None
        if runtime.is_running() and runtime.active_rom:
            playing = {"id": self.game_id(runtime.active_rom), "name": runtime.active_rom["name"]}
        tasks = [
            {"kind": task["kind"], "label": task["label"], "current": task["current"], "total": task["total"]}
            for task in list(self.win.tasks._tasks.values())
        ]
        return {
            "version": __version__,
            "package": package_kind(),
            "playing": playing,
            "showing": self.scope_word(self.win.current_console or ALL_CONSOLES_ID),
            "big_picture": bool(self.win.big_picture),
            "background_tasks": tasks,
        }

    # ----- library ---------------------------------------------------------------
    def tool_list_consoles(self, args):
        consoles = list(self.win.visible_consoles)
        if args.get("include_empty"):
            consoles += [c for c in SYSTEM_IDS if c not in consoles]
        result = []
        for console in consoles:
            core_path = self.win.runtime_manager.retroarch_launcher.resolve_core_path(console)
            result.append({
                "id": console,
                "name": get_system_display_name(console),
                "games": len(self.win.hidden_games.listed(self.win.playlist_manager.load_playlist(console))),
                "core": Path(core_path).name if core_path else None,
                "missing_bios": self.win.missing_bios_for_console(console),
            })
        return {"consoles": result}

    def tool_list_games(self, args):
        scope_id = self.scope_id(args.get("scope"))
        roms = self.scope_games(scope_id)
        tokens = parse_query(args.get("query", ""))
        if tokens:
            store = self.win.metadata.store
            roms = [
                rom for rom in roms
                if matches(tokens, fold(display_text(rom["name"])) + " " + store.search_text(rom["path"]))
            ]
        if args.get("missing_artwork"):
            roms = [rom for rom in roms if not self.win._has_local_cover(rom)]
        if "sort" in args:
            roms = self.win._sorted_roms(roms, normalize_sort_order(args["sort"]))
        elif scope_id != RECENT_ID:
            roms = self.win._sorted_roms(roms)
        total = len(roms)
        offset = args.get("offset", 0)
        limit = args.get("limit", DEFAULT_LIMIT)
        page = roms[offset:offset + limit]
        return {
            "total": total,
            "offset": offset,
            "games": [self.summary(rom) for rom in page],
        }

    def tool_get_game(self, args):
        rom = self.resolve(args["game"])
        path = rom["path"]
        history = self.win.play_history
        collections = [
            {"id": entry["slug"], "name": entry["name"]}
            for entry in self.win.collection_manager.list_collections()
            if self.win.collection_manager.contains(entry["slug"], path)
        ]
        details = self.summary(rom)
        details.update({
            "hidden": self.win.hidden_games.is_hidden(rom),
            # The name it is shown under (issue 1082): its metadata title, else the file's.
            "title": display_title(rom, self.win.metadata.store),
            "metadata": self.win.metadata.store.get(path),
            # Where its details came from and the sources' own ids (issue 1217).
            "metadata_sources": self.win.metadata.store.sources(path),
            "metadata_ids": self.win.metadata.store.ids(path),
            "collections": collections,
            "last_played": history.last_played(path) or None,
            "play_count": history.play_count(path),
            "play_seconds": history.play_seconds(path),
            "save_states": self._states(rom),
            "core": self.config.get_rom_core_override(path),
            "shader": self.config.get_rom_shader_override(path),
            "cartridge_color": self.config.get_rom_cartridge_color_override(path),
            "cartridge_colors": [entry[0] for entry in CARTRIDGE_COLOR_TABLE],
            "has_cover": self.win._has_local_cover(rom),
            "has_label": self.win._has_local_cover(rom, LABEL_ART),
        })
        return details

    def tool_rescan_library(self, args):
        console = args.get("console")
        if console:
            started = self.win._rescan_single_console(console, show_toast=True)
        else:
            started = self.win._rescan_all_consoles(show_toast=True)
        return {"started": bool(started), "queued": not started}

    def tool_import_roms(self, args):
        paths = [str(Path(p).expanduser()) for p in args["paths"]]
        missing = [p for p in paths if not Path(p).exists()]
        if missing:
            raise AgentError(f"Not found: {', '.join(missing)}")
        console = args.get("console")
        if console is None:
            ambiguous = collect_ambiguous_extensions(
                paths, library=self.win.playlist_manager.load_playlist
            )
            if ambiguous:
                names = ", ".join(sorted(ambiguous))
                raise AgentError(
                    f"These extensions fit more than one console ({names}): call again with console."
                )
        if self.win.imports.running:
            raise AgentError("An import is already running; get_status shows it.")
        self.win.imports._run(paths, {}, forced_console=console)
        return {"started": True, "files": len(paths)}

    def tool_rename_game(self, args):
        rom = self.resolve(args["game"])
        name = args["name"].strip()
        if not name:
            raise AgentError("The new name is empty.")
        if not can_rename(rom):
            raise AgentError("An arcade game keeps its set name; FinalBurn Neo opens it by that name.")
        before = set(self.library())
        self.win._apply_rename(rom, name)
        added = sorted(set(self.library()) - before)
        if not added:
            raise AgentError("OpenEmux could not rename it (see its log for why).")
        return {"renamed": added[0]}

    def tool_delete_game(self, args):
        roms = self.resolve_many(args["games"])
        self.win._delete_roms(roms)
        library = self.library()
        gone = [self.game_id(rom) for rom in roms if self.game_id(rom) not in library]
        return {"moved_to_trash": gone, "failed": [self.game_id(r) for r in roms if self.game_id(r) not in gone]}

    # ----- favorites and collections ------------------------------------------
    def tool_set_favorite(self, args):
        roms = self.resolve_many(args["games"])
        wanted = bool(args["favorite"])
        changed = 0
        for rom in roms:
            if self.win.playlist_manager.is_favorite(rom["path"]) != wanted:
                self.win._toggle_favorite_from_ui(rom)
                changed += 1
        return {"changed": changed}

    def tool_set_hidden(self, args):
        roms = self.resolve_many(args["games"])
        return {"changed": len(self.win.hidden_games.set_hidden(roms, bool(args["hidden"])))}

    def tool_list_collections(self, _args):
        manager = self.win.collection_manager
        collections = []
        for entry in manager.list_collections():
            item = {
                "id": entry["slug"],
                "name": entry["name"],
                "games": len(self.win.hidden_games.listed_paths(manager.paths(entry["slug"]))),
                "kind": entry["kind"],
            }
            if entry["kind"] == KIND_SMART:
                item["rules"] = manager.rules(entry["slug"])
            collections.append(item)
        return {"collections": collections}

    def _collection(self, slug):
        if self.win.collection_manager.get_name(slug) is None:
            raise AgentError(f"No collection {slug!r}. Use list_collections.")
        return slug

    def _hand_made(self, slug):
        """``slug``, refusing a smart collection: nothing is added to it by hand."""
        slug = self._collection(slug)
        if self.win.collection_manager.is_smart(slug):
            raise AgentError(
                f"{slug!r} is a smart collection: its games follow its rules. "
                "Change them with set_smart_collection_rules."
            )
        return slug

    @staticmethod
    def _smart_definition(args):
        """The definition an agent asked for, refusing a rule that cannot work."""
        definition = {"match": args.get("match", smart_collections.MATCH_ALL), "rules": args["rules"]}
        if "limit" in args:
            definition["limit"] = args["limit"]
        for index, rule in enumerate(args["rules"]):
            status = smart_collections.rule_status(rule)
            if status == "unknown":
                ops = ", ".join(smart_collections.field_ops(rule["field"]))
                raise AgentError(f"rules[{index}]: {rule['field']} takes these operators: {ops}.")
            if status == "incomplete":
                raise AgentError(f"rules[{index}]: the value does not fit {rule['op']}.")
            if rule["field"] == "console":
                unknown = [
                    value for value in smart_collections.clean_rule(rule)["value"]
                    if value not in SYSTEM_IDS
                ]
                if unknown:
                    raise AgentError(
                        f"rules[{index}]: no console {', '.join(unknown)}. Use list_consoles."
                    )
        return smart_collections.parse_definition(definition)

    def tool_create_smart_collection(self, args):
        definition = self._smart_definition(args)
        try:
            slug = self.win.smart_playlists.create(args["name"].strip(), definition, select=False)
        except ValueError as exc:
            raise AgentError(f"Could not create it: {exc}") from exc
        return {"id": slug, "games": len(self.win.collection_manager.paths(slug))}

    def tool_set_smart_collection_rules(self, args):
        slug = self._collection(args["collection"])
        if not self.win.collection_manager.is_smart(slug):
            raise AgentError(f"{slug!r} is not a smart collection.")
        definition = self._smart_definition(args)
        self.win.smart_playlists.update(slug, self.win.collection_manager.get_name(slug), definition)
        return {"id": slug, "games": len(self.win.collection_manager.paths(slug))}

    def tool_create_collection(self, args):
        roms = self.resolve_many(args["games"]) if args.get("games") else []
        try:
            slug = self.win.create_collection(args["name"].strip())
        except ValueError as exc:
            raise AgentError(f"Could not create it: {exc}") from exc
        if roms:
            self.win.collection_manager.add(slug, [rom["path"] for rom in roms])
            self.win._after_collection_changed(slug)
        return {"id": slug}

    def tool_rename_collection(self, args):
        slug = self._collection(args["collection"])
        try:
            self.win.rename_collection(slug, args["name"].strip())
        except ValueError as exc:
            raise AgentError(f"Could not rename it: {exc}") from exc
        return {"id": slug, "name": self.win.collection_manager.get_name(slug)}

    def tool_delete_collection(self, args):
        slug = self._collection(args["collection"])
        self.win.delete_collection(slug)
        return {"deleted": slug}

    def tool_add_to_collection(self, args):
        slug = self._hand_made(args["collection"])
        roms = self.resolve_many(args["games"])
        added = self.win.collection_manager.add(slug, [rom["path"] for rom in roms])
        self.win._after_collection_changed(slug)
        return {"added": added}

    def tool_remove_from_collection(self, args):
        slug = self._hand_made(args["collection"])
        roms = self.resolve_many(args["games"])
        self.win.collection_manager.remove(slug, [rom["path"] for rom in roms])
        self.win._after_collection_changed(slug)
        return {"removed": len(roms)}

    # ----- metadata --------------------------------------------------------------
    def tool_set_metadata(self, args):
        roms = self.resolve_many(args["games"])
        store = self.win.metadata.store
        for rom in roms:
            fields = store.get(rom["path"])
            for name, value in args["fields"].items():
                fields[name] = value
            retitled = "title" in args["fields"]
            store.set_fields(rom["path"], fields)
            self.win.metadata.refresh_rom(rom, retitled=retitled)
            # An open details window on the game shows the change (issue 1082).
            self.win.refresh_game_details(rom["path"])
        return {"updated": len(roms)}

    def tool_lookup_metadata(self, args):
        from openemux.core import metadata_lookup

        reason = metadata_lookup.unavailable_reason(self.win.metadata._settings())
        if reason is not None:
            raise AgentError(
                "No game info source can run: the user turns them on in Settings > "
                f"Library > Game info, and adds a ScreenScraper account in Settings > Accounts ({reason})."
            )
        if args.get("games"):
            roms = self.resolve_many(args["games"])
        else:
            roms = self.scope_games(self.scope_id(args.get("scope")), with_hidden=True)
        if not roms:
            raise AgentError("No games to look up.")
        if not self.win.metadata.start_lookup(roms):
            raise AgentError("A lookup is already running; get_status shows it.")
        return {"started": True, "games": len(roms)}

    # ----- play ------------------------------------------------------------------
    def tool_launch_game(self, args):
        rom = self.resolve(args["game"])
        if self.win.runtime_manager.is_running():
            raise AgentError("A game is already running. stop_game first.")
        slot = args.get("state_slot")
        point_id = args.get("starting_point")
        if (slot is not None or point_id) and self.win.game.hardcore_in_effect() and not args.get("without_hardcore"):
            raise AgentError(
                "Hardcore achievements are on, and they refuse save states. "
                "Pass without_hardcore to play this once in softcore."
            )
        hardcore_off = bool(args.get("without_hardcore")) and self.win.game.hardcore_in_effect()
        if point_id:
            point = self._starting_point(rom, point_id)
            # The core that made it, when it is still installed (issue 1215).
            launcher = self.win.runtime_manager.retroarch_launcher
            core = point.core if point.core and launcher.resolve_core_file(point.core) else None
            self.win.game.launch_starting_point(rom, point, core_filename=core, hardcore_off=hardcore_off)
        elif slot is not None:
            states = {state.slot for state in self._state_objects(rom)}
            if slot not in states:
                raise AgentError(f"{rom['name']} has no save state in slot {slot}.")
            if hardcore_off:
                self.win.launch_rom_at_state(rom, slot, hardcore_off=True)
            else:
                self.win.launch_rom_at_state(rom, slot)
        else:
            self.win.game.launch(rom, resume=not args.get("fresh", False))
        return {"launching": self.game_id(rom)}

    def tool_stop_game(self, _args):
        if not self.win.runtime_manager.is_running():
            return {"stopped": False}
        self.win.game.stop()
        return {"stopped": True}

    def _state_objects(self, rom):
        directory = self.config.get_console_states_dir(rom["console"])
        return save_states.list_states(directory, rom["path"])

    def _states(self, rom):
        return [
            {"slot": state.slot, "saved": state.mtime}
            for state in self._state_objects(rom)
        ]

    def tool_list_save_states(self, args):
        return {"states": self._states(self.resolve(args["game"]))}

    def tool_delete_save_state(self, args):
        rom = self.resolve(args["game"])
        for state in self._state_objects(rom):
            if state.slot == args["state_slot"]:
                if not save_states.delete_state(state):
                    raise AgentError("OpenEmux could not delete that save state.")
                for grid in self.win.pages.grids():
                    grid.refresh_rom_play_state(rom)
                return {"deleted": args["state_slot"]}
        raise AgentError(f"{rom['name']} has no save state in slot {args['state_slot']}.")

    # ----- starting points (issue 1215) -------------------------------------------
    def _starting_point(self, rom, point_id):
        for point in self.win.starting_points.list_for(rom["path"], rom["console"]):
            if point.id == point_id:
                return point
        raise AgentError(f"{rom['name']} has no starting point {point_id!r}; list_starting_points has the ids.")

    @staticmethod
    def _point(point):
        return {
            "id": point.id,
            "name": point.name,
            "created": point.created,
            "core": point.core,
            "core_version": point.core_version,
        }

    def tool_list_starting_points(self, args):
        rom = self.resolve(args["game"])
        return {"starting_points": [self._point(point) for point in self.win.starting_points.list_for(rom["path"], rom["console"])]}

    def tool_create_starting_point(self, args):
        rom = self.resolve(args["game"])
        for state in self._state_objects(rom):
            if state.slot == args["state_slot"]:
                point = self.win.starting_point_actions.create(rom, state, args["name"])
                if point is None:
                    raise AgentError("OpenEmux could not make that starting point.")
                return {"starting_point": self._point(point)}
        raise AgentError(f"{rom['name']} has no save state in slot {args['state_slot']}.")

    def tool_rename_starting_point(self, args):
        rom = self.resolve(args["game"])
        point = self._starting_point(rom, args["starting_point"])
        renamed = self.win.starting_point_actions.rename(rom, point, args["name"])
        if renamed is None:
            raise AgentError("A starting point needs a name.")
        return {"starting_point": self._point(renamed)}

    def tool_delete_starting_point(self, args):
        rom = self.resolve(args["game"])
        point = self._starting_point(rom, args["starting_point"])
        if not self.win.starting_point_actions.delete(rom, point):
            raise AgentError("OpenEmux could not delete that starting point.")
        return {"deleted": point.id}

    def tool_list_save_history(self, args):
        rom = self.resolve(args["game"])
        versions = [
            {
                "version": copy.id,
                "saved": copy.created,
                "reason": copy.reason,
                "label": copy.label,
                "session_seconds": copy.session_seconds,
                "size": copy.files_size,
                "shared": save_set.kind == save_history.KIND_SHARED,
            }
            for save_set, copies in self.win.save_history_actions.sets(rom)
            for copy in copies
        ]
        versions.sort(key=lambda version: version["saved"], reverse=True)
        return {"enabled": self.config.get_save_history_enabled(), "versions": versions}

    def tool_restore_save_version(self, args):
        rom = self.resolve(args["game"])
        actions = self.win.save_history_actions
        if not actions.can_restore():
            raise AgentError("A game is running: stop_game first, or the restore would be overwritten.")
        for save_set, copies in actions.sets(rom):
            if any(copy.id == args["version"] for copy in copies):
                outcome = actions.restore(rom, save_set, args["version"])
                if "error" in outcome:
                    raise AgentError(f"OpenEmux could not restore that version: {outcome['error']}")
                backup = outcome["backup"]
                return {"restored": args["version"], "backup": backup.id if backup is not None else None}
        raise AgentError(f"{rom['name']} has no saved version {args['version']}.")

    # ----- view --------------------------------------------------------------------
    def tool_show_scope(self, args):
        scope_id = self.scope_id(args["scope"])
        if not self.win.sidebar.select(scope_id):
            raise AgentError(f"{args['scope']} has nothing to show yet.")
        if "search" in args:
            self.win.search_bar.set_search_mode(bool(args["search"]))
            self.win.search_entry.set_text(args["search"])
        return {"showing": self.scope_word(scope_id)}

    def tool_show_game_details(self, args):
        rom = self.resolve(args["game"])
        if self.win._big_picture:
            raise AgentError("Big Picture is open: close it (set_big_picture) to show the details window.")
        dialog = self.win.open_game_details(rom, tab=args.get("tab", "summary"))
        return {"showing": self.game_id(rom), "tab": dialog.visible_tab()}

    def tool_set_layout(self, args):
        win = self.win
        scope_id = self.scope_id(args["scope"]) if "scope" in args else None
        current = win._current_scope()
        if "sort" in args:
            order = args["sort"]
            if order not in SORT_ORDERS and parse_metadata_sort(order) is None:
                raise AgentError(f"Unknown sort order {order!r}.")
        changes = [key for key in ("view_mode", "sort", "zoom") if key in args]
        if args.get("follow_global"):
            if scope_id is None:
                raise AgentError("follow_global needs a scope.")
            if changes:
                raise AgentError(
                    "follow_global drops the page's own layout; call it without "
                    "view_mode, sort or zoom."
                )
            self.config.clear_scope_override(scope_id)
        elif scope_id is not None and not self.config.has_scope_override(scope_id):
            self.config.enable_scope_override(scope_id)
        if scope_id is None or scope_id == current:
            if "view_mode" in args:
                win._apply_view_mode(args["view_mode"])
            if "sort" in args:
                win._apply_sort_order(args["sort"])
            if "zoom" in args:
                win._apply_zoom(args["zoom"])
            win._refresh_scope_settings()
            win._reload_current_page()
        else:
            for key, value in (("view_mode", args.get("view_mode")), ("sort_order", args.get("sort")), ("zoom", args.get("zoom"))):
                if value is not None:
                    self.config.set_scope_display(scope_id, key, value)
            win.pages.invalidate_contents()
        settings = self.config.get_display_settings(scope_id or current)
        return {
            "scope": self.scope_word(scope_id or current),
            "view_mode": settings["view_mode"],
            "sort": settings["sort_order"],
            "zoom": settings["zoom"],
        }

    def tool_set_table_columns(self, args):
        if "columns" in args:
            self.config.set_table_columns(normalize_table_columns(args["columns"]))
        if "art" in args:
            self.config.set_table_art(args["art"])
        for column, width in args.get("widths", {}).items():
            self.config.set_table_width(column, width)
        self.win.metadata.widths.replace(self.config.get_table_widths())
        self.win._populate_view_mode_menu()
        self.win.pages.invalidate_contents()
        self.win._reload_current_page()
        return {
            "columns": self.config.get_table_columns(),
            "art": self.config.get_table_art(),
            "widths": self.config.get_table_widths(),
        }

    def tool_set_console_order(self, args):
        if not args["consoles"]:
            self.config.clear_console_order()
            return {"order": self.win.reorder_consoles([])}
        return {"order": self.win.reorder_consoles(list(args["consoles"]))}

    def tool_set_big_picture(self, args):
        if bool(self.win.big_picture) != bool(args["open"]):
            self.win.toggle_big_picture()
        return {"big_picture": bool(self.win.big_picture)}

    # ----- appearance --------------------------------------------------------------
    def tool_set_language(self, args):
        locale = args["locale"]
        if locale != self.win.locale:
            self.win._apply_language_change(locale)
        return {"locale": locale}

    @property
    def themes(self):
        return self.config.themes

    def tool_list_themes(self, _args):
        current = self.config.get_ui_settings()["theme"]
        entries = [{"id": theme_id, "kind": "built-in"} for theme_id in THEMES]
        entries += [{"id": theme_id, "kind": "ready-made"} for theme_id in READY_MADE]
        entries += [
            {"id": theme.id, "kind": "custom", "name": theme.name, "base": theme.base}
            for theme in self.themes.list()
        ]
        for entry in entries:
            entry["in_use"] = entry["id"] == current
        return {"themes": entries}

    def _custom_theme(self, theme_id):
        theme = None if theme_id in READY_MADE else self.themes.get(theme_id)
        if theme is None:
            raise AgentError(f"{theme_id!r} is not one of the user's own themes. Use list_themes.")
        return theme

    def tool_get_theme(self, args):
        theme_id = args["theme"]
        if theme_id in READY_MADE:
            theme = self.themes.get(theme_id)
        else:
            theme = self._custom_theme(theme_id)
        return {"id": theme.id, "name": theme.name, "base": theme.base, "values": self._public_values(theme.values)}

    @staticmethod
    def _public_values(values):
        keys = {spec.key for spec in agent_keys()}
        return {key: value for key, value in values.items() if key in keys}

    def _theme_values(self, raw):
        """An agent's theme values, each checked; ``None`` clears one."""
        allowed = {spec.key for spec in agent_keys()}
        values, cleared = {}, []
        for key, value in (raw or {}).items():
            if key not in allowed:
                raise AgentError(f"{key!r} is not a theme setting (see openemux://theme-format).")
            if value is None:
                cleared.append(key)
                continue
            checked = validate_value(KEYS_BY_NAME[key], value)
            if checked is None:
                raise AgentError(f"{key}: {value!r} is not a valid value (see openemux://theme-format).")
            values[key] = checked
        return values, cleared

    def _use_theme(self, theme_id):
        from openemux.ui import theming

        stored = self.config.set_theme(theme_id)
        theming.apply_settings(self.config)
        self.win._sync_theme_button()
        return stored

    def tool_set_theme(self, args):
        theme_id = args["theme"]
        if theme_id not in THEMES and self.themes.get(theme_id) is None:
            raise AgentError(f"No theme {theme_id!r}. Use list_themes.")
        return {"theme": self._use_theme(theme_id)}

    def tool_preview_theme(self, args):
        from openemux.ui import theming

        values, _cleared = self._theme_values(args.get("values"))
        theming.paint(args["base"], values)
        return {"previewing": True}

    def tool_end_theme_preview(self, _args):
        from openemux.ui import theming

        theming.restore()
        return {"theme": self.config.get_ui_settings()["theme"]}

    def tool_create_theme(self, args):
        name = clean_name(args["name"])
        if not name:
            raise AgentError("The theme needs a name.")
        values, _cleared = self._theme_values(args.get("values"))
        try:
            theme = self.themes.create(self.themes.unique_name(name), args["base"], values)
        except (OSError, ValueError) as exc:
            raise AgentError(f"Could not save the theme: {exc}") from exc
        if args.get("use", True):
            self._use_theme(theme.id)
        return {"id": theme.id, "name": theme.name}

    def tool_update_theme(self, args):
        theme = self._custom_theme(args["theme"])
        values, cleared = self._theme_values(args.get("values"))
        merged = {k: v for k, v in theme.values.items() if k not in cleared}
        merged.update(values)
        changes = {"values": merged}
        if "name" in args:
            name = clean_name(args["name"])
            if not name:
                raise AgentError("The theme needs a name.")
            changes["name"] = name
        try:
            self.themes.save(theme.copy(**changes))
        except OSError as exc:
            raise AgentError(f"Could not save the theme: {exc}") from exc
        if self.config.theme_on_screen(theme.id):
            self._use_theme(self.config.get_ui_settings()["theme"])
        return {"id": theme.id}

    def tool_delete_theme(self, args):
        theme = self._custom_theme(args["theme"])
        try:
            repaint = self.config.delete_theme(theme.id)
        except OSError as exc:
            raise AgentError(f"Could not delete the theme: {exc}") from exc
        if repaint:
            self._use_theme(self.config.get_ui_settings()["theme"])
        return {"deleted": theme.id}

    def tool_export_theme(self, args):
        from openemux.core import theme_archive

        theme = self._custom_theme(args["theme"])
        path = Path(args["path"]).expanduser()
        if path.suffix != theme_archive.EXTENSION:
            path = path.with_name(path.name + theme_archive.EXTENSION)
        try:
            theme_archive.export_theme(self.themes, theme.id, path)
        except OSError as exc:
            raise AgentError(f"Could not export it: {exc}") from exc
        return {"path": str(path)}

    def tool_import_theme(self, args):
        from openemux.core import theme_archive

        try:
            theme = theme_archive.import_theme(self.themes, Path(args["path"]).expanduser())
        except (theme_archive.ThemeImportError, OSError) as exc:
            raise AgentError(f"Not a theme OpenEmux can open: {exc}") from exc
        self._use_theme(theme.id)
        return {"id": theme.id, "name": theme.name}

    def tool_set_cartridge_color(self, args):
        color = args["color"]
        if color is not None:
            known = {entry[0] for entry in CARTRIDGE_COLOR_TABLE}
            color = color.strip().lower() if color.strip().lower() in known else parse_hex(color, opacity=True)
            if color is None:
                raise AgentError(
                    f"{args['color']!r} is not a cartridge color (an id from get_game, #rrggbb or #rrggbbaa)."
                )
        roms = self.resolve_many(args["games"])
        for rom in roms:
            self.win.set_rom_cartridge_color(rom, color)
        return {"updated": len(roms), "color": color}

    # ----- per console / per game ------------------------------------------------
    def tool_get_console_settings(self, args):
        console = args["console"]
        cores = self.win.core_catalog.cores_for_console(console)
        core_path = self.win.runtime_manager.retroarch_launcher.resolve_core_path(console)
        core_file = Path(core_path).name if core_path else None
        show_all = bool(self.config.get_shader_settings().get("show_all_shaders", False))
        options = []
        if core_file:
            chosen = self.config.core_options.get_for_console(console, core_file)
            for option in options_for_core(core_file, console):
                options.append({
                    "key": option.key,
                    "values": option.values,
                    "value": chosen.get(option.key, option.default),
                })
        return {
            "console": console,
            "core": self.config.get_console_core_override(console),
            "core_in_use": core_file,
            "cores": [{"id": core.filename, "name": core.display_name} for core in cores],
            "shader": self.config.get_shader_for_console(console),
            "shaders": [
                {"id": shader_id, "name": label}
                for shader_id, label in self.win.shader_catalog.get_options(show_all)
            ],
            "bezel": self.config.get_bezel_for_console(console),
            "core_options": options,
            "runtime_mode": self.config.get_runtime_mode_for_console(console),
            "bios": scan_console_bios_status(self.config, console),
        }

    def _target(self, args):
        if ("console" in args) == ("game" in args):
            raise AgentError("Give either console or game.")
        if "game" in args:
            return None, self.resolve(args["game"])
        return args["console"], None

    def tool_set_core(self, args):
        console, rom = self._target(args)
        core = args["core"]
        if core is not None:
            available = {c.filename for c in self.win.core_catalog.cores_for_console(console or rom["console"])}
            if core not in available:
                raise AgentError(f"{core!r} is not a core for this console. See get_console_settings.")
        if rom is not None:
            self.win.set_rom_core(rom, core)
        else:
            self.win.set_console_core(console, core)
        return {"core": core}

    def tool_set_shader(self, args):
        console, rom = self._target(args)
        shader = args["shader"]
        if shader is not None:
            known = {sid for sid, _label in self.win.shader_catalog.get_options(True)}
            if shader not in known:
                raise AgentError(f"Unknown shader {shader!r}. See get_console_settings.")
        if rom is not None:
            self.win.set_rom_shader(rom, shader)
        else:
            if shader is None:
                raise AgentError("A console always has a shader; pick one from get_console_settings.")
            self.config.set_shader_for_console(console, shader)
        return {"shader": shader}

    def tool_set_bezel(self, args):
        console, mode = args["console"], args["mode"]
        if mode == CUSTOM:
            if "image" not in args:
                raise AgentError("A custom bezel needs image, a PNG file.")
            error = self.config.set_custom_bezel(console, str(Path(args["image"]).expanduser()))
            if error:
                raise AgentError(f"That image cannot be a bezel ({error}).")
        else:
            self.config.set_bezel_for_console(console, mode)
        return {"bezel": self.config.get_bezel_for_console(console)}

    def tool_set_core_option(self, args):
        console = args["console"]
        core_path = self.win.runtime_manager.retroarch_launcher.resolve_core_path(console)
        core_file = Path(core_path).name if core_path else None
        option = next((o for o in options_for_core(core_file or "", console) if o.key == args["key"]), None)
        if option is None:
            raise AgentError(f"{console}'s core has no option {args['key']!r}. See get_console_settings.")
        if not option.is_valid(args["value"]):
            raise AgentError(f"{args['key']} takes one of: {', '.join(option.values)}.")
        self.config.core_options.set_for_console(console, core_file, option.key, args["value"])
        return {"key": option.key, "value": args["value"]}

    def tool_download_cores(self, args):
        if args.get("all"):
            self.config.set_download_all_cores(True)
            self.win._start_deferred_asset_download()
        else:
            self.win._start_core_repair(manual=True)
        return {"started": True}

    # ----- artwork ------------------------------------------------------------------
    def tool_sync_artwork(self, args):
        if self.win._cover_sync_running:
            raise AgentError("A cover sync is already running; get_status shows it.")
        chosen = bool(args.get("games"))
        if chosen:
            roms = self.resolve_many(args["games"])
        else:
            roms = self.scope_games(self.scope_id(args.get("scope")), with_hidden=True)
        library = {}
        for rom in roms:
            library.setdefault(rom["console"], []).append(rom)
        if not library:
            raise AgentError("No games to fetch covers for.")
        if not chosen and "kind" not in args:
            self.win._start_cover_sync(scope="selection", selected_console=None, library=library)
            return {"started": True, "games": len(roms)}
        passes = build_artwork_passes(library, cartridge_render.label_consoles())
        if "kind" in args:
            wanted = PASS_TYPES[args["kind"]]
            passes = [entry for entry in passes if entry[0] == wanted]
        if not passes:
            raise AgentError("None of these games' consoles has cartridge labels.")
        self.win._start_artwork_sync(passes, replace_existing=chosen)
        return {"started": True, "games": len(roms)}

    def tool_set_artwork_from_file(self, args):
        from openemux.core import artwork_sources
        from openemux.core.scraper import save_local_art

        rom = self.resolve(args["game"])
        source = Path(args["path"]).expanduser()
        if not source.is_file():
            raise AgentError(f"Not a file: {source}")
        if source.suffix.lower().lstrip(".") not in SUPPORTED_COVER_EXTS:
            raise AgentError("Use a PNG, JPEG or WebP image.")
        kind = _kind(args.get("kind", "cover"))
        roms_dir = Path(self.win.roms_path)
        saved = save_local_art(roms_dir, rom["console"], rom["name"], str(source), kind)
        artwork_sources.record(
            roms_dir, rom["console"], kind, rom["name"], saved,
            artwork_sources.SOURCE_MANUAL, origin="agent",
        )
        self.win.refresh_rom_artwork(rom)
        return {"saved": True}

    def tool_remove_artwork(self, args):
        roms = self.resolve_many(args["games"])
        kind = _kind(args.get("kind", "cover"))
        removed = 0
        for rom in roms:
            if not self.win._has_local_cover(rom, kind):
                continue
            removed += 1
            self.win._remove_cover_for_rom(rom, on_done=lambda rom=rom: self.win.refresh_rom_artwork(rom), kind=kind)
        if not removed:
            raise AgentError("None of these games has that artwork.")
        return {"removed": removed}

    def tool_set_artwork_providers(self, args):
        wanted = list(dict.fromkeys(args["providers"]))
        current = {entry["id"]: entry for entry in self.config.get_artwork_providers()}
        order = wanted + [pid for pid in ARTWORK_PROVIDER_IDS if pid not in wanted]
        providers = []
        for pid in order:
            entry = dict(current.get(pid, {"id": pid}))
            entry["enabled"] = pid in wanted
            providers.append(entry)
        self.config.set_artwork_providers(providers)
        return {"providers": [{"id": e["id"], "enabled": e["enabled"]} for e in self.config.get_artwork_providers()]}

    # ----- BIOS and input --------------------------------------------------------------
    def tool_get_bios_status(self, args):
        if "console" in args:
            return {args["console"]: scan_console_bios_status(self.config, args["console"])}
        return scan_all_bios_status(self.config)

    def tool_get_input_profile(self, args):
        console = args["console"]
        profile = self.config.get_input_profile(console)
        devices = {
            device_id: {"enabled": device.get("enabled", True), "bindings": device.get("bindings", {})}
            for device_id, device in profile.get("devices", {}).items()
        }
        return {
            "console": console,
            "actions": list(get_actions_for_console(console)),
            "active_device": profile.get("active_device"),
            "devices": devices,
        }

    def tool_set_keyboard_bindings(self, args):
        console = args["console"]
        actions = set(get_actions_for_console(console))
        unknown = sorted(set(args["bindings"]) - actions)
        if unknown:
            raise AgentError(f"{console} has no action {', '.join(unknown)}. See get_input_profile.")
        profile = self.config.get_input_profile(console)
        keyboard = profile.setdefault("devices", {}).setdefault("keyboard", {"type": "keyboard", "enabled": True})
        bindings = keyboard.setdefault("bindings", {})
        tokens = {}
        for action, key in args["bindings"].items():
            token = retroarch_key_token(key.strip().lower())
            if not KEY_TOKEN.fullmatch(token):
                raise AgentError(f"{key!r} is not a key name (letters, digits and underscores, as in f1 or kp_plus).")
            tokens[action] = token
        bindings.update(tokens)
        profile["active_device"] = "keyboard"
        self.config.save_input_profile(console, profile)
        self._relaunch_if_playing(console)
        return {"bindings": {a: bindings[a] for a in args["bindings"]}}

    def tool_reset_input_profile(self, args):
        self.config.reset_input_profile(args["console"])
        self._relaunch_if_playing(args["console"])
        return {"reset": args["console"]}

    def _relaunch_if_playing(self, console):
        active = self.win.runtime_manager.active_rom
        if self.win.runtime_manager.is_running() and active and active["console"] == console:
            self.win.apply_input_changes_to_running_game()

    # ----- system settings ----------------------------------------------------------
    def tool_get_settings(self, _args):
        cfg = self.config
        ui = cfg.get_ui_settings()
        big_picture = cfg.get_big_picture_settings()
        return {
            "start_games_fullscreen": ui["start_games_fullscreen"],
            "click_opens_details": ui["click_opens_details"],
            "translucent_game_bar": ui["translucent_game_bar"],
            "auto_resume": cfg.get_auto_resume(),
            "show_tips": ui["show_tips"],
            "show_welcome_on_startup": cfg.get_show_welcome_on_startup(),
            "check_updates_on_startup": cfg.get_update_settings()["check_on_startup"],
            "download_all_cores": cfg.get_retroarch_updater_settings()["download_all_cores"],
            "show_all_shaders": bool(cfg.get_shader_settings().get("show_all_shaders", False)),
            "gamepad_navigation": ui["gamepad_navigation"],
            "controller_glyphs": cfg.get_controller_glyph_family(),
            "swap_confirm_cancel": cfg.get_swap_confirm_cancel(),
            "big_picture_start": big_picture["start"],
            "big_picture_text_size": big_picture["text_size"],
            "import_mode": cfg.get_import_mode(),
            "video_driver": cfg.get_retroarch_video_driver(),
            "audio_driver": cfg.get_retroarch_audio_driver(),
            "language": cfg.get_locale(),
            "theme": ui["theme"],
            "view_mode": ui["view_mode"],
            "sort": ui["sort_order"],
            "zoom": ui["zoom"],
            "table_columns": cfg.get_table_columns(),
            "table_art": cfg.get_table_art(),
            "table_column_widths": cfg.get_table_widths(),
            "console_order": cfg.get_console_order(),
            "artwork_providers": [
                {"id": e["id"], "enabled": e.get("enabled", True)} for e in cfg.get_artwork_providers()
            ],
            "read_only": {
                "roms_folder": str(cfg.get_roms_path()),
                "runtime_mode": cfg.get_runtime_mode(),
            },
        }

    def tool_set_settings(self, args):
        win, cfg = self.win, self.config
        setters = {
            "start_games_fullscreen": cfg.set_start_games_fullscreen,
            "click_opens_details": cfg.set_click_opens_details,
            "translucent_game_bar": cfg.set_translucent_game_bar,
            "show_welcome_on_startup": cfg.set_show_welcome_on_startup,
            "check_updates_on_startup": cfg.set_update_check_on_startup,
            "show_all_shaders": cfg.set_show_all_shaders,
            "big_picture_start": cfg.set_big_picture_start,
            "import_mode": cfg.set_import_mode,
        }
        for key, value in args.items():
            if key in setters:
                setters[key](value)
            elif key == "auto_resume":
                cfg.set_auto_resume(value)
                win._reload_current_page()
            elif key == "show_tips":
                cfg.set_show_tips(value)
                win._apply_tips_visibility(value)
            elif key == "download_all_cores":
                cfg.set_download_all_cores(value)
                if value:
                    win._start_deferred_asset_download()
            elif key == "gamepad_navigation":
                cfg.set_gamepad_navigation(value)
                win._apply_gamepad_navigation(value)
            elif key == "controller_glyphs":
                cfg.set_controller_glyph_family(value)
                win.apply_controller_preferences()
            elif key == "swap_confirm_cancel":
                cfg.set_swap_confirm_cancel(value)
                win.apply_controller_preferences()
            elif key == "big_picture_text_size":
                cfg.set_big_picture_text_size(value)
                if win.big_picture_shell is not None:
                    win.big_picture_shell.apply_scale()
            elif key == "video_driver":
                self._driver(cfg.set_retroarch_video_driver, value)
            elif key == "audio_driver":
                self._driver(cfg.set_retroarch_audio_driver, value)
        return self.tool_get_settings({})

    @staticmethod
    def _driver(setter, value):
        try:
            setter(value)
        except ValueError as exc:
            raise AgentError(str(exc)) from exc

    # ----- resources -------------------------------------------------------------------
    def resource_library(self):
        consoles = {}
        for rom in self.scope_games(ALL_CONSOLES_ID):
            consoles.setdefault(rom["console"], []).append(self.summary(rom))
        return {"consoles": consoles}

    def resource_settings(self):
        return self.tool_get_settings({})

    def resource_themes(self):
        themes = self.tool_list_themes({})["themes"]
        values = {theme.id: self._public_values(theme.values) for theme in self.themes.list()}
        for entry in themes:
            if entry["id"] in values:
                entry["values"] = values[entry["id"]]
        return {"themes": themes}

    RESOURCES = {
        "openemux://library": "resource_library",
        "openemux://settings": "resource_settings",
        "openemux://themes": "resource_themes",
    }

