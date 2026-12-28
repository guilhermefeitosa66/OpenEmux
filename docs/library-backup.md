# Library backup format

"Settings" → "System" → "Library Backup" → "Back up library" writes one file, `openemux-library-<date>.zip`,
and "Restore library" reads it, on the same computer or another one (issue 1461). This page
describes format version 1. The code is `core/library_backup.py` (writing), `core/library_restore.py`
(reading) and `core/library_stores.py` (what is in it).

## What is in it, and what is not

| In | Out |
|---|---|
| The games: ROMs, disc tracks, ROM patches | Saves, save states, starting points ("Export saves" covers saves and states) |
| The BIOS files in each console's `bios/` folder | Memory cards and settings a core keeps there |
| Covers and cartridge labels | Accounts, API keys, tokens, the Share nearby key |
| Favorites, collections, smart playlists | Settings, themes, input profiles |
| Play history and play sessions | Cores, caches, scan indexes, Steam shortcuts |
| Game metadata, ratings, play status | Screenshots |
| Cheats, and each game's core, shader and cartridge color | |
| The base of each ROM patch, the memory card of each Dreamcast game | |

A new store is added to `BACKED_UP` or to `LEFT_OUT` in `core/library_stores.py`, one line either
way. A test fails until it is in one of them.

## The archive

An ordinary zip with zip64 sizes, and **nothing in it is compressed**. ROMs hardly shrink, and a
restore can then refuse any archive that claims to hold more than its own size.

```
roms/SFC/Example.sfc
roms/SFC/covers/Example.png
roms/PS/bios/scph5501.bin
openemux-library.json
```

`roms/` is the ROM folder as it is, so unpacking the zip by hand gives a working one. Links are
followed when the backup is made: the archive holds the files, never a link. A loop of links ends
where it began, and a folder that two paths lead to goes in once, under the place it really has.

The backup cannot be saved in the ROM folder or in a folder a console folder links to. A file named
`openemux-library-….zip` that is copied there by hand is not taken for a game and not backed up.

FAT32 holds no file above 4 GB. On Linux that is found out before writing, without writing anything.
Elsewhere, and on a drive reached through another layer, the write fails there: the unfinished file
is removed and the message says what the drive cannot do.

The BIOS files are the ones in the `bios/` of each console folder, the only place OpenEmux reads and
imports them, and the arcade sets beside the games. The older `~/.openemux/bios` is not read. They are
known by name, except in `PS2/bios/pcsx2/bios/`, where the core boots a BIOS of any name: a file there
is in the backup when its contents are a BIOS.

`openemux-library.json` is written last. A file the backup could not finish reading is not named in
it, and what it does not name is never restored.

| Field | What it holds |
|---|---|
| `format`, `version` | `"openemux-library"` and `1`. The version goes up when an older app could no longer read the file |
| `app_version`, `created` | Which OpenEmux wrote it, and when (UTC) |
| `folders` | Each console folder by name: its `console`, and whether it is the console's `primary` folder |
| `games` | Each game: `folder`, `path` below it, `console`, `name`, and the `size` and `quick` hash of its fingerprint. A sheet also lists its `parts`, the discs and tracks it needs |
| `files` | Each file: its `member` in the zip, `folder`, `path`, `kind` (`game`, `bios`, `cover`, `label`), `size` and `mtime_ns` |
| `stores` | The library data. A game is written as `g` and its position in `games`, so there is no full path anywhere |

The `quick` hash is the one that finds a moved game (issue 1209): SHA-1 of the size and of the first
and last 64 KB. A sheet has its first track's.

`member` can differ from `folder` and `path`: a file name that is not text, or that has a backslash,
is written with those bytes as `%FF`.

## What a restore does

1. **Checks.** A path that leaves its folder, a link, a compressed member, sizes that do not add up
   or a newer format version: the file is refused, and nothing changes.
2. **Matches** each game to one here: the same path below the console folder, then the one game with
   the same fingerprint, then, for a game whose file is not in the backup, the one with the same file
   name. Two candidates are never guessed between. A file whose fingerprint differs is another game,
   whatever its name. Arcade sets are the exception: a set is its name, and a newer one differs.
3. **Copies** what is missing into a hidden folder, `.openemux-restore`, on the disk it is going to,
   after checking that disk has room. Stopping or failing here removes the folder.
4. **Swaps at the next start.** The current data is kept first, then the files are renamed into
   place and the data is replaced. An error puts everything back, and a crash is finished by the
   start after it.

ROM and BIOS files are only added: one that is here is never overwritten or deleted. A cover or
label of the backup takes the place of the one here. "Undo the last restore" brings back the data
and those pictures, and leaves the added games.

Two groups of games are counted before the player confirms:

- **Not in the backup, but here.** Their files stay. Their library data is removed, since the
  backup's takes the place of all of it.
- **In the backup, but another game's file has their place here.** That file stays and gets none of
  their data or pictures. They are left out. After renaming the file here, the same backup restores
  them.

**One automatic backup is kept**, the one "Undo the last restore" uses: the library data as it was,
and the covers and labels that were replaced. The next restore puts its own in its place once it has
worked, and an undo uses it up. So it never holds more than the pictures of one restore.

A restore belongs to the ROM folder it was made for. If that folder is changed in Settings before the
restart, the restore is dropped with a message, and an undo is offered again only in its own folder.
`openemux --play` leaves a waiting restore for the next ordinary start.

**Share nearby** remembers, for each device, the play time the two last agreed on, and adds what each
played since. Play time from a backup may already hold what the other device played, so the swap
forgets the agreed play time, with every device, of each game whose play time it changes (issue 1485).
An undo does the same. The next share gives both devices the larger total, once, and from then on
adds what each plays again. The cost: if both devices were played since they last agreed, only the
larger total is kept. The agreed saves are kept, so no save has to be chosen again. The record knows a
game by the contents of its ROM; when one of the changed games has no file here to read, the agreed
play time of every game is forgotten. The same happens when the changed games would take more than
512 MB to read, since this runs before the window shows. A ROM too large to read (over 64 MB) is known
by its name and size, and the name may be the other device's: every agreed game of that size is forgotten.

A game whose file is neither in the backup nor here keeps its data under the path it would have. The
scan that finds the file, there or by the rules above, gives the data to it. If another game's file
turns up at that path, the data moves to a free name beside it and goes on waiting.

## Replace or Merge

After the backup is read, a preview (`ui/library_restore_dialog.py`, issue 1479) lists its games by
title, cover and console before anything is written: **Already here**, **New** (copied from the
backup), **No file yet** and **Not restored**. Two choices sit above the list:

- **Replace** (the default) is everything above: the backup's library data takes the place of the
  data here. The list starts with the games that lose theirs.
- **Merge** adds the backup's data to the data here, and no game loses any. Each game already here
  says what it gets, such as "Favorite, Collections: 2, Play time 4 h 0 min → 9 h 0 min".

Big Picture asks the same on a page of its own, shows the counts in its dialog and the list on a
"Show Games" page.

### What a merge does

The rule is the same everywhere: **what is here stays**, and the backup fills what is empty
(`core/library_merge.py`, one rule per store in `MERGE_RULES`; a test fails while a store of
`BACKED_UP` has none).

| Data | Merge |
|---|---|
| Favorites | A game that is a favorite in either one is a favorite |
| Collections | Same name (case and spaces aside) and both hand-made: the games of both. Others, a smart playlist of that name here included, are added with a slug of their own |
| Smart playlists | Same name and both smart: the one here stays. Other names are added, their rules naming the collections where they landed |
| Game info, rating, play status, notes | Field by field: a value here stays, an empty one is filled. Which source filled a field, and who set the status, come with the field |
| Hidden games | Hidden in either one: hidden |
| Cheats, per-game core, shader, cartridge color, patch base, memory card | The game's choice here stays; a game with none takes the backup's |
| Play sessions | Both; a session with the same start and length is one |
| Total play time and times played | The higher of the two, and never less than the merged sessions add up to |
| Last played | The later date |
| Covers and labels | Only for a game with no picture of that kind here; none is replaced, so a merge keeps no pictures for the undo |
| ROM and BIOS files | As for Replace: added, never overwritten or deleted |

**Play time is never added up.** The two libraries often share a past: a backup made on this
computer, or devices that already exchanged play time over Share nearby. A sum would count those
hours twice; the higher value never does, and the next share does not add them again either. The cost is that hours played separately on two computers
before the session log (issue 1457) keep only the larger of the two totals.

So merging the same backup twice changes nothing the second time, and merging a backup made here
raises no play time.

A damaged or hand-edited backup can hold a number that makes no sense: infinity, NaN, or a date, play
time or count above `MAX_PLAY_VALUE` (`core/play_history.py`). It counts as none (issue 1490). A merge
never takes it over the number here, and the app reads it as none in its own files too, whichever way
it got there.

The merge is computed at the next start, in the swap, from the automatic backup the swap has just
kept: what is played or changed between the copy and the restart stays, and a start that crashes
halfway is finished with the same result. The preview computes the same merge on the data as it is
when it is shown. `pending.json` says `"mode": "merge"`; one without a mode is a replace.
"Undo the last restore" works the same after either.
