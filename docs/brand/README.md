# trialmap brand: "Hex lens"

The mark is a magnifying lens shaped as a molecule hexagon. The bars inside are clinical phases
I → III, and the teal dot at the end of the last bar is the real-world data point. It covers the
four things trialmap does: search trials (the lens), resolve drugs (the molecule), map pipelines
(the phase bars) and add real-world evidence (the data point).

## Files

| File | Use |
|---|---|
| `trialmap-logo.svg` | Logo with wordmark, for light backgrounds |
| `trialmap-logo-dark.svg` | Logo with wordmark, for dark backgrounds |
| `trialmap-mark.svg` | Mark only, light backgrounds |
| `trialmap-mark-dark.svg` | Mark only, dark backgrounds |
| `trialmap-app-icon.svg`, `icon-512.png`, `apple-touch-icon.png` | App icon (navy tile), avatars, home-screen icons |
| `favicon.svg`, `favicon-32.png`, `favicon-16.png` | Browser tabs (simplified: the atoms and Phase I bar drop out at small sizes) |
| `trialmap-mark-256.png` | Mark as PNG, for places that don't take SVG |

Copies used by the apps live in `app/demo/assets/` and `app/web/assets/`. If you change a file
here, copy it there too.

The wordmark in the SVG logos is live text set in IBM Plex Sans. Where that font isn't installed
(GitHub, PyPI) it falls back to Inter, Helvetica or Arial.

## Colours

| Name | Hex | Use |
|---|---|---|
| Navy | `#0B1B3A` | Text, outlines, dark backgrounds |
| Blue | `#1257B8` | Primary: buttons, links, "map" in the wordmark |
| Mid blue | `#5E93DD` | Phase II bar, secondary chart series |
| Light blue | `#A9C6EE` | Phase I bar |
| Teal | `#12A38A` | Real-world evidence, success, second chart series. Graphics only: 3.2:1 on white is too low for text |
| Mist | `#F3F7FB` | Page and sidebar background |
| Border | `#D2DDEA` | Dividers, card borders |
| Muted | `#45566B` | Secondary text |
| Link on dark | `#8DB8F2` | Links and "map" on navy |
| Muted on dark | `#B6C4D8` | Secondary text on navy |

Navy, blue and muted text meet WCAG AA (4.5:1) on white and mist, as do the "on dark" colours on navy.
Teal is for graphics (bars, dots, icons), which need 3:1.

## Type

- Headings and wordmark: **IBM Plex Sans** 600
- Body: **Inter** 400 / 600

Both are free on Google Fonts.

## Where it's applied

- Demo app theme: `app/demo/.streamlit/config.toml`; shared colours and icons: `app/demo/utils/brand.py`
- Marketing site: `app/web/style.css` (CSS variables, light and dark)
- README header

Design source: the "trialmap logo" design canvas, concept C (Hex lens).
