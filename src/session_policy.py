"""Current Linux support policy, separate from reusable desktop capabilities."""

from collections.abc import Mapping
import re


class UnsupportedSessionError(ValueError):
    """The selected host integration does not support this session."""


def is_gnome_session(environ: Mapping[str, str]) -> bool:
    """Recognize GNOME identifiers without excluding other GTK desktops."""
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
    """Gate the shipped Linux integration; future hosts choose their own policy."""
    if is_gnome_session(environ):
        raise UnsupportedSessionError(
            "GNOME sessions are outside CornerNote's supported desktop scope. "
            "Run CornerNote in a non-GNOME Wayland or X11 session."
        )
