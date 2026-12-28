# AI agents (MCP)

OpenEmux can be driven by an AI agent — Claude Code, Codex CLI, Gemini CLI,
Claude Desktop, Cursor, VS Code, Windsurf, Zed, Antigravity or any other client
that speaks the [Model Context Protocol](https://modelcontextprotocol.io) — on
the computer it runs on. Ask your agent to "make me a dark purple theme",
"sort my Game Boy Advance games by year in a table" or "fill in the genre of
my SNES games", and the change happens in the open window, the same way a
click would make it.

## Turning it on

Access is **off** until you turn it on: *Settings → AI Agents → Allow AI
agents to control OpenEmux*. The same page shows the setup for each client,
already worded for the copy of OpenEmux you have (Flatpak, AppImage, `.deb`/
`.rpm`/Arch package, Windows or a source checkout), with a Copy button.

| Package | The server command |
|---|---|
| Flatpak | `flatpak run --command=openemux-mcp io.github.guilhermefeitosa66.OpenEmux` |
| AppImage | `/path/to/OpenEmux.AppImage --mcp` |
| `.deb`, `.rpm`, Arch, AUR | `openemux-mcp` |
| Windows | `C:\…\OpenEmux\openemux-mcp.exe` |
| Source checkout | `PYTHONPATH=src python3 -m openemux.core.mcp` |

For example, Claude Code with the Flatpak:

```sh
claude mcp add --scope user openemux -- flatpak run --command=openemux-mcp io.github.guilhermefeitosa66.OpenEmux
```

Clients that only connect to servers on the internet (Grok, the web versions
of chat apps) cannot reach OpenEmux: the server runs on your computer, over
stdio, and is not offered over HTTP.

## How it works

The agent starts `openemux-mcp`, which speaks MCP over its stdin and stdout.
It forwards every call to the running app over a private channel: a Unix
socket readable only by you (a named pipe on Windows), authenticated with a
token kept in `~/.openemux/agents/`. If OpenEmux is not running, the server
starts it. The app listens only while the switch is on; turned off, every call
is refused and the agent is told where the switch is.

Every change an agent makes shows a notification in the window ("AI agent:
…") and a line in the log (*Log* button). Nothing an agent does bypasses the
checks the app makes for a person.

## Game ids

A game is named by its path in the ROMs folder, as `list_games` gives it:
`snes/Chrono Trigger.sfc`. The first part is the console's folder as it is
called on disk, which can be the console id (`SFC`), a name another frontend
uses (`snes`, `Super Nintendo`) or one the user chose in Settings. An id kept
from before the folder was renamed, written with the console id
(`SFC/Chrono Trigger.sfc`), still finds the game in any folder of that console.

A file name that is not valid UTF-8, as old archives can leave behind, is
written with each bad byte as a backslash, `udc` and two hex digits, the way
the app's window shows it: a Latin-1 "é" (byte `E9`) makes `snes/Caf\udce9 Run.sfc`.
In the JSON of an answer that backslash is doubled, as JSON asks. Send the id
back as it was read; with the backslash doubled, turned into `/`, or read as
the JSON escape it looks like, it finds the same game. Every other text in an
answer (names, folders, error messages) is written the same way. Names that are valid
UTF-8, accents and Japanese included, are never escaped.

If another file's name really is `Caf\udce9 Run.sfc`, letter for letter, both
games are listed with the same id. A call with that id is then refused and
changes nothing, until the user renames one of the two in OpenEmux.
With the backslash turned into `/`, that id is also the path of a file in a
subfolder (`snes/Caf/udce9 Run.sfc`). When such a file exists, that spelling
names it, and the other spellings (the backslash doubled, Windows separators)
are refused, since they fit both games; the id exactly as it was read still
finds each of them.

A ROM patch in a console folder (`.ips`, `.bps`, `.ups`, `.xdelta`) is a game
of its own, with the patch file's id: `snes/Chrono Trigger (Translation).bps`.
Its summary carries a `patch` object: `format`, `status` (`ready` or
`base_missing`) and `base`, the id of the ROM it plays (or `null` when that
ROM is not in the library). Launching it plays the patched game; the ROM's own
file is never changed.

## Tools

| Tool | What it does | Notes |
|---|---|---|
| `get_status` | OpenEmux status | read-only |
| `list_consoles` | List consoles | read-only |
| `list_games` | List or search games | read-only |
| `get_game` | Game details | read-only |
| `rescan_library` | Rescan the library |  |
| `import_roms` | Import ROMs |  |
| `rename_game` | Rename a game |  |
| `delete_game` | Delete games | asks first |
| `set_favorite` | Favorite or unfavorite |  |
| `set_hidden` | Hide or unhide |  |
| `list_collections` | List collections | read-only |
| `create_collection` | Create a collection |  |
| `create_smart_collection` | Create a smart collection |  |
| `set_smart_collection_rules` | Change a smart collection's rules |  |
| `rename_collection` | Rename a collection |  |
| `delete_collection` | Delete a collection | asks first |
| `add_to_collection` | Add games to a collection |  |
| `remove_from_collection` | Remove games from a collection |  |
| `set_metadata` | Set game details |  |
| `lookup_metadata` | Look up game details | uses the internet |
| `launch_game` | Play a game |  |
| `stop_game` | Stop the game |  |
| `list_save_states` | List save states | read-only |
| `delete_save_state` | Delete a save state | asks first |
| `list_starting_points` | List starting points | read-only |
| `create_starting_point` | Make a starting point |  |
| `rename_starting_point` | Rename a starting point |  |
| `delete_starting_point` | Delete a starting point | asks first |
| `list_save_history` | List save history | read-only |
| `restore_save_version` | Restore a save version | asks first |
| `show_scope` | Show a part of the library |  |
| `show_game_details` | Show a game's details |  |
| `set_layout` | Change the layout |  |
| `set_table_columns` | Choose the Table columns, art and widths |  |
| `set_console_order` | Order the consoles |  |
| `set_big_picture` | Open or close Big Picture |  |
| `set_language` | Change the language |  |
| `list_themes` | List themes | read-only |
| `get_theme` | Theme settings | read-only |
| `set_theme` | Use a theme |  |
| `preview_theme` | Preview a theme |  |
| `end_theme_preview` | End the theme preview |  |
| `create_theme` | Create a theme |  |
| `update_theme` | Edit a theme |  |
| `delete_theme` | Delete a theme | asks first |
| `export_theme` | Export a theme |  |
| `import_theme` | Import a theme |  |
| `set_cartridge_color` | Color a cartridge |  |
| `get_console_settings` | Console settings | read-only |
| `set_core` | Choose a core |  |
| `set_shader` | Choose a shader |  |
| `set_bezel` | Choose a bezel |  |
| `set_core_option` | Set a core option |  |
| `download_cores` | Download cores | uses the internet |
| `sync_artwork` | Download covers | uses the internet |
| `set_artwork_from_file` | Set a cover from a file |  |
| `remove_artwork` | Remove a cover | asks first |
| `set_artwork_providers` | Order the artwork sources |  |
| `get_bios_status` | BIOS status | read-only |
| `get_input_profile` | Controls | read-only |
| `set_keyboard_bindings` | Set keyboard keys |  |
| `reset_input_profile` | Reset controls |  |
| `get_settings` | Settings | read-only |
| `set_settings` | Change settings |  |

A **smart collection** (the app calls it a smart playlist) holds every game
that matches its rules, such as `{"field": "play_count", "op": "is", "value": 0}`,
and keeps itself up to date. `list_collections` gives each collection's `kind`
(`list` or `smart`) and a smart one's rules; `list_games` with the scope
`collection:<id>` lists the games that match now. Games cannot be added to or
removed from a smart collection by hand: change its rules instead.

`set_metadata` also sets a game's play status: `status` takes `want_to_play`,
`playing`, `beaten`, `completed`, `mastered` or `dropped`, and an empty string
clears it. `get_game` returns it with the other details.

`set_hidden` keeps games out of the library, or shows them again. `list_games`,
the counts of `list_consoles` and `list_collections` and the library resource
leave hidden games out; the scope `hidden` lists them. `get_game` still finds one
by its id, with `hidden: true`, and `sync_artwork` and `lookup_metadata` cover
them.

"Asks first" tools cannot be undone from OpenEmux (deleting moves files to the
trash, where the system allows it). They refuse to run unless the call carries
`confirm: true`, and the server tells the agent to ask you before sending it.

### Resources

- `openemux://library` — every game, by console.
- `openemux://settings` — the settings, as `get_settings` gives them.
- `openemux://themes` — every theme, with the custom ones' settings.
- `openemux://theme-format` — every key a theme can set, its kind and range.

### Prompts

- `design_theme` — design a theme from a description, preview it, save it.
- `tidy_metadata` — fill in and tidy the details of one console's games.

## Not offered

Some things stay out of an agent's reach, on purpose:

<!-- not-offered:start -->
- **Passwords and sign-ins**: the RetroAchievements and ScreenScraper accounts
  are never read or written, and no tool returns them.
- **Share nearby**: sending games or saves to another device needs a person
  at both ends.
- **Pairing and tuning a controller**: capturing a button needs someone
  pressing it. Keyboard keys can be set (`set_keyboard_bindings`).
- **RetroArch's own settings**: only the video and audio driver.
- **Finding ROMs or BIOS files**: OpenEmux never downloads them, and neither
  does an agent through it.
- **Changing the ROMs folder** and **importing a saves backup**: they move a
  whole library.
- **Cropping artwork** with "Adjust…" in Game details, and theme **background
  pictures**: both are chosen by eye in their editors.
- **Opening the file manager or a dialog**, the **welcome tour**, the **bug
  report** and **quitting** the app.
<!-- not-offered:end -->
