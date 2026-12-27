# Game metadata

What you know about each game beyond its file — its version, region,
developer, the ROM hack it is — lives in one file you own:

```
~/.openemux/game_metadata.json
```

(On a portable Windows install it sits beside `config.yaml` in the portable
folder, with the ROM paths written relative to it.) It is plain JSON: you can
read it, back it up, put it under version control or edit it by hand while the
app is closed.

## Format

One object, keyed by the ROM's path. Each game holds only the fields that have
a value; a missing field means "empty". Nothing in it is required.

```json
{
  "/home/me/games/roms/GBA/Pokemon LeafGreen.gba": {
    "developer": "Game Freak",
    "publisher": "Nintendo",
    "region": "USA, Europe",
    "version": "Rev 1",
    "product_code": "AGB-BPGE-USA",
    "_lookup": {
      "screenscraper": {"status": "found", "by": "checksum", "at": "2026-12-01T20:00:00+00:00"},
      "libretro": {"status": "found", "by": "checksum", "at": "2026-12-01T20:00:00+00:00"}
    },
    "_ids": {"screenscraper": "19358"},
    "_sources": {"developer": "screenscraper", "region": "screenscraper"}
  }
}
```

| Key | Shown as | Notes |
| --- | --- | --- |
| `title` | Title | The name shown in the library; empty means the file name |
| `subtitle` | Subtitle | |
| `genre` | Genre | |
| `series` | Series | |
| `players` | Players | `1`, `1-2`, `1-4` |
| `developer` | Developer | |
| `publisher` | Publisher | |
| `version` | Version | The original game's revision: `1.1`, `Rev 1` |
| `region` | Region | `USA`, `Europe`, `Japan`, `World`... |
| `languages` | Languages | `En, Fr, De` |
| `release_date` | Release date | A full date or just the year |
| `product_code` | Product code | e.g. `AGB-BPGE-USA` |
| `rom_hack` | ROM hack (switch) | `1` for a ROM hack; anything else is dropped |
| `hack_author` | Hack author | ROM hacks |
| `hack_version` | Hack version | ROM hacks: the hack's own version, `1.2` |
| `base_game` | Base game | ROM hacks |
| `base_rom_version` | Base ROM version | ROM hacks |
| `rating` | Rating | `1` to `5` (stars); anything else is dropped |
| `status` | Status | The play status: `want_to_play`, `playing`, `beaten`, `completed`, `mastered` or `dropped`; anything else is dropped |
| `notes` | Notes | Free text, up to 4000 characters |

Every other value is text of up to 512 characters. The **title** is the name
the library, the Table, the search, the sort and Big Picture show; it is kept
apart from the file name, which stays the game's key for its artwork, saves and
settings. A game without a title is shown under its file name. A lookup never
sets the title.

The file name can follow the metadata, No-Intro style:
`Title - Subtitle (Region) (Rev 1) (v1.2)`, each part only when it is set, the
last one being a ROM hack's own version. "Rename from Metadata…" on the File
tab shows that name, to edit, before renaming; "Rename the file when saving"
(on by default, for every game) does it on **Save** whenever the title,
subtitle, region or a version changed, for games that have a title of their
own. A rename moves the artwork, save states, battery saves, playlists and
per-game settings with the file. Turn it off when other programs (RetroArch
playlists, Syncthing, other frontends) use the same files.

A game is a ROM hack when `rom_hack` is `1` or any hack field is filled in. For
a hack, a version found in its file name (`Monomyth v1.2`, `monomyth_v1_2`) or
by a lookup is the hack's: it goes into `hack_version`, never `version`.
ScreenScraper's own hack flag, or a `(Hack)` / `[h]` tag in the file name, turns
`rom_hack` on.

Three keys starting with `_` are the app's own records, never shown as fields:

- `_lookup`: each source's last lookup, by source (`screenscraper`,
  `libretro`, `retroachievements`): `status` (`found`, `not_found` or `error`), `by` (`id`,
  `checksum` or `name`) and `at` (when). A game with a `_lookup` is not looked
  up again on its own; delete the key to have it asked again by the automatic
  pass. A file from 1.27 or earlier holds one flat record here; it is read as
  ScreenScraper's.
- `_ids`: the sources' own ids for the game. ScreenScraper's is kept when it
  found the game by its checksum (never by name alone), and the next lookup asks
  for that game directly, with no checksum and one request. An id
  ScreenScraper no longer knows is dropped on its own. Delete it to have
  the game searched again from scratch.
- `_sources`: which source filled each field that still holds what it gave.
  "Look Up Again" updates those fields without asking, and the field's tooltip
  on the Game Info tab names the source ("Genre: Puzzle · from the offline
  database"); a field you edit is yours again and drops out of this list.

`_status` is the app's record of who set the play status and when: `by`
(`user`, `play` for the first session, or `retroachievements` for an award) and
`at` (the date). A status you chose (`user`) is never changed by the app; one it
suggested is replaced by a later suggestion (Playing, then Beaten, Completed,
Mastered). Clearing the status removes the record.

Unknown keys are dropped when the file is read, and a file that is not valid
JSON is moved aside (with a timestamp in its name) instead of being
overwritten, so a typo never costs you the rest.

## Where it comes from

- **You**: right-click a game ▸ "Game details…", on the Game Info tab (the
  ROM hack fields are behind its "ROM hack" switch) and the Personal tab
  (rating, status and notes; the stars in Summary rate at once). The status is
  also in the right-click menu's "Status" submenu, for one game or a selection. Changes wait in the window until **Save**; leaving with unsaved
  changes asks first.
- **A lookup**, from the sources on in Settings ▸ Library ▸ Game info, asked
  in that list's order; the first source with a value fills each field:
  - **ScreenScraper** (online): by the game's ScreenScraper id when one is
    kept, else by checksum, then by name. It needs ScreenScraper's developer
    credential (built into official releases); your own account in Settings ▸
    Accounts gives you your own quota. Until you change the list, it is on
    when ScreenScraper is on for artwork.
  - **Offline database (libretro)**: developer, publisher, genre, series,
    players and release date for some 23,000 cartridge games, matched by the
    file's CRC32 (for a `.zip`, the ROM inside). It ships with the app, so it
    works with no network, no account and no quota. Headered files (iNES
    `.nes`, copier-headered `.smc`) are not matched yet, and disc images
    (`.chd`, `.cue`, `.iso`...) are never read for it.
  - **RetroAchievements** (online, when you are signed in with a Web API
    key): developer, publisher, genre and release date of a game the
    achievements library recognized, by the file's hash or by your pick in
    "Find the game…". One `API_GetGame` request per game, kept for a week
    with the rest of the achievements data (`achievements_cache.json`). It
    never hashes or searches by name for this.

  A source is not asked when the sources above it already gave every field
  it could fill.

  Games added to the library are looked up on their own; the View menu's
  "Look Up Game Info" asks for every game on the page. A lookup only fills
  **empty** fields. "Look Up" (in the Title group's header of the Game Info
  tab) fills empty fields at once, updates the ones a source filled before,
  and asks before it replaces anything you typed. The line under it says what
  each source found.
- **The dump check** (issues 1211 and 1272): each game's checksums are compared
  with the No-Intro (cartridges) and Redump (discs) lists. A verified dump
  fills empty Region, Languages and Version once, from the dump's proper name.
  The list ships inside the package, rebuilt with each release from DAT files
  the maintainer downloads by hand (`make identity-db`); the app never asks the
  network for it, whatever the update-check setting. The checksums are kept in
  `rom_files.json`, beside the fingerprints that find a moved game again, and a
  file is read again only when its size or modification time changes. Smart
  playlists can filter on it (rule "Dump": Verified, Not recognized, Not
  checked).
- **Share**: a game sent to another desktop carries its metadata, which fills
  the receiver's empty fields.
- **Import from another app** (Settings ▸ Library): the rating, developer,
  publisher, genre, players and release date an old ES-DE setup knows fill
  empty fields only. See `docs/setup-import.md`.
- **Play status suggestions** (Settings ▸ Library ▸ Games, on by default): a
  game with no status becomes **Playing** after its first session of a minute or
  more, and a RetroAchievements award sets **Beaten** (a beaten award, casual or
  hardcore), **Completed** (every achievement, casual) or **Mastered** (every
  achievement, hardcore). A suggestion never replaces a status you chose: Game
  details offers the award instead, with "Use it".

## Editing many games at once

Select several games (Ctrl+click, or Shift+click a range; the Table view is the
handy place) and click **Edit Metadata** in the selection bar, or "Edit metadata of N games…" on
one of them. The bulk editor shows every field but the title and the notes (the
rating is a choice of stars, the status a list):

- a value all the selected games share is shown as it is;
- one they disagree on reads **Multiple values** and is left alone unless you
  type in it, or clear it for all with its button;
- the **Games** list beside the form previews, game by game, what will change.

Two helpers fill fields per game, always through the preview:

- **Look Up** asks ScreenScraper about every selected game and offers only the
  fields each game has empty;
- **From file name** reads fields out of the file names with a pattern such as
  `%title% (%region%) (%version%)`. The tokens are `%title%` and `%any%` (matched
  and ignored) and every key of the table above but `notes`, like `%region%` or
  `%developer%`. Text between tokens must appear as written; a name that does
  not match is left untouched. File names are never changed from metadata.

When a field is touched in more than one way, what you typed in the form wins,
then the file name, then the lookup. **Apply** asks first and writes the whole
batch at once; the toast that follows has an **Undo** for all of it.

## Hidden games

"Hide" in a game's right-click menu (or in Big Picture's game details) keeps
the game out of the library: it is listed on the "Hidden" page and nowhere else,
until "Unhide" there (issue 1459). The game's entry holds `"hidden": "1"`; a
game that is not hidden has no such key. It is not one of the fields above: no
form, Table column, bulk edit or lookup shows or changes it, and **Share** does
not send it. Nothing else about the game changes: its file, artwork, favorite
star, playlists, play time and saves stay, and scans, cover sync and lookups
still cover it.

## Renamed, moved and deleted games

Renaming a game in the app keeps its metadata; deleting it removes it. A file
moved or renamed outside the app keeps it too, when the game has a rating or
notes or is hidden (issue 1209): OpenEmux keeps a fingerprint of every game holding
something of yours -- its size and a SHA-1 of its first and last 64 KB, in
`~/.openemux/rom_fingerprints.json` -- and after a scan a game whose file is
gone is matched with the file that took its place. A game with only looked-up
fields is not followed: the lookup finds them again.
