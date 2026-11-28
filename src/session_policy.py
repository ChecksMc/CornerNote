"""Linux desktop identification for host-specific window behavior."""

from collections.abc import Mapping
import re


class UnsupportedSessionError(ValueError):
    """Compatibility exception retained for older application entry points."""


def is_gnome_session(environ: Mapping[str, str]) -> bool:
    """Recognize GNOME identifiers without changing other GTK desktop behavior."""
    current = {
        token.lower()
        for token in re.split(r"[:;\s]+", environ.get("XDG_CURRENT_DESKTOP", ""))
    }
    # Older Budgie sessions include a GNOME component-compatibility token:
    # https://github.com/BuddiesOfBudgie/budgie-desktop/issues/747
    if "budgie" in current or "x-budgie" in current:
        return False
    for key in ("XDG_CURRENT_DESKTOP", "XDG_SESSION_DESKTOP", "DESKTOP_SESSION"):
        for token in re.split(r"[:;\s]+", environ.get(key, "")):
            name = token.lower()
            if name == "gnome" or name.startswith("gnome-"):
                return True
    return False


def require_supported_linux_session(environ: Mapping[str, str]) -> None:
    """Compatibility hook: all Linux desktops, including GNOME, are accepted.

    Display availability is validated by GTK and the backend factory. Desktop
    identification selects behavior rather than rejecting a desktop session.
    """
