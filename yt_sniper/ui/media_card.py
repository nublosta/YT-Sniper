from __future__ import annotations

import io
import queue
import threading
import tkinter as tk
import uuid
from typing import Callable

import customtkinter as ctk
import requests
from PIL import Image

from ..config import THEME
from ..engine import format_audio_track_label, format_subtitle_track_label, sort_subtitle_options
from ..i18n import get_language, t
from ..models import AudioTrackOption, DownloadJob, PlaylistEntry, SubtitleTrackOption, VideoMetadata
from ..title_localizer import (
    LocalizedMetadataResult,
    Tier1CacheStatus,
    Tier1PrefetchCache,
    _titles_equivalent,
    format_tier2_cooldown_hint,
    get_tier2_cooldown_state,
    is_title_in_locale,
)
from .top_bar import _HoverTooltip, make_chevron_images


class _LinkedLocalizedCache(dict):
    """dict subclass that also clears the linked Tier1PrefetchCache on .clear()."""

    def __init__(self, on_clear: Callable[[], None] | None = None) -> None:
        super().__init__()
        self._on_clear = on_clear

    def clear(self) -> None:
        super().clear()
        if self._on_clear is not None:
            self._on_clear()

THUMB_SIZE = (256, 144)


_SUPPORTED_NORM_LOCALES = ("uk", "en", "de", "es", "pl", "pt_br", "tr", "id", "hi")


def _norm_lang_code(code: str) -> str:
    raw = (code or "").strip().lower().replace("-", "_")
    if not raw:
        return ""
    if raw in ("pt_br", "pt"):
        return "pt_br"
    return raw.split("_")[0]


def _is_video_already_in_locale(meta: VideoMetadata, target_lang: str) -> bool:
    """Return True if the video's original title or language already matches target_lang."""
    orig_title = meta.original_title or meta.title
    if is_title_in_locale(orig_title, target_lang):
        return True
    orig_norm = _norm_lang_code(getattr(meta, "original_language", ""))
    target_norm = _norm_lang_code(target_lang)
    if orig_norm and target_norm and orig_norm == target_norm:
        return not any(
            is_title_in_locale(orig_title, other)
            for other in _SUPPORTED_NORM_LOCALES
            if other != target_norm
        )
    return False


def _widget_inside(widget: tk.Misc | None, container: tk.Misc | None) -> bool:
    if widget is None or container is None:
        return False
    try:
        w_path = str(widget)
        c_path = str(container)
        return w_path == c_path or w_path.startswith(c_path + ".")
    except Exception:
        return False


def _audio_search_key(opt) -> str:
    extra = f" {t('media.audio_ai_badge')} ai auto" if getattr(opt, "is_auto_dub", False) else ""
    note = getattr(opt, "note_label", "")
    return f"{opt.label} {opt.language} {note}{extra}".strip()


def _subtitle_search_key(sub) -> str:
    raw = getattr(sub, "raw_name", "")
    return f"{sub.label} {sub.lang_code} {raw}".strip()


class _MediaDropdownBase(ctk.CTkFrame):
    """Shared base for embedded custom dark rounded dropdown menus."""

    _active_instance: _MediaDropdownBase | None = None
    _bound_roots: set[int] = set()
    _focus_after_ids: dict[int, str] = {}

    def __init__(self, master, empty_text: str, command: Callable[[], None]) -> None:
        self._empty_text = empty_text
        self._command = command
        self._popup: ctk.CTkFrame | None = None
        self._is_open: bool = False
        self._state: str = "disabled"
        self._text: str = empty_text
        self._cached_size: tuple[int, int] = (0, 0)
        self._open_root_geom: tuple[int, int, int, int] | None = None
        self._base_fg_color = THEME["surface_alt"]
        self._hover_fg_color = THEME["secondary_hover"]
        self._base_border_color = THEME["border"]
        self._chev_closed, self._chev_open = make_chevron_images(THEME["text_muted"], size=12)
        super().__init__(
            master,
            height=32,
            corner_radius=8,
            fg_color=self._base_fg_color,
            border_width=1,
            border_color=self._base_border_color,
        )
        self.grid_propagate(False)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)

        self._text_lbl = ctk.CTkLabel(
            self,
            text=empty_text,
            anchor="w",
            fg_color="transparent",
            text_color=THEME["text_muted"],
            font=ctk.CTkFont(size=12),
        )
        self._text_lbl.grid(row=0, column=0, sticky="ew", padx=(10, 4))

        self._chev_lbl = ctk.CTkLabel(
            self,
            text="",
            image=self._chev_closed,
            fg_color="transparent",
            width=12,
        )
        # Hidden initially while disabled / unavailable.
        self._chev_lbl.grid(row=0, column=1, sticky="e", padx=(4, 10))
        self._chev_lbl.grid_remove()

        tk.Frame.configure(self, takefocus=0)
        for part in (self, self._text_lbl, self._chev_lbl):
            part.bind("<Enter>", lambda _e: self._set_hovered(True), add="+")
            part.bind("<Leave>", lambda _e: self._set_hovered(False), add="+")
            part.bind("<Button-1>", self._on_trigger_click, add="+")
        self.bind("<FocusIn>", lambda _e: self._set_focus_ring(True), add="+")
        self.bind("<FocusOut>", lambda _e: self._set_focus_ring(False), add="+")
        self.bind("<Return>", lambda _e: (self.invoke(), "break")[1])
        self.bind("<KP_Enter>", lambda _e: (self.invoke(), "break")[1])
        self.bind("<space>", lambda _e: (self.invoke(), "break")[1])

    def _on_trigger_click(self, _event=None) -> str:
        if self._state == "normal":
            self._command()
        return "break"

    def _set_hovered(self, hovered: bool) -> None:
        try:
            super().configure(
                fg_color=self._hover_fg_color if (hovered and self._state == "normal") else self._base_fg_color
            )
        except Exception:
            pass

    def _set_focus_ring(self, focused: bool) -> None:
        try:
            if focused and self._state == "normal":
                super().configure(border_color=THEME["focus_ring"], border_width=2)
            else:
                super().configure(border_color=self._base_border_color, border_width=1)
        except Exception:
            pass

    def apply_theme(self) -> None:
        self._destroy_popup()
        self._base_fg_color = THEME["surface_alt"]
        self._hover_fg_color = THEME["secondary_hover"]
        self._base_border_color = THEME["border"]
        self._chev_closed, self._chev_open = make_chevron_images(THEME["text_muted"], size=12)
        super().configure(fg_color=self._base_fg_color, border_color=self._base_border_color)
        enabled = self._state == "normal"
        self._text_lbl.configure(text_color=THEME["text"] if enabled else THEME["text_muted"])
        if enabled:
            self._chev_lbl.configure(image=self._chev_open if self._is_open else self._chev_closed)
            self._chev_lbl.grid()
        else:
            self._chev_lbl.grid_remove()

    def _set_chevron_open(self, opened: bool) -> None:
        try:
            if self._state == "normal":
                self._chev_lbl.configure(image=self._chev_open if opened else self._chev_closed)
                self._chev_lbl.grid()
            else:
                self._chev_lbl.grid_remove()
        except Exception:
            pass

    def invoke(self) -> None:
        if self._state == "normal":
            self._command()

    def cget(self, attribute_name: str):
        if attribute_name == "text":
            return self._text
        if attribute_name == "state":
            return self._state
        if attribute_name == "image":
            return self._chev_lbl.cget("image") if self._state == "normal" else None
        return super().cget(attribute_name)

    def configure(self, require_redraw: bool = False, **kwargs):
        if "text" in kwargs:
            self._text = str(kwargs.pop("text"))
            self._text_lbl.configure(text=self._text)
        if "state" in kwargs:
            new_state = str(kwargs.pop("state"))
            self._state = new_state
            enabled = new_state == "normal"
            self._text_lbl.configure(text_color=THEME["text"] if enabled else THEME["text_muted"])
            cursor = "hand2" if enabled else ""
            tk.Frame.configure(self, takefocus=1 if enabled else 0)
            super().configure(cursor=cursor)
            self._text_lbl.configure(cursor=cursor)
            self._chev_lbl.configure(cursor=cursor)
            if enabled:
                self._chev_lbl.configure(image=self._chev_open if self._is_open else self._chev_closed)
                self._chev_lbl.grid()
            else:
                self._chev_lbl.grid_remove()
                self._set_hovered(False)
                self._set_focus_ring(False)
        if "text_color" in kwargs:
            self._text_lbl.configure(text_color=kwargs.pop("text_color"))
        if kwargs:
            super().configure(require_redraw=require_redraw, **kwargs)

    @classmethod
    def _ensure_root_bindings(cls, root: tk.Misc) -> None:
        rid = id(root)
        if rid not in cls._bound_roots:
            root.bind("<Button-1>", cls._on_root_click, add="+")
            root.bind("<Escape>", cls._on_root_escape, add="+")
            root.bind("<FocusOut>", cls._on_root_focus_out, add="+")
            root.bind("<Configure>", cls._on_root_configure, add="+")
            cls._bound_roots.add(rid)

    @classmethod
    def cleanup_root(cls, root: tk.Misc) -> None:
        rid = id(root)
        aid = cls._focus_after_ids.pop(rid, None)
        if aid is not None:
            try:
                root.after_cancel(aid)
            except Exception:
                pass
        cls._bound_roots.discard(rid)
        if cls._active_instance is not None:
            try:
                if cls._active_instance.winfo_toplevel() is root:
                    cls._active_instance = None
            except Exception:
                cls._active_instance = None

    @classmethod
    def _on_root_click(cls, event) -> None:
        active = cls._active_instance
        if active is None or not active._is_open or active._popup is None:
            return
        if _widget_inside(event.widget, active._popup) or _widget_inside(event.widget, active):
            return
        active.close_popup()
        try:
            active.winfo_toplevel().update_idletasks()
        except Exception:
            pass

    @classmethod
    def _on_root_escape(cls, _event=None) -> None:
        if cls._active_instance is not None:
            cls._active_instance.close_popup()

    @classmethod
    def _on_root_focus_out(cls, _event=None) -> None:
        active = cls._active_instance
        if active is None or not active._is_open:
            return
        try:
            root = active.winfo_toplevel()
        except Exception:
            return
        rid = id(root)
        prev = cls._focus_after_ids.pop(rid, None)
        if prev is not None:
            try:
                root.after_cancel(prev)
            except Exception:
                pass
        try:
            cls._focus_after_ids[rid] = root.after(20, lambda r=root, k=rid: cls._check_focus_lost(r, k))
        except Exception:
            pass

    @classmethod
    def _check_focus_lost(cls, root: tk.Misc, rid: int) -> None:
        cls._focus_after_ids.pop(rid, None)
        active = cls._active_instance
        if active is None or not active._is_open:
            return
        try:
            if not root.winfo_exists():
                active.close_popup()
                return
            focused = root.focus_displayof()
        except Exception:
            focused = None
        if focused is None:
            active.close_popup()
        elif active._popup is not None and (
            not _widget_inside(focused, active._popup) and not _widget_inside(focused, active)
        ):
            active.close_popup()

    @classmethod
    def _on_root_configure(cls, event) -> None:
        active = cls._active_instance
        if active is None or not active._is_open or active._open_root_geom is None:
            return
        try:
            root = active.winfo_toplevel()
        except Exception:
            return
        if event.widget is not root:
            return
        cur_geom = (event.x, event.y, event.width, event.height)
        if cur_geom != active._open_root_geom:
            active.close_popup()

    def _get_scale(self) -> float:
        try:
            return float(self._get_widget_scaling()) or 1.0
        except Exception:
            return 1.0

    def close_popup(self) -> None:
        if _MediaDropdownBase._active_instance is self:
            _MediaDropdownBase._active_instance = None
        self._is_open = False
        self._open_root_geom = None
        self._set_chevron_open(False)
        if self._popup is not None:
            try:
                if self._popup.winfo_exists():
                    self._popup.place_forget()
            except Exception:
                pass

    def _destroy_popup(self) -> None:
        self.close_popup()
        if self._popup is not None:
            try:
                if self._popup.winfo_exists():
                    self._popup.destroy()
            except Exception:
                pass
            self._popup = None
        self._cached_size = (0, 0)

    def _place_popup(self, popup: ctk.CTkFrame, logical_w: int, logical_h: int) -> None:
        root = self.winfo_toplevel()
        self._ensure_root_bindings(root)

        active = _MediaDropdownBase._active_instance
        if active is not None and active is not self:
            active.close_popup()

        try:
            self.update_idletasks()
            root.update_idletasks()
        except Exception:
            pass

        scale = self._get_scale()
        gap = int(round(4 * scale))
        margin = int(round(8 * scale))
        bottom_pad = int(round(12 * scale))
        min_down_px = int(round(120 * scale))

        btn_y = self.winfo_rooty() - root.winfo_rooty()
        px_x = self.winfo_rootx() - root.winfo_rootx()
        px_y = btn_y + self.winfo_height() + gap
        root_w = root.winfo_width()
        root_h = root.winfo_height()

        px_w = int(round(logical_w * scale))
        px_h = int(round(logical_h * scale))
        eff_logical_h = logical_h

        # Prefer opening downward and clamping height to the remaining window space
        # so the dropdown does not cover the URL bar or thumbnail above.
        if root_h > 0 and px_y + px_h > root_h - bottom_pad:
            avail_below = root_h - bottom_pad - px_y
            if avail_below >= min_down_px:
                px_h = avail_below
                eff_logical_h = max(1, int(avail_below / scale))
            else:
                avail_above = max(0, btn_y - gap - margin)
                if avail_above > avail_below:
                    px_h = min(px_h, avail_above)
                    eff_logical_h = max(1, int(px_h / scale))
                    px_y = max(margin, btn_y - px_h - gap)
                elif avail_below > 0:
                    px_h = avail_below
                    eff_logical_h = max(1, int(avail_below / scale))

        if (logical_w, eff_logical_h) != self._cached_size:
            popup.configure(width=logical_w, height=eff_logical_h)
            self._cached_size = (logical_w, eff_logical_h)

        if root_w > 0 and px_x + px_w > root_w - margin:
            px_x = max(margin, root_w - px_w - margin)

        self._open_root_geom = (root.winfo_x(), root.winfo_y(), root.winfo_width(), root.winfo_height())
        self._is_open = True
        _MediaDropdownBase._active_instance = self
        self._set_chevron_open(True)
        popup.place(x=px_x / scale, y=px_y / scale)
        popup.lift()


class SingleSelectButton(_MediaDropdownBase):
    """Compact button opening a custom dark rounded single-choice dropdown menu."""

    def __init__(
        self,
        master,
        empty_text: str,
        command: Callable[[str], None] | None = None,
    ) -> None:
        self._on_select = command
        self._values: list[str] = []
        self._value: str = ""
        self._option_buttons: list[tuple[str, ctk.CTkButton]] = []
        super().__init__(master, empty_text=empty_text, command=self._toggle_popup)

    def get(self) -> str:
        return self._value if self._values else ""

    def set(self, value: str) -> None:
        if value not in self._values:
            return
        self._value = value
        self._update_summary()
        self._refresh_button_highlights()

    def set_options(self, values: list[str], selected: str | None = None) -> None:
        self._destroy_popup()
        self._values = list(values)
        if self._values:
            self._value = selected if selected in self._values else self._values[0]
        else:
            self._value = ""
        self.configure(state="normal" if self._values else "disabled")
        self._update_summary()

    def apply_language(self, empty_text: str) -> None:
        self._empty_text = empty_text
        self._update_summary()

    def _update_summary(self) -> None:
        if not self._values:
            self.configure(text=self._empty_text)
            return
        lbl = self._value
        if len(lbl) > 24:
            lbl = lbl[:23] + "…"
        self.configure(text=lbl)

    def _refresh_button_highlights(self) -> None:
        for val, btn in self._option_buttons:
            is_sel = val == self._value
            btn.configure(
                fg_color=THEME["popup_hover"] if is_sel else "transparent",
                text_color=THEME["text"],
            )

    def _compute_logical_size(self, scale: float) -> tuple[int, int]:
        w = self.winfo_width()
        logical_w = max(180, int(round(w / scale))) if w > 1 else 180
        rows = len(self._values)
        if rows > 8:
            logical_h = 280
        else:
            logical_h = min(280, 14 + rows * 32)
        return logical_w, logical_h

    def _build_popup(self) -> None:
        self._destroy_popup()
        if not self._values:
            return
        root = self.winfo_toplevel()
        self._ensure_root_bindings(root)
        scale = self._get_scale()
        logical_w, logical_h = self._compute_logical_size(scale)

        popup = ctk.CTkFrame(
            root,
            width=logical_w,
            height=logical_h,
            fg_color=THEME["popup_bg"],
            border_width=1,
            border_color=THEME["popup_border"],
            corner_radius=10,
        )
        popup.grid_propagate(False)
        popup.columnconfigure(0, weight=1)
        popup.rowconfigure(0, weight=1)

        use_scroll = len(self._values) > 8
        if use_scroll:
            container = ctk.CTkScrollableFrame(popup, fg_color="transparent", corner_radius=6)
        else:
            container = ctk.CTkFrame(popup, fg_color="transparent")
        container.grid(row=0, column=0, sticky="nsew", padx=6, pady=6)
        container.columnconfigure(0, weight=1)

        self._option_buttons = []
        for idx, val in enumerate(self._values):
            is_sel = val == self._value
            btn = ctk.CTkButton(
                container,
                text=val,
                height=30,
                corner_radius=6,
                anchor="w",
                fg_color=THEME["popup_hover"] if is_sel else "transparent",
                hover_color=THEME["popup_hover"],
                text_color=THEME["text"],
                font=ctk.CTkFont(size=12, weight="bold" if is_sel else "normal"),
                command=lambda v=val: self._select_value(v),
            )
            btn.grid(row=idx, column=0, sticky="ew", pady=1)
            self._option_buttons.append((val, btn))

        self._popup = popup
        self._cached_size = (logical_w, logical_h)

    def _destroy_popup(self) -> None:
        super()._destroy_popup()
        self._option_buttons = []

    def _select_value(self, value: str) -> None:
        self.close_popup()
        self.set(value)
        if self._on_select is not None:
            self._on_select(value)

    def _toggle_popup(self) -> None:
        if self._is_open:
            self.close_popup()
            return
        if not self._values:
            return
        if self._popup is None or not self._popup.winfo_exists():
            self._build_popup()
        assert self._popup is not None
        scale = self._get_scale()
        logical_w, logical_h = self._compute_logical_size(scale)
        self._place_popup(self._popup, logical_w, logical_h)


class MultiSelectButton(_MediaDropdownBase):
    """Compact button that opens an embedded dark checklist overlay."""

    def __init__(
        self,
        master,
        title: str,
        empty_text: str,
        none_selected_text: str,
        plural_key: str,
        min_selected: int = 0,
        on_change: Callable[[], None] | None = None,
    ) -> None:
        self._title = title
        self._none_selected_text = none_selected_text
        self._plural_key = plural_key
        self._min_selected = min_selected
        self._on_change = on_change
        self._items: list = []
        self._labels: list[str] = []
        self._search_keys: list[str] = []
        self._vars: list[tk.BooleanVar] = []
        self._checkboxes: list[tuple[ctk.CTkCheckBox, str]] = []
        self._search_entry: ctk.CTkEntry | None = None
        self._forced_disabled = False
        super().__init__(master, empty_text=empty_text, command=self._toggle_popup)

    def set_options(
        self,
        options: list,
        labels: list[str],
        default_indices: list[int],
        search_keys: list[str] | None = None,
    ) -> None:
        self._destroy_popup()
        self._items = list(options)
        self._labels = list(labels)
        self._search_keys = [k.lower() for k in (search_keys if search_keys is not None else labels)]
        defaults = set(default_indices)
        self._vars = [tk.BooleanVar(value=(i in defaults)) for i in range(len(self._items))]
        self._refresh_state()
        self._update_summary()

    def set_disabled(self, disabled: bool) -> None:
        self._forced_disabled = disabled
        if disabled:
            self.close_popup()
        self._refresh_state()

    def get_selected(self) -> list:
        return [opt for opt, var in zip(self._items, self._vars) if var.get()]

    def close_popup(self) -> None:
        super().close_popup()
        if self._search_entry is not None:
            try:
                if self._search_entry.winfo_exists():
                    self._search_entry.delete(0, "end")
                    self._apply_filter()
            except Exception:
                pass

    def _destroy_popup(self) -> None:
        super()._destroy_popup()
        self._checkboxes = []
        self._search_entry = None

    def _refresh_state(self) -> None:
        enabled = bool(self._items) and not self._forced_disabled
        self.configure(state="normal" if enabled else "disabled")

    def apply_language(
        self,
        title: str,
        empty_text: str,
        none_selected_text: str,
        labels: list[str] | None = None,
        search_keys: list[str] | None = None,
    ) -> None:
        self._title = title
        self._empty_text = empty_text
        self._none_selected_text = none_selected_text
        if labels is not None:
            self._labels = list(labels)
        if search_keys is not None:
            self._search_keys = [k.lower() for k in search_keys]
        self._update_summary()
        if self._items and self._popup is not None:
            if self._is_open:
                self._build_popup()
                self._toggle_popup()
            else:
                self._destroy_popup()

    def _update_summary(self) -> None:
        if not self._items:
            self.configure(text=self._empty_text)
            return
        selected = [lbl for lbl, var in zip(self._labels, self._vars) if var.get()]
        n = len(selected)
        if n == 0:
            text = self._none_selected_text
        elif n == 1:
            lbl = selected[0]
            if len(lbl) > 24:
                lbl = lbl[:23] + "…"
            text = lbl
        else:
            text = t(self._plural_key, count=n)
        self.configure(text=text)

    def _compute_logical_size(self, scale: float) -> tuple[int, int]:
        w = self.winfo_width()
        logical_w = max(260, int(round(w / scale))) if w > 1 else 260
        if len(self._items) > 8:
            logical_h = min(296, 92 + len(self._items) * 32)
        else:
            logical_h = min(260, 56 + len(self._items) * 32)
        return logical_w, logical_h

    def _build_popup(self) -> None:
        self._destroy_popup()
        if not self._items:
            return
        root = self.winfo_toplevel()
        self._ensure_root_bindings(root)
        scale = self._get_scale()
        logical_w, logical_h = self._compute_logical_size(scale)
        has_search = len(self._items) > 8

        popup = ctk.CTkFrame(
            root,
            width=logical_w,
            height=logical_h,
            fg_color=THEME["popup_bg"],
            border_width=1,
            border_color=THEME["popup_border"],
            corner_radius=10,
        )
        popup.grid_propagate(False)
        popup.columnconfigure(0, weight=1)
        popup.rowconfigure(2 if has_search else 1, weight=1)

        header = ctk.CTkFrame(popup, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=8, pady=(6, 4))
        header.columnconfigure(0, weight=1)
        ctk.CTkLabel(header, text=self._title, font=ctk.CTkFont(size=11),
                     text_color=THEME["text_muted"], anchor="w").grid(row=0, column=0, sticky="w")
        ctk.CTkButton(header, text=t("media.multiselect.all"), width=48, height=22, fg_color=THEME["secondary"],
                      hover_color=THEME["secondary_hover"], text_color=THEME["on_secondary"],
                      command=self._select_all).grid(row=0, column=1, padx=3)
        clear_lbl = t("media.multiselect.reset") if self._min_selected >= 1 else t("media.multiselect.clear")
        ctk.CTkButton(header, text=clear_lbl, width=56, height=22, fg_color=THEME["secondary"],
                      hover_color=THEME["secondary_hover"], text_color=THEME["on_secondary"],
                      command=self._clear_or_reset).grid(row=0, column=2)

        if has_search:
            self._search_entry = ctk.CTkEntry(
                popup,
                placeholder_text=t("media.multiselect.filter"),
                height=28,
                fg_color=THEME["surface_alt"],
                border_color=THEME["border"],
            )
            self._search_entry.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 6))
            self._search_entry.bind("<KeyRelease>", lambda _e: self._apply_filter())

        scroll = ctk.CTkScrollableFrame(popup, fg_color=THEME["surface_alt"], corner_radius=6)
        scroll.grid(row=2 if has_search else 1, column=0, sticky="nsew", padx=8, pady=(0, 8))
        scroll.columnconfigure(0, weight=1)
        self._checkboxes = []
        for idx, (lbl, var) in enumerate(zip(self._labels, self._vars)):
            cb = ctk.CTkCheckBox(
                scroll,
                text=lbl,
                variable=var,
                fg_color=THEME["accent"],
                hover_color=THEME["accent_hover"],
                command=lambda i=idx: self._on_check(i),
            )
            cb.grid(row=idx, column=0, sticky="ew", padx=8, pady=4)
            key = self._search_keys[idx] if idx < len(self._search_keys) else lbl.lower()
            self._checkboxes.append((cb, key))

        self._popup = popup
        self._cached_size = (logical_w, logical_h)

    def _apply_filter(self) -> None:
        if self._search_entry is None or getattr(self._search_entry, "_placeholder_text_active", False):
            query = ""
        else:
            query = self._search_entry.get().strip().lower()
        for idx, (cb, key) in enumerate(self._checkboxes):
            if not query or query in key:
                cb.grid(row=idx, column=0, sticky="ew", padx=8, pady=4)
            else:
                cb.grid_remove()

    def set_filter(self, query: str) -> None:
        if self._search_entry is None:
            return
        if query and hasattr(self._search_entry, "_deactivate_placeholder"):
            self._search_entry._deactivate_placeholder()
        self._search_entry.delete(0, "end")
        if query:
            self._search_entry.insert(0, query)
        self._apply_filter()

    def _toggle_popup(self) -> None:
        if self._is_open:
            self.close_popup()
            return
        if not self._items:
            return
        if self._popup is None or not self._popup.winfo_exists():
            self._build_popup()
        assert self._popup is not None
        scale = self._get_scale()
        logical_w, logical_h = self._compute_logical_size(scale)
        self._place_popup(self._popup, logical_w, logical_h)

    def _on_check(self, idx: int) -> None:
        if self._min_selected >= 1 and sum(1 for v in self._vars if v.get()) < self._min_selected:
            self._vars[idx].set(True)
        self._update_summary()
        if self._on_change:
            self._on_change()

    def _select_all(self) -> None:
        for v in self._vars:
            v.set(True)
        self._update_summary()
        if self._on_change:
            self._on_change()

    def _clear_or_reset(self) -> None:
        if self._min_selected >= 1:
            for i, v in enumerate(self._vars):
                v.set(i == 0)
        else:
            for v in self._vars:
                v.set(False)
        self._update_summary()
        if self._on_change:
            self._on_change()


class MediaCard(ctk.CTkFrame):
    def __init__(
        self,
        master,
        ui_call: Callable[[Callable], None],
        on_add: Callable[[DownloadJob, bool], None],
        on_reset: Callable[[], None] | None = None,
        on_cancel_fetch: Callable[[], None] | None = None,
        is_duplicate_job: Callable[[DownloadJob], bool] | None = None,
        on_add_playlist_batch: Callable[[list[PlaylistEntry], dict], None] | None = None,
        on_skip_playlist_item: Callable[[], None] | None = None,
        on_exit_playlist: Callable[[], None] | None = None,
        on_apply_channel_remaining: Callable[[], None] | None = None,
        tier1_cache: Tier1PrefetchCache | None = None,
    ) -> None:
        super().__init__(master, fg_color=THEME["surface"], corner_radius=12,
                         border_width=1, border_color=THEME["border"])
        self.ui_call = ui_call
        self.on_add = on_add
        self.on_reset = on_reset
        self.on_cancel_fetch = on_cancel_fetch
        self._is_duplicate_job = is_duplicate_job
        self.on_add_playlist_batch = on_add_playlist_batch
        self.on_skip_playlist_item = on_skip_playlist_item
        self.on_exit_playlist = on_exit_playlist
        self.on_apply_channel_remaining = on_apply_channel_remaining
        self._playlist_wizard_step: tuple[int, int] | None = None
        self._playlist_wizard_has_next: bool = False
        self._playlist_wizard_allow_apply_remaining: bool = False
        self.meta: VideoMetadata | None = None
        self._token = 0
        self._state = "idle"
        self._last_url = ""
        self._last_error = ""
        self._engine_ready = True
        self._aria2c_ok = False
        self._cookies_ok = False
        self._queue_mode = False
        self._title_localizer: Callable[[VideoMetadata, str], LocalizedMetadataResult] | None = None
        self._tier1_cache: Tier1PrefetchCache = (
            tier1_cache if tier1_cache is not None else Tier1PrefetchCache()
        )
        self._localized_cache: dict[tuple[str, str], tuple[str, str | None]] = _LinkedLocalizedCache(
            on_clear=self._tier1_cache.clear
        )
        self._thumb_cache: dict[str, ctk.CTkImage] = {}
        self._current_thumb_url: str | None = None
        self._localize_gen = 0
        self._localize_queue: queue.Queue[tuple[int, int, VideoMetadata, str, LocalizedMetadataResult]] = queue.Queue()
        self._localize_log_queue: queue.Queue[str] = queue.Queue()
        self._localize_poll_after_id: str | None = None
        self._localize_toggled_while_loading: bool = False
        self._is_localizing: bool = False
        self._suppress_localize_trace: bool = False
        self._tier1_checker: Callable[[VideoMetadata, str], tuple[str | None, str | None]] | None = None
        self._tier1_probe_gen = 0
        self._tier1_probe_queue: queue.Queue[
            tuple[int, int, VideoMetadata, str, str, tuple[str | None, str | None]]
        ] = queue.Queue()
        self._tier1_probe_after_id: str | None = None
        self._is_probing_tier1: bool = False

        self.columnconfigure(1, weight=1)
        placeholder = Image.new("RGB", THUMB_SIZE, THEME["surface_alt"])
        self._placeholder = ctk.CTkImage(placeholder, size=THUMB_SIZE)
        self.thumb = ctk.CTkLabel(self, text="", image=self._placeholder, width=THUMB_SIZE[0], height=THUMB_SIZE[1])
        self.thumb.grid(row=0, column=0, padx=16, pady=(16, 8), sticky="nw")

        info = ctk.CTkFrame(self, fg_color="transparent")
        info.grid(row=0, column=1, padx=(0, 16), pady=(16, 8), sticky="nsew")
        info.columnconfigure(0, weight=1)
        info.columnconfigure(1, weight=0)
        self.title_lbl = ctk.CTkLabel(info, text=t("media.no_video"), anchor="w", justify="left", wraplength=455,
                                      font=ctk.CTkFont(size=16, weight="bold"))
        self.title_lbl.grid(row=0, column=0, sticky="ew")
        self.reset_btn = ctk.CTkButton(
            info,
            text="✕",
            width=26,
            height=26,
            corner_radius=6,
            fg_color="transparent",
            hover_color=THEME["secondary_hover"],
            text_color=THEME["text_muted"],
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._on_close_or_reset_clicked,
        )
        self.reset_btn.grid(row=0, column=1, sticky="ne", padx=(8, 0))
        self.reset_btn.grid_remove()
        self._reset_tooltip = _HoverTooltip(self.reset_btn)
        self._reset_tooltip.set_text(t("media.tooltip.reset"))

        self.channel_lbl = ctk.CTkLabel(info, text=t("media.paste_begin"), anchor="w",
                                        text_color=THEME["text_muted"])
        self.channel_lbl.grid(row=1, column=0, sticky="ew", pady=(4, 0))
        self.skip_btn = ctk.CTkButton(
            info,
            text="🗑",
            width=26,
            height=26,
            corner_radius=6,
            fg_color="transparent",
            hover_color=THEME["secondary_hover"],
            text_color=THEME["text_muted"],
            font=ctk.CTkFont(size=13),
            command=self._on_skip_clicked,
        )
        self.skip_btn.grid(row=1, column=1, sticky="ne", padx=(8, 0), pady=(4, 0))
        self.skip_btn.grid_remove()
        self._skip_tooltip = _HoverTooltip(self.skip_btn)
        self._skip_tooltip.set_text(t("media.tooltip.skip_video"))
        self.duration_lbl = ctk.CTkLabel(info, text="", anchor="w", text_color=THEME["text_muted"])
        self.duration_lbl.grid(row=2, column=0, sticky="ew")
        self.playlist_progress_lbl = ctk.CTkLabel(
            info,
            text="",
            height=20,
            corner_radius=6,
            padx=8,
            fg_color=THEME["secondary"],
            text_color=THEME["text_muted"],
            font=ctk.CTkFont(size=11, weight="bold"),
        )
        self.playlist_progress_lbl.grid(row=2, column=1, sticky="ne", padx=(8, 0), pady=(4, 0))
        self.playlist_progress_lbl.grid_remove()
        loading_slot = ctk.CTkFrame(info, fg_color="transparent", height=16)
        loading_slot.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        loading_slot.grid_propagate(False)
        loading_slot.columnconfigure(0, weight=1)
        self.loading = ctk.CTkProgressBar(loading_slot, mode="indeterminate", progress_color=THEME["accent"], height=6)
        self.loading.grid(row=0, column=0, sticky="ew", pady=5)
        self.loading.grid_remove()
        self.status_lbl = ctk.CTkLabel(info, text="", anchor="w", justify="left", wraplength=480,
                                       text_color=THEME["error"])
        self.status_lbl.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(4, 0))

        opts = ctk.CTkFrame(self, fg_color="transparent")
        opts.grid(row=1, column=0, columnspan=2, padx=16, pady=(4, 14), sticky="ew")
        opts.columnconfigure((0, 1, 2), weight=1, uniform="opts_col")
        opts.columnconfigure(3, weight=0, minsize=196)
        self.video_lbl = ctk.CTkLabel(opts, text=t("media.video_quality"), text_color=THEME["text_muted"], anchor="w")
        self.video_lbl.grid(row=0, column=0, sticky="w")
        self.audio_lbl = ctk.CTkLabel(opts, text=t("media.audio_tracks"), text_color=THEME["text_muted"], anchor="w")
        self.audio_lbl.grid(row=0, column=1, sticky="w", padx=(10, 0))
        self.sub_lbl = ctk.CTkLabel(opts, text=t("media.subtitles"), text_color=THEME["text_muted"], anchor="w")
        self.sub_lbl.grid(row=0, column=2, sticky="w", padx=(10, 0))

        self.video_menu = SingleSelectButton(
            opts,
            empty_text=t("unavailable"),
            command=self._on_video_changed,
        )
        self.video_menu.grid(row=1, column=0, sticky="ew", pady=(2, 10))

        self.audio_picker = MultiSelectButton(
            opts,
            title=t("media.audio_popup_title"),
            empty_text=t("unavailable"),
            none_selected_text=t("media.audio_auto"),
            plural_key="media.audio_plural",
            min_selected=1,
            on_change=self._on_audio_selection_changed,
        )
        self.audio_picker.grid(row=1, column=1, sticky="ew", padx=(10, 0), pady=(2, 10))

        self.sub_picker = MultiSelectButton(
            opts,
            title=t("media.sub_popup_title"),
            empty_text=t("unavailable"),
            none_selected_text=t("media.sub_none"),
            plural_key="media.sub_plural",
            min_selected=0,
            on_change=self._on_options_changed,
        )
        self.sub_picker.grid(row=1, column=2, sticky="ew", padx=(10, 0), pady=(2, 10))

        switches = ctk.CTkFrame(opts, fg_color="transparent")
        switches.grid(row=2, column=0, columnspan=3, sticky="w", pady=(2, 0))
        self._switches_frame = switches
        self._mkv_var = tk.IntVar(value=0)
        self._localize_title_var = tk.IntVar(value=0)
        self._sponsorblock_var = tk.IntVar(value=0)
        self._mkv_var.trace_add("write", lambda *_: self._on_options_changed())
        self._localize_title_var.trace_add("write", lambda *_: self._on_localize_toggled())
        self._sponsorblock_var.trace_add("write", lambda *_: self._on_options_changed())
        self.mkv_switch = ctk.CTkSwitch(
            switches,
            text=t("media.compat_mode"),
            variable=self._mkv_var,
            onvalue=1,
            offvalue=0,
            command=self._on_options_changed,
            progress_color=THEME["accent"],
        )
        self.compat_switch = self.mkv_switch
        self.mkv_switch.grid(row=0, column=0, sticky="w", pady=(0, 4))
        self.localize_title_switch = ctk.CTkSwitch(
            switches,
            text=t("media.localize_title"),
            variable=self._localize_title_var,
            onvalue=1,
            offvalue=0,
            progress_color=THEME["accent"],
        )
        self.localize_title_switch.grid(row=0, column=1, sticky="w", padx=(16, 0), pady=(0, 4))
        self.localize_hint_lbl = ctk.CTkLabel(
            switches,
            text="",
            text_color=THEME["text_muted"],
            font=ctk.CTkFont(size=11),
            anchor="w",
        )
        self.localize_hint_lbl.grid(row=0, column=2, sticky="w", padx=(10, 0), pady=(0, 4))
        self.localize_hint_lbl.grid_remove()
        self.sponsorblock_switch = ctk.CTkSwitch(
            switches,
            text=t("media.remove_ads"),
            variable=self._sponsorblock_var,
            onvalue=1,
            offvalue=0,
            command=self._on_options_changed,
            progress_color=THEME["accent"],
        )
        self.sponsorblock_switch.grid(row=1, column=0, columnspan=3, sticky="w")
        self._opts_frame = opts
        lbl = getattr(self.sponsorblock_switch, "_text_label", None)
        if lbl is not None:
            lbl.configure(wraplength=530)
        opts.bind("<Configure>", self._sync_switch_wraplength, add="+")
        action_col = ctk.CTkFrame(opts, fg_color="transparent")
        action_col.grid(row=1, column=3, rowspan=2, sticky="nsew", padx=(14, 0), pady=(2, 0))
        action_col.columnconfigure(0, weight=1)
        action_col.rowconfigure(0, weight=1)
        self.add_btn = ctk.CTkButton(
            action_col,
            text=t("media.btn.download"),
            height=94,
            width=196,
            corner_radius=10,
            state="disabled",
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary"],
            text_color=THEME["on_secondary"],
            text_color_disabled=THEME["disabled_text"],
            font=ctk.CTkFont(size=15, weight="bold"),
            command=self._add,
        )
        self.add_btn.grid(row=0, column=0, sticky="nsew")
        add_lbl = getattr(self.add_btn, "_text_label", None)
        if add_lbl is not None:
            try:
                add_lbl.configure(wraplength=176, justify="center")
            except Exception:
                pass
        self.download_btn = self.add_btn
        self._download_tooltip = _HoverTooltip(self.download_btn)
        self._download_tooltip.set_text("Ctrl+Enter")
        self.apply_remaining_btn = ctk.CTkButton(
            action_col,
            text=t("media.btn.apply_remaining"),
            height=38,
            width=196,
            corner_radius=8,
            state="disabled",
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            text_color=THEME["on_secondary"],
            text_color_disabled=THEME["disabled_text"],
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self._on_apply_remaining_clicked,
        )
        self.apply_remaining_btn.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        apply_lbl = getattr(self.apply_remaining_btn, "_text_label", None)
        if apply_lbl is not None:
            try:
                apply_lbl.configure(wraplength=176, justify="center")
            except Exception:
                pass
        self.apply_remaining_btn.grid_remove()
        self._refresh_localize_availability()

    # ------------------------------------------------------------------ state
    def apply_theme(self) -> None:
        self.configure(fg_color=THEME["surface"], border_color=THEME["border"])
        placeholder = Image.new("RGB", THUMB_SIZE, THEME["surface_alt"])
        self._placeholder = ctk.CTkImage(placeholder, size=THUMB_SIZE)
        if not self._current_thumb_url:
            self.thumb.configure(image=self._placeholder)
        self.title_lbl.configure(text_color=THEME["text"])
        self.channel_lbl.configure(text_color=THEME["text_muted"])
        self.duration_lbl.configure(text_color=THEME["text_muted"])
        self.status_lbl.configure(text_color=THEME["error"])
        self.reset_btn.configure(hover_color=THEME["secondary_hover"], text_color=THEME["text_muted"])
        self.skip_btn.configure(hover_color=THEME["secondary_hover"], text_color=THEME["text_muted"])
        self.playlist_progress_lbl.configure(fg_color=THEME["secondary"], text_color=THEME["text_muted"])
        self.loading.configure(progress_color=THEME["accent"])
        self.video_lbl.configure(text_color=THEME["text_muted"])
        self.audio_lbl.configure(text_color=THEME["text_muted"])
        self.sub_lbl.configure(text_color=THEME["text_muted"])
        self.video_menu.apply_theme()
        self.audio_picker.apply_theme()
        self.sub_picker.apply_theme()
        for sw in (self.mkv_switch, self.localize_title_switch, self.sponsorblock_switch):
            sw.configure(text_color=THEME["text"], progress_color=THEME["accent"])
        self.localize_hint_lbl.configure(text_color=THEME["text_muted"])
        self._update_add_state()

    def set_queue_mode(self, busy: bool) -> None:
        self._queue_mode = bool(busy)
        self._update_add_state()

    def set_duplicate_checker(self, checker: Callable[[DownloadJob], bool] | None) -> None:
        self._is_duplicate_job = checker
        self._update_add_state()

    def refresh_action_state(self) -> None:
        self._update_add_state()

    def set_title_localizer(
        self, localizer: Callable[[VideoMetadata, str], LocalizedMetadataResult] | None
    ) -> None:
        self._title_localizer = localizer

    def set_tier1_checker(
        self, checker: Callable[[VideoMetadata, str], tuple[str | None, str | None]] | None
    ) -> None:
        self._tier1_checker = checker

    def _get_tier1_checker(self) -> tuple[Callable[[VideoMetadata, str], tuple[str | None, str | None]] | None, bool]:
        if self._tier1_checker is not None:
            return self._tier1_checker, True
        master = getattr(self, "master", None)
        engine = getattr(master, "engine", None)
        if engine is not None and hasattr(engine, "check_tier1_localization"):
            return (lambda meta, lang: engine.check_tier1_localization(meta, target_lang=lang)), True
        return None, False

    def start_tier1_prefetch(
        self,
        meta: VideoMetadata | None = None,
        lang: str | None = None,
    ) -> bool:
        """Start a quiet background Tier 1 prefetch for a single video if not cached or in flight."""
        target_meta = meta if meta is not None else self.meta
        if target_meta is None or target_meta.is_playlist or not target_meta.url:
            return False
        target_lang = lang or get_language()
        if _is_video_already_in_locale(target_meta, target_lang):
            return False
        if (
            self._tier1_cache.get(target_meta.url, target_lang) is not None
            or self._tier1_cache.is_inflight(target_meta.url, target_lang)
        ):
            return False
        checker, can_probe = self._get_tier1_checker()
        if checker is None or not can_probe:
            return False
        orig_title = target_meta.original_title or target_meta.title

        def _prefetch_work() -> None:
            self._tier1_cache.get_or_fetch(
                target_meta.url,
                target_lang,
                orig_title,
                fetcher=lambda _u, _l, _o: checker(target_meta, _l),
            )

        threading.Thread(target=_prefetch_work, name="tier1-prefetch", daemon=True).start()
        return True

    def _cancel_tier1_probe(self) -> None:
        self._is_probing_tier1 = False
        if self._tier1_probe_after_id is not None:
            try:
                self.after_cancel(self._tier1_probe_after_id)
            except Exception:
                pass
            self._tier1_probe_after_id = None

    def _set_localize_switch_state(
        self,
        *,
        enabled: bool,
        checked: bool | None = None,
        hint: str = "",
    ) -> None:
        if checked is not None:
            target_val = 1 if checked else 0
            if self._localize_title_var.get() != target_val:
                self._suppress_localize_trace = True
                try:
                    self._localize_title_var.set(target_val)
                finally:
                    self._suppress_localize_trace = False
        self.localize_title_switch.configure(state="normal" if enabled else "disabled")
        if hint:
            self.localize_hint_lbl.configure(text=hint)
            self.localize_hint_lbl.grid()
        else:
            self.localize_hint_lbl.configure(text="")
            self.localize_hint_lbl.grid_remove()

    def _restore_original_title_ui(self, token: int, meta: VideoMetadata) -> None:
        meta.title = meta.original_title or meta.title
        meta.thumbnail_url = meta.original_thumbnail_url
        self.title_lbl.configure(text=meta.title)
        self._apply_thumb_url(token, meta.thumbnail_url)

    def _poll_tier1_probe(self) -> None:
        self._tier1_probe_after_id = None
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return
        matched: tuple[int, int, VideoMetadata, str, str, tuple[str | None, str | None]] | None = None
        while True:
            try:
                item = self._tier1_probe_queue.get_nowait()
            except queue.Empty:
                break
            token, probe_gen, _meta, _lang, _cd_time, _res = item
            if token == self._token and probe_gen == self._tier1_probe_gen:
                matched = item
        if matched is not None:
            self._is_probing_tier1 = False
            token, probe_gen, meta, lang, cd_time, (t1_title, t1_thumb) = matched
            if (
                token != self._token
                or probe_gen != self._tier1_probe_gen
                or self._state != "loaded"
                or self.meta is not meta
                or get_language() != lang
            ):
                return
            orig_title = meta.original_title or meta.title
            if t1_title and not _titles_equivalent(t1_title, orig_title):
                resolved_thumb = t1_thumb or meta.original_thumbnail_url
                self._localized_cache[(meta.url, lang)] = (t1_title, resolved_thumb)
                self._set_localize_switch_state(enabled=True, hint="")
                if bool(self.localize_title_switch.get()):
                    meta.title = t1_title
                    meta.thumbnail_url = resolved_thumb
                    self.title_lbl.configure(text=meta.title)
                    self._apply_thumb_url(token, meta.thumbnail_url)
            else:
                self._restore_original_title_ui(token, meta)
                self._set_localize_switch_state(
                    enabled=False,
                    checked=False,
                    hint=format_tier2_cooldown_hint(fallback_hhmm=cd_time),
                )
            self._update_add_state()
            return
        if self._is_probing_tier1 and self._state == "loaded" and self.meta is not None:
            self._tier1_probe_after_id = self.after(15, self._poll_tier1_probe)
        else:
            self._is_probing_tier1 = False

    def set_localize_titles_enabled(self, enabled: bool) -> None:
        """Enable and set the Localize title(s) switch (used when handing off list selection state)."""
        self._set_localize_switch_state(enabled=True, checked=bool(enabled), hint="")

    def _refresh_localize_availability(
        self,
        *,
        trigger_localize_if_on: bool = False,
        tier1_probe_result: tuple[str | None, str | None] | None = None,
        tier1_checked: bool = False,
    ) -> None:
        self._tier1_probe_gen += 1
        self._cancel_tier1_probe()
        lang = get_language()

        if self._state != "loaded" or self.meta is None:
            cd_active, cd_time = get_tier2_cooldown_state()
            if cd_active and cd_time:
                self._set_localize_switch_state(
                    enabled=False,
                    checked=False,
                    hint=format_tier2_cooldown_hint(fallback_hhmm=cd_time),
                )
            else:
                self._set_localize_switch_state(enabled=True, hint="")
            return

        meta = self.meta
        if meta.is_playlist:
            self._set_localize_switch_state(enabled=True, hint="")
            self._update_add_state()
            return
        orig_title = meta.original_title or meta.title

        # 1) Title already matches UI language -> disable & turn off with NO hint text.
        if _is_video_already_in_locale(meta, lang):
            self._localize_gen += 1
            self._cancel_localize_poll()
            self._is_localizing = False
            self._restore_original_title_ui(self._token, meta)
            self._set_localize_switch_state(enabled=False, checked=False, hint="")
            self._update_add_state()
            return

        # 2) Cooldown inactive -> toggle enabled, empty hint text.
        cd_active, cd_time = get_tier2_cooldown_state()
        if not cd_active or not cd_time:
            self._set_localize_switch_state(enabled=True, hint="")
            if trigger_localize_if_on and bool(self.localize_title_switch.get()):
                self._on_localize_toggled()
            return

        # 3) Cooldown active -> allow if already cached or quiet Tier 1 finds an official title.
        if (meta.url, lang) in self._localized_cache:
            self._set_localize_switch_state(enabled=True, hint="")
            if trigger_localize_if_on and bool(self.localize_title_switch.get()):
                self._on_localize_toggled()
            return

        if tier1_checked:
            t1_title, t1_thumb = tier1_probe_result if tier1_probe_result is not None else (None, None)
            if t1_title and not _titles_equivalent(t1_title, orig_title):
                resolved_thumb = t1_thumb or meta.original_thumbnail_url
                self._tier1_cache.put_hit(meta.url, lang, t1_title, t1_thumb)
                self._localized_cache[(meta.url, lang)] = (t1_title, resolved_thumb)
                self._set_localize_switch_state(enabled=True, hint="")
                if bool(self.localize_title_switch.get()):
                    meta.title = t1_title
                    meta.thumbnail_url = resolved_thumb
                    self.title_lbl.configure(text=meta.title)
                    self._apply_thumb_url(self._token, meta.thumbnail_url)
            else:
                self._tier1_cache.put_miss(meta.url, lang)
                self._localize_gen += 1
                self._cancel_localize_poll()
                self._is_localizing = False
                self._restore_original_title_ui(self._token, meta)
                self._set_localize_switch_state(
                    enabled=False,
                    checked=False,
                    hint=format_tier2_cooldown_hint(fallback_hhmm=cd_time),
                )
            self._update_add_state()
            return

        cached_t1 = self._tier1_cache.get(meta.url, lang)
        if cached_t1 is not None:
            if (
                cached_t1.status == Tier1CacheStatus.HIT
                and cached_t1.title
                and not _titles_equivalent(cached_t1.title, orig_title)
            ):
                resolved_thumb = cached_t1.thumbnail_url or meta.original_thumbnail_url
                self._localized_cache[(meta.url, lang)] = (cached_t1.title, resolved_thumb)
                self._set_localize_switch_state(enabled=True, hint="")
                if bool(self.localize_title_switch.get()):
                    meta.title = cached_t1.title
                    meta.thumbnail_url = resolved_thumb
                    self.title_lbl.configure(text=meta.title)
                    self._apply_thumb_url(self._token, meta.thumbnail_url)
            else:
                self._localize_gen += 1
                self._cancel_localize_poll()
                self._is_localizing = False
                self._restore_original_title_ui(self._token, meta)
                self._set_localize_switch_state(
                    enabled=False,
                    checked=False,
                    hint=format_tier2_cooldown_hint(fallback_hhmm=cd_time),
                )
            self._update_add_state()
            return

        checker, can_probe = self._get_tier1_checker()
        if checker is None or not can_probe:
            self._localize_gen += 1
            self._cancel_localize_poll()
            self._is_localizing = False
            self._restore_original_title_ui(self._token, meta)
            self._set_localize_switch_state(
                enabled=False,
                checked=False,
                hint=format_tier2_cooldown_hint(fallback_hhmm=cd_time),
            )
            self._update_add_state()
            return

        probe_gen = self._tier1_probe_gen
        token = self._token
        self._is_probing_tier1 = True
        self._set_localize_switch_state(enabled=False, hint="")

        def probe_work() -> None:
            entry = self._tier1_cache.get_or_fetch(
                meta.url,
                lang,
                orig_title,
                fetcher=lambda _u, _l, _o: checker(meta, _l),
            )
            res = (entry.title, entry.thumbnail_url) if entry.status == Tier1CacheStatus.HIT else (None, None)
            self._tier1_probe_queue.put((token, probe_gen, meta, lang, cd_time, res))

        threading.Thread(target=probe_work, name="tier1-probe", daemon=True).start()
        self._tier1_probe_after_id = self.after(15, self._poll_tier1_probe)

    def _get_title_localizer(self) -> Callable[[VideoMetadata, str], LocalizedMetadataResult] | None:
        if self._title_localizer is not None:
            return self._title_localizer
        master = getattr(self, "master", None)
        engine = getattr(master, "engine", None)
        if engine is not None and hasattr(engine, "localize_metadata"):
            log_cb = getattr(master, "log", None)
            def _default_localizer(meta: VideoMetadata, lang: str) -> LocalizedMetadataResult:
                on_log = self._localize_log_queue.put if callable(log_cb) else None
                return engine.localize_metadata(
                    meta,
                    target_lang=lang,
                    on_log=on_log,
                    tier1_cache=self._tier1_cache,
                )
            return _default_localizer
        return None

    def _flush_localize_logs(self) -> None:
        log_cb = getattr(getattr(self, "master", None), "log", None)
        while True:
            try:
                msg = self._localize_log_queue.get_nowait()
            except queue.Empty:
                break
            if callable(log_cb) and msg:
                try:
                    log_cb(msg)
                except Exception:
                    pass

    def _sync_switch_wraplength(self, event=None) -> None:
        try:
            opts_w = int(getattr(event, "width", 0) or self._opts_frame.winfo_width())
            if opts_w <= 1:
                return
            scale = float(self._get_widget_scaling()) if hasattr(self, "_get_widget_scaling") else 1.0
            wrap_px = max(220, opts_w - int(round(274 * (scale or 1.0))))
            lbl = getattr(self.sponsorblock_switch, "_text_label", None)
            if lbl is not None:
                lbl.configure(wraplength=wrap_px)
        except Exception:
            pass

    def _apply_thumb_url(self, token: int, url: str | None) -> None:
        if url == self._current_thumb_url:
            return
        self._current_thumb_url = url
        if not url:
            self.thumb.configure(image=self._placeholder)
            return
        cached = self._thumb_cache.get(url)
        if cached is not None:
            self._thumb_img = cached
            self.thumb.configure(image=cached)
            return
        threading.Thread(target=self._load_thumb, args=(token, url), daemon=True).start()

    def _cancel_localize_poll(self) -> None:
        if self._localize_poll_after_id is not None:
            try:
                self.after_cancel(self._localize_poll_after_id)
            except Exception:
                pass
            self._localize_poll_after_id = None

    def _apply_localized_result(
        self,
        token: int,
        gen: int,
        meta: VideoMetadata,
        lang: str,
        res: LocalizedMetadataResult,
    ) -> None:
        if (
            token != self._token
            or gen != self._localize_gen
            or self.meta is not meta
            or not bool(self.localize_title_switch.get())
            or get_language() != lang
        ):
            return
        self._is_localizing = False
        if res.tier_used != "original":
            self._localized_cache[(meta.url, lang)] = (res.title, res.thumbnail_url)
            self._set_localize_switch_state(enabled=True, hint="")
        meta.title = res.title
        meta.thumbnail_url = res.thumbnail_url
        self.title_lbl.configure(text=meta.title)
        self._apply_thumb_url(token, meta.thumbnail_url)
        if res.tier_used == "original":
            rl_time = res.rate_limited_until
            if not rl_time:
                cd_active, cd_time = get_tier2_cooldown_state()
                if cd_active and cd_time:
                    rl_time = cd_time
            if rl_time:
                self._set_localize_switch_state(
                    enabled=False,
                    checked=False,
                    hint=format_tier2_cooldown_hint(fallback_hhmm=rl_time),
                )
        self._update_add_state()

    def _poll_localize_result(self) -> None:
        self._localize_poll_after_id = None
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return
        self._flush_localize_logs()
        matched: tuple[int, int, VideoMetadata, str, LocalizedMetadataResult] | None = None
        still_waiting = False
        while True:
            try:
                item = self._localize_queue.get_nowait()
            except queue.Empty:
                break
            token, gen, _meta, _lang, _res = item
            if token == self._token and gen == self._localize_gen:
                matched = item
        if matched is not None:
            self._is_localizing = False
            self._apply_localized_result(*matched)
            self._flush_localize_logs()
            return
        if self._state == "loaded" and self.meta is not None and bool(self.localize_title_switch.get()):
            still_waiting = True
        if still_waiting:
            self._localize_poll_after_id = self.after(15, self._poll_localize_result)
        elif self._is_localizing:
            self._is_localizing = False
            self._update_add_state()

    def _on_localize_toggled(self) -> None:
        if self._suppress_localize_trace:
            return
        if self._state == "loading":
            self._localize_toggled_while_loading = bool(self.localize_title_switch.get())
            self._update_add_state()
            return
        if self._state != "loaded" or self.meta is None:
            self._is_localizing = False
            self._update_add_state()
            return
        self._localize_gen += 1
        self._cancel_localize_poll()
        gen = self._localize_gen
        token = self._token
        meta = self.meta
        if meta.is_playlist:
            self._is_localizing = False
            self._update_add_state()
            return

        if not bool(self.localize_title_switch.get()):
            self._is_localizing = False
            self._restore_original_title_ui(token, meta)
            self._update_add_state()
            return

        lang = get_language()
        if _is_video_already_in_locale(meta, lang):
            self._is_localizing = False
            self._restore_original_title_ui(token, meta)
            self._set_localize_switch_state(enabled=False, checked=False, hint="")
            self._update_add_state()
            return
        cache_key = (meta.url, lang)
        cached = self._localized_cache.get(cache_key)
        if cached is not None:
            self._is_localizing = False
            loc_title, loc_thumb = cached
            meta.title = loc_title
            meta.thumbnail_url = loc_thumb
            self.title_lbl.configure(text=meta.title)
            self._apply_thumb_url(token, meta.thumbnail_url)
            self._update_add_state()
            return

        orig_title = meta.original_title or meta.title
        t1_cached = self._tier1_cache.get(meta.url, lang)
        if (
            t1_cached is not None
            and t1_cached.status == Tier1CacheStatus.HIT
            and t1_cached.title
            and not _titles_equivalent(t1_cached.title, orig_title)
        ):
            self._is_localizing = False
            loc_thumb = t1_cached.thumbnail_url or meta.original_thumbnail_url
            self._localized_cache[cache_key] = (t1_cached.title, loc_thumb)
            meta.title = t1_cached.title
            meta.thumbnail_url = loc_thumb
            self.title_lbl.configure(text=meta.title)
            self._apply_thumb_url(token, meta.thumbnail_url)
            self._update_add_state()
            return

        localizer = self._get_title_localizer()
        if localizer is None:
            self._is_localizing = False
            self._update_add_state()
            return

        self._is_localizing = True
        self._update_add_state()

        def work() -> None:
            try:
                res = localizer(meta, lang)
            except Exception:
                res = LocalizedMetadataResult(
                    meta.original_title or meta.title,
                    meta.original_thumbnail_url,
                    "original",
                )
            self._localize_queue.put((token, gen, meta, lang, res))

        threading.Thread(target=work, name="localize-title", daemon=True).start()
        self._localize_poll_after_id = self.after(15, self._poll_localize_result)

    def _on_options_changed(self) -> None:
        self._update_add_state()

    def _localize_switch_label(self) -> str:
        if (
            self.meta is not None
            and self.meta.is_playlist
            and (self.meta.entry_count or len(self.meta.entries)) >= 2
        ):
            return t("media.localize_titles_plural")
        return t("media.localize_title")

    def apply_language(self) -> None:
        self.video_lbl.configure(text=t("media.video_quality"))
        self.audio_lbl.configure(text=t("media.audio_tracks"))
        self.sub_lbl.configure(text=t("media.subtitles"))
        self.mkv_switch.configure(text=t("media.compat_mode"))
        self.localize_title_switch.configure(text=self._localize_switch_label())
        self.sponsorblock_switch.configure(text=t("media.remove_ads"))
        self.apply_remaining_btn.configure(text=t("media.btn.apply_remaining"))
        self._update_add_state()
        self._skip_tooltip.set_text(t("media.tooltip.skip_video"))
        if self._playlist_wizard_step is not None:
            self._reset_tooltip.set_text(t("media.tooltip.exit_playlist"))
        else:
            self._reset_tooltip.set_text(
                t("queue.btn.cancel") if self.is_fetching else t("media.tooltip.reset")
            )

        if self._state == "idle":
            self.title_lbl.configure(text=t("media.no_video"))
            self.channel_lbl.configure(text=t("media.paste_begin"))
        elif self._state == "loading":
            self.title_lbl.configure(text=t("media.fetching"))
        elif self._state == "error":
            self.title_lbl.configure(text=t("media.load_error"))
        elif self._state == "cancelled":
            self.title_lbl.configure(text=t("media.fetch_cancelled"))
            self.channel_lbl.configure(text=t("media.fetch_cancelled_sub"))
        elif self._state == "loaded" and self.meta is not None:
            self.channel_lbl.configure(text=t("media.channel_prefix", channel=self.meta.channel))
            if self.meta.is_playlist:
                self.duration_lbl.configure(
                    text=t("media.playlist_videos_prefix", count=self.meta.entry_count or len(self.meta.entries))
                )
            else:
                dur = t("media.duration_live") if not self.meta.duration_seconds else self.meta.duration_text
                self.duration_lbl.configure(text=t("media.duration_prefix", duration=dur))
            cur_v = self.video_menu.get()
            cur_is_audio_only = any(o.is_audio_only and o.label == cur_v for o in self.meta.video_options)
            cur_is_best = any(
                (not o.is_audio_only and o.height is None and o.label == cur_v)
                for o in self.meta.video_options
            )
            for o in self.meta.video_options:
                if o.is_audio_only:
                    o.label = t("media.audio_only")
                elif self.meta.is_playlist and o.height is None:
                    o.label = t("media.quality_best")
            v_labels = [o.label for o in self.meta.video_options]
            if cur_is_audio_only:
                target_v = t("media.audio_only")
            elif self.meta.is_playlist and cur_is_best:
                target_v = t("media.quality_best")
            else:
                target_v = cur_v if cur_v in v_labels else None
            self.video_menu.set_options(v_labels, target_v)

            for a in self.meta.audio_options:
                a.label = format_audio_track_label(a)
            for s in self.meta.subtitles:
                s.label = format_subtitle_track_label(s)

        self.video_menu.apply_language(empty_text=t("unavailable"))

        a_labels = [o.label for o in self.meta.audio_options] if self.meta else None
        a_keys = [_audio_search_key(o) for o in self.meta.audio_options] if self.meta else None
        self.audio_picker.apply_language(
            title=t("media.audio_popup_title"),
            empty_text=t("unavailable"),
            none_selected_text=t("media.audio_auto"),
            labels=a_labels,
            search_keys=a_keys,
        )
        s_labels = [s.label for s in self.meta.subtitles] if self.meta else None
        s_keys = [_subtitle_search_key(s) for s in self.meta.subtitles] if self.meta else None
        self.sub_picker.apply_language(
            title=t("media.sub_popup_title"),
            empty_text=t("unavailable"),
            none_selected_text=t("media.sub_none"),
            labels=s_labels,
            search_keys=s_keys,
        )
        self._refresh_localize_availability(trigger_localize_if_on=True)

    def set_engine_ready(self, ready: bool) -> None:
        self._engine_ready = ready
        self._update_add_state()

    def set_environment(self, yt_dlp_ok: bool, aria2c_ok: bool, cookies_ok: bool) -> None:
        self._engine_ready = yt_dlp_ok
        self._aria2c_ok = aria2c_ok
        self._cookies_ok = cookies_ok
        self._update_add_state()

    @property
    def is_fetching(self) -> bool:
        return self._state == "loading"

    @property
    def is_localizing(self) -> bool:
        return self._is_localizing

    def build_current_job(self) -> DownloadJob | None:
        """Build a DownloadJob matching the current MediaCard controls, or None if unavailable."""
        if self.is_fetching or not self.meta or not self.meta.video_options:
            return None
        v = next(
            (o for o in self.meta.video_options if o.label == self.video_menu.get()),
            self.meta.video_options[0],
        )
        selected_audios = self.audio_picker.get_selected()
        if not selected_audios and self.meta.audio_options:
            selected_audios = [self.meta.audio_options[0]]
        selected_subtitles = [] if v.is_audio_only else self.sub_picker.get_selected()
        return DownloadJob(
            job_id=uuid.uuid4().hex[:8],
            url=self.meta.url,
            title=self.meta.title,
            video_option=v,
            selected_audios=selected_audios,
            selected_subtitles=selected_subtitles,
            keep_mkv=not bool(self.mkv_switch.get()),
            remove_sponsors=bool(self.sponsorblock_switch.get()),
            localize_title=bool(self.localize_title_switch.get()),
            live_status=str(getattr(self.meta, "live_status", "") or ""),
            wait_for_live_end=(str(getattr(self.meta, "live_status", "") or "") in ("is_live", "is_upcoming")),
            channel=str(getattr(self.meta, "channel", "") or ""),
            upload_date=str(getattr(self.meta, "upload_date", "") or ""),
            description=str(getattr(self.meta, "description", "") or ""),
        )

    def _update_add_state(self) -> None:
        base_ok = (
            self.meta is not None
            and bool(self.meta.video_options)
            and self._engine_ready
            and not self.is_fetching
            and not self._is_localizing
        )
        ok = base_ok
        if ok and not self.meta.is_playlist and self._is_duplicate_job is not None:
            candidate = self.build_current_job()
            if candidate is not None and self._is_duplicate_job(candidate):
                ok = False
        if self._is_localizing and not self.is_fetching:
            btn_text = t("media.localizing_title")
        elif self._playlist_wizard_step is not None and self._playlist_wizard_has_next:
            btn_text = t("media.btn.next")
        elif self.meta is not None and self.meta.live_status in ("is_live", "is_upcoming"):
            btn_text = t("media.btn.download_when_finished")
        else:
            btn_text = t("media.btn.add_queue" if self._queue_mode else "media.btn.download")
        if ok:
            self.add_btn.configure(
                text=btn_text,
                state="normal",
                fg_color=THEME["accent"],
                hover_color=THEME["accent_hover"],
                text_color=THEME["on_accent"],
            )
        else:
            self.add_btn.configure(
                text=btn_text,
                state="disabled",
                fg_color=THEME["secondary"],
                hover_color=THEME["secondary"],
                text_color=THEME["on_secondary"],
                text_color_disabled=THEME["disabled_text"],
            )
        show_apply = (
            self._playlist_wizard_step is not None
            and self._playlist_wizard_allow_apply_remaining
            and self._playlist_wizard_has_next
        )
        if show_apply:
            self.add_btn.configure(height=56)
            self.apply_remaining_btn.grid()
            if base_ok:
                self.apply_remaining_btn.configure(
                    state="normal",
                    fg_color=THEME["secondary"],
                    hover_color=THEME["secondary_hover"],
                    text_color=THEME["on_secondary"],
                )
            else:
                self.apply_remaining_btn.configure(
                    state="disabled",
                    fg_color=THEME["secondary"],
                    hover_color=THEME["secondary"],
                    text_color=THEME["on_secondary"],
                    text_color_disabled=THEME["disabled_text"],
                )
        else:
            self.apply_remaining_btn.grid_remove()
            self.add_btn.configure(height=94)

    def set_playlist_wizard_state(
        self,
        current: int | None,
        total: int | None,
        *,
        allow_apply_remaining: bool = False,
    ) -> None:
        """Toggle Individual-mode playlist wizard controls (skip button, 1 / N badge, Next label)."""
        if current is not None and total is not None and total > 0:
            self._playlist_wizard_step = (current, total)
            self._playlist_wizard_has_next = current < total
            self._playlist_wizard_allow_apply_remaining = bool(allow_apply_remaining)
            self.playlist_progress_lbl.configure(text=f"{current} / {total}")
            self.playlist_progress_lbl.grid()
            self.skip_btn.configure(state="normal")
            self.skip_btn.grid()
            self.reset_btn.configure(state="normal")
            self.reset_btn.grid()
            self._reset_tooltip.set_text(t("media.tooltip.exit_playlist"))
        else:
            self._playlist_wizard_step = None
            self._playlist_wizard_has_next = False
            self._playlist_wizard_allow_apply_remaining = False
            self.playlist_progress_lbl.grid_remove()
            self.skip_btn.grid_remove()
            self._skip_tooltip.hide()
            self._reset_tooltip.set_text(
                t("queue.btn.cancel") if self.is_fetching else t("media.tooltip.reset")
            )
        self._update_add_state()

    def _on_apply_remaining_clicked(self) -> None:
        if self.is_fetching or self._is_localizing or self.meta is None:
            return
        if self.on_apply_channel_remaining is not None:
            self.on_apply_channel_remaining()

    def _on_skip_clicked(self) -> None:
        if self.on_skip_playlist_item is not None:
            self.on_skip_playlist_item()

    def _on_close_or_reset_clicked(self) -> None:
        if self._playlist_wizard_step is not None and self.on_exit_playlist is not None:
            self.on_exit_playlist()
            return
        if self.is_fetching and self.on_cancel_fetch is not None:
            self.on_cancel_fetch()
            return
        self.reset_preview()

    def begin_loading(self, url: str) -> int:
        self._token += 1
        self._localize_gen += 1
        self._tier1_probe_gen += 1
        self._cancel_localize_poll()
        self._cancel_tier1_probe()
        self._is_localizing = False
        self._localize_toggled_while_loading = False
        self._state = "loading"
        self._last_url = url
        self._last_error = ""
        self.meta = None
        self._current_thumb_url = None
        self.localize_title_switch.configure(text=self._localize_switch_label())
        self.reset_btn.configure(state="normal")
        self.reset_btn.grid()
        if self._playlist_wizard_step is not None:
            self._reset_tooltip.set_text(t("media.tooltip.exit_playlist"))
            self.skip_btn.configure(state="normal")
            self.skip_btn.grid()
            self.playlist_progress_lbl.grid()
        else:
            self._reset_tooltip.set_text(t("queue.btn.cancel"))
        self.video_menu.set_options([])
        self.audio_picker.set_options([], [], [])
        self.sub_picker.set_options([], [], [])
        self.title_lbl.configure(text=t("media.fetching"))
        self.channel_lbl.configure(text=url)
        self.duration_lbl.configure(text="")
        self.status_lbl.configure(text="", text_color=THEME["error"])
        self.thumb.configure(image=self._placeholder)
        self.loading.grid()
        self.loading.start()
        self._update_add_state()
        return self._token

    def _stop_loading(self) -> None:
        self.loading.stop()
        self.loading.grid_remove()

    def reset_preview(self, *, clear_url: bool = True) -> None:
        """Reset loaded video preview back to the idle state and optionally clear URL entry."""
        self._token += 1
        self._localize_gen += 1
        self._tier1_probe_gen += 1
        self._cancel_localize_poll()
        self._cancel_tier1_probe()
        self._is_localizing = False
        self._localize_toggled_while_loading = False
        self._stop_loading()
        self._state = "idle"
        self._last_url = ""
        self._last_error = ""
        self.meta = None
        self._current_thumb_url = None
        self.localize_title_switch.configure(text=self._localize_switch_label())
        self.reset_btn.grid_remove()
        self._reset_tooltip.hide()
        self._reset_tooltip.set_text(t("media.tooltip.reset"))
        self._playlist_wizard_step = None
        self._playlist_wizard_has_next = False
        self._playlist_wizard_allow_apply_remaining = False
        self.apply_remaining_btn.grid_remove()
        self.skip_btn.grid_remove()
        self._skip_tooltip.hide()
        self.playlist_progress_lbl.grid_remove()
        self.title_lbl.configure(text=t("media.no_video"))
        self.channel_lbl.configure(text=t("media.paste_begin"))
        self.duration_lbl.configure(text="")
        self.status_lbl.configure(text="", text_color=THEME["error"])
        self.thumb.configure(image=self._placeholder)
        self.video_menu.set_options([])
        self.audio_picker.set_options([], [], [])
        self.sub_picker.set_options([], [], [])
        self._refresh_localize_availability()
        self._update_add_state()
        if clear_url and self.on_reset is not None:
            self.on_reset()

    def show_error(self, token: int, message: str) -> None:
        if token != self._token:
            return
        self._stop_loading()
        self._tier1_probe_gen += 1
        self._cancel_localize_poll()
        self._cancel_tier1_probe()
        self._is_localizing = False
        self._state = "error"
        self._last_error = message
        self.reset_btn.grid_remove()
        self.title_lbl.configure(text=t("media.load_error"))
        self.channel_lbl.configure(text="")
        self.status_lbl.configure(text=message, text_color=THEME["error"])
        self._update_add_state()

    def show_cancelled(self, token: int) -> None:
        if token != self._token:
            return
        self._stop_loading()
        self._tier1_probe_gen += 1
        self._cancel_localize_poll()
        self._cancel_tier1_probe()
        self._is_localizing = False
        self._state = "cancelled"
        self.reset_btn.grid_remove()
        self.title_lbl.configure(text=t("media.fetch_cancelled"))
        self.channel_lbl.configure(text=t("media.fetch_cancelled_sub"))
        self.status_lbl.configure(text="", text_color=THEME["text_muted"])
        self._update_add_state()

    def show_metadata(
        self,
        token: int,
        meta: VideoMetadata,
        *,
        tier1_probe_result: tuple[str | None, str | None] | None = None,
        tier1_checked: bool = False,
        prefetch_tier1: bool = False,
    ) -> None:
        if token != self._token:
            return
        self._stop_loading()
        self._tier1_probe_gen += 1
        self._cancel_localize_poll()
        self._cancel_tier1_probe()
        self._is_localizing = False
        self._state = "loaded"
        self.meta = meta
        self.localize_title_switch.configure(text=self._localize_switch_label())
        self.reset_btn.configure(state="normal")
        self.reset_btn.grid()
        if self._playlist_wizard_step is not None:
            self._reset_tooltip.set_text(t("media.tooltip.exit_playlist"))
            self.skip_btn.configure(state="normal")
            self.skip_btn.grid()
            self.playlist_progress_lbl.grid()
        else:
            self._reset_tooltip.set_text(t("media.tooltip.reset"))
        self.title_lbl.configure(text=meta.title)
        self.channel_lbl.configure(text=t("media.channel_prefix", channel=meta.channel))
        if meta.is_playlist:
            self.duration_lbl.configure(
                text=t("media.playlist_videos_prefix", count=meta.entry_count or len(meta.entries))
            )
        else:
            dur = t("media.duration_live") if not meta.duration_seconds else meta.duration_text
            self.duration_lbl.configure(text=t("media.duration_prefix", duration=dur))

        v_labels = [o.label for o in meta.video_options]
        self.video_menu.set_options(v_labels, v_labels[0] if v_labels else None)

        a_labels = [o.label for o in meta.audio_options]
        a_keys = [_audio_search_key(o) for o in meta.audio_options]
        self.audio_picker.set_options(meta.audio_options, a_labels, [0] if meta.audio_options else [], a_keys)

        sel_audio_langs = {a.language for a in self.audio_picker.get_selected() if a.language}
        meta.subtitles = sort_subtitle_options(
            meta.subtitles,
            original_lang=meta.original_language,
            selected_audio_langs=sel_audio_langs,
        )
        s_labels = [s.label for s in meta.subtitles]
        s_keys = [_subtitle_search_key(s) for s in meta.subtitles]
        self.sub_picker.set_options(meta.subtitles, s_labels, [], s_keys)
        self._on_video_changed(v_labels[0])

        self._update_add_state()
        toggled_during_load = self._localize_toggled_while_loading
        self._localize_toggled_while_loading = False
        should_trigger_after_refresh = False
        if bool(self.localize_title_switch.get()):
            if (
                meta.title != (meta.original_title or meta.title)
                or meta.thumbnail_url != meta.original_thumbnail_url
            ):
                self._localized_cache[(meta.url, get_language())] = (meta.title, meta.thumbnail_url)
            elif toggled_during_load:
                should_trigger_after_refresh = True
        self._current_thumb_url = None
        self._apply_thumb_url(token, meta.thumbnail_url)
        if tier1_checked and not meta.is_playlist:
            lang = get_language()
            orig_title = meta.original_title or meta.title
            t1_title, t1_thumb = tier1_probe_result if tier1_probe_result is not None else (None, None)
            if t1_title and not _titles_equivalent(t1_title, orig_title):
                self._tier1_cache.put_hit(meta.url, lang, t1_title, t1_thumb)
            else:
                self._tier1_cache.put_miss(meta.url, lang)
        self._refresh_localize_availability(
            trigger_localize_if_on=should_trigger_after_refresh,
            tier1_probe_result=tier1_probe_result,
            tier1_checked=tier1_checked,
        )
        if (
            prefetch_tier1
            and not meta.is_playlist
            and not bool(self.localize_title_switch.get())
            and not self._is_probing_tier1
        ):
            self.start_tier1_prefetch(meta)

    def _on_audio_selection_changed(self) -> None:
        if not self.meta or not self.meta.subtitles:
            self._update_add_state()
            return
        checked_codes = {s.lang_code for s in self.sub_picker.get_selected()}
        sel_audio_langs = {a.language for a in self.audio_picker.get_selected() if a.language}
        new_subs = sort_subtitle_options(
            self.meta.subtitles,
            original_lang=self.meta.original_language,
            selected_audio_langs=sel_audio_langs,
        )
        if [s.lang_code for s in new_subs] == [s.lang_code for s in self.meta.subtitles]:
            self._update_add_state()
            return
        self.meta.subtitles = new_subs
        s_labels = [s.label for s in new_subs]
        s_keys = [_subtitle_search_key(s) for s in new_subs]
        default_indices = [i for i, s in enumerate(new_subs) if s.lang_code in checked_codes]
        self.sub_picker.set_options(new_subs, s_labels, default_indices, s_keys)
        self._on_video_changed()

    def _on_video_changed(self, _value: str = "") -> None:
        if not self.meta:
            self._update_add_state()
            return
        selected_label = self.video_menu.get()
        v = next((o for o in self.meta.video_options if o.label == selected_label), None)
        is_audio_only = bool(v and v.is_audio_only)
        self.sub_picker.set_disabled(is_audio_only or not self.meta.subtitles)
        self._update_add_state()

    def _load_thumb(self, token: int, url: str) -> None:
        try:
            r = requests.get(url, timeout=15)
            r.raise_for_status()
            img = Image.open(io.BytesIO(r.content)).convert("RGB")
            img.thumbnail((640, 360))
            w, h = img.size
            target_h = int(w * 9 / 16)
            if target_h < h:
                top = (h - target_h) // 2
                img = img.crop((0, top, w, top + target_h))
            img = img.resize(THUMB_SIZE, Image.LANCZOS)
        except Exception:
            return

        def apply() -> None:
            if token != self._token:
                return
            img_ctk = ctk.CTkImage(img, size=THUMB_SIZE)
            self._thumb_cache[url] = img_ctk
            if self._current_thumb_url not in (None, url):
                return
            self._thumb_img = img_ctk
            self.thumb.configure(image=img_ctk)

        self.ui_call(apply)

    def update_playlist_batch_tracks(
        self,
        token: int,
        audio_options: list[AudioTrackOption],
        subtitles: list[SubtitleTrackOption],
    ) -> None:
        """Populate real audio/subtitle tracks probed from the first selected /show/ episode."""
        if token != self._token or self._state != "loaded" or self.meta is None or not self.meta.is_playlist:
            return
        if audio_options:
            prev_selected = self.audio_picker.get_selected()
            prev_langs = {a.language for a in prev_selected if a.language}
            prev_has_default = any(not a.language for a in prev_selected)
            self.meta.audio_options = list(audio_options)
            a_labels = [o.label for o in self.meta.audio_options]
            a_keys = [_audio_search_key(o) for o in self.meta.audio_options]
            default_indices = [
                i
                for i, o in enumerate(self.meta.audio_options)
                if (o.language and o.language in prev_langs) or (not o.language and prev_has_default)
            ]
            if not default_indices:
                default_indices = [0]
            self.audio_picker.set_options(self.meta.audio_options, a_labels, default_indices, a_keys)

        checked_sub_codes = {s.lang_code for s in self.sub_picker.get_selected()}
        sel_audio_langs = {a.language for a in self.audio_picker.get_selected() if a.language}
        self.meta.subtitles = sort_subtitle_options(
            list(subtitles),
            original_lang=self.meta.original_language,
            selected_audio_langs=sel_audio_langs,
        )
        s_labels = [s.label for s in self.meta.subtitles]
        s_keys = [_subtitle_search_key(s) for s in self.meta.subtitles]
        sub_indices = [i for i, s in enumerate(self.meta.subtitles) if s.lang_code in checked_sub_codes]
        self.sub_picker.set_options(self.meta.subtitles, s_labels, sub_indices, s_keys)
        self._on_video_changed()

    def get_batch_preset(self) -> dict:
        """Return currently chosen quality/audio/subtitles/MKV settings as a batch preset."""
        keep_mkv = not bool(self.mkv_switch.get())
        remove_sponsors = bool(self.sponsorblock_switch.get())
        localize_title = bool(self.localize_title_switch.get())
        if self.meta is not None:
            selected_label = self.video_menu.get()
            v = next((o for o in self.meta.video_options if o.label == selected_label), self.meta.video_options[0])
            sel_audios = self.audio_picker.get_selected()
            audio_langs = list(dict.fromkeys(a.language for a in sel_audios if a.language))
            include_default_audio = any(not a.language for a in sel_audios)
            subtitles = [] if v.is_audio_only else list(self.sub_picker.get_selected())
            return {
                "height": v.height,
                "is_audio_only": v.is_audio_only,
                "quality_label": v.label,
                "audio_langs": audio_langs,
                "include_default_audio": include_default_audio,
                "selected_audios": list(sel_audios),
                "subtitles": subtitles,
                "keep_mkv": keep_mkv,
                "remove_sponsors": remove_sponsors,
                "localize_title": localize_title,
            }
        return {
            "height": None,
            "is_audio_only": False,
            "quality_label": t("media.quality_best"),
            "audio_langs": [],
            "include_default_audio": True,
            "selected_audios": [],
            "subtitles": [],
            "keep_mkv": keep_mkv,
            "remove_sponsors": remove_sponsors,
            "localize_title": localize_title,
        }

    def _add(self) -> None:
        if self._is_localizing or not self.meta:
            return
        if self.meta.is_playlist:
            if self.on_add_playlist_batch is not None:
                self.on_add_playlist_batch(list(self.meta.entries), self.get_batch_preset())
            return
        job = self.build_current_job()
        if job is None:
            return
        if self._is_duplicate_job is not None and self._is_duplicate_job(job):
            self._update_add_state()
            return
        self.on_add(job, self.meta.has_separate_audio)

    def shutdown(self) -> None:
        self._localize_gen += 1
        self._tier1_probe_gen += 1
        self._is_localizing = False
        self._cancel_localize_poll()
        self._cancel_tier1_probe()
        self._reset_tooltip.hide()
        self._skip_tooltip.hide()
        self.video_menu._destroy_popup()
        self.audio_picker._destroy_popup()
        self.sub_picker._destroy_popup()
        try:
            _MediaDropdownBase.cleanup_root(self.winfo_toplevel())
        except Exception:
            pass
