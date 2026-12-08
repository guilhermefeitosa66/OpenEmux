# OpenEmux 1.27.1

A hotfix for the Android app. In 1.27.0, importing a **Dreamcast** or **Arcade** game made the app
close by itself, and it kept closing every time it was opened. 1.27.1 fixes that. The desktop app
is the same as in 1.27.0, only the version number changes.

`OpenEmux-mobile-1.27.1.apk` installs over 1.27.0, or over a beta, and keeps your library.

## Android

- **Dreamcast and Arcade games no longer close the app.** 1.27.0 shipped without the list of game
  titles that the cover search uses for these two consoles, and the missing file closed the app.
  Now a missing list just means no automatic cover for that console. Your games still show up and
  play.
- **An unexpected error no longer closes the app.** When something goes wrong, OpenEmux records the
  error in its log, shows what happened on the screen you were on, and takes you back to the
  library. If an error ever closes the app anyway, it is shown the next time you open it, details
  included.

If 1.27.0 keeps closing on your phone, install 1.27.1 over it. Do not uninstall first: your
games, saves and settings stay where they are.

## macOS (beta)

macOS is a **beta**, tested by the community: the maintainer has no Mac. Two disk images, each with RetroArch inside:

- **Apple Silicon** (M1 and later): `OpenEmux-1.27.1-macos-arm64.dmg`, macOS 15 Sequoia or newer.
- **Intel**: `OpenEmux-1.27.1-macos-x86_64.dmg`, macOS 15 Sequoia or newer. Nobody has tested this one yet.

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

Nothing to configure, nothing to migrate.

- **Android**: install `OpenEmux-mobile-1.27.1.apk` over the app you have, including over a beta. Do
  not uninstall first: uninstalling an Android app deletes its data, games included.
- **Desktop**: install the new package over the old one.
- **Flatpak users**: `flatpak update` picks this up once the release is published to the OpenEmux
  Flatpak repository.
