from __future__ import annotations

import os
import webbrowser
from typing import Callable

import customtkinter as ctk

from ..config import THEME, AppConfig, get_icon_path
from ..models import EnvironmentStatus, TranslatedError

DEPENDENCY_SPECS: dict[str, dict[str, str]] = {
    "yt-dlp": {
        "title": "Missing Dependency: yt-dlp (yt-dlp.exe)",
        "summary": "yt-dlp.exe is required to inspect video formats and download streams.",
        "button_text": "Open Official yt-dlp Releases",
        "url": "https://github.com/yt-dlp/yt-dlp/releases/latest",
        "file_mask": "yt-dlp.exe",
        "instructions": (
            "1. Click 'Open Official yt-dlp Releases' above.\n"
            "2. Download the file matching yt-dlp.exe.\n"
            "3. Place yt-dlp.exe directly into the YT-Sniper folder (next to YT-Sniper.exe).\n"
            "4. Click 'Reload & Check Again' below."
        ),
    },
    "ffmpeg": {
        "title": "Missing Dependency: FFmpeg & FFprobe",
        "summary": "Both ffmpeg.exe and ffprobe.exe are required to merge video, audio tracks, and subtitles.",
        "button_text": "Open Official FFmpeg Builds",
        "url": "https://github.com/BtbN/FFmpeg-Builds/releases/latest",
        "file_mask": "ffmpeg-master-latest-win64-gpl.zip",
        "instructions": (
            "1. Click 'Open Official FFmpeg Builds' above.\n"
            "2. Download ffmpeg-master-latest-win64-gpl.zip.\n"
            "3. Open the downloaded .zip archive and open its bin\\ subfolder.\n"
            "4. Extract BOTH ffmpeg.exe and ffprobe.exe into the YT-Sniper folder (next to YT-Sniper.exe).\n"
            "5. Click 'Reload & Check Again' below."
        ),
    },
    "aria2c": {
        "title": "Missing Accelerator: aria2 (aria2c.exe)",
        "summary": "aria2c.exe enables multi-connection acceleration for full-speed HTTPS downloads.",
        "button_text": "Open Official aria2 Releases",
        "url": "https://github.com/aria2/aria2/releases/latest",
        "file_mask": "aria2-*-win-64bit-build1.zip",
        "instructions": (
            "1. Click 'Open Official aria2 Releases' above.\n"
            "2. Download the archive matching aria2-*-win-64bit-build1.zip.\n"
            "3. Open the downloaded .zip archive and extract aria2c.exe into the YT-Sniper folder (next to YT-Sniper.exe).\n"
            "4. Click 'Reload & Check Again' below."
        ),
    },
}


class DarkModal(ctk.CTkToplevel):
    """Base dark-themed modal dialog centered over its parent window."""

    def __init__(self, master, title: str, width: int = 520, height: int = 240) -> None:
        super().__init__(master, fg_color=THEME["bg"])
        self.result: str = "cancel"
        self._modal_w = width
        self._modal_h = height
        self.title(title)
        self.resizable(False, False)
        self.transient(master)
        self.protocol("WM_DELETE_WINDOW", lambda: self._finish("cancel"))
        self.bind("<Escape>", lambda _e: self._finish("cancel"))

        icon_path = get_icon_path()
        if icon_path is not None:
            icon_str = str(icon_path)
            self._apply_icon(icon_str)
            self.after(250, lambda p=icon_str: self._apply_icon(p))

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
        try:
            self.update_idletasks()
            m = self.master
            if m is not None and m.winfo_exists():
                mx = m.winfo_rootx()
                my = m.winfo_rooty()
                mw = m.winfo_width() or self._modal_w
                mh = m.winfo_height() or self._modal_h
                x = max(0, mx + (mw - self._modal_w) // 2)
                y = max(0, my + (mh - self._modal_h) // 2)
            else:
                x = 120
                y = 120
            self.geometry(f"{self._modal_w}x{self._modal_h}+{x}+{y}")
        except Exception:
            self.geometry(f"{self._modal_w}x{self._modal_h}")

    def _finish(self, result: str) -> None:
        self.result = result
        try:
            self.grab_release()
        except Exception:
            pass
        self.destroy()

    def show(self) -> str:
        self._center_over_master()
        try:
            self.grab_set()
            self.focus_set()
        except Exception:
            pass
        self.wait_window(self)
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
        super().__init__(master, title=spec["title"], width=590, height=410)
        self.dep_key = dep_key
        self.app_config = app_config
        self.on_reload = on_reload

        ctk.CTkLabel(
            self.card,
            text=spec["title"],
            font=ctk.CTkFont(size=16, weight="bold"),
            text_color=THEME["text"],
            anchor="w",
        ).grid(row=0, column=0, sticky="ew", padx=18, pady=(16, 4))

        ctk.CTkLabel(
            self.card,
            text=spec["summary"],
            font=ctk.CTkFont(size=12),
            text_color=THEME["text_muted"],
            anchor="w",
            justify="left",
            wraplength=540,
        ).grid(row=1, column=0, sticky="ew", padx=18, pady=(0, 10))

        dl_row = ctk.CTkFrame(self.card, fg_color=THEME["surface_alt"], corner_radius=8)
        dl_row.grid(row=2, column=0, sticky="ew", padx=18, pady=(0, 10))
        dl_row.columnconfigure(1, weight=1)

        self.release_btn = ctk.CTkButton(
            dl_row,
            text=spec["button_text"],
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
            text=f"File: {spec['file_mask']}",
            font=ctk.CTkFont(family="Consolas", size=12, weight="bold"),
            text_color=THEME["info"],
            anchor="w",
        ).pack(padx=10, pady=6, anchor="w")

        ctk.CTkLabel(
            self.card,
            text=spec["instructions"],
            font=ctk.CTkFont(size=12),
            text_color=THEME["text"],
            anchor="w",
            justify="left",
            wraplength=540,
        ).grid(row=3, column=0, sticky="ew", padx=18, pady=(0, 8))

        ctk.CTkLabel(
            self.card,
            text=f"YT-Sniper folder: {app_config.base_dir}",
            font=ctk.CTkFont(family="Consolas", size=11),
            text_color=THEME["text_muted"],
            anchor="w",
            wraplength=540,
        ).grid(row=4, column=0, sticky="ew", padx=18, pady=(0, 6))

        self.feedback_lbl = ctk.CTkLabel(
            self.card,
            text="",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color=THEME["warning"],
            anchor="w",
        )
        self.feedback_lbl.grid(row=5, column=0, sticky="ew", padx=18, pady=(0, 8))

        self.card.rowconfigure(6, weight=1)
        btns = ctk.CTkFrame(self.card, fg_color="transparent")
        btns.grid(row=7, column=0, sticky="ew", padx=18, pady=(0, 16))

        self.open_folder_btn = ctk.CTkButton(
            btns,
            text="Open YT-Sniper Folder",
            height=34,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            command=self._open_folder,
        )
        self.open_folder_btn.pack(side="left", padx=(0, 6))

        self.reload_btn = ctk.CTkButton(
            btns,
            text="Reload & Check Again",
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
            text="Cancel",
            width=84,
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
            self.feedback_lbl.configure(text=f"Still missing: {', '.join(missing)}. Extract both into the YT-Sniper folder.")
        else:
            self.feedback_lbl.configure(text="Still not detected. Place the .exe into the YT-Sniper folder and try again.")


class AuthRequiredDialog(DarkModal):
    def __init__(self, master) -> None:
        super().__init__(master, title="Authentication Required", width=520, height=205)
        ctk.CTkLabel(
            self.card,
            text="Cookies Required",
            font=ctk.CTkFont(size=15, weight="bold"),
            text_color=THEME["warning"],
            anchor="w",
        ).grid(row=0, column=0, sticky="ew", padx=18, pady=(16, 6))

        ctk.CTkLabel(
            self.card,
            text=(
                "This video requires sign-in (Members-only / age-restricted) and cannot be "
                "downloaded without a valid cookies.txt file."
            ),
            font=ctk.CTkFont(size=13),
            text_color=THEME["text"],
            anchor="w",
            justify="left",
            wraplength=470,
        ).grid(row=1, column=0, sticky="ew", padx=18, pady=(0, 14))

        btns = ctk.CTkFrame(self.card, fg_color="transparent")
        btns.grid(row=2, column=0, sticky="ew", padx=18, pady=(0, 16))
        self.select_btn = ctk.CTkButton(
            btns,
            text="Select cookies.txt",
            height=34,
            fg_color=THEME["accent"],
            hover_color=THEME["accent_hover"],
            font=ctk.CTkFont(weight="bold"),
            command=lambda: self._finish("select_cookies"),
        )
        self.select_btn.pack(side="right")
        self.cancel_btn = ctk.CTkButton(
            btns,
            text="Cancel",
            width=100,
            height=34,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            command=lambda: self._finish("cancel"),
        )
        self.cancel_btn.pack(side="right", padx=(0, 8))


class ErrorDialog(DarkModal):
    def __init__(self, master, translated: TranslatedError) -> None:
        super().__init__(master, title="Download / Fetch Error", width=540, height=235)
        self._raw_log = translated.raw_log or translated.reason

        ctk.CTkLabel(
            self.card,
            text="Operation Failed",
            font=ctk.CTkFont(size=15, weight="bold"),
            text_color=THEME["error"],
            anchor="w",
        ).grid(row=0, column=0, sticky="ew", padx=18, pady=(16, 6))

        ctk.CTkLabel(
            self.card,
            text=f"Error: {translated.reason}",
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
            text="Copy Raw Log",
            height=34,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            command=self._copy_raw_log,
        )
        self.copy_btn.pack(side="left")

        self.ok_btn = ctk.CTkButton(
            btns,
            text="OK",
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
            self.copy_btn.configure(text="Copied!")
