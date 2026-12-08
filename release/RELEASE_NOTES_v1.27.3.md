# OpenEmux 1.27.3

Two new consoles on the desktop, **Sega Dreamcast** and **Arcade**, and console folders that follow
the library you already have instead of filling it with empty ones. Every game's save now keeps a
history you can restore from, and RetroAchievements says why a game has no achievements. Disc games
import whole, and the optional BIOS files you import finally reach the core. On Android: ROM hacks
from patch files, a save history, a play status per game, and a way to bring over what you had in
RetroArch or ES-DE.

Once again, most of this release came from mtesseracttech, issues and pull requests alike: the
Dreamcast, the Arcade system, the disc and BIOS fixes, and every Android feature below started in
their issues. Thank you!

## Sega Dreamcast

The Dreamcast joins the library, played with **Flycast**. `.chd`, `.gdi`, `.cdi`, `.cue` and `.m3u`
games are recognized, and a `.gdi` keeps its track files with it: sharing, deleting or rescanning a
game moves the whole disc, never half of it. Flycast boots without a BIOS. If you import
`dc_boot.bin`, it is used. The memory cards and the console's clock and settings are included in
"Export saves". Settings → Cores → Core options has a "Threaded rendering" switch for the
Dreamcast: on is faster, off gives more reliable save states.
([issue 1141](https://github.com/guilhermefeitosa66/OpenEmux/issues/1141))

## Arcade

A new **Arcade** system for **FinalBurn Neo** ROM sets. A set is a zip that FinalBurn Neo opens by
its exact name (`sf2.zip`), so OpenEmux never extracts, renames or rewrites it. Only names FinalBurn
Neo knows count as arcade sets, so a zip holding one console game still goes to that console. BIOS
sets such as `neogeo.zip` are listed on the BIOS page, not as games. Games show their real titles
("Street Fighter II: The World Warrior", not `sf2`), and covers are found by that title.

FinalBurn Neo is under a non-commercial license, so it is never downloaded on its own. Pick it in
Settings → Cores → Arcade, and the first arcade game you start says so if it is missing.
([issue 1142](https://github.com/guilhermefeitosa66/OpenEmux/issues/1142))

## Save history

A game's in-game save is one file, and one bad session could ruin it: a crash mid-write, a "Save"
over the only slot, an import that overwrote it. Now OpenEmux keeps a copy after every session that
changed the save, and before anything overwrites it. Game details lists the last versions ("After
playing 1 h 12 min"), and one click puts one back. The save it replaces is kept too, so a restore
can be undone. Up to 10 copies per game are kept.
([issue 1168](https://github.com/guilhermefeitosa66/OpenEmux/issues/1168))

## Why a game has no achievements

"RetroAchievements has no achievements for this game" was often wrong: the game has a set, your
version of it doesn't match. The Achievements section of Game details now tells the cases apart.
When RetroAchievements knows the game but not your file, it says so and lists the versions it
supports, closest first, with their patch links. "Find the Game…" links a file it couldn't match.
Known games show the median time to beat, complete and master.
([issue 1172](https://github.com/guilhermefeitosa66/OpenEmux/issues/1172))

## Console folders follow your library

Pointing OpenEmux at a ROMs folder you already had used to fill it with a folder for every console,
each with its own `covers` and `bios`, and missed folders named the way other frontends name them.
Now:

- **Your folders are recognized as they are.** `SNES`, `Super Nintendo`, `Genesis`, `psx` and the
  other common names work, and a folder where almost every file belongs to one console is detected
  from its files.
- **Nothing is created until it's needed.** A console's folder appears with its first game, and
  its `covers` and `bios` folders with the first cover or BIOS.
- **Settings → Library → Console Folders** lists each console's folders. Rename one, merge it into
  another or open it, and assign a folder OpenEmux didn't recognize. A rename or merge shows the
  plan first, never overwrites a file, and can be undone. "Remove Empty Folders…" cleans up what
  older versions created.

Suggested by laurorual. ([issue 1147](https://github.com/guilhermefeitosa66/OpenEmux/issues/1147))

## Fixes

- **Disc games import whole.** Dropping a `.cue` with its `.bin` tracks could send the sheet to the
  PlayStation and a track to the Mega Drive, and then the game didn't start. A sheet and the tracks
  it lists now go to one console together, and every track a sheet lists is hidden from the
  library. ([issue 1155](https://github.com/guilhermefeitosa66/OpenEmux/issues/1155))
- **Optional BIOS files are used.** The DS BIOS and firmware, and the Master System and Game Gear
  boot ROMs, showed as imported but never reached the core, which kept looking in RetroArch's own
  folder. Any console with a BIOS file now points the core at it.
  ([issue 1156](https://github.com/guilhermefeitosa66/OpenEmux/issues/1156))
- The Dreamcast and Arcade icons are the same as the Android app's.
  ([issue 1194](https://github.com/guilhermefeitosa66/OpenEmux/issues/1194))

## Android

- **ROM hacks and translations from patch files.** A `.ips`, `.bps`, `.ups` or `.xdelta` next to
  its game shows up as a game of its own and plays patched. The original ROM file is never changed,
  and the original still plays unpatched.
- **Automatic save history.** After a session that changed a game's save, the app keeps a copy.
  The last few are listed in the game's page, and one tap restores one (the save it replaces is
  kept too). ([issue 1175](https://github.com/guilhermefeitosa66/OpenEmux/issues/1175))
- **Play status.** Mark a game Playing, Beaten, Completed, Dropped or in your backlog, and sort and
  filter by it. RetroAchievements awards suggest Beaten or Completed, and a status you set yourself
  always wins. ([issue 1177](https://github.com/guilhermefeitosa66/OpenEmux/issues/1177))
- **Why a game has no achievements.** When RetroAchievements has a set for a game but not for your
  version of it, the app says so and lists the versions it supports. Recognized games show how long
  players take to beat, complete and master them.
  ([issue 1178](https://github.com/guilhermefeitosa66/OpenEmux/issues/1178))
- **Bring over what you had.** Import play time, favorites and ratings from RetroArch or ES-DE, with
  a preview first. Nothing you typed is overwritten.
  ([issue 1179](https://github.com/guilhermefeitosa66/OpenEmux/issues/1179))
- **GameCube boot animation.** An imported `IPL.bin` now reaches Dolphin.
  ([issue 1174](https://github.com/guilhermefeitosa66/OpenEmux/issues/1174))
- Console folders are created only when something goes in them, and the Dreamcast and Arcade
  consoles get new icons.

`OpenEmux-mobile-1.27.3.apk` installs over 1.27.1 or over a beta, and keeps your library.

## macOS (beta)

macOS is a **beta**, tested by the community: the maintainer has no Mac. Two disk images, each with RetroArch inside:

- **Apple Silicon** (M1 and later): `OpenEmux-1.27.3-macos-arm64.dmg`, macOS 15 Sequoia or newer.
- **Intel**: `OpenEmux-1.27.3-macos-x86_64.dmg`, macOS 15 Sequoia or newer. Nobody has tested this one yet.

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

Your settings, playlists, artwork, save states and input profiles are kept. Existing console
folders stay where they are. Empty ones created by older versions are only removed if you ask, in
Settings → Library → Console Folders.

- **Android**: install `OpenEmux-mobile-1.27.3.apk` over the app you have, including over a beta.
  Do not uninstall first: uninstalling an Android app deletes its data, games included.
- **Desktop**: install the new package over the old one.
- **Flatpak users**: `flatpak update` picks this up once the release is published to the OpenEmux
  Flatpak repository.
