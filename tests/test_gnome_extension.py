"""Run native-popup interaction checks without accessing a running Shell."""

from pathlib import Path
import shutil
import subprocess

import pytest


def test_shell_popup_interactions():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is needed for the isolated GNOME extension interaction tests")
    script = Path(__file__).with_suffix(".mjs")
    result = subprocess.run(
        [node, "--experimental-vm-modules", str(script)],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
