"""GTK window integrations for overlays and managed desktop windows.

Display policy and geometry remain reusable without GTK. GNOME deliberately
uses a managed window on either display protocol, and Windows uses its native
GDK backend. gtk-layer-shell is loaded only for other Wayland integrations.
"""

from __future__ import annotations

import os
from typing import Any

import gi

gi.require_version("Gdk", "3.0")
from gi.repository import Gdk

from desktop_policy import Rectangle, select_backend, window_placement
from desktop_contract import BackendSelection, Capabilities, DesktopBackend
from session_policy import is_gnome_session


def load_layer_shell() -> Any | None:
    """An absent optional typelib must not prevent a normal window from opening."""
    try:
        import gi

        gi.require_version("GtkLayerShell", "0.1")
        from gi.repository import GtkLayerShell

        return GtkLayerShell
    except (ImportError, ValueError):
        return None


def display_kind(display: Any) -> str:
    """Use the connected GDK display, including deliberate GDK_BACKEND choices."""
    name = display.__gtype__.name.lower()
    if "wayland" in name:
        return "wayland"
    if "x11" in name:
        return "x11"
    if "win32" in name:
        return "win32"
    raise RuntimeError(f"Unsupported GDK display: {display.__gtype__.name}")


def create_backend(window: Any, config: dict[str, Any]) -> DesktopBackend:
    display = Gdk.Display.get_default()
    if display is None:
        raise RuntimeError("No graphical display is available")
    kind = display_kind(display)
    if kind == "win32":
        return WindowsBackend(window, config)
    if is_gnome_session(os.environ):
        return GnomeBackend(window, config)
    layer_shell = load_layer_shell() if kind == "wayland" else None
    supported = bool(
        layer_shell is not None and getattr(layer_shell, "is_supported", lambda: False)()
    )
    selection = select_backend(kind, supported)
    if selection.name == "layer-shell":
        return LayerShellBackend(window, config, layer_shell)
    if selection.name == "x11":
        return X11Backend(window, config)
    return WindowBackend(window, config)


class WindowBackend:
    """Managed window: the desktop places a regular, closable window."""

    def __init__(self, window: Any, config: dict[str, Any]) -> None:
        self.window = window
        self.config = config
        self.selection = select_backend("wayland", False)
        self.open_position = 0
        self.idle_position = 0
        self.position = 0

    def initialize(self) -> None:
        self.window.set_decorated(True)
        self.window.set_focus_on_map(False)

    def apply_position(self, monitor: Any, initial: bool, expanded: bool) -> None:
        # The desktop owns placement and output selection for managed windows.
        pass

    def sync_stacking(self, expanded: bool) -> None:
        pass

    def set_keyboard_interactivity(self, enabled: bool) -> None:
        pass

    def focus_on_expand(self) -> None:
        self.window.present()

    def get_position(self) -> int:
        return self.position

    def set_position(self, value: int) -> None:
        self.position = value

    def restore(self) -> None:
        """Managed windows do not need layer surface recreation after sleep."""
        pass


class GnomeBackend(WindowBackend):
    """GNOME integration using a normal window on Wayland and X11."""

    def __init__(self, window: Any, config: dict[str, Any]) -> None:
        super().__init__(window, config)
        self.selection = BackendSelection(
            "window",
            Capabilities(False, False, False, False),
            "GNOME normal window. Open CornerNote or use corner-note toggle "
            "to show it; toggle again or close the window to hide it and "
            "preserve your draft. "
            "GNOME manages placement, monitor selection, and stacking.",
        )


class WindowsBackend(WindowBackend):
    """Native GTK Win32 integration using a normal desktop window."""

    def __init__(self, window: Any, config: dict[str, Any]) -> None:
        super().__init__(window, config)
        self.selection = BackendSelection(
            "window",
            Capabilities(False, False, False, False),
            "Windows normal window. Open CornerNote to show it; use "
            "corner-note toggle or close the window to hide it and preserve "
            "your draft. Windows manages placement and stacking.",
        )


class X11Backend(WindowBackend):
    """Edge overlay using EWMH hints; the window manager has the final say."""

    def __init__(self, window: Any, config: dict[str, Any]) -> None:
        super().__init__(window, config)
        self.selection = select_backend("x11", False)
        self.x = 0
        self.current_stacking: bool | None = None

    def initialize(self) -> None:
        self.window.set_decorated(False)
        self.window.set_type_hint(Gdk.WindowTypeHint.UTILITY)
        self.window.set_skip_taskbar_hint(True)
        self.window.set_skip_pager_hint(True)
        self.window.set_gravity(Gdk.Gravity.NORTH_WEST)
        self.window.set_focus_on_map(False)
        self.window.stick()

    def apply_position(self, monitor: Any, initial: bool, expanded: bool) -> None:
        if monitor is None:
            # Outputs can disappear briefly during hotplug or resume. Keep the
            # last placement until GDK announces a screen again.
            return
        geometry = monitor.get_geometry()
        placement = window_placement(
            self.config,
            Rectangle(geometry.x, geometry.y, geometry.width, geometry.height),
        )
        self.x = placement.x
        self.open_position = placement.y
        self.idle_position = placement.collapsed_y
        self.set_position(self.open_position if expanded else self.idle_position)

    def set_position(self, value: int) -> None:
        self.position = value
        self.window.move(self.x, value)

    def sync_stacking(self, expanded: bool) -> None:
        mode = self.config.get("layer", "bottom")
        above = mode == "overlay" or (mode == "auto" and expanded)
        if above != self.current_stacking:
            # Clear the opposite hint first: ABOVE and BELOW are mutually exclusive.
            if above:
                self.window.set_keep_below(False)
                self.window.set_keep_above(True)
            else:
                self.window.set_keep_above(False)
                self.window.set_keep_below(True)
            self.current_stacking = above

    def set_keyboard_interactivity(self, enabled: bool) -> None:
        self.window.set_accept_focus(enabled)


class LayerShellBackend(WindowBackend):
    """The existing Plasma overlay, also usable on other layer-shell compositors."""

    def __init__(
        self, window: Any, config: dict[str, Any], layer_shell: Any
    ) -> None:
        super().__init__(window, config)
        self.selection = select_backend("wayland", True)
        self.layer_shell = layer_shell
        self.edge = layer_shell.Edge.TOP
        self.current_layer: Any = None

    def initialize(self) -> None:
        self.layer_shell.init_for_window(self.window)
        self.restore()

    def restore(self) -> None:
        self.layer_shell.set_namespace(self.window, "cornernote")
        # Do not reserve screen space. On Plasma, stacking determines whether
        # native panels cover the overlay; an exclusive zone cannot avoid them.
        self.layer_shell.set_exclusive_zone(self.window, 0)
        self.current_layer = None

    def sync_stacking(self, expanded: bool) -> None:
        mode = self.config.get("layer", "bottom")
        layers = self.layer_shell.Layer
        layer = (
            layers.OVERLAY
            if mode == "overlay" or (mode == "auto" and expanded)
            else layers.BOTTOM
        )
        if layer != self.current_layer:
            self.layer_shell.set_layer(self.window, layer)
            self.current_layer = layer

    def set_keyboard_interactivity(self, enabled: bool) -> None:
        self.layer_shell.set_keyboard_interactivity(self.window, enabled)

    def focus_on_expand(self) -> None:
        # The layer-shell keyboard mode supplies focus; presenting on hover
        # would interfere with the compositor's layer stacking policy.
        pass

    def apply_position(self, monitor: Any, initial: bool, expanded: bool) -> None:
        layer = self.layer_shell
        if monitor is not None:
            layer.set_monitor(self.window, monitor)
            geometry = monitor.get_geometry()
            screen_width, screen_height = geometry.width, geometry.height
        else:
            # Preserve the original resume behavior while outputs are being
            # rediscovered. Passing None to set_monitor is not supported by GI.
            screen = Gdk.Screen.get_default()
            screen_width = screen.get_width() if screen else self.config["width"]
            screen_height = screen.get_height() if screen else self.config["height"]
        for edge in (layer.Edge.TOP, layer.Edge.BOTTOM, layer.Edge.LEFT, layer.Edge.RIGHT):
            layer.set_anchor(self.window, edge, False)
            layer.set_margin(self.window, edge, 0)

        horizontal = self.config.get("position_horizontal", "right")
        if horizontal == "left":
            x_edge = layer.Edge.LEFT
            x_margin = self.config.get("offset_x", 0)
        elif horizontal == "center":
            x_edge = layer.Edge.LEFT
            x_margin = round((screen_width - self.config["width"]) / 2) + self.config.get("offset_x", 0)
        else:
            x_edge = layer.Edge.RIGHT
            x_margin = self.config.get("margin_right", 20) - self.config.get("offset_x", 0)
        layer.set_anchor(self.window, x_edge, True)
        layer.set_margin(self.window, x_edge, int(x_margin))

        vertical = self.config.get("position_vertical", "top")
        offset_y = self.config.get("offset_y", 0)
        visible_tab = max(1, round(self.config["height"] * self.config["idle_fraction"]))
        if vertical == "top":
            self.edge = layer.Edge.TOP
            base = max(offset_y, 1 - visible_tab)
        elif vertical == "center":
            self.edge = layer.Edge.TOP
            base = round((screen_height - self.config["height"]) / 2) + offset_y
        else:
            self.edge = layer.Edge.BOTTOM
            base = -min(offset_y, visible_tab - 1)
        layer.set_anchor(self.window, self.edge, True)
        self.open_position = int(base)
        self.idle_position = self.open_position - (
            self.config["height"] - round(self.config["height"] * self.config["idle_fraction"])
        )
        self.set_position(self.open_position if expanded and not initial else self.idle_position)

    def get_position(self) -> int:
        return self.layer_shell.get_margin(self.window, self.edge)

    def set_position(self, value: int) -> None:
        self.position = value
        self.layer_shell.set_margin(self.window, self.edge, value)
