from __future__ import annotations

import re
import tkinter as tk
from typing import Callable

import customtkinter as ctk

from ..clipboard import ClipboardWatcher, extract_urls, get_clipboard_text
from ..config import THEME
from ..i18n import t


class UrlBar(ctk.CTkFrame):
    def __init__(
        self,
        master,
        on_fetch: Callable[[str], None],
        on_add_batch: Callable[[list[str]], None] | None = None,
    ) -> None:
        super().__init__(master, fg_color=THEME["surface"], corner_radius=12,
                         border_width=1, border_color=THEME["border"])
        self.on_fetch = on_fetch
        self.on_add_batch = on_add_batch
        self._queue_mode: bool = False
        self._is_fetching: bool = False
        self.watcher = ClipboardWatcher(self, self._on_clipboard_url)

        self.columnconfigure(0, weight=1)
        self.entry = ctk.CTkEntry(self, placeholder_text=t("url.placeholder"), height=38,
                                  fg_color=THEME["surface_alt"], border_color=THEME["border"])
        self.entry.grid(row=0, column=0, padx=(16, 8), pady=(14, 6), sticky="ew")
        self.entry.bind("<Return>", lambda _e: self.fetch())
        self.entry.bind("<KeyPress>", self._on_entry_key_press)
        self.entry.bind("<Control-KeyPress>", self._on_entry_ctrl_key)
        self.entry.bind("<<Paste>>", self._on_paste_event)
        self.entry.bind("<Button-3>", self._show_context_menu)
        if hasattr(self.entry, "_canvas"):
            self.entry._canvas.bind("<Button-3>", self._show_context_menu, add="+")

        self._context_menu = self._build_context_menu()

        self.fetch_btn = ctk.CTkButton(self, text=t("url.btn.fetch"), width=122, height=38,
                                       fg_color=THEME["secondary"], hover_color=THEME["secondary_hover"],
                                       command=self.fetch)
        self.fetch_btn.grid(row=0, column=1, padx=4, pady=(14, 6))
        self.paste_btn = ctk.CTkButton(self, text=t("url.btn.paste_fetch"), width=192, height=38,
                                       fg_color=THEME["accent"], hover_color=THEME["accent_hover"],
                                       font=ctk.CTkFont(weight="bold"), command=self.paste_and_fetch)
        self.paste_btn.grid(row=0, column=2, padx=(4, 16), pady=(14, 6))

        self.auto_switch = ctk.CTkSwitch(self, text=t("url.auto_clipboard"),
                                         progress_color=THEME["accent"], command=self._toggle_auto)
        self.auto_switch.grid(row=1, column=0, columnspan=3, padx=16, pady=(0, 12), sticky="w")

    def _refresh_action_labels(self) -> None:
        if self._queue_mode:
            self.fetch_btn.configure(text=t("url.btn.schedule"))
            self.paste_btn.configure(text=t("url.btn.paste_schedule"))
        else:
            self.fetch_btn.configure(text=t("url.btn.fetch"))
            self.paste_btn.configure(text=t("url.btn.paste_fetch"))

    def set_queue_mode(self, busy: bool) -> None:
        """Switch button labels between Fetch/Paste & Fetch and Schedule/Paste & Schedule."""
        new_mode = bool(busy)
        changed = new_mode != self._queue_mode
        self._queue_mode = new_mode
        self._refresh_action_labels()
        if changed:
            self._rebuild_context_menu()

    def _rebuild_context_menu(self) -> None:
        try:
            self._context_menu.destroy()
        except Exception:
            pass
        self._context_menu = self._build_context_menu()

    def apply_language(self) -> None:
        self._refresh_action_labels()
        self.auto_switch.configure(text=t("url.auto_clipboard"))

        was_placeholder = bool(getattr(self.entry, "_placeholder_text_active", False))
        new_ph = t("url.placeholder")
        if was_placeholder:
            self.entry.configure(placeholder_text=new_ph)
        else:
            self.entry._placeholder_text = new_ph

        self._rebuild_context_menu()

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
        paste_action_lbl = t("url.btn.paste_schedule" if self._queue_mode else "url.btn.paste_fetch")
        menu.add_command(label=t("url.menu.paste"), command=self._paste_into_entry)
        menu.add_command(label=paste_action_lbl, command=self.paste_and_fetch)
        menu.add_separator()
        menu.add_command(label=t("url.menu.copy"), command=lambda: self._copy_from_entry(fallback_all=True))
        menu.add_command(label=t("url.menu.clear"), command=self.clear)
        return menu

    def _show_context_menu(self, event) -> str:
        self.entry.focus_set()
        try:
            self._context_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._context_menu.grab_release()
        return "break"

    def _on_entry_key_press(self, event) -> None:
        if not getattr(self.entry, "_placeholder_text_active", False):
            return
        ch = getattr(event, "char", "") or ""
        if (ch and (ch.isprintable() or ch in ("\x08", "\x7f"))):
            if hasattr(self.entry, "_deactivate_placeholder"):
                try:
                    self.entry._deactivate_placeholder()
                except Exception:
                    pass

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
        clip = re.sub(r"[\r\n]+", " ", get_clipboard_text(self)).strip()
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
        self.clear()

    def clear(self, *, show_placeholder: bool = True) -> None:
        """Clear the URL entry cleanly and show a true placeholder immediately."""
        inner = getattr(self.entry, "_entry", None)
        if hasattr(self.entry, "_deactivate_placeholder"):
            try:
                self.entry._deactivate_placeholder()
            except Exception:
                pass
        if inner is not None:
            try:
                inner.delete(0, "end")
            except Exception:
                pass
        else:
            try:
                self.entry.delete(0, "end")
            except Exception:
                pass

        if show_placeholder and hasattr(self.entry, "_activate_placeholder"):
            try:
                if inner is not None and self.focus_get() == inner:
                    self.focus_set()
                self.entry._is_focused = False
                self.entry._activate_placeholder()
            except Exception:
                pass

    @property
    def is_fetching(self) -> bool:
        return self._is_fetching

    def set_busy(self, busy: bool) -> None:
        self._is_fetching = bool(busy)
        state = "disabled" if self._is_fetching else "normal"
        self.fetch_btn.configure(state=state)
        self.paste_btn.configure(state=state)

    def mark_urls_seen(self, urls: list[str] | None = None) -> None:
        self.watcher.mark_seen(urls)

    def _set_text(self, text: str) -> None:
        self.clear(show_placeholder=False)
        self.entry.insert(0, text)

    def fetch(self) -> None:
        if self._is_fetching:
            return
        text = self.entry.get().strip()
        if not text:
            return
        urls = extract_urls(text)
        if len(urls) >= 2 and self.on_add_batch is not None:
            self.on_add_batch(urls)
        elif len(urls) == 1:
            self.on_fetch(urls[0])
        else:
            self.on_fetch(text)

    def paste_and_fetch(self) -> None:
        if self._is_fetching:
            return
        clip = re.sub(r"[\r\n]+", " ", get_clipboard_text(self)).strip()
        if clip:
            urls = extract_urls(clip)
            if len(urls) >= 2 and self.on_add_batch is not None:
                self._set_text(" ".join(urls))
                self.on_add_batch(urls)
                return
            if len(urls) == 1:
                self._set_text(urls[0])
                self.on_fetch(urls[0])
                return
            self._set_text(clip)
        self.fetch()

    def add_to_queue(self) -> None:
        text = self.entry.get().strip()
        if not text:
            clip = re.sub(r"[\r\n]+", " ", get_clipboard_text(self)).strip()
            clip_urls = extract_urls(clip)
            if clip_urls:
                text = " ".join(clip_urls)
                self._set_text(text)
            elif clip:
                text = clip
                self._set_text(text)
        if not text:
            return
        urls = extract_urls(text) or [text]
        if self.on_add_batch is not None:
            self.on_add_batch(urls)

    def _toggle_auto(self) -> None:
        if self.auto_switch.get():
            self.watcher.start()
        else:
            self.watcher.stop()

    def _on_clipboard_url(self, url: str) -> None:
        if self._is_fetching:
            return
        self._set_text(url)
        self.on_fetch(url)

    def shutdown(self) -> None:
        self.watcher.stop()
