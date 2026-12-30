# Android app

The Android app is a RetroArch fork whose frontend is written in Kotlin with Jetpack Compose, in the `openemux-android` repository.
It has its own design system: a fixed violet accent, Inter and Space Grotesk, and its own color tokens (`Oe`) in place of Material's.
Every screen works by touch and by gamepad; a connected controller switches on the "gamepad layout" (larger targets, a focus fill, a hint bar).
The layout follows the window, not the device: a bottom tab bar on a phone, a rail on a phone held sideways or a tablet, list | detail splits on wide windows, and a tabletop split on a half-open foldable.
Paths below are relative to `openemux-android/pkg/android/openemux/src/main/java/com/openemux/mobile/` unless they start with `res/` (then `.../src/main/res/`).

## Contents

1. [Theme](#theme): colors, light and dark, user themes, typography, shapes, icons
2. [App structure and navigation](#app-structure-and-navigation): routes, tab bar, rail, back
3. [Window sizes, landscape, tablets and foldables](#window-sizes-landscape-tablets-and-foldables)
4. [Base components](#base-components): buttons, cards, rows, fields, chips, tags
5. [Library](#library): shelf, games page, tiles, cartridges and covers, selection, search
6. [Game details](#game-details)
7. [Recent](#recent)
8. [Import](#import)
9. [Settings](#settings)
10. [Share nearby](#share-nearby)
11. [Play together (netplay)](#play-together-netplay)
12. [In-game pause sheet](#in-game-pause-sheet)
13. [On-screen controls](#on-screen-controls): analog sticks
14. [Sheets, dialogs, toasts and banners](#sheets-dialogs-toasts-and-banners)
15. [Empty, loading and error states](#empty-loading-and-error-states)
16. [Gamepad layout](#gamepad-layout): focus, D-pad, hint bar, TV, how it mirrors Big Picture
17. [Touch targets](#touch-targets)
18. [Internationalization](#internationalization)
19. [Differences from desktop](#differences-from-desktop)

---

## Theme

### Color tokens (`Oe`)
**For:** every color the UI draws. **Use when:** always; screens read `Oe.<token>`, never a literal, except art and the always-dark game surfaces. **Not when:** a Material default would be used instead (the app does not rely on Material color roles).
**Built from:** `object Oe` in `ui/Theme.kt:29`. Each getter picks the dark or light value from `Oe.dark` and, first, a user theme's value for its `OeToken` (`ActiveTheme.color(token)`).

| Token | Dark | Light | Used for |
|---|---|---|---|
| `Bg` | `#121216` | `#F6F5F9` | Page background (also `NavBg`, `LibraryBg`, `DetailsBg` unless a user theme sets them) |
| `GameBg` | `#0B0B0E` | `#0B0B0E` | Game surfaces, both themes |
| `Surface` | `#1C1C23` | `#FFFFFF` | Cards, chips, fields |
| `Surface2` | `#24242C` | `#EFEEF4` | Secondary buttons, dividers under bars, disabled primary |
| `Sheet` | `#1A1A20` | `#FFFFFF` | Bottom sheets and dialogs |
| `Border` | `#2B2B35` | `#E2E0EA` | Outlines |
| `Divider` | `#2A2A33` | `#E7E5ED` | Row dividers, progress tracks, toast pill |
| `Text` | `#F3F3F6` | `#17171C` | Primary text |
| `Muted` | `#A3A3B2` | `#5C5C6B` | Secondary text, inactive tabs |
| `Faint` | `#8C8C9A` | `#6B6B7E` | Placeholders, credits |
| `Chevron` | `#6E6E7C` | `#8A8A9A` | Row chevrons, unchecked switch thumb |
| `Accent` | `#7C3AED` | `#7C3AED` | Primary buttons, switches, play discs (`FocusTones.Accent`) |
| `OnAccent` | white | white | Label on `Accent` |
| `AccentBright` | `#8B5CF6` | `#7C3AED` | Selected outlines, progress bars, confirm badge |
| `AccentText` | `#B79CFF` | `#6D28D9` | Links, eyebrows, active tab |
| `AccentTint` | `#221C33` | `#EFE8FD` | Selected row / radio card fill |
| `AccentSoft` | `#3B2A6B` | `#E4D9FD` | "On" fill, focus fill, active rail pill |
| `AccentOnSoft` | `#D4C4FF` | `#5B21B6` | Text on `AccentSoft` |
| `RowAlt` | `#0BFFFFFF` | `#0A000000` | List zebra stripe |
| `Control` | `#1E1E25` | `#EBEAF1` | Round icon buttons |
| `Raised` | `#2A2A33` | `#E9E7EF` | Hint badges, unchecked switch track |
| `Star` | `#F5C543` | `#B07A00` | Favorite star |
| `Ok` / `OkBg` / `OkText` | `#7DD3A0` / `#14291E` / `#9BE3B8` | `#1F9D57` / `#E3F5EA` / `#13703F` | Success |
| `Warn` / `WarnBg` / `WarnText` | `#F5B85A` / `#2A2215` / `#F5C27A` | `#C77800` / `#FBF0DC` / `#9A5B00` | Warnings, missing BIOS |
| `Danger` / `DangerBg` | `#FF8A80` / `#2A1C1F` | `#C0302A` / `#FBE6E4` | Destructive actions, errors |

Focus tones (`FocusTones`, `ui/Theme.kt:126`): `AccentFocus #5B21B6`; on-soft `#4E3A8C` (dark) / `#D3C2FB` (light).
The window resources mirror two of them: `res/values/themes.xml` defines `oe_bg #FF121216` and `oe_accent #FF7C3AED`.

> **Gap A-01.** `ui/Theme.kt:322` hands Material only five roles (`primary`, `background`, `surface`, `onSurface`, `onBackground`) on top of `darkColorScheme()` / `lightColorScheme()`; every other role (secondary, error, outline, surfaceVariant...) and the typography and shapes stay at Material 3's baseline. Screens avoid them by passing `Oe` colors and `Type` styles explicitly, so any Material component used with its defaults (a `TextButton` ripple, an `AlertDialog` slot without a style) shows baseline values. **Recommended:** map the remaining roles (`error` to `Danger`, `outline` to `Border`, `surfaceVariant` to `Surface2`...) and pass `Type` as `MaterialTheme.typography`, or document that Material defaults are off limits.

### Light, dark and user themes
**For:** the app's appearance choice. **Use when:** reading `Oe.dark`; never branch on the system's night mode directly.
**Built from:** `ThemePref` (`ui/Theme.kt`): `"system"` (default), `"light"`, `"dark"`, or a user or ready-made theme id. System mode has a light slot and a dark slot (issue 1146), each a theme. `Oe.systemDark` is synced from the configuration in `Oe.syncSystem`. A change fades through `ThemeFade` (`ui/ThemeFade.kt`).
- No dynamic color: the scheme is always built from `Oe`, never `dynamicDarkColorScheme` (no such call in the code).
- Ready-made themes: 15 under `src/main/assets/themes/` (dracula, everforest, everforest-light, gruvbox, gruvbox-light, kitty, neon, nord, nord-light, pastel, rose-pine, rose-pine-dawn, solarized, solarized-light, tokyo-night).
- User themes (issue 1018) override any `OeToken`, plus `fontScale`, `iconScale`, `cornerScale` (`Dp.themed`), `density` (`Dp.dense`, never below 48dp for a target that was at least 48dp), card scale and grid gap (`GridSpec.themed`), border and shadow (`Modifier.themedEdge`), and background pictures for library, details and navigation (`ThemeBackdrop`), all in `ui/ActiveTheme.kt:84-100`. Edited in the theme editor (`ui/theme/ThemeEditor.kt`, route `theme-edit`). The format is shared with the desktop (`docs/THEME_FORMAT.md`).
- "Background picture" on/off and strength 0 to 100: `BackgroundPref` (`ui/Theme.kt`).

> **Gap A-02.** The launch cover drawn over the content until the system bars are gone uses `colorResource(R.color.oe_bg)` (`ui/AppNav.kt`, `OpenEmuxRoot`), and the starting window uses `@color/oe_bg` (`res/values/themes.xml`); there is no `values-night` or light variant, so a light or user theme starts on the dark `#121216` and fades to its own background in 150 ms. **Recommended:** a light `oe_bg` under `values-notnight`, or cover with `Oe.Bg` once the theme is loaded.

### Typography
**For:** all text. **Use when:** always through `Type.<style>`, adjusting with `.copy()` only for size or color.
**Built from:** `object Type` (`ui/Theme.kt:154`), fonts `Inter` (regular, medium, semibold, bold) and `Grotesk` (Space Grotesk medium, semibold, bold) from `res/font/`. A user theme's `fontScale` multiplies the system font scale (`OpenEmuxTheme`, `ui/Theme.kt:313`).

| Style | Family | Weight | Size / line | Color |
|---|---|---|---|---|
| `Display` | Space Grotesk | Bold | 32 / 34 sp | `Text` |
| `Title` | Space Grotesk | Bold | 24 / 28 sp | `Text` |
| `Eyebrow` | Inter | SemiBold | 13 sp, +1 sp tracking | `AccentText` |
| `Section` | Inter | SemiBold | 15 sp | `Text` |
| `SectionCaps` | Inter | SemiBold | 13 sp, +1 sp tracking (text uppercased by `SectionHeader`) | `Muted` |
| `Body` | Inter | Normal | 15 sp | `Text` |
| `BodyMedium` | Inter | Medium | 15 sp | `Text` |
| `Small` | Inter | Normal | 13 / 18 sp | `Muted` |
| `Caption` | Inter | Medium | 12 sp | `Muted` |
| `Button` | Inter | SemiBold | 16 sp | `OnAccent` |
| `Tag` | Inter | Bold | 11 sp, +0.4 sp tracking | (caller) |

`FitText` (`ui/Components.kt`) shrinks one line down to 60% (`FIT_TEXT_MIN_SCALE`) instead of cutting it; used for page titles that may be long.

### Shapes
No `MaterialTheme.shapes`: every surface clips its own `RoundedCornerShape`, most multiplied by the theme's `cornerScale` (`.themed`). The radii in use:

| Radius | Where |
|---|---|
| 7dp | `Tag` |
| 8dp | `ConsoleBadge`, text links, cover placeholder |
| 10dp | Cartridge/cover tiles, state tiles, detail tabs |
| 12dp | Tabs, `ConsoleChip`, `ViewToggle` pill, pause action tile hit area |
| 14dp | `SettingTile`, text fields, search field, banners, toast pill, compact secondary button |
| 16dp | `PrimaryButton`, `SecondaryButton`, `RadioCard`, update banner |
| 18dp | `Card`, chips (pill), pause tile face |
| 20dp | BIOS tile, continue card, empty-state badge, selection "Select all" pill |
| 22 / 24dp | Shelf cards (phone 22, tablet 24) |
| Circle | `RoundIconButton`, play discs, check circles, favorite badge |

> **Gap A-03.** The rule is "a corner goes through `.themed`" (`ui/ActiveTheme.kt:84`), but many surfaces use a raw radius, so a user theme's corner scale changes cards and buttons and leaves these square or round as before: text fields (`OeFieldFrame`, 14dp), `EmptyState` and `PanePlaceholder` badges (20dp), `UpdateBanner` (16dp), `toastPill` (14dp, `ui/ArtworkSync.kt:240`), `DetailTabRow` (10dp), `StateTile` (10dp), `ConsoleChip` (12dp), `Tag` (7dp), the tab bar items (12dp), and the whole pause sheet (`game/PauseSheet.kt`). **Recommended:** route every surface radius through `.themed`, keeping raw values only for circles.

### Icons
**For:** every UI glyph. **Built from:** `object Icons` (`ui/Components.kt`): about 70 stroked SVG paths on a 24-unit grid, drawn by `Icon(path, color, size = 20.dp, stroke = 2f, filled = false)` with round caps and joins, cached per (path, color, size, stroke). Save/load floppies adjust their stroke with size (`floppyStroke`: 1.8 from 20dp, 2.0 from 16dp, 2.2 below). A user theme scales every icon (`iconScale`) and tints the plain ones (`Text`, `Muted`, `Chevron`) with its `ICON` token. Console icons are OpenEmu pixel art drawn unsmoothed at whole multiples (`PixelArt`, `ConsoleIcon`), with a soft pixel grid from a large enough cell (issue 967); a console without art falls back to `ConsoleChip` (its abbreviation on its shelf color).

---

## App structure and navigation

### Route map
**Built from:** one `NavHost` in `OpenEmuxRoot` (`ui/AppNav.kt:207`), routes in `object Routes` (`ui/AppNav.kt:138`). All transitions are `fadeIn()` / `fadeOut()`. Start destination: `shelf`.

| Route | Screen | Reached from |
|---|---|---|
| `shelf` | `ShelfScreen` | Library tab |
| `library/{filter}` | `LibraryScreen` (`ALL`, `FAV`, a console id, `SEARCH`) | A shelf card, the search button |
| `rom/{key}` | `DetailScreen` | A game tile |
| `artwork/{key}?tab=` | `ArtworkScreen` | Details, Artwork row |
| `cheats/{key}` | `CheatsScreen` | Details, Cheats row |
| `cheats/{key}/codes` | `CheatCodesScreen` | Cheats: search button, "Find codes…", pad Y |
| `recent` | `RecentScreen` | Recent tab |
| `import` | `ImportScreen` | Import tab |
| `settings`, `settings/{console}`, `bios?console=`, `accounts`, `backup`, `carry_over`, `captures/states`, `captures/screenshots`, `controllers`, `about`, `about/licenses`, `about/license/{id}`, `artwork-providers`, `theme-edit?...` | Settings and its items | Settings tab (on a phone each item is a screen; on a wide window a pane) |
| `share`, `share/receive`, `share/items`, `share/address?addr=` | Share nearby | A game's Share, the selection bar, Import's "Receive", an `openemux-share://` link |
| `join/{key}` | `JoinScreen` | A game's Play together, Join |
| `host-internet/{key}` | `HostInternetScreen` | A game's Play together, Host over the internet (issue 1278) |

External entries (`AndroidManifest.xml`): the launcher, the Android TV launcher (`LEANBACK_LAUNCHER`, issue 926), `openemux-share://host:port#fp` links (fill Connect by Address only), and `ImportActivity` for "Open with" / "Share" of ROM files (it imports, never plays). Debug builds accept `adb shell am broadcast -a com.openemux.mobile.DEBUG_GAMEPAD --ez connected true|false` to fake a controller (`MainActivity.kt`, `registerDebugGamepad`).

### Main tabs (bottom bar)
**For:** the four top-level destinations. **Use when:** the route is `shelf`, `library/*`, `recent`, `import` or `settings`; every other screen hides the tabs.
**Built from:** `TabBar` (`ui/AppNav.kt:535`) and `TAB_ITEMS` (`:605`): Library (`Icons.Cart`), Recent (`Clock`), Import (`Download`), Settings (`Sliders`). Each tab: min 64dp wide, icon 24dp, label `Caption` 11sp, 4dp gap; active color `NavTextActive` (`AccentText`), inactive `NavText` (`Muted`). The bar is `NavBg` at 94% alpha (100% in gamepad mode), a 1dp `Surface2` divider on top, padding 12 x 8dp, `SpaceAround`, over the system navigation bar. Height is measured; 86dp before the first measure (`DefaultTabBarHeight`). The Library tab always lands on the shelf (`navigateTab`).
**States:** active (accent text), focus (gamepad: focus fill, 12dp corner), pressed (ripple).
![Shelf on a phone with the bottom tab bar](img/android/shelf-phone.webp)

### Tab rail
**For:** the same tabs when height is short or width is not compact.
**Built from:** `TabRail` (`ui/AppNav.kt:553`). Phone rail (`NavKind.PhoneRail`, a short window): 80dp wide, tabs centered vertically 6dp apart. Tablet rail (`NavKind.TabletRail`): 80dp (88dp at Expanded width) with the logo on top (34 or 36dp tall) and tabs 12dp apart, each 76 x 56dp min, the active icon in a 56 x 32dp `AccentSoft` pill (16dp radius) and its label in `Text` SemiBold 12sp. 1dp `Surface2` divider on its right. Left from the content enters the rail on the current tab; Right from the rail returns to the item the screen had focused.
![Phone held sideways: phone rail and the library in one sideways row](img/android/library-landscape.webp)

### Page header (no top app bar)
There is no Material `TopAppBar`. Top-level pages open with a `Display` title at 20dp from the edges (Recent, Import, Settings), the shelf with a logo row (logo 34dp, "OpenEmux" `Title` 18sp, "Powered by RetroArch" credit, search button). Sub-pages start with a `BackLink` (back chevron + parent's name, touch only) and an eyebrow + `Display` title; game details has its own bar (back, console name, favorite, share).

> **Gap A-04.** Page titles are not one style: Recent, Import, Settings and the library use `Type.Display` (32sp), Share uses `FitText(Type.Display)`, but `JoinScreen` titles its page with `Type.Title` (24sp, `ui/JoinScreen.kt:215`) and the setting panes use `Display` at 30sp (`PaneTitle`). **Recommended:** one page-title style (Display through `FitText`) for every full-screen page.

### Back
System Back (and B on a pad) pops the stack. Layered handlers come first: a selection is cleared, a split's detail returns focus to the list, then clears the pick (`ListDetailScaffold`, `backStep`), a running share asks before cancelling, and a launch in progress is cancelled after 1 s (`CANCEL_AFTER_MS`). Start opens Settings from anywhere; L1/R1 walk the main tabs where the screen does not use them (`OpenEmuxRoot`).

---

## Window sizes, landscape, tablets and foldables

### Window layout
**For:** every layout decision. **Use when:** always read `LocalWindowLayout`; never the orientation or the device model.
**Built from:** `WindowLayout` (`ui/WindowLayout.kt`), measured by `ProvideWindowLayout`. Size classes at Material's breakpoints: width Compact < 600dp ≤ Medium < 840dp ≤ Expanded; height Compact < 480dp ≤ Medium < 900dp ≤ Expanded. No `WindowSizeClass` library; the app computes its own.

| Decision | Rule | Value |
|---|---|---|
| `short` | height Compact | Phone rail, library in one sideways row |
| `nav` | short: PhoneRail; width not Compact: TabletRail; else BottomBar | rail 80dp, 88dp at Expanded |
| `tablet` | smallest side ≥ 600dp | Tablet game skin, pause side panel |
| `splitSettings` | not Compact, not short, and room for 320dp list + 340dp detail | Settings list | pane |
| `libraryPane` | width Expanded, not short | Game detail 440dp beside the grid |
| `twoColumnDetail` | not Compact, not short | Detail in two columns |
| `landscapeDetail` | short, wider than tall, ≥ 520dp beside the rail | Detail split: art left, actions right |
| `tableList` | roomy and list column ≥ 460dp | List view as a table with time played |
| `contentSideDp` | phone 20dp, tablet 32dp, Expanded 40dp | Page side padding |
| `readingWidth()` | max 640dp, centered | Empty states, long text |

Shelf spec (`shelfSpecOf`): phone up to 2 columns, cards 104dp, gap 12dp, 3 games in the continue row; Expanded tablet 3 columns, 148dp cards, gap 16dp, side 40dp; Medium tablet 2 columns, 148dp, gap 14dp, side 32dp, a "Recently added" row when height is Expanded.

### Foldables
Tabletop (half open, fold across, both halves ≥ 200dp): content on the top half, actions, tabs and hint bar on the bottom half (`TabletopBottom`, `TabletopDeck`, `ui/Tabletop.kt`). Nothing tappable sits within 12dp of the fold (`FOLD_MARGIN_DP`). Book posture: a list | detail split puts its divider on the fold (`bookSplit`).

### Tablet list | detail
**Built from:** `ListDetailScaffold` (`ui/ListDetailScaffold.kt:67`): fixed width on one side, the rest on the other, a 1dp `Surface2` divider. Empty detail: `PanePlaceholder` (64dp `Surface` badge, icon 28dp `Muted`, `Small` text). In the library a tap picks (accent ring and tint, `pickedRing`), a second tap opens the game full screen.
![Wide tablet: library grid with the picked game's detail pane](img/android/tablet-library-pane.webp)
![PanePlaceholder, the empty detail pane on a tablet](img/android/pane-placeholder.tablet.webp)

---

## Base components

### PrimaryButton
**For:** the main action of a page or sheet (Play, Import, Join). **Use when:** one per view. **Not when:** a secondary or destructive action.
**Built from:** `PrimaryButton` (`ui/Components.kt:399`): 52dp tall (54 in sheets and Import), 16dp radius (themed), `Accent` fill, `Type.Button` label, optional 18dp icon (Play filled) 8dp before it.
**States:** focus (gamepad): fill goes to `AccentFocus #5B21B6`; disabled: `Surface2` fill, not clickable.
![PrimaryButton, generated from the Compose component (states and light theme in the HTML lookbook)](img/android/primary-button.webp)

> **Gap A-05.** A disabled `PrimaryButton` swaps its fill to `Surface2` but keeps the `OnAccent` (white) label (`ui/Components.kt:399-415`): white on `#EFEEF4` in the light theme is about 1.1:1 and the label disappears (Join with empty fields, `ui/JoinScreen.kt:240`). `SecondaryButton` instead dims the whole control to `DISABLED_ALPHA` 0.45. **Recommended:** the same disabled treatment for both: keep the accent fill at 0.45 alpha, or switch the label to `Muted`.

### SecondaryButton
**For:** the other actions beside a primary (Restart, Cancel, Choose a folder). **Built from:** `SecondaryButton` (`ui/Components.kt:424`): 52dp (compact 40dp, label 14sp, 14dp side padding), 16dp radius (compact 14dp), `Surface2` fill, `Button` style in `Text` at 15sp, icon 18dp (compact 16dp).
**States:** busy: icon replaced by an 18dp spinner, press ignored but still focusable (issue 668); disabled: 0.45 alpha; focus: `AccentSoft` fill.
![SecondaryButton (busy, disabled and compact in the HTML lookbook)](img/android/secondary-button.webp)

### RoundIconButton and BackLink
**For:** icon-only actions (search, favorite, share, back, selection actions). **Built from:** `RoundIconButton` (`ui/Components.kt:370`): a 48dp circle (`MinTouchTarget`), `Control` fill, 20dp icon. `padFocus = false` makes it touch only (the back arrow, search, favorite and share on details: their pad buttons already do it, issue 701). `BackLink` (`:387`): chevron + parent's name in `BodyMedium Muted`, min 44dp tall, touch only.
![RoundIconButton](img/android/round-icon-button.webp)
![BackLink](img/android/back-link.webp)

### Card, ListRow, SwitchRow, SettingTile
**For:** grouped settings and option lists. **Built from:** `Card` (`ui/Components.kt:480`): full width, `Surface`, 18dp radius, theme edge. `ListRow` (`:486`): min 50dp (60dp for two-line rows), padding 14 x 6dp, 10dp gaps, `Body` label, `Small` subtitle, trailing value in `Muted` 14sp, a 16dp chevron when clickable, 1dp `Divider` between rows; selected (the item shown in a pane): `AccentTint` fill and SemiBold label. `SwitchRow` (`:527`): min 64dp, the whole row toggles; Material `Switch` with `Accent` track, `OnAccent` thumb, unchecked `Raised` track and `Chevron` thumb. `SettingTile` (`:464`): 58dp min, 14dp radius, `Caption` name over `Section` value (detail settings in tabletop).
**States:** focus: `AccentSoft` fill, no ring; disabled: 0.45 alpha.
![Card with rows](img/android/card.webp)
![ListRow](img/android/list-row.webp)
![SwitchRow](img/android/switch-row.webp)
![SettingTile](img/android/setting-tile.webp)

### CollapsibleCard
**For:** a long list of groups where the player comes for one (issue 1422; today Settings › BIOS, one card per console). **Use when:** each group has several rows and the list would otherwise take many screens. **Not when:** a group has one or two rows, or the rows must be seen side by side (use a `Card` of `ListRow`s).
**Built from:** `CollapsibleCard` (`ui/CollapsibleCard.kt`): a `Card` whose header row is built like a clickable `ListRow` (min 60dp, padding 14 x 6dp, 10dp gaps, `gamepadFocus`, `rowFocus`): a 16dp `Chevron` in `Chevron` color first, pointing right when folded and turned 90° to point down when open, then the caller's leading (the console icon), the `Body` title over a `Small` subtitle (one line each, cut with "…"), and the caller's trailing (a check in `Ok` or an alert in `Warn`). Open, the body follows under the header: rows with a 1dp `Divider` before each, and the group's action as a full-width `SecondaryButton` (44dp) at the end. Motion: open 220 ms, fold 180 ms (the anchor card's durations, [foundations](foundations.md#6-motion)), the chevron turning and the body expanding/fading; Compose follows the system animator scale.
**States:** folded (default: a screen starts with every card folded, except the one it was opened for, such as `bios?console=<ID>`); open (an import keeps its card open); focus (gamepad): `AccentSoft` fill on the header, A toggles, D-pad down goes header to header while folded and into the body when open; folding with the focus inside gives it to the header. TalkBack reads the header as one button with its state, "Expanded" / "Collapsed" (`settings_section_expanded` / `_collapsed`). The open set lasts for the visit (`rememberSaveable`), never saved.
![CollapsibleCard, every card folded as the BIOS screen opens](img/android/collapsible-card.webp)
![CollapsibleCard with one card open: its files, then Import](img/android/collapsible-card.expanded.webp)

### RadioCard
**For:** one choice among few (theme, button labels, controller layout). **Built from:** `RadioCard` (`ui/Components.kt:691`): 16dp radius, 1.5dp `Border` outline, 22dp radio ring (selected: `AccentBright` ring + 10dp dot, `AccentTint` fill and `AccentBright` outline), `Section` title, optional `Tag` badge, `Small` description.
![RadioCard](img/android/radio-card.webp)

### OeTextField
**For:** one-line or multi-line input (addresses, codes, credentials, notes). **Built from:** `OeTextField` / `OeFieldFrame` (`ui/Components.kt:565`): `Caption` label 6dp above, min 52dp, 14dp radius, `Surface` fill, 1.5dp outline `Border`, `AccentBright` when focused, `Danger` on error; cursor `AccentText`; optional clear (X) and reveal (eye) buttons at 48dp. Up/Down on a pad leave the field (`leaveFieldVertically`).
![OeTextField (focused, error, password and read-only in the HTML lookbook)](img/android/text-field.webp)

### Chips: console filter and facets
**For:** choosing the library's scope and narrowing it. **Built from:** `ConsoleChips` and `FlagChips` (`ui/LibraryScreens.kt:1958`, `:2218`) in a sideways `FocusRow`: the drawn pill is 36dp (40dp in the gamepad layout), the hit area 48dp (`ChipHit`), 18dp radius. Console chip: active `Text` fill with `Bg` label, else `Surface` with 1dp `Border`; a console glyph or star before the name. Facet chip: "Name · count", on: `AccentSoft` / `AccentOnSoft`. A "Clear" text link follows when any facet is on. Console chips are touch only; the pad steps them with L1/R1, and in the gamepad layout a `FilterPager` (one console at a time, the shoulder names shown) replaces them.
![FlagChips](img/android/flag-chips.webp)

### Tag and ConsoleBadge
`Tag` (`ui/Components.kt:683`): one line, 7dp radius, padding 7 x 2dp, `Type.Tag`, colors from the caller (the "Default" tag: `Surface2` / `Muted`). `ConsoleBadge` (`ui/AppNav.kt`): 8dp radius outline in `Border`, `Tag` in `Muted`.
![Tag](img/android/tag.webp)
![ConsoleBadge](img/android/console-badge.webp)

---

## Library

### Shelf
**For:** the library's home: consoles as cards, plus what to continue. **Built from:** `ShelfScreen` (`ui/LibraryScreens.kt:163`), a `LazyVerticalGrid` of `shelfColumns(...)` columns (cards at least 250dp wide).
- Phone header: logo row, "Shelf" (`Display`), "N consoles · M games" (`Small` 14sp), then the update banner, artwork sync pill and the emulators' banner (`ShelfCoreBanner`) when they apply. Tablet header (`TabletShelfHeader`): `Display` 36/40sp, a 340 x 48dp search field look-alike (3 columns) or a search button, and a 48dp "Import ROMs" primary button.
- Continue playing (issue 925): phone, a sideways `LazyRow` of up to 3 `ContinueCard`s (96dp tall, 280dp wide or 86% of the width when more than one, full width when one); tablet, a row of 2 or 3 cards 100 to 104dp tall. A card resumes the game; long press opens details. 20dp radius, `Surface`, cartridge left, title and "CODE · time ago", a 44dp accent play disc.
- Pinned shelves "All games" (blue gradient `#2F5D8A`→`#1E3A5A` dark, `#D3E3F5`→`#BCD3EE` light) and "Favorites" (violet `#5B3FA8`→`#3A2A6E` dark, `#DDD3F8`→`#C6B8F0` light), then one card per console present, in the user's order.
- Tablet only: a dashed "Import more" card (1.5dp `Border` dashes 6/5dp) and, on a tall portrait tablet, "Recently added" (4 cartridges).
**States:** loading (library not known yet): header without counts, no cards; empty: `EmptyState`; reordering: long press then drag (card scales 1.03, haptics), long press and release opens the console sheet (Share console, Move up/down, Reset order); gamepad: Y opens that sheet.
![Shelf, light theme](img/android/shelf-phone-light.webp)

### ShelfCard
**For:** one console (or All / Favorites). **Built from:** `ShelfCard` / `CompactShelfCard` (`ui/LibraryScreens.kt:490`, `:722`). Height at least 104dp (phone) or 148dp (tablet), radius 22dp (phone) / 24dp (tablet). Background: the console's `shelfColor` under white in dark; in light a pastel of the same hue (lightness 0.84) under ink of that hue (lightness 0.22), `Console.shelf()` (`data/Console.kt:384`). A user theme's `CONSOLE_LIST` color replaces them all. Contents: pixel icon 64dp in a 76dp box (tablet 96 in 112), short code (`Tag` 12sp at 72% alpha), name (`Title` 20sp, tablet 24sp, 2 lines), count (`Small` at 78%). On a one-column phone All and Favorites share a row as `CompactShelfCard`s (22dp radius, 30dp icon, name 18sp).
**States:** focus: scale 1.02 and a 6dp `AccentSoft` plate behind it (`FocusMat`).
![Shelf with the gamepad layout on: focus plate and hint bar](img/android/shelf-pad-focus.webp)
![ShelfCard](img/android/shelf-card.webp)
![CompactShelfCard](img/android/compact-shelf-card.webp)

### Games page
**For:** the games of one scope (a console, All, Favorites) or a search. **Built from:** `LibraryScreen` (`ui/LibraryScreens.kt:753`), a `LazyVerticalStaggeredGrid`. Header: `BackLink` "Shelf", search and sort buttons (and Fields in list view), eyebrow ("ALL CONSOLES", "FAVORITES" or "CODE · core") over a `Display` title through `FitText`, the count, the artwork sync pill, console chips, facet chips, then the sort's section name with the size button (phone portrait) and the `ViewToggle`. "All" and Favorites group games under console headers in the user's order.
**Views** (`ViewToggle`, three 44 x 42dp buttons in a 12dp-radius `Surface` pill, the current on `Raised`), the choice persisted (`LibraryViewPref`, issue 1028):
- Cartridges: `GridSpec.Carts` (150 to 220dp, gap 16dp, at least 2 columns), caption 13sp centered. Consoles without cartridge art show covers.
- Covers: `GridSpec.Covers` (110 to 170dp, gap 12dp, at least 3 columns), caption 12sp, art cropped to the console's cover aspect so rows line up (issue 882).
- List: rows with box art, title, console (or the chosen metadata fields), status mark and star, zebra stripes (`RowAlt`); on a roomy window a table with columns (`TableHeader`, `TableRow`).
- Phone portrait zoom (issue 868): pinch or the size button steps the column count; a pill names the step (`ZoomPillView`).
![Games of one console, cartridge view](img/android/library-carts.webp)
![All games, covers view, chips and facet chips](img/android/library-covers.webp)
![List view](img/android/library-list.webp)
![ViewToggle](img/android/view-toggle.webp)

### Game tile
**For:** one game in the grid. **Built from:** `GameTile` (`ui/LibraryScreens.kt:1399`). Badges (`TileBadges`): favorite (24dp `Bg` at 85% disc with a 13dp star) top start, play status top end, RetroAchievements pill and bar along the bottom.
**States:** focus: scale 1.05, 6dp focus plate; selecting: others at 0.78 alpha, picked with a 3dp `AccentBright` ring and a 24dp accent check disc; picked in the pane: `AccentTint` fill and 2dp `AccentBright` ring 6dp outside; missing base ROM (a patch): dimmed (`missingBaseDim`); label pending: shimmer.

### Cartridge and box art
**For:** a game's look everywhere (tiles, continue cards, launch overlay, details). **Built from:** `Cartridge` (`ui/Components.kt:273`): the label art cropped into the frame's label window on a `#DEDBD4` label, the console's frame on top, in the game's cartridge color (custom colors mixed off the main thread, issue 1146). No label: the title in Space Grotesk Bold 11sp `#28282E` on the label. "Clear" is see-through plastic with the console's board inside, like the desktop (issue 1281): the art itself is translucent (`tools/make-clear-frames.py` from the desktop's see-through layers), the label rectangle solid; nothing changes in the composable. Consoles without a frame (discs, Atari...) show box art (`CoverArt`, `:874`): its own aspect, or cropped to the console's cover aspect in grids; until loaded, the title on `Surface`.
![Cartridges: White, Clear (Game Boy, Nintendo 64), Red, Clear (Super Nintendo)](img/android/cartridge.webp)
![Clear cartridges over a picture](img/android/cartridge.clear-wallpaper.webp)
![CoverArt with no artwork yet (placeholder)](img/android/cover-art.webp)

### Selection mode
**For:** acting on several games (issue 585). **Built from:** long press a tile (or Start on a pad); `SelectionBar` (`ui/LibraryScreens.kt:1530`) over the header: `Surface`, 56dp (52dp short), close X, "N selected" (`Section` 17sp), "Select all" pill (40dp, 20dp radius, `Control`), then Share (`AccentSoft`), Cartridge color, Play status, Remove (`DangerBg` / `Danger`). Under 460dp wide the actions go to a second row. Removal asks through `OeConfirmDialog`.
![Selection mode with three games picked](img/android/library-selection.webp)
![SelectionBar](img/android/selection-bar.webp)

### Search
**For:** finding a game across the title and every metadata field (issue 1028). **Built from:** the search button (touch) or Select (pad) toggles `SearchField` (`ui/LibraryScreens.kt:2308`): 44dp, 14dp radius, `Surface`, 1dp `Border`, 18dp search icon, placeholder in `Faint`. The shelf's search opens `library/SEARCH` with the field focused. No results: `EmptyList` ("No results for ..."), with a "Clear" button when facets are on.
![Search with no results](img/android/library-search-empty.webp)
![SearchField](img/android/search-field.webp)

> **Gap A-06.** The library's `SearchField` is a separate field with its own look (44dp, 1dp outline, no label, no clear button, `ui/LibraryScreens.kt:2308`), while every other input is `OeTextField` (52dp, 1.5dp outline that turns `AccentBright` on focus, a clear button). It shows no focus state and is below the 48dp minimum. **Recommended:** build it on `OeFieldFrame` (with `onClear`), or document it as the one search-field variant with a focus outline and 48dp height.

---

## Game details

**For:** one game: play, states, settings, metadata. **Use when:** a tile is opened (or the pane on a wide window).
**Built from:** `RomDetail` (`ui/DetailScreen.kt:115`), four styles (`DetailStyle`): Phone (one column), Pane (beside the library), TwoColumns (roomy windows), Landscape (phone on its side: art left, actions right).
- Top bar: back (touch only), console name, the title once off Summary, expand (pane), favorite (star, `Star` when on), share. Icon buttons on `Control` at 80%.
- Tabs (`DetailTabRow`, `ui/GameDetailTabs.kt:83`, issue 1146): Summary, Info, Artwork, File, Personal; each min 44dp, label `Small` SemiBold 13sp, active in `AccentText` with a 2dp underline at 80% width, 1dp `Divider` below.
- Summary: the cartridge with a soft shadow ellipse and a violet radial glow behind it (`Glow`, `#7C3AED` at 38% to 0), title (tap opens Info to rename), "CODE · core" and time played, Play or Continue + Restart, Play together (consoles that support it), achievements, a patch's base ROM, save states (up to 3 or 4 `StateTile`s, "See all"), and a settings `Card` (Core, Shader, Graphics on the 3D consoles, Artwork, Controller skin, Cheats) with a "Default" tag where the console's value applies.
- Sheets: Core, Shader (108 x 76dp `ShaderTile`s), Graphics, States, Skin, Achievements, Play together, Wrong core, Cartridge color.
**States:** states still being listed: the play row keeps its height and shows nothing (never Play then Continue); hardcore on: no Continue, a toast when a state is tapped; focus: Play takes focus first.
![Game details, Summary, phone portrait](img/android/detail-phone.webp)
![Game details on a phone held sideways](img/android/detail-landscape.webp)
![StateTile, one save state slot (no thumbnail in the preview)](img/android/state-tile.webp)

### Changed in RetroArch (issue 1567)
**For:** a game that keeps settings the user changed inside RetroArch's menu (Settings or Quick Menu → Core Options); the app applies them last on every launch. **Use when:** the game has such changes; nothing is shown otherwise.
**Built from:** `RetroArchChanges` (`ui/DetailScreen.kt`), beside the play buttons: a `Tag` in the warning colours, "Changed in RetroArch" (text only: `Tag` has no icon), and a `SecondaryButton` "Discard changes", pad-focusable. Discard asks with an `OeConfirmDialog` ("Discard RetroArch changes?", confirm "Discard" in `Danger`, dismiss "Cancel") and then shows a toast. The changes come from `data/RetroArchUserLayer.kt`: the engine writes a baseline the first time the RetroArch menu opens in a session, and the end of the session keeps what differs from it, except the keys the app owns (input, shaders, overlay, paths, drivers, netplay, achievements, the pause sheet's Graphics).
![Changed in RetroArch and Discard changes](img/android/retroarch-changes.webp)
![The same, Discard changes focused with the pad](img/android/retroarch-changes.pad.webp)

### Starting points (issue 1261)
**For:** named copies of save states, a way into the game that never touches its saves. **Use when:** the game has at least one; nothing is shown otherwise.
**Built from:** `StartingPointsSection` (`ui/StartingPointsUi.kt`): a `Section` title, a `Small` description, a row of tiles shaped like `StateTile` (3:2 picture on black, 10dp radius, the ⋯ button at the top right) with the name under it. Tap plays; ⋯ (or a long press) offers Play, Rename… and Delete (an `OeConfirmDialog`). Placed after achievements, before the save states.
- A state's ⋯ menu (`StateOptionsMenu`, the states sheet, Captures) gains "Make starting point…", which opens an `OeSheet` (`PinStateSheet`): `Title`, `Small` lead, an `OeTextField` with the default name ("Slot N, date"), Cancel and Make. The in-game pause sheet's state options pin with the default name and a toast (no keyboard there).
- Hardcore on: playing one asks with an `OeConfirmDialog` whose confirm ("Play in Softcore") is in `AccentText`, not `Danger` (`confirmColor`).
![Starting points above the save states, with the missing Web API key hint](img/android/detail-starting-points.webp)
![Make a Starting Point sheet](img/android/starting-point-sheet.webp)

### Codes for this game (issue 1261)
**For:** codes from libretro's cheat database for the game. **Built from:** `CheatCodesScreen` (`ui/CheatCodesScreen.kt`): `Display` title, the game's name, then one of: a `Card` asking before the download (size stated, primary "Download"), progress with Cancel, failed with "Try again", "No codes found" / console not in the database (`EmptyState`, "Search all games…"), or the codes: a "From" picker (`PadMenu`, each file by cheat device or "Raw codes"), the code-format hint, a search `OeTextField`, `SectionCaps` headings, rows of name + monospace codes with a 40dp +/✓ round button ("Too long to add" when it can't be stored), "Search all games…" and, after 30 days, "Check for new codes". The source line "Codes from libretro's cheat database (CC BY-SA 4.0)" is always at the bottom, linked. `HardcoreBanner` shows in hardcore.
![Codes for this game, before the download](img/android/cheat-codes-download.webp)
![No codes found for a game](img/android/cheat-codes-none.webp)

### Achievements setup hint (issue 1261)
Signed in to RetroAchievements without a Web API key, the achievements slot shows `AchievementsSetupCard` (`ui/AchievementsViews.kt`): the Trophy header of `AchievementsSection`, one `Small` line, and a compact 40dp `SecondaryButton` "Set Up…" that opens Accounts. Signed out: nothing. Visible in the starting points capture above.

### Graphics (issue 1531)
**For:** the 3D consoles' graphics options (resolution, texture filter and upscaling, sharper distant textures, edge smoothing, smoother 3D, blending accuracy, shader compilation, widescreen, frame skip), for a console and for one game. **Use when:** the console's current core has any (`GraphicsSettings.of`); nothing is shown otherwise.
**Built from:** `GraphicsRows` (`ui/GraphicsRows.kt`): one `ListRow` per setting, its name over the value in effect (the value sits under the name, not beside it: some are long, and translations longer), divided rows in a `Card`. A row opens an `OeSheet` with `GraphicsChoices`: a `Small` line saying what the setting does ("…Higher values cost speed." on a resolution), then `RadioCard`s, the first one "Default: …" (a console) or "Console default: …" (a game), which clears the value. A resolution reads "3x, for a 1080p screen" (the screen it is for), never a bare number.
- A console: `ConsoleGraphics` (`ui/ConsoleExtras.kt`), a `SectionHeader` "Graphics" after the console's options in its settings page.
- A game: the Summary's settings card row "Graphics" (the values set, or "Default"), opening `GraphicsSheet` (`ui/DetailScreen.kt`): the rows, a `Small` hint that "Find the best settings" is in the pause menu, and "Reset to the console's settings" when the game has its own. PlayStation on its software core: a note, "Use Beetle PSX HW for this game" (changes the game's core, never on its own) and the save-states note.
![A console's Graphics rows](img/android/graphics-rows.console.webp)
![A game's rows: its own value and the console's](img/android/graphics-rows.game.webp)
![A resolution's list](img/android/graphics-choices.webp)

> **Gap A-07.** The glow behind the cartridge on Summary is a literal `#7C3AED` (`Glow`, `ui/DetailScreen.kt:603`), not `Oe.Accent`, so a user or ready-made theme with another accent still shows a violet halo. **Recommended:** draw it from `Oe.Accent` (or the theme's accent token) at the same alpha.

---

## Recent

**For:** the last 12 games played (`RECENT_LIMIT`, same as the desktop). **Built from:** `RecentScreen` (`ui/LibraryScreens.kt:2362`): `Display` title, rows with a 96dp-wide cartridge, title (`BodyMedium`), "CODE · time ago", and a 48dp accent play disc that resumes. Row focus is a full-width fill (corner 0).
**States:** empty (nothing played yet): `EmptyState` without an action.
![Recent tab](img/android/recent.webp)

---

## Import

**For:** bringing ROMs in. **Built from:** `ImportScreen` (`ui/SettingsScreens.kt:976`): `Display` title, an intro, "Choose files" (primary, 54dp, `File` icon), "Choose a folder" and "Receive from a nearby device" (secondary, 54dp), a result banner, a link to Carry over (issue 1179) once there are games, "Supported formats" (every console with its extensions) and where files go (monospace 12sp).
**States:** working: an 18dp spinner with "Copying..." in place of the buttons; result ok: `OkBg` banner, check icon, `OkText`, a "View" link to the shelf; nothing imported: `WarnBg` / `Alert`. An extension several consoles share asks with `ImportConsoleSheet` (`ui/ImportFlow.kt:116`): a list of consoles with icons, 56dp rows.
![Import tab after an import](img/android/import-result.webp)

---

## Settings

**For:** app and console settings. **Built from:** `SettingsScreen` and `SettingsList` (`ui/SettingsScreens.kt:111`, `:187`): `Display` title; a BIOS tile (20dp radius, a 48dp status badge `OkBg`/`WarnBg`, "N consoles missing" or "All ready", a 34dp accent "Import" pill); then sections with a `SectionHeader` (`SectionCaps`, uppercased, optional trailing `Caption` in `Faint`) over a `Card`: Appearance (Theme, Language), Accounts (RetroAchievements, ScreenScraper, each with a 40dp `AccentTint` icon badge), Artwork (providers), Consoles (one row per console, its icon, "core · shader"), Share nearby (device name), General (ROM folder, Controllers, Download all emulators, Update emulators, Save states, Screenshots, Backup, Carry over, update check switch, About).
- Phone: Theme and Language open sheets; every other item is a screen of its own. `splitSettings`: the list beside a pane (`SettingsPane`, 28dp side padding, content max 680dp), the picked row in `AccentTint`.
- Core labels (issue 1406): wherever a core is chosen or a game's core is named (a console's "Default core" `RadioCard`s, the game's core sheet and its "Core" setting, "Games with their own core", the Play together wrong-core sheet, "Playing on …" in the pause sheet), the core is written by `coreLabel` (`data/CoreVersions.kt`): its name, one space and its `.info` `display_version` with a lowercase "v", "mGBA v0.10.5". A version already starting with "v"/"V" is not prefixed again, a non-numeric one ("Git") is shown as given, one over 16 characters is cut with "…", and no version leaves the name alone. In the `RadioCard` the label is the `Section` title and wraps like any title; the badge stays after it. A core named in passing (the console row's "core · shader", eyebrows, the launching overlay, toasts) keeps its name alone. Issue 1405 brings the same format to the desktop.
- Theme sheet: System / Light / Dark `RadioCard`s, System mode's light and dark slots, the Background card, ready-made themes, the user's themes with the editor.
- Wallpaper (issue 1261, `ui/theme/WallpaperRows.kt`): the first row of the Background card: a 56dp thumbnail (an image icon on `Control` when none), "Wallpaper" with "For {theme}" (and "(light mode)"/"(dark mode)" in System), a reset `RoundIconButton` while one is set ("Use the theme's picture", or "Remove picture" on the user's own theme), and a "Choose…" pill opening the system picker. While a wallpaper is set, a "Transparency" `ThemeSlider` (0–90 %, step 5) follows, with a `WarnText` line below the readable value.
![Settings list on a phone](img/android/settings-phone.webp)
![Theme sheet](img/android/settings-theme-sheet.webp)
![Theme sheet with the Wallpaper row](img/android/theme-wallpaper.webp)
- BIOS (`BiosScreen`, `ui/SettingsScreens.kt`): the intro, a `SectionHeader` "Consoles with BIOS" with "n of m ready", then one [`CollapsibleCard`](#collapsiblecard) per console in the canonical order (issue 1421), all folded (issue 1422): chevron, `ConsoleIcon`, full name over "x of y", a ready check or a missing alert. Open: each file as a `ListRow` (check or alert, the name or "One of these" with the alternatives, a "Required"/"Optional" `Tag`) and the console's "Import" button. Opened for one console (`bios?console=<ID>`), that card starts open, scrolled into view, the pad's focus on its "Import".
![SectionHeader, the title over a group of settings](img/android/section-header.webp)
![A console's "Default core" list, each core with its version: numeric, none, already with a "v", and a long nightly cut short](img/android/core-picker.webp)

---

## Share nearby

**For:** sending games, saves and skins to another OpenEmux on the same network, or receiving. **Built from:** `ShareScreen` (`ui/share/ShareScreen.kt`): `BackLink`, `Display` title, a size subtitle; "What to Send" (a row opening `share/items`, or a second column on a wide window); "DEVICES ON THIS NETWORK" (`SectionCaps`) with an 18dp spinner while searching, a `Card` of peers, "Nothing found" card, "THIS DEVICE". Sending replaces the list with Waiting (the code to confirm), Progress and Result views (`ui/share/TransferViews.kt`). An incoming offer is a sheet over any screen (`IncomingOfferSheet`). A transfer left running shows the `TransferChip` toast pill above the tab bar (Start on a pad opens it).
**States:** no Wi-Fi or service unavailable: `EmptyState`; multicast lock refused: a `WarnBg` banner; preparing: a linear progress (`AccentBright` on `Divider`); a skin cannot go to a computer: that row disabled.
**Saves (issue 1260):** a received save has no policy chips. One that replaces the save here adds an `Info` `NoteLine` to the offer sheet ("N saves will replace yours..."). One played on both devices is a `SaveConflictCard` on the conflicts page, above the file conflicts, under "Saves Played on Both Devices": title and save name, "Yours" and "<device>'s" dates with no "newer" mark, and three `ChoiceChip`s (the same 36dp pill as the policy chips: "Keep Mine · Take Theirs · Keep Both"), none chosen; a game whose copy differs adds a `Warn` `NoteLine`. While one is undecided the conflict row reads "N Saves Need Your Decision", Accept is disabled and a `WarnText` line says why. A game sent as its saves alone reads "Saves only" on What to Send's row and on the offer.
![Share screen, devices list](img/android/share-devices.webp)

> **Gap A-08.** `EmptyState` (`ui/Components.kt:813`) always draws the cartridge icon (`Icons.Cart`) in its badge and a download icon on its action, so Share's "no Wi-Fi" and "unavailable" states show a cartridge, and the Recent empty state too. **Recommended:** an `icon` parameter (`WifiOff` for Share, `Clock` for Recent), with the action's icon passed by the caller.

---

## Play together (netplay)

**For:** two devices playing one game, on one network (issue 1076) or over the internet (issue 1278). **Built from:** details' "Play together" (secondary with `Players` icon) opens `PlayTogetherSheet` (`ui/DetailScreen.kt`): "Host on this network", "Host over the internet" and "Join someone's game" as three `ChoiceButton`s (18dp radius). Host checks for a local address (toast "no Wi-Fi" otherwise) and starts the game; the waiting panel in game (`game/NetplayPanel.kt`) shows the address and code in monospace Bold 26sp in a `Surface2` box. Join opens `JoinScreen` (`ui/JoinScreen.kt`): Address and Code `OeTextField`s (the code masked with a dash, `CodeDashTransformation`), a Join primary with a white spinner over it while checking, a found-game card (`Surface`, "same game" in `OkText`), or a problem card (`DangerBg`, title in `Danger`, live region). A session that ends shows `LaunchProblem.NetplayEnded` as a sheet.
![Join screen with a problem card](img/android/join-problem.webp)

**Over the internet** (issue 1278, the desktop's issue 1283): the sheet's third `ChoiceButton` (`Globe` icon) "Host over the internet" opens `HostInternetScreen` (`ui/HostInternetScreen.kt`), after `InternetWarningSheet` the first time on the device (an `OeSheet`: the desktop's warning text, "Play Over the Internet" primary, Cancel). The page: back link, the "Waiting for a player" `Tag`, a `Type.Title` heading, then `HostInternetBody`: a spinner with "Connecting to libretro's relay…"; the instruction, the invite in monospace Bold 20sp in a `Surface2` box (lines break only at its dashes), Copy (primary) and Share (secondary) side by side under the box, the relay footnote in `Muted`, "game · core" and the last joiner's line (the waiting panel's `joinerMessage`: `OkText` when ready, `Danger` otherwise); or the problem card (`DangerBg`) with "Try again". Cancel is a full-width secondary at the end. `JoinScreen` takes an invite in the same field ("Address or invite"): the Code field hides and a `Muted` line names the relay's region. While a session is up, a `dataSync` foreground service (`NetplayRelayService`) shows an ongoing notification.

![Host over the internet: the invite](img/android/netplay-internet.webp)
![The other player is ready](img/android/netplay-internet.ready.light.webp)
![The relay could not be reached](img/android/netplay-internet.failed.webp)

**By QR code** (issue 1355, the desktop's issue 1354): both hosts show the join link (`openemux://play?v=1&...`, `docs/NETPLAY_PROTOCOL.md` section 14, written by `netplay/JoinLink.kt`) as a `QrCode` (`ui/QrCode.kt`: black on a white 12dp-radius box with 12dp padding, `FilterQuality.None`, the same component as Share nearby's "Connect by Address"). In the waiting panel (`HostValues` in `game/NetplayPanel.kt`) it sits inside the `Surface2` box: 112dp beside the address and the code when the box is at least 400dp wide (landscape, tablets), 136dp under them otherwise; the panel scrolls in its window on a short screen; in `HostInternetBody` it is 168dp, centred under Copy and Share with a `Muted` "Another phone can scan this with OpenEmux.". No QR while connecting or after a relay failure. `JoinScreen` has a full-width "Scan QR code" secondary (`Qr` icon) under the address field, absent on a device with no camera; it asks for the camera only on the tap. The scanner (`ScanDialog` / `ScanOverlay` in `ui/ScanScreen.kt`) is a full-screen dialog: the CameraX preview, a 240dp white viewfinder outline (3dp, 24dp radius), the title and hint in white over a top scrim, and at the bottom, over a scrim, the reason a code was refused (on a `Sheet` chip, live region) and Cancel. A read link fills the fields and closes it; the player still presses Join. A refused camera shows `CameraDeniedCard` (`Surface`, title, body, "Open settings" compact secondary once Android will not ask again).

![Waiting panel with the QR code](img/android/netplay-host-qr.webp)
![Waiting panel in landscape: the QR beside the values](img/android/netplay-host-qr.landscape.light.webp)
![The scanner](img/android/netplay-scan.webp)
![The scanner, after a code that is not a join link](img/android/netplay-scan.wrong.webp)
![The camera was refused](img/android/netplay-scan-denied.webp)
![Refused for good: the way to Settings](img/android/netplay-scan-denied.settings.webp)

---

## In-game pause sheet

**For:** the menu over a paused game. **Use when:** RetroArch would open its menu (Back, the skin's menu button, a pad's menu combo): `GameActivity.onExternalMenuRequested` opens `PauseSheet` instead (`game/GameActivity.kt`, `showPauseSheet`), in the game's own process, re-reading the theme each time.
**Built from:** `PauseSheet` (`game/PauseSheet.kt:298`), layouts from `pauseLayout` (`game/PauseLayout.kt`): PHONE (a bottom sheet under the game, dragged by its handle), LANDSCAPE (full screen, two columns), PANEL (tablet: a side panel, the game visible), TABLETOP (bottom half).
- Header card over the game: title (`Title` 17sp white), "playing for", on a `#99000000` 20dp-radius card; save states strip.
- Big buttons 56dp, 16dp radius: Continue (`Accent`), Restart (`Raised`); Save / Load row with a slot slider.
- Action tiles (`pauseTiles`, `game/PauseTiles.kt:32`), 4 columns upright, 5 otherwise: Fast forward, Slow motion, Screenshot, Shader, Graphics (3D consoles), Screens (NDS), Audio, Controller (Wii), Change skin, Edit skin, Touch controls, RetroArch menu, Quit (no speed, skin edit or RetroArch menu while playing together). Each `ActionTile` (`:1116`): a 60dp face, 18dp radius, `Surface2` (on: `AccentSoft` + 1.5dp `AccentBright`; warn, muted audio or Quit: `DangerBg` + `Danger`), 22dp icon, a label on up to two lines that shrinks to 8sp rather than break a word.
- Sub-pages: States, state options and delete, Shader, Graphics, Screens, Skin, Controller (Wii). Warnings (hardcore, netplay pause off) in `WarnBg` banners.
*No screenshot: the pause sheet needs a game running, which the capture emulator (an x86_64 AVD running the release build's ARM cores through translation) could not start. Capture it on a device when this entry is next touched.*

### Graphics page (issue 1531)
**For:** the game's graphics settings while it runs, and *Find the best settings*. **Use when:** the console's core has graphics settings and the game is not played together (both players must run the same).
**Built from:** `GraphicsPage` (`game/GraphicsPage.kt`), state in `GameGraphics`: subtitle "Saved for this game", the `GraphicsRows` of the game (falling back to the console's), each opening `GraphicsChoices` in place. A value the core applies live changes the picture at once; one that needs a restart shows a `WarnBg` note with "Restart now" (the game is saved and comes back where it was) or, when it cannot resume (hardcore, a starting point), "applies the next time".
- *Find the best settings*: a `Section` title, a `Small` description and a `PrimaryButton`. Running: "Testing 1 of 3…" and Cancel. Result: "Recommended: …" (Body 15sp), "Now: …" and the reason (`Small`), then "Apply to this game" (`PrimaryButton`), "Apply to all <console> games" and Cancel, each apply button only when it would change something (nothing would: Close alone). Failed: one line in `WarnText` and Close. Off (hardcore, achievements on, a core whose resolution needs a restart): the reason in `Small` instead of the button.
![The Graphics page](img/android/graphics-page.webp)
![A change that needs a restart](img/android/graphics-page.restart.webp)
![Testing](img/android/graphics-page.testing.webp)
![The result](img/android/graphics-page.result.webp)
![Nothing to apply](img/android/graphics-page.result-none.webp)
![Off while achievements are on](img/android/graphics-page.achievements.webp)
![Failed](img/android/graphics-page.failed.webp)

### Wii controller (issue 1519)

**For:** the controller a Wii game plays with, picked while it runs. **Use when:** a Wii game on `dolphin`, out of a game together. **Built from:** `WiiControllerPage` and `WiiControllerButton` (`game/WiiControllerPage.kt`), the button placed by `WiiControllerKey` (`game/WiiControllerKey.kt`), applied by `GameActivity.applyWiiController`.
- **Two ways in:** the Controller key, right under the skin's menu key at its size, a quarter of its height below it, in every layout and colour; and the pause sheet's Controller tile (the way in from a gamepad). The bundled Wii packages draw that key themselves, the menu key's twin with the Wii Remote glyph (`controllerKey` in `tools/skins/Skin.dc.html`, the controls moved down to make room in the phone's landscape layouts; the build stops if it covers a control), and `WiiControllerButton(drawn = true)` only takes its touches over it, on the package's own pages (the skin folder's `wii_controller_key` names them). On any other page or skin it draws the key itself, a pill in `#99000000` with `Icons.WiiRemote`, under the menu key when that covers no control and not the game, else beside it, and in the window's top right corner (44dp) when the overlay has no menu key. The touches are taken over 44dp at least around the key. Shown while the on-screen controls are, named once by a toast the first time. The button opens the pause sheet straight on its page, and leaving that page resumes the game.
- **The page:** `RadioCard`s on `Raised`: "Automatic (recommended)" first, its line naming what it picked for this game; then the Wii Remote and Nunchuk, the Wii Remote sideways, the Wii Remote upright, the Classic Controller and the GameCube controller, each with one line. A controller the game's table says it refuses adds a `WarnBg` note ("This game doesn't accept this controller."), and is still allowed. Under them, side by side: "On screen" (the controls of the picked controller's skin, drawn small) and "On a real Wii" (line art of our own, how it is held, the screen pointed at in `AccentBright` dashes). Then Resume (`PrimaryButton`).
- **Applied on resume:** the device is plugged into player 1's port while the game runs (the engine's `SET_PORT_DEVICE`), the pointer moved to suit it, and the skin redrawn for it: each controller has a package of its own (`WII_SIDEWAYS`, `WII_REMOTE`, `WII_CLASSIC` beside `WII`, every colour; the upright remote's A, B, 1 and 2 on the Classic Controller's a, b, y and x places), the GameCube controller plays `WII_GAMECUBE`, the GameCube's skin with the Controller key (its own colours and Dark). The choice is kept for the game; the console's "Controller" setting stays the default for the others.

![The Controller page on Automatic](img/android/wii-controller.webp)
![A controller the game refuses](img/android/wii-controller.refused.light.webp)
![Wide](img/android/wii-controller.landscape.webp)
![The Controller key on a skin of the player's own](img/android/wii-controller-button.webp)

---

## On-screen controls

The controls of a skin are drawn by the skin renderers (`launch/OpenEmuxSkinRenderer.kt`, `SkinRenderer.kt`, `ImportedSkinRenderer.kt`), written as a RetroArch overlay by `launch/OverlayWriter.kt` and moved by the engine, not by Compose.

### Analog stick

**For:** steering with a thumb. **Use when:** a console has a stick; every skin whose stick has a knob gets this, with nothing in the skin file. **Built from:** `StickTravel` and `OverlayWriter.staged` / `arrow`; the engine's `input/input_overlay_stick.c`.
- **Rest:** the knob centered in its well, no arrow.
- **Held:** the knob follows the thumb past the well, up to 1.2 times the well's radius (at least 48dp, at most twice the radius), and the analog value peaks there. It is drawn over the controls it reaches and does not press them. Near the screen's edge it stops before it is cut.
- **Arrow:** shown from 12% of the travel on, just outside the knob, turned to the push: a white notched arrowhead with a dark outline, so it reads on light and dark skins, 0.46 of the well's radius across. It belongs to the app, not to the skin, and has no animation.
- **No knob image:** the stick steers inside its frame, with no moving knob and no arrow.

![Nintendo 64 stick at rest, pushed a little, at the limit, past it, at the screen's edge and up](img/android/on-screen-stick.webp)

---

## Sheets, dialogs, toasts and banners

### OeSheet
**For:** every bottom sheet. **Built from:** `OeSheet` (`ui/PadWindows.kt:33`): Material `ModalBottomSheet`, `Sheet` container, always fully expanded (`skipPartiallyExpanded`), content scrolls with focus margins, its own pad scope (focus lands inside on open and returns to the opener on close), `SheetBarIcons()` sets the system bar icons to the app's theme. Content convention: 20dp side padding, 28dp bottom, `Title` 22sp heading, `Small` lead, a `Card` of `ListRow`s or full-width buttons 12dp apart.
![OeSheet](img/android/sheet.webp)

### OeConfirmDialog
**For:** confirming a destructive action. **Built from:** `OeConfirmDialog` (`ui/PadWindows.kt:63`): Material `AlertDialog` on `Sheet`, `Title` 20sp, `Small` body, confirm `TextButton` in `Danger` (`Section`), dismiss in `Text`; the pad lands on dismiss first. Over the library, `ModalPadButtons()` swallows X, Y, L1/R1, Select and Start so they cannot reach the list behind.
![Remove confirmation dialog](img/android/confirm-remove.webp)

### Toasts and pills
Two kinds coexist: the app's own `toastPill` (`ui/ArtworkSync.kt:240`: 48dp, 14dp radius, `Divider` fill, 24dp black shadow at 45%, 18dp icon, `Body` 14sp) for "Labels ready" (3 s) and the transfer chip, and Android system `Toast.makeText` for everything else (34 calls, e.g. "no Wi-Fi", state deleted, offer expired). No Material `Snackbar` is used.
![The toast pill](img/android/toast-pill.webp)

> **Gap A-09.** Transient messages use two systems: the themed `toastPill` and 34 plain system `Toast`s, which ignore the app's theme, fonts and the gamepad layout and cannot carry an action. **Recommended:** one in-app message host (the `toastPill` with an optional action) for all transient feedback, or a documented split (system `Toast` only where no app window is in front).

### Banners and pills on the shelf
`UpdateBanner` (`ui/UpdateBanner.kt:54`): `AccentTint`, 1dp `AccentSoft` outline, 16dp radius, download icon, title and installed version, "Not now" and update buttons. `ArtworkSyncPill`: 44dp min, 14dp radius, `Surface` (failed: `WarnBg` and `Warn` outline), an 18dp spinner or icon, a 3dp `AccentBright` progress line along the bottom.

### Emulators' banner (issue 1393)
**For:** getting and updating the emulators where the games are, so a player who does not know what a core is never meets a library that cannot play. **Built from:** `CoreBannerFace` (`ui/CoreBanner.kt`), stateless, in `UpdateBanner`'s look: `AccentTint` with a 1dp `AccentSoft` outline (failed: `WarnBg` and `Warn`), a 16dp radius through `.themed`, a 24dp `Download` icon (failed: `Alert`; running: a 22dp spinner), a `Section` title over one `Small` line, then the buttons right-aligned: an optional `SecondaryButton` and the `PrimaryButton`, both 48dp high and gamepad-focusable; while running, no button (an update keeps "Cancel") and a 3dp `AccentBright` progress line along the bottom; `liveRegion = Polite`. One banner at a time, most pressing first: a download running or stopped, the emulators to download, an update running or stopped, the updates found. **Where:** `ShelfCoreBanner` in the shelf header, phone and tablet, after the artwork sync pill (it replaced the setup pill and the emulator updates pill): "Download emulators to play" for the consoles with games and no emulator at all, and "Emulator updates available" with "Not now" and "Update all" for what the check at every start found. `ConsoleCoreBanner` under a console page's title (not All, Favorites or Search, tabletop included): while the console cannot play (none of its cores on the device), "This console's emulators aren't downloaded" with every buildbot core it lists (never one downloaded only on request, never OpenEmux's own); once one is there the others are a choice in its settings, not a banner. Otherwise "Updates for this console's emulators" with "Not now" and "Update". "Not now" hides the update offer everywhere until the next start; a pressed button hands the pad's focus down before it goes. **Big Picture / desktop:** not shown there (the desktop downloads its cores at first boot; its own issue).
![Emulators' banner: shelf, download](img/android/core-banner.shelf.webp)
![Emulators' banner: console page, download](img/android/core-banner.console.webp)
![Emulators' banner: updates found](img/android/core-banner.updates.webp)
![Emulators' banner: downloading](img/android/core-banner.running.webp)
![Emulators' banner: failed](img/android/core-banner.failed.webp)

### Update emulators (issue 1361)
**For:** bringing the emulators already on the device up to the libretro buildbot's builds, never silently. **Built from:** `EmulatorUpdatesSheet` / `EmulatorUpdatesBody` (`ui/EmulatorUpdatesScreen.kt`), an `OeSheet` opened from Settings › General › "Update emulators" (a `ListRow` whose second line follows the state: idle, "Checking…", "N updates · size", "Everything is up to date", "Updating · d of t", the failure; "No emulators downloaded yet" and disabled before any core is on the device, disabled while "Download all" runs) and offered on the shelf and the console pages by the emulators' banner (above), checked at every start. The sheet: `Display` 28sp title, then by state: a spinner with "Checking for updates…"; found: `Small` lead, a `Card` of rows (the core, "<name> system files", "Emulator info") with each size in `Caption`, the total ("Wi-Fi is best."), an `Info` note on a `Surface` box about save states, `PrimaryButton` "Update" (initial focus) and `SecondaryButton` "Not now"; running: the percentage, "d of t", the 6dp bar and "Cancel" (as `SetupProgress`); failed: a `WarnBg` banner with the download's words and "What was already updated stays…", `PrimaryButton` "Try again"; current: an `OkBg` banner ("N emulators updated" over "Everything is up to date"). The buildbot source line closes it.
![Sheet: updates found](img/android/emulator-updates.found.webp)
![Sheet: updating](img/android/emulator-updates.running.webp)
![Sheet: failed](img/android/emulator-updates.failed.webp)
![Sheet: up to date](img/android/emulator-updates.current.webp)

---

## Empty, loading and error states

| State | Look | Where |
|---|---|---|
| Empty library | `EmptyState`: 64dp `Surface` badge with the cart icon in `AccentText`, `Title` 20sp, `Small` body, full-width "Import ROMs" primary, `readingWidth` | Shelf |
| Nothing played | `EmptyState` without action | Recent |
| No match / no results | `Small` line, "Clear" secondary when facets are on (`EmptyList`) | Games page |
| Nothing picked | `PanePlaceholder` | Library and Settings panes |
| Library loading | Header without counts, no cards, no spinner (counts never read "0 consoles") | Shelf, games page, Recent |
| Launching | `LaunchingOverlay` (`ui/AppNav.kt:661`): `Bg` at 90%, the cartridge 220 x 140dp, an 18dp spinner and the stage ("Starting core", "Downloading core", with a linear bar), "Cancel" after 1 s | Over everything |
| Launch problem | `LaunchProblemSheet` (`:715`): missing BIOS (Import BIOS / Play anyway), failed (message, "Show details" monospace 11sp on `Surface2`, max 220dp), ended on its own (Try again), patch without base, together ended | Sheet |
| Uncaught error | `AppErrorSheet` (`:771`): title, body, details, "Back to the library" | Sheet |
| Inline errors | `OeTextField` `Danger` outline, `ErrorLine` in `Danger` (live region), `DangerBg` cards | Join, accounts |
![EmptyState](img/android/empty-state.webp)

![Empty shelf on a fresh install](img/android/shelf-empty.webp)
![Missing BIOS sheet at launch](img/android/launch-missing-bios.webp)

---

## Gamepad layout

### Input mode
**For:** switching the UI between touch and controller. **Built from:** `InputMode` (`ui/Gamepad.kt:95`) and `ControllerLayoutPref` (`ui/ControllerLayout.kt`: `auto` default, `always`, `never`). `padLayout` (the gamepad layout: larger targets, the L1/R1 pills, the filter pager) is on when a controller is connected (`auto`) or always. `gamepad` (the focus look and hint bar) is on in the gamepad layout, or after any pad press until the next touch. When the layout turns on, the app leaves touch mode so the screen's initial item shows focus at once.

### Focus (issue 951)
**Built from:** `Modifier.gamepadFocus(corner, scale, background, mat)` (`ui/Gamepad.kt:356`). No ring and no glow: the focused item's background turns to the focus fill (`focusFill`, `ui/Theme.kt:111`): `AccentSoft` over a plain background, one step deeper (`#4E3A8C` dark / `#D3C2FB` light) over an already selected `AccentSoft` or `AccentTint`, `AccentFocus #5B21B6` over an accent button. Art items (shelf cards, tiles, state tiles) get a plate 6dp outside them (`FocusMat`) and scale up (1.02 cards, 1.04 to 1.05 tiles). Fades in 120 ms. Only shown in gamepad mode. In the gamepad layout a tap also moves focus there.
- Scrolling: lists keep the focused item 24dp from the edges plus the tab bar and hint bar (`MarginFocusScroll`, `FocusMargin`); sideways rows keep it centered (`CenteredFocusScroll`) or bleed 20dp so the plate is never clipped (`FocusRow`).
- Focus memory: each screen restores its focused item when it comes back (`restorableFocus`, `RememberRowFocus`); lists hold focus at their last item instead of jumping onto the tab bar (`holdFocusAtEnd`).
- Not focus stops: back arrows, the search toggle, favorite and share on details, console chips: their pad buttons already do them (issue 701).

### Buttons
`GamepadButtons` (`ui/Gamepad.kt`) registers each screen's L1, R1, X, Y, Select, Start, L2, R2 and hints on a stack (`GamepadBus`); the top screen wins, sheets push their own. App-wide: Start opens Settings, L1/R1 walk the tabs. Library: A details, X favorite, Y options, Start select, Select search, L1/R1 console. Details: A Play/Continue, X favorite, Y share, L1/R1 the console's previous/next game, B back. Keys handled by `PadRouter` (`ui/PadRouter.kt`): D-pad, A/B/X/Y, L1/R1/L2/R2, Select, Start, Mode, plus media keys.

### Hint bar
**For:** naming what the buttons do. **Built from:** `HintBar` (`ui/Gamepad.kt:687`): 40dp (`HintBarHeight`), `Bg` at 94% (opaque on the tab bar), a 1dp `Surface2` divider, centered, items 14dp apart; each a `PadBadge` (22dp tall, 11dp radius, `Raised`; the confirm position filled `AccentBright` with white) and a `Caption` 12sp label in `Muted`. Faces follow the pad in use (Xbox, PlayStation glyphs drawn on a canvas, Nintendo, or forced by "Button labels"), the confirm position stays in the accent whatever its letter. Too many hints shrink together (`shrinkToFit`). Fades in 120 ms.
![HintBar](img/android/hint-bar.webp)

### TV and landscape
The app is listed on the Android TV launcher (issue 926). A TV-sized window has a non-compact width, so it gets the tablet rail with the logo; there is no TV-specific code path beyond the window rules and the gamepad layout.

### How it mirrors Big Picture
The desktop's Big Picture mode (`docs/BIG_PICTURE.md`) copies this app: its palette is "the Android app's dark one, always", its focus is the same issue 951 fill and plate, its shelf colors are copied from `Console.kt`, its hint bar is centered "as on Android" with the confirm key filled in the accent, and its pages repeat the Android ones (rail with logo, Shelf with the "N consoles · M games" line, list | detail games page, Recent with 12 games, Import, Settings list | pane, the launch splash, the pause menu with the same tiles). Differences: Big Picture is always dark (Android follows the theme), scales everything from the window height x "Text size" (Android uses dp and the system font scale), uses LT/RT for range selection and View for an on-screen keyboard, and has playlists on the shelf (Android has none).

---

## Touch targets

The rule: `MinTouchTarget = 48.dp`, "the least a tappable control measures, spacing included" (`ui/Gamepad.kt:294`, issue 928). Where a control is drawn smaller, its hit area stays 48dp (`ChipHit` around 36 to 40dp chips; the pager steps `StepSize`). `PadTarget = 44.dp` is the gamepad layout's minimum for focusable items. `Dp.dense` never takes a 48dp row below 48dp. Sizes in the code: icon buttons 48dp, primary/secondary 52 to 54dp, compact secondary 40dp, list rows 50 to 64dp, chips 48dp hit, view toggle buttons 44 x 42dp in a pill with 3dp inset and 4dp spacing (48dp with spacing), pause tiles 60dp faces.

> **Gap A-10.** Several tappable controls are below the 48dp rule without a larger hit area: `BackLink` (min 44dp, `ui/Components.kt:387`), the detail tabs (min 44dp, `ui/GameDetailTabs.kt:89`), the library `SearchField` (44dp), the update banner's "Not now" (min 44dp), `ArtworkSyncPill` (min 44dp), the compact secondary button (40dp), the "Select all" pill (40dp) and text links outside the gamepad layout (`linkTarget` adds height only when `padLayout`, `ui/Gamepad.kt`). **Recommended:** give each a 48dp hit area (as `ChipHit` does) while keeping the drawn size, and apply `linkTarget` in the touch layout too.

---

## Internationalization

- All UI text comes from string resources, split by area: `res/values/strings_*.xml` (17 files: about, achievements, artwork, carryover, cheats, data, gamepad, game, library, metadata, netplay, settings, share, skin_editor, skin_layouts, skin_paint, theme). English base: 1695 `string` / `plurals` entries.
- Eight languages (`AppLocale.LANGUAGES`, `AppLocale.kt`): English, Deutsch, 日本語, Français, 简体中文, Português (Brasil), Español, தமிழ் (`values-de`, `-ja`, `-fr`, `-zh-rCN`, `-pt-rBR`, `-es`, `-ta`), each with 1694 entries. The language is picked in Settings (an app-level choice over the system's), shown as flag + name.
- Plurals through `countString` (`ui/Components.kt`), which sends 0 to the plural form (CLDR files 0 under "one" in Portuguese and French). Dates through `formatAgo` with the locale's best "d MMM" pattern; counts through a locale `NumberFormat`.
- Long words: pause tile labels shrink to 8sp rather than split a word (German, Tamil); `FitText` and `shrinkToFit` keep titles and the hint bar on one line.
- Literal strings in Compose are brand or sample names only ("OpenEmux", "BIOS", "ScreenScraper", the theme preview's sample game).

---

## Differences from desktop

| Topic | Desktop (GTK4 / libadwaita) | Android |
|---|---|---|
| Colors | Adwaita named colors and the system accent (`style.css` uses `@accent_bg_color`) | Own `Oe` tokens, fixed violet `#7C3AED` accent, no dynamic color |
| Fonts | The system UI font through Adwaita classes (`title-1`, `heading`, `caption`...) | Inter and Space Grotesk bundled, own `Type` scale |
| Focus | Keyboard focus outline (2px accent, `style.css:122`) in the normal window; fill and plate only in Big Picture | Fill and plate (issue 951) whenever the pad is in use |
| Navigation | `Adw.NavigationSplitView` sidebar + content, header bars | Bottom tab bar or rail, full-screen pages, fades between them |
| Game details | Detail view of the desktop window | Tabs Summary / Info / Artwork / File / Personal; pane on wide tablets |
| Collections | Playlists on the sidebar and the Big Picture shelf | None |
| Pause | Big Picture's full-screen pause window over RetroArch | `PauseSheet` in the game's process: sheet, full screen, side panel or bottom half |
| Feedback | `Adw.Toast` / `Adw.Banner` | Own `toastPill`, system `Toast`, own banners |
| Sizing | Adwaita metrics; Big Picture scales by window height x Text size | dp with the system font scale, plus a user theme's scales |
| Theme files | Same theme format (`docs/THEME_FORMAT.md`) | Same format; ignores the desktop-only keys |
