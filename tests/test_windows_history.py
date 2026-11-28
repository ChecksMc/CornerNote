"""Windows History scanning and verified handle reads, without Unix dir_fd."""

import io
import os
from pathlib import Path
import stat
import sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import history
import windows_files


class FileAPI:
    def __init__(self, path, *, final=None, attributes=0):
        self.path = path
        self.final = path if final is None else final
        self.flags = attributes
        self.closed = []

    def open(self, _path):
        self.descriptor = os.open(self.path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
        return self.descriptor

    def attributes(self, handle):
        return self.flags

    def final_path(self, handle):
        return self.final

    def detach_descriptor(self, handle):
        return handle

    def close(self, handle):
        self.closed.append(handle)
        os.close(handle)


def test_verified_file_transfers_ownership_to_the_read_stream(tmp_path):
    note = tmp_path / "note.md"
    note.write_bytes(b"# Markdown\n")
    api = FileAPI(note)
    with windows_files.open_note(tmp_path, Path("note.md"), api=api) as stream:
        assert stream.read() == b"# Markdown\n"
    assert api.closed == []
    with pytest.raises(OSError):
        os.fstat(api.descriptor)


@pytest.mark.parametrize("attributes,outside", [(0x400, False), (0x10, False), (0, True)])
def test_reparse_points_directories_or_redirected_files_are_closed_and_refused(tmp_path, attributes, outside):
    note = tmp_path / "note.md"
    note.write_text("Keep inside the vault")
    final = tmp_path.parent / "outside.md" if outside else note
    api = FileAPI(note, final=final, attributes=attributes)
    with pytest.raises(ValueError):
        windows_files.open_note(tmp_path, Path("note.md"), api=api)
    assert api.closed == [api.descriptor]
    with pytest.raises(OSError):
        os.fstat(api.descriptor)


def test_windows_scan_does_not_require_fwalk_or_include_hidden_entries(tmp_path):
    (tmp_path / "visible.md").write_text("Visible")
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes/nested.MD").write_text("Nested")
    (tmp_path / ".hidden").mkdir()
    (tmp_path / ".hidden/no.md").write_text("Hidden")
    (tmp_path / ".hidden.md").write_text("Hidden")
    with patch.object(history.sys, "platform", "win32"), \
            patch.object(history.os, "fwalk", side_effect=AssertionError("Unix API"), create=True):
        notes = history.list_notes({"default_vault_path": str(tmp_path)})
    assert {note.path.as_posix() for note in notes} == {"visible.md", "notes/nested.MD"}


def test_windows_reparse_directory_is_not_followed(tmp_path):
    attributes = SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x400)
    with patch.object(Path, "lstat", return_value=attributes):
        assert history._is_link(tmp_path / "junction")


def test_windows_reader_checks_real_file_and_retains_preview_bounds(tmp_path):
    note = tmp_path / "note.md"
    note.write_bytes(b"# UTF-8 Markdown\n")
    config = {"default_vault_path": str(tmp_path)}
    if sys.platform == "win32":
        assert history.read_note(config, "note.md") == "# UTF-8 Markdown\n"
        with pytest.raises(ValueError, match="too large"):
            history.read_note(config, "note.md", max_bytes=3)
    else:
        # Native Win32 calls are exercised by the same test on Windows CI.
        with patch.object(history.sys, "platform", "win32"), \
                patch.object(windows_files, "open_note", side_effect=lambda *_args: io.BytesIO(note.read_bytes())) as reader:
            assert history.read_note(config, "note.md") == "# UTF-8 Markdown\n"
            with pytest.raises(ValueError, match="too large"):
                history.read_note(config, "note.md", max_bytes=3)
        assert reader.call_count == 2
