from __future__ import annotations

import re
import tkinter as tk
from typing import Callable

import customtkinter as ctk

from ..clipboard import (
    ClipboardWatcher,
    classify_youtube_url,
    get_clipboard_text,
    get_latest_url_from_clipboard_history,
    parse_valid_url_input,
)


def _has_channel_playlists_url(urls: list[str]) -> bool:
    return any(classify_youtube_url(u) == "channel_playlists" for u in urls)
from ..config import (
    AppConfig,
    DEFAULT_CLIPBOARD_HISTORY_DEPTH,
    THEME,
    clamp_clipboard_history_depth,
)
from ..i18n import t
from .top_bar import _HoverTooltip


class UrlBar(ctk.CTkFrame):
    def __init__(
        self,
        master,
        on_fetch: Callable[[str], None],
        on_add_batch: Callable[[list[str]], None] | None = None,
        app_config: AppConfig | None = None,
    ) -> None:
        super().__init__(master, fg_color=THEME["surface"], corner_radius=12,
                         border_width=1, border_color=THEME["border"])
        self.on_fetch = on_fetch
        self.on_add_batch = on_add_batch
        self.app_config = app_config
        self._queue_mode: bool = False
        self._is_fetching: bool = False
        self._busy_source: str | None = None
        self._validation_error_key: str = ""
        self._validation_after_id: str | None = None
        self.watcher = ClipboardWatcher(self, self._on_clipboard_url)

        self.columnconfigure(0, weight=1)
        self.entry = ctk.CTkEntry(self, placeholder_text=t("url.placeholder"), height=38,
                                  fg_color=THEME["surface_alt"], border_color=THEME["border"])
        self.entry.grid(row=0, column=0, padx=(16, 8), pady=(14, 6), sticky="ew")
        self.entry.bind("<Return>", self._on_entry_return)
        self.entry.bind("<KP_Enter>", self._on_entry_return)
        self.entry.bind("<KeyPress>", self._on_entry_key_press)
        self.entry.bind("<Control-KeyPress>", self._on_entry_ctrl_key)
        self.entry.bind("<<Paste>>", self._on_paste_event)
        self.entry.bind("<Button-3>", self._show_context_menu)
        if hasattr(self.entry, "_canvas"):
            self.entry._canvas.bind("<Button-3>", self._show_context_menu, add="+")

        self._context_menu = self._build_context_menu()

        self.fetch_btn = ctk.CTkButton(self, text=t("url.btn.fetch"), width=122, height=38,
                                       fg_color=THEME["secondary"], hover_color=THEME["secondary_hover"],
                                       text_color=THEME["on_secondary"], text_color_disabled=THEME["disabled_text"],
                                       command=self.fetch)
        self.fetch_btn.grid(row=0, column=1, padx=4, pady=(14, 6))
        self.paste_btn = ctk.CTkButton(self, text=t("url.btn.paste_fetch"), width=192, height=38,
                                       fg_color=THEME["accent"], hover_color=THEME["accent_hover"],
                                       text_color=THEME["on_accent"], text_color_disabled=THEME["disabled_text"],
                                       font=ctk.CTkFont(weight="bold"), command=self.paste_and_fetch)
        self.paste_btn.grid(row=0, column=2, padx=(4, 16), pady=(14, 6))
        self._fetch_tooltip = _HoverTooltip(self.fetch_btn)
        self._fetch_tooltip.set_text("Enter")
        self._paste_tooltip = _HoverTooltip(self.paste_btn)
        self._paste_tooltip.set_text("Ctrl+Shift+V")

        self.auto_switch = ctk.CTkSwitch(self, text=t("url.auto_clipboard"),
                                         progress_color=THEME["accent"], command=self._toggle_auto)
        self.auto_switch.grid(row=1, column=0, padx=16, pady=(0, 12), sticky="w")
        self.validation_lbl = ctk.CTkLabel(
            self, text="", text_color=THEME["error"], font=ctk.CTkFont(size=12), anchor="e"
        )
        self.validation_lbl.grid(row=1, column=1, columnspan=2, padx=(8, 16), pady=(0, 12), sticky="e")

    def _refresh_action_labels(self) -> None:
        if self._queue_mode:
            fetch_text = t("url.btn.schedule")
            paste_text = t("url.btn.paste_schedule")
        else:
            fetch_text = t("url.btn.fetch")
            paste_text = t("url.btn.paste_fetch")
        if self._is_fetching:
            if self._busy_source == "fetch":
                fetch_text = t("url.btn.searching")
            elif self._busy_source == "paste":
                paste_text = t("url.btn.searching")
        self.fetch_btn.configure(text=fetch_text)
        self.paste_btn.configure(text=paste_text)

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

        if self._validation_error_key:
            self.validation_lbl.configure(text=t(self._validation_error_key))
        self._fetch_tooltip.set_text("Enter")
        self._paste_tooltip.set_text("Ctrl+Shift+V")
        self._rebuild_context_menu()

    def apply_theme(self) -> None:
        self.configure(fg_color=THEME["surface"], border_color=THEME["border"])
        self.entry.configure(
            fg_color=THEME["surface_alt"],
            border_color=THEME["border"],
            text_color=THEME["text"],
            placeholder_text_color=THEME["text_muted"],
        )
        if self._is_fetching:
            self.fetch_btn.configure(
                fg_color=THEME["secondary"],
                hover_color=THEME["secondary"],
                text_color=THEME["on_secondary"],
                text_color_disabled=THEME["disabled_text"],
            )
            self.paste_btn.configure(
                fg_color=THEME["secondary"],
                hover_color=THEME["secondary"],
                text_color=THEME["on_secondary"],
                text_color_disabled=THEME["disabled_text"],
            )
        else:
            self.fetch_btn.configure(
                fg_color=THEME["secondary"],
                hover_color=THEME["secondary_hover"],
                text_color=THEME["on_secondary"],
                text_color_disabled=THEME["disabled_text"],
            )
            self.paste_btn.configure(
                fg_color=THEME["accent"],
                hover_color=THEME["accent_hover"],
                text_color=THEME["on_accent"],
                text_color_disabled=THEME["disabled_text"],
            )
        self.auto_switch.configure(text_color=THEME["text"], progress_color=THEME["accent"])
        self.validation_lbl.configure(text_color=THEME["error"])
        self._rebuild_context_menu()

    def _build_context_menu(self) -> tk.Menu:
        menu = tk.Menu(
            self,
            tearoff=0,
            bg=THEME["surface"],
            fg=THEME["text"],
            activebackground=THEME["accent"],
            activeforeground=THEME["on_accent"],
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

    def _show_validation_error(self, key: str = "url.invalid_input") -> None:
        if self._validation_after_id is not None:
            try:
                self.after_cancel(self._validation_after_id)
            except Exception:
                pass
            self._validation_after_id = None
        self._validation_error_key = key
        try:
            self.validation_lbl.configure(text=t(key))
            self.entry.configure(border_color=THEME["error"])
            self._validation_after_id = self.after(3500, self._clear_validation_error)
        except Exception:
            pass

    def _clear_validation_error(self) -> None:
        if self._validation_after_id is not None:
            try:
                self.after_cancel(self._validation_after_id)
            except Exception:
                pass
            self._validation_after_id = None
        self._validation_error_key = ""
        try:
            if self.winfo_exists():
                self.validation_lbl.configure(text="")
                self.entry.configure(border_color=THEME["border"])
        except Exception:
            pass

    def _on_entry_return(self, event=None) -> str | None:
        state = int(getattr(event, "state", 0) or 0)
        if state & 0x4:  # Control held -> let global Ctrl+Enter handle Download
            return None
        self.fetch()
        return "break"

    def _on_entry_key_press(self, event) -> None:
        ch = getattr(event, "char", "") or ""
        if ch and (ch.isprintable() or ch in ("\x08", "\x7f")):
            if self._validation_error_key:
                self._clear_validation_error()
            if getattr(self.entry, "_placeholder_text_active", False):
                if hasattr(self.entry, "_deactivate_placeholder"):
                    try:
                        self.entry._deactivate_placeholder()
                    except Exception:
                        pass

    def _on_entry_ctrl_key(self, event) -> str | None:
        code = getattr(event, "keycode", None)
        state = int(getattr(event, "state", 0) or 0)
        if code == 86:  # V - Paste / Ctrl+Shift+V Paste & Fetch
            if state & 0x1:
                if not self._is_fetching:
                    self.paste_and_fetch()
                return "break"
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
        raw = get_clipboard_text(self)
        if not raw.strip():
            return "break"
        urls = parse_valid_url_input(raw)
        if not urls:
            self._show_validation_error()
            return "break"
        if _has_channel_playlists_url(urls):
            self._show_validation_error("url.select_specific_playlist")
            clip = " ".join(urls)
            self.entry.focus_set()
            if hasattr(self.entry, "_deactivate_placeholder"):
                self.entry._deactivate_placeholder()
            inner = self.entry._entry
            inner.delete(0, "end")
            inner.insert(0, clip)
            return "break"
        self._clear_validation_error()
        clip = " ".join(urls)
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

    def set_busy(self, busy: bool, source: str | None = None) -> None:
        self._is_fetching = bool(busy)
        if self._is_fetching:
            if source is not None:
                self._busy_source = source
            self.fetch_btn.configure(
                state="disabled",
                fg_color=THEME["secondary"],
                hover_color=THEME["secondary"],
                text_color_disabled=THEME["disabled_text"],
            )
            self.paste_btn.configure(
                state="disabled",
                fg_color=THEME["secondary"],
                hover_color=THEME["secondary"],
                text_color_disabled=THEME["disabled_text"],
            )
        else:
            self._busy_source = None
            self.fetch_btn.configure(
                state="normal",
                fg_color=THEME["secondary"],
                hover_color=THEME["secondary_hover"],
                text_color=THEME["on_secondary"],
            )
            self.paste_btn.configure(
                state="normal",
                fg_color=THEME["accent"],
                hover_color=THEME["accent_hover"],
                text_color=THEME["on_accent"],
            )
        self._refresh_action_labels()

    def mark_urls_seen(self, urls: list[str] | None = None) -> None:
        self.watcher.mark_seen(urls)

    def _set_text(self, text: str) -> None:
        self.clear(show_placeholder=False)
        self.entry.insert(0, text)

    def fetch(self, _source: str = "fetch") -> None:
        if self._is_fetching:
            return
        text = self.entry.get().strip()
        if not text:
            return
        urls = parse_valid_url_input(text)
        if not urls:
            self.clear()
            self._show_validation_error()
            return
        if _has_channel_playlists_url(urls):
            self._show_validation_error("url.select_specific_playlist")
            return
        self._clear_validation_error()
        if len(urls) >= 2 and self.on_add_batch is not None:
            self.on_add_batch(urls)
        else:
            if urls[0] != text:
                self._set_text(urls[0])
            self._busy_source = _source
            self.on_fetch(urls[0])
            if not self._is_fetching:
                self._busy_source = None

    def paste_and_fetch(self) -> None:
        if self._is_fetching:
            return
        raw = get_clipboard_text(self)
        if raw.strip():
            urls = parse_valid_url_input(raw)
            if urls:
                if _has_channel_playlists_url(urls):
                    self._set_text(" ".join(urls))
                    self._show_validation_error("url.select_specific_playlist")
                    return
                self._clear_validation_error()
                if len(urls) >= 2 and self.on_add_batch is not None:
                    self._set_text(" ".join(urls))
                    self.on_add_batch(urls)
                    return
                self._set_text(urls[0])
                self._busy_source = "paste"
                self.on_fetch(urls[0])
                if not self._is_fetching:
                    self._busy_source = None
                return
        # Active clipboard has no valid URL; fall back to Windows Clipboard History (Win + V).
        depth = (
            clamp_clipboard_history_depth(
                getattr(self.app_config, "clipboard_history_depth", DEFAULT_CLIPBOARD_HISTORY_DEPTH)
            )
            if self.app_config is not None
            else DEFAULT_CLIPBOARD_HISTORY_DEPTH
        )
        history_url = get_latest_url_from_clipboard_history(max_items=depth)
        if history_url:
            if classify_youtube_url(history_url) == "channel_playlists":
                self._set_text(history_url)
                self._show_validation_error("url.select_specific_playlist")
                return
            self._clear_validation_error()
            self._set_text(history_url)
            self._busy_source = "paste"
            self.on_fetch(history_url)
            if not self._is_fetching:
                self._busy_source = None
            return
        if raw.strip():
            self._show_validation_error()
            return
        self.fetch(_source="paste")

    def add_to_queue(self) -> None:
        text = self.entry.get().strip()
        if not text:
            raw = get_clipboard_text(self)
            if not raw.strip():
                return
            urls = parse_valid_url_input(raw)
            if not urls:
                self._show_validation_error()
                return
            if _has_channel_playlists_url(urls):
                self._set_text(" ".join(urls))
                self._show_validation_error("url.select_specific_playlist")
                return
            self._clear_validation_error()
            self._set_text(" ".join(urls))
        else:
            urls = parse_valid_url_input(text)
            if not urls:
                self.clear()
                self._show_validation_error()
                return
            if _has_channel_playlists_url(urls):
                self._show_validation_error("url.select_specific_playlist")
                return
            self._clear_validation_error()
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
        if classify_youtube_url(url) == "channel_playlists":
            self._show_validation_error("url.select_specific_playlist")
            return
        self._busy_source = None
        self.on_fetch(url)

    def shutdown(self) -> None:
        self._clear_validation_error()
        self.watcher.stop()
