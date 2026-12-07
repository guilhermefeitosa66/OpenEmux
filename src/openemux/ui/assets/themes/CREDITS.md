# Ready-made themes: pictures and colors

## Pictures

Every picture in this folder was drawn for OpenEmux, from shapes, by
`tools/theme_backgrounds.py` (issue 1012): `<id>/library.svg` is the source and
`<id>/images/library.png` its 1600 × 1000 rendering. The app draws the SVG
itself, live at the window's size, and keeps the PNG as the fallback. The scenes are the Android
app's (`openemux-android`, `pkg/android/openemux/art/themes/`, also original),
laid out again for a wide desktop window. Nothing here is copied, traced or
derived from another project, wallpaper site or desktop (Caelestia included):
"in the spirit of" a look means the mood only.

| Theme | Picture | Author | License |
|---|---|---|---|
| Pastel | clouds, a sun and pastel waves | OpenEmux contributors | MIT (the app's) |
| Dracula | a crescent moon, bats and pine hills at night | OpenEmux contributors | MIT (the app's) |
| Kitty | a cat sitting by a ball of yarn, hearts and paw prints | OpenEmux contributors | MIT (the app's) |
| Neon | a striped sun, mountains and a perspective grid | OpenEmux contributors | MIT (the app's) |
| Tokyo Night | a city skyline with lit windows and a moon | OpenEmux contributors | MIT (the app's) |
| Rosé Pine | ferns, broad leaves, buds and pines in the bottom corners under a dusk sky | OpenEmux contributors | MIT (the app's) |
| Rosé Pine Dawn | the same plants in the bottom corners under a pale dawn sky | OpenEmux contributors | MIT (the app's) |

## Colors

`<id>/theme.yaml` holds each theme's values, copied from the Android app's
(`pkg/android/openemux/src/main/assets/themes/<id>/theme.yaml`), the reference
for both apps; only the picture's file name differs. Rosé Pine and Rosé Pine Dawn
are the exception: the Android app does not have them yet, so its values start here, mapped from the
main (dark) and Dawn (light) palettes with every text color on the palette's text and subtle
colors and the bright ones kept to the accent, icons and selection. Dracula
(https://draculatheme.com, MIT), Tokyo Night
(https://github.com/enkia/tokyo-night-vscode-theme, MIT) and Rosé Pine
(https://rosepinetheme.com, MIT) are credited in
`THIRD_PARTY_NOTICES.md`; Pastel and Neon come from the app's own palettes
(issue 983); Kitty's colors are the app's own.
