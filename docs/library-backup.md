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

A game whose file is neither in the backup nor here keeps its data under the path it would have. The
scan that finds the file, there or by the rules above, gives the data to it. If another game's file
turns up at that path, the data moves to a free name beside it and goes on waiting.
