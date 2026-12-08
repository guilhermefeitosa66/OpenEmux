# UX review

How to check a UI change against the [lookbook](LOOKBOOK.md) before asking for review. It works the same by hand or through any coding agent: the steps are commands and a checklist, not a tool. (In this repository the local `ux-review` skill runs it for Claude Code.)

Run it on any pull request or branch that changes what a user sees: `src/openemux/ui/` (desktop and Big Picture), `style.css`, the theme engine, strings in `src/openemux/i18n/locales/`, or the Android app's `pkg/android/openemux/`.

## 1. Read the change

1. List what the diff touches: `git diff --stat origin/develop...HEAD` (Android: `origin/openemux-mobile`). For a pull request already merged, review its merge commit (`git show --stat <sha>`) and keep its parent (`<sha>^`) at hand: a problem the parent already had is a pre-existing gap, not a finding against the change. Note every screen, dialog, row, card, menu, string and style class it adds or changes.
2. For each one, find its entry in the lookbook (the surface page, [patterns.md](patterns.md), [foundations.md](foundations.md)). Write down which entries apply and which parts of the change have **no** entry: those are "new component" findings (step 4).
3. Ask which surfaces the feature reaches: a desktop change says what it does in Big Picture, and on Android when the app has the same feature (rule 7).

## 2. Run it

Never on your own screen and never on a real library.

**Start from the gallery.** The lookbook's images are generated from the real components (`tools/lookbook_gallery.py` for the desktop and Big Picture, the Compose previews for Android), so the first comparison is mechanical:

```bash
make devbox-up
make lookbook-check            # renders every scene of the branch; lists the images that differ from docs/design/img
make lookbook-shots ONLY='desktop/<slug>*'   # rewrite the ones the change is meant to move, then look at the git diff
make lookbook-android          # Android: the Compose previews of ../openemux-android (or ANDROID=<worktree>)
make lookbook && xdg-open build/lookbook/index.html   # browse the result, light and dark, with every variant
make devbox-down               # when done
```

An image that changed and the change did not mean to touch is a regression finding. An image the change meant to move is compared, old against new, with the checklist in step 3 (GitHub shows both side by side in the pull request once the new images are committed). A new component with no scene or preview is a "new component" finding (step 4): the pull request adds the scene (`tools/lookbook_scenes.py`) or the preview test (`openemux-android`, `src/test/java/com/openemux/mobile/ui/lookbook/`).

**Then what the gallery cannot reach.** States that need a running game, a second device or a flow through several screens are looked at in the running app:

- **Desktop and Big Picture**, in your own devbox, from the checkout under review:
  ```bash
  ./devbox/devbox.sh exec env DEVBOX_REPO="$PWD" sh -c '/usr/bin/python3 tools/demo_library.py "$HOME/games/demo" --configure'   # the box's home, not yours
  make devbox-app
  make devbox-shot OUT=/tmp/review/<name>.png WIN=1     # each state you need
  make devbox-xdo CMD='key 95'                          # Big Picture (F11, by keycode)
  make devbox-res RES=360x800                           # narrow
  ```
  Driving the devbox: send F11 by keycode (`make devbox-xdo CMD='key 95'`), wait 1 to 3 s after a key before capturing (the screen redraws late), and resize the window itself after `devbox-res` (`xdotool windowsize`), since the screen change does not resize an open window. Point the library at a folder outside your home when a capture shows its path, and give the device a name (Settings, Share nearby) so the host's name stays out of the pictures.

  Set the English locale and the dark theme before starting (Settings, or with the app stopped `ConfigManager.set_locale("en")`, `set_theme("dark")` and then `flush()`, since the theme is saved lazily). Look at the light theme too when the change touches color.
- **Android**, in an emulator (agents in this repository: the pipeline's `emulator-lock.sh`), with a debug build of the branch, the demo library pushed, `cmd locale set-app-locales com.openemux.mobile --locales en-US`; portrait, landscape, and a tablet when the screen has a two-pane layout. See `docs/DEVELOPMENT.md`, "Android and Share nearby captures".

Capture each new or changed screen in every state that applies (default, hover, keyboard focus, gamepad focus, disabled, loading, error, empty) and, side by side, the lookbook's screenshot of the closest entry.

## 3. Compare

Go through the checklist for each captured screen. Every "no" is a finding.

| Area | Check |
|---|---|
| Components | Is it the stock widget or the existing component the lookbook names for this job (rule 1)? Same widget, same CSS class family, same composable? |
| Telling the user | Toast, banner or alert dialog chosen as [patterns.md](patterns.md#telling-the-user-something) says? Destructive actions confirmed or undoable? |
| Color | Text readable over whatever is behind it: 4.5:1 for body text and 3:1 for large text, including secondary (dim) text, and including over pictures the person chooses (covers, wallpapers) at the default and the extreme settings. Only theme roles ([foundations.md](foundations.md#1-color-roles))? No new hex or `rgb()` in CSS, no `Color(0x…)` outside the Android theme? Right in light, dark, with another accent and with a user theme? |
| Space and shape | Spacing, radii and sizes from the existing tokens ([foundations.md](foundations.md))? Aligned with its neighbors? |
| Type | Adwaita style classes / Android `Type` styles, no new font size for emphasis? |
| Icons | Symbolic icons with a bundled fallback (desktop), the app's icon set (Android)? No emoji as an icon? |
| Focus | Reachable and usable by keyboard and by gamepad, focus visible in the surface's focus style (ring on desktop, fill in Big Picture and Android)? Escape / B goes back? |
| Accessibility | Icon-only controls with a tooltip and an accessible label (`contentDescription` on Android)? Touch targets at least 48 dp on Android? |
| Adaptive | Desktop at 360 px wide and at full width; Android portrait, landscape and tablet; Big Picture at 720p and at 150 % text size. |
| Writing | Sentence case, literal names, "…" on items that open a dialog, every new string in all eight locales and translated? |
| Surfaces | Big Picture (and Android) behavior defined, even if "not shown there"? Something shown in Big Picture can also be changed there, or the entry says why not? |
| Motion | Animations respect the reduced-motion setting ([patterns.md](patterns.md#reduced-motion))? |
| Lookbook | New components or patterns added to the lookbook with an entry and a gallery scene or Compose preview (not a hand capture)? Changed ones updated, their images regenerated (`make lookbook-shots`, `make lookbook-android`)? A gap the change fixes deleted from its page and [gaps.md](gaps.md)? |

## 4. Report

One finding per deviation:

```markdown
- **<severity>** <surface>, <screen/state>: <what deviates>. Lookbook: <page#entry>. Fix: <the change>. (<screenshot>)
```

Severities:

- **blocker**: breaks a rule outright and a user would notice: hard-coded colors that fail in the other theme, an action unreachable by keyboard or gamepad, a destructive action with no confirmation or undo (losing something the person made or cannot get back; removing a copy they can simply choose again is **major**), an untranslated string, a layout broken at 360 px.
- **major**: a new component where the lookbook already has one for the job, the wrong feedback widget, a missing state (no empty, loading or error state), a missing Big Picture / Android answer.
- **minor**: spacing, radius or type off the tokens, copy style, an icon choice.
- **new component**: the change introduces something the lookbook does not describe. Not a defect by itself: the pull request must add the entry and a screenshot, or use an existing component instead.

Write the report in English (it goes on the pull request). End with a one-line verdict (`pass`, `pass with minor findings`, `changes needed`) and the screenshots, attached to the pull request (before and after for a change, every new screen for a feature).

A finding that is really a gap the app already had (the lookbook lists it) is not the pull request's fault: mention its ID and move on, unless the change makes it worse.
