from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

DEFAULT_MUTEX_NAME = "Local\\YT-Sniper.SingleInstance.Mutex"
ERROR_ALREADY_EXISTS = 183


def focus_existing_window(title: str = "YT-Sniper") -> bool:
    """Best-effort bring an existing YT-Sniper window to the foreground on Windows."""
    if not sys.platform.startswith("win"):
        return False
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, title)
        if not hwnd:
            return False
        sw_show = 5
        sw_restore = 9
        cmd = sw_restore if user32.IsIconic(hwnd) else sw_show
        user32.ShowWindow(hwnd, cmd)
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


class SingleInstanceGuard:
    """Windows named-mutex guard preventing duplicate app instances."""

    def __init__(self, mutex_name: str = DEFAULT_MUTEX_NAME) -> None:
        self.mutex_name = mutex_name
        self._handle: int | None = None
        self._kernel32 = None
        if sys.platform.startswith("win"):
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
            k32.CreateMutexW.restype = wintypes.HANDLE
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            k32.CloseHandle.restype = wintypes.BOOL
            self._kernel32 = k32

    def acquire(self) -> bool:
        """Acquire the named mutex; return False if another instance already holds it."""
        if self._handle is not None:
            return True
        if self._kernel32 is None:
            return True
        ctypes.set_last_error(0)
        handle = self._kernel32.CreateMutexW(None, False, self.mutex_name)
        err = ctypes.get_last_error()
        if not handle:
            return err != ERROR_ALREADY_EXISTS
        if err == ERROR_ALREADY_EXISTS:
            try:
                self._kernel32.CloseHandle(handle)
            except Exception:
                pass
            return False
        self._handle = int(handle)
        return True

    def release(self) -> None:
        """Release the held mutex handle safely."""
        if self._handle is not None and self._kernel32 is not None:
            try:
                self._kernel32.CloseHandle(wintypes.HANDLE(self._handle))
            except Exception:
                pass
        self._handle = None
