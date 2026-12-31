# OpenEmux 1.32.2

A small fix release: OpenEmux tells you about a new version again as soon as it opens, and the
DS/3DS screen layout button now works with more emulators.

(1.32.1 went to an Android beta: this release installs over it.)

## A new version shows up at the next start

Since 1.29.3, the check for a new OpenEmux version ran at most once a week, like the core checks.
Someone who opened the app the day before a release could go almost a week without hearing about
it. Now the new-version check runs at every start again, desktop and Android alike. It stays cheap:
OpenEmux asks GitHub whether the answer changed since the last time, and an unchanged answer does
not count against GitHub's limit. When GitHub asks it to wait (`Retry-After`, or its hourly quota
spent), it still waits. The checks for new core builds stay weekly.
([issue 1585](https://github.com/guilhermefeitosa66/OpenEmux/issues/1585))

## The screen layout button with more DS and 3DS emulators

The in-game bar's button that switches which DS/3DS screen you see, new in 1.32.0, only appeared
with the default emulators (DeSmuME, melonDS and Azahar). With Citra, melonDS DS, NooDS,
DeSmuME 2015 or Citra 2018 picked for the console, the bar showed no button. It is there now for
all of them. The few emulators that cannot change their layout while a game runs keep the plain
bar, and a test checks every DS and 3DS emulator OpenEmux can list, so a new one cannot be
forgotten.
([issue 1574](https://github.com/guilhermefeitosa66/OpenEmux/issues/1574),
[issue 1587](https://github.com/guilhermefeitosa66/OpenEmux/issues/1587))

## Documentation

- The website manual was out of date and is gone; the README and the docs no longer point at it.
  ([issue 1589](https://github.com/guilhermefeitosa66/OpenEmux/issues/1589))
- `docs/PRODUCT.md` now says which consoles are out of scope: those whose generation is still sold
  and supported by its maker (PS4/PS5, Switch, Xbox). For now the scope ends at the PS2 and PSP, the
  Wii and the handhelds up to the 3DS.
  ([issue 1592](https://github.com/guilhermefeitosa66/OpenEmux/issues/1592))

## Android

The new-version check fix is in the Android app too. Install `OpenEmux-mobile-1.32.2.apk` over the
app you have.

## macOS (beta)

macOS is a **beta**, tested by the community: the maintainer has no Mac. Two disk images, each with RetroArch inside:

- **Apple Silicon** (M1 and later): `OpenEmux-1.32.2-macos-arm64.dmg`, macOS 15 Sequoia or newer.
- **Intel**: `OpenEmux-1.32.2-macos-x86_64.dmg`, macOS 15 Sequoia or newer. Nobody has tested this one yet.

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
themes, metadata, play sessions and input profiles are all kept.

- **Android**: install `OpenEmux-mobile-1.32.2.apk` over the app you have, including over a beta.
  Do not uninstall first: uninstalling an Android app deletes its data, games included.
- **Desktop**: install the new package over the old one.
- **Flatpak users**: `flatpak update` picks this up once the release is published to the OpenEmux
  Flatpak repository.
