#!/usr/bin/env python3
"""Install the optional CornerNote GNOME Shell extension for the current user.

This copies the Shell UI, not the application. Keep the checkout and Python
interpreter in place: bridge.json points to them without invoking a shell.
Enabling the extension remains an explicit desktop action.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
UUID = "cornernote@checksmc.github.io"
PAYLOAD = ("extension.js", "stylesheet.css", "metadata.json")
OWNED_FILES = frozenset((*PAYLOAD, "bridge.json"))


def extension_directory(data_home: str | Path | None = None) -> Path:
    """Return the XDG per-user extension directory without creating it."""
    base = data_home or os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share"
    return Path(base).expanduser().resolve() / "gnome-shell/extensions" / UUID


def _metadata(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"Cannot read CornerNote extension metadata at {path}: {exc}") from exc
    if not isinstance(value, dict) or value.get("uuid") != UUID:
        raise ValueError(f"Refusing an extension whose metadata does not identify {UUID}: {path}")
    return value


def _check_destination(destination: Path) -> None:
    """Only replace/remove directories containing this extension's own files."""
    if destination.is_symlink():
        raise ValueError(f"Refusing a symbolic-link extension directory: {destination}")
    if not destination.exists():
        return
    if not destination.is_dir():
        raise ValueError(f"Extension destination is not a directory: {destination}")
    for path in destination.iterdir():
        if path.name not in OWNED_FILES or path.is_symlink() or not path.is_file():
            raise ValueError(f"Refusing to remove unrecognized extension content: {path}")
    _metadata(destination / "metadata.json")


def install(
    root: str | Path = ROOT,
    *,
    data_home: str | Path | None = None,
    executable: str | Path | None = None,
    config_path: str | Path | None = None,
) -> Path:
    """Stage and replace an owned extension, restoring it if publication fails."""
    root = Path(root).resolve()
    source = root / "extensions" / UUID
    for name in PAYLOAD:
        if not (source / name).is_file():
            raise ValueError(f"Missing extension source: {source / name}")
    _metadata(source / "metadata.json")
    launcher = root / "corner-note"
    if not launcher.is_file():
        raise ValueError(f"Missing CornerNote launcher: {launcher}")
    python = Path(executable or sys.executable).resolve()
    if not python.is_file():
        raise ValueError(f"Python interpreter does not exist: {python}")
    command = {"command": [str(python), str(launcher)]}
    configured = config_path if config_path is not None else os.environ.get("CORNERNOTE_CONFIG")
    if configured:
        command["config_path"] = str(Path(configured).expanduser().resolve())

    destination = extension_directory(data_home)
    _check_destination(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f".{UUID}.stage-", dir=destination.parent))
    backup: Path | None = None
    try:
        for name in PAYLOAD:
            shutil.copyfile(source / name, stage / name)
        (stage / "bridge.json").write_text(
            json.dumps(command, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        if destination.exists():
            # Reserve a unique sibling name before moving the old installation.
            backup = Path(tempfile.mkdtemp(prefix=f".{UUID}.backup-", dir=destination.parent))
            backup.rmdir()
            destination.rename(backup)
        try:
            stage.rename(destination)
        except OSError:
            if backup is not None:
                backup.rename(destination)
                backup = None
            raise
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    if backup is not None:
        shutil.rmtree(backup)
    return destination


def uninstall(*, data_home: str | Path | None = None) -> Path:
    """Remove only a verified CornerNote extension; preserve app/config files."""
    destination = extension_directory(data_home)
    _check_destination(destination)
    if destination.exists():
        shutil.rmtree(destination)
    return destination


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--uninstall", action="store_true", help="remove the per-user extension")
    args = parser.parse_args(argv)
    try:
        if args.uninstall:
            destination = uninstall()
            print(f"Removed CornerNote extension: {destination}")
            print(f"If it is still loaded, run: gnome-extensions disable {UUID}")
            print("Log out and back in if the panel icon remains visible.")
        else:
            destination = install()
            print(f"Installed CornerNote extension: {destination}")
            print("On first installation, log out and back in so GNOME discovers it.")
            print(f"Then run: gnome-extensions enable {UUID}")
            print("After updating an enabled extension, log out and back in to load the new code.")
            print("Click the CornerNote top-bar icon to test the quick-note popup.")
        return 0
    except (OSError, ValueError) as exc:
        print(f"CornerNote extension: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
