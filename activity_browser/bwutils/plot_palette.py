"""Categorical plot palettes shared by the desktop and browser."""

from functools import lru_cache


DEFAULT_PLOT_PALETTE = "tab20"
PLOT_PALETTES = (
    "Pastel1", "Pastel2", "Paired", "Accent", "okabe_ito", "Dark2", "Set1",
    "Set2", "Set3", "tab10", "tab20", "tab20b", "tab20c",
)


@lru_cache(maxsize=len(PLOT_PALETTES))
def categorical_palette(name):
    from matplotlib import colormaps

    for candidate in (name, DEFAULT_PLOT_PALETTE):
        try:
            return tuple((float(r), float(g), float(b), 1.0) for r, g, b in colormaps[candidate].colors)
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return ((0.5, 0.5, 0.5, 1.0),)
