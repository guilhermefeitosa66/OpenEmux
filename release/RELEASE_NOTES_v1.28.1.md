# OpenEmux 1.28.1

A small desktop release: the Steam artwork picker no longer leaves you staring at "Loading
images…", and a custom theme can be deleted from its own card. The Steam picker work came from
mtesseracttech, issue and pull request alike. Thank you!

## The Steam artwork picker shows what it is doing

"Steam Artwork for …" used to sit on "Loading images…" for tens of seconds, sometimes minutes,
then show all five slots at once. It was easy to think it had frozen. Now each slot loads on its
own:

- **A slot's images appear as soon as its list arrives**, with a placeholder for each picture until
  its thumbnail comes in. Thumbnails download several at a time, and one slow download no longer
  holds up the rest.
- **Every image SteamGridDB has, not only the first 12.** Scroll a strip to its end and the next
  ones load.
- **Problems are said, not hidden.** A thumbnail that failed shows "No preview" and can still be
  chosen. A slot whose list failed says so, with a Retry, and the other slots keep working.
- **Save is ready once every slot's list is in**, without waiting for the thumbnails.
- A hint under the game list says that each slot is a choice, and a long list of matching games
  scrolls on its own instead of pushing the images out of view.

([issue 1294](https://github.com/guilhermefeitosa66/OpenEmux/issues/1294), by mtesseracttech)

## Delete a custom theme from its card

A custom theme could only be deleted from the "⋮" menu of the Theme row, which acts on the theme
in use: to remove an old one you had to switch the whole app to it first. Now every card under
**Your Themes** (Settings → System) has a menu of its own (right-click, long-press, the Menu key
or Shift+F10) with Duplicate, Rename…, Export… and Delete… for that theme. Deleting the theme in
use goes back to System, as before.
([issue 1300](https://github.com/guilhermefeitosa66/OpenEmux/issues/1300))

## Android

Nothing changed on Android since 1.28.0. `OpenEmux-mobile-1.28.1.apk` is the same app with the new
version number, so installing it is optional.

## macOS (beta)

macOS is a **beta**, tested by the community: the maintainer has no Mac. Two disk images, each with RetroArch inside:

- **Apple Silicon** (M1 and later): `OpenEmux-1.28.1-macos-arm64.dmg`, macOS 15 Sequoia or newer.
- **Intel**: `OpenEmux-1.28.1-macos-x86_64.dmg`, macOS 15 Sequoia or newer. Nobody has tested this one yet.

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
- **Android**: if you install the APK, install it over the app you have. Do not uninstall first:
  uninstalling an Android app deletes its data, games included.
