from __future__ import annotations

import ctypes
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk
import webbrowser
from typing import Callable

import customtkinter as ctk
from PIL import Image, ImageDraw, ImageTk

from .. import __version__
from ..bridge import (
    BridgeStatus,
    is_bridge_manifest_synced,
    read_bridge_manifest,
    resolve_launch_command,
    write_bridge_manifest,
)
from ..clipboard import CHANNEL_TABS, build_channel_tab_url, extract_channel_base_and_tab
from ..config import THEME, AppConfig, apply_titlebar_theme, get_icon_path
from ..engine import YTDLPEngine, is_single_author_playlist
from ..i18n import get_language, t
from ..log_sanitizer import sanitize_log_text
from ..models import EnvironmentStatus, PlaylistEntry, ToolUpdateInfo, TranslatedError, VideoMetadata
from ..title_localizer import (
    LocalizedMetadataResult,
    Tier1CacheStatus,
    Tier1PrefetchCache,
    _titles_equivalent,
    format_tier2_cooldown_hint,
    format_translation_summary,
    get_tier2_cooldown_details,
    is_title_in_locale,
)
from .keyboard import (
    FOCUS_RING_COLOR,
    bind_tab_traversal,
    install_focus_rings_recursive,
    match_ctrl_letter,
    restore_focus,
)
from .top_bar import _HoverTooltip

DEPENDENCY_SPECS: dict[str, dict[str, str]] = {
    "yt-dlp": {
        "display_name": "yt-dlp",
        "winget_id": "yt-dlp.yt-dlp",
        "purpose_key": "dialog.install.purpose.ytdlp",
        "i18n_prefix": "dialog.dep.ytdlp",
        "url": "https://github.com/yt-dlp/yt-dlp/releases/latest",
        "file_mask": "yt-dlp.exe",
    },
    "ffmpeg": {
        "display_name": "ffmpeg / ffprobe",
        "winget_id": "yt-dlp.FFmpeg",
        "purpose_key": "dialog.install.purpose.ffmpeg",
        "i18n_prefix": "dialog.dep.ffmpeg",
        "url": "https://github.com/BtbN/FFmpeg-Builds/releases/latest",
        "file_mask": "ffmpeg-master-latest-win64-gpl.zip",
    },
    "aria2c": {
        "display_name": "aria2c",
        "winget_id": "aria2.aria2",
        "purpose_key": "dialog.install.purpose.aria2c",
        "i18n_prefix": "dialog.dep.aria2c",
        "url": "https://github.com/aria2/aria2/releases/latest",
        "file_mask": "aria2-*-win-64bit-build1.zip",
    },
    "deno": {
        "display_name": "deno",
        "winget_id": "DenoLand.Deno",
        "purpose_key": "dialog.install.purpose.deno",
        "i18n_prefix": "dialog.dep.deno",
        "url": "https://github.com/denoland/deno/releases/latest",
        "file_mask": "deno-x86_64-pc-windows-msvc.zip",
    },
}


def is_winget_available() -> bool:
    return bool(shutil.which("winget"))


def build_winget_command(winget_id: str) -> list[str]:
    return ["cmd.exe", "/c", "winget", "install", "--id", winget_id, "-e"]


def launch_winget_install(winget_id: str) -> subprocess.Popen | None:
    if not winget_id or not is_winget_available():
        return None
    creationflags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
    return subprocess.Popen(build_winget_command(winget_id), creationflags=creationflags)


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_ulong),
        ("rcMonitor", _RECT),
        ("rcWork", _RECT),
        ("dwFlags", ctypes.c_ulong),
    ]


_MONITOR_DEFAULTTONEAREST = 2
_SPI_GETWORKAREA = 0x0030


def get_screen_work_area(widget: tk.Misc | None) -> tuple[int, int, int, int]:
    """Return (left, top, right, bottom) of the visible screen work area excluding taskbar."""
    if sys.platform == "win32" and hasattr(ctypes, "windll"):
        try:
            user32 = ctypes.windll.user32
            if widget is not None:
                try:
                    if widget.winfo_exists():
                        raw_hwnd = widget.winfo_id()
                        user32.GetParent.argtypes = [ctypes.c_void_p]
                        user32.GetParent.restype = ctypes.c_void_p
                        hwnd = user32.GetParent(ctypes.c_void_p(raw_hwnd)) or ctypes.c_void_p(raw_hwnd)
                        user32.MonitorFromWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
                        user32.MonitorFromWindow.restype = ctypes.c_void_p
                        hmon = user32.MonitorFromWindow(hwnd, _MONITOR_DEFAULTTONEAREST)
                        if hmon:
                            mi = _MONITORINFO()
                            mi.cbSize = ctypes.sizeof(_MONITORINFO)
                            user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MONITORINFO)]
                            user32.GetMonitorInfoW.restype = ctypes.c_int
                            if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                                r = mi.rcWork
                                if r.right > r.left and r.bottom > r.top:
                                    return (int(r.left), int(r.top), int(r.right), int(r.bottom))
                except Exception:
                    pass
            rect = _RECT()
            user32.SystemParametersInfoW.argtypes = [
                ctypes.c_uint,
                ctypes.c_uint,
                ctypes.c_void_p,
                ctypes.c_uint,
            ]
            user32.SystemParametersInfoW.restype = ctypes.c_int
            if user32.SystemParametersInfoW(_SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
                if rect.right > rect.left and rect.bottom > rect.top:
                    return (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
        except Exception:
            pass
    try:
        sw = int(widget.winfo_screenwidth()) if widget is not None else 1280
        sh = int(widget.winfo_screenheight()) if widget is not None else 720
    except Exception:
        sw, sh = 1280, 720
    return (0, 0, sw, max(200, sh - 60))


def clamp_window_position(
    x: int,
    y: int,
    win_w: int,
    win_h: int,
    work_area: tuple[int, int, int, int],
    *,
    margin: int = 12,
    bottom_margin: int = 48,
) -> tuple[int, int]:
    """Clamp top-left (x, y) so a window stays within the visible work area."""
    work_left, work_top, work_right, work_bottom = work_area
    min_x = work_left + margin
    max_x = max(min_x, work_right - int(win_w) - margin)
    min_y = work_top + margin
    max_y = max(min_y, work_bottom - int(win_h) - bottom_margin)
    cx = max(min_x, min(int(x), max_x))
    cy = max(min_y, min(int(y), max_y))
    return cx, cy


_MODAL_LOCK_ATTR = "_modal_block_depth"
_MODAL_OVERLAY_ATTR = "_modal_block_overlay"


_MODAL_BLOCK_CLICK_SEQS = (
    "<Button-1>",
    "<Button-2>",
    "<Button-3>",
    "<Double-Button-1>",
    "<Double-Button-2>",
    "<Double-Button-3>",
)
_MODAL_BLOCK_SILENT_SEQS = (
    "<ButtonRelease-1>",
    "<ButtonRelease-2>",
    "<ButtonRelease-3>",
    "<B1-Motion>",
    "<B2-Motion>",
    "<B3-Motion>",
    "<Motion>",
    "<Enter>",
    "<Leave>",
    "<MouseWheel>",
    "<KeyPress>",
    "<KeyRelease>",
)


def _iter_window_widgets(root: tk.Misc) -> list[tk.Misc]:
    """Return root and all descendant widgets within the same toplevel window."""
    widgets: list[tk.Misc] = []
    stack: list[tk.Misc] = [root]
    while stack:
        node = stack.pop()
        widgets.append(node)
        try:
            children = node.winfo_children()
        except Exception:
            continue
        for child in children:
            # Skip child Toplevel windows so separate dialogs remain interactive.
            if isinstance(child, tk.Toplevel):
                continue
            stack.append(child)
    return widgets


def _show_modal_overlay(parent: tk.Misc) -> None:
    """Block mouse and keyboard events on parent without obscuring its UI."""
    if parent is None:
        return
    try:
        if not parent.winfo_exists():
            return
        existing = getattr(parent, _MODAL_OVERLAY_ATTR, None)
        if existing is not None:
            return
        tag = f"_yt_modal_block_{id(parent)}"

        def _block_click(_e=None) -> str:
            try:
                active = getattr(parent, "_active_modal", None)
                if active is not None and active.winfo_exists():
                    active.lift()
                    active.focus_force()
            except Exception:
                pass
            try:
                parent.bell()
            except Exception:
                pass
            return "break"

        def _block_event(_e=None) -> str:
            return "break"

        for seq in _MODAL_BLOCK_CLICK_SEQS:
            parent.bind_class(tag, seq, _block_click)
        for seq in _MODAL_BLOCK_SILENT_SEQS:
            parent.bind_class(tag, seq, _block_event)

        saved: list[tuple[tk.Misc, tuple[str, ...]]] = []
        for widget in _iter_window_widgets(parent):
            try:
                tags = widget.bindtags()
                if tag not in tags:
                    saved.append((widget, tags))
                    widget.bindtags((tag,) + tags)
            except Exception:
                pass

        setattr(parent, _MODAL_OVERLAY_ATTR, (tag, saved))
    except Exception:
        pass


def _hide_modal_overlay(parent: tk.Misc) -> None:
    """Restore parent widget bindtags and remove modal-blocking bindings."""
    if parent is None:
        return
    state = getattr(parent, _MODAL_OVERLAY_ATTR, None)
    try:
        setattr(parent, _MODAL_OVERLAY_ATTR, None)
    except Exception:
        pass
    if state is None:
        return
    tag, saved = state
    for widget, tags in saved:
        try:
            if widget.winfo_exists():
                widget.bindtags(tags)
        except Exception:
            pass
    for seq in _MODAL_BLOCK_CLICK_SEQS + _MODAL_BLOCK_SILENT_SEQS:
        try:
            parent.bind_class(tag, seq, "")
        except Exception:
            pass


class DarkModal(ctk.CTkToplevel):
    """Base dark-themed modal dialog centered over its parent window."""

    def __init__(self, master, title: str, width: int = 520, height: int = 240) -> None:
        super().__init__(master, fg_color=THEME["bg"])
        if getattr(master, "_start_hidden", False):
            try:
                self.attributes("-alpha", 0.0)
            except Exception:
                pass
        self.result: str = "cancel"
        self._finished: bool = False
        try:
            self._return_focus_widget: tk.Misc | None = master.focus_get() if master is not None else None
        except Exception:
            self._return_focus_widget = None
        self._modal_w = width
        self._modal_h = height
        self.title(title)
        self.resizable(False, False)
        self.transient(master)
        self.protocol("WM_DELETE_WINDOW", lambda: self._finish("cancel"))
        self.bind("<Escape>", lambda _e: self._finish("cancel"))

        self._icon_after_id: str | None = None
        icon_path = get_icon_path()
        if icon_path is not None:
            icon_str = str(icon_path)
            self._apply_icon(icon_str)
            self._icon_after_id = self.after(250, lambda p=icon_str: self._apply_icon(p))

        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.card = ctk.CTkFrame(
            self,
            fg_color=THEME["surface"],
            border_width=1,
            border_color=THEME["border"],
            corner_radius=12,
        )
        self.card.grid(row=0, column=0, sticky="nsew", padx=14, pady=14)
        self.card.columnconfigure(0, weight=1)

    def _apply_icon(self, icon_path: str) -> None:
        try:
            if self.winfo_exists():
                self.iconbitmap(icon_path)
        except Exception:
            pass

    def _center_over_master(self) -> None:
        if getattr(self.master, "_start_hidden", False):
            self.geometry(f"{self._modal_w}x{self._modal_h}+-32000+-32000")
            return
        try:
            self.update_idletasks()
            try:
                scale = float(self._get_window_scaling()) or 1.0
            except Exception:
                scale = 1.0
            actual_w = self.winfo_width() if self.winfo_width() > 1 else 0
            actual_h = self.winfo_height() if self.winfo_height() > 1 else 0
            phys_w = max(int(round(self._modal_w * scale)), actual_w, int(self.winfo_reqwidth() or 0))
            phys_h = max(int(round(self._modal_h * scale)), actual_h, int(self.winfo_reqheight() or 0))

            m = self.master
            m_ok = False
            if m is not None:
                try:
                    m_ok = bool(m.winfo_exists())
                except Exception:
                    m_ok = False
            work_area = get_screen_work_area(m if m_ok else self)
            wl, wt, wr, wb = work_area
            if m_ok:
                mx = m.winfo_rootx()
                my = m.winfo_rooty()
                mw = m.winfo_width() or phys_w
                mh = m.winfo_height() or phys_h
                raw_x = mx + (mw - phys_w) // 2
                raw_y = my + (mh - phys_h) // 2
            else:
                raw_x = wl + ((wr - wl) - phys_w) // 2
                raw_y = wt + ((wb - wt) - phys_h) // 2
            x, y = clamp_window_position(raw_x, raw_y, phys_w, phys_h, work_area)
            self.geometry(f"{self._modal_w}x{self._modal_h}+{x}+{y}")
        except Exception:
            self.geometry(f"{self._modal_w}x{self._modal_h}")

    def destroy(self) -> None:
        if self._icon_after_id is not None:
            try:
                self.after_cancel(self._icon_after_id)
            except Exception:
                pass
            self._icon_after_id = None
        self._release_modal_block()
        super().destroy()

    def _acquire_modal_block(self) -> None:
        if getattr(self, "_modal_block_active", False):
            return
        self._modal_block_active = True
        self._overlay_parent_blocked = False
        self._used_tk_grab = False
        parent = self.master
        # Hide any active tooltips and language dropdown on parent before blocking its events.
        try:
            _HoverTooltip.hide_for_parent(parent)
        except Exception:
            pass
        try:
            from .top_bar import LanguageDropdownButton
            LanguageDropdownButton.close_active()
        except Exception:
            pass
        # On Windows, keep the main window enabled at the OS level and block its content
        # with an in-window overlay so Journal / Tools & Cookies stay smooth and interactive.
        if sys.platform == "win32" and parent is not None:
            depth = int(getattr(parent, _MODAL_LOCK_ATTR, 0))
            setattr(parent, _MODAL_LOCK_ATTR, depth + 1)
            if depth == 0:
                _show_modal_overlay(parent)
            self._overlay_parent_blocked = True
            return
        try:
            self.grab_set()
            self._used_tk_grab = True
        except Exception:
            pass

    def _release_modal_block(self) -> None:
        if not getattr(self, "_modal_block_active", False):
            return
        self._modal_block_active = False
        if getattr(self, "_overlay_parent_blocked", False):
            self._overlay_parent_blocked = False
            parent = self.master
            if parent is not None:
                depth = max(0, int(getattr(parent, _MODAL_LOCK_ATTR, 1)) - 1)
                try:
                    setattr(parent, _MODAL_LOCK_ATTR, depth)
                except Exception:
                    pass
                if depth == 0:
                    _hide_modal_overlay(parent)
        if getattr(self, "_used_tk_grab", False):
            self._used_tk_grab = False
            try:
                self.grab_release()
            except Exception:
                pass

    def _finish(self, result: str) -> None:
        if self._finished:
            return
        self._finished = True
        self.result = result
        if getattr(self.master, "_active_modal", None) is self:
            try:
                self.master._active_modal = None
            except Exception:
                pass
        self._release_modal_block()
        try:
            if self.winfo_exists():
                self.destroy()
        except Exception:
            pass
        restore_focus(self._return_focus_widget, self.master)

    def show(self) -> str:
        install_focus_rings_recursive(self)
        self._center_over_master()
        try:
            self.master._active_modal = self
        except Exception:
            pass
        try:
            self._acquire_modal_block()
            if not getattr(self.master, "_start_hidden", False):
                try:
                    self.focus_force()
                except Exception:
                    self.focus_set()
            else:
                self.focus_set()
        except Exception:
            pass
        try:
            self.wait_window(self)
        finally:
            if getattr(self.master, "_active_modal", None) is self:
                try:
                    self.master._active_modal = None
                except Exception:
                    pass
            self._release_modal_block()
            restore_focus(self._return_focus_widget, self.master)
        return self.result


class DependencyGuideDialog(DarkModal):
    """Guided onboarding dialog for installing yt-dlp, ffmpeg/ffprobe, or aria2c."""

    def __init__(
        self,
        master,
        dep_key: str,
        app_config: AppConfig,
        on_reload: Callable[[], EnvironmentStatus],
    ) -> None:
        spec = DEPENDENCY_SPECS[dep_key]
        prefix = spec["i18n_prefix"]
        title = t(f"{prefix}.title")
        super().__init__(master, title=title, width=610, height=430)
        self.dep_key = dep_key
        self.app_config = app_config
        self.on_reload = on_reload

        ctk.CTkLabel(
            self.card,
            text=title,
            font=ctk.CTkFont(size=16, weight="bold"),
            text_color=THEME["text"],
            anchor="w",
        ).grid(row=0, column=0, sticky="ew", padx=18, pady=(16, 4))

        ctk.CTkLabel(
            self.card,
            text=t(f"{prefix}.summary"),
            font=ctk.CTkFont(size=12),
            text_color=THEME["text_muted"],
            anchor="w",
            justify="left",
            wraplength=560,
        ).grid(row=1, column=0, sticky="ew", padx=18, pady=(0, 10))

        dl_row = ctk.CTkFrame(self.card, fg_color=THEME["surface_alt"], corner_radius=8)
        dl_row.grid(row=2, column=0, sticky="ew", padx=18, pady=(0, 10))
        dl_row.columnconfigure(1, weight=1)

        self.release_btn = ctk.CTkButton(
            dl_row,
            text=t(f"{prefix}.btn"),
            height=34,
            fg_color=THEME["accent"],
            hover_color=THEME["accent_hover"],
            text_color=THEME["on_accent"],
            font=ctk.CTkFont(weight="bold"),
            command=lambda: webbrowser.open(spec["url"]),
        )
        self.release_btn.grid(row=0, column=0, padx=10, pady=10, sticky="w")

        mask_box = ctk.CTkFrame(dl_row, fg_color=THEME["bg"], corner_radius=6, border_width=1, border_color=THEME["border"])
        mask_box.grid(row=0, column=1, padx=(4, 10), pady=10, sticky="ew")
        ctk.CTkLabel(
            mask_box,
            text=t("dialog.dep.file_label", mask=spec["file_mask"]),
            font=ctk.CTkFont(family="Consolas", size=12, weight="bold"),
            text_color=THEME["info"],
            anchor="w",
        ).pack(padx=10, pady=6, anchor="w")

        ctk.CTkLabel(
            self.card,
            text=t(f"{prefix}.instructions"),
            font=ctk.CTkFont(size=12),
            text_color=THEME["text"],
            anchor="w",
            justify="left",
            wraplength=560,
        ).grid(row=3, column=0, sticky="ew", padx=18, pady=(0, 8))

        ctk.CTkLabel(
            self.card,
            text=t("dialog.dep.folder_label", path=app_config.base_dir),
            font=ctk.CTkFont(family="Consolas", size=11),
            text_color=THEME["text_muted"],
            anchor="w",
            wraplength=560,
        ).grid(row=4, column=0, sticky="ew", padx=18, pady=(0, 6))

        self.feedback_lbl = ctk.CTkLabel(
            self.card,
            text="",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color=THEME["warning"],
            anchor="w",
            wraplength=560,
        )
        self.feedback_lbl.grid(row=5, column=0, sticky="ew", padx=18, pady=(0, 8))

        self.card.rowconfigure(6, weight=1)
        btns = ctk.CTkFrame(self.card, fg_color="transparent")
        btns.grid(row=7, column=0, sticky="ew", padx=18, pady=(0, 16))

        self.open_folder_btn = ctk.CTkButton(
            btns,
            text=t("dialog.dep.btn_open_folder"),
            height=34,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            text_color=THEME["on_secondary"],
            command=self._open_folder,
        )
        self.open_folder_btn.pack(side="left", padx=(0, 6))

        self.reload_btn = ctk.CTkButton(
            btns,
            text=t("dialog.dep.btn_reload"),
            height=34,
            fg_color=THEME["success"],
            hover_color=THEME["success_hover"],
            text_color=THEME["on_success"],
            font=ctk.CTkFont(weight="bold"),
            command=self._check_again,
        )
        self.reload_btn.pack(side="left", padx=6)

        self.cancel_btn = ctk.CTkButton(
            btns,
            text=t("dialog.btn.cancel"),
            width=88,
            height=34,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            text_color=THEME["on_secondary"],
            command=lambda: self._finish("cancel"),
        )
        self.cancel_btn.pack(side="right")

    def _open_folder(self) -> None:
        try:
            os.startfile(self.app_config.base_dir)
        except OSError:
            pass

    @staticmethod
    def _is_satisfied(dep_key: str, env: EnvironmentStatus) -> bool:
        if dep_key == "yt-dlp":
            return env.yt_dlp_ok
        if dep_key == "ffmpeg":
            return env.ffmpeg_ok and env.ffprobe_ok
        if dep_key == "aria2c":
            return env.aria2c_ok
        if dep_key == "deno":
            return env.deno_ok
        return False

    def _check_again(self) -> None:
        env = self.on_reload()
        if self._is_satisfied(self.dep_key, env):
            self._finish("reloaded")
            return
        if self.dep_key == "ffmpeg":
            missing = []
            if not env.ffmpeg_ok:
                missing.append("ffmpeg.exe")
            if not env.ffprobe_ok:
                missing.append("ffprobe.exe")
            self.feedback_lbl.configure(text=t("dialog.dep.still_missing_ffmpeg", files=", ".join(missing)))
        else:
            self.feedback_lbl.configure(text=t("dialog.dep.still_missing_generic"))


class AuthRequiredDialog(DarkModal):
    def __init__(self, master) -> None:
        super().__init__(master, title=t("dialog.auth.title"), width=530, height=215)
        ctk.CTkLabel(
            self.card,
            text=t("dialog.auth.header"),
            font=ctk.CTkFont(size=15, weight="bold"),
            text_color=THEME["warning"],
            anchor="w",
        ).grid(row=0, column=0, sticky="ew", padx=18, pady=(16, 6))

        ctk.CTkLabel(
            self.card,
            text=t("dialog.auth.message"),
            font=ctk.CTkFont(size=13),
            text_color=THEME["text"],
            anchor="w",
            justify="left",
            wraplength=480,
        ).grid(row=1, column=0, sticky="ew", padx=18, pady=(0, 14))

        btns = ctk.CTkFrame(self.card, fg_color="transparent")
        btns.grid(row=2, column=0, sticky="ew", padx=18, pady=(0, 16))
        self.select_btn = ctk.CTkButton(
            btns,
            text=t("dialog.auth.btn_select"),
            height=34,
            fg_color=THEME["accent"],
            hover_color=THEME["accent_hover"],
            text_color=THEME["on_accent"],
            font=ctk.CTkFont(weight="bold"),
            command=lambda: self._finish("select_cookies"),
        )
        self.select_btn.pack(side="right")
        self.cancel_btn = ctk.CTkButton(
            btns,
            text=t("dialog.btn.cancel"),
            width=100,
            height=34,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            text_color=THEME["on_secondary"],
            command=lambda: self._finish("cancel"),
        )
        self.cancel_btn.pack(side="right", padx=(0, 8))


class _RevealDarkModal(DarkModal):
    """DarkModal subclass using build-then-reveal to prevent white flash on Windows."""

    def __init__(self, master, title: str, width: int = 520, height: int = 240) -> None:
        super().__init__(master, title=title, width=width, height=height)
        self._deactivate_windows_window_header_manipulation = True
        try:
            self.attributes("-alpha", 0.0)
        except Exception:
            pass
        self.withdraw()
        self._destroyed = False
        self._reveal_gen = 0
        self._reveal_after_id: str | None = None
        self._failsafe_reveal_after_id: str | None = None

    def _windows_set_titlebar_color(self, color_mode: str) -> None:
        if str(color_mode).lower() == "dark":
            self._apply_dark_titlebar()

    def _apply_dark_titlebar(self) -> None:
        apply_titlebar_theme(self)

    def _cancel_reveal_timers(self) -> None:
        for attr in ("_reveal_after_id", "_failsafe_reveal_after_id"):
            aid = getattr(self, attr, None)
            if aid is not None:
                try:
                    self.after_cancel(aid)
                except Exception:
                    pass
                setattr(self, attr, None)

    def _reveal_opaque(self, gen: int) -> None:
        self._reveal_after_id = None
        if (
            self._destroyed
            or gen != self._reveal_gen
            or not self.winfo_exists()
            or getattr(self.master, "_start_hidden", False)
        ):
            return
        try:
            self.update_idletasks()
            self.attributes("-alpha", 1.0)
            self.lift()
            self.focus_force()
        except Exception:
            pass
        if self._failsafe_reveal_after_id is not None:
            try:
                self.after_cancel(self._failsafe_reveal_after_id)
            except Exception:
                pass
            self._failsafe_reveal_after_id = None

    def _ensure_visible(self, gen: int) -> None:
        self._failsafe_reveal_after_id = None
        if (
            self._destroyed
            or gen != self._reveal_gen
            or not self.winfo_exists()
            or getattr(self.master, "_start_hidden", False)
        ):
            return
        try:
            self.attributes("-alpha", 1.0)
            self.lift()
        except Exception:
            pass

    def show(self) -> str:
        if self._destroyed:
            return "cancel"
        self._reveal_gen += 1
        gen = self._reveal_gen
        self._cancel_reveal_timers()
        try:
            self.attributes("-alpha", 0.0)
        except Exception:
            pass

        self.update_idletasks()
        self._center_over_master()
        self.update_idletasks()

        # Prevent CTkToplevel's deferred titlebar timers from re-withdrawing the revealed modal
        self._windows_set_titlebar_color_called = False
        self._withdraw_called_after_windows_set_titlebar_color = False
        self._apply_dark_titlebar()

        try:
            tk.Toplevel.deiconify(self)
        except Exception:
            pass
        try:
            self.update()
        except Exception:
            pass
        if self._destroyed or gen != self._reveal_gen or not self.winfo_exists():
            return self.result

        if not getattr(self.master, "_start_hidden", False):
            self._reveal_after_id = self.after(60, lambda g=gen: self._reveal_opaque(g))
            self._failsafe_reveal_after_id = self.after(220, lambda g=gen: self._ensure_visible(g))

        try:
            self.master._active_modal = self
        except Exception:
            pass
        try:
            self._acquire_modal_block()
            if not getattr(self.master, "_start_hidden", False):
                try:
                    self.focus_force()
                except Exception:
                    self.focus_set()
            else:
                self.focus_set()
        except Exception:
            pass
        try:
            self.wait_window(self)
        finally:
            if getattr(self.master, "_active_modal", None) is self:
                try:
                    self.master._active_modal = None
                except Exception:
                    pass
            self._release_modal_block()
            restore_focus(self._return_focus_widget, self.master)
        return self.result

    def destroy(self) -> None:
        self._destroyed = True
        self._reveal_gen += 1
        self._cancel_reveal_timers()
        super().destroy()


class ConfirmExitDialog(_RevealDarkModal):
    """Modal confirmation prompt when closing while downloads are active or queued."""

    def __init__(self, master) -> None:
        super().__init__(master, title=t("dialog.exit.title"), width=520, height=225)

        self.header_lbl = ctk.CTkLabel(
            self.card,
            text=t("dialog.exit.header"),
            font=ctk.CTkFont(size=15, weight="bold"),
            text_color=THEME["warning"],
            anchor="w",
        )
        self.header_lbl.grid(row=0, column=0, sticky="ew", padx=18, pady=(16, 6))

        self.message_lbl = ctk.CTkLabel(
            self.card,
            text=t("dialog.exit.message"),
            font=ctk.CTkFont(size=13),
            text_color=THEME["text"],
            anchor="w",
            justify="left",
            wraplength=470,
        )
        self.message_lbl.grid(row=1, column=0, sticky="ew", padx=18, pady=(0, 14))

        self.card.rowconfigure(2, weight=1)
        btns = ctk.CTkFrame(self.card, fg_color="transparent")
        btns.grid(row=3, column=0, sticky="ew", padx=18, pady=(0, 16))
        self.exit_btn = ctk.CTkButton(
            btns,
            text=t("dialog.exit.btn_confirm"),
            height=34,
            fg_color=THEME["accent"],
            hover_color=THEME["accent_hover"],
            text_color=THEME["on_accent"],
            font=ctk.CTkFont(weight="bold"),
            command=lambda: self._finish("exit"),
        )
        self.exit_btn.pack(side="right")
        self.stay_btn = ctk.CTkButton(
            btns,
            text=t("dialog.exit.btn_stay"),
            height=34,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            text_color=THEME["on_secondary"],
            command=lambda: self._finish("cancel"),
        )
        self.stay_btn.pack(side="right", padx=(0, 8))


class InstallComponentDialog(_RevealDarkModal):
    """Modal prompt to install a missing/optional component via winget or manual instructions."""

    def __init__(
        self,
        master,
        dep_key: str,
        on_complete: Callable[[], None] | None = None,
    ) -> None:
        spec = DEPENDENCY_SPECS[dep_key]
        component_name = spec["display_name"]
        super().__init__(master, title=t("dialog.install.title", component=component_name), width=660, height=225)
        self.dep_key = dep_key
        self.winget_id = spec.get("winget_id", "")
        self.has_winget_auto = bool(self.winget_id) and is_winget_available()
        self._on_complete = on_complete
        self._installing = False
        self._install_proc: subprocess.Popen | None = None
        self._install_done = threading.Event()
        self._complete_after_id: str | None = None

        self.message_lbl = ctk.CTkLabel(
            self.card,
            text=t("dialog.install.message", component=component_name),
            font=ctk.CTkFont(size=15, weight="bold"),
            text_color=THEME["text"],
            anchor="w",
            justify="left",
            wraplength=600,
        )
        self.message_lbl.grid(row=0, column=0, sticky="ew", padx=18, pady=(16, 6))

        self.purpose_lbl = ctk.CTkLabel(
            self.card,
            text=t("dialog.install.purpose_line", purpose=t(spec["purpose_key"])),
            font=ctk.CTkFont(size=13),
            text_color=THEME["text_muted"],
            anchor="w",
            justify="left",
            wraplength=600,
        )
        self.purpose_lbl.grid(row=1, column=0, sticky="ew", padx=18, pady=(0, 14))

        self.card.rowconfigure(2, weight=1)
        btns = ctk.CTkFrame(self.card, fg_color="transparent")
        btns.grid(row=3, column=0, sticky="ew", padx=18, pady=(0, 16))

        self.cancel_btn = ctk.CTkButton(
            btns,
            text=t("dialog.btn.cancel"),
            height=34,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            text_color=THEME["on_secondary"],
            text_color_disabled=THEME["disabled_text"],
            command=lambda: self._finish("cancel"),
        )
        self.cancel_btn.pack(side="left")

        self.auto_btn = ctk.CTkButton(
            btns,
            text=t("dialog.install.btn_auto"),
            height=34,
            fg_color=THEME["accent"],
            hover_color=THEME["accent_hover"],
            text_color=THEME["on_accent"],
            text_color_disabled=THEME["disabled_text"],
            font=ctk.CTkFont(weight="bold"),
            command=self._install_automatically,
        )
        if self.has_winget_auto:
            self.auto_btn.pack(side="right")

        self.manual_btn = ctk.CTkButton(
            btns,
            text=t("dialog.install.btn_manual"),
            height=34,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            text_color=THEME["on_secondary"],
            command=lambda: self._finish("manual"),
        )
        self.manual_btn.pack(side="right", padx=(0, 8) if self.has_winget_auto else (0, 0))

    def _install_automatically(self) -> None:
        if self._installing or self._destroyed:
            return
        try:
            proc = launch_winget_install(self.winget_id)
        except OSError:
            proc = None
        if proc is None:
            return
        self._installing = True
        self._install_proc = proc
        self._install_done = threading.Event()
        self.auto_btn.configure(
            state="disabled",
            text=t("dialog.install.btn_waiting"),
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary"],
            text_color="#FFFFFF",
            text_color_disabled=THEME["text_muted"],
        )

        done_ev = self._install_done

        def _wait_for_install() -> None:
            try:
                proc.wait()
            except Exception:
                pass
            finally:
                done_ev.set()

        threading.Thread(
            target=_wait_for_install,
            name=f"winget-wait-{self.dep_key}",
            daemon=True,
        ).start()
        self._complete_after_id = self.after(20, self._poll_install_status)

    def _poll_install_status(self) -> None:
        self._complete_after_id = None
        if self._destroyed or not self.winfo_exists():
            return
        if self._install_done.is_set():
            self._on_install_complete()
            return
        self._complete_after_id = self.after(20, self._poll_install_status)

    def _on_install_complete(self) -> None:
        self._complete_after_id = None
        self._installing = False
        if self._destroyed or not self.winfo_exists():
            return
        cb = self._on_complete
        self._on_complete = None
        self._finish("auto")
        if cb is not None:
            try:
                cb()
            except Exception:
                pass

    def destroy(self) -> None:
        self._destroyed = True
        self._installing = False
        self._on_complete = None
        if self._complete_after_id is not None:
            try:
                self.after_cancel(self._complete_after_id)
            except Exception:
                pass
            self._complete_after_id = None
        super().destroy()


class MissingDependenciesDialog(_RevealDarkModal):
    """Modal prompt shown when critical tools are missing during URL fetch or download."""

    def __init__(self, master, missing_components: list[str]) -> None:
        super().__init__(master, title=t("dialog.missing_deps.title"), width=540, height=225)
        self.missing_components = list(missing_components)

        self.header_lbl = ctk.CTkLabel(
            self.card,
            text=t("dialog.missing_deps.header"),
            font=ctk.CTkFont(size=15, weight="bold"),
            text_color=THEME["error"],
            anchor="w",
        )
        self.header_lbl.grid(row=0, column=0, sticky="ew", padx=18, pady=(16, 6))

        self.message_lbl = ctk.CTkLabel(
            self.card,
            text=t("dialog.missing_deps.message", missing=", ".join(self.missing_components)),
            font=ctk.CTkFont(size=13),
            text_color=THEME["text"],
            anchor="w",
            justify="left",
            wraplength=490,
        )
        self.message_lbl.grid(row=1, column=0, sticky="ew", padx=18, pady=(0, 14))

        self.card.rowconfigure(2, weight=1)
        btns = ctk.CTkFrame(self.card, fg_color="transparent")
        btns.grid(row=3, column=0, sticky="ew", padx=18, pady=(0, 16))

        self.open_tools_btn = ctk.CTkButton(
            btns,
            text=t("dialog.missing_deps.btn_open_tools"),
            height=34,
            fg_color=THEME["accent"],
            hover_color=THEME["accent_hover"],
            text_color=THEME["on_accent"],
            font=ctk.CTkFont(weight="bold"),
            command=lambda: self._finish("open_tools"),
        )
        self.open_tools_btn.pack(side="right")

        self.close_btn = ctk.CTkButton(
            btns,
            text=t("dialog.btn.close"),
            height=34,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            text_color=THEME["on_secondary"],
            command=lambda: self._finish("close"),
        )
        self.close_btn.pack(side="right", padx=(0, 8))


class ErrorDialog(DarkModal):
    def __init__(self, master, translated: TranslatedError) -> None:
        super().__init__(master, title=t("dialog.err.title"), width=540, height=240)
        self._raw_log = sanitize_log_text(translated.raw_log or translated.reason)

        ctk.CTkLabel(
            self.card,
            text=t("dialog.err.header"),
            font=ctk.CTkFont(size=15, weight="bold"),
            text_color=THEME["error"],
            anchor="w",
        ).grid(row=0, column=0, sticky="ew", padx=18, pady=(16, 6))

        ctk.CTkLabel(
            self.card,
            text=t("dialog.err.body", reason=translated.reason),
            font=ctk.CTkFont(size=13),
            text_color=THEME["text"],
            anchor="w",
            justify="left",
            wraplength=490,
        ).grid(row=1, column=0, sticky="ew", padx=18, pady=(0, 12))

        self.card.rowconfigure(2, weight=1)
        btns = ctk.CTkFrame(self.card, fg_color="transparent")
        btns.grid(row=3, column=0, sticky="ew", padx=18, pady=(0, 16))

        self.copy_btn = ctk.CTkButton(
            btns,
            text=t("dialog.btn.copy_raw"),
            height=34,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            text_color=THEME["on_secondary"],
            command=self._copy_raw_log,
        )
        self.copy_btn.pack(side="left")

        self.ok_btn = ctk.CTkButton(
            btns,
            text=t("dialog.btn.ok"),
            width=100,
            height=34,
            fg_color=THEME["accent"],
            hover_color=THEME["accent_hover"],
            text_color=THEME["on_accent"],
            font=ctk.CTkFont(weight="bold"),
            command=lambda: self._finish("ok"),
        )
        self.ok_btn.pack(side="right")

    def _copy_raw_log(self) -> None:
        if self._raw_log:
            self.clipboard_clear()
            self.clipboard_append(self._raw_log)
            self.copy_btn.configure(text=t("dialog.btn.copied"))


def _widget_inside(widget: tk.Misc | None, container: tk.Misc | None) -> bool:
    if widget is None or container is None:
        return False
    try:
        w_path = str(widget)
        c_path = str(container)
        return w_path == c_path or w_path.startswith(c_path + ".")
    except Exception:
        return False


class ToolsAndCookiesDialog(DarkModal):
    """Modal window showing individual tool statuses, cookies management, and yt-dlp updater."""

    _active_instance: ToolsAndCookiesDialog | None = None
    _bound_roots: set[int] = set()

    def __init__(
        self,
        master,
        app_config: AppConfig,
        engine: YTDLPEngine,
        ui_call: Callable[[Callable], None],
        on_log: Callable[[str], None],
        on_refresh_env: Callable[[], EnvironmentStatus],
        on_select_cookies: Callable[[], bool],
        on_open_dep_guide: Callable[[str], str],
        on_closed: Callable[[], None] | None = None,
        trigger_widgets: list[tk.Misc] | None = None,
        on_update_bridge: Callable[[], BridgeStatus] | None = None,
        on_theme_changed: Callable[[str], None] | None = None,
        on_follow_theme_changed: Callable[[bool], None] | None = None,
    ) -> None:
        super().__init__(master, title=t("dialog.tools.title"), width=505, height=730)
        self._deactivate_windows_window_header_manipulation = True
        try:
            self.attributes("-alpha", 0.0)
        except Exception:
            pass
        self.withdraw()
        self.app_config = app_config
        self.engine = engine
        self.ui_call = ui_call
        self.on_log = on_log
        self.on_refresh_env = on_refresh_env
        self.on_select_cookies = on_select_cookies
        self.on_open_dep_guide = on_open_dep_guide
        self.on_closed = on_closed
        self.on_update_bridge = on_update_bridge
        self.on_theme_changed = on_theme_changed
        self.on_follow_theme_changed = on_follow_theme_changed
        self._trigger_widgets = list(trigger_widgets or [])
        self._updating = False
        self._destroyed = False
        self._check_gen = 0
        self._reveal_gen = 0
        self._suspend_outside_close = False
        self._dismiss_armed = False
        self._opened_at: float = 0.0
        self._lift_after_id: str | None = None
        self._arm_after_id: str | None = None
        self._reveal_after_id: str | None = None
        self._failsafe_reveal_after_id: str | None = None
        self._poll_after_id: str | None = None
        self._result_queue: queue.Queue[tuple[int, object]] = queue.Queue()
        self._last_env: EnvironmentStatus | None = None

        header_row = ctk.CTkFrame(self.card, fg_color="transparent")
        header_row.grid(row=0, column=0, sticky="ew", padx=18, pady=(10, 2))
        header_row.columnconfigure(0, weight=1)
        self.title_lbl = ctk.CTkLabel(
            header_row,
            text=t("dialog.tools.title"),
            font=ctk.CTkFont(size=17, weight="bold"),
            text_color=THEME["text"],
            anchor="w",
        )
        self.title_lbl.grid(row=0, column=0, sticky="w")

        self.subtitle_lbl = ctk.CTkLabel(
            self.card,
            text="",
            font=ctk.CTkFont(size=12),
            text_color=THEME["text_muted"],
            anchor="w",
            justify="left",
            wraplength=440,
        )
        self.subtitle_lbl.grid(row=1, column=0, sticky="ew", padx=18, pady=(0, 8))

        # Section 1: Tools & Runtime
        tools_card = ctk.CTkFrame(self.card, fg_color=THEME["surface_alt"], corner_radius=10)
        tools_card.grid(row=2, column=0, sticky="ew", padx=18, pady=(0, 8))
        tools_card.columnconfigure(0, minsize=130, weight=0)
        tools_card.columnconfigure(1, minsize=116, weight=0)
        tools_card.columnconfigure(2, weight=1)
        self._tools_card = tools_card

        self._tools_section_lbl = ctk.CTkLabel(
            tools_card,
            text=t("dialog.tools.section_tools"),
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=THEME["text"],
            anchor="w",
        )
        self._tools_section_lbl.grid(row=0, column=0, columnspan=3, sticky="ew", padx=12, pady=(8, 4))

        self._tool_widgets: dict[str, tuple[ctk.CTkLabel, ctk.CTkButton | None]] = {}
        self._tool_name_labels: dict[str, ctk.CTkLabel] = {}
        self._auto_update_buttons: dict[str, ctk.CTkButton] = {}
        self._tool_help_badges: dict[str, ctk.CTkLabel] = {}
        self._tool_tooltips: dict[str, _HoverTooltip] = {}
        tool_defs = (
            ("yt-dlp", "yt-dlp", True, "tools.tooltip.ytdlp"),
            ("ffmpeg", "ffmpeg / ffprobe", True, "tools.tooltip.ffmpeg"),
            ("aria2c", "aria2c", True, "tools.tooltip.aria2c"),
            ("deno", "deno", True, "tools.tooltip.deno"),
        )
        for idx, (key, display_name, has_guide, tooltip_key) in enumerate(tool_defs, start=1):
            name_cell = ctk.CTkFrame(tools_card, fg_color="transparent")
            name_cell.grid(row=idx, column=0, padx=(12, 6), pady=3, sticky="w")

            name_lbl = ctk.CTkLabel(
                name_cell,
                text=display_name,
                font=ctk.CTkFont(size=12, weight="bold"),
                text_color=THEME["text"],
                anchor="w",
            )
            name_lbl.pack(side="left")

            help_badge = ctk.CTkLabel(
                name_cell,
                text="?",
                width=18,
                height=18,
                corner_radius=9,
                fg_color=THEME["secondary"],
                text_color=THEME["text_muted"],
                font=ctk.CTkFont(size=10, weight="bold"),
                cursor="question_arrow",
            )
            help_badge.pack(side="left", padx=(6, 0))
            tip = _HoverTooltip(name_lbl, wraplength=300, bounds_widget=self, extra_widgets=(help_badge,))
            tip.set_text(t(tooltip_key))
            self._tool_name_labels[key] = name_lbl
            self._tool_help_badges[key] = help_badge
            self._tool_tooltips[key] = tip

            pill = ctk.CTkLabel(
                tools_card,
                text="",
                corner_radius=8,
                height=24,
                padx=10,
                font=ctk.CTkFont(size=11, weight="bold"),
            )
            pill.grid(row=idx, column=1, padx=(4, 8), pady=3, sticky="w")

            guide_btn: ctk.CTkButton | None = None
            if has_guide:
                guide_btn = ctk.CTkButton(
                    tools_card,
                    text=t("dialog.tools.btn_install"),
                    height=24,
                    width=104,
                    fg_color=THEME["secondary"],
                    hover_color=THEME["secondary_hover"],
                    text_color=THEME["on_secondary"],
                    font=ctk.CTkFont(size=11),
                    command=lambda k=key: self._open_install(k),
                )
                guide_btn.grid(row=idx, column=2, padx=(6, 12), pady=3, sticky="")

            auto_btn = ctk.CTkButton(
                tools_card,
                text=t("tools.auto_update_off"),
                height=24,
                width=104,
                corner_radius=8,
                fg_color=THEME["secondary"],
                hover_color=THEME["secondary_hover"],
                text_color=THEME["text_muted"],
                font=ctk.CTkFont(size=11, weight="bold"),
                command=lambda k=key: self._toggle_tool_auto_update(k),
            )
            auto_btn.grid(row=idx, column=2, padx=(6, 12), pady=3, sticky="")
            auto_btn.grid_remove()
            self._auto_update_buttons[key] = auto_btn
            self._tool_widgets[key] = (pill, guide_btn)

        ctk.CTkFrame(tools_card, fg_color="transparent", width=1, height=2).grid(row=5, column=0)

        # Section 2: Cookies
        cookies_card = ctk.CTkFrame(self.card, fg_color=THEME["surface_alt"], corner_radius=10)
        cookies_card.grid(row=3, column=0, sticky="ew", padx=18, pady=(0, 8))
        cookies_card.columnconfigure(0, weight=1)
        self._cookies_card = cookies_card

        c_top = ctk.CTkFrame(cookies_card, fg_color="transparent")
        c_top.grid(row=0, column=0, sticky="ew", padx=12, pady=(8, 2))
        c_top.columnconfigure(1, weight=1)
        self._cookies_section_lbl = ctk.CTkLabel(
            c_top,
            text=t("dialog.tools.section_cookies"),
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=THEME["text"],
            anchor="w",
        )
        self._cookies_section_lbl.grid(row=0, column=0, sticky="w")

        self.cookies_pill = ctk.CTkLabel(
            c_top,
            text="",
            corner_radius=8,
            height=24,
            padx=10,
            font=ctk.CTkFont(size=11, weight="bold"),
        )
        self.cookies_pill.grid(row=0, column=1, sticky="w", padx=(10, 0))

        self.cookies_path_lbl = ctk.CTkLabel(
            cookies_card,
            text="",
            font=ctk.CTkFont(family="Consolas", size=11),
            text_color=THEME["text_muted"],
            anchor="w",
            wraplength=416,
        )
        self.cookies_path_lbl.grid(row=1, column=0, sticky="ew", padx=12, pady=(2, 6))

        c_btns = ctk.CTkFrame(cookies_card, fg_color="transparent")
        c_btns.grid(row=2, column=0, sticky="ew", padx=12, pady=(0, 8))
        self.select_cookies_btn = ctk.CTkButton(
            c_btns,
            text=t("top.btn.select_cookies"),
            height=30,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            text_color=THEME["on_secondary"],
            command=self._select_cookies,
        )
        self.select_cookies_btn.pack(side="left", padx=(0, 6))

        self.clear_cookies_btn = ctk.CTkButton(
            c_btns,
            text=t("dialog.tools.btn_clear_cookies"),
            height=30,
            width=84,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            text_color=THEME["on_secondary"],
            command=self._clear_cookies,
        )
        self.clear_cookies_btn.pack(side="left")

        # Section 3: Appearance
        appearance_card = ctk.CTkFrame(self.card, fg_color=THEME["surface_alt"], corner_radius=10)
        appearance_card.grid(row=4, column=0, sticky="ew", padx=18, pady=(0, 8))
        appearance_card.columnconfigure(0, weight=1)
        self._appearance_card = appearance_card

        self._appearance_section_lbl = ctk.CTkLabel(
            appearance_card,
            text=t("dialog.tools.section_appearance"),
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=THEME["text"],
            anchor="w",
        )
        self._appearance_section_lbl.grid(row=0, column=0, sticky="w", padx=12, pady=(8, 2))

        self.appearance_desc_lbl = ctk.CTkLabel(
            appearance_card,
            text=t("dialog.tools.appearance_desc"),
            font=ctk.CTkFont(size=11),
            text_color=THEME["text_muted"],
            anchor="w",
            justify="left",
            wraplength=440,
        )
        self.appearance_desc_lbl.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 6))

        self._follow_theme_var = tk.IntVar(
            value=1 if getattr(self.app_config, "follow_system_theme", True) else 0
        )
        self.follow_theme_switch = ctk.CTkSwitch(
            appearance_card,
            text=t("dialog.tools.follow_windows_theme"),
            variable=self._follow_theme_var,
            onvalue=1,
            offvalue=0,
            font=ctk.CTkFont(size=12),
            text_color=THEME["text"],
            progress_color=THEME["accent"],
            command=self._on_follow_theme_toggled,
        )
        self.follow_theme_switch.grid(row=2, column=0, sticky="w", padx=12, pady=(0, 8))

        # Section 4: StreamGrab Bridge (always accessible for registering/switching builds)
        bridge_card = ctk.CTkFrame(self.card, fg_color=THEME["surface_alt"], corner_radius=10)
        bridge_card.grid(row=5, column=0, sticky="ew", padx=18, pady=(0, 8))
        bridge_card.columnconfigure(0, weight=1)
        self._bridge_card = bridge_card

        self._bridge_section_lbl = ctk.CTkLabel(
            bridge_card,
            text=t("dialog.bridge.title"),
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=THEME["text"],
            anchor="w",
        )
        self._bridge_section_lbl.grid(row=0, column=0, sticky="w", padx=12, pady=(8, 2))

        self.update_bridge_btn = ctk.CTkButton(
            bridge_card,
            text=t("top.btn.update_bridge"),
            height=28,
            width=132,
            corner_radius=8,
            fg_color=THEME["coral"],
            hover_color=THEME["coral_hover"],
            text_color=THEME["on_coral"],
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self._on_update_bridge,
        )
        self.update_bridge_btn.grid(row=0, column=1, rowspan=2, sticky="e", padx=12, pady=8)

        self.bridge_info_lbl = ctk.CTkLabel(
            bridge_card,
            text="",
            font=ctk.CTkFont(family="Consolas", size=10),
            text_color=THEME["text_muted"],
            anchor="w",
            wraplength=310,
        )
        self.bridge_info_lbl.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 8))
        self._refresh_bridge_info()

        self.feedback_lbl = ctk.CTkLabel(
            self.card,
            text="",
            font=ctk.CTkFont(size=11),
            text_color=THEME["text_muted"],
            anchor="w",
            wraplength=440,
        )
        self.feedback_lbl.grid(row=6, column=0, sticky="ew", padx=18, pady=(0, 4))

        self.card.rowconfigure(7, weight=1)
        footer = ctk.CTkFrame(self.card, fg_color="transparent")
        footer.grid(row=8, column=0, sticky="ew", padx=18, pady=(0, 12))

        self.refresh_btn = ctk.CTkButton(
            footer,
            text=t("dialog.tools.btn_refresh"),
            height=34,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            text_color=THEME["on_secondary"],
            command=self._refresh_clicked,
        )
        self.refresh_btn.pack(side="left", padx=(0, 6))

        self.update_btn = ctk.CTkButton(
            footer,
            text=t("top.btn.update"),
            height=34,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            text_color=THEME["on_secondary"],
            command=self._update_engine,
        )
        self.update_btn.pack(side="left", padx=6)

        self.close_btn = ctk.CTkButton(
            footer,
            text=t("dialog.btn.close"),
            width=96,
            height=34,
            fg_color=THEME["accent"],
            hover_color=THEME["accent_hover"],
            text_color=THEME["on_accent"],
            font=ctk.CTkFont(weight="bold"),
            command=lambda: self._finish("close"),
        )
        self.close_btn.pack(side="right")

        self._set_checking_state()
        install_focus_rings_recursive(self)
        self._step_focus = bind_tab_traversal(self, self._get_focus_order, enable_arrows=True)
        self.update_idletasks()

    def _on_follow_theme_toggled(self) -> None:
        follow = bool(self._follow_theme_var.get())
        if self.on_follow_theme_changed is not None:
            self.on_follow_theme_changed(follow)
        else:
            from ..theme import set_theme
            resolved = self.app_config.set_follow_system_theme(follow)
            set_theme(resolved)
            ctk.set_appearance_mode(resolved)
            self.apply_theme()

    def apply_theme(self) -> None:
        self.configure(fg_color=THEME["bg"])
        self.card.configure(fg_color=THEME["surface"], border_color=THEME["border"])
        self.title_lbl.configure(text_color=THEME["text"])
        self.subtitle_lbl.configure(text_color=THEME["text_muted"])
        self._appearance_card.configure(fg_color=THEME["surface_alt"])
        self._appearance_section_lbl.configure(text_color=THEME["text"])
        self.appearance_desc_lbl.configure(text_color=THEME["text_muted"])
        self._follow_theme_var.set(1 if getattr(self.app_config, "follow_system_theme", True) else 0)
        self.follow_theme_switch.configure(text_color=THEME["text"], progress_color=THEME["accent"])
        self._tools_card.configure(fg_color=THEME["surface_alt"])
        self._tools_section_lbl.configure(text_color=THEME["text"])
        for lbl in self._tool_name_labels.values():
            lbl.configure(text_color=THEME["text"])
        for badge in self._tool_help_badges.values():
            badge.configure(fg_color=THEME["secondary"], text_color=THEME["text_muted"])
        for key, (_pill, guide_btn) in self._tool_widgets.items():
            if guide_btn is not None:
                guide_btn.configure(
                    fg_color=THEME["secondary"],
                    hover_color=THEME["secondary_hover"],
                    text_color=THEME["on_secondary"],
                )
            self._style_auto_update_button(key)
        self._cookies_card.configure(fg_color=THEME["surface_alt"])
        self._cookies_section_lbl.configure(text_color=THEME["text"])
        self.cookies_path_lbl.configure(text_color=THEME["text_muted"])
        for btn in (self.select_cookies_btn, self.clear_cookies_btn, self.refresh_btn, self.update_btn):
            btn.configure(
                fg_color=THEME["secondary"],
                hover_color=THEME["secondary_hover"],
                text_color=THEME["on_secondary"],
            )
        self._bridge_card.configure(fg_color=THEME["surface_alt"])
        self._bridge_section_lbl.configure(text_color=THEME["text"])
        self.bridge_info_lbl.configure(text_color=THEME["text_muted"])
        self.feedback_lbl.configure(text_color=THEME["text_muted"])
        self.close_btn.configure(
            fg_color=THEME["accent"],
            hover_color=THEME["accent_hover"],
            text_color=THEME["on_accent"],
        )
        self._refresh_bridge_info()
        if self._last_env is not None:
            self._apply_env_status(self._last_env)
        apply_titlebar_theme(self)

    def _get_focus_order(self) -> list[tk.Misc]:
        widgets: list[tk.Misc] = []
        for key in ("yt-dlp", "ffmpeg", "aria2c", "deno"):
            _pill, guide_btn = self._tool_widgets[key]
            if guide_btn is not None:
                widgets.append(guide_btn)
            auto_btn = self._auto_update_buttons.get(key)
            if auto_btn is not None:
                widgets.append(auto_btn)
        widgets.extend(
            (
                self.select_cookies_btn,
                self.clear_cookies_btn,
                self.follow_theme_switch,
                self.update_bridge_btn,
                self.refresh_btn,
                self.update_btn,
                self.close_btn,
            )
        )
        return widgets

    def _refresh_bridge_info(self) -> None:
        manifest = read_bridge_manifest()
        if not manifest:
            self.bridge_info_lbl.configure(text="bridge.json: missing")
        else:
            ver = str(manifest.get("version") or "?")
            exe = str(manifest.get("exe_path") or "?")
            self.bridge_info_lbl.configure(text=f"v{ver} · {exe}")

        if is_bridge_manifest_synced(manifest):
            self.update_bridge_btn.configure(
                text=f"✓ {t('top.status.ready')}",
                state="disabled",
                fg_color=THEME["success"],
                hover_color=THEME["success"],
                text_color=THEME["on_success"],
                text_color_disabled=THEME["on_success"],
            )
        else:
            self.update_bridge_btn.configure(
                text=t("top.btn.update_bridge"),
                state="normal",
                fg_color=THEME["coral"],
                hover_color=THEME["coral_hover"],
                text_color=THEME["on_coral"],
            )

    def _on_update_bridge(self) -> None:
        if self.on_update_bridge is not None:
            self.on_update_bridge()
        else:
            old_manifest = read_bridge_manifest()
            old_ver = str(old_manifest.get("version") or "?") if old_manifest else None
            old_exe = str(old_manifest.get("exe_path") or "?") if old_manifest else None
            new_exe, _new_args = resolve_launch_command()
            try:
                written = write_bridge_manifest()
                if old_manifest is not None:
                    self.on_log(
                        f"[bridge] Updated bridge.json ({written}): "
                        f"v{old_ver} · {old_exe} -> v{__version__} · {new_exe}"
                    )
                else:
                    self.on_log(f"[bridge] Registered bridge.json ({written}): v{__version__} · {new_exe}")
            except OSError as exc:
                self.on_log(f"✖ {exc}")
        self._refresh_bridge_info()

    def close(self) -> None:
        self._finish("close")

    @staticmethod
    def _style_pill(pill: ctk.CTkLabel, text: str, bg_color: str, dark_fg: bool) -> None:
        if bg_color == THEME["success"]:
            fg = THEME["on_success"]
        elif bg_color == THEME["warning"]:
            fg = THEME["on_warning"]
        else:
            fg = THEME["on_error"] if not dark_fg else THEME["on_success"]
        pill.configure(text=text, fg_color=bg_color, text_color=fg)

    def _style_auto_update_button(self, key: str) -> None:
        btn = self._auto_update_buttons.get(key)
        if btn is None:
            return
        enabled = self.app_config.is_tool_auto_update_enabled(key)
        if enabled:
            btn.configure(
                text=t("tools.auto_update_on"),
                fg_color=THEME["accent"],
                hover_color=THEME["accent_hover"],
                text_color=THEME["on_accent"],
            )
        else:
            btn.configure(
                text=t("tools.auto_update_off"),
                fg_color=THEME["secondary"],
                hover_color=THEME["secondary_hover"],
                text_color=THEME["text_muted"],
            )

    def _compute_summary_subtitle_key(self, env: EnvironmentStatus) -> str:
        update_info_map = env.tool_update_info or self.app_config.tool_update_info
        installed_keys = [
            key
            for key, ok in (
                ("yt-dlp", env.yt_dlp_ok),
                ("ffmpeg", env.ffmpeg_ok and env.ffprobe_ok),
                ("aria2c", env.aria2c_ok),
                ("deno", env.deno_ok),
            )
            if ok
        ]
        updatable_keys = [
            key
            for key in installed_keys
            if (info := update_info_map.get(key)) is not None and info.can_auto_update
        ]
        if not installed_keys or not updatable_keys:
            return "dialog.tools.subtitle.none_updatable"
        all_enabled = all(self.app_config.is_tool_auto_update_enabled(key) for key in updatable_keys)
        if len(updatable_keys) == len(installed_keys):
            return (
                "dialog.tools.subtitle.all_auto_on"
                if all_enabled
                else "dialog.tools.subtitle.all_auto_some_off"
            )
        return (
            "dialog.tools.subtitle.some_auto_all_on"
            if all_enabled
            else "dialog.tools.subtitle.some_auto_some_off"
        )

    def _update_summary_subtitle(self, env: EnvironmentStatus | None) -> None:
        if env is None:
            self.subtitle_lbl.configure(text="")
            return
        self.subtitle_lbl.configure(text=t(self._compute_summary_subtitle_key(env)))

    def _toggle_tool_auto_update(self, key: str) -> None:
        new_val = not self.app_config.is_tool_auto_update_enabled(key)
        self.app_config.set_tool_auto_update(key, new_val)
        self._style_auto_update_button(key)
        self._update_summary_subtitle(self._last_env)

    def _set_checking_state(self) -> None:
        checking_txt = t("dialog.tools.status_checking")
        for key, (pill, guide_btn) in self._tool_widgets.items():
            self._style_pill(pill, checking_txt, THEME["secondary"], False)
            if guide_btn is not None:
                guide_btn.grid_remove()
            auto_btn = self._auto_update_buttons.get(key)
            if auto_btn is not None:
                auto_btn.grid_remove()
        self._style_pill(self.cookies_pill, checking_txt, THEME["secondary"], False)
        self.cookies_path_lbl.configure(text="")
        self.clear_cookies_btn.configure(state="disabled")
        self._update_summary_subtitle(None)

    def _apply_env_status(self, env: EnvironmentStatus) -> None:
        self._last_env = env
        update_info_map = env.tool_update_info or self.app_config.tool_update_info
        rows = (
            ("yt-dlp", env.yt_dlp_ok, self.app_config.yt_dlp_source, True),
            ("ffmpeg", env.ffmpeg_ok and env.ffprobe_ok, self.app_config.ffmpeg_source, True),
            ("aria2c", env.aria2c_ok, self.app_config.aria2c_source, False),
            ("deno", env.deno_ok, self.app_config.deno_source, False),
        )
        for key, ok, src, required in rows:
            pill, guide_btn = self._tool_widgets[key]
            auto_btn = self._auto_update_buttons.get(key)
            if ok:
                self._style_pill(pill, t("dialog.tools.status_ready", source=src), THEME["success"], True)
                if guide_btn is not None:
                    guide_btn.grid_remove()
                info = update_info_map.get(key)
                if auto_btn is not None:
                    if info is not None and info.can_auto_update:
                        self._style_auto_update_button(key)
                        auto_btn.grid()
                    else:
                        auto_btn.grid_remove()
            elif required:
                self._style_pill(pill, t("dialog.tools.status_missing"), THEME["error"], False)
                if auto_btn is not None:
                    auto_btn.grid_remove()
                if guide_btn is not None:
                    guide_btn.grid()
            else:
                self._style_pill(pill, t("dialog.tools.status_optional"), THEME["warning"], True)
                if auto_btn is not None:
                    auto_btn.grid_remove()
                if guide_btn is not None:
                    guide_btn.grid()

        if env.cookies_ok:
            self._style_pill(self.cookies_pill, t("top.badge.cookies_fallback"), THEME["success"], True)
            self.cookies_path_lbl.configure(text=str(self.app_config.cookies_path))
            self.clear_cookies_btn.configure(state="normal")
        else:
            self._style_pill(self.cookies_pill, t("top.badge.cookies_missing"), THEME["warning"], True)
            self.cookies_path_lbl.configure(text=t("dialog.tools.cookies_none"))
            self.clear_cookies_btn.configure(state="disabled")
        self._update_summary_subtitle(env)

    def _cancel_poll(self) -> None:
        if self._poll_after_id is not None:
            try:
                self.after_cancel(self._poll_after_id)
            except Exception:
                pass
            self._poll_after_id = None

    def _poll_async_result(self) -> None:
        self._poll_after_id = None
        if self._destroyed or not self.winfo_exists():
            return
        latest_env = None
        while True:
            try:
                gen, env = self._result_queue.get_nowait()
            except queue.Empty:
                break
            if gen == self._check_gen:
                latest_env = env
        if latest_env is not None:
            self._apply_env_status(latest_env)
            return
        self._poll_after_id = self.after(15, self._poll_async_result)

    def refresh_view(self) -> None:
        if self._destroyed:
            return
        self._check_gen += 1
        self._cancel_poll()
        env = self.on_refresh_env()
        if not self._destroyed and self.winfo_exists():
            self._apply_env_status(env)

    def start_async_refresh(self) -> None:
        """Run environment checks off the UI thread and update badges when complete."""
        if self._destroyed:
            return
        self._check_gen += 1
        gen = self._check_gen
        self._cancel_poll()
        while True:
            try:
                self._result_queue.get_nowait()
            except queue.Empty:
                break
        self._set_checking_state()

        def work() -> None:
            try:
                env = self.app_config.check_environment()
                needs_probe = (not env.tool_update_info) or any(
                    getattr(self.app_config, f"{k.replace('-', '_')}_source", "missing") == "PATH"
                    and not env.tool_update_info.get(k, ToolUpdateInfo()).can_auto_update
                    for k in ("yt-dlp", "ffmpeg", "aria2c", "deno")
                )
                if needs_probe:
                    try:
                        self.app_config.probe_tool_updatability(env)
                    except Exception:
                        pass
            except Exception:
                return
            self._result_queue.put((gen, env))

        threading.Thread(target=work, daemon=True).start()
        self._poll_after_id = self.after(15, self._poll_async_result)

    @classmethod
    def _ensure_root_bindings(cls, root: tk.Misc) -> None:
        rid = id(root)
        if rid not in cls._bound_roots:
            root.bind("<Button-1>", cls._on_root_click, add="+")
            cls._bound_roots.add(rid)

    @classmethod
    def cleanup_root(cls, root: tk.Misc) -> None:
        cls._bound_roots.discard(id(root))
        active = cls._active_instance
        if active is not None and active.master is root:
            cls._active_instance = None

    @classmethod
    def _on_root_click(cls, event) -> None:
        active = cls._active_instance
        if active is None or not active.winfo_exists():
            return
        if not active._dismiss_armed or active._suspend_outside_close:
            return
        if time.monotonic() - active._opened_at < 0.35:
            return
        if _widget_inside(event.widget, active) or any(
            _widget_inside(event.widget, tw) for tw in active._trigger_widgets
        ):
            return
        active._finish("outside_click")

    def _cancel_reveal_timers(self) -> None:
        for attr in ("_reveal_after_id", "_failsafe_reveal_after_id", "_lift_after_id"):
            aid = getattr(self, attr, None)
            if aid is not None:
                try:
                    self.after_cancel(aid)
                except Exception:
                    pass
                setattr(self, attr, None)

    def show(self) -> str:
        """Build-then-reveal non-blocking tool window with background environment check."""
        prev = ToolsAndCookiesDialog._active_instance
        if prev is not None and prev is not self:
            try:
                if prev.winfo_exists():
                    prev._finish("replaced")
            except Exception:
                pass
        if self._destroyed:
            return "cancel"

        self._reveal_gen += 1
        gen = self._reveal_gen
        self._cancel_reveal_timers()
        try:
            self.attributes("-alpha", 0.0)
        except Exception:
            pass

        self.update_idletasks()
        self._center_over_master()
        self.update_idletasks()

        # Prevent CTkToplevel's deferred titlebar timers from re-withdrawing the revealed modal
        self._windows_set_titlebar_color_called = False
        self._withdraw_called_after_windows_set_titlebar_color = False
        self._apply_dark_titlebar()

        self._opened_at = time.monotonic()
        self._dismiss_armed = False
        ToolsAndCookiesDialog._active_instance = self
        if self.master is not None:
            self._ensure_root_bindings(self.master)

        try:
            tk.Toplevel.deiconify(self)
        except Exception:
            pass
        try:
            self.update()
        except Exception:
            pass
        if self._destroyed or gen != self._reveal_gen or not self.winfo_exists():
            return "cancel"

        if not getattr(self.master, "_start_hidden", False):
            self._reveal_after_id = self.after(60, lambda g=gen: self._reveal_opaque(g))
            self._failsafe_reveal_after_id = self.after(220, lambda g=gen: self._ensure_visible(g))

        if self._arm_after_id is not None:
            try:
                self.after_cancel(self._arm_after_id)
            except Exception:
                pass
            self._arm_after_id = None
        self._arm_after_id = self.after(350, self._arm_outside_dismiss)
        install_focus_rings_recursive(self)
        self.start_async_refresh()
        return "open"

    def _apply_dark_titlebar(self) -> None:
        apply_titlebar_theme(self)

    def _reveal_opaque(self, gen: int) -> None:
        self._reveal_after_id = None
        if (
            self._destroyed
            or gen != self._reveal_gen
            or not self.winfo_exists()
            or getattr(self.master, "_start_hidden", False)
        ):
            return
        try:
            self.update_idletasks()
            self.attributes("-alpha", 1.0)
            self.lift()
            self.focus_force()
        except Exception:
            pass
        if self._failsafe_reveal_after_id is not None:
            try:
                self.after_cancel(self._failsafe_reveal_after_id)
            except Exception:
                pass
            self._failsafe_reveal_after_id = None

    def _ensure_visible(self, gen: int | None = None) -> None:
        self._failsafe_reveal_after_id = None
        if self._destroyed or not self.winfo_exists():
            return
        if gen is not None and gen != self._reveal_gen:
            return
        if not getattr(self.master, "_start_hidden", False):
            try:
                self.attributes("-alpha", 1.0)
            except Exception:
                pass

    def _focus_after_map(self) -> None:
        self._lift_after_id = None
        if self._destroyed or not self.winfo_exists():
            return
        try:
            self.lift()
            self.focus_force()
        except Exception:
            pass

    def _arm_outside_dismiss(self) -> None:
        self._arm_after_id = None
        if not self._destroyed and self.winfo_exists():
            self._dismiss_armed = True

    def destroy(self) -> None:
        self._destroyed = True
        self._check_gen += 1
        self._reveal_gen += 1
        for tip in getattr(self, "_tool_tooltips", {}).values():
            tip.hide()
        for attr in ("_lift_after_id", "_arm_after_id", "_reveal_after_id", "_failsafe_reveal_after_id", "_poll_after_id"):
            aid = getattr(self, attr, None)
            if aid is not None:
                try:
                    self.after_cancel(aid)
                except Exception:
                    pass
                setattr(self, attr, None)
        if ToolsAndCookiesDialog._active_instance is self:
            ToolsAndCookiesDialog._active_instance = None
        cb = getattr(self, "on_closed", None)
        self.on_closed = None
        super().destroy()
        if cb is not None:
            try:
                cb()
            except Exception:
                pass

    def _open_install(self, dep_key: str) -> None:
        self._suspend_outside_close = True
        try:
            choice = InstallComponentDialog(self, dep_key).show()
            if choice == "manual" and self.winfo_exists():
                self.on_open_dep_guide(dep_key)
        finally:
            self._suspend_outside_close = False
        if self.winfo_exists():
            self.refresh_view()
            try:
                self.lift()
                self.focus_force()
            except Exception:
                pass

    _open_guide = _open_install

    def _select_cookies(self) -> None:
        self._suspend_outside_close = True
        try:
            self.on_select_cookies()
        finally:
            self._suspend_outside_close = False
        if self.winfo_exists():
            self.refresh_view()
            try:
                self.lift()
                self.focus_force()
            except Exception:
                pass

    def _clear_cookies(self) -> None:
        self.app_config.clear_cookies()
        self.on_log(t("dialog.tools.cookies_cleared"))
        self.feedback_lbl.configure(text=t("dialog.tools.cookies_cleared"), text_color=THEME["warning"])
        self.refresh_view()

    def _refresh_clicked(self) -> None:
        self.app_config.reload_cookies()
        self.on_log(t("top.log.reloaded"))
        self.feedback_lbl.configure(text=t("top.log.reloaded"), text_color=THEME["text_muted"])
        self.refresh_view()

    def _update_engine(self) -> None:
        if self._updating:
            return
        self._updating = True
        self.update_btn.configure(state="disabled", text=t("top.btn.updating"))
        self.on_log(t("top.log.updating"))
        self.feedback_lbl.configure(text=t("top.log.updating"), text_color=THEME["text_muted"])

        def work() -> None:
            ok, summary = self.engine.update_engine(lambda l: self.ui_call(lambda line=l: self.on_log(line)))

            def done() -> None:
                self._updating = False
                self.on_log(("✔ " if ok else "✖ ") + summary)
                if not self.winfo_exists():
                    return
                self.update_btn.configure(state="normal", text=t("top.btn.update"))
                self.feedback_lbl.configure(
                    text=("✔ " if ok else "✖ ") + summary,
                    text_color=THEME["success"] if ok else THEME["error"],
                )
                self.refresh_view()

            self.ui_call(done)

        threading.Thread(target=work, daemon=True).start()


def _extract_channel_display_name(meta: VideoMetadata) -> str:
    ch = (meta.channel or "").strip()
    if ch and ch.lower() != "youtube":
        return ch
    title = (meta.title or "").strip()
    for suffix in (" - Videos", " - Shorts", " - Live", " - Streams", " - Playlists"):
        if title.endswith(suffix):
            title = title[: -len(suffix)].strip()
    if title and title.lower() not in ("playlist", "videos", "shorts", "streams", "live"):
        return title
    info = extract_channel_base_and_tab(meta.url)
    if info is not None:
        tail = info[0].rstrip("/").split("/")[-1]
        if tail:
            return tail
    return "YouTube"


class PlaylistModeDialog(_RevealDarkModal):
    """Step 1 modal asking whether to configure a playlist in batch or individual mode."""

    def __init__(
        self,
        master,
        playlist_meta: VideoMetadata,
        *,
        prefetch_runner: Callable[[threading.Event], None] | None = None,
        author_check: Callable[[], bool] | None = None,
        prefetch_timeout_s: float = 20.0,
    ) -> None:
        self._is_channel = playlist_meta.playlist_kind in ("channel_root", "channel_tab")
        self._allow_batch = (not self._is_channel) and is_single_author_playlist(
            playlist_meta.entries,
            playlist_meta.channel,
        )
        self._batch_tooltip: _HoverTooltip | None = None
        self._prefetch_timeout_s = max(0.05, float(prefetch_timeout_s))
        self._prefetch_running = False
        self._prefetch_gen = 0
        self._prefetch_cancel = threading.Event()
        self._prefetch_queue: queue.Queue[tuple[int, bool | None]] = queue.Queue()
        self._prefetch_poll_id: str | None = None
        self._prefetch_timeout_id: str | None = None
        self._pending_choice: str | None = None
        self._author_check = author_check
        super().__init__(
            master,
            title=t("dialog.playlist_mode.channel_title") if self._is_channel else t("dialog.playlist_mode.title"),
            width=540,
            height=210 if self._is_channel else (215 if self._allow_batch else 245),
        )

        if self._is_channel:
            ch_name = _extract_channel_display_name(playlist_meta)
            msg_text = t("dialog.playlist_mode.channel_message", channel=ch_name)
        else:
            msg_text = t("dialog.playlist_mode.message")

        self.message_lbl = ctk.CTkLabel(
            self.card,
            text=msg_text,
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color=THEME["text"],
            anchor="w",
            justify="left",
            wraplength=490,
        )
        self.message_lbl.grid(row=0, column=0, sticky="ew", padx=18, pady=(16, 6))

        count = playlist_meta.entry_count or len(playlist_meta.entries)
        summary_text = (
            playlist_meta.title
            if self._is_channel
            else t("dialog.playlist_mode.summary", title=playlist_meta.title, count=count)
        )
        self.summary_lbl = ctk.CTkLabel(
            self.card,
            text=summary_text,
            font=ctk.CTkFont(size=12),
            text_color=THEME["text_muted"],
            anchor="w",
            justify="left",
            wraplength=490,
        )
        self.summary_lbl.grid(
            row=1,
            column=0,
            sticky="ew",
            padx=18,
            pady=(0, 14 if (self._is_channel or self._allow_batch) else 6),
        )

        self.mixed_playlist_note_lbl = ctk.CTkLabel(
            self.card,
            text=t("dialog.playlist_mode.mixed_playlist_note"),
            font=ctk.CTkFont(size=11),
            text_color=THEME["text_muted"],
            anchor="w",
            justify="left",
            wraplength=490,
        )
        self.mixed_playlist_note_lbl.grid(row=2, column=0, sticky="ew", padx=18, pady=(0, 12))
        if self._allow_batch or self._is_channel:
            self.mixed_playlist_note_lbl.grid_remove()

        self.card.rowconfigure(3, weight=1)
        btns = ctk.CTkFrame(self.card, fg_color="transparent")
        btns.grid(row=4, column=0, sticky="ew", padx=18, pady=(0, 16))

        self.cancel_btn = ctk.CTkButton(
            btns,
            text=t("dialog.btn.cancel"),
            height=34,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            text_color=THEME["on_secondary"],
            command=lambda: self._finish("cancel"),
        )
        self.cancel_btn.pack(side="left")

        if self._is_channel:
            self.batch_btn = None
            self.individual_btn = ctk.CTkButton(
                btns,
                text=t("dialog.playlist_mode.btn_go_to_selection"),
                height=34,
                fg_color=THEME["accent"],
                hover_color=THEME["accent_hover"],
                text_color=THEME["on_accent"],
                font=ctk.CTkFont(weight="bold"),
                command=self._choose_individual,
            )
            self.individual_btn.pack(side="right")
        elif self._allow_batch:
            self.batch_btn = ctk.CTkButton(
                btns,
                text=t("dialog.playlist_mode.btn_batch"),
                height=34,
                fg_color=THEME["accent"],
                hover_color=THEME["accent_hover"],
                text_color=THEME["on_accent"],
                font=ctk.CTkFont(weight="bold"),
                command=self._choose_batch,
            )
            self.batch_btn.pack(side="right")

            self.individual_btn = ctk.CTkButton(
                btns,
                text=t("dialog.playlist_mode.btn_individual"),
                height=34,
                fg_color=THEME["secondary"],
                hover_color=THEME["secondary_hover"],
                text_color=THEME["on_secondary"],
                command=self._choose_individual,
            )
            self.individual_btn.pack(side="right", padx=(0, 8))
        else:
            self.batch_btn = ctk.CTkButton(
                btns,
                text=t("dialog.playlist_mode.btn_batch"),
                height=34,
                state="disabled",
                fg_color=THEME["secondary"],
                hover_color=THEME["secondary"],
                text_color=THEME["on_secondary"],
                text_color_disabled=THEME["disabled_text"],
                command=self._choose_batch,
            )
            self.batch_btn.pack(side="right")
            self._batch_tooltip = _HoverTooltip(self.batch_btn, wraplength=300, bounds_widget=self)
            self._batch_tooltip.set_text(t("dialog.playlist_mode.mixed_playlist_note"))

            self.individual_btn = ctk.CTkButton(
                btns,
                text=t("dialog.playlist_mode.btn_individual"),
                height=34,
                fg_color=THEME["accent"],
                hover_color=THEME["accent_hover"],
                text_color=THEME["on_accent"],
                font=ctk.CTkFont(weight="bold"),
                command=self._choose_individual,
            )
            self.individual_btn.pack(side="right", padx=(0, 8))
        self._individual_default_text = str(self.individual_btn.cget("text"))
        self._batch_default_text = str(self.batch_btn.cget("text")) if self.batch_btn is not None else ""
        install_focus_rings_recursive(self)
        self._step_focus = bind_tab_traversal(
            self,
            lambda: [w for w in (self.cancel_btn, self.individual_btn, self.batch_btn) if w is not None],
            enable_arrows=True,
        )
        if prefetch_runner is not None:
            self.start_tier1_prefetch(prefetch_runner, author_check=author_check)

    def _primary_confirm_btn(self) -> ctk.CTkButton:
        if self._allow_batch and self.batch_btn is not None:
            return self.batch_btn
        return self.individual_btn

    def _apply_batch_availability(self, allow_batch: bool) -> None:
        if self._is_channel:
            return
        self._allow_batch = bool(allow_batch)
        if self._allow_batch:
            self.mixed_playlist_note_lbl.grid_remove()
            self.summary_lbl.grid_configure(pady=(0, 14))
            if self._batch_tooltip is not None:
                self._batch_tooltip.hide()
                self._batch_tooltip.set_text("")
        else:
            self.summary_lbl.grid_configure(pady=(0, 6))
            self.mixed_playlist_note_lbl.grid(row=2, column=0, sticky="ew", padx=18, pady=(0, 12))
            if self.batch_btn is not None:
                if self._batch_tooltip is None:
                    self._batch_tooltip = _HoverTooltip(self.batch_btn, wraplength=300, bounds_widget=self)
                self._batch_tooltip.set_text(t("dialog.playlist_mode.mixed_playlist_note"))

    def _restore_button_styles(self) -> None:
        if self._is_channel:
            self.individual_btn.configure(
                text=self._individual_default_text,
                state="normal",
                fg_color=THEME["accent"],
                hover_color=THEME["accent_hover"],
                text_color=THEME["on_accent"],
                font=ctk.CTkFont(weight="bold"),
            )
            return
        if self._allow_batch and self.batch_btn is not None:
            self.batch_btn.configure(
                text=self._batch_default_text,
                state="normal",
                fg_color=THEME["accent"],
                hover_color=THEME["accent_hover"],
                text_color=THEME["on_accent"],
                font=ctk.CTkFont(weight="bold"),
            )
            self.individual_btn.configure(
                text=self._individual_default_text,
                state="normal",
                fg_color=THEME["secondary"],
                hover_color=THEME["secondary_hover"],
                text_color=THEME["on_secondary"],
                font=ctk.CTkFont(weight="normal"),
            )
        else:
            if self.batch_btn is not None:
                self.batch_btn.configure(
                    text=self._batch_default_text,
                    state="disabled",
                    fg_color=THEME["secondary"],
                    hover_color=THEME["secondary"],
                    text_color=THEME["on_secondary"],
                    text_color_disabled=THEME["disabled_text"],
                    font=ctk.CTkFont(weight="normal"),
                )
            self.individual_btn.configure(
                text=self._individual_default_text,
                state="normal",
                fg_color=THEME["accent"],
                hover_color=THEME["accent_hover"],
                text_color=THEME["on_accent"],
                font=ctk.CTkFont(weight="bold"),
            )
        # Re-pack Individual after Batch to preserve right-to-left order and spacing.
        if not self.individual_btn.winfo_manager():
            self.individual_btn.pack(side="right", padx=(0, 8))

    def _cancel_prefetch_timers(self) -> None:
        for attr in ("_prefetch_poll_id", "_prefetch_timeout_id"):
            aid = getattr(self, attr, None)
            if aid is not None:
                try:
                    self.after_cancel(aid)
                except Exception:
                    pass
                setattr(self, attr, None)

    def _stop_prefetch(self) -> None:
        self._prefetch_gen += 1
        self._prefetch_running = False
        self._pending_choice = None
        self._prefetch_cancel.set()
        self._cancel_prefetch_timers()

    def _complete_prefetch(self, author_result: bool | None = None) -> None:
        if not self._prefetch_running or self._destroyed or self._finished:
            return
        self._prefetch_running = False
        self._pending_choice = None
        self._cancel_prefetch_timers()
        if author_result is not None and not self._is_channel:
            self._apply_batch_availability(author_result)
        if not self._destroyed and not self._finished:
            try:
                if self.winfo_exists():
                    self._restore_button_styles()
            except Exception:
                pass

    def _poll_prefetch(self) -> None:
        self._prefetch_poll_id = None
        if self._destroyed or self._finished or not self._prefetch_running:
            return
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return
        done = False
        author_result: bool | None = None
        while True:
            try:
                gen, res = self._prefetch_queue.get_nowait()
            except queue.Empty:
                break
            if gen == self._prefetch_gen:
                done = True
                author_result = res
        if done:
            self._complete_prefetch(author_result=author_result)
            return
        self._prefetch_poll_id = self.after(15, self._poll_prefetch)

    def _on_prefetch_timeout(self, gen: int) -> None:
        self._prefetch_timeout_id = None
        if self._destroyed or self._finished or not self._prefetch_running or gen != self._prefetch_gen:
            return
        self._prefetch_cancel.set()
        self._complete_prefetch()

    def start_tier1_prefetch(
        self,
        runner: Callable[[threading.Event], None],
        *,
        author_check: Callable[[], bool] | None = None,
    ) -> None:
        """Start a cancellable background Tier 1 prefetch, disabling confirm button as gray Searching..."""
        self._stop_prefetch()
        self._prefetch_cancel = threading.Event()
        cancel_ev = self._prefetch_cancel
        gen = self._prefetch_gen
        self._pending_choice = None
        self._prefetch_running = True
        searching_txt = t("dialog.playlist_mode.btn_searching")
        try:
            if not self._is_channel and self.batch_btn is not None:
                # Hide Individual while Searching... runs so only Cancel and Searching... are shown.
                self.individual_btn.pack_forget()
                self.batch_btn.configure(
                    text=searching_txt,
                    state="disabled",
                    fg_color=THEME["secondary"],
                    hover_color=THEME["secondary"],
                    text_color_disabled=THEME["text_muted"],
                )
            else:
                self.individual_btn.configure(
                    text=searching_txt,
                    state="disabled",
                    fg_color=THEME["secondary"],
                    hover_color=THEME["secondary"],
                    text_color_disabled=THEME["text_muted"],
                )
            self.cancel_btn.configure(state="normal")
        except Exception:
            pass

        def _work() -> None:
            author_res: bool | None = None
            try:
                if author_check is not None and not cancel_ev.is_set():
                    author_res = bool(author_check())
            except Exception:
                author_res = None
            try:
                if not cancel_ev.is_set():
                    runner(cancel_ev)
            except Exception:
                pass
            self._prefetch_queue.put((gen, author_res))

        threading.Thread(target=_work, name="playlist-tier1-prefetch", daemon=True).start()
        timeout_ms = max(50, int(round(self._prefetch_timeout_s * 1000)))
        self._prefetch_timeout_id = self.after(timeout_ms, lambda g=gen: self._on_prefetch_timeout(g))
        self._prefetch_poll_id = self.after(15, self._poll_prefetch)

    def _choose_individual(self) -> None:
        if self._prefetch_running:
            return
        self._finish("individual")

    def _choose_batch(self) -> None:
        if not self._allow_batch or self._prefetch_running:
            return
        self._finish("batch")

    def _finish(self, result: str) -> None:
        self._stop_prefetch()
        super()._finish(result)

    def destroy(self) -> None:
        self._stop_prefetch()
        if self._batch_tooltip is not None:
            self._batch_tooltip.hide()
        super().destroy()


class _EntryChoiceVar:
    """Lightweight pure-Python selection state wrapper (zero Tk variable overhead)."""

    __slots__ = ("_value",)

    def __init__(self, value: bool = False) -> None:
        self._value = bool(value)

    def get(self) -> bool:
        return self._value

    def set(self, value: bool) -> None:
        self._value = bool(value)


def _create_checkbox_icons(master, scale: float) -> tuple[ImageTk.PhotoImage, ImageTk.PhotoImage]:
    """Generate crisp supersampled rounded checkbox PhotoImages matching the dark theme."""
    size = max(16, int(round(18 * max(1.0, float(scale)))))
    ss = 4
    s = size * ss
    pad = max(2, ss)
    radius = max(12, s // 5)
    box = (pad, pad, s - pad - 1, s - pad - 1)

    unchecked = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    u_draw = ImageDraw.Draw(unchecked)
    u_draw.rounded_rectangle(
        box,
        radius=radius,
        fill=(0, 0, 0, 0),
        outline=THEME["checkbox_outline"],
        width=max(6, round(s * 0.095)),
    )
    unchecked = unchecked.resize((size, size), Image.Resampling.LANCZOS)

    checked = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    c_draw = ImageDraw.Draw(checked)
    c_draw.rounded_rectangle(box, radius=radius, fill=THEME["accent"])
    pts = [(0.26 * s, 0.52 * s), (0.43 * s, 0.69 * s), (0.75 * s, 0.34 * s)]
    stroke_w = max(8, round(s * 0.13))
    c_draw.line(pts, fill=THEME["on_accent"], width=stroke_w, joint="curve")
    r = stroke_w / 2.0
    for px, py in pts:
        c_draw.ellipse((px - r, py - r, px + r, py + r), fill=THEME["on_accent"])
    checked = checked.resize((size, size), Image.Resampling.LANCZOS)

    return (
        ImageTk.PhotoImage(checked, master=master),
        ImageTk.PhotoImage(unchecked, master=master),
    )


class PlaylistSelectDialog(_RevealDarkModal):
    """Step 2 paginated modal allowing the user to pick which playlist/channel videos to include."""

    _PAGE_SIZE = 50

    def __init__(
        self,
        master,
        playlist_meta: VideoMetadata,
        mode: str = "batch",
        *,
        default_select_all: bool | None = None,
        channel_base_url: str | None = None,
        initial_tab: str = "videos",
        on_load_all: Callable[[str], VideoMetadata] | None = None,
        on_fetch_tab: Callable[[str, int | None], VideoMetadata] | None = None,
        on_cancel_load: Callable[[], object] | None = None,
        initial_localize_titles: bool = False,
        on_localize_entry: Callable[[PlaylistEntry, str], LocalizedMetadataResult] | None = None,
        on_check_tier1_entry: Callable[[PlaylistEntry, str], tuple[str | None, str | None]] | None = None,
        tier1_cache: Tier1PrefetchCache | None = None,
        on_translate_tier2_entry: Callable[[PlaylistEntry, str], LocalizedMetadataResult] | None = None,
        on_prefetch_tab_tier1: Callable[[list[PlaylistEntry], str, threading.Event], None] | None = None,
        on_log: Callable[[str], None] | None = None,
        on_open_console: Callable[[], object] | None = None,
    ) -> None:
        self._channel_base_url = (channel_base_url or "").strip() or None
        self._is_channel_root = bool(self._channel_base_url) or playlist_meta.playlist_kind == "channel_root"
        self._is_channel = bool(self._channel_base_url) or playlist_meta.playlist_kind in (
            "channel_root",
            "channel_tab",
        )
        self.default_select_all = (
            (not self._is_channel_root) if default_select_all is None else bool(default_select_all)
        )
        self._on_load_all = on_load_all
        self._on_fetch_tab = on_fetch_tab
        self._on_cancel_load = on_cancel_load
        self._on_localize_entry = on_localize_entry
        self._on_check_tier1_entry = on_check_tier1_entry
        self._tier1_cache = tier1_cache
        self._on_translate_tier2_entry = on_translate_tier2_entry
        self._on_prefetch_tab_tier1 = on_prefetch_tab_tier1
        self._on_log = on_log
        self._on_open_console = on_open_console
        self._tab_prefetch_cancel = threading.Event()
        self._active_tab = initial_tab if initial_tab in CHANNEL_TABS else "videos"
        self._load_gen = 0
        self._localize_gen = 0
        self._current_page: int = 0
        self._poll_after_id: str | None = None
        self._result_queue: queue.Queue = queue.Queue()
        self._loading_active = False
        self._localize_active = False
        self._localize_blocked_by_cooldown = False
        self._original_titles: dict[str, str] = {}
        self._localized_titles: dict[str, tuple[str, str]] = {}
        self._iid_to_entry: dict[str, tuple[PlaylistEntry, _EntryChoiceVar, int]] = {}
        self._key_to_iid: dict[str, str] = {}
        self._committing_page_entry: bool = False
        self._space_held: bool = False
        self._tree_mouse_focus: bool = False
        self._last_ctrl_a_serial: int = 0
        self._tab_used_tier2: dict[str, bool] = {}
        self._tab_localize_disabled_show_all: dict[str, bool] = {}
        self._localize_cancel = threading.Event()
        self.localize_titles_enabled: bool = bool(initial_localize_titles)

        super().__init__(
            master,
            title=t("dialog.playlist_select.channel_title") if self._is_channel else t("dialog.playlist_select.title"),
            width=640,
            height=640 if self._channel_base_url else 610,
        )
        self._duration_font = ctk.CTkFont(family="Consolas", size=11)
        self._tab_font_active = ctk.CTkFont(size=13, weight="bold")
        self._tab_font_inactive = ctk.CTkFont(size=13, weight="normal")
        self.mode = mode
        self._playlist_meta = playlist_meta
        self.selected_entries: list[PlaylistEntry] = []
        self._entry_vars: list[tuple[PlaylistEntry, _EntryChoiceVar]] = []
        self._selected_by_key: dict[str, PlaylistEntry] = {}
        self._known_choices_by_key: dict[str, bool] = {}

        initial_has_more = bool(
            playlist_meta.has_more_entries
            or (
                playlist_meta.playlist_limit_applied is not None
                and playlist_meta.playlist_limit_applied > 0
                and len(playlist_meta.entries) >= playlist_meta.playlist_limit_applied
            )
        )
        self._tab_state: dict[str, dict[str, object]] = {
            self._active_tab: {
                "url": (
                    build_channel_tab_url(self._channel_base_url, self._active_tab)
                    if self._channel_base_url
                    else playlist_meta.url
                ),
                "entries": list(playlist_meta.entries),
                "has_more": initial_has_more,
                "loaded_all": (not initial_has_more) and playlist_meta.playlist_limit_applied is None,
                "page": 0,
            }
        }

        row_idx = 0
        self.title_lbl = ctk.CTkLabel(
            self.card,
            text=playlist_meta.title,
            font=ctk.CTkFont(size=15, weight="bold"),
            text_color=THEME["text"],
            anchor="w",
            justify="left",
            wraplength=580,
        )
        self.tab_buttons: dict[str, ctk.CTkButton] = {}
        self._tab_bar: ctk.CTkFrame | None = None
        if self._channel_base_url:
            self.title_lbl.grid(row=row_idx, column=0, sticky="ew", padx=18, pady=(14, 8))
            row_idx += 1
            tab_bar = ctk.CTkFrame(self.card, fg_color="transparent")
            tab_bar.grid(row=row_idx, column=0, sticky="ew", padx=18, pady=(0, 8))
            tab_bar.columnconfigure(len(CHANNEL_TABS), weight=1)
            self._tab_bar = tab_bar
            tab_label_keys = {
                "videos": "dialog.playlist_select.tab_videos",
                "shorts": "dialog.playlist_select.tab_shorts",
                "streams": "dialog.playlist_select.tab_streams",
            }
            for col_i, tab_name in enumerate(CHANNEL_TABS):
                btn = ctk.CTkButton(
                    tab_bar,
                    text=t(tab_label_keys[tab_name]),
                    height=32,
                    width=116,
                    fg_color=THEME["accent"] if tab_name == self._active_tab else THEME["secondary"],
                    hover_color=THEME["accent_hover"] if tab_name == self._active_tab else THEME["secondary_hover"],
                    text_color=THEME["on_accent"] if tab_name == self._active_tab else THEME["on_secondary"],
                    font=self._tab_font_active if tab_name == self._active_tab else self._tab_font_inactive,
                    command=lambda tn=tab_name: self.switch_tab(tn),
                )
                btn.grid(row=0, column=col_i, padx=(0, 6))
                self.tab_buttons[tab_name] = btn
            self.journal_btn = ctk.CTkButton(
                tab_bar,
                text=t("top.btn.console"),
                height=32,
                width=92,
                fg_color=THEME["secondary"],
                hover_color=THEME["secondary_hover"],
                text_color=THEME["on_secondary"],
                font=ctk.CTkFont(size=12),
                command=self._open_journal,
            )
            self.journal_btn.grid(row=0, column=len(CHANNEL_TABS), sticky="e")
            row_idx += 1
        else:
            title_row = ctk.CTkFrame(self.card, fg_color="transparent")
            title_row.grid(row=row_idx, column=0, sticky="ew", padx=18, pady=(14, 8))
            title_row.columnconfigure(0, weight=1)
            self.title_lbl.grid_forget()
            self.title_lbl = ctk.CTkLabel(
                title_row,
                text=playlist_meta.title,
                font=ctk.CTkFont(size=15, weight="bold"),
                text_color=THEME["text"],
                anchor="w",
                justify="left",
                wraplength=470,
            )
            self.title_lbl.grid(row=0, column=0, sticky="ew", padx=(0, 8))
            self.journal_btn = ctk.CTkButton(
                title_row,
                text=t("top.btn.console"),
                height=30,
                width=92,
                fg_color=THEME["secondary"],
                hover_color=THEME["secondary_hover"],
                text_color=THEME["on_secondary"],
                font=ctk.CTkFont(size=12),
                command=self._open_journal,
            )
            self.journal_btn.grid(row=0, column=1, sticky="ne")
            row_idx += 1

        toolbar = ctk.CTkFrame(self.card, fg_color="transparent")
        toolbar.grid(row=row_idx, column=0, sticky="ew", padx=18, pady=(0, 6))
        toolbar.columnconfigure(2, weight=1)
        row_idx += 1

        self.select_all_btn = ctk.CTkButton(
            toolbar,
            text=t("dialog.playlist_select.btn_select_all"),
            height=24,
            width=92,
            fg_color=THEME["surface_alt"],
            hover_color=THEME["secondary"],
            border_width=1,
            border_color=THEME["border"],
            text_color=THEME["text_muted"],
            font=ctk.CTkFont(size=11),
            command=self.select_all,
        )
        self.select_all_btn.grid(row=0, column=0, padx=(0, 6))

        self.deselect_all_btn = ctk.CTkButton(
            toolbar,
            text=t("dialog.playlist_select.btn_deselect_all"),
            height=24,
            width=92,
            fg_color=THEME["surface_alt"],
            hover_color=THEME["secondary"],
            border_width=1,
            border_color=THEME["border"],
            text_color=THEME["text_muted"],
            font=ctk.CTkFont(size=11),
            command=self.deselect_all,
        )
        self.deselect_all_btn.grid(row=0, column=1)

        self.selected_count_lbl = ctk.CTkLabel(
            toolbar,
            text="",
            font=ctk.CTkFont(size=12),
            text_color=THEME["text_muted"],
            anchor="e",
        )
        self.selected_count_lbl.grid(row=0, column=2, sticky="e", padx=(8, 0))

        self.localize_bar = ctk.CTkFrame(self.card, fg_color="transparent")
        self.localize_bar.grid(row=row_idx, column=0, sticky="ew", padx=18, pady=(0, 6))
        self.localize_bar.columnconfigure(1, weight=1)
        row_idx += 1

        self.localize_var = tk.BooleanVar(value=bool(initial_localize_titles))
        self.localize_switch = ctk.CTkSwitch(
            self.localize_bar,
            text=t("media.localize_titles_plural"),
            variable=self.localize_var,
            onvalue=True,
            offvalue=False,
            progress_color=THEME["accent"],
            font=ctk.CTkFont(size=12),
            command=self._on_localize_toggled,
        )
        self.localize_switch.grid(row=0, column=0, sticky="w")

        self.localize_hint_lbl = ctk.CTkLabel(
            self.localize_bar,
            text="",
            font=ctk.CTkFont(size=11),
            text_color=THEME["text_muted"],
            anchor="w",
        )
        self.localize_hint_lbl.grid(row=0, column=1, sticky="w", padx=(10, 0))
        self.localize_hint_lbl.grid_remove()

        self.pagination_bar = ctk.CTkFrame(self.card, fg_color="transparent")
        self.pagination_bar.grid(row=row_idx, column=0, sticky="ew", padx=18, pady=(0, 6))
        self.pagination_bar.columnconfigure(0, weight=1)
        row_idx += 1

        self.showing_first_lbl = ctk.CTkLabel(
            self.pagination_bar,
            text=t("dialog.playlist_select.showing_first_50"),
            font=ctk.CTkFont(size=12),
            text_color=THEME["text_muted"],
            anchor="w",
        )
        self.showing_first_lbl.grid(row=0, column=0, sticky="w")

        self.show_all_var = tk.BooleanVar(value=False)
        self.show_all_cb = ctk.CTkCheckBox(
            self.pagination_bar,
            text=t("dialog.playlist_select.show_all"),
            variable=self.show_all_var,
            fg_color=THEME["accent"],
            hover_color=THEME["accent_hover"],
            font=ctk.CTkFont(size=12),
            command=self._on_show_all_toggled,
        )
        self.show_all_cb.grid(row=0, column=1, sticky="e", padx=(8, 0))

        self._scroll_row = row_idx
        self.card.rowconfigure(self._scroll_row, weight=1)
        self.list_container = ctk.CTkFrame(
            self.card,
            fg_color=THEME["surface_alt"],
            corner_radius=8,
            border_width=1,
            border_color=THEME["border"],
        )
        self.list_container.grid(row=self._scroll_row, column=0, sticky="nsew", padx=18, pady=(0, 8))
        self.list_container.rowconfigure(0, weight=1)
        self.list_container.columnconfigure(0, weight=1)

        try:
            scale = float(self._get_window_scaling() or 1.0)
        except Exception:
            scale = 1.0
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.layout("YTSniper.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        style.layout(
            "YTSniper.Treeview.Item",
            [("Treeitem.padding", {"sticky": "nswe", "children": [("Treeitem.image", {"sticky": ""})]})],
        )
        style.configure(
            "YTSniper.Treeview",
            background=THEME["surface_alt"],
            fieldbackground=THEME["surface_alt"],
            foreground=THEME["text"],
            rowheight=max(28, int(round(30 * scale))),
            borderwidth=0,
            relief="flat",
            indent=0,
            font=("Segoe UI", 10),
        )
        style.map(
            "YTSniper.Treeview",
            background=[("selected", "focus", THEME["tree_selected"]), ("selected", THEME["secondary"])],
            foreground=[("selected", THEME["text"])],
        )

        self._img_checked, self._img_unchecked = _create_checkbox_icons(self, scale)

        self.tree = ttk.Treeview(
            self.list_container,
            columns=("title", "duration"),
            show="tree",
            selectmode="browse",
            style="YTSniper.Treeview",
        )
        self.tree.column(
            "#0",
            width=int(round(36 * scale)),
            minwidth=30,
            stretch=False,
            anchor="center",
        )
        self.tree.column(
            "title",
            width=int(round(440 * scale)),
            minwidth=200,
            stretch=True,
            anchor="w",
        )
        self.tree.column(
            "duration",
            width=int(round(74 * scale)),
            minwidth=58,
            stretch=False,
            anchor="e",
        )
        self.tree.tag_configure("checked", foreground=THEME["text"], background=THEME["surface_alt"])
        self.tree.tag_configure("unchecked", foreground=THEME["text_muted"], background=THEME["surface_alt"])
        self.tree.tag_configure("empty", foreground=THEME["text_muted"], background=THEME["surface_alt"])

        self.list_scrollbar = ctk.CTkScrollbar(
            self.list_container,
            orientation="vertical",
            command=self.tree.yview,
            fg_color="transparent",
            button_color=THEME["secondary"],
            button_hover_color=THEME["secondary_hover"],
        )
        self.tree.configure(yscrollcommand=self.list_scrollbar.set)
        self.tree.grid(row=0, column=0, sticky="nsew", padx=(6, 2), pady=4)
        self.list_scrollbar.grid(row=0, column=1, sticky="ns", padx=(0, 4), pady=4)

        self.tree.bind("<Button-1>", self._on_tree_click)
        self.tree.bind("<KeyPress-space>", self._on_tree_space)
        self.tree.bind("<KeyRelease-space>", self._on_tree_space_release)
        self.tree.bind("<Up>", lambda _e: self._on_tree_arrow(-1))
        self.tree.bind("<Down>", lambda _e: self._on_tree_arrow(1))
        self.tree.bind("<Left>", lambda _e: (self._step_focus(-1), "break")[1])
        self.tree.bind("<Right>", lambda _e: (self._step_focus(1), "break")[1])
        self.tree.bind("<FocusIn>", self._on_tree_focus_in, add="+")
        self.tree.bind("<FocusOut>", self._on_tree_focus_out, add="+")
        self.tree.bind("<Return>", self._on_dialog_return)
        self.tree.bind("<KP_Enter>", self._on_dialog_return)
        row_idx += 1

        self.page_nav_bar = ctk.CTkFrame(self.card, fg_color="transparent")
        self.page_nav_bar.grid(row=row_idx, column=0, sticky="ew", padx=18, pady=(0, 10))
        self.page_nav_bar.columnconfigure(2, weight=1)
        row_idx += 1

        self.first_page_btn = ctk.CTkButton(
            self.page_nav_bar,
            text="«",
            width=30,
            height=26,
            fg_color=THEME["surface_alt"],
            hover_color=THEME["secondary"],
            border_width=1,
            border_color=THEME["border"],
            text_color=THEME["text"],
            text_color_disabled=THEME["text_muted"],
            font=ctk.CTkFont(size=12),
            command=lambda: self.go_to_page(0),
        )
        self.first_page_btn.grid(row=0, column=0, padx=(0, 4))

        self.prev_page_btn = ctk.CTkButton(
            self.page_nav_bar,
            text=t("dialog.playlist_select.btn_prev_page"),
            width=96,
            height=26,
            fg_color=THEME["surface_alt"],
            hover_color=THEME["secondary"],
            border_width=1,
            border_color=THEME["border"],
            text_color=THEME["text"],
            text_color_disabled=THEME["text_muted"],
            font=ctk.CTkFont(size=11),
            command=self.prev_page,
        )
        self.prev_page_btn.grid(row=0, column=1, padx=(0, 6))

        page_center = ctk.CTkFrame(self.page_nav_bar, fg_color="transparent")
        page_center.grid(row=0, column=2, padx=6)

        self.page_prefix_lbl = ctk.CTkLabel(
            page_center,
            text=t("dialog.playlist_select.page_prefix"),
            font=ctk.CTkFont(size=12),
            text_color=THEME["text_muted"],
        )
        self.page_prefix_lbl.pack(side="left", padx=(0, 4))

        self.page_entry_var = tk.StringVar(value="1")
        self.page_entry = ctk.CTkEntry(
            page_center,
            textvariable=self.page_entry_var,
            width=48,
            height=24,
            justify="center",
            fg_color=THEME["surface_alt"],
            border_color=THEME["border"],
            text_color=THEME["text"],
            font=ctk.CTkFont(size=12),
        )
        self.page_entry.pack(side="left", padx=(0, 4))
        self.page_entry.bind("<Return>", self._on_page_entry_commit)
        self.page_entry.bind("<KP_Enter>", self._on_page_entry_commit)
        self.page_entry.bind("<Escape>", self._on_page_entry_cancel)
        self.page_entry.bind("<FocusOut>", self._on_page_entry_focus_out)
        self.page_entry.bind("<FocusIn>", lambda _e: self.page_entry.select_range(0, "end"))

        self.page_suffix_lbl = ctk.CTkLabel(
            page_center,
            text="",
            font=ctk.CTkFont(size=12),
            text_color=THEME["text_muted"],
        )
        self.page_suffix_lbl.pack(side="left")

        self.bind("<Escape>", self._on_dialog_escape)
        self.bind("<Return>", self._on_dialog_return)
        self.bind("<KP_Enter>", self._on_dialog_return)
        self.bind("<Control-a>", self._on_dialog_ctrl_a)
        self.bind("<Control-A>", self._on_dialog_ctrl_a)
        for _cyr_seq in ("<Control-Cyrillic_ef>", "<Control-Cyrillic_EF>"):
            try:
                self.bind(_cyr_seq, self._on_dialog_ctrl_a)
            except tk.TclError:
                pass
        self.bind("<Control-KeyPress>", self._on_dialog_ctrl_key, add="+")
        self.bind("<Button-1>", self._on_dialog_click, add="+")

        self.next_page_btn = ctk.CTkButton(
            self.page_nav_bar,
            text=t("dialog.playlist_select.btn_next_page"),
            width=96,
            height=26,
            fg_color=THEME["surface_alt"],
            hover_color=THEME["secondary"],
            border_width=1,
            border_color=THEME["border"],
            text_color=THEME["text"],
            text_color_disabled=THEME["text_muted"],
            font=ctk.CTkFont(size=11),
            command=self.next_page,
        )
        self.next_page_btn.grid(row=0, column=3, padx=(6, 4))

        self.last_page_btn = ctk.CTkButton(
            self.page_nav_bar,
            text="»",
            width=30,
            height=26,
            fg_color=THEME["surface_alt"],
            hover_color=THEME["secondary"],
            border_width=1,
            border_color=THEME["border"],
            text_color=THEME["text"],
            text_color_disabled=THEME["text_muted"],
            font=ctk.CTkFont(size=12),
            command=lambda: self.go_to_page(self.total_pages - 1),
        )
        self.last_page_btn.grid(row=0, column=4)
        self.page_nav_bar.grid_remove()

        footer = ctk.CTkFrame(self.card, fg_color="transparent")
        footer.grid(row=row_idx, column=0, sticky="ew", padx=18, pady=(0, 16))

        self.cancel_btn = ctk.CTkButton(
            footer,
            text=t("dialog.btn.cancel"),
            height=34,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            text_color="#FFFFFF",
            command=lambda: self._finish("cancel"),
        )
        self.cancel_btn.pack(side="left")

        self.continue_btn = ctk.CTkButton(
            footer,
            text=t("dialog.playlist_select.btn_continue"),
            height=34,
            fg_color=THEME["accent"],
            hover_color=THEME["accent_hover"],
            text_color="#FFFFFF",
            text_color_disabled=THEME["text_muted"],
            font=ctk.CTkFont(weight="bold"),
            command=self._confirm,
        )
        self.continue_btn.pack(side="right")

        self._render_active_tab(playlist_meta.entries, has_more=initial_has_more)
        self._refresh_localize_availability()
        install_focus_rings_recursive(self)
        self._step_focus = bind_tab_traversal(self, self._get_focus_order, enable_arrows=True)
        if (
            self.localize_var.get()
            and not self._localize_blocked_by_cooldown
            and not self._tab_localize_disabled_show_all.get(self._active_tab)
            and (
                self._on_localize_entry is not None
                or self._on_check_tier1_entry is not None
                or self._tier1_cache is not None
            )
        ):
            self._on_localize_toggled()

    def _get_focus_order(self) -> list[tk.Misc]:
        widgets: list[tk.Misc] = [self.tab_buttons[tn] for tn in CHANNEL_TABS if tn in self.tab_buttons]
        widgets.extend(
            (
                self.select_all_btn,
                self.deselect_all_btn,
                self.localize_switch,
                self.show_all_cb,
                self.tree,
                self.first_page_btn,
                self.prev_page_btn,
                self.page_entry,
                self.next_page_btn,
                self.last_page_btn,
                self.cancel_btn,
                self.continue_btn,
            )
        )
        return widgets

    def _on_tree_arrow(self, delta: int) -> str:
        if self._tree_mouse_focus:
            self._tree_mouse_focus = False
            self._set_tree_ring_visible(True)
        valid = [iid for iid in self.tree.get_children() if iid in self._iid_to_entry]
        if not valid:
            return "break"
        try:
            cur = self.tree.focus()
        except Exception:
            cur = ""
        if cur in valid:
            idx = valid.index(cur)
            nxt = valid[max(0, min(len(valid) - 1, idx + delta))]
        else:
            nxt = valid[0] if delta >= 0 else valid[-1]
        try:
            self.tree.focus(nxt)
            self.tree.selection_set(nxt)
            self.tree.see(nxt)
        except Exception:
            pass
        return "break"

    def _on_dialog_return(self, _event=None) -> str | None:
        try:
            focused = self.focus_get()
        except Exception:
            focused = None
        if self._is_page_entry_widget(focused):
            return self._on_page_entry_commit()
        btn_owner = focused if isinstance(focused, ctk.CTkButton) else getattr(focused, "master", None)
        if isinstance(btn_owner, ctk.CTkButton) and btn_owner is not self.continue_btn:
            return None
        try:
            if str(self.continue_btn.cget("state")) != "disabled":
                self._confirm()
        except Exception:
            pass
        return "break"

    def show(self) -> str:
        try:
            self.tree.focus_set()
        except Exception:
            pass
        return super().show()

    @property
    def total_pages(self) -> int:
        return max(1, (len(self._entry_vars) + self._PAGE_SIZE - 1) // self._PAGE_SIZE)

    @property
    def current_page(self) -> int:
        return self._current_page

    @staticmethod
    def _entry_key(entry: PlaylistEntry) -> str:
        return (entry.url or entry.id or entry.title).strip()

    def _cancel_poll_timer(self) -> None:
        if self._poll_after_id is not None:
            try:
                self.after_cancel(self._poll_after_id)
            except Exception:
                pass
            self._poll_after_id = None

    def _ensure_poll_timer(self) -> None:
        if self._poll_after_id is None and not self._destroyed:
            try:
                if self.winfo_exists():
                    self._poll_after_id = self.after(15, self._poll_results)
            except Exception:
                pass

    def _poll_results(self) -> None:
        self._poll_after_id = None
        if self._destroyed:
            return
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return
        while True:
            try:
                item = self._result_queue.get_nowait()
            except queue.Empty:
                break
            kind = item[0]
            if kind == "load_all":
                _kind, gen, tab_name, target_url, meta, err = item
                if gen != self._load_gen:
                    continue
                self._set_controls_loading(False)
                if err is not None or meta is None:
                    self.show_all_var.set(False)
                    self.showing_first_lbl.configure(text=t("dialog.playlist_select.showing_first_50"))
                    continue
                self._tab_state[tab_name] = {
                    "url": target_url,
                    "entries": list(meta.entries),
                    "has_more": False,
                    "loaded_all": True,
                    "page": 0,
                }
                if self._active_tab == tab_name:
                    self._render_active_tab(list(meta.entries), has_more=False, page=0)
                    if (
                        self.localize_var.get()
                        and not self._tab_localize_disabled_show_all.get(tab_name)
                        and not self._tab_used_tier2.get(tab_name)
                        and self._on_check_tier1_entry is not None
                    ):
                        self._start_list_localization(tier1_only=True)
            elif kind == "switch_tab":
                _kind, gen, tab_name, payload, meta, err = item
                if gen != self._load_gen:
                    continue
                prev_tab, tab_url = payload
                self._set_controls_loading(False)
                if err is not None or meta is None:
                    self._active_tab = prev_tab
                    self._refresh_tab_buttons()
                    prev_state = self._tab_state.get(prev_tab)
                    if prev_state is not None:
                        self._render_active_tab(
                            list(prev_state["entries"]),
                            has_more=bool(prev_state.get("has_more")),
                            page=int(prev_state.get("page", 0)),
                        )
                    continue
                has_more = bool(
                    meta.has_more_entries
                    or (
                        meta.playlist_limit_applied is not None
                        and meta.playlist_limit_applied > 0
                        and len(meta.entries) >= meta.playlist_limit_applied
                    )
                )
                self._tab_state[tab_name] = {
                    "url": tab_url,
                    "entries": list(meta.entries),
                    "has_more": has_more,
                    "loaded_all": (not has_more) and meta.playlist_limit_applied is None,
                    "page": 0,
                }
                self._render_active_tab(list(meta.entries), has_more=has_more, page=0)
                self._refresh_localize_availability()
                if (
                    self.localize_var.get()
                    and not self._localize_blocked_by_cooldown
                    and not self._tab_localize_disabled_show_all.get(tab_name)
                    and (
                        self._on_localize_entry is not None
                        or self._on_check_tier1_entry is not None
                        or self._tier1_cache is not None
                    )
                ):
                    tier1_only = (
                        self._on_localize_entry is None
                        and self._on_translate_tier2_entry is None
                    )
                    self._start_list_localization(tier1_only=tier1_only)
                elif self._on_prefetch_tab_tier1 is not None and meta.entries:
                    self._start_tab_tier1_prefetch(list(meta.entries[:50]))
            elif kind == "localize_item":
                _kind, lgen, tab_name, key, new_title, tier_used = item
                if lgen != self._localize_gen:
                    continue
                if tier_used not in ("tier1", "original"):
                    self._tab_used_tier2[tab_name] = True
                self._localized_titles[key] = (new_title, tier_used)
                if tab_name == self._active_tab and self.localize_var.get():
                    self._apply_row_title(key, new_title)
            elif kind == "localize_progress":
                _kind, lgen, done_cnt, total_cnt = item
                if lgen != self._localize_gen or not self._localize_active:
                    continue
                self._set_localize_progress_label(done_cnt, total_cnt)
            elif kind == "localize_done":
                _kind, lgen, tab_name, any_localized, used_tier2, rate_limit_hhmm = item
                if lgen != self._localize_gen:
                    continue
                self._localize_active = False
                self._set_localize_progress_label(None, None)
                if used_tier2:
                    self._tab_used_tier2[tab_name] = True
                if rate_limit_hhmm and not any_localized:
                    self._localize_blocked_by_cooldown = True
                    self.localize_var.set(False)
                    self.localize_titles_enabled = False
                    self._set_localize_switch_ui(
                        enabled=False,
                        hint=format_tier2_cooldown_hint(fallback_hhmm=rate_limit_hhmm),
                    )
                    self._revert_visible_titles()
            elif kind == "cooldown_probe":
                _kind, lgen, tab_name, t1_found = item
                if lgen != self._localize_gen or tab_name != self._active_tab:
                    continue
                cd_active, _cd_hhmm, _exp_today = get_tier2_cooldown_details()
                if cd_active and not t1_found:
                    self._localize_blocked_by_cooldown = True
                    self.localize_var.set(False)
                    self.localize_titles_enabled = False
                    self._set_localize_switch_ui(
                        enabled=False,
                        hint=format_tier2_cooldown_hint(),
                    )
                    self._revert_visible_titles()
                else:
                    self._localize_blocked_by_cooldown = False
                    self._set_localize_switch_ui(
                        enabled=not self._tab_localize_disabled_show_all.get(tab_name, False),
                        hint="",
                    )
        if (self._loading_active or self._localize_active) and not self._destroyed:
            self._ensure_poll_timer()

    def _refresh_tab_buttons(self) -> None:
        for tab_name, btn in self.tab_buttons.items():
            active = tab_name == self._active_tab
            btn.configure(
                fg_color=THEME["accent"] if active else THEME["secondary"],
                hover_color=THEME["accent_hover"] if active else THEME["secondary_hover"],
                text_color=THEME["on_accent"] if active else THEME["on_secondary"],
                font=self._tab_font_active if active else self._tab_font_inactive,
            )

    def _set_controls_loading(self, loading: bool, status_text: str = "") -> None:
        self._loading_active = loading
        state = "disabled" if loading else "normal"
        try:
            self.select_all_btn.configure(state=state)
            self.deselect_all_btn.configure(state=state)
            self.show_all_cb.configure(state=state)
            sw_disabled = (
                loading
                or self._localize_blocked_by_cooldown
                or self._tab_localize_disabled_show_all.get(self._active_tab, False)
            )
            self.localize_switch.configure(state="disabled" if sw_disabled else "normal")
            for btn in self.tab_buttons.values():
                btn.configure(state=state)
            self.cancel_btn.configure(state="normal")
            if loading:
                self.first_page_btn.configure(state="disabled")
                self.prev_page_btn.configure(state="disabled")
                self.next_page_btn.configure(state="disabled")
                self.last_page_btn.configure(state="disabled")
                self.page_entry.configure(state="disabled")
                self.continue_btn.configure(
                    state="disabled",
                    fg_color=THEME["secondary"],
                    hover_color=THEME["secondary"],
                    text_color_disabled=THEME["text_muted"],
                )
                if status_text:
                    self.showing_first_lbl.configure(text=status_text)
                    self.pagination_bar.grid()
            else:
                self._refresh_page_nav()
                self._refresh_selection_state()
        except Exception:
            pass

    def _sync_selection_memory(self) -> None:
        for entry, var in self._entry_vars:
            key = self._entry_key(entry)
            checked = bool(var.get())
            self._known_choices_by_key[key] = checked
            if checked:
                self._selected_by_key[key] = entry
            else:
                self._selected_by_key.pop(key, None)

    def _open_journal(self) -> None:
        if getattr(self, "_used_tk_grab", False):
            try:
                self.grab_release()
            except Exception:
                pass
        if self._on_open_console is not None:
            self._on_open_console()

    @staticmethod
    def format_localize_progress_label(done: int | None = None, total: int | None = None) -> str:
        """Return localized switch label, optionally with a percentage ticker."""
        base = t("media.localize_titles_plural")
        if done is None or total is None or total <= 0:
            return base
        pct = max(0, min(100, int(round((done / total) * 100))))
        return f"{base} ({pct}%)"

    def _set_localize_progress_label(self, done: int | None = None, total: int | None = None) -> None:
        try:
            if self.winfo_exists():
                self.localize_switch.configure(text=self.format_localize_progress_label(done, total))
        except Exception:
            pass

    def _set_localize_switch_ui(self, *, enabled: bool, hint: str = "") -> None:
        try:
            self.localize_switch.configure(state="normal" if enabled else "disabled")
            if not enabled:
                self.localize_switch.configure(text=self.format_localize_progress_label(None, None))
            if hint:
                self.localize_hint_lbl.configure(text=hint)
                self.localize_hint_lbl.grid()
            else:
                self.localize_hint_lbl.configure(text="")
                self.localize_hint_lbl.grid_remove()
        except Exception:
            pass

    def get_displayed_row_title(self, key: str) -> str | None:
        iid = self._key_to_iid.get(key)
        if iid is None:
            return None
        try:
            if self.tree.exists(iid):
                return str(self.tree.set(iid, "title"))
        except Exception:
            pass
        return None

    def _apply_row_title(self, key: str, display_title: str) -> None:
        iid = self._key_to_iid.get(key)
        if iid is None:
            return
        item = self._iid_to_entry.get(iid)
        if item is None:
            return
        _entry, _choice_var, idx = item
        try:
            if self.tree.exists(iid):
                self.tree.set(iid, "title", f"{idx}. {display_title}")
        except Exception:
            pass

    def _revert_visible_titles(self) -> None:
        for key in list(self._key_to_iid.keys()):
            orig = self._original_titles.get(key, "")
            self._apply_row_title(key, orig)

    def _cancel_tab_prefetch(self) -> None:
        self._tab_prefetch_cancel.set()

    def _start_tab_tier1_prefetch(self, entries: list[PlaylistEntry]) -> None:
        if self._on_prefetch_tab_tier1 is None or not entries:
            return
        self._cancel_tab_prefetch()
        self._tab_prefetch_cancel = threading.Event()
        cancel_ev = self._tab_prefetch_cancel
        lang = get_language()
        runner = self._on_prefetch_tab_tier1
        threading.Thread(
            target=lambda: runner(entries[:50], lang, cancel_ev),
            name="tab-tier1-prefetch",
            daemon=True,
        ).start()

    def _refresh_localize_availability(self) -> None:
        tab_name = self._active_tab
        if self._tab_localize_disabled_show_all.get(tab_name, False):
            self.localize_var.set(False)
            self.localize_titles_enabled = False
            self._set_localize_switch_ui(enabled=False, hint="")
            return
        cd_active, _cd_hhmm, _exp_today = get_tier2_cooldown_details()
        if not cd_active:
            self._localize_blocked_by_cooldown = False
            self._set_localize_switch_ui(enabled=True, hint="")
            return
        lang = get_language()
        if self._tier1_cache is not None:
            non_locale_entries = [
                e for e, _v in self._entry_vars[:50]
                if not is_title_in_locale(self._original_titles.get(self._entry_key(e), e.title), lang)
            ]
            if not non_locale_entries:
                self._localize_blocked_by_cooldown = False
                self._set_localize_switch_ui(enabled=True, hint="")
                return
            statuses = [self._tier1_cache.get_status(e.url, lang) for e in non_locale_entries]
            if any(st == Tier1CacheStatus.HIT for st in statuses):
                self._localize_blocked_by_cooldown = False
                self._set_localize_switch_ui(enabled=True, hint="")
                return
            if all(st == Tier1CacheStatus.MISS for st in statuses):
                self._localize_blocked_by_cooldown = True
                self.localize_var.set(False)
                self.localize_titles_enabled = False
                self._set_localize_switch_ui(enabled=False, hint=format_tier2_cooldown_hint())
                return
        if self._on_check_tier1_entry is None:
            self._localize_blocked_by_cooldown = True
            self.localize_var.set(False)
            self.localize_titles_enabled = False
            self._set_localize_switch_ui(enabled=False, hint=format_tier2_cooldown_hint())
            return
        candidate = next(
            (e for e, _v in self._entry_vars if not is_title_in_locale(self._original_titles.get(self._entry_key(e), e.title), lang)),
            None,
        )
        if candidate is None:
            self._localize_blocked_by_cooldown = False
            self._set_localize_switch_ui(enabled=True, hint="")
            return
        self._localize_gen += 1
        lgen = self._localize_gen
        self._localize_active = True
        self._ensure_poll_timer()

        def probe() -> None:
            found = False
            try:
                t1_title, _t1_thumb = self._on_check_tier1_entry(candidate, lang)
                orig = self._original_titles.get(self._entry_key(candidate), candidate.title)
                found = bool(t1_title and t1_title.strip().casefold() != orig.strip().casefold())
            except Exception:
                found = False
            self._result_queue.put(("cooldown_probe", lgen, tab_name, found))

        threading.Thread(target=probe, daemon=True).start()

    def _start_list_localization(self, *, tier1_only: bool = False) -> None:
        if self._tab_localize_disabled_show_all.get(self._active_tab, False):
            return
        if (
            tier1_only
            and self._on_check_tier1_entry is None
            and self._tier1_cache is None
        ):
            return
        if (
            (not tier1_only)
            and self._on_localize_entry is None
            and self._on_translate_tier2_entry is None
            and self._tier1_cache is None
        ):
            return
        lang = get_language()
        tab_name = self._active_tab
        start = self._current_page * self._PAGE_SIZE
        end = min(len(self._entry_vars), start + self._PAGE_SIZE)
        entries_snapshot = [e for e, _v in self._entry_vars[start:end]]
        if not entries_snapshot:
            return

        # Instant batch pass on the Tk main thread: apply all cached results and Tier 1 HITs immediately.
        any_localized_sync = False
        used_tier2_sync = bool(self._tab_used_tier2.get(tab_name, False))
        tier1_sync_indices: list[int] = []
        clean_sync_indices: list[int] = []
        fallback_sync_indices: list[int] = []
        remaining: list[tuple[int, PlaylistEntry, bool]] = []
        for offset, entry in enumerate(entries_snapshot):
            entry_idx = start + offset + 1
            key = self._entry_key(entry)
            orig = self._original_titles.get(key, entry.title)
            if key in self._localized_titles:
                cached_title, cached_tier = self._localized_titles[key]
                if cached_title and not _titles_equivalent(cached_title, orig):
                    any_localized_sync = True
                    if cached_tier == "tier1":
                        tier1_sync_indices.append(entry_idx)
                    elif cached_tier in ("tier2_fallback", "tier3_fallback"):
                        used_tier2_sync = True
                        fallback_sync_indices.append(entry_idx)
                    elif cached_tier != "original":
                        used_tier2_sync = True
                        clean_sync_indices.append(entry_idx)
                    if self.localize_var.get():
                        self._apply_row_title(key, cached_title)
                continue
            if is_title_in_locale(orig, lang):
                continue
            t1_cached = self._tier1_cache.get(entry.url, lang) if self._tier1_cache is not None else None
            if t1_cached is not None:
                if (
                    t1_cached.status == Tier1CacheStatus.HIT
                    and t1_cached.title
                    and not _titles_equivalent(t1_cached.title, orig)
                ):
                    self._localized_titles[key] = (t1_cached.title, "tier1")
                    tier1_sync_indices.append(entry_idx)
                    any_localized_sync = True
                    if self.localize_var.get():
                        self._apply_row_title(key, t1_cached.title)
                    continue
                if t1_cached.status == Tier1CacheStatus.MISS:
                    if not tier1_only and (
                        self._on_translate_tier2_entry is not None
                        or self._on_localize_entry is not None
                    ):
                        remaining.append((entry_idx, entry, True))
                    continue
            if tier1_only:
                if self._on_check_tier1_entry is not None:
                    remaining.append((entry_idx, entry, False))
            elif self._on_localize_entry is not None:
                remaining.append((entry_idx, entry, False))

        if used_tier2_sync:
            self._tab_used_tier2[tab_name] = True

        self._localize_gen += 1
        self._localize_cancel.set()
        self._localize_cancel = threading.Event()
        cancel_ev = self._localize_cancel
        lgen = self._localize_gen
        if not remaining:
            self._localize_active = False
            if self._on_log is not None and (tier1_sync_indices or clean_sync_indices or fallback_sync_indices):
                self._on_log(
                    format_translation_summary(
                        tier1_indices=tier1_sync_indices,
                        clean_indices=clean_sync_indices,
                        fallback_indices=fallback_sync_indices,
                    )
                )
            return

        self._localize_active = True
        page_total = len(entries_snapshot)
        initial_done = page_total - len(remaining)
        self._set_localize_progress_label(initial_done, page_total)
        if self._on_log is not None:
            page_num = self._current_page + 1
            total_pages = max(1, self.total_pages)
            self._on_log("-" * 60)
            self._on_log(
                f"[translate] Page {page_num}/{total_pages} (#{start + 1}–#{end}) started"
            )
        self._ensure_poll_timer()

        def _invoke_loc(fn, entry_obj: PlaylistEntry, target_lang: str, idx: int):
            try:
                return fn(entry_obj, target_lang, cancel_ev, idx)
            except TypeError:
                try:
                    return fn(entry_obj, target_lang, cancel_ev)
                except TypeError:
                    return fn(entry_obj, target_lang)

        def work() -> None:
            any_localized = any_localized_sync
            used_tier2 = used_tier2_sync
            rate_limit_hhmm: str | None = None
            tier1_ids = list(tier1_sync_indices)
            clean_ids = list(clean_sync_indices)
            fallback_ids = list(fallback_sync_indices)
            failed_ids: list[int] = []
            skipped_ids: list[int] = []

            def _emit_summary() -> None:
                if self._on_log is None:
                    return
                if not (tier1_ids or clean_ids or fallback_ids or failed_ids or skipped_ids):
                    return
                self._on_log(
                    format_translation_summary(
                        tier1_indices=tier1_ids,
                        clean_indices=clean_ids,
                        fallback_indices=fallback_ids,
                        failed_indices=failed_ids,
                        skipped_indices=skipped_ids,
                    )
                )

            def _record_result(idx: int, tier_used: str, changed: bool) -> None:
                if not changed or tier_used == "original":
                    failed_ids.append(idx)
                elif tier_used == "tier1":
                    tier1_ids.append(idx)
                elif tier_used in ("tier2_fallback", "tier3_fallback"):
                    fallback_ids.append(idx)
                else:
                    clean_ids.append(idx)

            for pos, (entry_idx, entry, skip_tier1) in enumerate(remaining):
                if self._destroyed or lgen != self._localize_gen or cancel_ev.is_set():
                    skipped_ids.extend(r_idx for r_idx, _e, _s in remaining[pos:])
                    _emit_summary()
                    return
                key = self._entry_key(entry)
                orig = self._original_titles.get(key, entry.title)
                try:
                    if skip_tier1:
                        if self._on_translate_tier2_entry is not None:
                            res = _invoke_loc(self._on_translate_tier2_entry, entry, lang, entry_idx)
                        else:
                            res = _invoke_loc(self._on_localize_entry, entry, lang, entry_idx) if self._on_localize_entry is not None else None
                        if cancel_ev.is_set() or self._destroyed or lgen != self._localize_gen:
                            skipped_ids.extend(r_idx for r_idx, _e, _s in remaining[pos:])
                            _emit_summary()
                            return
                        if res is not None:
                            tier_used = str(res.tier_used or "original")
                            if tier_used not in ("tier1", "original"):
                                used_tier2 = True
                            changed = bool(res.title and res.title.strip().casefold() != orig.strip().casefold())
                            _record_result(entry_idx, tier_used, changed)
                            if changed:
                                any_localized = True
                                self._result_queue.put(("localize_item", lgen, tab_name, key, res.title, tier_used))
                            if res.rate_limited_until:
                                rate_limit_hhmm = res.rate_limited_until
                                skipped_ids.extend(r_idx for r_idx, _e, _s in remaining[pos + 1 :])
                                break
                        else:
                            failed_ids.append(entry_idx)
                    elif tier1_only:
                        if self._on_check_tier1_entry is None:
                            continue
                        t1_title, _t1_thumb = self._on_check_tier1_entry(entry, lang)
                        if cancel_ev.is_set() or self._destroyed or lgen != self._localize_gen:
                            skipped_ids.extend(r_idx for r_idx, _e, _s in remaining[pos:])
                            _emit_summary()
                            return
                        changed = bool(t1_title and t1_title.strip().casefold() != orig.strip().casefold())
                        if changed:
                            tier1_ids.append(entry_idx)
                            any_localized = True
                            self._result_queue.put(("localize_item", lgen, tab_name, key, t1_title, "tier1"))
                        else:
                            failed_ids.append(entry_idx)
                    else:
                        if self._on_localize_entry is None:
                            continue
                        res = _invoke_loc(self._on_localize_entry, entry, lang, entry_idx)
                        if cancel_ev.is_set() or self._destroyed or lgen != self._localize_gen:
                            skipped_ids.extend(r_idx for r_idx, _e, _s in remaining[pos:])
                            _emit_summary()
                            return
                        if res is not None:
                            tier_used = str(res.tier_used or "original")
                            if tier_used not in ("tier1", "original"):
                                used_tier2 = True
                            changed = bool(res.title and res.title.strip().casefold() != orig.strip().casefold())
                            _record_result(entry_idx, tier_used, changed)
                            if changed:
                                any_localized = True
                                self._result_queue.put(("localize_item", lgen, tab_name, key, res.title, tier_used))
                            if res.rate_limited_until:
                                rate_limit_hhmm = res.rate_limited_until
                                skipped_ids.extend(r_idx for r_idx, _e, _s in remaining[pos + 1 :])
                                break
                        else:
                            failed_ids.append(entry_idx)
                except Exception:
                    failed_ids.append(entry_idx)
                    continue
                finally:
                    if not (cancel_ev.is_set() or self._destroyed or lgen != self._localize_gen):
                        self._result_queue.put(("localize_progress", lgen, initial_done + pos + 1, page_total))
            _emit_summary()
            if cancel_ev.is_set() or self._destroyed or lgen != self._localize_gen:
                return
            self._result_queue.put(("localize_done", lgen, tab_name, any_localized, used_tier2, rate_limit_hhmm))

        threading.Thread(target=work, daemon=True).start()

    def _on_localize_toggled(self) -> None:
        tab_name = self._active_tab
        if self._tab_localize_disabled_show_all.get(tab_name, False) or self._localize_blocked_by_cooldown:
            self.localize_var.set(False)
            self.localize_titles_enabled = False
            return
        enabled = bool(self.localize_var.get())
        self.localize_titles_enabled = enabled
        if not enabled:
            self._localize_gen += 1
            self._localize_cancel.set()
            self._localize_active = False
            self._set_localize_progress_label(None, None)
            self._revert_visible_titles()
            return
        has_tier2 = (
            self._on_localize_entry is not None
            or self._on_translate_tier2_entry is not None
        )
        if has_tier2:
            self._start_list_localization(tier1_only=False)
        elif self._on_check_tier1_entry is not None or self._tier1_cache is not None:
            self._start_list_localization(tier1_only=True)

    def _clear_scroll_widgets(self) -> None:
        self._iid_to_entry.clear()
        self._key_to_iid.clear()
        try:
            children = self.tree.get_children()
            if children:
                self.tree.delete(*children)
        except Exception:
            pass

    def _sync_visible_checkmarks(self) -> None:
        for iid, (_entry, choice_var, _idx) in self._iid_to_entry.items():
            checked = choice_var.get()
            try:
                if self.tree.exists(iid):
                    self.tree.item(
                        iid,
                        image=self._img_checked if checked else self._img_unchecked,
                        tags=("checked",) if checked else ("unchecked",),
                    )
            except Exception:
                pass

    def _toggle_entry_by_iid(self, iid: str) -> None:
        item = self._iid_to_entry.get(iid)
        if item is None:
            return
        entry, choice_var, _idx = item
        new_checked = not choice_var.get()
        choice_var.set(new_checked)
        key = self._entry_key(entry)
        self._known_choices_by_key[key] = new_checked
        if new_checked:
            self._selected_by_key[key] = entry
        else:
            self._selected_by_key.pop(key, None)
        try:
            if self.tree.exists(iid):
                self.tree.item(
                    iid,
                    image=self._img_checked if new_checked else self._img_unchecked,
                    tags=("checked",) if new_checked else ("unchecked",),
                )
        except Exception:
            pass
        self._refresh_selection_state()

    def _set_tree_ring_visible(self, visible: bool) -> None:
        try:
            if visible:
                self.list_container.configure(border_width=2, border_color=FOCUS_RING_COLOR)
            else:
                self.list_container.configure(border_width=1, border_color=THEME["border"])
        except Exception:
            pass

    def _on_tree_focus_in(self, _event=None) -> None:
        self._set_tree_ring_visible(not self._tree_mouse_focus)

    def _on_tree_focus_out(self, _event=None) -> None:
        self._space_held = False
        self._tree_mouse_focus = False
        self._set_tree_ring_visible(False)

    def _on_tree_click(self, event) -> str | None:
        self._tree_mouse_focus = True
        self._set_tree_ring_visible(False)
        try:
            self.tree.focus_set()
        except Exception:
            pass
        try:
            iid = self.tree.identify_row(event.y)
        except Exception:
            iid = ""
        if iid and iid in self._iid_to_entry:
            try:
                self.tree.focus(iid)
                self.tree.selection_set(iid)
            except Exception:
                pass
            self._toggle_entry_by_iid(iid)
            return "break"
        return None

    def _on_tree_space(self, _event=None) -> str | None:
        if self._space_held:
            return "break"
        self._space_held = True
        if self._tree_mouse_focus:
            self._tree_mouse_focus = False
            self._set_tree_ring_visible(True)
        iid = ""
        try:
            iid = self.tree.focus()
            if not iid:
                sel = self.tree.selection()
                if sel:
                    iid = sel[0]
        except Exception:
            iid = ""
        if iid and iid in self._iid_to_entry:
            self._toggle_entry_by_iid(iid)
            return "break"
        return None

    def _on_tree_space_release(self, _event=None) -> None:
        self._space_held = False

    def _on_dialog_ctrl_key(self, event) -> str | None:
        if match_ctrl_letter(event, keycode=65, letters=("a", "cyrillic_ef"), require_shift=False):
            return self._on_dialog_ctrl_a(event)
        return None

    def _on_dialog_ctrl_a(self, event=None) -> str | None:
        serial = int(getattr(event, "serial", 0) or 0)
        if serial and serial == self._last_ctrl_a_serial:
            return "break"
        try:
            focused = self.focus_get()
        except Exception:
            focused = None
        if self._is_page_entry_widget(focused):
            try:
                self.page_entry.select_range(0, "end")
                self.page_entry.icursor("end")
            except Exception:
                pass
            return "break"
        if serial:
            self._last_ctrl_a_serial = serial
        if self._loading_active:
            return "break"
        if self._entry_vars and all(var.get() for _entry, var in self._entry_vars):
            self.deselect_all()
        else:
            self.select_all()
        return "break"

    def _is_page_entry_widget(self, widget) -> bool:
        if widget is None:
            return False
        entry_inner = getattr(self.page_entry, "_entry", None)
        if widget is self.page_entry or widget is entry_inner:
            return True
        try:
            return str(widget).startswith(str(self.page_entry) + ".")
        except Exception:
            return False

    def _sync_page_entry_text(self) -> None:
        self.page_entry_var.set(str(self._current_page + 1))

    def _on_dialog_click(self, event) -> None:
        clicked = getattr(event, "widget", None)
        if self._is_page_entry_widget(clicked):
            return
        try:
            focused = self.focus_get()
        except Exception:
            focused = None
        if self._is_page_entry_widget(focused):
            try:
                self.tree.focus_set()
            except Exception:
                pass

    def _on_dialog_escape(self, _event=None) -> str:
        try:
            focused = self.focus_get()
        except Exception:
            focused = None
        if self._is_page_entry_widget(focused):
            return self._on_page_entry_cancel()
        self._finish("cancel")
        return "break"

    def _on_page_entry_commit(self, _event=None) -> str:
        if self._loading_active or self.total_pages <= 1:
            self._sync_page_entry_text()
            return "break"
        raw = self.page_entry_var.get().strip()
        try:
            parsed = int(raw)
        except ValueError:
            self._committing_page_entry = True
            try:
                self._sync_page_entry_text()
                try:
                    self.tree.focus_set()
                except Exception:
                    pass
            finally:
                self._committing_page_entry = False
            return "break"
        clamped = max(1, min(parsed, self.total_pages))
        self._committing_page_entry = True
        try:
            self.go_to_page(clamped - 1)
            self._sync_page_entry_text()
            try:
                self.tree.focus_set()
            except Exception:
                pass
        finally:
            self._committing_page_entry = False
        return "break"

    def _on_page_entry_cancel(self, _event=None) -> str:
        self._committing_page_entry = True
        try:
            self._sync_page_entry_text()
            try:
                self.tree.focus_set()
            except Exception:
                pass
        finally:
            self._committing_page_entry = False
        return "break"

    def _on_page_entry_focus_out(self, _event=None) -> None:
        if not self._committing_page_entry:
            self._sync_page_entry_text()

    def _refresh_page_nav(self) -> None:
        total = len(self._entry_vars)
        if total <= self._PAGE_SIZE:
            self.page_entry_var.set("1")
            self.page_entry.configure(state="disabled")
            self.page_nav_bar.grid_remove()
            return
        pages = self.total_pages
        self._current_page = max(0, min(self._current_page, pages - 1))
        start = self._current_page * self._PAGE_SIZE
        end = min(total, start + self._PAGE_SIZE)
        self._sync_page_entry_text()
        self.page_suffix_lbl.configure(
            text=t(
                "dialog.playlist_select.page_suffix",
                pages=pages,
                start=start + 1,
                end=end,
                total=total,
            )
        )
        self.page_entry.configure(state="disabled" if self._loading_active else "normal")
        self.page_nav_bar.grid()
        prev_disabled = self._loading_active or self._current_page <= 0
        next_disabled = self._loading_active or self._current_page >= pages - 1
        prev_state = "disabled" if prev_disabled else "normal"
        next_state = "disabled" if next_disabled else "normal"
        self.first_page_btn.configure(state=prev_state)
        self.prev_page_btn.configure(state=prev_state)
        self.next_page_btn.configure(state=next_state)
        self.last_page_btn.configure(state=next_state)

    def _render_current_page(self) -> None:
        self._clear_scroll_widgets()
        try:
            self.tree.yview_moveto(0.0)
        except Exception:
            pass
        if not self._entry_vars:
            self.tree.insert(
                "",
                "end",
                iid="__empty__",
                text="",
                image="",
                values=(t("dialog.playlist_select.tab_empty"), ""),
                tags=("empty",),
            )
        else:
            pages = self.total_pages
            self._current_page = max(0, min(self._current_page, pages - 1))
            start = self._current_page * self._PAGE_SIZE
            end = min(len(self._entry_vars), start + self._PAGE_SIZE)
            for global_i in range(start, end):
                entry, choice_var = self._entry_vars[global_i]
                global_idx = global_i + 1
                key = self._entry_key(entry)
                display_title = self._original_titles.get(key, entry.title)
                if self.localize_var.get():
                    if key in self._localized_titles:
                        display_title = self._localized_titles[key][0]
                    elif self._tier1_cache is not None:
                        t1_cached = self._tier1_cache.get(entry.url, get_language())
                        if (
                            t1_cached is not None
                            and t1_cached.status == Tier1CacheStatus.HIT
                            and t1_cached.title
                            and not _titles_equivalent(t1_cached.title, display_title)
                        ):
                            self._localized_titles[key] = (t1_cached.title, "tier1")
                            display_title = t1_cached.title
                checked = choice_var.get()
                iid = f"row_{global_i}"
                self.tree.insert(
                    "",
                    "end",
                    iid=iid,
                    text="",
                    image=self._img_checked if checked else self._img_unchecked,
                    values=(f"{global_idx}. {display_title}", entry.duration_text or ""),
                    tags=("checked",) if checked else ("unchecked",),
                )
                self._iid_to_entry[iid] = (entry, choice_var, global_idx)
                self._key_to_iid[key] = iid
            first_iid = f"row_{start}"
            try:
                if self.tree.exists(first_iid):
                    self.tree.focus(first_iid)
                    self.tree.selection_set(first_iid)
            except Exception:
                pass
        self._refresh_page_nav()

    def go_to_page(self, page_idx: int) -> None:
        if self._loading_active:
            return
        target = max(0, min(int(page_idx), self.total_pages - 1))
        if target == self._current_page:
            return
        self._sync_selection_memory()
        self._current_page = target
        tab_state = self._tab_state.get(self._active_tab)
        if tab_state is not None:
            tab_state["page"] = target
        self._render_current_page()
        if (
            self.localize_var.get()
            and not self._localize_blocked_by_cooldown
            and not self._tab_localize_disabled_show_all.get(self._active_tab, False)
        ):
            tier1_only = (
                self._on_localize_entry is None
                and self._on_translate_tier2_entry is None
            )
            self._start_list_localization(tier1_only=tier1_only)

    def prev_page(self) -> None:
        self.go_to_page(self._current_page - 1)

    def next_page(self) -> None:
        self.go_to_page(self._current_page + 1)

    def _render_active_tab(self, entries: list[PlaylistEntry], *, has_more: bool, page: int = 0) -> None:
        self._clear_scroll_widgets()
        self._entry_vars = []
        for entry in entries:
            key = self._entry_key(entry)
            self._original_titles.setdefault(key, entry.title)
            checked = self._known_choices_by_key.get(key, self.default_select_all)
            self._known_choices_by_key[key] = checked
            if checked:
                self._selected_by_key[key] = entry
            else:
                self._selected_by_key.pop(key, None)
            self._entry_vars.append((entry, _EntryChoiceVar(checked)))

        self._current_page = max(0, min(int(page), self.total_pages - 1))
        tab_state = self._tab_state.get(self._active_tab)
        if tab_state is not None:
            tab_state["page"] = self._current_page

        if has_more:
            self.showing_first_lbl.configure(text=t("dialog.playlist_select.showing_first_50"))
            self.show_all_var.set(False)
            self.pagination_bar.grid()
        else:
            self.show_all_var.set(False)
            self.pagination_bar.grid_remove()

        self._render_current_page()
        self._refresh_tab_buttons()
        self._refresh_selection_state()

    def _on_single_entry_toggled(self, entry: PlaylistEntry, choice_var: _EntryChoiceVar) -> None:
        key = self._entry_key(entry)
        checked = bool(choice_var.get())
        self._known_choices_by_key[key] = checked
        if checked:
            self._selected_by_key[key] = entry
        else:
            self._selected_by_key.pop(key, None)
        self._refresh_selection_state()

    def _on_entry_toggled(self) -> None:
        self._sync_selection_memory()
        self._sync_visible_checkmarks()
        self._refresh_selection_state()

    def _on_show_all_toggled(self) -> None:
        if not self.show_all_var.get() or self._loading_active:
            return
        state = self._tab_state.get(self._active_tab)
        if not state or not state.get("has_more"):
            return
        loader = self._on_load_all
        tab_loader = self._on_fetch_tab
        if loader is None and tab_loader is None:
            self.show_all_var.set(False)
            return

        target_url = str(state.get("url") or self._playlist_meta.url)
        tab_name = self._active_tab
        # Do not lock/disable localization after Show all: list is paginated to 50 items per page,
        # so active localization safely translates only the visible page on demand.
        self._load_gen += 1
        gen = self._load_gen
        self._sync_selection_memory()
        self._set_controls_loading(True, t("dialog.playlist_select.loading_all"))
        self._ensure_poll_timer()

        def work() -> None:
            err: Exception | None = None
            meta: VideoMetadata | None = None
            try:
                if self._channel_base_url and tab_loader is not None:
                    meta = tab_loader(target_url, None)
                elif loader is not None:
                    meta = loader(target_url)
                elif tab_loader is not None:
                    meta = tab_loader(target_url, None)
            except Exception as exc:  # noqa: BLE001
                err = exc
            self._result_queue.put(("load_all", gen, tab_name, target_url, meta, err))

        threading.Thread(target=work, daemon=True).start()

    def switch_tab(self, tab_name: str) -> None:
        if self._loading_active or not self._channel_base_url or tab_name not in CHANNEL_TABS:
            return
        if tab_name == self._active_tab:
            return
        self._cancel_tab_prefetch()
        self._sync_selection_memory()
        prev_state = self._tab_state.get(self._active_tab)
        if prev_state is not None:
            prev_state["page"] = self._current_page
        cached = self._tab_state.get(tab_name)
        if cached is not None:
            self._active_tab = tab_name
            self._render_active_tab(
                list(cached["entries"]),
                has_more=bool(cached.get("has_more")),
                page=int(cached.get("page", 0)),
            )
            return
        if self._on_fetch_tab is None:
            return

        tab_url = build_channel_tab_url(self._channel_base_url, tab_name)
        self._load_gen += 1
        gen = self._load_gen
        prev_tab = self._active_tab
        self._active_tab = tab_name
        self._refresh_tab_buttons()
        self._set_controls_loading(True, t("dialog.playlist_select.loading_tab"))
        self._ensure_poll_timer()

        def work() -> None:
            err: Exception | None = None
            meta: VideoMetadata | None = None
            try:
                meta = self._on_fetch_tab(tab_url, 50)
            except Exception as exc:  # noqa: BLE001
                err = exc
            self._result_queue.put(("switch_tab", gen, tab_name, (prev_tab, tab_url), meta, err))

        threading.Thread(target=work, daemon=True).start()

    def get_selected_entries(self) -> list[PlaylistEntry]:
        self._sync_selection_memory()
        if self._channel_base_url:
            return list(self._selected_by_key.values())
        return [entry for entry, var in self._entry_vars if var.get()]

    def select_all(self) -> None:
        for _entry, var in self._entry_vars:
            var.set(True)
        self._sync_selection_memory()
        self._sync_visible_checkmarks()
        self._refresh_selection_state()

    def deselect_all(self) -> None:
        for _entry, var in self._entry_vars:
            var.set(False)
        self._sync_selection_memory()
        self._sync_visible_checkmarks()
        self._refresh_selection_state()

    def _refresh_selection_state(self) -> None:
        total = len(self._entry_vars)
        selected_tab = sum(1 for _entry, var in self._entry_vars if var.get())
        total_selected = len(self._selected_by_key) if self._channel_base_url else selected_tab
        self.selected_count_lbl.configure(
            text=t("dialog.playlist_select.selected_count", selected=selected_tab, total=total)
        )
        if total_selected > 0:
            self.continue_btn.configure(
                state="normal",
                fg_color=THEME["accent"],
                hover_color=THEME["accent_hover"],
                text_color=THEME["on_accent"],
            )
        else:
            self.continue_btn.configure(
                state="disabled",
                fg_color=THEME["secondary"],
                hover_color=THEME["secondary"],
                text_color_disabled=THEME["text_muted"],
            )

    def _confirm(self) -> None:
        chosen = self.get_selected_entries()
        if not chosen:
            return
        self.localize_titles_enabled = bool(self.localize_var.get())
        self.selected_entries = chosen
        self._finish("ok")

    def _finish(self, result: str) -> None:
        self._load_gen += 1
        self._localize_gen += 1
        self._localize_cancel.set()
        self._localize_active = False
        self._cancel_tab_prefetch()
        self._cancel_poll_timer()
        if self._loading_active and self._on_cancel_load is not None:
            self._loading_active = False
            try:
                self._on_cancel_load()
            except Exception:
                pass
        super()._finish(result)

    def destroy(self) -> None:
        self._load_gen += 1
        self._localize_gen += 1
        self._localize_cancel.set()
        self._localize_active = False
        self._cancel_tab_prefetch()
        self._cancel_poll_timer()
        if self._loading_active and self._on_cancel_load is not None:
            self._loading_active = False
            try:
                self._on_cancel_load()
            except Exception:
                pass
        self._iid_to_entry.clear()
        self._key_to_iid.clear()
        self._entry_vars.clear()
        super().destroy()
