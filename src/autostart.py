"""Manage CornerNote's installed login startup without touching its daemon.

The stored application preference is deliberately separate: status describes
the installed login integration, and callers persist a preference only after
``set_enabled`` succeeds. No operation starts, stops, or restarts CornerNote.
"""

from __future__ import annotations

import base64
import configparser
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any, Callable, Mapping


class AutostartError(RuntimeError):
    """The requested installed login integration could not be changed."""


@dataclass(frozen=True)
class AutostartStatus:
    enabled: bool
    available: bool
    detail: str


@dataclass(frozen=True)
class _Service:
    installed: bool
    enabled: bool
    command: str | None
    detail: str = ""


def _atomic_write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".cornernote-autostart-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def _entry_hidden(content: bytes) -> bool:
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.optionxform = str
    try:
        parser.read_string(content.decode("utf-8"))
        entry = parser["Desktop Entry"]
        return (
            entry.get("Hidden", "false").strip().lower() == "true"
            or entry.get("X-GNOME-Autostart-enabled", "true").strip().lower() == "false"
        )
    except (UnicodeError, configparser.Error, KeyError) as exc:
        raise AutostartError("The CornerNote login desktop entry is invalid. Rerun install.sh.") from exc


def _set_entry_hidden(content: bytes, hidden: bool) -> bytes:
    # Validate first, then preserve comments, Exec quoting, and unrelated keys.
    _entry_hidden(content)
    text = content.decode("utf-8")
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines(keepends=True)
    inside = False
    found = False
    insertion = len(lines)
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if inside:
                insertion = index
                break
            inside = stripped == "[Desktop Entry]"
        elif inside and re.match(r"Hidden\s*=", stripped):
            lines[index] = f"Hidden={'true' if hidden else 'false'}{newline}"
            found = True
        elif inside and re.match(r"X-GNOME-Autostart-enabled\s*=", stripped):
            lines[index] = f"X-GNOME-Autostart-enabled={'false' if hidden else 'true'}{newline}"
    if not found:
        if insertion and not lines[insertion - 1].endswith(("\n", "\r")):
            lines[insertion - 1] += newline
        lines.insert(insertion, f"Hidden={'true' if hidden else 'false'}{newline}")
    return "".join(lines).encode("utf-8")


class AutostartManager:
    def __init__(
        self, *, platform: str | None = None,
        environ: Mapping[str, str] | None = None, home: str | Path | None = None,
        run: Callable[..., Any] | None = None,
    ) -> None:
        self.platform = sys.platform if platform is None else platform
        self.environ = dict(os.environ if environ is None else environ)
        self.home = Path(home) if home is not None else Path.home()
        self._run = subprocess.run if run is None else run
        self.config_home = Path(self.environ.get("XDG_CONFIG_HOME", str(self.home / ".config")))
        self.entry = self.config_home / "autostart" / "cornernote-daemon.desktop"
        self.unit = self.config_home / "systemd" / "user" / "cornernote.service"
        self.daemon = self.home / ".local" / "bin" / "cornernote-daemon"
        roaming = Path(self.environ.get("APPDATA", str(self.home / "AppData" / "Roaming")))
        local = Path(self.environ.get("LOCALAPPDATA", str(self.home / "AppData" / "Local")))
        self.startup = roaming / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "CornerNote.lnk"
        self.bootstrap = local / "CornerNote" / "bin" / "cornernote-bootstrap.pyw"

    def _which(self, name: str) -> str | None:
        return shutil.which(name, path=self.environ.get("PATH", ""))

    def _execute(self, arguments: list[str], *, extra_environment: Mapping[str, str] | None = None) -> Any:
        try:
            return self._run(
                arguments, capture_output=True, text=True, timeout=8, check=False,
                env=dict(self.environ, **(extra_environment or {})),
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise AutostartError(f"Could not update CornerNote login startup: {exc}") from exc

    def _service(self) -> _Service:
        command = self._which("systemctl")
        link = self.unit.parent / "graphical-session.target.wants" / self.unit.name
        installed = self.unit.is_file()
        enabled = link.is_symlink() or link.is_file()
        if command is None:
            return _Service(installed or enabled, enabled, None)
        try:
            result = self._execute([command, "--user", "is-enabled", "cornernote.service"])
            state = result.stdout.strip()
            known = state in {"enabled", "enabled-runtime", "disabled", "static", "indirect", "linked", "linked-runtime", "masked", "masked-runtime", "alias"}
            if known:
                return _Service(True, state in {"enabled", "enabled-runtime"}, command)
            return _Service(installed or enabled, enabled, command, result.stderr.strip())
        except AutostartError as exc:
            return _Service(installed or enabled, enabled, command, str(exc))

    def _linux_status(self) -> AutostartStatus:
        service = self._service()
        try:
            content = self.entry.read_bytes() if self.entry.is_file() else None
            entry_enabled = content is not None and not _entry_hidden(content)
        except (OSError, AutostartError) as exc:
            return AutostartStatus(service.enabled, False, str(exc))
        enabled = service.enabled or entry_enabled
        if service.enabled and service.command is None:
            return AutostartStatus(True, False, "CornerNote's user service is enabled, but systemctl is unavailable. Install systemd tools to disable it safely.")
        available = bool(service.installed and service.command) or content is not None or self.daemon.is_file()
        if not available:
            return AutostartStatus(enabled, False, "No managed CornerNote login integration is installed. Run install.sh first. Manual Sway/Niri or other window-manager startup lines must be changed in that configuration.")
        mechanisms = []
        if service.enabled:
            mechanisms.append("systemd user service")
        if entry_enabled:
            mechanisms.append("login desktop entry")
        detail = "Enabled through " + " and ".join(mechanisms) + "." if enabled else "CornerNote login startup is disabled."
        detail += " Manual Sway/Niri or other window-manager startup lines must be changed in that configuration."
        return AutostartStatus(enabled, True, detail)

    def _windows_source(self) -> tuple[Path, Path]:
        try:
            text = self.bootstrap.read_text(encoding="utf-8-sig")
            match = re.search(r'base64\.b64decode\("([A-Za-z0-9+/=]+)"\)', text)
            if match is None:
                raise ValueError("installed bootstrap configuration is missing")
            data = json.loads(base64.b64decode(match.group(1), validate=True))
            interpreter = Path(data["ucrt_bin"]) / "pythonw.exe"
            repository = Path(data["repository"])
            if not interpreter.is_file() or not (repository / "src" / "main.py").is_file():
                raise ValueError("the installed Python runtime or source checkout is missing")
            return interpreter, repository
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise AutostartError("CornerNote's Windows launcher is unavailable. Rerun install-windows.ps1 before enabling login startup.") from exc

    def _powershell(self) -> str | None:
        command = self._which("powershell.exe") or self._which("pwsh.exe")
        if command:
            return command
        root = self.environ.get("SystemRoot")
        candidate = Path(root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe" if root else None
        return str(candidate) if candidate is not None and candidate.is_file() else None

    def get_status(self) -> AutostartStatus:
        if self.platform.startswith("linux"):
            return self._linux_status()
        if self.platform == "win32":
            enabled = self.startup.is_file()
            if enabled:
                return AutostartStatus(True, True, "Enabled through the Windows Startup shortcut.")
            try:
                self._windows_source()
            except AutostartError as exc:
                return AutostartStatus(False, False, str(exc))
            if self._powershell() is None:
                return AutostartStatus(False, False, "PowerShell is required to create the Windows Startup shortcut.")
            return AutostartStatus(False, True, "CornerNote login startup is disabled.")
        return AutostartStatus(False, False, "Login startup management is unavailable on this platform.")

    def set_enabled(self, enabled: bool) -> AutostartStatus:
        if type(enabled) is not bool:
            raise TypeError("enabled must be a boolean")
        try:
            if self.platform.startswith("linux"):
                self._set_linux(enabled)
            elif self.platform == "win32":
                self._set_windows(enabled)
            else:
                raise AutostartError("Login startup management is unavailable on this platform.")
        except OSError as exc:
            raise AutostartError(f"Could not update CornerNote login startup: {exc}") from exc
        status = self.get_status()
        if status.enabled != enabled:
            raise AutostartError(f"The login integration did not reach the requested state. {status.detail}")
        return status

    def _set_linux(self, enabled: bool) -> None:
        service = self._service()
        previous = self.entry.read_bytes() if self.entry.is_file() else None
        if service.enabled and service.command is None:
            raise AutostartError("systemctl is required to disable CornerNote's enabled user service; the running daemon has been left unchanged.")
        manage_service = service.installed and service.command is not None
        # A leftover disabled unit does not prove this desktop activates the
        # graphical-session target or imports its display environment. Retain
        # an installed XDG route unless the service is already the active one.
        use_service = manage_service and (service.enabled or previous is None)
        if enabled and not use_service and previous is None and not self.daemon.is_file():
            raise AutostartError("No CornerNote login launcher is installed. Run install.sh first.")

        # Keep the two login mechanisms mutually exclusive. If systemctl fails,
        # restore the desktop entry exactly and let the caller retain preference.
        changed_entry = False
        try:
            if previous is not None:
                _atomic_write(self.entry, _set_entry_hidden(previous, not enabled or use_service))
                changed_entry = True
            elif enabled and not use_service:
                executable = str(self.daemon).replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("`", "\\`").replace("%", "%%")
                content = f'[Desktop Entry]\nType=Application\nName=CornerNote daemon\nExec="{executable}"\nTerminal=false\nNoDisplay=true\nHidden=false\n'
                _atomic_write(self.entry, content.encode("utf-8"))
                changed_entry = True
            if manage_service:
                operation = "enable" if enabled and use_service else "disable"
                result = self._execute([service.command, "--user", "--no-reload", operation, "cornernote.service"])
                if result.returncode:
                    reason = result.stderr.strip() or result.stdout.strip() or "systemctl failed"
                    raise AutostartError(f"Could not {operation} CornerNote login startup: {reason}")
        except BaseException:
            if changed_entry:
                if previous is None:
                    self.entry.unlink(missing_ok=True)
                else:
                    _atomic_write(self.entry, previous)
            raise

    def _set_windows(self, enabled: bool) -> None:
        if not enabled:
            try:
                self.startup.unlink(missing_ok=True)
            except OSError as exc:
                raise AutostartError(f"Could not remove the CornerNote Startup shortcut: {exc}") from exc
            return
        interpreter, repository = self._windows_source()
        command = self._powershell()
        if command is None:
            raise AutostartError("PowerShell is required to create the Windows Startup shortcut.")
        script = r'''
$ErrorActionPreference = 'Stop'
[IO.Directory]::CreateDirectory((Split-Path -Parent $env:CORNERNOTE_AUTOSTART_SHORTCUT)) | Out-Null
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($env:CORNERNOTE_AUTOSTART_SHORTCUT)
$shortcut.TargetPath = $env:CORNERNOTE_AUTOSTART_TARGET
$shortcut.Arguments = '"' + $env:CORNERNOTE_AUTOSTART_BOOTSTRAP + '" --daemon'
$shortcut.WorkingDirectory = $env:CORNERNOTE_AUTOSTART_REPOSITORY
$shortcut.Description = 'Start CornerNote at login'
$shortcut.Save()
'''
        result = self._execute([command, "-NoProfile", "-NonInteractive", "-Command", script], extra_environment={
            "CORNERNOTE_AUTOSTART_SHORTCUT": str(self.startup),
            "CORNERNOTE_AUTOSTART_TARGET": str(interpreter),
            "CORNERNOTE_AUTOSTART_BOOTSTRAP": str(self.bootstrap),
            "CORNERNOTE_AUTOSTART_REPOSITORY": str(repository),
        })
        if result.returncode:
            reason = result.stderr.strip() or result.stdout.strip() or "PowerShell failed"
            raise AutostartError(f"Could not create the CornerNote Startup shortcut: {reason}")


def get_status() -> AutostartStatus:
    return AutostartManager().get_status()


def set_enabled(enabled: bool) -> AutostartStatus:
    return AutostartManager().set_enabled(enabled)
