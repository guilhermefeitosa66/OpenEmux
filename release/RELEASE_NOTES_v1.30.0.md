# OpenEmux 1.30.0

The **PlayStation 2** arrives, on the desktop and on Android. OpenEmux now keeps a log of your play
sessions and turns it into a **Statistics** page and a **Trophy Case**. You can hide games, sort by
most played or highest rated, and **back up the whole library to one file** to restore it on this
computer or another one. Consoles are listed by maker, in the same order everywhere.

Most of this release came from mtesseracttech: play sessions, statistics, hidden games, the new
sorts, the library backup, the trophy case, rare achievements, play time over Share Nearby, and a
long list of bugs found and reported with a diagnosis. Thank you!

`OpenEmux-mobile-1.30.0.apk` installs over 1.29.3, or over any beta, and keeps your library.

## PlayStation 2

OpenEmux plays PlayStation 2 games with the **pcsx2** core, through RetroArch like every other
console. Put the games in a `PS2` folder: `.iso`, `.chd`, `.cso`, `.cue`/`.bin` and `.m3u` are
recognized. The game needs the console's BIOS, and the BIOS settings say which files it looks for.
Controller settings show the PlayStation 2 controller, and the library has its own icon and game
case.

PS2 emulation is demanding: how well a game runs depends on the game and on your computer.
([issue 1415](https://github.com/guilhermefeitosa66/OpenEmux/issues/1415))

## Your play time, in one place

- **Play sessions** are kept in a local log: when you started, for how long, on which game. Nothing
  leaves your computer. Deleting a game deletes its sessions.
  ([issue 1457](https://github.com/guilhermefeitosa66/OpenEmux/issues/1457))
- **Statistics**, a new sidebar row: hours played by week, month and year, your most played games
  and consoles. "Clear statistics…" starts over.
  ([issue 1458](https://github.com/guilhermefeitosa66/OpenEmux/issues/1458))
- **Trophy Case**, a page with every game you mastered or completed, newest first, from the play
  status you set or from RetroAchievements awards. It appears once there is a game to show, also as
  a card in Big Picture.
  ([issue 1476](https://github.com/guilhermefeitosa66/OpenEmux/issues/1476))
- **Play time is no longer lost** when OpenEmux closes during a game, or when a control is remapped
  during one.
  ([issue 1463](https://github.com/guilhermefeitosa66/OpenEmux/issues/1463))
- **Share Nearby merges play time** between the two devices when a whole game is sent, instead of
  one side overwriting the other. Desktop and Android compute the same result.
  ([issue 1336](https://github.com/guilhermefeitosa66/OpenEmux/issues/1336))

## A tidier library

- **Hide a game** from its menu. It leaves every list, Favorites included, and waits in the new
  **Hidden** row of the sidebar until you bring it back.
  ([issue 1459](https://github.com/guilhermefeitosa66/OpenEmux/issues/1459))
- **Sort by** now offers **Most Played** (by play time) and **Highest Rated**.
  ([issue 1460](https://github.com/guilhermefeitosa66/OpenEmux/issues/1460))
- **Consoles are grouped by maker**, in one order in every list: Nintendo, Sega, Sony, Arcade, NEC,
  SNK, Bandai, Atari, then the rest. Your own order of the console shelf is kept.
  ([issue 1420](https://github.com/guilhermefeitosa66/OpenEmux/issues/1420))
- **Each core's version** is shown next to its name wherever a core is listed or chosen.
  ([issue 1405](https://github.com/guilhermefeitosa66/OpenEmux/issues/1405))
- **Rare achievements stand out**: one that fewer than 10% of players have gets a ring on its badge
  and the word "Rare", once you unlocked it.
  ([issue 1480](https://github.com/guilhermefeitosa66/OpenEmux/issues/1480))

## The library in one file

Settings › System › **Library Backup** saves your games, imported BIOS files, covers, labels and
library data (favorites, collections, play status, play time, hidden games) into one file, on a
folder or drive you choose, with its size shown first. Saves, save states, settings and accounts
are not included.

**Restore library** brings it back on this computer or another one. It can **replace** the library
here, which keeps a copy so "Undo the last restore" puts things back, or **merge** with it,
showing first which games are already here and what happens to each. A restore finishes when
OpenEmux restarts.
([issue 1461](https://github.com/guilhermefeitosa66/OpenEmux/issues/1461),
[issue 1479](https://github.com/guilhermefeitosa66/OpenEmux/issues/1479))

## Faster console switching

The AppImage was stuck on the software renderer, and the first visit to a console blocked the window
until its page was built. The AppImage now uses the GPU, and a first visit no longer holds the
click.
([issue 1474](https://github.com/guilhermefeitosa66/OpenEmux/issues/1474))

## Fixes

All reported by mtesseracttech:

- Core options changed in RetroArch's Quick Menu during a DS, 3DS or Dreamcast game were lost at
  the next launch. ([issue 1434](https://github.com/guilhermefeitosa66/OpenEmux/issues/1434))
- A `#` or `?` in the data folder's path turned off the dump check and the artwork name index.
  ([issue 1435](https://github.com/guilhermefeitosa66/OpenEmux/issues/1435))
- A ROM with a file name that is not valid UTF-8 made cover sync crash and lose the cover records
  of its console. ([issue 1436](https://github.com/guilhermefeitosa66/OpenEmux/issues/1436))
- The Turbo mode setting did nothing, and its choices were mislabelled.
  ([issue 1437](https://github.com/guilhermefeitosa66/OpenEmux/issues/1437))
- Cancelling Play together while the host's game started said the connection failed.
  ([issue 1438](https://github.com/guilhermefeitosa66/OpenEmux/issues/1438))
- Every launch failed when `extra_flags` in `config.yaml` was empty or a string.
  ([issue 1439](https://github.com/guilhermefeitosa66/OpenEmux/issues/1439))
- Importing from RetroArch skipped games whose path has a `#` in it.
  ([issue 1440](https://github.com/guilhermefeitosa66/OpenEmux/issues/1440))
- Deleting a theme through the MCP server left it in the System mode's light or dark slot.
  ([issue 1441](https://github.com/guilhermefeitosa66/OpenEmux/issues/1441))
- The "new version" banner disappeared on the day the weekly update check failed.
  ([issue 1442](https://github.com/guilhermefeitosa66/OpenEmux/issues/1442))

Also: GLib and GDK messages now go to the start-up log, so a problem at start can be told from it
([issue 1425](https://github.com/guilhermefeitosa66/OpenEmux/issues/1425)), and the macOS Intel
build reuses a prebuilt toolchain instead of compiling it for over an hour at every release
([issue 1407](https://github.com/guilhermefeitosa66/OpenEmux/issues/1407)).

## Android

- **PlayStation 2** on pcsx2, with its own skins, game case frame and console icon. The BIOS screen
  names the files it expects.
  ([issue 1414](https://github.com/guilhermefeitosa66/OpenEmux/issues/1414))
- **Consoles grouped by maker**, in the same order as the desktop.
  ([issue 1421](https://github.com/guilhermefeitosa66/OpenEmux/issues/1421))
- **The BIOS screen folds** each console into a card you open and close.
  ([issue 1422](https://github.com/guilhermefeitosa66/OpenEmux/issues/1422))
- **Each core's version** next to its name.
  ([issue 1406](https://github.com/guilhermefeitosa66/OpenEmux/issues/1406))
- **Play time merged over Share Nearby**, like the desktop.
  ([issue 1417](https://github.com/guilhermefeitosa66/OpenEmux/issues/1417))

## macOS (beta)

macOS is a **beta**, tested by the community: the maintainer has no Mac. Two disk images, each with RetroArch inside:

- **Apple Silicon** (M1 and later): `OpenEmux-1.30.0-macos-arm64.dmg`, macOS 15 Sequoia or newer.
- **Intel**: `OpenEmux-1.30.0-macos-x86_64.dmg`, macOS 15 Sequoia or newer. Nobody has tested this one yet.

The app is **not signed with an Apple Developer ID**. Drag OpenEmux to Applications, try to open it once, then go to **System Settings → Privacy & Security** and click **Open Anyway**. If games do not start, look there for a message about RetroArch too.

Found a problem on your Mac? [Open an issue](https://github.com/guilhermefeitosa66/OpenEmux/issues/new) with your Mac model and macOS version.

## Verify what you downloaded

Every release ships a **`SHA256SUMS`** file. Download it next to your artifact and run:

```bash
sha256sum -c SHA256SUMS --ignore-missing
```

`OK` means the file is exactly what was published. Anything else means it is corrupt or has been
tampered with. Don't run it.

On a Mac, `shasum -a 256 -c SHA256SUMS --ignore-missing` does the same.

## Upgrading

Nothing to configure, nothing to migrate. Settings, playlists, artwork, save states, BIOS files,
themes, metadata and input profiles are all kept. Play sessions are recorded from this version on,
so Statistics starts empty; the time you played before stays in each game's details.

- **Android**: install `OpenEmux-mobile-1.30.0.apk` over the app you have, including over a beta.
  Do not uninstall first: uninstalling an Android app deletes its data, games included.
- **Desktop**: install the new package over the old one.
- **Flatpak users**: `flatpak update` picks this up once the release is published to the OpenEmux
  Flatpak repository.
