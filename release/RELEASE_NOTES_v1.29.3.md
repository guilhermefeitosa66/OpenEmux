# OpenEmux 1.29.3

A small fix release: the checks OpenEmux makes online on its own now run at most once a week, and
none of them can hold the app back when a server says no.

(1.29.1 and 1.29.2 went to Android betas: this release installs over them.)

## Online checks at every start

Every time it opened, OpenEmux asked GitHub whether a newer version existed and whether the
optional cores had been rebuilt, and asked the libretro buildbot whether the installed emulators had
new builds. The Android app did the same. Someone who opens the app many times a day (or several
computers behind one internet connection) soon got "HTTP Error 429", GitHub's "too many requests".
That answer was already handled quietly, but every start asked again, and kept being refused.

Now each of those checks runs at most **once a week**, desktop and Android alike. OpenEmux records
when each one last ran, whether it worked or not, and in between shows what the last check found:
the update banner and the "updates available" offers stay, minus anything you have updated since.
When a server answers with a time to come back (`Retry-After`), OpenEmux waits until then, also for a
check you start yourself, which then says why it did not run. A check you start yourself still runs
whenever you ask, outside such a wait.

Nothing about the start depends on the network: with no connection, or with every server refusing,
the app opens the same way. On Android, an unexpected error in one of those checks can no longer
close the app.
([issue 1423](https://github.com/guilhermefeitosa66/OpenEmux/issues/1423))

## Android

The fix is in the Android app too. Install `OpenEmux-mobile-1.29.3.apk` over the app you have.

## macOS (beta)

macOS is a **beta**, tested by the community: the maintainer has no Mac. Two disk images, each with RetroArch inside:

- **Apple Silicon** (M1 and later): `OpenEmux-1.29.3-macos-arm64.dmg`, macOS 15 Sequoia or newer.
- **Intel**: `OpenEmux-1.29.3-macos-x86_64.dmg`, macOS 15 Sequoia or newer. Nobody has tested this one yet.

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
