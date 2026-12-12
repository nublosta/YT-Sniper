from __future__ import annotations

from typing import Callable

import customtkinter as ctk

from ..clipboard import ClipboardWatcher, extract_url, get_clipboard_text
from ..config import THEME


class UrlBar(ctk.CTkFrame):
    def __init__(self, master, on_fetch: Callable[[str], None]) -> None:
        super().__init__(master, fg_color=THEME["surface"], corner_radius=12,
                         border_width=1, border_color=THEME["border"])
        self.on_fetch = on_fetch
        self.watcher = ClipboardWatcher(self, self._on_clipboard_url)

        self.columnconfigure(0, weight=1)
        self.entry = ctk.CTkEntry(self, placeholder_text="Paste a YouTube URL…", height=38,
                                  fg_color=THEME["surface_alt"], border_color=THEME["border"])
        self.entry.grid(row=0, column=0, padx=(16, 8), pady=(14, 6), sticky="ew")
        self.entry.bind("<Return>", lambda _e: self.fetch())

        self.fetch_btn = ctk.CTkButton(self, text="Fetch", width=80, height=38,
                                       fg_color=THEME["secondary"], hover_color=THEME["secondary_hover"],
                                       command=self.fetch)
        self.fetch_btn.grid(row=0, column=1, padx=4, pady=(14, 6))
        self.paste_btn = ctk.CTkButton(self, text="Paste & Fetch", width=130, height=38,
                                       fg_color=THEME["accent"], hover_color=THEME["accent_hover"],
                                       font=ctk.CTkFont(weight="bold"), command=self.paste_and_fetch)
        self.paste_btn.grid(row=0, column=2, padx=(4, 16), pady=(14, 6))

        self.auto_switch = ctk.CTkSwitch(self, text="Auto-detect URL from Clipboard",
                                         progress_color=THEME["accent"], command=self._toggle_auto)
        self.auto_switch.grid(row=1, column=0, columnspan=3, padx=16, pady=(0, 12), sticky="w")

    def set_busy(self, busy: bool) -> None:
        state = "disabled" if busy else "normal"
        self.fetch_btn.configure(state=state)
        self.paste_btn.configure(state=state)

    def _set_text(self, text: str) -> None:
        self.entry.delete(0, "end")
        self.entry.insert(0, text)

    def fetch(self) -> None:
        text = self.entry.get().strip()
        if text:
            self.on_fetch(extract_url(text) or text)

    def paste_and_fetch(self) -> None:
        clip = get_clipboard_text(self).strip()
        if clip:
            self._set_text(extract_url(clip) or clip)
        self.fetch()

    def _toggle_auto(self) -> None:
        if self.auto_switch.get():
            self.watcher.start()
        else:
            self.watcher.stop()

    def _on_clipboard_url(self, url: str) -> None:
        self._set_text(url)
        self.on_fetch(url)

    def shutdown(self) -> None:
        self.watcher.stop()
