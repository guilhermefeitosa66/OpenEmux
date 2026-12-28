# OpenEmux 1.31.0

The **Nintendo Wii** and the **Pokémon Mini** arrive on Android. Wii games get the controller each
of them expects, and you can switch it in game. The PlayStation 2 has a new icon, and a round of
fixes reported by mtesseracttech makes Big Picture, the library grid, backups and Share Nearby
behave as they should.

Thank you, mtesseracttech, for every bug in this release: each came with a clear report and most
with a diagnosis.

`OpenEmux-mobile-1.31.0.apk` installs over 1.30.0, or over any beta, and keeps your library.

## Nintendo Wii on Android

OpenEmux for Android plays Wii games with the **dolphin** core, the one GameCube games already use.
`.wbfs`, `.rvz`, `.wia`, `.ciso` and `.iso` are recognized, and a GameCube disc with one of the
shared extensions still lands in GameCube, told apart by the disc itself. The library has a Wii icon,
a keep case frame in every colour, and covers.
([issue 1511](https://github.com/guilhermefeitosa66/OpenEmux/issues/1511))

**The right controller for each game.** A Wii game can expect the remote held upright, held
sideways, with the Nunchuk, or a Classic Controller, and some refuse an accessory they do not use.
The new **Automatic** controller gives each game the one it expects, from the game itself: New
Super Mario Bros. Wii and Kirby get the sideways remote, most others the Wii Remote and Nunchuk.
The **Controller** key under the menu key (and in the pause sheet) pauses the game and lets you
pick another, with a picture of the on-screen layout and of how the real controller is held.
The choice is kept per game, and the on-screen controls change with it. Every button presses
the Wii button printed on it, and the D-pad points the way you press it in every mode, on the
screen and on a gamepad.
([issue 1519](https://github.com/guilhermefeitosa66/OpenEmux/issues/1519))

A fix inside the engine came with it: the controller type OpenEmux asks for is now actually given
to the core. Consoles that ask for a specific controller (the DualShock on PlayStation, the
six-button pad on Mega Drive with Genesis Plus GX, the Atari 5200 joystick) now get it.

## Pokémon Mini on Android

The Pokémon Mini plays on the **PokeMini** core, with its own BIOS built in: a `bios.min` is
optional, and `.min` games are recognized. It has a cartridge frame, an icon,
covers, and skins in blue, green, purple and dark.
([issue 1512](https://github.com/guilhermefeitosa66/OpenEmux/issues/1512))

## A PlayStation 2 that looks like one

The PlayStation 2 icon is now the slim console, on the desktop and on Android.
([issue 1515](https://github.com/guilhermefeitosa66/OpenEmux/issues/1515))

## Fixes

- **Big Picture's Recent page** listed games from A to Z and could be empty. It now shows the last
  played first.
  ([issue 1487](https://github.com/guilhermefeitosa66/OpenEmux/issues/1487))
- **Scrolling down "All"** jumped back up when a game was selected.
  ([issue 1494](https://github.com/guilhermefeitosa66/OpenEmux/issues/1494))
- **"All" flickered** without stopping when the mouse rested on a game after the window had been
  wider.
  ([issue 1495](https://github.com/guilhermefeitosa66/OpenEmux/issues/1495))
- **Play time was counted twice** when a backup from another device was restored and the two then
  used Share Nearby.
  ([issue 1485](https://github.com/guilhermefeitosa66/OpenEmux/issues/1485))
- **A damaged library backup** could stop OpenEmux from opening once restored. It now opens and
  reads the impossible values as empty.
  ([issue 1490](https://github.com/guilhermefeitosa66/OpenEmux/issues/1490))
- **One game with a badly encoded file name** stopped AI agents (the MCP server) from listing the
  library.
  ([issue 1489](https://github.com/guilhermefeitosa66/OpenEmux/issues/1489))
- **Windows**: the start-up log stopped at 2 MB, because the open crash log kept it from rolling
  over.
  ([issue 1488](https://github.com/guilhermefeitosa66/OpenEmux/issues/1488))
- **For contributors**: after `make run`, the installed app no longer opened from the
  application menu.
  ([issue 1506](https://github.com/guilhermefeitosa66/OpenEmux/issues/1506))

## macOS (beta)

macOS is a **beta**, tested by the community: the maintainer has no Mac. Two disk images, each with RetroArch inside:

- **Apple Silicon** (M1 and later): `OpenEmux-1.31.0-macos-arm64.dmg`, macOS 15 Sequoia or newer.
- **Intel**: `OpenEmux-1.31.0-macos-x86_64.dmg`, macOS 15 Sequoia or newer. Nobody has tested this one yet.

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
themes, metadata, play sessions and input profiles are all kept.

- **Android**: install `OpenEmux-mobile-1.31.0.apk` over the app you have, including over a beta.
  Do not uninstall first: uninstalling an Android app deletes its data, games included.
- **Desktop**: install the new package over the old one.
- **Flatpak users**: `flatpak update` picks this up once the release is published to the OpenEmux
  Flatpak repository.
