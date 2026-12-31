"""Portable services can load without a frontend or native host APIs."""

from pathlib import Path
import subprocess
import sys


def test_core_imports_without_gtk_linux_services_or_unix_socket_support():
    src = Path(__file__).resolve().parents[1] / "src"
    source = f"""
import importlib
import importlib.abc
import os
import socket
import sys
sys.path.insert(0, {str(src)!r})
for module, name in ((os, 'getuid'), (socket, 'AF_UNIX')):
    if hasattr(module, name):
        delattr(module, name)
class BlockHost(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in {{
            'gi', 'style', 'desktop', 'main', 'ipc', 'ipc_glib',
            'linux_glib', 'session_policy',
        }}:
            raise ImportError('Host import forbidden: ' + fullname)
sys.meta_path.insert(0, BlockHost())
for name in (
    'state', 'draft_store', 'config', 'palette', 'paths', 'obsidian', 'note_service',
    'history', 'markdown_render', 'desktop_contract', 'desktop_policy',
    'host_contract', 'ipc_protocol',
):
    importlib.import_module(name)
"""
    result = subprocess.run([sys.executable, "-c", source], text=True,
                            capture_output=True, timeout=10)
    assert result.returncode == 0, result.stderr
