# OpenEmux 1.32.4

A new look out of the box and a Table that fits any window: OpenEmux gets an official theme of its
own, and the Table view scrolls sideways instead of pushing the window wider than the screen.

(1.32.3 went to an Android beta: this release installs over it.)

## The OpenEmux theme

The library now has a ready-made theme called **OpenEmux**, with the colours of the website: a deep
purple-black background, yellow highlights and violet buttons. It is in the theme list on the
desktop (Preferences and Big Picture) and on Android, first in the list, read-only like the other
ready-made themes.

It is the theme a **new install** starts with, on both platforms. If you already use OpenEmux, your
theme stays the one you have: an update never changes it. To try the new one, pick **OpenEmux** in
the theme list. If you had made a theme of your own called "OpenEmux", it is kept, renamed to
"OpenEmux (2)".
([issue 1597](https://github.com/guilhermefeitosa66/OpenEmux/issues/1597))

## The Table view fits a narrow window

In the Table view, with many columns on, the table asked the window for the width of every column.
Narrow the window below that and GTK cut off the right side: the header bar lost its buttons
(settings, view mode, search, and more), and the last columns were out of reach, with no way to
scroll to them. Now the table scrolls horizontally inside the window, with the column headers and
the rows moving together, and the header bar keeps every button at any width the other view modes
allow. When the columns fit, nothing changes.
([issue 1596](https://github.com/guilhermefeitosa66/OpenEmux/issues/1596))

## Android

The OpenEmux theme is in the Android app too, and a fresh install starts with it. Install
`OpenEmux-mobile-1.32.4.apk` over the app you have: your theme is kept.

## macOS (beta)

macOS is a **beta**, tested by the community: the maintainer has no Mac. Two disk images, each with RetroArch inside:

- **Apple Silicon** (M1 and later): `OpenEmux-1.32.4-macos-arm64.dmg`, macOS 15 Sequoia or newer.
- **Intel**: `OpenEmux-1.32.4-macos-x86_64.dmg`, macOS 15 Sequoia or newer. Nobody has tested this one yet.

The app is **not signed with an Apple Developer ID**. Drag OpenEmux to Applications, try to open it once, then go to **System Settings → Privacy & Security** and click **Open Anyway**. The RetroArch inside is OpenEmux's own build (RetroArch 1.22.2 with OpenEmux patches), signed the same way: if games do not start, look there for a message about RetroArch and click **Open Anyway** for it too.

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
themes, metadata, play sessions and input profiles are all kept, and so is the theme you picked.

- **Android**: install `OpenEmux-mobile-1.32.4.apk` over the app you have, including over a beta.
  Do not uninstall first: uninstalling an Android app deletes its data, games included.
- **Desktop**: install the new package over the old one.
- **Flatpak users**: `flatpak update` picks this up once the release is published to the OpenEmux
  Flatpak repository.
