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
| `rating` | Rating | `1` to `5` (stars); anything else is dropped |
| `subtitle` | Subtitle | |
| `genre` | Genre | |
| `series` | Series | |
| `players` | Players | `1`, `1-2`, `1-4` |
| `version` | Version | `1.0`, `1.1`, `Rev 1` |
| `region` | Region | `USA`, `Europe`, `Japan`, `World`... |
| `languages` | Languages | `En, Fr, De` |
| `developer` | Developer | |
| `publisher` | Publisher | |
| `release_date` | Release date | A full date or just the year |
| `product_code` | Product code | e.g. `AGB-BPGE-USA` |
| `base_game` | Base game | ROM hacks |
| `hack_author` | Hack author | ROM hacks |
| `hack_version` | Hack version | ROM hacks |
| `base_rom_version` | Base ROM version | ROM hacks |
| `notes` | Notes | Free text, up to 4000 characters |

Every other value is text of up to 512 characters. The **title** is the name
the library, the Table, the search, the sort and Big Picture show; it is kept
apart from the file name, which stays the game's key for its artwork, saves and
settings and changes only through "Rename". A game without a title is shown
under its file name. A lookup never sets the title.

`_lookup` is the app's own record of the last ScreenScraper lookup: `status`
(`found`, `not_found` or `error`), `by` (`checksum` or `name`) and `at` (when).
A game with a `_lookup` is not looked up again on its own; delete the key to
have it asked again by the automatic pass.

Unknown keys are dropped when the file is read, and a file that is not valid
JSON is moved aside (with a timestamp in its name) instead of being
overwritten, so a typo never costs you the rest.

## Where it comes from

- **You**: right-click a game ▸ "Game details…", on the Game Info, ROM Hack and
  Notes tabs. Changes wait in the window until **Save**; leaving with unsaved
  changes asks first.
- **ScreenScraper**, while it is on in Settings ▸ Library ▸ Artwork: games added to the
  library are looked up on their own, by checksum first and then by name; the
  View menu's "Look Up Game Info" asks for every game on the page. A lookup
  only fills **empty** fields. "Look Up" on the Game Info tab fills empty fields
  at once and asks before it replaces anything you typed.
- **Share**: a game sent to another desktop carries its metadata, which fills
  the receiver's empty fields.

## Editing many games at once

Select several games (Ctrl+click, or Shift+click a range; the Table view is the
handy place) and click **Edit Metadata** in the selection bar, or "Edit metadata of N games…" on
one of them. The bulk editor shows every field but the title and the notes (the
rating is a choice of stars):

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
moved or renamed outside the app is a new game to the library.
