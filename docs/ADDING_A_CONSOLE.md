# Adding a console

This is the step by step checklist for adding a console to OpenEmux. It covers both apps, the desktop one here and the Android one in [`openemux-android`](https://github.com/guilhermefeitosa66/openemux-android), because every console lives in both.

Each console so far (Dreamcast, Arcade, Nintendo 3DS, PlayStation 2) rediscovered the same list from the previous one. Copy the boxes below into the issue and tick them as you go.

The order matters. **Android goes first because it makes the art**: the frame, the console icon and the controller skin. The desktop takes that art from there and never designs its own version. The two parts are two pull requests, one per repository, and the desktop one starts after the Android one is merged.

A new console needs an issue first (see [`PRODUCT.md`](PRODUCT.md), "Contribution fit"). The Nintendo 3DS is the best example to read next to this list: issue 1392, commit `a7245d9e` here, and issue 1391 in `openemux-android`.

## 0. Decide, in the issue, before any code

- [ ] **Not a current console**: its generation is no longer sold and supported by its maker (see "Current consoles" in the non-goals of [`PRODUCT.md`](PRODUCT.md)).
- [ ] **ID**: short and uppercase, like `PS2` or `N3DS`. Android uses the same one as a Kotlin enum name, so it cannot start with a digit.
- [ ] **Display name**, the common one ("PlayStation 2"), and the folder names people use for it ("PS2", "PlayStation 2", "Sony PlayStation 2").
- [ ] **Core**: one libretro core from the RetroArch Buildbot, unless there is a reason for two. Check that it exists for Linux, Windows, macOS and Android arm64, and note its licence. It runs inside RetroArch as a separate program: no code from it is copied here.
- [ ] **Extensions**, from the core's `.info` file. Leave out generic ones that other programs use (`.elf`, `.img`, `.app`).
- [ ] **BIOS**: required, optional or none. The app only names the file or folder and says where it goes. Never ship one, link to one or explain how to get one, and never add keys.
- [ ] **Rules to carry over**: pick the closest console the app already has and go through every place that names its ID, in both repositories. Write in the issue which rules apply to the new console and which do not. Section 2 lists the desktop ones.

## 1. Android (`openemux-android`, branch `openemux-mobile`)

Paths are relative to `pkg/android/openemux/`.

- [ ] **Console entry** in `src/main/java/com/openemux/mobile/data/Console.kt`: extensions, artwork folder, frame, shelf color, aspect, core and ScreenScraper system. Put it **in its maker's group at its release position**: there the declaration order is the order of every list, and `ConsoleOrderTest.kt` pins it.
- [ ] **Shared extensions**: the lists in `Console.kt` that say which console comes first for `.iso`, `.chd`, `.bin` and the like.
- [ ] **BIOS**, if the core needs one: what is missing and where it goes.
- [ ] **Frame**, for a console drawn as a cartridge or a case: model it in `tools/render-cartridge-frames.py`, which writes the neutral one and the colors. "Clear" comes from `tools/make-clear-frames.py`. A picture of the real thing is a reference only and is never committed. No logo and no wordmark.
- [ ] **Console icon** `console_<id>.png`, drawn by a script of its own, `tools/gen-console-<id>.py`, in OpenEmu's style: seen from the front and a little above, soft shading, a 1 px translucent outline.
- [ ] **Controller skin** `<ID>.zip`, built by `tools/skins/build.py` (see `tools/skins/README.md`), with every layout the closest console has. In `phone-portrait` every control stays below the screen, because the desktop crops its drawing from there.
- [ ] **Skin colors**, from the colors the console was sold in, with plain names ("Blue", not "Midnight Blue"). The launch color is the default. The build writes `variants.json`.
- [ ] **Tests** like the closest console's, with synthetic files. Strings in all eight languages. Compose previews for the lookbook.

## 2. Desktop (this repository)

Paths starting with `core/` and `ui/` are under `src/openemux/`.

### The console

- [ ] **Entry in `SYSTEMS`** (`core/systems.py`): `id`, `display_name`, `aliases`, `extensions`, `thumbnail_system` (the libretro name, "Sony - PlayStation 2"), `runtime_core_candidates` (this is where the core is chosen) and `icon_name`.
- [ ] **Place in `CONSOLE_ORDER`** (same file): **in its maker's group at its release position**, home consoles first and then handhelds, never at the end. The makers go Nintendo, Sega, Sony, Arcade, NEC, SNK, Bandai, Atari, then the others. `SYSTEMS` is sorted by this list, so where the entry sits in `SYSTEMS` means nothing. Add the ID to `EXPECTED` in `tests/test_systems.py` (`CanonicalOrderTests`) too. Every list follows this order except a shelf the player rearranged, which keeps the player's.
- [ ] **Folder names in `FOLDER_ALIASES`** (same file): the names other frontends give the folder. Write them normalized, in lowercase with no spaces, dashes, underscores, dots or apostrophes: `playstation2`, not `playstation 2`. The entry's `aliases` are for ID strings and do not match folders. Leave out names that could be several consoles (`nintendo`, `sega`, `atari`).
- [ ] **Shared extensions**: if another console uses the same one, add the new ID to `_PREFERRED_BY_EXTENSION` in `core/rom_importer.py`, which says what the import offers first.
  - When the files say which console they are, read it instead of asking: the Wii and the GameCube share `.iso`, `.rvz`, `.wia` and `.ciso`, and `core/disc_header.py` reads the disc's magic word (through the RVZ/WIA, WBFS and CISO containers) so `rom_importer` sends each disc to its console (issue 1513). Only a file the header does not decide falls back to the preferred order.
- [ ] **Extensions only this console uses**: each needs a decision in `core/file_types.py`, registered or left out with the reason. A registered one also goes in the desktop entry, the MIME definitions and the metainfo in `packaging/common/`. `tests/test_file_types.py` checks all of them.
- [ ] **BIOS**: an entry in `CONSOLE_BIOS_REQUIREMENTS` (`core/bios_catalog.py`) with the file names the core looks for. File names only, no hashes. If there is no BIOS, add nothing.
  - A core that boots **any BIOS file in its folder**, whatever the name (pcsx2 reads `pcsx2/bios/`), takes an `any_in_folder` entry instead: the folder, and the names it is usually known by under `shown`. The import then keeps the player's file under its own name, so it needs a check that the file is a BIOS of that console: one function in `core/bios_folder.py`, registered in `CHECKS` (the PS2's looks for the "RESET" entry of the ROM directory). A file that fails it is refused as "Not a … BIOS". Such a folder is never copied into a save backup (`core/save_backup.py`).

### The rules carried over

Answer each question for the new console. "No" is a fine answer when it is written in the issue.

| Question | Where |
|---|---|
| Which buttons does it have? | `CONSOLE_GAMEPLAY_ACTIONS` in `core/input_actions.py`; without a row, the console gets every button |
| Does it have a left stick? A right one? | `ANALOG_STICK_CONSOLES` and `RIGHT_STICK_CONSOLES` in `core/input_actions.py`; without them the sticks cannot be mapped |
| Does its core read the analog stick itself? | `ANALOG_NATIVE_CONSOLES` in `core/input_profiles.py` |
| Is it too heavy for rewind? | `REWIND_HEAVY_SYSTEMS` in `core/retroarch_launcher.py` |
| Must a zipped game be extracted on import? | `EXTRACT_ON_IMPORT_SYSTEMS` in `core/archives.py` |
| Does it have a touch screen? | `NO_MARGIN_CONSOLES` in `core/overlay_bar.py`, so touches land where they should |
| Which shader does it start with? Does a bezel fit? | `HANDHELD_SHADER_CONSOLES` (a dot grid) or `NO_SHADER_CONSOLES` (none, for the LCD-era consoles) in `core/shaders.py`, Geom CRT otherwise; `BEZEL_CONSOLES` in `core/bezels.py` |
| Does the core take a controller type? | `CONSOLE_CONTROLLER_TYPES` in `core/input_profiles.py` (the core's device ids and names). A console whose right controller depends on the game, like the Wii, adds an "Automatic" first (`AUTOMATIC_CONTROLLER_CONSOLES`) and picks it at launch from a per-game table (`core/wii_controllers.py`, `data/wii/controllers.txt`, the Android app's). RetroArch reads a port's device from a remap file only, never from the launch's config, so a device that must reach the core goes through `core/port_remap.py`, as the Wii's does |
| Does the core read files of its own from the system folder? | A `SystemPack` in `core/system_packs.py`: the buildbot's `assets/system/<name>.zip`, downloaded with the cores (the Flatpak too) and placed at launch (PPSSPP's `PPSSPP/`, Dolphin's `dolphin-emu/`). Without it the core may refuse to start ("codehandler.bin missing!") |
| Does the core need options of its own? | `core/core_options.py` (`FIXED_OPTIONS` for a value every launch needs, like the PS2's OpenGL renderer) |
| Does the core need a hardware video driver? | `KNOWN_DRIVERS` in `core/hw_driver.py`, from `required_hw_api` in the core's `.info` |
| Does the core keep saves in a folder shared by every game? | `SHARED_SAVE_DIRS` in `core/save_history.py` |
| Does the core take cheats? | `NO_CHEAT_CONSOLES` in `core/cheats.py`, when it does not |
| Does RetroAchievements support it with this core? | `RA_CONSOLE_IDS` in `core/cheevos_hash.py`, when it does |
| Does "Play together" work with this core? | `ALLOWED_CORES` in `core/netplay.py`, when it does |
| Is it in the dump list that identifies games? | `UNLISTED_SYSTEMS` in `core/identity.py`, when it is not |
| Which system is it on ScreenScraper? | the table in `core/screenscraper.py` |
| What shape is its box art? | `CONSOLE_COVER_ASPECTS` in `ui/card_layout.py`, measured on real covers |

The input page builds its rows from these tables, so it needs no change of its own.

### Art, taken from Android

- [ ] **Frame**, if the console has one:
  1. Create `<ID>.svg` in `ui/assets/images/cartridges/` from the closest console's file. Set the `viewBox` and the green `label-clip` area to the size and window of the Android `CartFrame`.
  2. Copy it to one file per color: `<ID>-black.svg`, `<ID>-white.svg` and so on, the same colors as the other consoles. There is no `clear` file.
  3. Run `tools/import_cartridge_frames.py <ID>` (`--from <android checkout>/pkg/android/openemux/src/main/res/drawable-nodpi` when the Android checkout is not next to this one). It puts the Android art into those files, and stops if one is missing.
  4. Add the ID to `BASE_FRAMES` in `tools/gen_cartridge_colors.py` and to `BOARDS` in `tools/make_see_through_layers.py`, then run `tools/make_see_through_layers.py <ID>` for the "Clear" color.
  5. **A case whose window shows the box art**, not a label (Android's `CartFrame` with `.showingCover()`, like the PS2's DVD case): add the ID to `COVER_FRAME_CONSOLES` in `core/cartridge_render.py`. The card, Game details, the shell color dialog and Big Picture then draw the cover in the window and offer no label. Its board in `BOARDS` can be empty, since the cover hides it.

  The tools that draw (this one, `draw_console_icons.py`, `export_controller_art.py`) need Pillow; on a machine whose `python3` lacks it, run them with `/usr/bin/python3` and `PYTHONPATH=src`.
- [ ] **Icon**: name the file in `CONSOLE_ICON_FILES` (`ui/console_icons.py`). If OpenEmu has no icon for the console, port the Android drawing to `tools/draw_console_icons.py`, add it to `ICONS` there and run the tool. It only draws the consoles it has code for.
- [ ] **Controller on the input page**: `tools/export_controller_art.py <ID>` (`--android <checkout>` when it is elsewhere), which reads the Android skin and writes `ui/assets/controllers/<ID>/`. Add the ID to `EXPORTED` in `tests/test_controller_layouts.py`.
- [ ] **Credits**: a new icon goes in `ui/assets/icons/ATTRIBUTION.md` and `packaging/common/copyright`.

### Big Picture

- [ ] The console's card color and short name ("PS2") in `core/big_picture_shelf.py`, the same as in Android's `Console.kt`. The lists follow the canonical order on their own.

### Before the pull request

- [ ] **Tests** with 100% coverage of the new code. Game files are synthetic: a made-up name and a few bytes. `tests/test_n3ds.py` is a good model. A few tests count the consoles or the frames and need the new number.
- [ ] **Regression book** (`tests/regression/TESTBOOK.md`): scenarios for scanning a folder, launching a game, the missing BIOS message, the controller on the input page and the place in the lists.
- [ ] **Strings** in all eight files of `src/openemux/i18n/locales/`, if there is any new text.
- [ ] **Lookbook**: scenes in `tools/lookbook_scenes.py` for the frame, the icon and the controller (the PS2's are `desktop/cartridge-grid-ps2`, `desktop/prefs-input-ps2`, `desktop/prefs-bios-ps2` and `big-picture/home-ps2`; `_add_games` adds a console's made-up games for one scene), with the images from `make lookbook-shots ONLY='*<id>*'`, a line for each on `docs/design/desktop.md` or `big-picture.md`, and screenshots on the pull request.
- [ ] **Share protocol**: the ID in the console table of [`share-protocol.md`](share-protocol.md).

## 3. Around the apps

- [ ] **Artwork mirror** (`openemux-artwork`): add the console to `systems.json` and to the list in `.github/workflows/sync.yml`.
- [ ] **README, manual and AppStream description**: the maintainer adds the console when it is released.

## Never

- Never commit ROMs, BIOS files, keys, box art, logos or sounds of commercial games or consoles, not even in a test. The full rules are in [`CLAUDE.md`](../CLAUDE.md), "Never in the repository".
- Never copy code from a GPL core, from RetroArch or from the RetroArch code in the Android repository: this repository is MIT. The art and icon drawings OpenEmux made itself are fine.
- Never change the order a player gave their own shelf.
