"""Path policy supplied to the configuration core by a platform integration.

Linux remains the only shipped provider. Another platform can supply its own
default config location and expansion without adding platform checks to the
configuration parser or changing existing Linux settings.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Protocol


class PathProvider(Protocol):
    @property
    def config_path(self) -> Path:
        """Return the platform's default CornerNote configuration file."""
        ...

    def expand(self, value: str) -> str:
        """Expand a configured path according to this platform's conventions."""
        ...


class LinuxPaths:
    """The existing XDG, home-directory, and Unix runtime-directory behavior."""

    @property
    def config_path(self) -> Path:
        return (
            Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
            / "cornernote"
            / "config.json"
        )

    def expand(self, value: str) -> str:
        if "${XDG_RUNTIME_DIR}" in value and not os.environ.get("XDG_RUNTIME_DIR"):
            value = value.replace("${XDG_RUNTIME_DIR}", f"/tmp/cornernote-{os.getuid()}")
        return os.path.expandvars(os.path.expanduser(value))
