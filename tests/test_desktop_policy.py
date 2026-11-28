"""Desktop selection does not require GTK or a running graphical session."""

from dataclasses import FrozenInstanceError
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from desktop_policy import (
    Rectangle,
    select_backend,
    window_placement,
)
from desktop_contract import BackendUnavailableError
from session_policy import (
    UnsupportedSessionError, is_gnome_session, require_supported_linux_session,
)


class DesktopPolicyTests(unittest.TestCase):
    def test_gnome_variants_are_explicitly_outside_scope(self):
        for desktop in ("GNOME", "ubuntu:GNOME", "GNOME-Classic:GNOME", "gnome-flashback", " GNOME "):
            for key in ("XDG_CURRENT_DESKTOP", "XDG_SESSION_DESKTOP", "DESKTOP_SESSION"):
                with self.subTest(desktop=desktop, key=key):
                    env = {key: desktop}
                    self.assertTrue(is_gnome_session(env))
                    with self.assertRaisesRegex(UnsupportedSessionError, "non-GNOME"):
                        require_supported_linux_session(env)
                    # Capabilities remain reusable by a future GNOME host.
                    self.assertEqual(select_backend("x11", False).name, "x11")

    def test_other_desktops_and_unknown_window_managers_are_accepted(self):
        for desktop in ("KDE", "sway", "Hyprland", "X-Cinnamon", "MATE", "XFCE", "LXQt", "Budgie", ""):
            with self.subTest(desktop=desktop):
                env = {"XDG_CURRENT_DESKTOP": desktop}
                self.assertFalse(is_gnome_session(env))
                require_supported_linux_session(env)
                self.assertEqual(select_backend("x11", False).name, "x11")

    def test_budgie_gnome_component_token_is_not_a_gnome_session(self):
        for current in ("Budgie:GNOME", "X-Budgie:GNOME", "budgie;gnome"):
            with self.subTest(current=current):
                env = {"XDG_CURRENT_DESKTOP": current, "DESKTOP_SESSION": "budgie-desktop"}
                self.assertFalse(is_gnome_session(env))
                require_supported_linux_session(env)
                self.assertEqual(select_backend("x11", False).name, "x11")

    def test_wayland_uses_probed_protocol_not_a_desktop_allowlist(self):
        for desktop in ("KDE", "sway", "Hyprland", "", "future-compositor"):
            with self.subTest(desktop=desktop):
                env = {"XDG_CURRENT_DESKTOP": desktop}
                require_supported_linux_session(env)
                overlay = select_backend("wayland", True)
                fallback = select_backend("wayland", False)
                self.assertEqual(overlay.name, "layer-shell")
                self.assertTrue(overlay.capabilities.edge_overlay)
                self.assertEqual(fallback.name, "window")
                self.assertFalse(fallback.capabilities.edge_overlay)
                self.assertFalse(fallback.capabilities.absolute_position)
                self.assertFalse(fallback.capabilities.monitor_selection)
                self.assertFalse(fallback.capabilities.stacking)

    def test_actual_x11_display_takes_precedence_over_wayland_session(self):
        selected = select_backend("x11", True)
        self.assertEqual(selected.name, "x11")

    def test_capabilities_are_immutable(self):
        selected = select_backend("wayland", True)
        with self.assertRaises(FrozenInstanceError):
            selected.capabilities.stacking = False

    def test_missing_or_non_native_display_reports_actionable_error(self):
        for kind in ("", "broadway", "unknown"):
            with self.subTest(kind=kind):
                with self.assertRaisesRegex(BackendUnavailableError, "X11 or Wayland"):
                    select_backend(kind, False)


class WindowPlacementTests(unittest.TestCase):
    def setUp(self):
        self.config = {
            "width": 380,
            "height": 340,
            "idle_fraction": 0.04,
            "position_horizontal": "right",
            "position_vertical": "top",
            "margin_right": 20,
            "offset_x": 0,
            "offset_y": 0,
        }
        self.monitor = Rectangle(-1920, 200, 1920, 1080)

    def test_secondary_monitor_origin_and_default_corner(self):
        placement = window_placement(self.config, self.monitor)
        self.assertEqual((placement.x, placement.y), (-400, 200))
        self.assertEqual(placement.collapsed_y, -126)

    def test_signed_offsets_follow_desktop_axes_for_every_anchor(self):
        for horizontal, x in (("left", -1910), ("center", -1140), ("right", -390)):
            for vertical, y, collapsed_y in (("top", 205, -121), ("center", 575, 249), ("bottom", 945, 1271)):
                with self.subTest(horizontal=horizontal, vertical=vertical):
                    config = dict(self.config, position_horizontal=horizontal, position_vertical=vertical, offset_x=10, offset_y=5)
                    placement = window_placement(config, self.monitor)
                    self.assertEqual((placement.x, placement.y, placement.collapsed_y), (x, y, collapsed_y))

    def test_outward_top_and_bottom_offsets_leave_one_visible_pixel(self):
        for vertical, offset in (("top", -10000), ("bottom", 10000)):
            with self.subTest(vertical=vertical):
                config = dict(self.config, position_vertical=vertical, offset_y=offset)
                placement = window_placement(config, self.monitor)
                if vertical == "top":
                    self.assertEqual(placement.collapsed_y + config["height"], self.monitor.y + 1)
                else:
                    self.assertEqual(placement.collapsed_y, self.monitor.y + self.monitor.height - 1)

    def test_tiny_peek_still_leaves_one_pixel(self):
        config = dict(self.config, idle_fraction=0.0001, offset_y=-99)
        placement = window_placement(config, self.monitor)
        self.assertEqual(placement.collapsed_y + config["height"], self.monitor.y + 1)


if __name__ == "__main__":
    unittest.main()
