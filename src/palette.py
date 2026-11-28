"""Toolkit-independent palettes and optional desktop color-source readers.

Plasma and Pywal are best-effort sources: built-in and custom palettes also
work when those files and desktops are unavailable. This module deliberately
does not depend on configuration persistence or GTK CSS rendering.
"""

from __future__ import annotations

from collections.abc import Mapping
import configparser
import json
import os
from pathlib import Path
from typing import Any, Callable

Palette = dict[str, str]

# Every palette must define the core colors. Optional colors were added later;
# they fall back to a core color so older configs and themes keep working.
CORE_PALETTE_KEYS: tuple[str, ...] = (
    "background",
    "foreground",
    "accent",
    "muted",
    "card",
)
DERIVED_PALETTE_KEYS: dict[str, str] = {
    "button": "card",
    "button_text": "foreground",
}
PALETTE_KEYS: tuple[str, ...] = (*CORE_PALETTE_KEYS, *DERIVED_PALETTE_KEYS)
PALETTE_LABELS: dict[str, str] = {
    "catppuccin_mocha": "Catppuccin Mocha",
    "catppuccin_latte": "Catppuccin Latte",
    "dracula": "Dracula",
    "gruvbox_dark": "Gruvbox Dark",
    "gruvbox_light": "Gruvbox Light",
    "nord": "Nord",
    "retro_green": "Retro Green",
    "solarized_dark": "Solarized Dark",
    "solarized_light": "Solarized Light",
    "tokyo_night": "Tokyo Night",
}
PALETTES: dict[str, Palette] = {
    "catppuccin_mocha": {
        "background": "#1e1e2e",
        "foreground": "#cdd6f4",
        "accent": "#89b4fa",
        "muted": "#6c7086",
        "card": "#313244",
    },
    "catppuccin_latte": {
        "background": "#eff1f5",
        "foreground": "#4c4f69",
        "accent": "#1e66f5",
        "muted": "#7c7f93",
        "card": "#e6e9ef",
    },
    "dracula": {
        "background": "#282a36",
        "foreground": "#f8f8f2",
        "accent": "#bd93f9",
        "muted": "#6272a4",
        "card": "#343746",
    },
    "gruvbox_dark": {
        "background": "#282828",
        "foreground": "#ebdbb2",
        "accent": "#fabd2f",
        "muted": "#928374",
        "card": "#3c3836",
    },
    "gruvbox_light": {
        "background": "#fbf1c7",
        "foreground": "#3c3836",
        "accent": "#af3a03",
        "muted": "#7c6f64",
        "card": "#f2e5bc",
    },
    "nord": {
        "background": "#2e3440",
        "foreground": "#eceff4",
        "accent": "#88c0d0",
        "muted": "#7b88a1",
        "card": "#3b4252",
    },
    "retro_green": {
        "background": "#0a0f0a",
        "foreground": "#b8ffb8",
        "accent": "#42e66c",
        "muted": "#73a17b",
        "card": "#101b12",
    },
    "solarized_dark": {
        "background": "#002b36",
        "foreground": "#eee8d5",
        "accent": "#b58900",
        "muted": "#839496",
        "card": "#073642",
    },
    "solarized_light": {
        "background": "#fdf6e3",
        "foreground": "#586e75",
        "accent": "#268bd2",
        "muted": "#839496",
        "card": "#eee8d5",
    },
    "tokyo_night": {
        "background": "#1a1b26",
        "foreground": "#c0caf5",
        "accent": "#7aa2f7",
        "muted": "#565f89",
        "card": "#24283b",
    },
}


def valid_color(value: Any) -> str | None:
    if isinstance(value, str) and len(value) == 7 and value.startswith("#"):
        try:
            int(value[1:], 16)
            return value
        except ValueError:
            return None
    return None


def complete_palette(palette: dict[str, Any]) -> Palette:
    """Return a palette with every key, deriving optional colors when missing."""
    completed = {key: str(palette[key]) for key in CORE_PALETTE_KEYS}
    for key, source in DERIVED_PALETTE_KEYS.items():
        completed[key] = valid_color(palette.get(key)) or completed[source]
    return completed


def palette_options() -> tuple[tuple[str, str], ...]:
    """Return stable IDs and display names for built-in color themes."""
    return tuple(PALETTE_LABELS.items())


def _plasma_palette() -> Palette | None:
    """Read the active Plasma color scheme from kdeglobals."""
    parser = configparser.ConfigParser(interpolation=None)
    kde_path = (
        Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "kdeglobals"
    )
    try:
        parser.read(kde_path, encoding="utf-8")
        view = parser["Colors:View"]
        window = parser["Colors:Window"]

        def rgb(section: configparser.SectionProxy, key: str, fallback: str) -> str:
            parts = [int(n.strip()) for n in section.get(key, "").split(",")]
            return (
                "#%02x%02x%02x" % tuple(max(0, min(255, n)) for n in parts[:3])
                if len(parts) >= 3
                else fallback
            )

        palette = {
            "background": rgb(view, "BackgroundNormal", "#1e1e2e"),
            "foreground": rgb(view, "ForegroundNormal", "#cdd6f4"),
            "accent": rgb(window, "DecorationFocus", "#89b4fa"),
            "muted": rgb(view, "ForegroundInactive", "#6c7086"),
            "card": rgb(view, "BackgroundAlternate", "#313244"),
        }
        if parser.has_section("Colors:Button"):
            button = parser["Colors:Button"]
            palette["button"] = rgb(button, "BackgroundNormal", palette["card"])
            palette["button_text"] = rgb(
                button, "ForegroundNormal", palette["foreground"]
            )
        return complete_palette(palette)
    except (configparser.Error, OSError, KeyError, ValueError):
        return None


def _pywal_palette() -> Palette | None:
    wal_path = (
        Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
        / "wal/colors.json"
    )
    try:
        data = json.loads(wal_path.read_text(encoding="utf-8"))
        special, colors = data.get("special", {}), data.get("colors", {})
        palette = {
            "background": special.get("background"),
            "foreground": special.get("foreground"),
            "accent": colors.get("color4"),
            "muted": colors.get("color8"),
            "card": colors.get("color0"),
        }
        if all(valid_color(color) for color in palette.values()):
            return complete_palette(palette)
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    return None


def builtin_palette(palette_id: str | None) -> Palette:
    """Return a complete copy of a built-in palette, or the default one."""
    return complete_palette(PALETTES.get(palette_id or "", PALETTES["catppuccin_mocha"]))


def get_palette(config: Mapping[str, Any]) -> Palette:
    """Resolve the configured color source to a complete palette."""
    source = config.get("theme_source", "plasma")
    if source == "custom":
        custom = config.get("custom_palette", {})
        if isinstance(custom, dict) and all(
            valid_color(custom.get(key)) for key in CORE_PALETTE_KEYS
        ):
            return complete_palette(custom)
        return builtin_palette(config.get("theme_fallback"))
    order: tuple[Callable[[], Palette | None], ...] = {
        "plasma": (_plasma_palette, _pywal_palette),
        "pywal": (_pywal_palette, _plasma_palette),
        "fallback": (),
    }.get(source, (_plasma_palette, _pywal_palette))
    for loader in order:
        palette = loader()
        if palette:
            return palette
    return builtin_palette(config.get("theme_fallback"))
