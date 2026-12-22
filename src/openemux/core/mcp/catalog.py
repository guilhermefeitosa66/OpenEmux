"""Every tool, resource and prompt an AI agent is offered (issue 1031).

The single list both processes read: ``openemux-mcp`` answers ``tools/list``
from it without asking the app (an agent sees what OpenEmux can do even
before the switch is on), and the app validates every call against the same
schema before acting on it.

A tool here is a user action, worded the way the user would say it. Which
actions are left out, and why, is ``docs/MCP.md``'s "Not offered" list; the
test ``test_mcp_catalog`` keeps the two from drifting apart.
"""

from dataclasses import dataclass, field

from openemux.core.bezels import BEZEL_MODES
from openemux.core.config import ARTWORK_PROVIDER_IDS
from openemux.core.game_metadata import FIELDS, TABLE_FIELDS
from openemux.core.library_view import (
    SORT_ORDERS,
    TABLE_ART_MODES,
    TABLE_COLUMN_MAX_WIDTH,
    TABLE_COLUMN_MIN_WIDTH,
    TABLE_RESIZABLE_COLUMNS,
    VIEW_MODES,
    ZOOM_LEVELS,
)
from openemux.core.play_status import STATUSES
from openemux.core.rom_importer import IMPORT_COPY, IMPORT_LINK
from openemux.core.smart_collections import FIELDS as SMART_FIELDS
from openemux.core.smart_collections import KIND_OPS, LIMIT_ORDERS, MATCHES, MAX_LIMIT, UNITS
from openemux.core.systems import SYSTEM_IDS
from openemux.core.theme import THEME_DARK, THEME_LIGHT
from openemux.i18n import SUPPORTED_LOCALES

#: What Settings > System offers for the hint bar's button letters.
CONTROLLER_GLYPH_FAMILIES = ("auto", "xbox", "playstation", "nintendo", "generic")
#: The two import modes Settings > Library offers (moving is internal).
IMPORT_MODES = (IMPORT_COPY, IMPORT_LINK)

#: The toast each area shows when an agent changes something in it; the
#: string ids are ``agents.toast.<area>`` in every locale.
AREAS = (
    "library",
    "collections",
    "metadata",
    "play",
    "view",
    "language",
    "theme",
    "cartridge",
    "console",
    "artwork",
    "input",
    "settings",
)


@dataclass(frozen=True)
class Tool:
    name: str
    title: str
    description: str
    properties: dict = field(default_factory=dict)
    required: tuple = ()
    #: None for a read-only tool, else the area whose toast it raises.
    area: str = None
    destructive: bool = False
    idempotent: bool = False
    #: Reaches a service on the internet (lookups, cover sync).
    open_world: bool = False

    @property
    def read_only(self):
        return self.area is None

    def input_schema(self):
        properties = dict(self.properties)
        required = list(self.required)
        if self.destructive:
            properties["confirm"] = {
                "type": "boolean",
                "description": (
                    "Must be true. Ask the user before setting it: this cannot be "
                    "undone from OpenEmux."
                ),
            }
            required.append("confirm")
        schema = {"type": "object", "properties": properties, "additionalProperties": False}
        if required:
            schema["required"] = required
        return schema

    def describe(self):
        """The ``tools/list`` entry."""
        annotations = {
            "title": self.title,
            "readOnlyHint": self.read_only,
            "openWorldHint": self.open_world,
        }
        if not self.read_only:
            annotations["destructiveHint"] = self.destructive
            annotations["idempotentHint"] = self.idempotent
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "inputSchema": self.input_schema(),
            "annotations": annotations,
        }


# ----- shared argument shapes -----------------------------------------------

GAME = {
    "type": "string",
    "minLength": 1,
    "maxLength": 4096,
    "description": (
        "A game as list_games names it: its path inside the ROMs folder, "
        "e.g. \"GBA/Advance Wars.gba\"."
    ),
}
GAMES = {"type": "array", "items": GAME, "minItems": 1, "maxItems": 5000}
CONSOLE = {
    "type": "string",
    "enum": list(SYSTEM_IDS),
    "description": "A console id, as list_consoles gives it (e.g. \"GBA\", \"SFC\").",
}
SCOPE = {
    "type": "string",
    "minLength": 1,
    "maxLength": 200,
    "description": (
        "Which part of the library: \"all\", \"favorites\", \"recent\", \"hidden\" "
        "(the games the user hid, listed in no other scope), a console id, or \"collection:<id>\" with an id from list_collections."
    ),
}
COLLECTION = {
    "type": "string",
    "minLength": 1,
    "maxLength": 200,
    "description": "A collection id from list_collections.",
}
NAME = {"type": "string", "minLength": 1, "maxLength": 200}
#: A smart collection's rules (issue 1170): the same definition its rules file holds.
SMART_MATCH = {
    "type": "string",
    "enum": list(MATCHES),
    "description": "\"all\": a game must meet every rule (the default); \"any\": one is enough.",
}
SMART_RULES = {
    "type": "array",
    "minItems": 1,
    "maxItems": 50,
    "items": {
        "type": "object",
        "properties": {
            "field": {"type": "string", "enum": [field.id for field in SMART_FIELDS]},
            "op": {
                "type": "string",
                "enum": sorted({op for ops in KIND_OPS.values() for op in ops}),
            },
            "value": {
                "type": ["string", "number", "array"],
                "description": (
                    "Text for text fields; a number for numbers (play_time in minutes, "
                    "achievement_progress in percent); [low, high] for between; a "
                    "count for in_last/not_in_last (with unit); YYYY-MM-DD for "
                    "before/after; a list of console ids, collection ids, core "
                    "file names or dump answers (verified, unknown, not_checked) "
                    "for any_of/none_of. Left out for empty, not_empty, never, "
                    "yes and no."
                ),
            },
            "unit": {"type": "string", "enum": list(UNITS)},
        },
        "required": ["field", "op"],
        "additionalProperties": False,
    },
    "description": (
        "Rules on what OpenEmux knows of each game. Fields: "
        + ", ".join(f"{field.id} ({field.kind})" for field in SMART_FIELDS)
        + ". Operators by kind: "
        + "; ".join(f"{kind}: {', '.join(ops)}" for kind, ops in KIND_OPS.items())
        + "."
    ),
}
SMART_LIMIT = {
    "type": "object",
    "properties": {
        "count": {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT},
        "by": {"type": "string", "enum": list(LIMIT_ORDERS)},
    },
    "required": ["count", "by"],
    "additionalProperties": False,
    "description": "Keep only the first count games that match, chosen by this order.",
}
FILE_PATH = {
    "type": "string",
    "minLength": 1,
    "maxLength": 4096,
    "description": "An absolute path on this computer.",
}
THEME_ID = {
    "type": "string",
    "minLength": 1,
    "maxLength": 64,
    "description": "A theme id from list_themes.",
}
THEME_VALUES = {
    "type": "object",
    "description": (
        "Theme settings by key, as in the openemux://theme-format resource "
        "(colors as \"#rrggbb\"). Keys left out keep the base look; a null "
        "value clears a setting back to the base."
    ),
    "additionalProperties": {"type": ["string", "number", "null"]},
}
KEEP_OR_SET = (
    "A value, or null to go back to Automatic (the console's or the global choice)."
)
ARTWORK_KIND = {
    "type": "string",
    "enum": ["cover", "label"],
    "description": "The box cover, or the cartridge label the Cartridge view draws.",
}
METADATA_VALUES = {
    "type": "object",
    "description": (
        "Fields to set; an empty string clears one. Fields: " + ", ".join(FIELDS) + "."
    ),
    "properties": {
        **{name: {"type": "string", "maxLength": 4000} for name in FIELDS},
        # The play status (issue 1171): one of its ids, or "" to clear it.
        "status": {
            "type": "string",
            "enum": ["", *STATUSES],
            "description": "Play status: " + ", ".join(STATUSES) + "; empty clears it.",
        },
    },
    "additionalProperties": False,
}


TOOLS = (
    # ----- status -----------------------------------------------------------
    Tool(
        "get_status",
        "OpenEmux status",
        "What OpenEmux is doing now: its version, the game being played, the "
        "library page on screen, whether Big Picture is open and the background "
        "tasks running (scans, cover sync, metadata lookups, core downloads).",
    ),
    # ----- library ----------------------------------------------------------
    Tool(
        "list_consoles",
        "List consoles",
        "The consoles the library has games for, in the sidebar's order, with the "
        "number of games, the core in use and whether BIOS files are missing.",
        {"include_empty": {"type": "boolean", "description": "Also list consoles with no games."}},
    ),
    Tool(
        "list_games",
        "List or search games",
        "Games in a part of the library, optionally filtered with the library's "
        "search (words match the name and the game details) and sorted. Returns "
        "each game's id (its path in the ROMs folder), name, console and whether "
        "it is a favorite. Games the user hid are only in the \"hidden\" scope. Use get_game for everything about one game.",
        {
            "scope": SCOPE,
            "query": {"type": "string", "maxLength": 200},
            "sort": {"type": "string", "enum": list(SORT_ORDERS)},
            "missing_artwork": {
                "type": "boolean",
                "description": "Only games without a cover.",
            },
            "limit": {"type": "integer", "minimum": 1, "maximum": 1000},
            "offset": {"type": "integer", "minimum": 0},
        },
    ),
    Tool(
        "get_game",
        "Game details",
        "Everything about one game: its details (metadata), favorite and "
        "collections, whether it is hidden, play history, save states, and its core, shader and "
        "cartridge color choices.",
        {"game": GAME},
        ("game",),
    ),
    Tool(
        "rescan_library",
        "Rescan the library",
        "Look for games added to or removed from the ROMs folder, for one console "
        "or all of them. Runs in the background; get_status shows it.",
        {"console": CONSOLE},
        area="library",
        idempotent=True,
    ),
    Tool(
        "import_roms",
        "Import ROMs",
        "Copy (or link, as Settings > Library says) game files or folders into the "
        "library, the way dropping them on the window does. Each file goes to the "
        "console its extension names; give console when they are all for one.",
        {
            "paths": {"type": "array", "items": FILE_PATH, "minItems": 1, "maxItems": 500},
            "console": CONSOLE,
        },
        ("paths",),
        area="library",
    ),
    Tool(
        "rename_game",
        "Rename a game",
        "Rename a game's file (its save states, artwork and settings follow it).",
        {"game": GAME, "name": NAME},
        ("game", "name"),
        area="library",
    ),
    Tool(
        "delete_game",
        "Delete games",
        "Move games' files to the trash and take them out of the library.",
        {"games": GAMES},
        ("games",),
        area="library",
        destructive=True,
    ),
    # ----- favorites and collections ---------------------------------------
    Tool(
        "set_favorite",
        "Favorite or unfavorite",
        "Add games to Favorites or take them out.",
        {"games": GAMES, "favorite": {"type": "boolean"}},
        ("games", "favorite"),
        area="collections",
        idempotent=True,
    ),
    Tool(
        "set_hidden",
        "Hide or unhide",
        "Hide games from the library, or show them again. A hidden game is listed only "
        "on the Hidden page; its file, favorite, collections, play time and saves stay.",
        {"games": GAMES, "hidden": {"type": "boolean"}},
        ("games", "hidden"),
        area="collections",
        idempotent=True,
    ),
    Tool(
        "list_collections",
        "List collections",
        "The user's collections: id, name, number of games and kind (\"list\", "
        "games added by hand, or \"smart\", games that match rules, with the rules).",
    ),
    Tool(
        "create_collection",
        "Create a collection",
        "Create a collection, optionally with games in it. Returns its id.",
        {"name": NAME, "games": GAMES},
        ("name",),
        area="collections",
    ),
    Tool(
        "create_smart_collection",
        "Create a smart collection",
        "Create a smart collection: one that holds every game matching its rules "
        "and keeps itself up to date. Returns its id.",
        {"name": NAME, "rules": SMART_RULES, "match": SMART_MATCH, "limit": SMART_LIMIT},
        ("name", "rules"),
        area="collections",
    ),
    Tool(
        "set_smart_collection_rules",
        "Change a smart collection's rules",
        "Replace a smart collection's rules, match and limit.",
        {"collection": COLLECTION, "rules": SMART_RULES, "match": SMART_MATCH, "limit": SMART_LIMIT},
        ("collection", "rules"),
        area="collections",
        idempotent=True,
    ),
    Tool(
        "rename_collection",
        "Rename a collection",
        "Give a collection a new name.",
        {"collection": COLLECTION, "name": NAME},
        ("collection", "name"),
        area="collections",
        idempotent=True,
    ),
    Tool(
        "delete_collection",
        "Delete a collection",
        "Delete a collection. Its games stay in the library.",
        {"collection": COLLECTION},
        ("collection",),
        area="collections",
        destructive=True,
    ),
    Tool(
        "add_to_collection",
        "Add games to a collection",
        "Add games to a collection (not a smart one: change its rules instead).",
        {"collection": COLLECTION, "games": GAMES},
        ("collection", "games"),
        area="collections",
        idempotent=True,
    ),
    Tool(
        "remove_from_collection",
        "Remove games from a collection",
        "Take games out of a collection (they stay in the library; not a smart one).",
        {"collection": COLLECTION, "games": GAMES},
        ("collection", "games"),
        area="collections",
        idempotent=True,
    ),
    # ----- metadata ---------------------------------------------------------
    Tool(
        "set_metadata",
        "Set game details",
        "Set details (genre, developer, release date, hack author, play "
        "status...) on one or more games: the same fields for every game given.",
        {"games": GAMES, "fields": METADATA_VALUES},
        ("games", "fields"),
        area="metadata",
        idempotent=True,
    ),
    Tool(
        "lookup_metadata",
        "Look up game details",
        "Fill in empty game details for the games given, or for a part of the "
        "library, as the Look Up Game Info menu does: from the sources on in "
        "Settings > Library > Game info, ScreenScraper (online) and the offline "
        "database. Runs in the background.",
        {"games": GAMES, "scope": SCOPE},
        area="metadata",
        open_world=True,
    ),
    # ----- play -------------------------------------------------------------
    Tool(
        "launch_game",
        "Play a game",
        "Start a game. By default it resumes where it was left when Settings "
        "says so; fresh starts from the beginning; state_slot loads that save "
        "state (see list_save_states); starting_point plays one of the game's "
        "starting points (see list_starting_points) without touching its saves. "
        "Save states need hardcore achievements off: with hardcore on, pass "
        "without_hardcore to play this once in softcore. Downloads a missing core first.",
        {
            "game": GAME,
            "fresh": {"type": "boolean"},
            "state_slot": {"type": "integer", "minimum": -1, "maximum": 999},
            "starting_point": {"type": "string"},
            "without_hardcore": {"type": "boolean"},
        },
        ("game",),
        area="play",
    ),
    Tool(
        "stop_game",
        "Stop the game",
        "Close the game being played, as the Stop button does.",
        area="play",
        idempotent=True,
    ),
    Tool(
        "list_save_states",
        "List save states",
        "A game's save states: slot and when each was saved (-1 is the automatic "
        "one OpenEmux resumes from).",
        {"game": GAME},
        ("game",),
    ),
    Tool(
        "delete_save_state",
        "Delete a save state",
        "Delete one save state of a game.",
        {"game": GAME, "state_slot": {"type": "integer", "minimum": -1, "maximum": 999}},
        ("game", "state_slot"),
        area="play",
        destructive=True,
    ),
    Tool(
        "list_starting_points",
        "List starting points",
        "A game's starting points (issue 1215): save states pinned under the game "
        "with a name. Each has an id, a name, when it was made and the core that "
        "made it. Play one with launch_game's starting_point.",
        {"game": GAME},
        ("game",),
    ),
    Tool(
        "create_starting_point",
        "Make a starting point",
        "Pin one of the game's save states (see list_save_states) as a starting "
        "point with a name. The state is copied: saving over the slot later "
        "doesn't change it.",
        {
            "game": GAME,
            "state_slot": {"type": "integer", "minimum": -1, "maximum": 999},
            "name": {"type": "string", "minLength": 1, "maxLength": 80},
        },
        ("game", "state_slot", "name"),
        area="play",
    ),
    Tool(
        "rename_starting_point",
        "Rename a starting point",
        "Give one of the game's starting points a new name.",
        {
            "game": GAME,
            "starting_point": {"type": "string"},
            "name": {"type": "string", "minLength": 1, "maxLength": 80},
        },
        ("game", "starting_point", "name"),
        area="play",
        idempotent=True,
    ),
    Tool(
        "delete_starting_point",
        "Delete a starting point",
        "Delete one of the game's starting points (to the trash). The save state "
        "it was made from, if still there, is not touched.",
        {"game": GAME, "starting_point": {"type": "string"}},
        ("game", "starting_point"),
        area="play",
        destructive=True,
    ),
    Tool(
        "list_save_history",
        "List save history",
        "A game's in-game save versions, newest first (issue 1168): version id, when, "
        "why it was kept, the session's length, size, and whether it is a memory card "
        "every game of the console shares. Restore one with restore_save_version.",
        {"game": GAME},
        ("game",),
    ),
    Tool(
        "restore_save_version",
        "Restore a save version",
        "Put a version from the game's save history back. The current save is kept "
        "in the history first, so the restore can be undone the same way. Refused "
        "while a game is running.",
        {"game": GAME, "version": {"type": "string", "description": "From list_save_history."}},
        ("game", "version"),
        area="play",
        destructive=True,
    ),
    # ----- view -------------------------------------------------------------
    Tool(
        "show_scope",
        "Show a part of the library",
        "Show a console, a collection, Favorites, Recently Played or All in the "
        "window, optionally with a search typed in.",
        {"scope": SCOPE, "search": {"type": "string", "maxLength": 200}},
        ("scope",),
        area="view",
        idempotent=True,
    ),
    Tool(
        "show_game_details",
        "Show a game's details",
        "Open a game's details window on one of its tabs: summary, info (title, "
        "the game, its release and the ROM hack it is), artwork (cover, label "
        "and cartridge color), file, or personal (rating and notes).",
        {
            "game": GAME,
            "tab": {
                "type": "string",
                "enum": ["summary", "info", "artwork", "file", "personal"],
                "description": "The tab to open on; summary when left out.",
            },
        },
        ("game",),
        area="view",
        idempotent=True,
    ),
    Tool(
        "set_layout",
        "Change the layout",
        "View mode (Cover, Cartridge, or the Table, \"list\"), sort order and "
        "zoom. With scope, only that page changes (it stops following the "
        "global layout); follow_global: true (with scope, alone) makes it follow again.",
        {
            "scope": SCOPE,
            "view_mode": {"type": "string", "enum": list(VIEW_MODES)},
            "sort": {
                "type": "string",
                "description": (
                    "One of " + ", ".join(SORT_ORDERS) + ", or a details column "
                    "as meta_<field>_asc / meta_<field>_desc (e.g. meta_release_date_asc)."
                ),
                "maxLength": 64,
            },
            "zoom": {"type": "number", "enum": list(ZOOM_LEVELS)},
            "follow_global": {"type": "boolean"},
        },
        area="view",
        idempotent=True,
    ),
    Tool(
        "set_table_columns",
        "Choose the Table columns, art and widths",
        "Which details columns the Table view shows after the title (always "
        "shown), what its art column shows before it (the cover, the "
        "cartridge or nothing), and how wide columns are drawn, in pixels "
        "(null puts a column back to its default width). Anything left out "
        "stays as it is.",
        {
            "columns": {"type": "array", "items": {"type": "string", "enum": list(TABLE_FIELDS)}, "maxItems": len(TABLE_FIELDS)},
            "art": {"type": "string", "enum": list(TABLE_ART_MODES)},
            "widths": {
                "type": "object",
                "properties": {
                    column: {
                        "type": ["integer", "null"],
                        "minimum": TABLE_COLUMN_MIN_WIDTH,
                        "maximum": TABLE_COLUMN_MAX_WIDTH,
                    }
                    for column in TABLE_RESIZABLE_COLUMNS
                },
                "additionalProperties": False,
            },
        },
        (),
        area="view",
        idempotent=True,
    ),
    Tool(
        "set_console_order",
        "Order the consoles",
        "The order of the consoles in the sidebar; consoles left out follow in "
        "the default order. An empty list restores the default order.",
        {"consoles": {"type": "array", "items": CONSOLE, "maxItems": len(SYSTEM_IDS)}},
        ("consoles",),
        area="view",
        idempotent=True,
    ),
    Tool(
        "set_big_picture",
        "Open or close Big Picture",
        "Switch the window into Big Picture, the couch layout for a TV and a "
        "controller, or back.",
        {"open": {"type": "boolean"}},
        ("open",),
        area="view",
        idempotent=True,
    ),
    # ----- appearance -------------------------------------------------------
    Tool(
        "set_language",
        "Change the language",
        "The language OpenEmux is shown in.",
        {"locale": {"type": "string", "enum": list(SUPPORTED_LOCALES)}},
        ("locale",),
        area="language",
        idempotent=True,
    ),
    Tool(
        "list_themes",
        "List themes",
        "The themes: system, light and dark, the ready-made ones and the user's "
        "own, with the one in use marked.",
    ),
    Tool(
        "get_theme",
        "Theme settings",
        "A custom theme's name, base and settings (see the openemux://theme-format "
        "resource for every key).",
        {"theme": THEME_ID},
        ("theme",),
    ),
    Tool(
        "set_theme",
        "Use a theme",
        "Switch OpenEmux to a theme from list_themes (system, light, dark, a "
        "ready-made or a custom one). Ends a preview.",
        {"theme": THEME_ID},
        ("theme",),
        area="theme",
        idempotent=True,
    ),
    Tool(
        "preview_theme",
        "Preview a theme",
        "Paint the window with theme settings without saving anything, to show "
        "the user before creating it. set_theme, create_theme or "
        "end_theme_preview ends it.",
        {"base": {"type": "string", "enum": [THEME_LIGHT, THEME_DARK]}, "values": THEME_VALUES},
        ("base",),
        area="theme",
        idempotent=True,
    ),
    Tool(
        "end_theme_preview",
        "End the theme preview",
        "Go back to the theme in use, dropping the preview.",
        area="theme",
        idempotent=True,
    ),
    Tool(
        "create_theme",
        "Create a theme",
        "Save a new custom theme and switch to it. Returns its id.",
        {
            "name": {"type": "string", "minLength": 1, "maxLength": 64},
            "base": {"type": "string", "enum": [THEME_LIGHT, THEME_DARK]},
            "values": THEME_VALUES,
            "use": {"type": "boolean", "description": "Switch to it (default true)."},
        },
        ("name", "base"),
        area="theme",
    ),
    Tool(
        "update_theme",
        "Edit a theme",
        "Change a custom theme's name or settings. A theme on screen (in use, or in the System look's light or dark slot) repaints at once.",
        {
            "theme": THEME_ID,
            "name": {"type": "string", "minLength": 1, "maxLength": 64},
            "values": THEME_VALUES,
        },
        ("theme",),
        area="theme",
        idempotent=True,
    ),
    Tool(
        "delete_theme",
        "Delete a theme",
        "Delete a custom theme. When in use, OpenEmux goes back to the system look; a light or dark slot that held it goes back to its default.",
        {"theme": THEME_ID},
        ("theme",),
        area="theme",
        destructive=True,
    ),
    Tool(
        "export_theme",
        "Export a theme",
        "Write a custom theme to a .openemux-theme file to share it.",
        {"theme": THEME_ID, "path": FILE_PATH},
        ("theme", "path"),
        area="theme",
    ),
    Tool(
        "import_theme",
        "Import a theme",
        "Add a theme from a .openemux-theme file and switch to it.",
        {"path": FILE_PATH},
        ("path",),
        area="theme",
    ),
    Tool(
        "set_cartridge_color",
        "Color a cartridge",
        "The cartridge color the Cartridge view draws for games: a color id from "
        "get_game's cartridge_colors, \"#rrggbb\", or \"#rrggbbaa\" for a see-through "
        "shell (aa, below ff, is its opacity). null goes back to the console's color.",
        {"games": GAMES, "color": {"type": ["string", "null"], "maxLength": 32}},
        ("games", "color"),
        area="cartridge",
        idempotent=True,
    ),
    # ----- per console / per game --------------------------------------------
    Tool(
        "get_console_settings",
        "Console settings",
        "A console's choices and what is available for each: cores, shaders, "
        "bezel, core options, runtime mode and its BIOS status.",
        {"console": CONSOLE},
        ("console",),
    ),
    Tool(
        "set_core",
        "Choose a core",
        "The emulator core for a console, or for one game. " + KEEP_OR_SET,
        {"console": CONSOLE, "game": GAME, "core": {"type": ["string", "null"], "maxLength": 200}},
        ("core",),
        area="console",
        idempotent=True,
    ),
    Tool(
        "set_shader",
        "Choose a shader",
        "The shader for a console, or for one game. " + KEEP_OR_SET,
        {"console": CONSOLE, "game": GAME, "shader": {"type": ["string", "null"], "maxLength": 200}},
        ("shader",),
        area="console",
        idempotent=True,
    ),
    Tool(
        "set_bezel",
        "Choose a bezel",
        "The picture beside 4:3 games on a wide screen, per console: none, the "
        "simple one, or custom with image (a PNG file).",
        {"console": CONSOLE, "mode": {"type": "string", "enum": list(BEZEL_MODES)}, "image": FILE_PATH},
        ("console", "mode"),
        area="console",
        idempotent=True,
    ),
    Tool(
        "set_core_option",
        "Set a core option",
        "One of the core options Settings > Cores offers for a console's core "
        "(see get_console_settings).",
        {"console": CONSOLE, "key": {"type": "string", "minLength": 1, "maxLength": 200}, "value": {"type": "string", "maxLength": 200}},
        ("console", "key", "value"),
        area="console",
        idempotent=True,
    ),
    Tool(
        "download_cores",
        "Download cores",
        "Check the cores and download the missing ones (all of them with "
        "all: true, as the Download All Cores setting does).",
        {"all": {"type": "boolean"}},
        area="console",
        open_world=True,
    ),
    # ----- artwork ------------------------------------------------------------
    Tool(
        "sync_artwork",
        "Download covers",
        "Download missing covers and labels for a part of the library, or "
        "replace them for the games given. Runs in the background.",
        {"scope": SCOPE, "games": GAMES, "kind": ARTWORK_KIND},
        area="artwork",
        open_world=True,
    ),
    Tool(
        "set_artwork_from_file",
        "Set a cover from a file",
        "Use an image file as a game's cover or label.",
        {"game": GAME, "path": FILE_PATH, "kind": ARTWORK_KIND},
        ("game", "path"),
        area="artwork",
        idempotent=True,
    ),
    Tool(
        "remove_artwork",
        "Remove a cover",
        "Remove a game's cover or label.",
        {"games": GAMES, "kind": ARTWORK_KIND},
        ("games",),
        area="artwork",
        destructive=True,
    ),
    Tool(
        "set_artwork_providers",
        "Order the artwork sources",
        "Which artwork sources cover sync tries, in order: "
        + ", ".join(ARTWORK_PROVIDER_IDS) + ". Sources left out are turned off.",
        {"providers": {"type": "array", "items": {"type": "string", "enum": list(ARTWORK_PROVIDER_IDS)}, "maxItems": len(ARTWORK_PROVIDER_IDS)}},
        ("providers",),
        area="artwork",
        idempotent=True,
    ),
    # ----- BIOS and input -----------------------------------------------------
    Tool(
        "get_bios_status",
        "BIOS status",
        "Which BIOS files each console needs, and which are there. OpenEmux "
        "never downloads BIOS files: the user adds their own.",
        {"console": CONSOLE},
    ),
    Tool(
        "get_input_profile",
        "Controls",
        "A console's controls: the keyboard keys and controller buttons for each "
        "action, and the actions it has.",
        {"console": CONSOLE},
        ("console",),
    ),
    Tool(
        "set_keyboard_bindings",
        "Set keyboard keys",
        "Bind actions to keyboard keys for a console, by key name (\"z\", "
        "\"Return\", \"Up\", \"F1\"...). Controller buttons are set by pressing "
        "them in Settings > Input.",
        {
            "console": CONSOLE,
            "bindings": {
                "type": "object",
                "additionalProperties": {"type": "string", "minLength": 1, "maxLength": 40},
                "description": "Action id (from get_input_profile) to key name.",
            },
        },
        ("console", "bindings"),
        area="input",
        idempotent=True,
    ),
    Tool(
        "reset_input_profile",
        "Reset controls",
        "Put a console's controls back to the defaults.",
        {"console": CONSOLE},
        ("console",),
        area="input",
        idempotent=True,
    ),
    # ----- system settings ----------------------------------------------------
    Tool(
        "get_settings",
        "Settings",
        "The app's settings: the ones set_settings changes, plus the read-only "
        "ones (ROMs folder, runtime).",
    ),
    Tool(
        "set_settings",
        "Change settings",
        "Change one or more app settings.",
        {
            "start_games_fullscreen": {"type": "boolean"},
            "click_opens_details": {"type": "boolean"},
            "translucent_game_bar": {"type": "boolean"},
            "auto_resume": {"type": "boolean"},
            "show_tips": {"type": "boolean"},
            "show_welcome_on_startup": {"type": "boolean"},
            "check_updates_on_startup": {"type": "boolean"},
            "download_all_cores": {"type": "boolean"},
            "show_all_shaders": {"type": "boolean"},
            "gamepad_navigation": {"type": "boolean"},
            "controller_glyphs": {"type": "string", "enum": list(CONTROLLER_GLYPH_FAMILIES)},
            "swap_confirm_cancel": {"type": "boolean"},
            "big_picture_start": {"type": "boolean"},
            "big_picture_text_size": {"type": "integer", "minimum": 80, "maximum": 150},
            "import_mode": {"type": "string", "enum": list(IMPORT_MODES)},
            "video_driver": {"type": "string", "minLength": 1, "maxLength": 32},
            "audio_driver": {"type": "string", "minLength": 1, "maxLength": 32},
        },
        area="settings",
        idempotent=True,
    ),
)

TOOLS_BY_NAME = {tool.name: tool for tool in TOOLS}


@dataclass(frozen=True)
class Resource:
    uri: str
    name: str
    description: str
    mime_type: str = "application/json"

    def describe(self):
        return {
            "uri": self.uri,
            "name": self.name,
            "description": self.description,
            "mimeType": self.mime_type,
        }


RESOURCES = (
    Resource("openemux://library", "Library", "Every game, by console: id, name, favorite."),
    Resource("openemux://settings", "Settings", "The app's settings, as get_settings gives them."),
    Resource("openemux://themes", "Themes", "Every theme, with the custom ones' settings."),
    Resource(
        "openemux://theme-format",
        "Theme settings reference",
        "Every key a theme can set, its kind and its range.",
        "text/markdown",
    ),
)

RESOURCES_BY_URI = {resource.uri: resource for resource in RESOURCES}


@dataclass(frozen=True)
class Prompt:
    name: str
    title: str
    description: str
    arguments: tuple
    template: str

    def describe(self):
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "arguments": [
                {"name": name, "description": text, "required": required}
                for name, text, required in self.arguments
            ],
        }

    def render(self, arguments):
        values = {name: str(arguments.get(name, "")).strip() for name, _t, _r in self.arguments}
        missing = [name for name, _t, required in self.arguments if required and not values[name]]
        if missing:
            raise ValueError(f"missing argument: {', '.join(missing)}")
        return {
            "description": self.description,
            "messages": [
                {"role": "user", "content": {"type": "text", "text": self.template.format(**values)}}
            ],
        }


PROMPTS = (
    Prompt(
        "design_theme",
        "Design a theme",
        "Design an OpenEmux theme from a description, preview it, then save it.",
        (("description", "What the theme should look like, e.g. \"dark purple, rounded\".", True),),
        "Design an OpenEmux theme: {description}.\n"
        "Read the openemux://theme-format resource for the keys. Pick a base "
        "(light or dark) and only the settings that matter, with readable "
        "contrast. Show it with preview_theme, ask me whether I like it, and "
        "save it with create_theme when I say so.",
    ),
    Prompt(
        "tidy_metadata",
        "Tidy game details",
        "Fill in and tidy the details of a console's games.",
        (("console", "A console id, e.g. GBA.", True),),
        "Go through the {console} games in my OpenEmux library (list_games with "
        "scope {console}, then get_game). Fill in missing details you are sure of "
        "(genre, developer, publisher, release date, and for ROM hacks the base "
        "game and hack author) with set_metadata. List what you changed, and "
        "ask me about anything you are unsure of instead of guessing.",
    ),
)

PROMPTS_BY_NAME = {prompt.name: prompt for prompt in PROMPTS}
