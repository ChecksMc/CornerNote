"""Toolkit-independent X11/Wayland capability selection and geometry.

Select from actual display capabilities. The host integration applies current
session support policy separately, so GNOME or another platform can reuse the
contracts and note logic without inheriting the Linux product restriction.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from desktop_contract import BackendSelection, Capabilities, Rectangle, WindowPlacement
# Compatibility exports for existing integrations.
from session_policy import UnsupportedSessionError, is_gnome_session


def select_backend(
    display_kind: str,
    layer_shell_available: bool,
) -> BackendSelection:
    """Choose an integration after probing the actual display and protocol.

    ``layer_shell_available`` must describe compositor protocol support as
    well as availability of the UI binding. An import alone is insufficient.
    Session support restrictions are applied separately by the host.
    """
    if display_kind == "x11":
        return BackendSelection(
            "x11",
            Capabilities(True, True, True, True),
            "X11 edge placement and stacking use window-manager hints; "
            "the window manager may override them.",
        )
    if display_kind == "wayland":
        if layer_shell_available:
            return BackendSelection(
                "layer-shell",
                Capabilities(True, True, True, True),
                "The Wayland compositor supports layer-shell overlays.",
            )
        return BackendSelection(
            "window",
            Capabilities(False, False, False, False),
            "Layer-shell is unavailable. Using a normal window; the compositor "
            "controls placement, monitor selection, and stacking. "
            "Use corner-note toggle to show or hide it.",
        )
    raise UnsupportedSessionError(
        "CornerNote requires an X11 or Wayland display. "
        "Choose an integration for the native display of the target platform."
    )


def window_placement(
    config: Mapping[str, Any], monitor: Rectangle
) -> WindowPlacement:
    """Match the overlay's 3x3 anchors for an X11 desktop coordinate space.

    Positive offsets move right and down, including at the bottom and right
    edges. Keep at least one logical pixel of the collapsed tab on screen for
    outward top/bottom offsets. Negative monitor origins are preserved.
    """
    width, height = config["width"], config["height"]
    horizontal = config.get("position_horizontal", "right")
    offset_x = config.get("offset_x", 0)
    if horizontal == "left":
        x = monitor.x + offset_x
    elif horizontal == "center":
        x = monitor.x + round((monitor.width - width) / 2) + offset_x
    else:
        x = monitor.x + monitor.width - width - config.get("margin_right", 20) + offset_x

    vertical = config.get("position_vertical", "top")
    offset_y = config.get("offset_y", 0)
    peek = max(1, round(height * config["idle_fraction"]))
    if vertical == "top":
        y = monitor.y + max(offset_y, 1 - peek)
    elif vertical == "center":
        y = monitor.y + round((monitor.height - height) / 2) + offset_y
    else:
        y = monitor.y + monitor.height - height + min(offset_y, peek - 1)
    hidden_height = height - peek
    collapsed_y = y + hidden_height if vertical == "bottom" else y - hidden_height
    return WindowPlacement(int(x), int(y), int(collapsed_y))
