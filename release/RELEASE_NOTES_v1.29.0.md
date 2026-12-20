# OpenEmux 1.29.0

The **Nintendo 3DS** arrives, on the desktop and on Android, played with the Azahar core. The
library now tells you when a console with games has no emulator, or when an emulator has a newer
build, and fixes it with one button. Nintendo DS games get a screen layout choice and a touch screen
that answers where you click. On Wayland, the game window has its title bar back.

The DS, achievements and core-error work in this release came from mtesseracttech, as issues and as
pull requests. Thank you!

`OpenEmux-mobile-1.29.0.apk` installs over 1.28.9, or over any beta, and keeps your library.

## Nintendo 3DS

OpenEmux plays 3DS games with the **Azahar** core, through RetroArch like every other console. Put
the games in a `3DS` (or `Nintendo 3DS`) folder: `.3ds`, `.cci`, `.cxi`, `.3dsx` and their
compressed `.z` versions are recognized. The mouse touches the bottom screen, and the four screen
layouts of the Nintendo DS (below) work here too. Azahar's emulated SD card is kept in save history
like a memory card.

Azahar opens **decrypted** dumps only. A file it cannot open is told apart from other failures:
"The core could not open this file. It needs a decrypted dump." Cheats, play together and
RetroAchievements are not offered for the 3DS.
([issue 1392](https://github.com/guilhermefeitosa66/OpenEmux/issues/1392))

## Missing emulators and core updates, where you are looking

A console with games but no emulator used to fail only when you pressed Play. Now a banner over the
library says so, with one button:

- on a console's page: "No core for *console* yet · **Download**", or "Newer builds of N cores are
  available · **Update**";
- on All Games, Favorites, Recently Played and collections: the same, for every console at once.

OpenEmux checks for core updates **at every start**, in the background and silently when offline,
instead of once per version. Big Picture shows the same offer, and A runs it. Flatpak installs and
the "updates off" setting see nothing.
([issue 1394](https://github.com/guilhermefeitosa66/OpenEmux/issues/1394))

## Nintendo DS: screen layout and touch

- **A click touches the screen where you click.** DeSmuME and melonDS used to move a crosshair of
  their own, and with the in-game bar showing, a touch landed above the pointer. Both are fixed.
- **Screen layout**: Top and bottom, Side by side, Top screen only or Bottom screen only, in
  Settings › Cores › Advanced and in Big Picture's console settings. These are the Android app's
  four layouts.
- **melonDS on new systems.** On glibc 2.41 and newer, the current melonDS core cannot load and the
  game closed at once with a loader error. The message now says "This core can't run on this system.
  Choose another core for this game or console."

([issue 1306](https://github.com/guilhermefeitosa66/OpenEmux/issues/1306),
[issue 1304](https://github.com/guilhermefeitosa66/OpenEmux/issues/1304), by mtesseracttech)

## Achievements

- **See All** lists your **newest unlocks first**, then the locked ones, the same order as the
  badges above it. A **Sort** menu offers Set Order and Rarest First, and each achievement says how
  rare it is ("4% of players", or "of hardcore players" in hardcore mode).
- The badges keep their 44 px size and rounded corners, so rows no longer grow.
- The progress bar sits above the list, not under the last row.

([issue 1380](https://github.com/guilhermefeitosa66/OpenEmux/issues/1380),
[issue 1379](https://github.com/guilhermefeitosa66/OpenEmux/issues/1379),
[issue 1381](https://github.com/guilhermefeitosa66/OpenEmux/issues/1381), by mtesseracttech)

## Fixes

- **No title bar on Wayland.** OpenEmux runs RetroArch on XWayland so the window manager draws the
  game window's title bar. Where the session's Wayland socket was `wayland-0`, RetroArch connected
  to it anyway and opened a native window with no title bar. It no longer does.
  ([issue 1398](https://github.com/guilhermefeitosa66/OpenEmux/issues/1398))
- **macOS**: the Intel `.dmg` is built from MacPorts.

## Android

- **Nintendo 3DS** on Azahar, with its own skin, cartridge frame and console icon.
  ([issue 1391](https://github.com/guilhermefeitosa66/OpenEmux/issues/1391))
- **Missing emulators and updates** are offered where the games are, and updates are checked at
  every start, like on the desktop.
  ([issue 1393](https://github.com/guilhermefeitosa66/OpenEmux/issues/1393))
- **On-screen sticks** follow your thumb past their well, so there is more room between walking and
  running, and an arrow next to the knob shows the direction.
  ([issue 1400](https://github.com/guilhermefeitosa66/OpenEmux/issues/1400))

## macOS (beta)

macOS is a **beta**, tested by the community: the maintainer has no Mac. Two disk images, each with RetroArch inside:

- **Apple Silicon** (M1 and later): `OpenEmux-1.29.0-macos-arm64.dmg`, macOS 15 Sequoia or newer.
- **Intel**: `OpenEmux-1.29.0-macos-x86_64.dmg`, macOS 15 Sequoia or newer. Nobody has tested this one yet.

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
themes, metadata and input profiles are all kept.

- **Android**: install `OpenEmux-mobile-1.29.0.apk` over the app you have, including over a beta.
  Do not uninstall first: uninstalling an Android app deletes its data, games included.
- **Desktop**: install the new package over the old one.
- **Flatpak users**: `flatpak update` picks this up once the release is published to the OpenEmux
  Flatpak repository.
