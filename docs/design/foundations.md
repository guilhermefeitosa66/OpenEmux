# Foundations

The values every surface of OpenEmux draws with: color roles, spacing, radii, type, elevation, motion,
icons, writing, accessibility, breakpoints and text direction. Three surfaces share them: the desktop
app (GTK 4 and libadwaita, `src/openemux/ui/style.css`), Big Picture (the couch layout, a stylesheet
generated from one scale factor in `src/openemux/ui/bigpicture/theme.py`) and the Android app (Compose,
`openemux-android`). Every value below is read from the code as it is today; gaps are marked `F-NN`.

Android paths are written `android:<path>`, relative to
`openemux-android/pkg/android/openemux/src/main/` (so `android:java/com/openemux/mobile/ui/Theme.kt`).
Desktop paths are relative to the repository root.

## Contents

1. [Color roles](#1-color-roles)
2. [Spacing scale](#2-spacing-scale)
3. [Radii](#3-radii)
4. [Type scale](#4-type-scale)
5. [Elevation and shadows](#5-elevation-and-shadows)
6. [Motion](#6-motion)
7. [Iconography](#7-iconography)
8. [Writing](#8-writing)
9. [Accessibility](#9-accessibility)
10. [Adaptive breakpoints](#10-adaptive-breakpoints)
11. [Right-to-left readiness](#11-right-to-left-readiness)
12. [Gap index](#gap-index)

---

## 1. Color roles

The three surfaces start from different palettes on purpose: the desktop has no palette of its own
(Adwaita's named colors and the desktop's accent), while Big Picture copies the Android app's dark
palette so a player who uses both "sees one product" (`src/openemux/ui/bigpicture/theme.py`, module
docstring, issue 957).

| | Desktop | Big Picture | Android |
|---|---|---|---|
| Source | Adwaita named colors (`@accent_bg_color`...) | `DEFAULT_PALETTE`, `bigpicture/theme.py:175` | `object Oe`, `android:java/.../ui/Theme.kt:29` |
| Light / dark | Follows Adwaita (System, Light, Dark; `ui/theming.py`) | Always dark | Both, own values per mode (`Oe.pick(dark, light)`) |
| Accent | The desktop's accent (`@accent_bg_color`) | Purple `#7C3AED` (`theme.py:140`) | Purple `#7C3AED` (`FocusTones.Accent`, `Theme.kt:126`) |
| Custom themes | `.openemux-theme` (`docs/THEME_FORMAT.md`) | Mapped from the same theme (`palette_for`, `theme.py:336`) | Same file format (`OeToken`, `android:java/.../data/theme/ResolvedTheme.kt:6`) |

![The desktop library in the built-in dark theme; its light variant is beside it in the HTML lookbook (`make lookbook`), and in `theme-dark-light.light.webp`](img/foundations/theme-dark-light.webp)

### Adwaita named colors used in `style.css`

Counted in `src/openemux/ui/style.css` (741 lines):

| Named color | Uses | What for |
|---|---|---|
| `@accent_bg_color` | 30 | Hover and selected tints of cards (`alpha(..., 0.12–0.30)`), the focus ring (`.keynav-active ... outline`), drop-line markers (`.console-drop-above`), the selected-card outline, the achievements bar, the resume and "playing" badges, `.report-step`, the ready-theme current outline, the Steam art choice, the controller drawing's targets |
| `@accent_fg_color` | 5 | Ink on accent fills: `.artwork-check`, `.report-step`, `.resume-badge`, `.status-badge.status-playing`, `.achievements-pill.mastered` |
| `@accent_color` | 4 | Accent text and lines: `.artwork-drop-hover`, `.controller-drawing-caption.accent`, `.table-resize-handle:hover` |
| `@window_fg_color` | 4 | `.rom-title`, the `.hint-key` keycap fill and border, the `.log-scroll` border |
| `@window_bg_color` | 2 | `.artwork-missing-badge` disc, `.theme-fade-host` |
| `@view_fg_color` | 5 | Seeds `@row_alt_bg_color` (zebra rows, `style.css:20`) and `@table_divider_color` (the Table's column dividers); the dividers' high-contrast strength (`alpha(..., 0.45)` under `.high-contrast`) |
| `@card_bg_color`, `@card_shade_color` | 1, 2 | `.rom-cover-placeholder` gradient and border, `.rom-cover-backdrop` |
| `@headerbar_bg_color`, `@headerbar_shade_color` | 2, 2 | `.tip-bar` and `.log-panel` background and top border |
| `@warning_color`, `@warning_bg_color` | 2, 3 | `.artwork-missing-badge`, rating stars; `.bios-banner`, `.netplay-notice` |
| `@success_color` | 2 | `.log-live`, finished play-status badges |
| `@error_bg_color`, `@error_fg_color` | 1, 1 | `.log-badge` (the log's error count) |

The app defines two named colors of its own. `@define-color row_alt_bg_color alpha(@view_fg_color, 0.04)`
(`style.css:20`), so a theme can redefine it without a rule that would paint over hover and selection
(`APP_COLORS`, `ui/theme_css.py`). And `@define-color table_divider_color alpha(@view_fg_color, 0.10)`
(issue 1543), the Table's column dividers: no theme key, it follows every theme through its text
color (`text_primary` redefines `@view_fg_color`). Under high contrast the window carries
`.high-contrast` (from `Adw.StyleManager:high-contrast`; GTK 4.14 has no `prefers-contrast` query)
and the dividers go to `alpha(@view_fg_color, 0.45)`.

### Theme roles (custom themes)

A theme is a base (`light` or `dark`) plus the keys a person changed (`docs/THEME_FORMAT.md`, generated
from `THEME_KEYS` in `src/openemux/core/custom_themes.py`). On the desktop the colors override Adwaita's
named colors through one app-wide `Gtk.CssProvider` at `STYLE_PROVIDER_PRIORITY_APPLICATION + 1`
(`ui/theming.py:82`), written as both `@define-color` and CSS variables for libadwaita 1.6
(`ui/theme_css.py`, module docstring).

| Theme key | Desktop target (`theme_css.py:34` `NAMED_COLORS`, `:60` `APP_RULES`) | Big Picture role (`palette_for`) | Android token (`OeToken`) |
|---|---|---|---|
| `window_bg` | `window_bg_color` | not used | `BG` |
| `sidebar_bg` | `sidebar_bg_color`, `secondary_sidebar_bg_color` | `sheet` | `NAV_BG` |
| `headerbar_bg` | `headerbar_bg_color` | not used | not found in code |
| `library_bg` | `view_bg_color`, `.library-area` | `bg` | `LIBRARY_BG` |
| `row_alt_bg` | `@row_alt_bg_color` | not used | ignored (desktop only) |
| `card_bg` | `card_bg_color` | `surface` | `SURFACE` |
| `popover_bg` | `popover_bg_color`, `dialog_bg_color` | `surface2` | `SURFACE2` |
| `details_bg` | `.game-details-view` | not used | `DETAILS_BG` |
| `console_list_bg` | not used (Big Picture only, `BIG_PICTURE_KEYS`) | every shelf card | `CONSOLE_LIST` |
| `text_primary` | six `*_fg_color` names | `text` (floored to AA) | `TEXT` |
| `text_secondary` | `.dim-label, .dimmed, row .subtitle` (opaque) | `muted` (floored to AA) | `MUTED` |
| `sidebar_text_primary` / `_secondary` | `sidebar_fg_color` / sidebar dim labels | not used | `NAV_TEXT` |
| `accent` | `accent_color` | `accent_text` | `ACCENT_TEXT` |
| `accent_button_bg` / `_fg` | `accent_bg_color` / `accent_fg_color` | `accent`, focus tones / `on_accent` | `ACCENT` / `ON_ACCENT` |
| `selection_bg` | `.navigation-sidebar > row:selected` | not used | not found in code |
| `border_color` | `borders` (`--border-color`) | `border`, `divider` | `BORDER` |
| `icon_color` | `headerbar image, .table-columns image, .navigation-sidebar image` | not used | `ICON` |

**What a theme may change** beyond colors: corner radius, border width, shadow color and strength, icon
size and color, font scale, font family (desktop only), density, grid gap, card scale, sidebar width
(desktop only), and two background pictures (`SHAPE_KEYS`, `LAYOUT_KEYS`, `IMAGE_KEYS`,
`ui/theme_css.py:82`).

**What a theme may not change** (no key reaches it): Adwaita's `warning`, `error` and `success` colors;
the favorite gold; the black scrims and white glyphs over cover art; the controller drawing's ring;
Big Picture's per-console shelf colors (only replaced as a whole by `console_list_bg`); the game
background (`game_bg`, `#0B0B0E` on Big Picture and Android). On Android, `Oe.Star`, `Ok*`, `Warn*`,
`Danger*`, `GameBg` and `RowAlt` read no token (`Theme.kt:56–106`).

**Contrast floors.** The desktop theme editor warns below WCAG AA (4.5:1 text, 3:1 for `icon_color`;
`docs/THEME_FORMAT.md`). Big Picture enforces instead of warning: text and muted text are nudged to AA
on the background and surfaces, the star to 3:1, and the focus tones kept 1.6:1 from what they sit on
(`FOCUS_MIN_CONTRAST`, `TEXT_MIN_CONTRAST`, `ICON_MIN_CONTRAST`, `bigpicture/theme.py:207–212`). Android
keeps the same 1.6 floor for its focus fill (`ResolvedTheme.FOCUS_FLOOR`, `ResolvedTheme.kt:45`).

> **Gap F-01.** The theme format's "Light default / Dark default" columns are the desktop's values, but
> the table marks those keys "both". Android's own defaults differ: `corner_radius` 18 (desktop 12),
> `shadow_strength` 0 (desktop 0.35), `grid_gap` 16 (desktop 24), `*_image_dim` 0.5 (desktop 0.4), and a
> purple accent (`android:java/.../data/theme/ThemeKeys.kt:89–124`). **Recommended:** give
> `docs/THEME_FORMAT.md` per-platform default columns, or say the defaults shown are the desktop's.

### Hard-coded exceptions

`style.css` has **27 rules** with a literal color (comments stripped): 16 `black`, 11 `white`, 5
`rgba()`, 4 `#f6c90e`, 1 `#ffffff` and 7 hue stops. Each family, with its reason as the code states it:

| Exception | Where | Reason |
|---|---|---|
| Favorite gold `#f6c90e` | `.favorite-badge`, `.rom-menu-button.favorite-badge.favorite-on`/`:hover`, `.favorites-sidebar-icon`, `.rom-row ... favorite-on` (`style.css:199, 214, 269, 465`) | The favorite star's color |
| White glyphs | `.play-icon`, `.rom-menu-button`, `.status-badge` (and `.status-beaten`...), `.status-dropped` (`alpha(white, 0.8)`), `.achievements-pill` | Overlays "sit on whatever picture the game has, so they keep their own black and white" (`style.css:173–176`, issue 1060) |
| Black scrims `alpha(black, 0.45–0.75)` | `.play-overlay`, `.favorite-badge`, `.rom-menu-button` (+ `:hover`), `.status-badge`, `.achievements-pill`, `.achievements-bar trough` | Same: legibility on cover art |
| Drop shadows `rgba(0,0,0,…)` / `alpha(black, …)` | `.rom-cover`, `.rom-cover-placeholder`, `.artwork-check`, `.artwork-missing-badge`, `.welcome-image`, `.reorder-drag-icon`, the play icon's `-gtk-icon-shadow` | Shadows are black in any theme |
| Controller ring `alpha(black, 0.65)` + `alpha(white, 0.8)` | `button.controller-target` hover, focus, current, lit (`style.css:318–350`) | Must "read on every body, from the SNES's light grey to the Mega Drive's black" |
| `#ffffff` | `.share-qr` (`style.css:589`) | The QR code needs its white quiet zone in the dark theme |
| Hue gradient (`#ff0000` ... `#ff00ff`) | `.hue-slider trough` (`style.css:621`) | The slider's track is the hue circle |

Big Picture is all literal by design: 30 palette entries (`DEFAULT_PALETTE`) and 33 console shelf colors
(`SHELF_COLORS` plus `ALL_GAMES_COLOR` and `FALLBACK_COLOR`, `src/openemux/core/big_picture_shelf.py:17–60`).
Four more literals sit in rule bodies outside the palette: the shelf card's `#ffffff` text (twice) and
its eyebrow and count at `rgba(255, 255, 255, 0.72 / 0.78)` (`bigpicture/theme.py:750–778`); they read
on the dark shelf colors, and `console_list_rules` repaints them when a theme sets `console_list_bg`.

Android: besides the `Oe` palette, the UI has 73 `Color(0x…)` literals outside `Theme.kt` (most in the
skin editor and paint panel, `SkinEditor.kt` 18, `SkinPaintPanel.kt` 17; then `LibraryScreens.kt` 10,
`DetailScreen.kt` 8) and 37 `Color.White`, 12 `Color.Black`.

> **Gap F-02.** The favorite star has two golds: `#f6c90e` on the desktop (one value for light and dark)
> and `#F5C543` dark / `#B07A00` light on Android and Big Picture (`Oe.Star`, `Theme.kt:92`;
> `STAR`, `bigpicture/theme.py`). On the desktop's light theme the gold sits on light sidebar rows and
> Table rows unadjusted (`.favorites-sidebar-icon`, `.rom-row ... favorite-on`).
> **Recommended:** one star color per mode across surfaces, with a light-theme value on the desktop for
> the places the star is not on cover art.

> **Gap F-03.** On the desktop the rating stars use `@warning_color` while their comment says "like the
> favourite star" (`style.css:714–719`), and the favorite star is `#f6c90e`: two different yellows for
> stars in the same window. **Recommended:** pick one star color for both.

> **Gap F-04.** Android has no written rule for its hard-coded colors (73 literals outside `Theme.kt`,
> for example 10 in `LibraryScreens.kt`), where the desktop lists its few exceptions in this table.
> **Recommended:** an exceptions list for Android (skin art, cover overlays) and `Oe` roles for the rest.

### Android color scheme roles

The Material 3 scheme is only a carrier: `OpenEmuxMaterial` copies `darkColorScheme()` or
`lightColorScheme()` and overrides `primary = Oe.Accent`, `background = Oe.Bg`, `surface = Oe.Sheet`,
`onSurface` and `onBackground = Oe.Text` (`Theme.kt:322`). Screens paint from `Oe.*` directly:

| Role | Dark | Light |
|---|---|---|
| `Bg` | `#121216` | `#F6F5F9` |
| `Surface` / `Surface2` / `Sheet` | `#1C1C23` / `#24242C` / `#1A1A20` | `#FFFFFF` / `#EFEEF4` / `#FFFFFF` |
| `Border` / `Divider` | `#2B2B35` / `#2A2A33` | `#E2E0EA` / `#E7E5ED` |
| `Text` / `Muted` / `Faint` / `Chevron` | `#F3F3F6` / `#A3A3B2` / `#8C8C9A` / `#6E6E7C` | `#17171C` / `#5C5C6B` / `#6B6B7E` / `#8A8A9A` |
| `Accent` / `AccentBright` / `AccentText` | `#7C3AED` / `#8B5CF6` / `#B79CFF` | `#7C3AED` / `#7C3AED` / `#6D28D9` |
| `AccentSoft` / `AccentOnSoft` | `#3B2A6B` / `#D4C4FF` | `#E4D9FD` / `#5B21B6` |
| Focus: accent / selected | `#5B21B6` / `#4E3A8C` | `#5B21B6` / `#D3C2FB` |
| `Star` | `#F5C543` | `#B07A00` |
| `Ok` / `Warn` / `Danger` | `#7DD3A0` / `#F5B85A` / `#FF8A80` | `#1F9D57` / `#C77800` / `#C0302A` |
| `GameBg` | `#0B0B0E` | `#0B0B0E` |

Big Picture's `DEFAULT_PALETTE` equals the dark column for every shared role (checked entry by entry:
bg, surfaces, border, text family, accent family, focus tones, danger, star).

---

## 2. Spacing scale

| | Desktop `style.css` | Big Picture | Android |
|---|---|---|---|
| Unit | px | px × scale (base at 1080p) | dp |
| Base step | none; Adwaita containers first | `gap` 16 | none |
| Most used | 4, 6, 10 (see below) | `gap` and its fractions | 20, 10, 12, 8 |

**Desktop**, padding and margin values in `style.css` (each number counted once per occurrence,
comments stripped):

| Value | 0 | 2 | 4 | 5 | 6 | 8 | 10 | 12 | 14 |
|---|---|---|---|---|---|---|---|---|---|
| padding | 7 | 4 | 9 | 1 | 9 | 6 | 7 | 4 | 2 |
| margin | 2 | 1 | 2 | | 1 | | | | |

<!-- lookbook:scale spacing Desktop 2 4 5 6 8 10 12 14 -->

Theme density rescales five of them (`_shape_rules`, `ui/theme_css.py:148`): `.rom-card` 8, `.rom-row`
6×10, sidebar row 6 top and bottom, boxed-list row min-height 50, header bar min-height 47, each times
compact 0.85 / default 1 / comfortable 1.15 and `density_fine`.

**Big Picture** (`SIZES`, `bigpicture/theme.py:48`): every length is `SIZES[name] × scale`, rounded to a
whole px (`px()`). Spacing comes from `gap` 16 and its derivations in the stylesheet (`gap // 6`, `// 4`,
`// 3`, `// 2`, `+ 4`, `+ 6`, `* 2`), `row_padding` 24, `shelf_pad_x` 24, `shelf_gap` 20, `chip_icon_gap`
10, `focus_room` 32, and the TV safe area `safe_x` 96 / `safe_y` 54 (the page pads half of `safe_x` on
each side).

<!-- lookbook:scale spacing "Big Picture (1080p)" 4 5 10 16 20 24 32 -->

**Android**, dp values in `padding(...)`, `Arrangement.spacedBy(...)` and `Spacer(Modifier.height/width(...))`
across `android:java/com/openemux/mobile`:

| dp | 20 | 10 | 12 | 8 | 6 | 14 | 4 | 16 | 28 | 18 | 2 | 24 | 3 | 5 | 22 | 32 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| uses | 233 | 176 | 175 | 170 | 130 | 121 | 109 | 84 | 61 | 38 | 35 | 28 | 18 | 11 | 9 | 8 |

<!-- lookbook:scale spacing Android 2 4 6 8 10 12 14 16 20 24 28 32 -->

> **Gap F-05.** Desktop padding was documented as "mostly 4, 6, 8 and 12 px", but 10 px is as
> common as 8 (7 uses: `.rom-row`, `.context-menu-item`, `.log-notice`, `.log-view`, `.agent-setup-text`,
> `.netplay-notice`, `.log-panel`) and 14 and 5 also appear. No surface shares a step: the desktop's 4/6/8,
> Big Picture's 16-based fractions and Android's 20/10/12 are three scales. **Recommended:** document
> the steps actually in use (add 10) and, for new work, a shared 4-based step list per surface.

---

## 3. Radii

| | Desktop `style.css` | Big Picture (× scale) | Android (dp) |
|---|---|---|---|
| Cards | `.rom-card` 10, `.ready-theme-card` 12 | `radius` 18, shelf card `radius + 6` = 24 | 14, 12, 16 most used |
| Covers, small surfaces | 8 (11 uses: covers, rows, notices) | `radius_small` 12 | 10, 8 |
| Small controls | 5 (`.hint-key`), 6 (menu items, badges, QR) | `radius_small - 2`, `- 4`, `// 2` | 6, 4, 2 |
| Pills, discs | `999px` (6), `9999px` (1, `.controller-target.round`), `border-radius: 9px/13px` on fixed-size badges | `999px` (6 rules), `key_height // 2` | `CircleShape` (95), `RoundedCornerShape(999.dp)` (7), `RoundedCornerShape(50)` (3) |
| Themed | `corner_radius` → cards = value, buttons/entries/rows = half, covers = value − 4 (`theme_css.py`) | not themed | `.themed` multiplies by `corner_radius / 18` (`ActiveTheme.kt:84`, `ResolvedTheme.kt:114`) |

Desktop counts: 8 px ×11, 999px ×6, 6 px ×4, 10 px ×3, 12 px ×2, 0 ×2, 5, 9, 13 and 9999 px ×1 each.
Android `RoundedCornerShape` counts (themed and plain together): 14 dp 44, 16 dp 40, 12 dp 42, 10 dp 30,
18 dp 21, 8 dp 18, 20 dp 17, 6 dp 14, 24 dp 4.

<!-- lookbook:scale radius Desktop 5 6 8 10 12 -->
<!-- lookbook:scale radius "Big Picture (1080p)" 8 10 12 18 24 -->
<!-- lookbook:scale radius Android 6 8 10 12 14 16 18 20 24 -->

> **Gap F-06.** The desktop writes a pill radius two ways (`999px` six times, `9999px` once in
> `button.controller-target.round`). **Recommended:** one value (`999px`, the common one).

---

## 4. Type scale

| | Desktop | Big Picture (px at 1080p, × scale) | Android (sp) |
|---|---|---|---|
| Family | System font (a theme may set `font_family`) | System font (a theme may set one, `font_rule`) | Inter (body) and a bundled "Grotesk" (titles), `Theme.kt:137–150` |
| Largest | `title-1` | `page_title` 58 | `Display` 32 |
| Body | Adwaita default | `body` 22, `row_title` 24 | `Body` 15 |
| Smallest | `caption`; custom 0.8em | `rail_label` 15 | `Tag` 11 |
| User scaling | Theme `font_scale` 0.85–1.3 (`window { font-size: N% }`) | "Text size" 80–150 % step 10 × window height / 1080, clamped 0.6–2.2; theme `font_scale` up to 1.5 | System font scale × theme `font_scale` (`OpenEmuxTheme`, `Theme.kt`) |

**Desktop Adwaita classes** set with `add_css_class` in `src/openemux/ui/`: `dim-label` 50, `caption`
24, `heading` 14, `monospace` 7, `property` 6, `caption-heading` 1, `numeric` 1, `body` 1, `title-1`,
`title-2`, `title-4` 1 each (no `title-3`, no `large-title`).

**Desktop custom sizes** in `style.css`: `0.95rem` (`.rom-row .rom-title`), `0.85rem` (`.rom-title`),
`0.85em` (`.artwork-search-button`, `.log-view`), `0.9em` (`.log-notice`), `0.8em` (`.log-badge`,
`.achievements-pill`), `14px` (`.controller-drawing-caption`), `1.2em` (`label.rating-stars`), `1.5em`
(`row.netplay-code .subtitle`). Weights: 500, 700, `bold`.

**Big Picture** sizes (`SIZES`): `page_title` 58, `title` 40, `pane_title` 38, `dialog_heading` 36,
`crumb` 32, `shelf_name` 28, `osk_font` 26, `section_title` 26, `row_title` 24, `button` 24, `body` 22,
`hint` 22, `card_title` 22, `page_subtitle` 22, `chip` 22, `eyebrow` 20, `tile_name` 20, `status` 20,
`shelf_count` 19, `row_subtitle` 18, `hint_key` 18, `tile_count` 18, `shelf_eyebrow` 16, `rail_label` 15;
plus nine inline offsets (`title - 6`, `row_subtitle + 2`, `row_subtitle - 4`...). Weights 500, 600, 700.

<!-- lookbook:scale type "Big Picture (1080p)" 15 16 18 20 22 24 26 28 32 36 40 58 -->

**Android** `object Type` (`Theme.kt:154`):

| Style | Family, weight | Size / line | Uses |
|---|---|---|---|
| `Display` | Grotesk Bold | 32 / 34 | 23 |
| `Title` | Grotesk Bold | 24 / 28 | 67 |
| `Eyebrow` | Inter SemiBold, +1 letter-spacing, accent text | 13 | 6 |
| `Section` | Inter SemiBold | 15 | 54 |
| `SectionCaps` | Inter SemiBold, +1, muted | 13 | 16 |
| `Body` / `BodyMedium` | Inter Regular / Medium | 15 | 87 / 30 |
| `Small` | Inter Regular, muted | 13 / 18 | 285 |
| `Caption` | Inter Medium, muted | 12 | 52 |
| `Button` | Inter SemiBold, on-accent | 16 | 16 |
| `Tag` | Inter Bold, +0.4 | 11 | 18 |

<!-- lookbook:scale type Android 11 12 13 15 16 24 32 -->

`MaterialTheme.typography` is never read.

> **Gap F-07.** Custom desktop font sizes are meant to stay in the 0.8–0.95em band, but
> `style.css` also has `14px`, `1.2em` and `1.5em`, and mixes `rem` and `em` for the same kind of label.
> **Recommended:** list these three as exceptions (or move them to classes) and use one unit.

> **Gap F-08.** Android sets `fontSize = N.sp` inline 270 times (14 sp 57, 12 sp 47, 22 sp 41, 13 sp 41...),
> bypassing `Type` with sizes it does not define (14, 22, 17, 20). **Recommended:** add the sizes that
> recur as `Type` styles and use them.

> **Gap F-09.** Big Picture copies the Android palette "so a player who uses both sees one product"
> but not its type: it draws in the system font, Android in Inter and Grotesk. **Recommended:** decide
> whether Big Picture ships the two fonts; record the decision in `docs/BIG_PICTURE.md` either way.

---

## 5. Elevation and shadows

| | Desktop | Big Picture | Android |
|---|---|---|---|
| Model | Adwaita's own (cards, popovers, dialogs) plus a few drop shadows | Flat: `box-shadow: none` on nearly every rule | Flat: 4 `Modifier.shadow` calls |
| Themed | `shadow_color` + `shadow_strength` → `.card, .rom-cover { box-shadow: 0 (2 + 4s)px (4 + 12s)px color@s }` (`theme_css.py`) | no | `shadowStrength` scales 2 of the 4 (6 dp and 12 dp × strength) |

Desktop drop shadows in `style.css`:

| Element | Shadow |
|---|---|
| `.welcome-image` | `0 6px 18px rgba(0,0,0,0.35)` |
| `.rom-cover` | `0 4px 12px rgba(0,0,0,0.35)` |
| `.rom-cover-placeholder` | `0 4px 12px rgba(0,0,0,0.25)` |
| `.reorder-drag-icon` | `0 4px 14px alpha(black, 0.25)` |
| `.artwork-check` | `0 2px 10px rgba(0,0,0,0.5)` |
| `.artwork-missing-badge` | `0 1px 4px rgba(0,0,0,0.4)` |
| `.play-overlay.cartridge .play-icon` | `-gtk-icon-shadow: 0 1px 6px alpha(black,0.8), 0 0 2px alpha(black,0.6)` |
| `.rom-cartridge` | none: the outline's shadow is baked into the composited image (issue 903, `style.css:132–141`) |

Big Picture's focus draws no plate since issue 1534: a focused picture (a "Jump back in" tile, a grid
cover) casts `LIFT_SHADOW`, `0 8px 20px rgba(0,0,0,0.6)` × scale (a `drop-shadow` filter on a focused
cartridge, so it follows the outline), and with animations on scales up 1.06 or 1.08 (`bigpicture/theme.py`,
the focus block). Android: `shadow(24.dp, …)`
twice (one on a 14 dp rounded shape), and two themed shadows.

---

## 6. Motion

| What | Surface | Duration, easing | Where | Follows reduce-motion |
|---|---|---|---|---|
| Card hover lift and tint | Desktop | 150 ms `ease` (background, `translateY(-3px)`) | `.animated .rom-card`, `style.css:13` | Yes: `.animated` only while `gtk-enable-animations` (`window.py:3772`) |
| Achievements pill hides on hover | Desktop | 150 ms `ease-out` (opacity) | `.achievements-pill`, `style.css:516` | **No** (not under `.animated`) |
| Cover reveal after a sync | Desktop | 280 ms, `Adw.TimedAnimation` default easing | `rom_card.py:1839` | Yes (Adw animations honor the setting) |
| Theme crossfade | Desktop | 280 ms `EASE_OUT_CUBIC`, holds up to 500 ms for the background | `theme_crossfade.py:37, 136` | Yes: skipped when off (`animations_enabled`) |
| Welcome slideshow | Desktop | 400 ms `SLIDE_LEFT` | `welcome.py:60, 174` | Yes (GTK stack) |
| Log panel | Desktop | Revealer `SLIDE_UP`, GTK default duration | `log_panel.py:136` | Yes (GTK) |
| Page slide | Big Picture | `Adw.NavigationView` default | `bigpicture/shell.py:155, 216` | Yes: `set_animate_transitions` follows the setting |
| On-screen keyboard | Big Picture | Revealer `SLIDE_UP` | `bigpicture/shell.py:163` | Yes (GTK) |
| Pause menu pages | Big Picture | Stack `CROSSFADE` | `bigpicture/pause_menu.py:93` | Yes (GTK) |
| Theme fade | Android | 280 ms (`ThemeFade.FADE_MS`) | `ThemeFade.kt` | Yes: off when `ValueAnimator.areAnimatorsEnabled()` is false |
| Anchor card open / close | Android | 220 / 180 ms | `game/AnchorCard.kt:175` | not checked in app code |
| Library zoom | Android | 220 ms | `LibraryScreens.kt:1626` | not checked in app code |
| Game launch fade | Android | 150 ms | `AppNav.kt:204` | not checked in app code |
| Small fades | Android | `tween(120)`, `fadeIn(tween(160))` | various | not checked in app code |
| Sync spinner, shimmer | Android | 1000 ms / 1400 ms linear, infinite | `ArtworkSync.kt:292, 318` | not checked in app code |
| Name marquee | Android | 1500 ms pause | `GameName.kt` | Yes: off at animator scale 0 (`marqueeOn`) |

The theme crossfade is the same on desktop and Android (280 ms still fading out over the new theme),
by design (Android's issue 1146 names the desktop's).

> **Gap F-10.** The achievements pill's opacity transition is the one desktop CSS transition not gated by
> `.animated` (`style.css:516`), against the rule stated at `style.css:10–12`. **Recommended:** move it
> under `.animated`.

---

## 7. Iconography

| | Desktop | Big Picture | Android |
|---|---|---|---|
| Control icons | Symbolic (`*-symbolic`) from the icon theme, with 84 bundled fallbacks | Same symbolic icons | 40 stroke paths on a 24-unit grid in `object Icons` (`android:java/.../ui/Components.kt:113`), drawn by `Icon(path, color, size = 20.dp, stroke = 2f)` |
| Console icons | OpenEmu's art, 64 PNGs (1x and @2x) | Same art as pixel art at whole multiples (`pick_pixel_art`), with the soft pixel grid from 2 screen pixels per art pixel (`ConsolePixelArt`, issue 1257; the 16 px rows stay plain) | `console_<id>.png` in `res/drawable-nodpi` |
| Cartridges | 24 consoles × 13 SVGs (312) | Same | `cart_<console>_<color>.webp` in `res/drawable-nodpi` |
| Themed | `icon_scale` (16 px × scale), `icon_color` on header, Table header and sidebar icons | not themed | `iconScale` on every icon, `Oe.IconTint` on plain ones |
| Icon to label | the HIG's 16 px beside body text | Android's proportions × the scale (issue 1259): button icon = label × 18/16, row icon = title × 20/15, round button icon = button × 20/48; gaps label × 8/16 and title × 10/15 ([big-picture.md](big-picture.md#sizes-at-tv-distance), `ICON_RATIO_*` in `theme.py`) | `PrimaryButton`/`SecondaryButton` 18 dp on 16 sp, `ListRow` 20 dp on 15 sp, `RoundIconButton` 20 dp in 48 dp |

- **Bundled symbolic fallbacks**: `src/openemux/ui/assets/icons/symbolic/hicolor/scalable/actions/`
  (84 SVGs, Adwaita's, with their `LICENSE`), registered as an icon search path by `ui/icons.py`.
  `tests/test_icon_assets.py` checks both ways: every name the UI asks for ships, and nothing ships that
  the UI never shows. Example: [`go-next-symbolic.svg`](../../src/openemux/ui/assets/icons/symbolic/hicolor/scalable/actions/go-next-symbolic.svg).
- **Console icons**: `src/openemux/ui/assets/icons/systems/` (`CONSOLE_ICON_FILES`,
  `ui/console_icons.py:40`), credited in `ATTRIBUTION.md`. Example:
  [`supernes__snes_usa_library@2x.png`](../../src/openemux/ui/assets/icons/systems/supernes__snes_usa_library@2x.png).
  Playlists use `user-bookmarks-symbolic`, smart playlists `folder-saved-search-symbolic`
  (`console_icons.py:141`).
- **Cartridge frames**: `src/openemux/ui/assets/images/cartridges/<CONSOLE>[-<color>].svg`, the default
  plus the twelve plain colors (black, blue, clear, gold, green, orange, pink, purple, red, teal, white,
  yellow). Examples: [`SFC.svg`](../../src/openemux/ui/assets/images/cartridges/SFC.svg),
  [`SFC-red.svg`](../../src/openemux/ui/assets/images/cartridges/SFC-red.svg),
  [`GB-teal.svg`](../../src/openemux/ui/assets/images/cartridges/GB-teal.svg).
- **Android** has `androidx.compose.material:material-icons-core` in `build.gradle.kts:143`, but no
  file imports `androidx.compose.material.icons`; all icons are the custom paths.

> **Gap F-11.** Android declares `material-icons-core` and never uses it. **Recommended:** drop the
> dependency, or note why it stays.

---

## 8. Writing

### Strings and locales

| | Desktop and Big Picture | Android |
|---|---|---|
| Mechanism | `tr(locale, key, **kwargs)` (`src/openemux/i18n/__init__.py:195`); missing key falls back to English, then to the key | `stringResource(R.string.…)` (2035 `R.string.` references) |
| Catalogs | One Python module per locale, a flat `TRANSLATIONS` dict (`i18n/locales/*.py`), 2043 English keys | 17 `strings_<area>.xml` files under `res/values*` (1634 English strings) |
| Locales | en, de, ja, fr, zh_CN, pt_BR, es, ta (`SUPPORTED_LOCALES`) | default (en), de, es, fr, ja, pt-rBR, ta, zh-rCN |
| Completeness | `tests/test_i18n_completeness.py`: every locale has every key, none invented, same placeholders, nothing empty, product name untranslated, no bare `&`; `tests/test_i18n_coverage.py`: every English key reachable from the source | Counts match within one (de and ta 1633 vs 1634) |
| Placeholders | `str.format` named fields: `{count}`, `{name}` | Android format args |
| Plurals | `count == 1` picks a `.one` / `_one` key (21 `.one`, 3 `_one`), helper `plural(t, count, one, many)` in `core/share/display.py:135` | `<plurals>` (61 entries) |
| Hard-coded text | not checked | 9 literal `Text("…")`: product name, "BIOS", the theme preview's sample names |

> **Gap F-12.** The desktop picks singular by `count == 1` and has two key spellings for it (`.one` and
> `_one`), so a language whose plural rules differ (French uses the singular for 0) gets the wrong form,
> while Android uses real `<plurals>`. **Recommended:** a plural helper keyed by the locale's rules, one
> suffix convention.

### UI copy style

- **Case.** The rule is sentence case, converting Title Case when a change touches a label. About 100
  English desktop values still have two or more capitalized words (some are proper names, like theme
  names), for example `menu.shortcuts` "Keyboard Shortcuts", `prefs.group.console_order` "Console Order",
  `theme.custom.edit` "Edit Theme". Android has the same pattern ("Save States", "Share Nearby",
  "Cartridge Label").
- **Ellipsis.** 85 English desktop values end in "…"; 6 still end in "...": `status.scan.starting`,
  `status.covers.starting`, `input.capture.waiting`, `input.capture.waiting_gamepad`,
  `import.progress.starting`, `banner.stopping` (`i18n/locales/en.py:564–1131`). Android: 34 with "…",
  3 with "...".
- **Names.** Plain and literal (the product principle "plain, literal naming"): cartridge colors are black,
  white, red, blue, green, yellow, orange, purple, pink, teal, gold and clear on both platforms (the
  file names above).
- **Core names** (issue 1405). Wherever a core is listed or chosen (Preferences › Cores, game details,
  the right-click and sidebar "Core" menus, the shared settings of several games, a smart playlist's
  "Core" rule, Big Picture's Core rows and choosers, the splash and the pause menu), it is named by
  `CoreCatalog.label` / `label_for` (`src/openemux/core/cores.py`), never by `display_name` alone:
  the name, one space and the version, "melonDS v1.1". The version is the `.info` `display_version`
  with a lowercase "v" before a leading digit (never "vv"), cut with "…" past 20 characters; a
  placeholder such as "Git" or "SVN", or no version at all, leaves the name alone. "Automatic (…)" and
  "Console default (…)" name their core the same way. Toasts and logs keep the bare name.
- **Buttons** use verbs ("Import Theme…", "Remove Image", "Reset All"); the primary action carries
  `suggested-action` (31 uses), destroying ones `destructive-action` (3).

> **Gap F-13.** Both apps carry Title Case labels and "..." strings that the writing rules retire
> (listed above). The rule used to be stated only for the desktop; it now covers every surface ([LOOKBOOK.md](LOOKBOOK.md#the-rules), rule 8). **Recommended:** apply the same
> convert-when-touched rule to Android strings, and state it in Android's docs.

---

## 9. Accessibility

| | Desktop | Big Picture | Android |
|---|---|---|---|
| Without a pointer | Keyboard (GTK keynav) and gamepad routed into GTK focus (`ui/navigation.py`) | Gamepad first; the same navigator | Gamepad (`PadRouter.kt`; 36 `onKeyEvent`/`onPreviewKeyEvent` handlers app-wide) and touch |
| Focus indicator | 2 px `@accent_bg_color` outline, inset 2 px, only while `.keynav-active` is on the window (`style.css:116–125, 567–578`; toggled at `navigation.py:584–586`) | No ring: the item's background turns `focus_fill` (accent buttons `focus_accent`, selected items `focus_selected`), cards get a 9 px mat (`bigpicture/theme.py:1290–1340`) | Same fill model, `focusFill()` (`Theme.kt:111`) |
| Accessible names | 61 `Gtk.AccessibleProperty.LABEL` calls in 18 files, 3 `DESCRIPTION`, roles `IMG` ×4, `ALERT`, `LIST_ITEM`, state `SELECTED` | 3 tooltips in `bigpicture/` | 59 `contentDescription` (7 of them `null`), 93 `semantics {}` blocks, roles `Button` 74, `RadioButton` 17, `Tab` 11, `Checkbox` 5, `heading()` 6, `stateDescription` 4 |
| Tooltips | 94 `set_tooltip_text` / `tooltip_text=` | 3 | n/a |
| Contrast | Adwaita named colors; theme editor warns under AA | Enforced floors (section 1) | Theme focus floor 1.6 |

`Icon()` on Android has no description parameter (`Components.kt:221`): an icon-only control must get
its label from the parent's `semantics`.

> **Gap F-15.** Focus looks different by surface: a ring on the desktop (also when driven by a gamepad),
> a fill on Big Picture and Android (issue 951). Only the ring was documented before this lookbook, and the Big
> Picture widgets' docstring still speaks of "the window's `.keynav-active` ring"
> (`bigpicture/widgets.py:6`) while its rules set `outline: none`. **Recommended:** fix the docstring; the two
> focus models and where each applies are recorded in this section.

![The library grid with a card focused from the keyboard: the 2 px accent ring](img/foundations/focus-ring-desktop.webp)
![Big Picture's console cards with one focused: its background in the accent, no ring](img/foundations/focus-fill-big-picture.webp)

---

## 10. Adaptive breakpoints

| | Desktop | Big Picture | Android |
|---|---|---|---|
| Window minimum | 360 × 420 px (`window.py:209`) | Same window | System |
| Main breakpoint | `max-width: 550sp`: split view collapses, per-console buttons leave the header (`window.py:395`) | none: one layout, scaled | Width: Compact < 600 dp ≤ Medium < 840 dp ≤ Expanded; height: Compact < 480 dp ≤ Medium < 900 dp ≤ Expanded (`WindowLayout.kt:15–26`) |
| Other conditions | Dialogs: cartridge color `max-width: 500sp`, bulk metadata and game details `max-width: 720sp`, theme editor `max-width: 760sp`; game details then re-sets its condition to the tabs' measured width in px (`game_details.py:216`) | Scale = window height / 1080 × "Text size", clamped 0.6–2.2 (`scale_for`, `bigpicture/theme.py:237`) | `short` (height Compact), `wide`, `tablet` (smallest width ≥ 600 dp), fold postures (tabletop, book) |
| Sidebar | 260–360 px, 28 % (`DEFAULT_SIDEBAR_WIDTHS`, `window.py:162`); themed: from 200, 40 % | Rail `rail_width` 96 | Rail on short and roomy windows |

![The desktop on a 360 px wide screen: one pane, the console list behind the back button; the header and the second column are cut (Gap D-19)](img/foundations/narrow-360.webp)
![Big Picture at "Text size" 150 % on a 1600×900 window](img/foundations/big-picture-text-150.webp)

---

## 11. Right-to-left readiness

- **Locales**: all eight shipped on both platforms are left-to-right.
- **Desktop**: no code reads or sets the text direction (`get_direction`/`TextDirection` not found);
  GTK mirrors boxes by itself. Icons that point (`go-next-symbolic` 22 uses, `media-playback-start` 8,
  `media-seek-forward`/`backward`, `edit-undo` 8) need `-rtl` variants in a right-to-left locale; the 84
  bundled fallbacks have none.
- **Big Picture**: same as the desktop (same window, same icons).
- **Android**: no `android:supportsRtl` in `android:AndroidManifest.xml` (so the app is not mirrored);
  one place reads `LocalLayoutDirection` (`LibraryScreens.kt:1897`); the path icons `Back`, `Chevron`,
  `Play`, `FastForward`, `Load` are drawn as written, never mirrored.

> **Gap F-17.** Neither app is ready for a right-to-left language: no `-rtl` fallbacks on the desktop,
> no `supportsRtl` and no mirroring of directional path icons on Android. **Recommended:** before a
> right-to-left locale is accepted, add `-rtl` fallbacks for the directional icons, set `supportsRtl`,
> and mirror directional paths under `LayoutDirection.Rtl`.

---

## Gap index

| ID | Title |
|---|---|
| F-01 | Theme format defaults are the desktop's; Android's differ |
| F-02 | Two favorite golds across surfaces; desktop gold not adapted to light |
| F-03 | Desktop rating stars (`@warning_color`) and favorite star (`#f6c90e`) differ |
| F-04 | No written rule for Android's hard-coded colors |
| F-05 | Desktop spacing uses 10 px as often as 8; three unrelated scales |
| F-06 | Pill radius written as `999px` and `9999px` |
| F-07 | Desktop custom font sizes outside the documented 0.8–0.95em; rem and em mixed |
| F-08 | Android bypasses `Type` with 270 inline font sizes |
| F-09 | Big Picture takes Android's palette but not its fonts |
| F-10 | Achievements pill transition ignores reduce-motion |
| F-11 | Unused `material-icons-core` dependency on Android |
| F-12 | Desktop plurals by `count == 1`, two key suffixes |
| F-13 | Title Case and "..." remain on both apps; rule only stated for desktop |
| F-15 | Ring vs fill focus models undocumented; stale Big Picture docstring |
| F-17 | Not ready for right-to-left on either app |
