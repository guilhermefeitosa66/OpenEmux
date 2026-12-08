# OpenEmux lookbook

This is how OpenEmux looks and behaves, with pictures, on each of its surfaces: the desktop app, its Big Picture mode and the Android app. It is a snapshot of the design system as the code has it today, plus the standard for the patterns the app does not have yet but will need. Read it before building any UI, and point to it in review.

The code wins. Every value here cites the file it comes from; when the two disagree, the page is out of date, and the pull request that notices fixes it. Where the app breaks its own rule, the page says so next to the rule (a **Gap**) instead of pretending otherwise.

## The rules

1. **Stock components first.** On the desktop, a stock libadwaita widget or style class before custom code or CSS ([GNOME HIG](https://developer.gnome.org/hig/)). On Android, the app's own composables (`PrimaryButton`, `OeTextField`, `EmptyState`...) before a new one, and Material 3 behind them. In Big Picture, the widgets in `src/openemux/ui/bigpicture/`. A new component is the last resort.
2. **Theme roles, never hard-coded colors.** Adwaita's named colors on the desktop, the `Oe` palette on Android, the Big Picture palette in Big Picture. Light, dark, the accent color and user themes must all keep working. The few deliberate exceptions are listed in [foundations.md](foundations.md#1-color-roles); a new one needs the same kind of reason.
3. **Existing tokens for size, space, shape, type and motion.** Use the values in [foundations.md](foundations.md); do not add a new font size for emphasis (use a style class), a new radius or a new spacing step.
4. **One right way to tell the user something.** Toast, banner or alert dialog, chosen by the situation ([patterns.md](patterns.md#telling-the-user-something)).
5. **Without a mouse.** Every action reachable by keyboard and gamepad, with a visible focus; every icon-only control with a tooltip and an accessible label.
6. **Every width and orientation.** Desktop down to 360 px wide; Android phone portrait and landscape, tablet, the gamepad layout.
7. **Every surface the feature reaches.** A desktop feature says what it does in Big Picture and, if the Android app has it, on Android, even when the answer is "not shown there".
8. **Plain words.** Sentence case, literal names, a real ellipsis "…" on items that open a dialog, every string translated in all eight locales ([foundations.md](foundations.md#8-writing)).
9. **The lookbook moves with the code.** A pull request that adds a component or pattern adds its entry and a screenshot here; one that changes a component updates its entry; one that fixes a gap deletes it.

## Pages

| Page | What it covers |
|---|---|
| [foundations.md](foundations.md) | Shared tokens per surface: color roles, spacing, radii, type, elevation, motion; iconography; writing; accessibility; breakpoints; right-to-left. |
| [desktop.md](desktop.md) | The libadwaita app: window structure, library views, cards, menus, game details, dialogs, settings, themes, onboarding, empty states. |
| [big-picture.md](big-picture.md) | The TV-distance, gamepad-first mode: navigation model, sizes, focus, every page and component, and its relation to the Android gamepad layout. |
| [android.md](android.md) | The Compose app: theme, navigation, window sizes, components, library, settings, share, netplay, pause sheet, gamepad layout, touch targets. |
| [patterns.md](patterns.md) | Interaction patterns per surface: loading, errors, offline, confirmation, undo, wizards, forms, search, onboarding, badges, long lists, drag and drop, selection, tablets, RTL, reduced motion. Patterns with no instance yet are marked "standard, no instance yet". |
| [gaps.md](gaps.md) | Every gap found, grouped by theme, with the recommended fix. |
| [UX_REVIEW.md](UX_REVIEW.md) | How to review a UI change against this lookbook, by hand or with an agent. |

Background that these pages do not repeat: [PRODUCT.md](../PRODUCT.md) (vision, principles, non-goals), [BIG_PICTURE.md](../BIG_PICTURE.md) (why Big Picture is built the way it is), [THEME_FORMAT.md](../THEME_FORMAT.md) (the theme file every surface reads).

## Which one do I use?

The common needs, per surface. Each name links to its entry.

| Need | Desktop | Big Picture | Android |
|---|---|---|---|
| Say something happened | `Adw.Toast` ([patterns](patterns.md#telling-the-user-something)) | [Toast](big-picture.md#toast) | toast pill ([android](android.md#sheets-dialogs-toasts-and-banners)) |
| Something is running or still true | `Adw.Banner` / task banner ([patterns](patterns.md#long-running-background-tasks)) | [Task banner](big-picture.md#task-banner) | [Banners and pills](android.md#banners-and-pills-on-the-shelf) |
| Ask before destroying | `Adw.AlertDialog` with a destructive response ([patterns](patterns.md#destructive-confirmation)) | [Confirmation dialog](big-picture.md#confirmation-dialog) | `OeConfirmDialog` ([android](android.md#sheets-dialogs-toasts-and-banners)) |
| Nothing to show | `Adw.StatusPage` with the action that fixes it ([desktop](desktop.md#empty-states)) | [Empty state](big-picture.md#empty-state) | `EmptyState` ([android](android.md#empty-loading-and-error-states)) |
| Loading | spinner or progress ([patterns](patterns.md#loading)) | [Cover sync page](big-picture.md#cover-sync-page-tasks), [patterns](patterns.md#loading) | [patterns](patterns.md#loading) |
| A setting | a stock row in an existing `Adw.PreferencesGroup` ([desktop](desktop.md#settings)) | [Settings](big-picture.md#settings) | [Settings](android.md#settings) |
| A list of games | [Library](desktop.md#library) | [Components](big-picture.md#components) | [Library](android.md#library) |

When the table and a page disagree, the page has the detail.

## Across surfaces

The same component on each surface. The HTML lookbook (`make lookbook`) builds its "Components across surfaces" page from this table, with each entry's first picture side by side; a component one surface does not have says so in its cell.

| Component | Desktop | Big Picture | Android |
|---|---|---|---|
| Navigation | [Split view and console sidebar](desktop.md#split-view-and-console-sidebar) | [Rail](big-picture.md#rail) | [Main tabs (bottom bar)](android.md#main-tabs-bottom-bar) |
| Library home | [Main window](desktop.md#main-window) | [Shelf and shelf card](big-picture.md#shelf-and-shelf-card) | [Shelf](android.md#shelf) |
| Games of a console | [Cartridge Grid](desktop.md#cartridge-grid) | [Games page](big-picture.md#games-page) | [Games page](android.md#games-page) |
| List view | [Table](desktop.md#table) | [Games page](big-picture.md#games-page) | [Games page](android.md#games-page) |
| Game details | [Game details dialog](desktop.md#game-details-dialog) | [Game details](big-picture.md#game-details) | [Game details](android.md#game-details) |
| Search | [Search bar](desktop.md#search-bar) | [On-screen keyboard](big-picture.md#on-screen-keyboard) | [Search](android.md#search) |
| Selection | [Selection bar](desktop.md#selection-bar) | [Games page](big-picture.md#games-page) | [Selection mode](android.md#selection-mode) |
| Toast | [Toasts](desktop.md#toasts) | [Toast](big-picture.md#toast) | [Toasts and pills](android.md#toasts-and-pills) |
| Task progress | [Banners](desktop.md#banners) | [Task banner](big-picture.md#task-banner) | [Banners and pills on the shelf](android.md#banners-and-pills-on-the-shelf) |
| Destructive confirmation | [Alert dialogs](desktop.md#alert-dialogs) | [Confirmation dialog](big-picture.md#confirmation-dialog) | [OeConfirmDialog](android.md#oeconfirmdialog) |
| Empty state | [Empty states](desktop.md#empty-states) | [Empty state](big-picture.md#empty-state) | [Empty, loading and error states](android.md#empty-loading-and-error-states) |
| Settings | [Preferences dialog](desktop.md#preferences-dialog) | [Settings](big-picture.md#settings) | [Settings](android.md#settings) |
| Input settings | [Preferences dialog](desktop.md#preferences-dialog) | [Input settings](big-picture.md#input-settings) | [Settings](android.md#settings) |
| Import | [Import flow](desktop.md#import-flow) | [Import page](big-picture.md#import-page) | [Import](android.md#import) |
| Share nearby | [Share Nearby](desktop.md#share-nearby) | not shown there | [Share nearby](android.md#share-nearby) |
| Hint bar | [Tip bar and key hints](desktop.md#tip-bar-and-key-hints) | [Hint bar](big-picture.md#hint-bar) | [Hint bar](android.md#hint-bar) |
| Buttons | [Header bars](desktop.md#header-bars) | [Buttons](big-picture.md#buttons) | [PrimaryButton](android.md#primarybutton) |
| Text field | [Search bar](desktop.md#search-bar) | [Text entry](big-picture.md#text-entry) | [OeTextField](android.md#oetextfield) |

## Writing an entry

Every component or pattern entry has the same shape, so a reader (or an agent) finds the same things in the same place:

```markdown
### <Name>
**For:** what it is for. **Use when / not when:** ...
**Built from:** widget or composable, CSS classes, `path/to/file.py` (class or function).
**States:** default, hover, focus (keyboard / gamepad), disabled, loading, error, empty: the ones that apply.
![<alt text>](img/<surface>/<slug>.webp)
> **Gap <ID>.** What breaks the rule today. **Recommended:** the fix.
```

A gap also goes in [gaps.md](gaps.md) under its page, with the next free ID.

The picture is **generated, not taken by hand**: a new desktop or Big Picture component gets a scene in `tools/lookbook_scenes.py` (its slug is the image path, `desktop/<slug>`), a new Android component a preview test in `openemux-android` (`src/test/java/com/openemux/mobile/ui/lookbook/`). Then `make lookbook-shots ONLY='desktop/<slug>'` or `make lookbook-android` writes the image, its light variant and its other states, and the entry links the base image. A hand capture is the exception, for a state no gallery can reach; `gallery.json` marks it `capture` and the entry says why.

## Browsing it

`make lookbook` builds the HTML lookbook into `build/lookbook/` (not committed; it is rebuilt from these pages and the images in seconds) and `xdg-open build/lookbook/index.html` opens it, offline. It has every page of this folder with a sidebar and a search box, every image with its variants (state, light and dark, ready-made themes, phone layouts) and a light/dark switch for all of them, the color tokens drawn as swatches, the spacing, radius and type scales drawn to size, the gaps marked, and a [Components across surfaces](#across-surfaces) page with the desktop, Big Picture and Android versions side by side. The Markdown stays the source: edit the pages here, never the HTML.

## Screenshots

The images under `img/` come from three generators, recorded per file in `img/gallery.json`:

| Generator | Images | Command | Where it runs |
|---|---|---|---|
| `gallery` | `desktop/`, `big-picture/`, `foundations/`, `patterns/` | `make lookbook-shots` (`ONLY='<glob>'` for some) | Your own devbox: the real `OpenEmuxWindow` over a throwaway home with the demo library, put in each state by `tools/lookbook_scenes.py` |
| `compose` | `android/` components | `make lookbook-android` | The JVM (Robolectric + Roborazzi in `../openemux-android`), no emulator |
| `capture` | full Android screens that need the app's data, states that need a running game or a second device | by hand, as below | An emulator or the devbox |

- **Fictional content only**: the demo library (`tools/demo_library.py`), never a real library, no accounts signed in.
- **English locale.** The base image `<slug>.webp` is the dark theme; `<slug>.light.webp` the light one; other variants are `<slug>.<variant>.webp` (a ready-made theme such as `nord`, a state such as `hover`, a layout such as `landscape`). The HTML lookbook groups them under the base image.
- **TrueColor, lossless**: WebP lossless, never PNG8 or a reduced palette. Desktop at 1x and 1280 × 800; Big Picture at 1280 × 720; Android phone portrait at 1080 px wide or the component's own size.
- **The window itself**: no fake title bar, frame or device chrome added around a capture.
- **Reproducible only where they are generated**: fonts differ between machines, so desktop images come from the devbox and Android ones from Robolectric's renderer, never from a desktop session.
- **A hand capture** (`capture`): desktop in your own devbox (`make devbox-shot`), never on your screen; Android in an emulator (the pipeline's `emulator-lock.sh` for agents); then add the file to `gallery.json` with `"generator": "capture"` and the reason.

### Visual regression

Every image is committed, so a pull request that changes a component shows the image diff on GitHub once its author reruns the gallery. `make lookbook-check` renders every scene into a temporary folder and lists the images that differ from the committed ones (beyond antialiasing); the [UX review](UX_REVIEW.md) starts from that list.

Some entries have no screenshot because the state needs something a capture environment does not have (a running game, a second device on the network); the entry says so.
