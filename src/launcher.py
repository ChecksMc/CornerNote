"""Show the app, starting its daemon when needed, without loading a UI toolkit."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import time

from config import Config
import runtime


def daemon_command() -> list[str]:
    interpreter = Path(sys.executable)
    if sys.platform == "win32":
        windowed = interpreter.with_name("pythonw.exe")
        if windowed.is_file():
            interpreter = windowed
    return [str(interpreter), str(Path(__file__).resolve().with_name("main.py"))]


def launch(config: Config, config_path: str | Path, *, timeout: float = 8.0) -> None:
    """Use an existing daemon or start one and wait for its acknowledgement.

    Only connection failures trigger startup. A rejected command or malformed
    endpoint is reported to the user rather than spawning another daemon.
    """
    endpoint = config["socket_path"]
    try:
        runtime.send_command(endpoint, "show")
        return
    except (FileNotFoundError, ConnectionRefusedError):
        pass
    config_file = Path(config_path).resolve()
    log_file = config_file.parent / "daemon.log"
    log_file.parent.mkdir(parents=True, exist_ok=True)
    environment = dict(os.environ, CORNERNOTE_CONFIG=str(config_file))
    options = (
        {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
        if sys.platform == "win32" else {"start_new_session": True}
    )
    with log_file.open("ab") as log:
        process = subprocess.Popen(
            daemon_command(), stdin=subprocess.DEVNULL, stdout=log, stderr=log,
            env=environment, **options,
        )
    started = time.monotonic()
    last_error: OSError | None = None
    while time.monotonic() - started < timeout:
        try:
            runtime.send_command(endpoint, "show")
            return
        except (FileNotFoundError, ConnectionRefusedError) as exc:
            last_error = exc
        # Allow a concurrent launcher to finish starting its own daemon even
        # if this process loses the endpoint race and exits first.
        if process.poll() is not None and time.monotonic() - started > 0.5:
            raise RuntimeError(f"CornerNote could not start. See {log_file}") from last_error
        time.sleep(0.05)
    raise RuntimeError(f"CornerNote did not become ready. See {log_file}") from last_error
