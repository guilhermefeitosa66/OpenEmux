# OpenEmux 1.28.7

A phone can now join a game together by scanning a QR code, PSP games get the system files
PPSSPP expects, the emulators you already have can be updated to their newest builds, and sending
games from a phone to a computer works again.

(The numbers 1.28.4 to 1.28.6 went to Android betas, so this release is 1.28.7.)

## Join a game together by scanning a QR code

When you host a game together, the host window now shows a **QR code** under the address and the
code, on the desktop, in Big Picture and in the Android app. Over the internet the QR carries the
invite once it is ready. On Android, the join page has **"Scan QR code"**: point the camera at
the host's screen and the address and code, or the invite, are filled in for you. You still press
Join. Typing works as before, and the camera is only asked for when you tap the button.
([issue 1354](https://github.com/guilhermefeitosa66/OpenEmux/issues/1354),
[issue 1355](https://github.com/guilhermefeitosa66/OpenEmux/issues/1355))

## PSP games get their system files

On the desktop, every PSP game started with "Core system files missing, expect bugs." PPSSPP
looks for a `PPSSPP/` folder of its own files (per-game compatibility fixes, the font and the
images of the PSP's dialogs), and nothing ever put it there. OpenEmux now downloads that pack from
the libretro buildbot with the other first-run downloads, or before the first PSP game, and places
it where the core looks. A folder you set up yourself is left alone. If the download fails, the
game still starts and OpenEmux says so.
([issue 1359](https://github.com/guilhermefeitosa66/OpenEmux/issues/1359))

## Update the emulators you already have

OpenEmux downloaded an emulator (a libretro core) only when it was missing, so an install never
got a newer build: PPSSPP 2.0, and every fix to the other cores, never reached it.

- **Desktop:** Preferences → System → **"Update cores"**, also in Big Picture settings. It
  compares each installed core with the buildbot's build and downloads only the ones that changed.
  A failed or cancelled update keeps the old core. After you update OpenEmux, the first start
  checks once and offers the update when there is one. Not in the Flatpak, where the cores belong
  to the RetroArch Flatpak.
  ([issue 1360](https://github.com/guilhermefeitosa66/OpenEmux/issues/1360))
- **Android:** Settings › General › **"Update emulators"** lists what has a newer build, with its
  size, and updates on "Update". After an app update the shelf says when emulator updates are
  available. Nothing is downloaded on its own.
  ([issue 1361](https://github.com/guilhermefeitosa66/OpenEmux/issues/1361))

A save state made with an older build of an emulator may not load in the new one. Save in the
game first if that matters to you.

## Sending games from a phone to a computer

Share nearby from the phone to a computer showed the computer in the list, but the offer never
appeared on it. A computer with Docker or virtual machine networks announced every one of its
addresses, including ones that exist only inside the computer, and the phone tried only the
first. The computer now announces only the addresses a phone can reach, and both apps try every
address of the other side, the ones on their own network first.
([issue 1365](https://github.com/guilhermefeitosa66/OpenEmux/issues/1365))

## Android

The Android app has the QR code, "Update emulators" and the Share nearby fix above. Install
`OpenEmux-mobile-1.28.7.apk` over the app you have. To send games to a computer, update the
computer to 1.28.7 too.

## macOS (beta)

macOS is a **beta**, tested by the community: the maintainer has no Mac. Two disk images, each with RetroArch inside:

- **Apple Silicon** (M1 and later): `OpenEmux-1.28.7-macos-arm64.dmg`, macOS 15 Sequoia or newer.
- **Intel**: `OpenEmux-1.28.7-macos-x86_64.dmg`, macOS 15 Sequoia or newer. Nobody has tested this one yet.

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
