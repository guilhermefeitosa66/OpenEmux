# OpenEmux 1.28.3

Playing together between a computer and a phone works again, and a long list of save, launch and
library bugs is gone. Most of this release came from mtesseracttech, who reported ten issues and
sent the pull requests for them. Thank you!

(The number 1.28.2 went to an Android beta, so this release is 1.28.3.)

## Play together between a computer and a phone

A game together between the desktop app and the Android app did not last. The computer's
RetroArch crashed as soon as the phone connected, and a phone could never join over the internet.
All four directions now work on the same network (computer to phone, phone to computer, phone to
phone, computer to computer), and so do internet invites.

- **The computer's RetroArch no longer crashes when a phone joins.** The Android app's engine was
  built without netplay compression, and the desktop RetroArch crashed on the uncompressed data it
  sent. The Android engine now has it.
  ([issue 1341](https://github.com/guilhermefeitosa66/OpenEmux/issues/1341))
- **A phone can join a game over the internet.** The Android app's relay bridge listened on the
  IPv6 loopback while RetroArch connected over IPv4, so every internet join failed.
  ([issue 1342](https://github.com/guilhermefeitosa66/OpenEmux/issues/1342))
- **The host no longer waits forever.** When a joiner passed the check but its game never
  connected, the desktop host kept "Waiting for a player" with no end. It now stops and says so.
  ([issue 1344](https://github.com/guilhermefeitosa66/OpenEmux/issues/1344))
- **A RetroArch crash during a game together is reported.** The session used to end without a
  word. ([issue 1343](https://github.com/guilhermefeitosa66/OpenEmux/issues/1343))
- **One malformed message no longer stops the host.** Any odd line from anyone on the network
  stopped the host's check, and the real joiner got "Couldn't reach".
  ([issue 1314](https://github.com/guilhermefeitosa66/OpenEmux/issues/1314), by mtesseracttech)
- **The join dialog keeps its buttons.** After pasting an internet invite, Cancel and Join were cut
  off at the bottom. ([issue 1350](https://github.com/guilhermefeitosa66/OpenEmux/issues/1350))

## Your saves are safer

- **Importing a save backup with a damaged file no longer empties the save it replaces.** A damaged
  file fails on its own, and the rest of the backup comes in.
  ([issue 1309](https://github.com/guilhermefeitosa66/OpenEmux/issues/1309), by mtesseracttech)
- **Renaming a game no longer renames another game's battery save**, and sharing a game no longer
  sends another game's save, when one game's name starts with the other's.
  ([issue 1308](https://github.com/guilhermefeitosa66/OpenEmux/issues/1308), by mtesseracttech)
- **Dreamcast memory cards travel with their game.** Share Nearby can replace a card, a card kept
  with "Keep Mine" goes into save history under the right name, and a starting point carries every
  card beside the game.
  ([issue 1307](https://github.com/guilhermefeitosa66/OpenEmux/issues/1307), by mtesseracttech)

## Games start the way you asked

- **A starting point of a ROM hack plays the patched game**, not the raw patch file.
  ([issue 1315](https://github.com/guilhermefeitosa66/OpenEmux/issues/1315), by mtesseracttech)
- **"Start fresh" is kept** when an AppImage RetroArch can't mount and OpenEmux retries it unpacked.
  ([issue 1316](https://github.com/guilhermefeitosa66/OpenEmux/issues/1316), by mtesseracttech)
- **Core options you set in RetroArch are kept** when RetroArch keeps its config outside
  `~/.config/retroarch` (the RetroArch Flatpak, a custom `$XDG_CONFIG_HOME`), which affected every
  Dreamcast launch.
  ([issue 1317](https://github.com/guilhermefeitosa66/OpenEmux/issues/1317), by mtesseracttech)
- **A `.cue` or `.m3u` saved with a byte-order mark keeps its first track or disc**, so that track
  no longer shows up as a game of its own. Sheets in Windows-1252 are read too.
  ([issue 1318](https://github.com/guilhermefeitosa66/OpenEmux/issues/1318), by mtesseracttech)

## Two small additions

- **Game details → Artwork shows the Steam artwork a game has kept**: the banner with its logo, the
  wide capsule, the icon and the portrait, read from disk, with no network needed.
  ([issue 1298](https://github.com/guilhermefeitosa66/OpenEmux/issues/1298), by mtesseracttech)
- **The tip bar knows the newer features** (Big Picture, play together, starting points, Add to
  Steam and more), shows only tips that apply, goes through all of them before repeating, and a
  tip that names a place opens it. Its marker is now a light-bulb icon instead of an emoji.
  ([issue 1299](https://github.com/guilhermefeitosa66/OpenEmux/issues/1299), by mtesseracttech)

## Android

The Android app has the two play-together fixes above. Install `OpenEmux-mobile-1.28.3.apk` over
the app you have to play with a computer.

## macOS (beta)

macOS is a **beta**, tested by the community: the maintainer has no Mac. Two disk images, each with RetroArch inside:

- **Apple Silicon** (M1 and later): `OpenEmux-1.28.3-macos-arm64.dmg`, macOS 15 Sequoia or newer.
- **Intel**: `OpenEmux-1.28.3-macos-x86_64.dmg`, macOS 15 Sequoia or newer. Nobody has tested this one yet.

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

- **Desktop**: install the new package over the old one.
- **Flatpak users**: `flatpak update` picks this up once the release is published to the OpenEmux
  Flatpak repository.
- **Android**: install the APK over the app you have. Do not uninstall first: uninstalling an
  Android app deletes its data, games included.
