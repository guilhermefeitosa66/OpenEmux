# OpenEmux 1.28.0

Play together **over the internet**, not just on the same network, and between a computer and a
phone. Every game is checked against No-Intro and Redump, so you know which dumps are good.
Playlists can fill themselves from rules. Games can go into Steam, for the Steam Deck's Game Mode.
ROM hacks play from their patch files, cheat codes come from libretro's database, and a save state
can become a named starting point. Cartridges can be see-through, and the library can sit on a
picture of your own.

Almost every feature below began as an issue from mtesseracttech, and many as their design too.
Thank you!

`OpenEmux-mobile-1.28.0.apk` installs over 1.27.3, or over any beta, and keeps your library.

## Play together over the internet

Play together used to need both players on the same network. Now the host can choose to play
**over the internet**: OpenEmux goes through libretro's public relay, so nobody opens a port on
their router. The host gets a one-time **invite** to copy into a chat, and the guest pastes it to
join. Before the game starts, both sides run the same check (the right code, the same game, a core
that can play it), and a mismatch is explained instead of failing silently. That check is now
written down once and spoken by the desktop and the Android app alike, so **a phone and a computer
can play together**, on the same network or over the internet. Big Picture keeps to the same
network, since an invite has to be pasted into a chat.

**Play together** also sits next to **Play** in Game details and in Big Picture now, not only in
the game's menu, and its screens have a way back.
([issue 1210](https://github.com/guilhermefeitosa66/OpenEmux/issues/1210),
[issue 1283](https://github.com/guilhermefeitosa66/OpenEmux/issues/1283),
[issue 1284](https://github.com/guilhermefeitosa66/OpenEmux/issues/1284),
[issue 1258](https://github.com/guilhermefeitosa66/OpenEmux/issues/1258),
[issue 1274](https://github.com/guilhermefeitosa66/OpenEmux/issues/1274))

## Know which dumps are good

OpenEmux now reads each game's checksum and looks it up in the No-Intro and Redump lists, which ship
with the app and work offline. A recognized game gets its proper name, region and revision, and a
**verified-dump mark**. A bad or modified dump is told apart from a good one. The answer shows in
Game details and in a **Dump** column of the table view, smart playlists can filter by it, and
cover sync uses it to find the right cover. Checking runs in the background, once per file.
([issue 1211](https://github.com/guilhermefeitosa66/OpenEmux/issues/1211),
[issue 1272](https://github.com/guilhermefeitosa66/OpenEmux/issues/1272))

## Smart playlists

**New playlist** has a second choice, **New smart playlist…**: instead of a list of games, it holds
rules ("Favorites on the SNES", "Played in the last month", "Never played", "Verified dumps") and
keeps itself up to date as you play, rate and import. Edit the rules at any time, or turn a smart
playlist into an ordinary one.
([issue 1170](https://github.com/guilhermefeitosa66/OpenEmux/issues/1170))

## Your library, your way

- **Play status.** Mark a game Want to play, Playing, Beaten, Completed, Mastered or Dropped, and
  sort by it, from Game details, the right-click menu, the bulk editor or Big Picture.
  RetroAchievements awards suggest a status, and one you set yourself always wins. ([issue 1171](https://github.com/guilhermefeitosa66/OpenEmux/issues/1171))
- **Bring over what you had.** Import play time, favorites and ratings from RetroArch or ES-DE,
  with a preview first. Nothing you typed is overwritten.
  ([issue 1173](https://github.com/guilhermefeitosa66/OpenEmux/issues/1173))
- **Game info from several sources.** Game details can fill in a game from a list of sources, in
  the order you choose: an offline database of 23,000 games built from libretro-database (no
  account, no network), ScreenScraper and RetroAchievements. **Look Up** asks them all at once, and a tooltip names where
  each field came from. ([issue 1217](https://github.com/guilhermefeitosa66/OpenEmux/issues/1217))
- **Move files as you like.** A game moved or renamed in the file manager keeps its play time,
  favorite, rating, notes, collections, cheats and settings. OpenEmux recognizes it on the next
  scan. ([issue 1209](https://github.com/guilhermefeitosa66/OpenEmux/issues/1209))
- **Add to Steam.** Games, a selection, a whole console, a collection or OpenEmux itself can be
  added to Steam as shortcuts, for the Steam Deck's Game Mode. With your own SteamGridDB key, they
  get matching artwork. ([issue 1164](https://github.com/guilhermefeitosa66/OpenEmux/issues/1164))

## New ways into a game

- **ROM hacks and translations from patch files.** A `.ips`, `.bps`, `.ups` or `.xdelta` next to
  its game shows up as a game of its own and plays patched. The original ROM is never changed.
  ([issue 1169](https://github.com/guilhermefeitosa66/OpenEmux/issues/1169))
- **Cheat codes from libretro's database.** The Cheats dialog has **Find codes…**: pick the codes
  for your game (Game Genie, Action Replay, raw codes) instead of typing them.
  ([issue 1214](https://github.com/guilhermefeitosa66/OpenEmux/issues/1214))
- **Starting points.** Pin a save state as a named way into a game ("Final boss", "Bonus stage").
  Playing one starts there, and your own save is never touched.
  ([issue 1215](https://github.com/guilhermefeitosa66/OpenEmux/issues/1215))
- **Arcade sets play properly**: their controls, screen rotation and RetroAchievements work, and a
  set FinalBurn Neo refuses is explained, even when RetroArch closes at once.
  ([issue 1142](https://github.com/guilhermefeitosa66/OpenEmux/issues/1142))

## Looks

- **See-through cartridges.** The "Clear" shell is see-through now, with the console's own circuit
  board inside, like the real clear cartridges. Any color can be see-through too: the color picker
  has an **Opacity** slider.
  ([issue 1236](https://github.com/guilhermefeitosa66/OpenEmux/issues/1236))
- **Your own wallpaper.** Settings › System › Interface › **Wallpaper** puts a picture of your own
  behind the library, on any theme, with its own transparency.
  ([issue 1235](https://github.com/guilhermefeitosa66/OpenEmux/issues/1235))
- Leaving the built-in Light or Dark theme fades like every other theme instead of jumping
  ([issue 1234](https://github.com/guilhermefeitosa66/OpenEmux/issues/1234)).

## Saves

- **One memory card per Dreamcast game.** Each game gets its own card, so one game can no longer
  fill or damage another's saves. The saves already on the shared card carry over.
  ([issue 1213](https://github.com/guilhermefeitosa66/OpenEmux/issues/1213))
- **Share Nearby can send just the saves** (**Send Saves Nearby…**), and it never overwrites a
  save blindly. A received save is compared by content with the last one both computers agreed on;
  when both changed, you choose: Keep Mine, Take Theirs or Keep Both. A save that gets replaced goes
  into save history first, and Undo puts it back.
  ([issue 1222](https://github.com/guilhermefeitosa66/OpenEmux/issues/1222))

## Fixes

- **Switching consoles was slow again** in the normal layout. Going back to a console you already
  opened no longer reads its playlist again.
  ([issue 1282](https://github.com/guilhermefeitosa66/OpenEmux/issues/1282))
- **Game details showed the cover** when opened from the cartridge view. It shows the cartridge.
  ([issue 1275](https://github.com/guilhermefeitosa66/OpenEmux/issues/1275))
- **Achievements**: a signed-in user without the Web API key is told so in Game details, instead of
  the section disappearing. ([issue 1227](https://github.com/guilhermefeitosa66/OpenEmux/issues/1227))
- **GameCube**: an imported `IPL.bin` reaches Dolphin, so the boot animation plays.
  ([issue 1163](https://github.com/guilhermefeitosa66/OpenEmux/issues/1163))
- **Big Picture**: button icons keep their size next to their labels on large screens, and the
  console icons show their soft pixel grid again, in both layouts.
  ([issue 1259](https://github.com/guilhermefeitosa66/OpenEmux/issues/1259),
  [issue 1257](https://github.com/guilhermefeitosa66/OpenEmux/issues/1257))

## Android

- **Play together over the internet**, through libretro's relay, and **with the desktop app**: the
  phone runs the same check before the game starts.
  ([issue 1278](https://github.com/guilhermefeitosa66/OpenEmux/issues/1278),
  [issue 1285](https://github.com/guilhermefeitosa66/OpenEmux/issues/1285))
- **Verified dumps**: each game is checked against No-Intro and Redump, with the same mark as the
  desktop. ([issue 1279](https://github.com/guilhermefeitosa66/OpenEmux/issues/1279))
- **Game info from several sources**, with one Look Up that asks them all.
  ([issue 1280](https://github.com/guilhermefeitosa66/OpenEmux/issues/1280))
- **Starting points, cheat codes from libretro's database, your own wallpaper**, and the hint about
  the missing RetroAchievements Web API key.
  ([issue 1261](https://github.com/guilhermefeitosa66/OpenEmux/issues/1261))
- **Share nearby** sends saves alone and never overwrites a save blindly, and each Dreamcast game
  has its own memory card. ([issue 1260](https://github.com/guilhermefeitosa66/OpenEmux/issues/1260))
- The "Clear" cartridge is see-through.
  ([issue 1281](https://github.com/guilhermefeitosa66/OpenEmux/issues/1281))

## macOS (beta)

macOS is a **beta**, tested by the community: the maintainer has no Mac. Two disk images, each with RetroArch inside:

- **Apple Silicon** (M1 and later): `OpenEmux-1.28.0-macos-arm64.dmg`, macOS 15 Sequoia or newer.
- **Intel**: `OpenEmux-1.28.0-macos-x86_64.dmg`, macOS 15 Sequoia or newer. Nobody has tested this one yet.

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
themes, metadata and input profiles are all kept. Dreamcast saves on the shared memory card are
copied to each game's own card the first time the game starts, and the shared card stays where it
was.

- **Android**: install `OpenEmux-mobile-1.28.0.apk` over the app you have, including over a beta.
  Do not uninstall first: uninstalling an Android app deletes its data, games included.
- **Desktop**: install the new package over the old one.
- **Flatpak users**: `flatpak update` picks this up once the release is published to the OpenEmux
  Flatpak repository.
