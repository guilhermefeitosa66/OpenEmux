# OpenEmux 1.26.0

The library release. Every game now has a home: one **Game details** window with tabs for its
summary, its information, its artwork and its file. Around it come game metadata and a Table view,
RetroAchievements progress right on the covers, cheats per game, **playing together** with a friend
on the same network, and an MCP server so AI agents can drive OpenEmux for you.

Much of this started with mtesseracttech, who asked for game metadata, PokeDaisy cores,
RetroAchievements in the library, and then laid out how Game details should be organized. Thank
you!

`OpenEmux-mobile-1.26.0.apk` installs over 1.25.0, or over any beta, and keeps your library.

## One Game details window, with tabs

A click on a game opens its details (Preferences › Interface chooses whether a click opens the
details or plays). Metadata, the cartridge label and the cartridge colour used to be scattered
across separate menu entries and dialogs. They now live in one window:

- **Summary**: the cover or a **3D box**, the title, console, year and region, your **rating**,
  play time, **Play**, save states, achievements (badges and progress bar) and this game's core,
  shader, cheats and collections.
- **Game Info**: title, genre, series, players, developer, publisher, release date and the rest.
- **ROM Hack**: base game, hack author and version, folded away when empty.
- **Artwork**: the cover and the cartridge, label and colour included, with a live preview.
- **File**: file name, size, CRC32 and MD5.
- **Notes**: your own notes.

A game can have a **display title** apart from its file name: the file is never renamed. Syncing
artwork or looking up information always asks before replacing something you picked yourself.
Designed with mtesseracttech
([issue 1082](https://github.com/guilhermefeitosa66/OpenEmux/issues/1082)).

## Game metadata and the Table view

- **Sixteen fields per game** (genre, series, players, version, region, languages, developer,
  publisher, release date, product code, ROM hack details, notes), saved in a plain file you can
  read. Search finds games by them too.
- **ScreenScraper lookup** fills the empty fields for you when ScreenScraper is set up, by checksum
  first and by name after.
- **Edit many games at once**: select several and change a field for all of them.
- **The List view is now Table**: pick the columns (an Art column with the cover or the cartridge
  included), sort by any of them, resize them, and read long lists with zebra-striped rows that
  follow your theme.

Asked for by mtesseracttech
([issue 1023](https://github.com/guilhermefeitosa66/OpenEmux/issues/1023)).

## RetroAchievements in the library

Signed in with your Web API key, every game shows a trophy pill with `unlocked/total` on its cover
and a thin progress bar once you unlock something. The Table view has an Achievements column, the
view menu can show only games with achievements or sort by progress, and Game details lists every
achievement with its badge. Signed out, nothing changes and nothing is requested. Asked for by
mtesseracttech ([issue 1026](https://github.com/guilhermefeitosa66/OpenEmux/issues/1026)).

## Play together on the same network

Two people with OpenEmux on the same network can play a two-player NES, Super Nintendo, Mega Drive
or Master System game together. The host right-clicks a game, **Play together**, and gets an
address and a one-time code. The other player opens **Join a game** from the main menu and types
them. OpenEmux checks that both have the same file and the same core before the game starts. The
session is private: no public lobby, no relay, one guest. On **Android** it works the same way, on
the same Wi-Fi ([issue 1075](https://github.com/guilhermefeitosa66/OpenEmux/issues/1075),
[issue 1076](https://github.com/guilhermefeitosa66/OpenEmux/issues/1076)).

## Cheats per game

Add codes to a game, turn them on or off, and they apply when the game starts. Android imports and
exports `.cht` files too ([issue 1042](https://github.com/guilhermefeitosa66/OpenEmux/issues/1042)).

## PokeDaisy cores

PokeDaisy's cores for Game Boy / Game Boy Color, Game Boy Advance and Nintendo DS are optional
choices in every core picker. They are downloaded only when you pick one, and checked against a
published SHA-256 before they are installed. Based on PokeDaisy by Lidor Itzhari. Asked for by
mtesseracttech ([issue 1025](https://github.com/guilhermefeitosa66/OpenEmux/issues/1025)).

## Let AI agents control OpenEmux

`openemux-mcp` is a Model Context Protocol server: Claude Code, Codex, Gemini CLI, Cursor, VS Code
and other agents can browse your library, set up themes and layouts, fix metadata and launch games.
It is **off** until you turn it on in Settings › AI Agents, which also shows each client's setup.
Every change shows up in the window with an "AI agent:" message, and anything that deletes needs an
explicit confirmation ([issue 1031](https://github.com/guilhermefeitosa66/OpenEmux/issues/1031)).

## Smaller changes

- **Zoom the library** with Ctrl + mouse wheel, or a pinch on a touchpad
  ([issue 1045](https://github.com/guilhermefeitosa66/OpenEmux/issues/1045)).
- **Reorder consoles and artwork providers** by dragging, with Alt+Up/Down or from a row menu
  ([issue 1048](https://github.com/guilhermefeitosa66/OpenEmux/issues/1048)).
- **Every theme has a preview card**, System, Light and Dark included, with your own themes under a
  separator. Themes also reach every screen added since 1.25.0
  ([issue 1060](https://github.com/guilhermefeitosa66/OpenEmux/issues/1060)).
- The header's buttons are ordered by use, and Bezels and Shaders have their own pages in
  Preferences › Video ([issue 1044](https://github.com/guilhermefeitosa66/OpenEmux/issues/1044),
  [issue 1046](https://github.com/guilhermefeitosa66/OpenEmux/issues/1046)).

## Fixes

- **Settings opened with a visible delay.** Its pages are now built when you open them
  ([issue 1047](https://github.com/guilhermefeitosa66/OpenEmux/issues/1047)).
- **Switching consoles was slow.** Pages already visited are kept, and new ones are built without
  freezing the window ([issue 1050](https://github.com/guilhermefeitosa66/OpenEmux/issues/1050)).
- **OpenEmux opened on Recently played** instead of the console you were in. It opens on your last
  view again ([issue 1049](https://github.com/guilhermefeitosa66/OpenEmux/issues/1049)).

## Android

- **Play together** on the same Wi-Fi, as above.
- **Game metadata**, a Metadata sheet and the **Table view**.
- **RetroAchievements progress** in the library and on the game's page.
- **Cheats per game**, with `.cht` import and export.
- **PokeDaisy cores**, per console and per game.

## Verify what you downloaded

Every release ships a **`SHA256SUMS`** file. Download it next to your artifact and run:

```bash
sha256sum -c SHA256SUMS --ignore-missing
```

`OK` means the file is exactly what was published. Anything else means it is corrupt or has been
tampered with. Don't run it.

## Upgrading

Nothing to configure, nothing to migrate. Settings, playlists, artwork, save states, BIOS files,
skins, themes and input profiles are all kept. Game metadata, ratings and display titles start empty
and are saved only once you add them.

- **Android**: install `OpenEmux-mobile-1.26.0.apk` over the app you have, including over a beta. Do
  not uninstall first: uninstalling an Android app deletes its data, games included.
- **Desktop**: install the new package over the old one.
- **Flatpak users**: `flatpak update` picks this up once the release is published to the OpenEmux
  Flatpak repository.
