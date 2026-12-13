# OpenEmux 1.28.9

Two fixes: an emulator you have just updated is no longer offered again every time, and an arcade
game that cannot run no longer leaves you stuck in RetroArch's menu.

(1.28.8 went to an Android beta, and the beta with these two fixes was already numbered 1.28.9:
this release installs over it.)

## An updated emulator was offered again and again

After updating an emulator in "Update emulators" (Android) or "Update cores" (desktop), the same
emulator, with the same size, was offered again on the next check, forever. Both apps compare the
installed emulator with the libretro buildbot's list of builds, and that list can describe a file
other than the one the buildbot actually serves: today PPSSPP's line in the Android arm64 list does
not match its download, so the check never agreed with what had just been installed. OpenEmux now
remembers which build of the list each emulator was updated to and treats it as current until the
buildbot publishes a newer one. The desktop had the same weakness, even though no core triggers it
there today.
([issue 1370](https://github.com/guilhermefeitosa66/OpenEmux/issues/1370))

On Android, PPSSPP may still be offered one last time after you install this version, since the
update you already made has no record yet. After that it stays quiet.

## An arcade game that cannot run left you in RetroArch's menu

FinalBurn Neo shows its own error screen when an arcade ROM set is incomplete, for example a clone
set without its parent. Pressing Start on that screen made the core ask to stop, and RetroArch then
opened its own "No Core" main menu. On Android there was no way back to OpenEmux, not even with
Back: the only way out was to close the app. On the desktop, the game window turned into that menu
while OpenEmux still showed the game as running.

Now the game simply ends and you are back in OpenEmux, which says what was wrong with the set
("Its ROM set does not match FinalBurn Neo. Missing: wof.zip"). The RetroArch menu you open on
purpose from the pause menu works as before. OpenEmux does not supply missing ROM files: those are
yours to add.
([issue 1372](https://github.com/guilhermefeitosa66/OpenEmux/issues/1372))

## Android

Both fixes are in the Android app. Install `OpenEmux-mobile-1.28.9.apk` over the app you have.

## macOS (beta)

macOS is a **beta**, tested by the community: the maintainer has no Mac. Two disk images, each with RetroArch inside:

- **Apple Silicon** (M1 and later): `OpenEmux-1.28.9-macos-arm64.dmg`, macOS 15 Sequoia or newer.
- **Intel**: `OpenEmux-1.28.9-macos-x86_64.dmg`, macOS 15 Sequoia or newer. Nobody has tested this one yet.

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
