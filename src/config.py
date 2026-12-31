"""Toolkit-independent configuration, validation, and atomic persistence.

Keep on-disk defaults and migrations stable across UI and platform backends.
Palette validation uses pure Python helpers; importing configuration never
imports GTK styling or any UI toolkit.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from palette import CORE_PALETTE_KEYS, PALETTES, complete_palette, valid_color
from paths import PathProvider, default_paths

Config = dict[str, Any]

_DEFAULT_PATHS = default_paths()
# Preserve the existing import-time defaults for callers that use these names.
CONFIG_PATH = _DEFAULT_PATHS.config_path
CONFIG_DIR = CONFIG_PATH.parent
DEFAULTS: Config = {
    "width": 380,
    "height": 340,
    "idle_fraction": 0.04,
    "margin_right": 20,
    "position_horizontal": "right",
    "position_vertical": "top",
    "offset_x": 0,
    "offset_y": 0,
    "monitor": "primary",
    "socket_path": "${XDG_RUNTIME_DIR}/cornernote.sock",
    "default_vault_path": "~/Documents",
    "note_filename": "QuickNotes.md",
    "date_format": "%Y-%m-%d",
    "font_family": "Monospace",
    "font_size": 11,
    "anim_ms": 320,
    "collapse_delay_ms": 700,
    "theme_source": "plasma",
    "theme_fallback": "catppuccin_mocha",
    "background_image": "",
    "rounded_corners": False,
    "layer": "bottom",
    "auto_update": False,
    "autostart": None,
    "custom_palette": {
        "background": "#1e1e2e",
        "foreground": "#cdd6f4",
        "accent": "#89b4fa",
        "muted": "#6c7086",
        "card": "#313244",
        "button": "#313244",
        "button_text": "#cdd6f4",
    },
    "folders": [],
}
# "auto" raises the note above panels only while it is open, so the collapsed
# tab tucks behind panels and normal windows instead of covering them.
LAYER_MODES: tuple[str, ...] = ("bottom", "auto", "overlay")


def _expand(value: Any, *, paths: PathProvider | None = None) -> Any:
    """Compatibility shim; platform path handling belongs to the provider."""
    if not isinstance(value, str):
        return value
    provider = _DEFAULT_PATHS if paths is None else paths
    return provider.expand(value)


def load_config(
    path: str | Path | None = None, *, paths: PathProvider | None = None
) -> Config:
    """Load and normalize settings, with optional platform-specific path policy.

    An explicit filename takes precedence over the provider's default. Without
    an injected provider, retain the existing ``CONFIG_PATH`` default.
    """
    config = dict(DEFAULTS)
    path = Path(path or (CONFIG_PATH if paths is None else paths.config_path))
    supplied: Config = {}
    try:
        with path.open(encoding="utf-8") as stream:
            supplied = json.load(stream)
        if not isinstance(supplied, dict):
            raise ValueError("configuration root must be a JSON object")
        config.update(supplied)
    except FileNotFoundError:
        pass
    except (json.JSONDecodeError, OSError, ValueError) as exc:
        raise ValueError(f"Cannot read configuration {path}: {exc}") from exc
    if "collapse_delay_ms" not in supplied and config["anim_ms"] == 140:
        config["anim_ms"] = 320
    if "position_horizontal" not in supplied and config["idle_fraction"] == 0.10:
        config["idle_fraction"] = 0.04
    config["socket_path"] = _expand(config["socket_path"], paths=paths)
    config["default_vault_path"] = _expand(config["default_vault_path"], paths=paths)
    config["background_image"] = _expand(config.get("background_image", ""), paths=paths)
    if not isinstance(config["background_image"], str):
        config["background_image"] = ""
    if not isinstance(config.get("rounded_corners"), bool):
        config["rounded_corners"] = False
    if not isinstance(config.get("auto_update"), bool):
        config["auto_update"] = False
    if not isinstance(config.get("autostart"), bool):
        config["autostart"] = None
    # Older releases used "top" for the user-facing "Below panels" option.
    # On KWin, TOP shares a layer with panels, so migrate that choice to bottom.
    if config.get("layer") == "top" or config.get("layer") not in LAYER_MODES:
        config["layer"] = "bottom"
    for key in ("width", "height", "font_size", "anim_ms"):
        config[key] = int(config[key])
        if config[key] <= 0:
            raise ValueError(f"{key} must be greater than zero")
    config["idle_fraction"] = min(0.5, max(0.01, float(config["idle_fraction"])))
    if config.get("position_horizontal") not in ("left", "center", "right"):
        config["position_horizontal"] = "right"
    if config.get("position_vertical") not in ("top", "center", "bottom"):
        config["position_vertical"] = "top"
    config["offset_x"] = int(config.get("offset_x", 0))
    config["offset_y"] = int(config.get("offset_y", 0))
    monitor = str(config.get("monitor", "primary")).strip()
    if monitor != "primary":
        try:
            if int(monitor) < 0:
                raise ValueError
        except ValueError:
            monitor = "primary"
    config["monitor"] = monitor
    config["collapse_delay_ms"] = max(0, int(config.get("collapse_delay_ms", 700)))
    if config.get("theme_source") not in ("plasma", "pywal", "fallback", "custom"):
        config["theme_source"] = "plasma"
    if (
        not isinstance(config.get("theme_fallback"), str)
        or config["theme_fallback"] not in PALETTES
    ):
        config["theme_fallback"] = "catppuccin_mocha"
    custom_palette = config.get("custom_palette")
    if isinstance(custom_palette, dict) and all(
        valid_color(custom_palette.get(key)) for key in CORE_PALETTE_KEYS
    ):
        config["custom_palette"] = complete_palette(custom_palette)
    else:
        config["custom_palette"] = complete_palette(PALETTES["catppuccin_mocha"])
    folders = config.get("folders")
    config["folders"] = (
        [folder for folder in folders if isinstance(folder, str)]
        if isinstance(folders, list)
        else []
    )
    return config


def save_config(config: Config, path: str | Path = CONFIG_PATH) -> None:
    """Write settings atomically so a partial write cannot corrupt config.json."""
    safe = {key: value for key, value in config.items() if not key.startswith("_")}
    write_json_atomic(Path(path), safe)


def write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    """Replace a private JSON file only after flushing its complete contents."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
