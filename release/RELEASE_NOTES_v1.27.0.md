# OpenEmux 1.27.0

The community release, and the first one for the **Mac**. OpenEmux now comes as a beta for macOS,
on Apple Silicon and Intel. Your save states and screenshots get pages of their own in the sidebar.
Five new ready-made themes arrive, and every theme fits any window and fades into the next one.
Original Game Boy games can play in color. A ROM opens from your file manager. And playing
together now starts from the game itself.

Most of this release came from mtesseracttech: issues, designs and, more and more, the pull
requests themselves. Themes, Game Boy colors, opening a ROM from the file manager, Save States and
Screenshots, the Accounts page, the System theme mode and the rewind fix are their work. Thank you!

`OpenEmux-mobile-1.27.0.apk` installs over 1.26.0, or over any beta, and keeps your library.

## macOS (beta)

macOS is a **beta**, tested by the community: the maintainer has no Mac. Two disk images, each with RetroArch inside:

- **Apple Silicon** (M1 and later): `OpenEmux-1.27.0-macos-arm64.dmg`, macOS 15 Sequoia or newer.
- **Intel**: `OpenEmux-1.27.0-macos-x86_64.dmg`, macOS 15 Sequoia or newer. Nobody has tested this one yet.

The app is **not signed with an Apple Developer ID**. Drag OpenEmux to Applications, try to open it once, then go to **System Settings → Privacy & Security** and click **Open Anyway**. If games do not start, look there for a message about RetroArch too.

Found a problem on your Mac? [Open an issue](https://github.com/guilhermefeitosa66/OpenEmux/issues/new) with your Mac model and macOS version.

The Mac build started with mtesseracttech's work in PR 1101
([issue 1110](https://github.com/guilhermefeitosa66/OpenEmux/issues/1110)).

## Save States and Screenshots

Two new pages in the sidebar list every save state and every screenshot you have, for every game,
in one place. Find the game you last saved, load a state, open a screenshot, or clean up old ones.
Screenshots taken in game (F8, or **Screenshot** in Big Picture's pause menu) now land in
OpenEmux's own folder, and a game's menu can show its states and screenshots in the file manager.
Screenshots taken before this release stay where RetroArch put them. By mtesseracttech
([issue 1133](https://github.com/guilhermefeitosa66/OpenEmux/issues/1133)).

## Themes

- **Five new ready-made themes**: Rosé Pine, Nord, Gruvbox, Solarized and Everforest, each with a
  light variant ([issue 1129](https://github.com/guilhermefeitosa66/OpenEmux/issues/1129)).
- **Pictures that fit any window.** A theme's background used to be one fixed picture, blurry and
  cropped on an ultrawide screen or a narrow window. It is now drawn at the window's real size, so
  it stays sharp and nothing is cut off. **Settings › System › Interface** can turn the picture off
  or make it fainter ([issue 1127](https://github.com/guilhermefeitosa66/OpenEmux/issues/1127)).
- **A smooth fade** from one theme to the next
  ([issue 1128](https://github.com/guilhermefeitosa66/OpenEmux/issues/1128)).
- **System mode picks two themes.** With Theme on System, choose one theme for light and one for
  dark, and OpenEmux follows your desktop as it switches
  ([issue 1117](https://github.com/guilhermefeitosa66/OpenEmux/issues/1117)).

All by mtesseracttech.

## Game Boy games in color

Original Game Boy games always played in green-gray. **Preferences › Core options › Game Boy ›
Colors** can now give them the palette a Game Boy Color or a Super Game Boy would, or pick the most
fitting one for each game. The default stays Off. By mtesseracttech
([issue 1134](https://github.com/guilhermefeitosa66/OpenEmux/issues/1134)).

## Open a ROM from the file manager

Double-click a ROM in Files or Dolphin, or use **Open With › OpenEmux**, and it goes into your
library with your usual import mode. The library opens with the game selected, and the message
that pops up has a **Play** button. A game already in the library is not copied again. By
mtesseracttech ([issue 1131](https://github.com/guilhermefeitosa66/OpenEmux/issues/1131)).

## Play together, from the game

**Play together** in a game's menu now asks whether you **host** or **join**, so both players start
from the same game. The join dialog remembers the last host's address, and the code is masked as
you type ([issue 1105](https://github.com/guilhermefeitosa66/OpenEmux/issues/1105)). Android works
the same way ([issue 1104](https://github.com/guilhermefeitosa66/OpenEmux/issues/1104)).

## Game details and Settings

- **Game Info describes the game**, with a ROM hack switch, a **Personal** tab for your rating and
  notes, clickable stars in Summary, and **Rename from metadata**. Designed with mtesseracttech
  ([issue 1086](https://github.com/guilhermefeitosa66/OpenEmux/issues/1086)).
- **The Artwork tab** gives the cover and the cartridge one layout, and you can **drop an image**
  onto either preview. Asked for by mtesseracttech
  ([issue 1097](https://github.com/guilhermefeitosa66/OpenEmux/issues/1097)).
- **Cartridge color swatches** are back in Game details, the Cartridge color menu is back in the
  Cartridge view, and **Edit** on a selection changes the shell color, shader, core and favorite of
  many games at once ([issue 1087](https://github.com/guilhermefeitosa66/OpenEmux/issues/1087)).
- **An Accounts page** in Settings for ScreenScraper and RetroAchievements, and every message that
  sends you to Settings names a place that exists. By mtesseracttech
  ([issue 1113](https://github.com/guilhermefeitosa66/OpenEmux/issues/1113)).

## Fixes

- **Restart was one stray key away.** The default key for "Restart game" moves from R, right next
  to the shoulder buttons, to **F10**. If you changed it yourself, your key is kept. Reported by
  mtesseracttech ([issue 1106](https://github.com/guilhermefeitosa66/OpenEmux/issues/1106)).
- **The rewind key did nothing.** RetroArch ships with rewind off, so W never rewound. It is now on,
  except on the heavy consoles (N64, PlayStation, Saturn, GameCube, PSP, DS) and under
  RetroAchievements hardcore. By mtesseracttech.
- **Blurry, oversized RetroArch popups and menu.** Achievement notifications and the in-game menu
  fell back to a bitmap font, because RetroArch's fonts and icons were never installed. They are now
  downloaded with the cores ([issue 1108](https://github.com/guilhermefeitosa66/OpenEmux/issues/1108)).
- **WebP covers showed blank** in the Artwork tab on newer GTK. Reported by mtesseracttech
  ([issue 1098](https://github.com/guilhermefeitosa66/OpenEmux/issues/1098)).
- **RetroAchievements login** now sends OpenEmux's version, as RetroAchievements asks. By
  mtesseracttech ([issue 1135](https://github.com/guilhermefeitosa66/OpenEmux/issues/1135)).
- ScreenScraper's account button no longer pushes its switch out of line in Settings › Artwork
  ([issue 1139](https://github.com/guilhermefeitosa66/OpenEmux/issues/1139)).

## Android

- **The desktop's recent improvements**: themes, the tabbed Game details, any cartridge color, the
  Accounts page, Save States and Screenshots, and the Dreamcast and Arcade consoles
  ([issue 1146](https://github.com/guilhermefeitosa66/OpenEmux/issues/1146)).
- **Play together** asks Host or Join, remembers the address and masks the code. Joining no longer
  stops at RetroArch's password prompt
  ([issue 1103](https://github.com/guilhermefeitosa66/OpenEmux/issues/1103)).
- **Achievement popups fit the screen**, and RetroArch's menu has its fonts and icons
  ([issue 1107](https://github.com/guilhermefeitosa66/OpenEmux/issues/1107)).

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
skins, themes, metadata and input profiles are all kept. The one change you may notice: if you never
changed the "Restart game" key, it is now F10 instead of R.

- **Android**: install `OpenEmux-mobile-1.27.0.apk` over the app you have, including over a beta. Do
  not uninstall first: uninstalling an Android app deletes its data, games included.
- **Desktop**: install the new package over the old one.
- **Flatpak users**: `flatpak update` picks this up once the release is published to the OpenEmux
  Flatpak repository.
