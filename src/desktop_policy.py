"""Toolkit-independent desktop capabilities and screen placement.

Choose from the display the UI actually opened, rather than guessing from
``XDG_SESSION_TYPE``: a Wayland session can also host an X11 application.
Desktop names only enforce the intentionally unsupported GNOME scope. Other
desktops and standalone window managers are selected by display capabilities.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import re
from typing import Any


class UnsupportedSessionError(ValueError):
    """The current desktop or display is outside the supported runtime scope."""


@dataclass(frozen=True)
class Capabilities:
    """Window-management requests a backend can implement.

    X11 requests remain subject to the window manager's rules. A managed
    Wayland window leaves placement and stacking entirely to the compositor.
    """

    edge_overlay: bool
    absolute_position: bool
    monitor_selection: bool
    stacking: bool


@dataclass(frozen=True)
class BackendSelection:
    name: str
    capabilities: Capabilities
    reason: str


@dataclass(frozen=True)
class Rectangle:
    """Monitor geometry in the toolkit's logical desktop coordinates."""

    x: int
    y: int
    width: int
    height: int


@dataclass(frozen=True)
class WindowPlacement:
    x: int
    y: int
    collapsed_y: int


def is_gnome_session(environ: Mapping[str, str]) -> bool:
    """Recognize GNOME session identifiers without rejecting GTK desktops.

    ``XDG_CURRENT_DESKTOP`` is a colon-separated desktop list; GNOME variants
    also identify themselves as ``gnome-classic`` or ``gnome-flashback``.
    Cinnamon, MATE, Budgie, and other desktops are intentionally not inferred
    to be GNOME from their toolkit or ancestry.
    """
    current = {
        token.lower()
        for token in re.split(r"[:;\s]+", environ.get("XDG_CURRENT_DESKTOP", ""))
    }
    # Older Budgie sessions include GNOME as a component-compatibility token:
    # https://github.com/BuddiesOfBudgie/budgie-desktop/issues/747
    if "budgie" in current or "x-budgie" in current:
        return False
    for key in ("XDG_CURRENT_DESKTOP", "XDG_SESSION_DESKTOP", "DESKTOP_SESSION"):
        for token in re.split(r"[:;\s]+", environ.get(key, "")):
            name = token.lower()
            if name == "gnome" or name.startswith("gnome-"):
                return True
    return False


def select_backend(
    display_kind: str,
    layer_shell_available: bool,
    environ: Mapping[str, str] | None = None,
) -> BackendSelection:
    """Choose an integration after probing the actual display and protocol.

    ``layer_shell_available`` must describe compositor protocol support as
    well as availability of the UI binding. An import alone is insufficient.
    The caller supplies session identifiers explicitly; an omitted mapping is
    empty so policy selection never reads process environment implicitly.
    """
    if is_gnome_session({} if environ is None else environ):
        raise UnsupportedSessionError(
            "GNOME sessions are outside CornerNote's supported desktop scope. "
            "Run CornerNote in a non-GNOME Wayland or X11 session."
        )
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
        "Run it from a non-GNOME graphical session."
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
