"""Path policy supplied to the configuration core by a platform integration.

Linux retains its XDG locations. Windows uses per-user application data and
expands the existing runtime-directory placeholder for endpoint metadata.
"""

from __future__ import annotations

import os
import ntpath
import re
import sys
from pathlib import Path
from typing import Protocol


class PathProvider(Protocol):
    @property
    def config_path(self) -> Path:
        """Return the platform's default CornerNote configuration file."""
        ...

    @property
    def state_dir(self) -> Path:
        """Return the local, persistent per-user application state directory."""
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

    @property
    def state_dir(self) -> Path:
        root = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state"
        return Path(root) / "cornernote"

    def expand(self, value: str) -> str:
        if "${XDG_RUNTIME_DIR}" in value and not os.environ.get("XDG_RUNTIME_DIR"):
            value = value.replace("${XDG_RUNTIME_DIR}", f"/tmp/cornernote-{os.getuid()}")
        return os.path.expandvars(os.path.expanduser(value))


class WindowsPaths:
    """Per-user Windows locations, independent of MSYS2's Unix-style HOME."""

    @property
    def home(self) -> Path:
        home = os.environ.get("USERPROFILE")
        if not home and os.environ.get("HOMEPATH"):
            home = os.environ.get("HOMEDRIVE", "") + os.environ["HOMEPATH"]
        return Path(home) if home else Path.home()

    @property
    def config_path(self) -> Path:
        roaming = os.environ.get("APPDATA")
        root = Path(roaming) if roaming else self.home / "AppData" / "Roaming"
        return root / "CornerNote" / "config.json"

    @property
    def runtime_dir(self) -> Path:
        local = os.environ.get("LOCALAPPDATA")
        root = Path(local) if local else self.home / "AppData" / "Local"
        return root / "CornerNote"

    @property
    def state_dir(self) -> Path:
        return self.runtime_dir

    def expand(self, value: str) -> str:
        """Expand Windows/Python path notation without requiring Unix user IDs."""
        environment = {key.casefold(): item for key, item in os.environ.items()}
        def replace_variable(match: re.Match[str]) -> str:
            name = next(group for group in match.groups() if group is not None)
            # Resolve platform defaults only when requested. Expanding an
            # unrelated variable must also work without profile/AppData vars.
            if name.casefold() == "xdg_runtime_dir":
                return str(self.runtime_dir)
            return environment.get(name.casefold(), match.group(0))

        expanded = re.sub(
            r"%([^%]+)%|\$\{([^}]+)\}|\$([A-Za-z_][A-Za-z0-9_]*)",
            replace_variable,
            value,
        )
        if expanded == "~" or expanded.startswith(("~/", "~\\")):
            expanded = str(self.home) + expanded[1:]
        return expanded


def default_paths() -> PathProvider:
    """Choose the shipped host's paths without changing configuration parsing."""
    return WindowsPaths() if sys.platform == "win32" else LinuxPaths()


def validate_windows_note_path(value: str | Path) -> None:
    """Prevent device or stream writes masquerading as ordinary note files."""
    if sys.platform != "win32":
        return
    _drive, tail = ntpath.splitdrive(os.fspath(value))
    reserved = getattr(ntpath, "isreserved", None)
    for component in re.split(r"[\\/]", tail):
        if component in ("", ".", ".."):
            continue
        # Retain Python 3.10 support, before ntpath.isreserved was available.
        stem = component.split(".", 1)[0].rstrip(" .").upper()
        invalid = (
            component.endswith((".", " "))
            or re.search(r'[<>:"|?*\x00-\x1f]', component)
            or stem in {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
            or re.fullmatch(r"(?:COM|LPT)[1-9¹²³]", stem)
        )
        if invalid or (reserved is not None and reserved(component)):
            raise ValueError(f"Invalid Windows note path component: {component}")
