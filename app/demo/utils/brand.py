# SPDX-License-Identifier: Apache-2.0
"""trialmap "Hex lens" brand: asset paths, palette and the four section icons.

Palette and usage notes: docs/brand/README.md. The theme itself lives in
.streamlit/config.toml; these constants are for charts and inline HTML.
"""

from __future__ import annotations

from pathlib import Path

ASSETS = Path(__file__).resolve().parent.parent / "assets"
LOGO = str(ASSETS / "trialmap-logo.svg")
MARK = str(ASSETS / "trialmap-mark.svg")
FAVICON = str(ASSETS / "favicon-32.png")

NAVY = "#0B1B3A"
BLUE = "#1257B8"
BLUE_MID = "#5E93DD"
BLUE_LIGHT = "#A9C6EE"
TEAL = "#12A38A"
MIST = "#F3F7FB"
BORDER = "#D2DDEA"
MUTED = "#45566B"

# Row tints for resolved / unresolved tables (text stays navy, >= 4.5:1).
OK_TINT = "#E2F4F0"
MISS_TINT = "#FBE9E7"

# Material icons used in the navigation, matching the logo's four section glyphs.
NAV_ICONS = {
    "home": ":material/home:",
    "search": ":material/search:",
    "drugs": ":material/hexagon:",
    "pipeline": ":material/align_horizontal_left:",
    "rwe": ":material/insights:",
    "landscape": ":material/grid_view:",
    "patents": ":material/shield:",
}

_STROKE = (
    f'fill="none" stroke="{BLUE}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"'
)

# Inline 24x24 glyphs from the logo canvas: lens, molecule, phase bars, evidence point.
ICON_SVG = {
    "search": (
        f'<g {_STROKE}><circle cx="10.5" cy="10.5" r="5.5"/>'
        '<line x1="14.6" y1="14.6" x2="19" y2="19"/></g>'
    ),
    "drugs": (
        f"<g {_STROKE}><polygon "
        'points="18.5,12 15.25,17.6 8.75,17.6 5.5,12 8.75,6.4 15.25,6.4"/></g>'
    ),
    "pipeline": (
        f'<g {_STROKE}><line x1="5" y1="7" x2="10" y2="7"/><line x1="5" y1="12" x2="14" y2="12"/>'
        '<line x1="5" y1="17" x2="19" y2="17"/></g>'
    ),
    "rwe": (
        f'<g {_STROKE}><polyline points="4,18 9,13 13,15 19,8"/>'
        '<circle cx="19" cy="8" r="1.8"/></g>'
    ),
}


def icon(name: str, size: int = 40) -> str:
    """One section glyph on a white tile, as inline SVG (decorative)."""
    return (
        f'<svg width="{size}" height="{size}" viewBox="0 0 24 24" aria-hidden="true" '
        f'style="flex:none;background:#FFFFFF;border:1px solid {BORDER};border-radius:10px">'
        f"{ICON_SVG[name]}</svg>"
    )


def logo_svg() -> str:
    """The full lockup as inline SVG markup."""
    return (ASSETS / "trialmap-logo.svg").read_text(encoding="utf-8")
