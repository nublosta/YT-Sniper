from __future__ import annotations

import ctypes
import sys
import threading
from pathlib import Path

from .config import get_splash_path
from .theme import THEMES, normalize_theme

_FALLBACK_SIZE = (520, 240)
_FALLBACK_BG_RGB = (0x0F, 0x11, 0x17)


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    s = str(hex_color or "").lstrip("#")
    if len(s) != 6:
        return _FALLBACK_BG_RGB
    return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))

_WS_POPUP = 0x80000000
_WS_VISIBLE = 0x10000000
_WS_EX_TOPMOST = 0x00000008
_WS_EX_TOOLWINDOW = 0x00000080

_WM_DESTROY = 0x0002
_WM_PAINT = 0x000F
_WM_CLOSE = 0x0010
_WM_ERASEBKGND = 0x0014

_BI_RGB = 0
_DIB_RGB_COLORS = 0
_SRCCOPY = 0x00CC0020
_SPI_GETWORKAREA = 0x0030
_SM_CXSCREEN = 0
_SM_CYSCREEN = 1
_DT_CENTER = 0x00000001
_DT_VCENTER = 0x00000004
_DT_SINGLELINE = 0x00000020
_TRANSPARENT = 1


def _load_splash_dib(image_path: Path | None) -> tuple[int, int, bytes | None]:
    """Load splash image into top-down 32-bit BGRX bytes; import PIL lazily."""
    if image_path is None:
        return _FALLBACK_SIZE[0], _FALLBACK_SIZE[1], None
    try:
        if not Path(image_path).is_file():
            return _FALLBACK_SIZE[0], _FALLBACK_SIZE[1], None
        from PIL import Image

        with Image.open(image_path) as im:
            rgb = im.convert("RGB")
            w, h = rgb.size
            if w <= 0 or h <= 0:
                return _FALLBACK_SIZE[0], _FALLBACK_SIZE[1], None
            return w, h, rgb.tobytes("raw", "BGRX")
    except Exception:
        return _FALLBACK_SIZE[0], _FALLBACK_SIZE[1], None


def _colorref(rgb: tuple[int, int, int]) -> int:
    r, g, b = rgb
    return (b << 16) | (g << 8) | r


class SplashScreen:
    """Lightweight borderless Win32 cold-start splash window (no Tk root collision)."""

    def __init__(self, image_path: Path | None = None, *, theme: str | None = None) -> None:
        self._theme = normalize_theme(theme)
        self._image_path = image_path if image_path is not None else get_splash_path(self._theme)
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self._hwnd: int | None = None
        self._close_requested = False
        self._closed = False
        # Keep ctypes callback and pixel buffer alive for the lifetime of the window.
        self._wndproc_ref = None
        self._pixel_buf = None

    def show(self) -> SplashScreen:
        """Start the splash window thread on Windows; no-op elsewhere."""
        if sys.platform != "win32":
            return self
        with self._lock:
            if self._close_requested or self._closed or self._thread is not None:
                return self
            thread = threading.Thread(
                target=self._run_win32,
                name="yt-sniper-splash",
                daemon=True,
            )
            self._thread = thread
        thread.start()
        return self

    def is_alive(self) -> bool:
        with self._lock:
            t = self._thread
            return t is not None and t.is_alive() and not self._closed

    def close(self) -> None:
        """Close the splash window safely and idempotently from any thread."""
        with self._lock:
            self._close_requested = True
            hwnd = self._hwnd
            thread = self._thread
        if sys.platform == "win32" and hwnd:
            try:
                from ctypes import wintypes

                user32 = ctypes.windll.user32
                user32.PostMessageW.argtypes = [
                    wintypes.HWND,
                    wintypes.UINT,
                    wintypes.WPARAM,
                    wintypes.LPARAM,
                ]
                user32.PostMessageW.restype = wintypes.BOOL
                user32.PostMessageW(wintypes.HWND(hwnd), _WM_CLOSE, 0, 0)
            except Exception:
                pass
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.0)
        with self._lock:
            self._closed = True
            self._hwnd = None

    def _run_win32(self) -> None:
        from ctypes import wintypes

        with self._lock:
            if self._close_requested:
                self._closed = True
                self._ready.set()
                return

        w, h, bgra = _load_splash_dib(self._image_path)

        lresult_t = ctypes.c_ssize_t
        wndproc_t = ctypes.WINFUNCTYPE(
            lresult_t,
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        )

        class WNDCLASSEXW(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.UINT),
                ("style", wintypes.UINT),
                ("lpfnWndProc", wndproc_t),
                ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE),
                ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR),
                ("hIconSm", wintypes.HICON),
            ]

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [
                ("biSize", wintypes.DWORD),
                ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD),
            ]

        class PAINTSTRUCT(ctypes.Structure):
            _fields_ = [
                ("hdc", wintypes.HDC),
                ("fErase", wintypes.BOOL),
                ("rcPaint", wintypes.RECT),
                ("fRestore", wintypes.BOOL),
                ("fIncUpdate", wintypes.BOOL),
                ("rgbReserved", wintypes.BYTE * 32),
            ]

        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        kernel32 = ctypes.windll.kernel32

        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE

        user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
        user32.RegisterClassExW.restype = wintypes.ATOM
        user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
        user32.UnregisterClassW.restype = wintypes.BOOL

        user32.CreateWindowExW.argtypes = [
            wintypes.DWORD,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.DWORD,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.HWND,
            wintypes.HMENU,
            wintypes.HINSTANCE,
            wintypes.LPVOID,
        ]
        user32.CreateWindowExW.restype = wintypes.HWND

        user32.DefWindowProcW.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
        user32.DefWindowProcW.restype = lresult_t
        user32.DestroyWindow.argtypes = [wintypes.HWND]
        user32.DestroyWindow.restype = wintypes.BOOL
        user32.PostQuitMessage.argtypes = [ctypes.c_int]
        user32.PostQuitMessage.restype = None
        user32.GetMessageW.argtypes = [
            ctypes.POINTER(wintypes.MSG),
            wintypes.HWND,
            wintypes.UINT,
            wintypes.UINT,
        ]
        user32.GetMessageW.restype = wintypes.BOOL
        user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.TranslateMessage.restype = wintypes.BOOL
        user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.DispatchMessageW.restype = lresult_t
        user32.BeginPaint.argtypes = [wintypes.HWND, ctypes.POINTER(PAINTSTRUCT)]
        user32.BeginPaint.restype = wintypes.HDC
        user32.EndPaint.argtypes = [wintypes.HWND, ctypes.POINTER(PAINTSTRUCT)]
        user32.EndPaint.restype = wintypes.BOOL
        user32.FillRect.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HBRUSH]
        user32.FillRect.restype = ctypes.c_int
        user32.DrawTextW.argtypes = [
            wintypes.HDC,
            wintypes.LPCWSTR,
            ctypes.c_int,
            ctypes.POINTER(wintypes.RECT),
            wintypes.UINT,
        ]
        user32.DrawTextW.restype = ctypes.c_int
        user32.SystemParametersInfoW.argtypes = [
            wintypes.UINT,
            wintypes.UINT,
            wintypes.LPVOID,
            wintypes.UINT,
        ]
        user32.SystemParametersInfoW.restype = wintypes.BOOL
        user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        user32.GetSystemMetrics.restype = ctypes.c_int
        user32.UpdateWindow.argtypes = [wintypes.HWND]
        user32.UpdateWindow.restype = wintypes.BOOL

        gdi32.CreateSolidBrush.argtypes = [wintypes.COLORREF]
        gdi32.CreateSolidBrush.restype = wintypes.HBRUSH
        gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        gdi32.DeleteObject.restype = wintypes.BOOL
        gdi32.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
        gdi32.SetBkMode.restype = ctypes.c_int
        gdi32.SetTextColor.argtypes = [wintypes.HDC, wintypes.COLORREF]
        gdi32.SetTextColor.restype = wintypes.COLORREF
        gdi32.StretchDIBits.argtypes = [
            wintypes.HDC,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.POINTER(BITMAPINFOHEADER),
            wintypes.UINT,
            wintypes.DWORD,
        ]
        gdi32.StretchDIBits.restype = ctypes.c_int

        bmi = BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.biWidth = w
        # Negative height indicates a top-down DIB matching PIL BGRX row order.
        bmi.biHeight = -h
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = _BI_RGB
        bmi.biSizeImage = w * h * 4

        palette = THEMES[self._theme]
        bg_rgb = _hex_to_rgb(palette["bg"])
        text_rgb = _hex_to_rgb(palette["text"])
        border_rgb = _hex_to_rgb(palette["border"])
        accent_rgb = _hex_to_rgb(palette["accent"])
        pixel_buf = ctypes.create_string_buffer(bgra, len(bgra)) if bgra is not None else None
        self._pixel_buf = pixel_buf
        bg_brush = gdi32.CreateSolidBrush(_colorref(bg_rgb))
        border_brush = gdi32.CreateSolidBrush(_colorref(border_rgb))
        accent_brush = gdi32.CreateSolidBrush(_colorref(accent_rgb))

        def _wndproc(hwnd, msg, wparam, lparam):
            if msg == _WM_ERASEBKGND:
                return 1
            if msg == _WM_PAINT:
                ps = PAINTSTRUCT()
                hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
                try:
                    if pixel_buf is not None:
                        gdi32.StretchDIBits(
                            hdc,
                            0,
                            0,
                            w,
                            h,
                            0,
                            0,
                            w,
                            h,
                            pixel_buf,
                            ctypes.byref(bmi),
                            _DIB_RGB_COLORS,
                            _SRCCOPY,
                        )
                    else:
                        rc = wintypes.RECT(0, 0, w, h)
                        user32.FillRect(hdc, ctypes.byref(rc), bg_brush)
                        top_b = wintypes.RECT(0, 0, w, 1)
                        bot_b = wintypes.RECT(0, h - 1, w, h)
                        left_b = wintypes.RECT(0, 0, 1, h)
                        right_b = wintypes.RECT(w - 1, 0, w, h)
                        for brc in (top_b, bot_b, left_b, right_b):
                            user32.FillRect(hdc, ctypes.byref(brc), border_brush)
                        bar_rc = wintypes.RECT(16, 44, 22, h - 44)
                        user32.FillRect(hdc, ctypes.byref(bar_rc), accent_brush)
                        gdi32.SetBkMode(hdc, _TRANSPARENT)
                        gdi32.SetTextColor(hdc, _colorref(text_rgb))
                        user32.DrawTextW(
                            hdc,
                            "YT-Sniper",
                            -1,
                            ctypes.byref(rc),
                            _DT_CENTER | _DT_VCENTER | _DT_SINGLELINE,
                        )
                finally:
                    user32.EndPaint(hwnd, ctypes.byref(ps))
                return 0
            if msg == _WM_CLOSE:
                user32.DestroyWindow(hwnd)
                return 0
            if msg == _WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        wndproc_cb = wndproc_t(_wndproc)
        self._wndproc_ref = wndproc_cb

        hinstance = kernel32.GetModuleHandleW(None)
        class_name = f"YTSniperSplash_{id(self)}"
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = wndproc_cb
        wc.hInstance = hinstance
        wc.hbrBackground = bg_brush
        wc.lpszClassName = class_name

        atom = 0
        hwnd = None
        try:
            atom = user32.RegisterClassExW(ctypes.byref(wc))
            if not atom:
                return
            work = wintypes.RECT()
            if user32.SystemParametersInfoW(_SPI_GETWORKAREA, 0, ctypes.byref(work), 0):
                x = work.left + max(0, ((work.right - work.left) - w) // 2)
                y = work.top + max(0, ((work.bottom - work.top) - h) // 2)
            else:
                sw = user32.GetSystemMetrics(_SM_CXSCREEN)
                sh = user32.GetSystemMetrics(_SM_CYSCREEN)
                x = max(0, (sw - w) // 2)
                y = max(0, (sh - h) // 2)

            with self._lock:
                if self._close_requested:
                    return
                hwnd = user32.CreateWindowExW(
                    _WS_EX_TOPMOST | _WS_EX_TOOLWINDOW,
                    class_name,
                    "YT-Sniper",
                    _WS_POPUP | _WS_VISIBLE,
                    x,
                    y,
                    w,
                    h,
                    None,
                    None,
                    hinstance,
                    None,
                )
                if not hwnd:
                    return
                self._hwnd = int(hwnd)
            self._ready.set()
            user32.UpdateWindow(hwnd)

            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        except Exception:
            pass
        finally:
            with self._lock:
                self._hwnd = None
                self._closed = True
            self._ready.set()
            if atom:
                try:
                    user32.UnregisterClassW(class_name, hinstance)
                except Exception:
                    pass
            for brush in (bg_brush, border_brush, accent_brush):
                if brush:
                    try:
                        gdi32.DeleteObject(brush)
                    except Exception:
                        pass
            self._wndproc_ref = None
            self._pixel_buf = None


def show_cold_start_splash(image_path: Path | None = None, *, theme: str | None = None) -> SplashScreen:
    """Create and display the Python-side cold-start splash window."""
    return SplashScreen(image_path=image_path, theme=theme).show()
