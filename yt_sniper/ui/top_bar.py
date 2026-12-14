from __future__ import annotations

import shutil
import threading
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Callable

import customtkinter as ctk

from ..config import THEME, AppConfig
from ..engine import YTDLPEngine


class TopBar(ctk.CTkFrame):
    def __init__(
        self,
        master,
        config: AppConfig,
        engine: YTDLPEngine,
        ui_call: Callable[[Callable], None],
        on_log: Callable[[str], None],
        on_status_changed: Callable[[], None],
    ) -> None:
        super().__init__(master, fg_color=THEME["surface"], corner_radius=12,
                         border_width=1, border_color=THEME["border"])
        self.app_config = config
        self.engine = engine
        self.ui_call = ui_call
        self.on_log = on_log
        self.on_status_changed = on_status_changed

        self.columnconfigure(1, weight=1)
        brand = ctk.CTkFrame(self, fg_color="transparent")
        brand.grid(row=0, column=0, padx=(16, 12), pady=10, sticky="w")
        ctk.CTkLabel(brand, text="YT-SNIPER", font=ctk.CTkFont(size=20, weight="bold"),
                     text_color=THEME["accent"]).pack(anchor="w")
        ctk.CTkLabel(brand, text="yt-dlp + ffmpeg front-end", font=ctk.CTkFont(size=11),
                     text_color=THEME["text_muted"]).pack(anchor="w")

        badges = ctk.CTkFrame(self, fg_color="transparent")
        badges.grid(row=0, column=1, padx=6, pady=10, sticky="w")
        self.ytdlp_badge = self._badge(badges)
        self.ffmpeg_badge = self._badge(badges)
        self.cookies_badge = self._badge(badges)

        actions = ctk.CTkFrame(self, fg_color="transparent")
        actions.grid(row=0, column=2, padx=(6, 16), pady=10, sticky="e")
        self.cookies_btn = self._button(actions, "Select Cookies", self._select_cookies)
        self.reload_btn = self._button(actions, "Reload", self._reload)
        self.update_btn = self._button(actions, "Update yt-dlp", self._update_engine)

        self.refresh()

    # ----------------------------------------------------------------- widgets
    def _badge(self, parent) -> ctk.CTkLabel:
        lbl = ctk.CTkLabel(parent, text="", corner_radius=10, height=26,
                           font=ctk.CTkFont(size=12, weight="bold"), padx=10)
        lbl.pack(side="left", padx=4)
        return lbl

    def _button(self, parent, text, command) -> ctk.CTkButton:
        b = ctk.CTkButton(parent, text=text, command=command, width=104, height=30,
                          fg_color=THEME["secondary"], hover_color=THEME["secondary_hover"])
        b.pack(side="left", padx=4)
        return b

    @staticmethod
    def _set_badge(lbl: ctk.CTkLabel, text: str, ok: bool, warn: bool = False) -> None:
        color = THEME["success"] if ok else (THEME["warning"] if warn else THEME["error"])
        lbl.configure(text=text, fg_color=color, text_color="#06120D" if ok or warn else "#FFFFFF")

    # ------------------------------------------------------------------ status
    def refresh(self) -> None:
        env = self.app_config.check_environment()
        self._set_badge(self.ytdlp_badge, f"yt-dlp: {'Ready' if env.yt_dlp_ok else 'Missing'}", env.yt_dlp_ok)
        self._set_badge(self.ffmpeg_badge, f"ffmpeg: {'Ready' if env.ffmpeg_ok else 'Missing'}", env.ffmpeg_ok)
        self._set_badge(self.cookies_badge, f"Cookies: {'Auto-Fallback' if env.cookies_ok else 'Not Found'}",
                        env.cookies_ok, warn=not env.cookies_ok)
        self.on_status_changed()

    def _reload(self) -> None:
        self.app_config.reload_cookies()
        self.refresh()
        self.on_log("Environment reloaded.")

    def _select_cookies(self) -> None:
        path = filedialog.askopenfilename(
            title="Select cookies.txt", filetypes=[("Cookies", "*.txt"), ("All files", "*.*")])
        if not path:
            return
        src = Path(path)
        dest = self.app_config.default_cookies_path
        if messagebox.askyesno(
            "Import cookies",
            f"Copy this file to the app folder as cookies.txt?\n\n{dest}\n\n"
            "Choose 'No' to reference it from its current location instead.",
        ):
            try:
                if src.resolve() != dest.resolve():
                    shutil.copyfile(src, dest)
                self.app_config.set_cookies_path(dest)
            except OSError as e:
                messagebox.showerror("Copy failed", str(e))
                self.app_config.set_cookies_path(src)
        else:
            self.app_config.set_cookies_path(src)
        self.refresh()
        self.on_log(f"Using cookies: {self.app_config.cookies_path}")

    def _update_engine(self) -> None:
        self.update_btn.configure(state="disabled", text="Updating…")
        self.on_log("Running yt-dlp -U …")

        def work() -> None:
            ok, summary = self.engine.update_engine(lambda l: self.ui_call(lambda: self.on_log(l)))

            def done() -> None:
                self.update_btn.configure(state="normal", text="Update yt-dlp")
                self.on_log(("✔ " if ok else "✖ ") + summary)
                self.refresh()

            self.ui_call(done)

        threading.Thread(target=work, daemon=True).start()
