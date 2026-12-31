# Ready-made themes: pictures and colors

## Pictures

Every picture in this folder was drawn for OpenEmux, from shapes, by
`tools/theme_backgrounds.py` (issue 1012): `<id>/library.svg` is the source and
`<id>/images/library.png` its 1600 × 1000 rendering. The app draws the SVG
itself, live at the window's size, and keeps the PNG as the fallback. The scenes are the Android
app's (`openemux-android`, `pkg/android/openemux/art/themes/`, also original),
laid out again for a wide desktop window; Rosé Pine's, Nord's and Gruvbox's
are the desktop's own, the Android app having none of them yet. Nothing here is copied, traced or
derived from another project, wallpaper site or desktop (Caelestia included):
"in the spirit of" a look means the mood only.

| Theme | Picture | Author | License |
|---|---|---|---|
| OpenEmux | none: the project's own look is its colors alone | OpenEmux contributors | MIT (the app's) |
| Pastel | clouds, a sun and pastel waves | OpenEmux contributors | MIT (the app's) |
| Dracula | a crescent moon, bats and pine hills at night | OpenEmux contributors | MIT (the app's) |
| Kitty | a cat sitting by a ball of yarn, hearts and paw prints | OpenEmux contributors | MIT (the app's) |
| Neon | a striped sun, mountains and a perspective grid | OpenEmux contributors | MIT (the app's) |
| Tokyo Night | a city skyline with lit windows and a moon | OpenEmux contributors | MIT (the app's) |
| Rosé Pine | ferns, broad leaves, buds and pines in the bottom corners under a dusk sky | OpenEmux contributors | MIT (the app's) |
| Rosé Pine Dawn | the same plants in the bottom corners under a pale dawn sky | OpenEmux contributors | MIT (the app's) |
| Nord | flat, stepped mountain ridges with frost-blue snow caps and a faint aurora band | OpenEmux contributors | MIT (the app's) |
| Nord Light | the same mountains in daylight, white snow under a pale sky | OpenEmux contributors | MIT (the app's) |
| Gruvbox | pixel invaders of our own design, a cannon, bunkers and chunky hills | OpenEmux contributors | MIT (the app's) |
| Gruvbox Light | the same invaders, cannon and hills on cream, in the faded light palette | OpenEmux contributors | MIT (the app's) |
| Solarized | a big flat dusk sun low in the corner, set behind deep-teal horizon bands, its reflection in the water | OpenEmux contributors | MIT (the app's) |
| Solarized Light | the same sun as a bright day sun, pale yellow in a cream sky over cream bands | OpenEmux contributors | MIT (the app's) |
| Everforest | a forest edge at dusk: rolling lines of round broadleaf and conifer trees, fireflies | OpenEmux contributors | MIT (the app's) |
| Everforest Light | the same forest edge on a hazy morning, mist between the treelines and a soft sun | OpenEmux contributors | MIT (the app's) |

## Colors

`<id>/theme.yaml` holds each theme's values, copied from the Android app's
(`pkg/android/openemux/src/main/assets/themes/<id>/theme.yaml`), the reference
for both apps; only the picture's file name differs. Rosé Pine, Rosé Pine Dawn,
Nord, Nord Light, Gruvbox, Gruvbox Light, Solarized, Solarized Light, Everforest and Everforest Light are the exception: the Android app does not have them yet, so
their values start here. Rosé Pine's are mapped from the
main (dark) and Dawn (light) palettes with every text color on the palette's text and subtle
colors and the bright ones kept to the accent, icons and selection. Dracula
(https://draculatheme.com, MIT), Tokyo Night
(https://github.com/enkia/tokyo-night-vscode-theme, MIT), Rosé Pine
(https://rosepinetheme.com, MIT), Nord (https://www.nordtheme.com, MIT), Gruvbox (https://github.com/morhetz/gruvbox, MIT), Solarized (https://ethanschoonover.com/solarized, MIT) and
Everforest (https://github.com/sainnhe/everforest, MIT) are credited in
`THIRD_PARTY_NOTICES.md`; Pastel and Neon come from the app's own palettes
(issue 983); Kitty's colors are the app's own. Solarized's and Solarized Light's colors are Ethan
Schoonover's Solarized palette (https://ethanschoonover.com/solarized, MIT),
credited in `THIRD_PARTY_NOTICES.md`; their `theme.yaml` exists only here until
the Android app has a copy. OpenEmux's colors (issue 1597) are the project's
own, the palette of its website and icon, MIT like the app; both apps ship the
same `theme.yaml`, with no picture.
