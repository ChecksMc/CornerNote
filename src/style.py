"""GTK CSS rendering with compatibility exports for older module imports."""

from __future__ import annotations

import os
from pathlib import Path

# Existing callers may keep importing these names from style. New core code
# should use config or palette directly so it never depends on GTK styling.
from config import (
    CONFIG_DIR,
    CONFIG_PATH,
    DEFAULTS,
    LAYER_MODES,
    Config,
    _expand,
    load_config,
    save_config,
)
from palette import (
    CORE_PALETTE_KEYS,
    DERIVED_PALETTE_KEYS,
    PALETTE_KEYS,
    PALETTE_LABELS,
    PALETTES,
    Palette,
    _plasma_palette,
    _pywal_palette,
    builtin_palette,
    complete_palette,
    get_palette,
    palette_options,
    valid_color as _valid_color,
)


def _image_uri(config: Config) -> str | None:
    """Return a local image URI when the configured backdrop file exists."""
    value = config.get("background_image", "")
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        path = Path(os.path.expandvars(os.path.expanduser(value.strip()))).resolve()
        return path.as_uri() if path.is_file() else None
    except (OSError, RuntimeError):
        return None


def _contrast_color(color: str, background: str) -> str:
    """Guard text legibility if a Plasma scheme provides an unusual pair."""

    def luminance(value: str) -> float:
        channels = [int(value[index : index + 2], 16) / 255 for index in (1, 3, 5)]
        linear = [
            c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
            for c in channels
        ]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    try:
        a, b = luminance(color), luminance(background)
        if (max(a, b) + 0.05) / (min(a, b) + 0.05) >= 4.5:
            return color
        return "#ffffff" if b < 0.45 else "#111111"
    except (TypeError, ValueError):
        return color


def _style_tokens(config: Config) -> tuple[Palette, str, int, str]:
    """Return the selected palette, safe font name, size, and radius for CSS."""
    palette = dict(get_palette(config))
    palette["button_text"] = _contrast_color(palette["button_text"], palette["button"])
    font = "".join(
        character
        for character in str(config.get("font_family", "Monospace"))
        if character.isalnum() or character in " _-"
    )
    size = int(config.get("font_size", 11))
    radius = "8px" if config.get("rounded_corners", False) else "0"
    return palette, font or "Monospace", size, radius


def _button_css(selector: str, palette: Palette) -> str:
    """Style ordinary buttons, including combo and spin buttons, from the palette."""
    return f"""
{selector} {{ background-color: {palette['button']}; background-image: none;
  color: {palette['button_text']}; border: 2px solid {palette['muted']}; border-radius: 0;
  box-shadow: none; text-shadow: none; -gtk-icon-shadow: none; }}
{selector} label {{ color: {palette['button_text']}; }}
{selector}:hover {{ background-color: mix({palette['button']}, {palette['accent']}, 0.2); }}
{selector}:active, {selector}:checked {{ background-color: {palette['accent']};
  color: {palette['background']}; border-color: {palette['accent']}; }}
{selector}:active label, {selector}:checked label {{ color: {palette['background']}; }}
{selector}:disabled {{ background-color: {palette['button']}; color: alpha({palette['button_text']}, 0.45); }}
{selector}:disabled label {{ color: alpha({palette['button_text']}, 0.45); }}
"""


def build_css(config: Config) -> str:
    """Build the overlay stylesheet from the active palette and appearance."""
    palette, font, size, radius = _style_tokens(config)
    texture = (
        f"linear-gradient(45deg, alpha({palette['foreground']}, 0.025) 25%, transparent 25%, "
        f"transparent 75%, alpha({palette['foreground']}, 0.025) 75%)"
    )
    image_uri = _image_uri(config)
    images = f'{texture}, url("{image_uri}")' if image_uri else texture
    image_sizes = "auto, cover" if image_uri else "auto"
    image_repeats = "repeat, no-repeat" if image_uri else "repeat"
    image_positions = "0 0, center" if image_uri else "0 0"
    return f"""
window, .corner-note-root {{ background-color: {palette['background']}; color: {palette['foreground']};
  font-family: "{font}", monospace; font-size: {size}px; border-radius: {radius}; }}
.corner-note-root, .corner-note-root * {{ font-family: "{font}", monospace; }}
.corner-note-root {{ border: 3px solid {palette['muted']}; padding: 5px; border-radius: {radius};
  background-image: {images}; background-size: {image_sizes}; background-repeat: {image_repeats};
  background-position: {image_positions}; }}
.cn-header {{ padding: 2px 5px 5px; }}
.cn-day {{ color: {palette['accent']}; font-weight: bold; font-size: {size + 2}px; }}
.cn-date, .cn-time {{ color: {palette['muted']}; font-size: {max(8, size - 2)}px; }}
.cn-separator {{ background-color: {palette['accent']}; min-height: 2px; }}
.cn-title, .cn-date-entry, entry, entry text {{ color: {palette['foreground']}; background-color: {palette['card']}; border: 2px solid {palette['muted']}; border-radius: 0; box-shadow: none; padding: 5px; caret-color: {palette['accent']}; }}
.cn-title, .cn-date-entry {{ min-height: 20px; padding: 3px 5px; }}
.cn-title {{ font-weight: bold; font-size: {size + 2}px; }}
.cn-drafts header {{ background-color: {palette['card']}; border: 0; padding: 0; }}
.cn-drafts tab {{ min-height: 22px; padding: 1px 7px; margin: 0;
  background-color: {palette['card']}; border: none; box-shadow: none; }}
.cn-drafts tab label {{ color: {palette['foreground']}; }}
.cn-drafts tab:checked {{ background-color: {palette['background']};
  box-shadow: inset 0 -2px {palette['accent']}; }}
.cn-drafts tab:checked label {{ color: {palette['accent']}; font-weight: bold; }}
.corner-note-root .cn-drafts button {{ min-width: 20px; min-height: 20px; padding: 0 3px; }}
.cn-content, .cn-content text, textview, textview text {{ color: {palette['foreground']}; background-color: {palette['card']}; caret-color: {palette['accent']}; }}
{_button_css(".corner-note-root button", palette)}
.cn-folder, .cn-folder menu, .cn-folder menuitem {{ color: {palette['foreground']}; background-color: {palette['card']}; }}
.corner-note-root button.cn-save {{ background-color: {palette['accent']}; color: {palette['background']}; border: 2px solid {palette['foreground']}; border-radius: 0; font-weight: bold; }}
.corner-note-root button.cn-save label {{ color: {palette['background']}; }}
.corner-note-root button.cn-save:hover {{ background-color: mix({palette['accent']}, {palette['foreground']}, 0.15); }}
.cn-muted {{ color: {palette['muted']}; }}
.cn-dialog {{ background-color: {palette['card']}; border: 2px dashed {palette['accent']}; padding: 5px; }}
.cn-status {{ color: {palette['accent']}; padding: 2px 5px; }}
.cn-settings label {{ color: {palette['foreground']}; }}
"""


def build_preview_css(config: Config) -> str:
    """Build uniquely scoped styles for the standalone theme preview."""
    palette, font, size, radius = _style_tokens(config)
    image_uri = _image_uri(config)
    background = f'url("{image_uri}")' if image_uri else "none"
    return f"""
.cn-style-preview, .cn-style-preview * {{ font-family: "{font}", monospace; }}
.cn-style-preview {{ background-color: {palette['background']}; background-image: {background};
  background-size: cover; background-position: center; color: {palette['foreground']};
  font-family: "{font}", monospace; font-size: {size}px;
  border: 3px solid {palette['muted']}; border-radius: {radius}; }}
.cn-style-card {{ background-color: {palette['card']}; color: {palette['foreground']};
  border: 2px solid {palette['muted']}; border-radius: {radius}; }}
.cn-style-accent {{ color: {palette['accent']}; font-weight: bold; }}
{_button_css(".cn-style-preview button", palette)}
.cn-style-preview button.cn-style-primary, button.cn-style-apply {{ background-color: {palette['accent']};
  color: {palette['background']}; border: 2px solid {palette['foreground']}; border-radius: 0;
  font-weight: bold; }}
.cn-style-preview button.cn-style-primary label, button.cn-style-apply label {{ color: {palette['background']}; }}
"""
