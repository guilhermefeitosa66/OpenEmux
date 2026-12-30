# Third-party artwork in this directory

Two sets of icons here are not OpenEmux's own work and are **not covered by
OpenEmux's MIT license**. Their terms are recorded below and travel with them in
every package, which is also what those terms require.

## `systems/` — console icons, from OpenEmu

Source: <https://github.com/OpenEmu/OpenEmu>, commit
`1d205104640d8410659d321809889cbfd06b99a9`.

Imported from `OpenEmu/SystemPlugins/*/Images.xcassets/*_library.imageset/*.png`,
renamed to `<system_plugin_slug>__<original_filename>.png` — for example
`systems/genesis__megadrive_library@2x.png`. Only the icons OpenEmux actually
displays are kept: one file (plus its `@2x` variant) per console in
`CONSOLE_ICON_FILES` (`ui/window.py`). Artwork for consoles OpenEmux does not
support, regional variants it does not use, and OpenEmu's own
`Other Assets/Unused console icons/` were removed in issue #233 — about 18 MB
that shipped in every package without ever being displayed. Re-import from the
commit above if a console is ever added.

One icon is not in OpenEmu: `gameboy_color__gbc_library.png` and its `@2x`.
OpenEmu draws the Game Boy Color with the Game Boy's icon, which left two rows
of the sidebar looking alike. These two files are that Game Boy icon
(`gameboy__gameboy_library*.png`) recoloured to the yellow Pokemon "Pikachu"
edition -- yellow body, blue screen bezel and buttons, a dark screen -- with
the outline, the shading and the drop shadow kept pixel for pixel. The `@2x`
file is the Android app's `console_gbc.png`, byte for byte, and the recolour is
`pkg/android/openemux/tools/gen-console-gbc.py` in `openemux-android`; the
16 px file is the same recolour applied to the 16 px Game Boy icon. They are a
derivative of OpenEmu's artwork and stay under the terms below.

One icon is OpenEmux's own drawing: `dreamcast__dreamcast_library.png` and its
`@2x` (issues 1141 and 1194). OpenEmu has no Dreamcast icon: its
`dc_library.png` is the same file as its arcade placeholder, so it was not
imported. These two are drawn in the same style by `tools/draw_console_icons.py`,
a port of `pkg/android/openemux/tools/gen-console-dc-arcade.py` in
`openemux-android`: the `@2x` file is the Android app's `console_dc.png` pixel
for pixel, and the 16 px file is the same drawing reduced. They fall under the
project's MIT terms, not the ones below.

Another is the Nintendo 3DS, `nintendo_3ds__n3ds_library.png` and its `@2x`
(issue 1392): OpenEmu has no 3DS icon. The same tool draws it, as a port of
`pkg/android/openemux/tools/gen-console-n3ds.py`, which OpenEmux wrote too: the
`@2x` file is the Android app's `console_n3ds.png` pixel for pixel, and the
16 px file is the same drawing reduced. No logo and no wordmark. MIT as well.

The PlayStation 2, `playstation_2__ps2_library.png` and its `@2x` (issues
1415 and 1515), is drawn the same way: OpenEmu has no PS2 icon. It is the slim
console lying flat, and it ports `pkg/android/openemux/tools/gen-console-ps2.py`,
which OpenEmux wrote; the `@2x` file is the Android app's `console_ps2.png`
pixel for pixel, and the 16 px file is the same drawing reduced with its
coloured detail placed again. No logo and no wordmark. MIT.

The Nintendo Wii, `nintendo_wii__wii_library.png`, and the Pokémon Mini,
`pokemon_mini__pokemini_library.png`, with their `@2x` (issue 1513), are drawn
the same way: OpenEmu has neither. The Wii stands on its stand with its disc
slot glowing; the Pokémon Mini is the blue handheld from the front. They port
`gen-console-wii.py` and `gen-console-pokemini.py` from the Android app, which
OpenEmux wrote; the `@2x` files are its `console_wii.png` and
`console_pokemini.png` pixel for pixel, and the 16 px files the same drawings
reduced. No logo and no wordmark. MIT.

The Arcade icon (issue 1142) is OpenEmu's own: `arcade__arcade_library.png` is
`OpenEmu/SystemPlugins/Arcade/Images.xcassets/arcade_library.imageset/arcade_library.png`
at the commit above, byte for byte. OpenEmu ships it at 16 px only, so its
`@2x` is drawn for OpenEmux by `tools/draw_arcade_icon.py`: the same cabinet
(olive side panels, blue screen, red joystick, yellow and green buttons, the
outline and the drop shadow) redrawn at 32 px, its side panels sampled from
the 16 px icon. It is a derivative of OpenEmu's artwork and stays under the
terms below.

### License

The OpenEmu repository ships no separate license file; every source file in it
carries the notice below, and this artwork is redistributed from that
repository under the same terms. Condition 2 is the reason this file exists:
a package is a binary distribution, and the notice has to travel with it.

```
Copyright (c) 2009-2023, OpenEmu Team

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:
    * Redistributions of source code must retain the above copyright
      notice, this list of conditions and the following disclaimer.
    * Redistributions in binary form must reproduce the above copyright
      notice, this list of conditions and the following disclaimer in the
      documentation and/or other materials provided with the distribution.
    * Neither the name of the OpenEmu Team nor the
      names of its contributors may be used to endorse or promote products
      derived from this software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY OpenEmu Team ''AS IS'' AND ANY
EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED
WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
DISCLAIMED. IN NO EVENT SHALL OpenEmu Team BE LIABLE FOR ANY
DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES
(INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES;
 LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND
ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
(INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS
 SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
```

OpenEmu credits the individual artists behind its *controller* illustrations in
[`ILLUSTRATIONS.md`](https://github.com/OpenEmu/OpenEmu/blob/master/ILLUSTRATIONS.md).
OpenEmux no longer ships any of those files.

## `symbolic/` — Adwaita symbolic icons, from GNOME

See [`symbolic/LICENSE`](symbolic/LICENSE): LGPL-3 or CC-BY-SA-3.0 US, at your
option. Bundled so the UI renders its symbolic icons on hosts whose icon theme
does not provide these names.

The exceptions are OpenEmux's own drawings, which fall under the MIT terms of
the section below:

- `symbolic/hicolor/scalable/actions/openemux-share-symbolic.svg`, Share
  nearby's three-node glyph (issue #611), the same one the Android app uses;
- `symbolic/hicolor/scalable/actions/openemux-sun-symbolic.svg`, the sun on
  the header's light/dark toggle (issue #676);
- `symbolic/hicolor/scalable/actions/openemux-trophy-symbolic.svg`, the trophy
  of RetroAchievements on the cards and in the game details (issue 1026);
- `symbolic/hicolor/scalable/actions/openemux-tip-symbolic.svg`, the light bulb
  before each tip in the tip bar (issue 1299);
- `symbolic/hicolor/scalable/actions/openemux-statistics-symbolic.svg`, the
  three bars of the Statistics page (issue 1458);
- `symbolic/hicolor/scalable/actions/openemux-bar-exit-symbolic.svg`,
  `openemux-bar-slow-symbolic.svg`, `openemux-bar-turbo-symbolic.svg`,
  `openemux-bar-save-symbolic.svg`, `openemux-bar-load-symbolic.svg` and
  `openemux-bar-layout-symbolic.svg`, the in-game bar's own glyphs
  (`scripts/build_overlay.py`) redrawn as symbolic icons for the quick
  controller setup (issue 1578).

`symbolic/hicolor/scalable/actions/openemux-moon-symbolic.svg`, the toggle's
moon, is not an exception: it is Adwaita's `weather-clear-night-symbolic`,
unchanged, under a name no icon theme ships, and stays under the Adwaita terms
above.

## Everything else under `ui/assets/`

OpenEmux's own work, under the project's MIT license (`LICENSE` at the
repository root).

---

`packaging/common/copyright`, installed as
`/usr/share/doc/openemux/copyright`, says the same thing in the machine-readable
DEP-5 format, and `tests/test_icon_assets.py` fails when a directory here has no
entry above.
