"""Exercise GTK integration decisions without a display or GI installation."""

import importlib.util
import os
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, call, patch

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

@pytest.fixture
def desktop():
    """Load an isolated integration module, leaving real GTK imports untouched."""
    gi = ModuleType("gi")
    gi.require_version = Mock()
    repository = ModuleType("gi.repository")
    repository.Gdk = SimpleNamespace(
        Display=SimpleNamespace(get_default=Mock()),
        Screen=SimpleNamespace(get_default=Mock(return_value=None)),
        WindowTypeHint=SimpleNamespace(UTILITY="utility"),
        Gravity=SimpleNamespace(NORTH_WEST="north-west"),
    )
    spec = importlib.util.spec_from_file_location("cornernote_test_desktop", SRC / "desktop.py")
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"gi": gi, "gi.repository": repository}):
        spec.loader.exec_module(module)
    with patch.dict(os.environ, {}, clear=True):
        yield module


@pytest.fixture
def config():
    return {
        "width": 380,
        "height": 340,
        "idle_fraction": 0.04,
        "margin_right": 20,
        "position_horizontal": "right",
        "position_vertical": "top",
        "offset_x": 0,
        "offset_y": 0,
        "layer": "bottom",
    }


def monitor(x=0, y=0, width=1920, height=1080):
    return SimpleNamespace(
        get_geometry=lambda: SimpleNamespace(x=x, y=y, width=width, height=height)
    )


def layer_api():
    margins = {}
    layer = Mock()
    layer.Edge = SimpleNamespace(TOP="top", BOTTOM="bottom", LEFT="left", RIGHT="right")
    layer.Layer = SimpleNamespace(BOTTOM="bottom-layer", OVERLAY="overlay-layer")
    layer.set_margin.side_effect = lambda _window, edge, value: margins.__setitem__(edge, value)
    layer.get_margin.side_effect = lambda _window, edge: margins[edge]
    return layer


def test_managed_window_leaves_placement_and_stacking_to_compositor(desktop, config):
    window = Mock()
    backend = desktop.WindowBackend(window, config)
    backend.initialize()
    backend.apply_position(monitor(), initial=True, expanded=False)
    backend.sync_stacking(True)
    backend.set_keyboard_interactivity(True)
    backend.restore()

    assert not backend.selection.capabilities.edge_overlay
    window.set_decorated.assert_called_once_with(True)
    window.set_focus_on_map.assert_called_once_with(False)
    window.move.assert_not_called()
    window.set_keep_above.assert_not_called()
    window.set_keep_below.assert_not_called()
    window.set_accept_focus.assert_not_called()


def test_x11_placement_uses_global_monitor_coordinates_and_selected_edge(desktop, config):
    window = Mock()
    backend = desktop.X11Backend(window, config)
    config.update(position_vertical="bottom", offset_y=1000)
    backend.apply_position(monitor(x=-1920, y=-1080), initial=True, expanded=False)

    # The selected monitor ends at (0, 0). Clamping leaves one idle pixel;
    # neither monitor origin may be lost when converting to desktop coordinates.
    assert backend.open_position == -327
    assert backend.idle_position == -1
    window.move.assert_called_with(-400, -1)
    backend.apply_position(monitor(x=-1920, y=-1080), initial=False, expanded=True)
    window.move.assert_called_with(-400, -327)
    backend.set_position(-200)
    window.move.assert_called_with(-400, -200)
    assert backend.get_position() == -200


def test_x11_focus_is_enabled_only_when_requested(desktop, config):
    window = Mock()
    backend = desktop.X11Backend(window, config)
    backend.initialize()
    backend.set_keyboard_interactivity(False)
    backend.set_keyboard_interactivity(True)
    window.set_focus_on_map.assert_called_once_with(False)
    assert window.set_accept_focus.call_args_list == [call(False), call(True)]
    window.set_skip_taskbar_hint.assert_called_once_with(True)
    window.set_skip_pager_hint.assert_called_once_with(True)


def test_x11_keeps_last_position_while_outputs_are_unavailable(desktop, config):
    window = Mock()
    backend = desktop.X11Backend(window, config)
    backend.apply_position(monitor(), initial=True, expanded=False)
    original = (backend.open_position, backend.idle_position, backend.get_position())
    window.reset_mock()
    backend.apply_position(None, initial=False, expanded=False)
    assert (backend.open_position, backend.idle_position, backend.get_position()) == original
    window.move.assert_not_called()


def test_x11_auto_stacking_clears_opposite_hint_before_raising_or_lowering(desktop, config):
    window = Mock()
    config["layer"] = "auto"
    backend = desktop.X11Backend(window, config)
    backend.sync_stacking(False)
    backend.sync_stacking(False)
    backend.sync_stacking(True)
    backend.sync_stacking(True)
    backend.sync_stacking(False)
    assert window.mock_calls == [
        call.set_keep_above(False), call.set_keep_below(True),
        call.set_keep_below(False), call.set_keep_above(True),
        call.set_keep_above(False), call.set_keep_below(True),
    ]


@pytest.mark.parametrize("mode,above", [("bottom", False), ("overlay", True)])
def test_x11_fixed_stacking_does_not_change_on_expand(desktop, config, mode, above):
    window = Mock()
    config["layer"] = mode
    backend = desktop.X11Backend(window, config)
    backend.sync_stacking(False)
    backend.sync_stacking(True)
    backend.sync_stacking(False)
    window.set_keep_above.assert_called_once_with(above)
    window.set_keep_below.assert_called_once_with(not above)


def test_layer_shell_preserves_initial_collapsed_geometry_and_surface_options(desktop, config):
    window, layer = Mock(), layer_api()
    backend = desktop.LayerShellBackend(window, config, layer)
    backend.initialize()
    screen = monitor()
    backend.apply_position(screen, initial=True, expanded=False)
    backend.sync_stacking(False)
    layer.init_for_window.assert_called_once_with(window)
    layer.set_namespace.assert_called_once_with(window, "cornernote")
    layer.set_exclusive_zone.assert_called_once_with(window, 0)
    layer.set_monitor.assert_called_once_with(window, screen)
    layer.set_anchor.assert_any_call(window, layer.Edge.RIGHT, True)
    layer.set_margin.assert_any_call(window, layer.Edge.RIGHT, 20)
    assert backend.open_position == 0
    assert backend.idle_position == -326
    assert backend.get_position() == -326
    layer.set_layer.assert_called_once_with(window, layer.Layer.BOTTOM)


def test_layer_shell_switching_edges_clears_old_anchors_and_margins(desktop, config):
    window, layer = Mock(), layer_api()
    backend = desktop.LayerShellBackend(window, config, layer)
    backend.apply_position(monitor(), initial=True, expanded=False)
    config.update(position_horizontal="left", position_vertical="bottom", offset_x=30, offset_y=1000)
    layer.reset_mock()
    backend.apply_position(monitor(), initial=False, expanded=True)
    for edge in (layer.Edge.TOP, layer.Edge.BOTTOM, layer.Edge.LEFT, layer.Edge.RIGHT):
        layer.set_anchor.assert_any_call(window, edge, False)
        layer.set_margin.assert_any_call(window, edge, 0)
    layer.set_anchor.assert_any_call(window, layer.Edge.LEFT, True)
    layer.set_anchor.assert_any_call(window, layer.Edge.BOTTOM, True)
    layer.set_margin.assert_any_call(window, layer.Edge.LEFT, 30)
    assert backend.open_position == -13
    assert backend.idle_position == -339
    assert backend.get_position() == -13


def test_layer_shell_restore_reapplies_stacking_even_when_mode_is_unchanged(desktop, config):
    window, layer = Mock(), layer_api()
    config["layer"] = "auto"
    backend = desktop.LayerShellBackend(window, config, layer)
    backend.initialize()
    backend.sync_stacking(False)
    backend.sync_stacking(True)
    backend.sync_stacking(True)
    backend.restore()
    backend.sync_stacking(True)
    assert layer.set_layer.call_args_list == [
        call(window, layer.Layer.BOTTOM),
        call(window, layer.Layer.OVERLAY),
        call(window, layer.Layer.OVERLAY),
    ]


def test_layer_shell_can_restore_before_gdk_rediscovers_outputs(desktop, config):
    window, layer = Mock(), layer_api()
    config.update(position_horizontal="center", position_vertical="center")
    desktop.Gdk.Screen.get_default.return_value = SimpleNamespace(
        get_width=lambda: 1920, get_height=lambda: 1080,
    )
    backend = desktop.LayerShellBackend(window, config, layer)
    backend.restore()
    backend.apply_position(None, initial=True, expanded=False)
    assert backend.open_position == 370
    assert backend.get_position() == 44
    layer.set_monitor.assert_not_called()


@pytest.mark.parametrize("name,expected", [
    ("GdkX11Display", "x11"), ("GdkWaylandDisplay", "wayland"),
    ("GdkWin32Display", "win32"),
])
def test_display_probe_uses_actual_gdk_type(desktop, name, expected):
    os.environ["XDG_SESSION_TYPE"] = "wayland" if expected == "x11" else "x11"
    assert desktop.display_kind(SimpleNamespace(__gtype__=SimpleNamespace(name=name))) == expected


def test_create_backend_does_not_load_layer_shell_for_x11(desktop, config):
    desktop.Gdk.Display.get_default.return_value = SimpleNamespace(
        __gtype__=SimpleNamespace(name="GdkX11Display")
    )
    with patch.object(desktop, "load_layer_shell") as loader:
        backend = desktop.create_backend(Mock(), config)
    assert isinstance(backend, desktop.X11Backend)
    loader.assert_not_called()


@pytest.mark.parametrize("available,supported,expected", [
    (False, False, "window"), (True, False, "window"), (True, True, "layer-shell"),
])
def test_wayland_requires_binding_and_compositor_protocol_for_overlay(desktop, config, available, supported, expected):
    desktop.Gdk.Display.get_default.return_value = SimpleNamespace(
        __gtype__=SimpleNamespace(name="GdkWaylandDisplay")
    )
    layer = layer_api() if available else None
    if layer is not None:
        layer.is_supported.return_value = supported
    with patch.object(desktop, "load_layer_shell", return_value=layer):
        backend = desktop.create_backend(Mock(), config)
    assert backend.selection.name == expected


def test_missing_optional_typelib_returns_normal_window_path(desktop):
    gi = ModuleType("gi")
    gi.require_version = Mock(side_effect=ValueError("Namespace GtkLayerShell not available"))
    with patch.dict(sys.modules, {"gi": gi}):
        assert desktop.load_layer_shell() is None


def test_no_display_has_actionable_error(desktop, config):
    desktop.Gdk.Display.get_default.return_value = None
    with pytest.raises(RuntimeError, match="No graphical display"):
        desktop.create_backend(Mock(), config)


@pytest.mark.parametrize("display_type", ["GdkX11Display", "GdkWaylandDisplay"])
@pytest.mark.parametrize("identifiers", [
    {"XDG_CURRENT_DESKTOP": "ubuntu:GNOME"},
    {"XDG_CURRENT_DESKTOP": "GNOME-Classic:GNOME"},
    {"XDG_SESSION_DESKTOP": "gnome-wayland"},
    {"DESKTOP_SESSION": "gnome"},
])
def test_gnome_uses_decorated_managed_window_without_layer_shell_probe(
    desktop, config, display_type, identifiers,
):
    desktop.Gdk.Display.get_default.return_value = SimpleNamespace(
        __gtype__=SimpleNamespace(name=display_type)
    )
    window = Mock()
    with patch.dict(os.environ, identifiers), patch.object(desktop, "load_layer_shell") as loader:
        backend = desktop.create_backend(window, config)
    assert isinstance(backend, desktop.GnomeBackend)
    loader.assert_not_called()
    backend.initialize()
    backend.apply_position(monitor(), initial=True, expanded=False)
    backend.sync_stacking(True)
    backend.focus_on_expand()
    window.set_decorated.assert_called_once_with(True)
    window.present.assert_called_once_with()
    window.move.assert_not_called()
    window.set_type_hint.assert_not_called()
    window.set_keep_above.assert_not_called()
    assert not any(vars(backend.selection.capabilities).values())
    assert "GNOME normal window" in backend.selection.reason
    assert "preserve your draft" in backend.selection.reason


@pytest.mark.parametrize("display_type", ["GdkX11Display", "GdkWaylandDisplay"])
def test_budgie_compatibility_token_keeps_overlay_backend(desktop, config, display_type):
    desktop.Gdk.Display.get_default.return_value = SimpleNamespace(
        __gtype__=SimpleNamespace(name=display_type)
    )
    layer = layer_api()
    layer.is_supported.return_value = True
    with patch.dict(os.environ, {"XDG_CURRENT_DESKTOP": "Budgie:GNOME"}), \
         patch.object(desktop, "load_layer_shell", return_value=layer):
        backend = desktop.create_backend(Mock(), config)
    expected = desktop.X11Backend if "X11" in display_type else desktop.LayerShellBackend
    assert isinstance(backend, expected)


def test_native_windows_uses_managed_backend_without_linux_protocols(desktop, config):
    desktop.Gdk.Display.get_default.return_value = SimpleNamespace(
        __gtype__=SimpleNamespace(name="GdkWin32Display")
    )
    window = Mock()
    # Native display selection also wins over stale session identifiers.
    with patch.dict(os.environ, {"XDG_CURRENT_DESKTOP": "GNOME"}), \
         patch.object(desktop, "load_layer_shell") as loader:
        backend = desktop.create_backend(window, config)
    assert isinstance(backend, desktop.WindowsBackend)
    loader.assert_not_called()
    backend.initialize()
    backend.focus_on_expand()
    window.set_decorated.assert_called_once_with(True)
    window.present.assert_called_once_with()
    assert not any(vars(backend.selection.capabilities).values())
    assert "Windows normal window" in backend.selection.reason
