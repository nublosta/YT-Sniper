from __future__ import annotations

import tkinter as tk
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
        self.entry.bind("<Control-KeyPress>", self._on_entry_ctrl_key)
        self.entry.bind("<<Paste>>", self._on_paste_event)
        self.entry.bind("<Button-3>", self._show_context_menu)
        if hasattr(self.entry, "_canvas"):
            self.entry._canvas.bind("<Button-3>", self._show_context_menu, add="+")

        self._context_menu = self._build_context_menu()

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

    def _build_context_menu(self) -> tk.Menu:
        menu = tk.Menu(
            self,
            tearoff=0,
            bg=THEME["surface"],
            fg=THEME["text"],
            activebackground=THEME["accent"],
            activeforeground="#FFFFFF",
            bd=0,
            relief="flat",
        )
        menu.add_command(label="Paste", command=self._paste_into_entry)
        menu.add_command(label="Paste & Fetch", command=self.paste_and_fetch)
        menu.add_separator()
        menu.add_command(label="Copy", command=lambda: self._copy_from_entry(fallback_all=True))
        menu.add_command(label="Clear", command=self._clear_entry)
        return menu

    def _show_context_menu(self, event) -> str:
        self.entry.focus_set()
        try:
            self._context_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._context_menu.grab_release()
        return "break"

    def _on_entry_ctrl_key(self, event) -> str | None:
        code = getattr(event, "keycode", None)
        if code == 86:  # V - Paste
            return self._paste_into_entry()
        if code == 67:  # C - Copy
            return self._copy_from_entry()
        if code == 88:  # X - Cut
            return self._cut_from_entry()
        if code == 65:  # A - Select All
            return self._select_all_entry()
        return None

    def _on_paste_event(self, _event=None) -> str:
        return self._paste_into_entry()

    def _paste_into_entry(self) -> str:
        clip = get_clipboard_text(self).replace("\r", "").replace("\n", "")
        if not clip:
            return "break"
        self.entry.focus_set()
        if hasattr(self.entry, "_deactivate_placeholder"):
            self.entry._deactivate_placeholder()
        inner = self.entry._entry
        try:
            if inner.selection_present():
                inner.delete(tk.SEL_FIRST, tk.SEL_LAST)
        except tk.TclError:
            pass
        inner.insert(tk.INSERT, clip)
        return "break"

    def _copy_from_entry(self, fallback_all: bool = False) -> str:
        inner = self.entry._entry
        text = ""
        try:
            if inner.selection_present():
                text = inner.selection_get()
        except tk.TclError:
            text = ""
        if not text and fallback_all:
            text = self.entry.get()
        if text:
            self.clipboard_clear()
            self.clipboard_append(text)
        return "break"

    def _cut_from_entry(self) -> str:
        inner = self.entry._entry
        try:
            if inner.selection_present():
                text = inner.selection_get()
                self.clipboard_clear()
                self.clipboard_append(text)
                inner.delete(tk.SEL_FIRST, tk.SEL_LAST)
        except tk.TclError:
            pass
        return "break"

    def _select_all_entry(self) -> str:
        self.entry.focus_set()
        if hasattr(self.entry, "_deactivate_placeholder"):
            self.entry._deactivate_placeholder()
        inner = self.entry._entry
        inner.select_range(0, "end")
        inner.icursor("end")
        return "break"

    def _clear_entry(self) -> None:
        self.entry.delete(0, "end")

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
