"""Window integration contract shared by frontends and host platforms.

No GTK, operating-system detection, or support policy belongs here. A native
frontend supplies its own window/monitor objects to the injected factory.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Protocol


class BackendUnavailableError(ValueError):
    """No installed window integration can handle the selected display."""


@dataclass(frozen=True)
class Capabilities:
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
    """Screen rectangle in a frontend's logical desktop coordinates."""

    x: int
    y: int
    width: int
    height: int


@dataclass(frozen=True)
class WindowPlacement:
    x: int
    y: int
    collapsed_y: int


class DesktopBackend(Protocol):
    """Requests the editor makes of a host-specific window integration.

    The shared mutable config is owned by the application; integrations read
    it again when applying settings. Positions are backend-defined animation
    coordinates, rather than an assumption about any native window API.
    """

    selection: BackendSelection
    open_position: int
    idle_position: int

    def initialize(self) -> None: ...
    def apply_position(self, monitor: Any, initial: bool, expanded: bool) -> None: ...
    def sync_stacking(self, expanded: bool) -> None: ...
    def set_keyboard_interactivity(self, enabled: bool) -> None: ...
    def focus_on_expand(self) -> None: ...
    def get_position(self) -> int: ...
    def set_position(self, value: int) -> None: ...
    def restore(self) -> None: ...


BackendFactory = Callable[[Any, dict[str, Any]], DesktopBackend]
