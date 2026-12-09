# Import from another app

OpenEmux can bring over what an old RetroArch or ES-DE setup knows about your
games: play time, favorites, ratings, game info and covers (issue 1173). Open
it from **Settings → Library → Import from another app**, or from the welcome
tour when OpenEmux finds an old setup.

The old setup is only ever read. Nothing is written in OpenEmux until you
press **Import** on the preview, and **Undo import** takes it back.

## What is read

| From | What | Where OpenEmux looks |
|---|---|---|
| RetroArch runtime logs (`.lrtl`) | Play time, last played, play count (RetroArch 1.22 and later) | `runtime_log_directory`, or `<playlists>/logs` |
| RetroArch playlists (`.lpl`) | Each game's full path and CRC32, to match the logs; `content_favorites.lpl` for favorites | `playlist_directory` |
| ES-DE `gamelist.xml` | Favorite, rating, play count, last played, play time (ES-DE 3.4 and later), developer, publisher, genre, players, release date | `<ES-DE>/gamelists/<system>/` |
| ES-DE media | Covers | `MediaDirectory`, or `<ES-DE>/downloaded_media/<system>/covers/` |

The usual places:

- RetroArch: `~/.config/retroarch` (or `$XDG_CONFIG_HOME/retroarch`), the
  Flatpak's `~/.var/app/org.libretro.RetroArch/config/retroarch` (EmuDeck uses
  the Flatpak), and on macOS `~/Library/Application Support/RetroArch` with
  playlists in `~/Documents/RetroArch/playlists`.
- ES-DE: `$ESDE_APPDATA_DIR`, `~/ES-DE`, and `~/.emulationstation` from
  before ES-DE 3.0.

Each setup's own settings (`retroarch.cfg`, `es_settings.xml`) are read for
the folders it moved. Anything else can be picked with **Choose a folder…**.

ES-DE descriptions and scraped names are not read: OpenEmux has no description
field, and an import never renames a game.

## How a game is matched

An entry is imported only when it points at exactly one game in your library:

1. the same full path (OpenEmux opened the same ROM folder);
2. on the entry's console: the same path below the console folder, then the
   same file name (for a zip, the name of the file inside counts too);
3. the same CRC32, for a RetroArch playlist entry that has one.

Anything else is listed under **Not imported** with the reason ("Not in your
library", "More than one game matches", "Unknown system") and **Save the list**
writes it to a text file. No game is ever added to the library by an import.

## How it is merged

| What | Rule |
|---|---|
| Play time, play count | The larger of OpenEmux's and the old setup's |
| Last played | The latest |
| Favorites | Added, never removed |
| Rating, developer, publisher, genre, players, release date | Only where the field is empty |
| Covers | Copied only for a game with no cover |

Play time takes the larger value rather than the sum because RetroArch logs
play time by default and OpenEmux launches RetroArch with your own
`retroarch.cfg`: its logs probably hold the sessions you played from OpenEmux
too. ES-DE also launches RetroArch, so its play time overlaps RetroArch's.

These rules make the import safe to run again: a second run only brings what
changed in the old setup since.

## Undo

**Undo import** on the result page, or **Undo the last import** in Settings,
puts back play history, favorites and game info, and deletes only the covers
the import copied. A value that changed after the import, such as a game you
played since, keeps its newer value. The undo record is
`setup_import_undo.json` beside `play_history.json`; the next import replaces
it.
