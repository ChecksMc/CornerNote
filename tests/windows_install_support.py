"""Portable assertions used by the native Windows installation smoke test."""

from pathlib import PurePath, PureWindowsPath
import re


def shortcut_launch_arguments(arguments: str, bootstrap: PurePath) -> list[str]:
    """Validate the quoted shortcut command without requiring one slash style.

    MSYS2 Python can spell paths with forward slashes while WScript emits
    backslashes. Compare only the path using Windows semantics, leaving the
    launch verb and quoting strict, then return the shortcut's actual argv.
    """
    match = re.fullmatch(r'"([^"\r\n]+)"\s+launch', arguments)
    assert match is not None, f"Unexpected CornerNote shortcut arguments: {arguments!r}"
    assert PureWindowsPath(match[1]) == PureWindowsPath(bootstrap), (
        f"Shortcut points to {match[1]!r}, expected {str(bootstrap)!r}"
    )
    return [match[1], "launch"]
