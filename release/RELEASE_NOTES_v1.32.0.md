# OpenEmux 1.32.0

OpenEmux now ships **its own build of RetroArch** on every desktop platform, and that is what
makes most of this release possible. The in-game control bar no longer covers the game, DS and 3DS
games fit above it, the fullscreen toggle keeps your graphics settings, and what you change inside
RetroArch's menu is kept. The **Nintendo Wii** and the **Pokémon Mini** arrive on the desktop,
**Big Picture** is redesigned, and the 3D consoles get graphics settings per game.

Thank you, rcerrejon, for reporting that settings changed in RetroArch were lost.

`OpenEmux-mobile-1.32.0.apk` installs over 1.31.0, or over any beta, and keeps your library.

## Our own RetroArch, inside OpenEmux

Every desktop package now carries RetroArch 1.22.2 with a small set of OpenEmux patches: the
AppImage, `.deb`, `.rpm`, the AUR packages, Windows, macOS and the **Flatpak**. The Flatpak no longer
needs the Flathub RetroArch (`org.libretro.RetroArch`) and no longer starts it on the host: RetroArch
runs inside OpenEmux's own sandbox. The first start after the update copies what OpenEmux needs from
the old Flathub RetroArch (cores, system files, saves) once; the Flathub RetroArch itself is left as
it was, and you can remove it if nothing else uses it.

The patches are free software like the rest of RetroArch (GPLv3), in their own repository,
[openemux-retroarch](https://github.com/guilhermefeitosa66/openemux-retroarch), and they are being
offered upstream. OpenEmux still runs RetroArch as a separate program.
([issue 1556](https://github.com/guilhermefeitosa66/OpenEmux/issues/1556),
[1557](https://github.com/guilhermefeitosa66/OpenEmux/issues/1557),
[1558](https://github.com/guilhermefeitosa66/OpenEmux/issues/1558),
[1559](https://github.com/guilhermefeitosa66/OpenEmux/issues/1559),
[1560](https://github.com/guilhermefeitosa66/OpenEmux/issues/1560))

## The control bar no longer covers the game

The in-game control bar sat on top of the bottom of the picture. The game now sits above it, opaque
or semi-transparent, with a CRT shader or a bezel, and takes the whole height when you hide the bar
with the eye button. **DS and 3DS** games fit above the bar too, and touching the bottom screen
with the mouse still lands exactly where you click. Hiding or showing the bar no longer pops a
`Shader: "Controls hidden.slangp"` message.
([issue 1546](https://github.com/guilhermefeitosa66/OpenEmux/issues/1546),
[issue 1573](https://github.com/guilhermefeitosa66/OpenEmux/issues/1573))

**DS and 3DS screen layouts from the bar.** A new button switches the two screens while you play:
top above bottom, side by side, one screen only, or one large with the other small in the corner.
The choice is kept for the next time.
([issue 1574](https://github.com/guilhermefeitosa66/OpenEmux/issues/1574))

## What you change in RetroArch is kept

Settings changed in RetroArch's own menu (rewind, core options, overrides and the rest) were lost the
next time the game started, because OpenEmux wrote its configuration over them. They are now kept as
a layer of their own on top of OpenEmux's, per game. Game details shows a yellow **"Changed in
RetroArch"** badge next to Play when a game has such changes, with a **Discard changes** button
(it asks first) for when a tweak broke something or you just want the defaults back. On the
desktop, in Big Picture and on Android.
Reported by rcerrejon.
([issue 1567](https://github.com/guilhermefeitosa66/OpenEmux/issues/1567))

## Graphics settings for the 3D consoles

GameCube, Wii, DS, 3DS, Dreamcast, Saturn, PlayStation, PSP, PS2 and Nintendo 64 games get their own graphics
settings: internal resolution, texture filters and the graphics API, per game, with **Find the
best settings**, which picks the highest resolution that runs well on your machine. On the desktop
the fullscreen toggle (F, or the bar's button) keeps them: before, the picture went back to native
resolution. On Android too.
([issue 1530](https://github.com/guilhermefeitosa66/OpenEmux/issues/1530),
[issue 1531](https://github.com/guilhermefeitosa66/OpenEmux/issues/1531))

These consoles also start with **no shader** now (GameCube, Wii, 3DS, Dreamcast, PSP and PS2): a CRT
or LCD effect made little sense on their picture. Pick one in the console's settings if you liked
it.
([issue 1549](https://github.com/guilhermefeitosa66/OpenEmux/issues/1549),
[issue 1550](https://github.com/guilhermefeitosa66/OpenEmux/issues/1550))

## Nintendo Wii and Pokémon Mini on the desktop

The Wii plays on the **dolphin** core, with the controller each game expects (the same automatic
choice as on Android), its system files set up for you, and the D-pad pointing the way you press it.
Saving a state no longer freezes the game. The Pokémon Mini plays on **PokeMini**, with its BIOS
built in.
([issue 1513](https://github.com/guilhermefeitosa66/OpenEmux/issues/1513))

The controller type is now actually given to the core on the desktop as well: the DualShock on
PlayStation, the six-button pad on the Mega Drive and the rest.
([issue 1526](https://github.com/guilhermefeitosa66/OpenEmux/issues/1526))

## Big Picture, redesigned

Big Picture has tabs at the top (Library, Home, Collections), a Home page with what you played last,
a strip of consoles over the library, and the covers take the space the empty header used to.
Focus lifts the picture a little instead of drawing a border around it, and every console's cells
fit its covers. Game details open as a card over the library, and the pause menu is a side sheet
that leaves the game visible.
([issue 1527](https://github.com/guilhermefeitosa66/OpenEmux/issues/1527),
[1534](https://github.com/guilhermefeitosa66/OpenEmux/issues/1534),
[1535](https://github.com/guilhermefeitosa66/OpenEmux/issues/1535),
[1536](https://github.com/guilhermefeitosa66/OpenEmux/issues/1536))

## Quick controller setup

The controller button on a console's page opens a quick setup for that console: its controller
drawing, where you click a button and press the key or gamepad button for it (or **Map all**), and
under it the in-game bar's actions with the key and hotkey of each. **Advanced** opens the full
Input page. The console's menu in the sidebar opens it too. Arcade, Dreamcast and every Wii
controller now have their drawing.
([issue 1578](https://github.com/guilhermefeitosa66/OpenEmux/issues/1578),
[issue 1576](https://github.com/guilhermefeitosa66/OpenEmux/issues/1576))

## Smaller things

- **Table view**: subtle column dividers that follow the theme, and the Achievements column shows
  the trophy and a progress bar like the cards.
  ([issue 1543](https://github.com/guilhermefeitosa66/OpenEmux/issues/1543),
  [issue 1545](https://github.com/guilhermefeitosa66/OpenEmux/issues/1545))
- **Table view**: the **⋯** button opened its menu at the far start of the row, out of sight on a
  wide screen. It now opens at the button.
  ([issue 1575](https://github.com/guilhermefeitosa66/OpenEmux/issues/1575))
- **Selection bar**: every action has an icon, not only Share.
  ([issue 1568](https://github.com/guilhermefeitosa66/OpenEmux/issues/1568))
- **Preferences → Library**: Console Folders has its own page, with each console's icon.
  ([issue 1544](https://github.com/guilhermefeitosa66/OpenEmux/issues/1544))

## macOS (beta)

macOS is a **beta**, tested by the community: the maintainer has no Mac. Two disk images, each with RetroArch inside:

- **Apple Silicon** (M1 and later): `OpenEmux-1.32.0-macos-arm64.dmg`, macOS 15 Sequoia or newer.
- **Intel**: `OpenEmux-1.32.0-macos-x86_64.dmg`, macOS 15 Sequoia or newer. Nobody has tested this one yet.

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

Nothing to configure. Settings, playlists, artwork, save states, BIOS files, themes, metadata, play
sessions and input profiles are all kept. Your own `retroarch.cfg` is not rewritten.

- **Android**: install `OpenEmux-mobile-1.32.0.apk` over the app you have, including over a beta.
  Do not uninstall first: uninstalling an Android app deletes its data, games included.
- **Desktop**: install the new package over the old one.
- **Flatpak users**: `flatpak update` picks this up once the release is published to the OpenEmux
  Flatpak repository. The first start copies what OpenEmux needs from the Flathub RetroArch, once.
  After that the Flathub RetroArch is not used any more.
