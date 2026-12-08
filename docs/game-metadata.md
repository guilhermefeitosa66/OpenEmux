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
    "_lookup": {"status": "found", "by": "checksum", "at": "2026-12-01T20:00:00+00:00"}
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

`_lookup` is the app's own record of the last ScreenScraper lookup: `status`
(`found`, `not_found` or `error`), `by` (`checksum` or `name`) and `at` (when).
A game with a `_lookup` is not looked up again on its own; delete the key to
have it asked again by the automatic pass.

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
- **ScreenScraper**, while it is on in Settings ▸ Library ▸ Artwork: games added to the
  library are looked up on their own, by checksum first and then by name; the
  View menu's "Look Up Game Info" asks for every game on the page. A lookup
  only fills **empty** fields. "Look Up" (in the Title group's header of the
  Game Info tab) fills empty fields
  at once and asks before it replaces anything you typed.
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

Renaming a game in the app keeps its metadata; deleting it removes it. A file
moved or renamed outside the app keeps it too, when the game has a rating or
notes (issue 1209): OpenEmux keeps a fingerprint of every game holding
something of yours -- its size and a SHA-1 of its first and last 64 KB, in
`~/.openemux/rom_fingerprints.json` -- and after a scan a game whose file is
gone is matched with the file that took its place. A game with only looked-up
fields is not followed: the lookup finds them again.
