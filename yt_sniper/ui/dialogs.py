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
import webbrowser
from typing import Callable

import customtkinter as ctk

from ..config import THEME, AppConfig, get_icon_path
from ..engine import YTDLPEngine
from ..i18n import t
from ..models import EnvironmentStatus, PlaylistEntry, ToolUpdateInfo, TranslatedError, VideoMetadata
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
        "winget_id": "Gyan.FFmpeg",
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
        try:
            self.grab_release()
        except Exception:
            pass
        super().destroy()

    def _finish(self, result: str) -> None:
        if self._finished:
            return
        self._finished = True
        self.result = result
        try:
            self.grab_release()
        except Exception:
            pass
        try:
            if self.winfo_exists():
                self.destroy()
        except Exception:
            pass

    def show(self) -> str:
        self._center_over_master()
        try:
            self.grab_set()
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
            try:
                self.grab_release()
            except Exception:
                pass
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
            command=self._open_folder,
        )
        self.open_folder_btn.pack(side="left", padx=(0, 6))

        self.reload_btn = ctk.CTkButton(
            btns,
            text=t("dialog.dep.btn_reload"),
            height=34,
            fg_color=THEME["success"],
            hover_color="#059669",
            text_color="#06120D",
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
        try:
            if hasattr(ctypes, "windll"):
                hwnd = ctypes.windll.user32.GetParent(self.winfo_id()) or self.winfo_id()
                val = ctypes.c_int(1)
                for attr in (20, 19):
                    if ctypes.windll.dwmapi.DwmSetWindowAttribute(
                        hwnd, attr, ctypes.byref(val), ctypes.sizeof(val)
                    ) == 0:
                        break
        except Exception:
            pass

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
            self.grab_set()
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
            try:
                self.grab_release()
            except Exception:
                pass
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
            text_color="#FFFFFF",
            command=lambda: self._finish("cancel"),
        )
        self.cancel_btn.pack(side="left")

        self.auto_btn = ctk.CTkButton(
            btns,
            text=t("dialog.install.btn_auto"),
            height=34,
            fg_color=THEME["accent"],
            hover_color=THEME["accent_hover"],
            text_color="#FFFFFF",
            text_color_disabled=THEME["text_muted"],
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
            text_color="#FFFFFF",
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
            text_color="#FFFFFF",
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
            text_color="#FFFFFF",
            command=lambda: self._finish("close"),
        )
        self.close_btn.pack(side="right", padx=(0, 8))


class ErrorDialog(DarkModal):
    def __init__(self, master, translated: TranslatedError) -> None:
        super().__init__(master, title=t("dialog.err.title"), width=540, height=240)
        self._raw_log = translated.raw_log or translated.reason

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
    ) -> None:
        super().__init__(master, title=t("dialog.tools.title"), width=505, height=550)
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

        ctk.CTkLabel(
            self.card,
            text=t("dialog.tools.title"),
            font=ctk.CTkFont(size=17, weight="bold"),
            text_color=THEME["text"],
            anchor="w",
        ).grid(row=0, column=0, sticky="ew", padx=18, pady=(14, 2))

        self.subtitle_lbl = ctk.CTkLabel(
            self.card,
            text="",
            font=ctk.CTkFont(size=12),
            text_color=THEME["text_muted"],
            anchor="w",
            justify="left",
            wraplength=440,
        )
        self.subtitle_lbl.grid(row=1, column=0, sticky="ew", padx=18, pady=(0, 10))

        # Section 1: Tools & Runtime
        tools_card = ctk.CTkFrame(self.card, fg_color=THEME["surface_alt"], corner_radius=10)
        tools_card.grid(row=2, column=0, sticky="ew", padx=18, pady=(0, 10))
        tools_card.columnconfigure(0, minsize=130, weight=0)
        tools_card.columnconfigure(1, minsize=116, weight=0)
        tools_card.columnconfigure(2, weight=1)

        ctk.CTkLabel(
            tools_card,
            text=t("dialog.tools.section_tools"),
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=THEME["text"],
            anchor="w",
        ).grid(row=0, column=0, columnspan=3, sticky="ew", padx=12, pady=(10, 6))

        self._tool_widgets: dict[str, tuple[ctk.CTkLabel, ctk.CTkButton | None]] = {}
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
            name_cell.grid(row=idx, column=0, padx=(12, 6), pady=5, sticky="w")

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
            pill.grid(row=idx, column=1, padx=(4, 8), pady=5, sticky="w")

            guide_btn: ctk.CTkButton | None = None
            if has_guide:
                guide_btn = ctk.CTkButton(
                    tools_card,
                    text=t("dialog.tools.btn_install"),
                    height=24,
                    width=104,
                    fg_color=THEME["secondary"],
                    hover_color=THEME["secondary_hover"],
                    font=ctk.CTkFont(size=11),
                    command=lambda k=key: self._open_install(k),
                )
                guide_btn.grid(row=idx, column=2, padx=(6, 12), pady=5, sticky="")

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
            auto_btn.grid(row=idx, column=2, padx=(6, 12), pady=5, sticky="")
            auto_btn.grid_remove()
            self._auto_update_buttons[key] = auto_btn
            self._tool_widgets[key] = (pill, guide_btn)

        ctk.CTkFrame(tools_card, fg_color="transparent", width=1, height=4).grid(row=5, column=0)

        # Section 2: Cookies
        cookies_card = ctk.CTkFrame(self.card, fg_color=THEME["surface_alt"], corner_radius=10)
        cookies_card.grid(row=3, column=0, sticky="ew", padx=18, pady=(0, 10))
        cookies_card.columnconfigure(0, weight=1)

        c_top = ctk.CTkFrame(cookies_card, fg_color="transparent")
        c_top.grid(row=0, column=0, sticky="ew", padx=12, pady=(10, 4))
        c_top.columnconfigure(1, weight=1)
        ctk.CTkLabel(
            c_top,
            text=t("dialog.tools.section_cookies"),
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=THEME["text"],
            anchor="w",
        ).grid(row=0, column=0, sticky="w")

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
        self.cookies_path_lbl.grid(row=1, column=0, sticky="ew", padx=12, pady=(2, 8))

        c_btns = ctk.CTkFrame(cookies_card, fg_color="transparent")
        c_btns.grid(row=2, column=0, sticky="ew", padx=12, pady=(0, 10))
        self.select_cookies_btn = ctk.CTkButton(
            c_btns,
            text=t("top.btn.select_cookies"),
            height=30,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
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
            command=self._clear_cookies,
        )
        self.clear_cookies_btn.pack(side="left")

        self.feedback_lbl = ctk.CTkLabel(
            self.card,
            text="",
            font=ctk.CTkFont(size=11),
            text_color=THEME["text_muted"],
            anchor="w",
            wraplength=440,
        )
        self.feedback_lbl.grid(row=4, column=0, sticky="ew", padx=18, pady=(0, 6))

        self.card.rowconfigure(5, weight=1)
        footer = ctk.CTkFrame(self.card, fg_color="transparent")
        footer.grid(row=6, column=0, sticky="ew", padx=18, pady=(0, 16))

        self.refresh_btn = ctk.CTkButton(
            footer,
            text=t("dialog.tools.btn_refresh"),
            height=34,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            command=self._refresh_clicked,
        )
        self.refresh_btn.pack(side="left", padx=(0, 6))

        self.update_btn = ctk.CTkButton(
            footer,
            text=t("top.btn.update"),
            height=34,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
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
            font=ctk.CTkFont(weight="bold"),
            command=lambda: self._finish("close"),
        )
        self.close_btn.pack(side="right")

        self._set_checking_state()
        self.update_idletasks()

    @staticmethod
    def _style_pill(pill: ctk.CTkLabel, text: str, bg_color: str, dark_fg: bool) -> None:
        pill.configure(text=text, fg_color=bg_color, text_color="#06120D" if dark_fg else "#FFFFFF")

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
                text_color="#FFFFFF",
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
        self.start_async_refresh()
        return "open"

    def _apply_dark_titlebar(self) -> None:
        try:
            if hasattr(ctypes, "windll"):
                hwnd = ctypes.windll.user32.GetParent(self.winfo_id()) or self.winfo_id()
                val = ctypes.c_int(1)
                for attr in (20, 19):
                    if ctypes.windll.dwmapi.DwmSetWindowAttribute(
                        hwnd, attr, ctypes.byref(val), ctypes.sizeof(val)
                    ) == 0:
                        break
        except Exception:
            pass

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


class PlaylistModeDialog(_RevealDarkModal):
    """Step 1 modal asking whether to configure a playlist in batch or individual mode."""

    def __init__(self, master, playlist_meta: VideoMetadata) -> None:
        self._allow_batch = bool(playlist_meta.is_show or playlist_meta.playlist_kind == "show")
        self._batch_tooltip: _HoverTooltip | None = None
        super().__init__(
            master,
            title=t("dialog.playlist_mode.title"),
            width=540,
            height=215 if self._allow_batch else 245,
        )

        self.message_lbl = ctk.CTkLabel(
            self.card,
            text=t("dialog.playlist_mode.message"),
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color=THEME["text"],
            anchor="w",
            justify="left",
            wraplength=490,
        )
        self.message_lbl.grid(row=0, column=0, sticky="ew", padx=18, pady=(16, 6))

        count = playlist_meta.entry_count or len(playlist_meta.entries)
        self.summary_lbl = ctk.CTkLabel(
            self.card,
            text=t("dialog.playlist_mode.summary", title=playlist_meta.title, count=count),
            font=ctk.CTkFont(size=12),
            text_color=THEME["text_muted"],
            anchor="w",
            justify="left",
            wraplength=490,
        )
        self.summary_lbl.grid(row=1, column=0, sticky="ew", padx=18, pady=(0, 6 if not self._allow_batch else 14))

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
        if self._allow_batch:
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
            text_color="#FFFFFF",
            command=lambda: self._finish("cancel"),
        )
        self.cancel_btn.pack(side="left")

        if self._allow_batch:
            self.batch_btn = ctk.CTkButton(
                btns,
                text=t("dialog.playlist_mode.btn_batch"),
                height=34,
                fg_color=THEME["accent"],
                hover_color=THEME["accent_hover"],
                text_color="#FFFFFF",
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
                text_color="#FFFFFF",
                command=lambda: self._finish("individual"),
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
                text_color="#FFFFFF",
                text_color_disabled=THEME["text_muted"],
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
                text_color="#FFFFFF",
                font=ctk.CTkFont(weight="bold"),
                command=lambda: self._finish("individual"),
            )
            self.individual_btn.pack(side="right", padx=(0, 8))

    def _choose_batch(self) -> None:
        if not self._allow_batch:
            return
        self._finish("batch")

    def destroy(self) -> None:
        if self._batch_tooltip is not None:
            self._batch_tooltip.hide()
        super().destroy()


class PlaylistSelectDialog(_RevealDarkModal):
    """Step 2 scrollable modal allowing the user to pick which playlist videos to include."""

    def __init__(self, master, playlist_meta: VideoMetadata, mode: str = "batch") -> None:
        super().__init__(master, title=t("dialog.playlist_select.title"), width=620, height=520)
        self.mode = mode
        self.selected_entries: list[PlaylistEntry] = []
        self._entry_vars: list[tuple[PlaylistEntry, tk.BooleanVar]] = []

        self.title_lbl = ctk.CTkLabel(
            self.card,
            text=playlist_meta.title,
            font=ctk.CTkFont(size=15, weight="bold"),
            text_color=THEME["text"],
            anchor="w",
            justify="left",
            wraplength=560,
        )
        self.title_lbl.grid(row=0, column=0, sticky="ew", padx=18, pady=(14, 8))

        toolbar = ctk.CTkFrame(self.card, fg_color="transparent")
        toolbar.grid(row=1, column=0, sticky="ew", padx=18, pady=(0, 8))
        toolbar.columnconfigure(2, weight=1)

        self.select_all_btn = ctk.CTkButton(
            toolbar,
            text=t("dialog.playlist_select.btn_select_all"),
            height=28,
            width=110,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            font=ctk.CTkFont(size=12),
            command=self.select_all,
        )
        self.select_all_btn.grid(row=0, column=0, padx=(0, 6))

        self.deselect_all_btn = ctk.CTkButton(
            toolbar,
            text=t("dialog.playlist_select.btn_deselect_all"),
            height=28,
            width=110,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            font=ctk.CTkFont(size=12),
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

        self.card.rowconfigure(2, weight=1)
        scroll = ctk.CTkScrollableFrame(self.card, fg_color=THEME["surface_alt"], corner_radius=8)
        scroll.grid(row=2, column=0, sticky="nsew", padx=18, pady=(0, 12))
        scroll.columnconfigure(0, weight=1)

        for idx, entry in enumerate(playlist_meta.entries, start=1):
            var = tk.BooleanVar(value=True)
            row = ctk.CTkFrame(scroll, fg_color="transparent")
            row.grid(row=idx - 1, column=0, sticky="ew", padx=6, pady=3)
            row.columnconfigure(0, weight=1)

            cb = ctk.CTkCheckBox(
                row,
                text=f"{idx}. {entry.title}",
                variable=var,
                fg_color=THEME["accent"],
                hover_color=THEME["accent_hover"],
                command=self._refresh_selection_state,
            )
            cb.grid(row=0, column=0, sticky="w", padx=(2, 8))

            if entry.duration_text:
                ctk.CTkLabel(
                    row,
                    text=entry.duration_text,
                    font=ctk.CTkFont(family="Consolas", size=11),
                    text_color=THEME["text_muted"],
                    anchor="e",
                ).grid(row=0, column=1, sticky="e", padx=(4, 4))

            self._entry_vars.append((entry, var))

        footer = ctk.CTkFrame(self.card, fg_color="transparent")
        footer.grid(row=3, column=0, sticky="ew", padx=18, pady=(0, 16))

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

        self._refresh_selection_state()

    def get_selected_entries(self) -> list[PlaylistEntry]:
        return [entry for entry, var in self._entry_vars if var.get()]

    def select_all(self) -> None:
        for _entry, var in self._entry_vars:
            var.set(True)
        self._refresh_selection_state()

    def deselect_all(self) -> None:
        for _entry, var in self._entry_vars:
            var.set(False)
        self._refresh_selection_state()

    def _refresh_selection_state(self) -> None:
        total = len(self._entry_vars)
        selected = sum(1 for _entry, var in self._entry_vars if var.get())
        self.selected_count_lbl.configure(
            text=t("dialog.playlist_select.selected_count", selected=selected, total=total)
        )
        if selected > 0:
            self.continue_btn.configure(
                state="normal",
                fg_color=THEME["accent"],
                hover_color=THEME["accent_hover"],
                text_color="#FFFFFF",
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
        self.selected_entries = chosen
        self._finish("ok")
