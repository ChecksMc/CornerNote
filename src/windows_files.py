"""Windows History reads validated against the actual opened file handle."""

from __future__ import annotations

import ctypes
import os
from pathlib import Path
from typing import Any, BinaryIO


class WindowsFileAPI:
    def __init__(self) -> None:
        from ctypes import wintypes

        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD,
            wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        self.kernel.CreateFileW.restype = wintypes.HANDLE
        self.kernel.GetFileType.argtypes = [wintypes.HANDLE]
        self.kernel.GetFileType.restype = wintypes.DWORD
        self.kernel.GetFileInformationByHandleEx.argtypes = [wintypes.HANDLE,
            ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        self.kernel.GetFileInformationByHandleEx.restype = wintypes.BOOL
        self.kernel.GetFinalPathNameByHandleW.argtypes = [wintypes.HANDLE,
            wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
        self.kernel.GetFinalPathNameByHandleW.restype = wintypes.DWORD
        self.kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self.kernel.CloseHandle.restype = wintypes.BOOL

        class Attributes(ctypes.Structure):
            _fields_ = [("attributes", wintypes.DWORD), ("tag", wintypes.DWORD)]

        self.Attributes = Attributes

    def open(self, path: Path) -> Any:
        # Open the final component itself rather than following a reparse point.
        handle = self.kernel.CreateFileW(str(path), 0x80000000, 7, None, 3,
                                        0x00200000 | 0x02000000, None)
        if handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        return handle

    def attributes(self, handle: Any) -> int:
        info = self.Attributes()
        if not self.kernel.GetFileInformationByHandleEx(handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        if self.kernel.GetFileType(handle) != 1:  # FILE_TYPE_DISK
            raise ValueError("History only opens regular Markdown files")
        return info.attributes

    def final_path(self, handle: Any) -> Path:
        size = self.kernel.GetFinalPathNameByHandleW(handle, None, 0, 0)
        if not size:
            raise ctypes.WinError(ctypes.get_last_error())
        buffer = ctypes.create_unicode_buffer(size + 1)
        written = self.kernel.GetFinalPathNameByHandleW(handle, buffer, len(buffer), 0)
        if not written or written >= len(buffer):
            raise OSError("Cannot resolve the opened History file")
        value = buffer.value
        if value.startswith("\\\\?\\UNC\\"):
            value = "\\\\" + value[8:]
        elif value.startswith("\\\\?\\"):
            value = value[4:]
        return Path(value)

    def detach_descriptor(self, handle: Any) -> int:
        import msvcrt

        return msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)

    def close(self, handle: Any) -> None:
        self.kernel.CloseHandle(handle)


def open_note(vault: Path, relative: Path, *, api: Any = None) -> BinaryIO:
    """Transfer a verified regular file to a Python stream, or close on error."""
    api = WindowsFileAPI() if api is None else api
    handle = api.open(vault / relative)
    try:
        # Exclude directories, symlinks, junctions, and other reparse points.
        if api.attributes(handle) & (0x10 | 0x400):
            raise ValueError("History does not open directories or reparse points")
        final = api.final_path(handle)
        if not final.is_relative_to(vault):
            raise ValueError("History notes must stay inside the configured vault")
        descriptor = api.detach_descriptor(handle)
        handle = None
        try:
            return os.fdopen(descriptor, "rb")
        except BaseException:
            os.close(descriptor)
            raise
    finally:
        if handle is not None:
            api.close(handle)
