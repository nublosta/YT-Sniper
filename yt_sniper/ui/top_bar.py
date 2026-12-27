from __future__ import annotations

import shutil
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Callable

import customtkinter as ctk

from ..bridge import BridgeStatus
from ..config import THEME, AppConfig, is_dark_theme
from ..engine import YTDLPEngine
from ..i18n import SUPPORTED_LANGUAGES, code_from_label, get_language_label, t


class _HoverTooltip:
    """Lightweight borderless tooltip shown below a widget on mouse hover."""

    _active_tips: set[_HoverTooltip] = set()
    _bound_roots: set[int] = set()

    def __init__(
        self,
        widget: tk.Misc,
        wraplength: int = 0,
        bounds_widget: tk.Misc | None = None,
        extra_widgets: tuple[tk.Misc, ...] = (),
        place_right: bool = False,
    ) -> None:
        self._widget = widget
        self._extra_widgets = tuple(extra_widgets)
        self._text = ""
        self._wraplength = wraplength
        self._bounds_widget = bounds_widget
        self._place_right = bool(place_right)
        self._win: tk.Toplevel | None = None
        self._poll_after_id: str | None = None
        self._hide_after_id: str | None = None
        self._last_geometry: tuple[int, int, int, int] | None = None
        self._hover_targets: tuple[tk.Misc, ...] = (widget, *self._extra_widgets)
        for target in self._hover_targets:
            target.bind("<Enter>", self._on_enter, add="+")
            target.bind("<Leave>", self._schedule_hide, add="+")
            target.bind("<ButtonPress>", self.hide, add="+")
            target.bind("<Button-1>", self.hide, add="+")
            target.bind("<Destroy>", self.hide, add="+")
            # CustomTkinter buttons/labels dispatch events to internal canvas/label children.
            for attr in ("_canvas", "_text_label", "_image_label"):
                child = getattr(target, attr, None)
                if child is not None:
                    try:
                        child.bind("<Enter>", self._on_enter, add="+")
                        child.bind("<Leave>", self._schedule_hide, add="+")
                        child.bind("<ButtonPress>", self.hide, add="+")
                        child.bind("<Button-1>", self.hide, add="+")
                    except Exception:
                        pass

    @classmethod
    def _ensure_root_bindings(cls, widget: tk.Misc) -> None:
        try:
            root = widget.winfo_toplevel()
        except Exception:
            return
        rid = id(root)
        if rid in cls._bound_roots:
            return
        cls._bound_roots.add(rid)
        try:
            root.bind("<FocusOut>", lambda _e, r=root: cls.hide_for_parent(r), add="+")
            root.bind("<Unmap>", lambda _e, r=root: cls.hide_for_parent(r), add="+")
        except Exception:
            cls._bound_roots.discard(rid)

    @classmethod
    def hide_for_parent(cls, parent: tk.Misc | None = None) -> None:
        """Hide all active tooltips belonging to parent (or all if parent is None)."""
        for tip in list(cls._active_tips):
            if parent is not None:
                try:
                    if tip._widget.winfo_toplevel() is not parent:
                        continue
                except Exception:
                    pass
            tip.hide()

    def set_text(self, text: str) -> None:
        self._text = text

    def _pointer_over_target(self) -> bool:
        try:
            px, py = self._widget.winfo_pointerxy()
        except Exception:
            return False
        for target in self._hover_targets:
            try:
                if not target.winfo_exists() or not target.winfo_ismapped():
                    continue
                x1 = target.winfo_rootx()
                y1 = target.winfo_rooty()
                x2 = x1 + target.winfo_width()
                y2 = y1 + target.winfo_height()
                if x1 <= px <= x2 and y1 <= py <= y2:
                    return True
            except Exception:
                continue
        return False

    def _check_still_valid(self) -> None:
        self._poll_after_id = None
        if self._win is None:
            return
        try:
            if not self._widget.winfo_exists() or not self._widget.winfo_ismapped():
                self.hide()
                return
            root = self._widget.winfo_toplevel()
            if not root.winfo_exists() or not root.winfo_viewable():
                self.hide()
                return
            if int(getattr(root, "_modal_block_depth", 0)) > 0:
                self.hide()
                return
            if root.focus_displayof() is None:
                self.hide()
                return
        except Exception:
            self.hide()
            return
        if not self._pointer_over_target():
            self.hide()
            return
        try:
            self._poll_after_id = self._widget.after(120, self._check_still_valid)
        except Exception:
            self.hide()

    def _cancel_hide_timer(self) -> None:
        if self._hide_after_id is not None:
            try:
                self._widget.after_cancel(self._hide_after_id)
            except Exception:
                pass
            self._hide_after_id = None

    def _on_enter(self, _event=None) -> None:
        self._cancel_hide_timer()
        if self._win is not None:
            try:
                if self._win.winfo_exists():
                    return
            except Exception:
                pass
        self._show()

    def _schedule_hide(self, _event=None) -> None:
        self._cancel_hide_timer()
        if self._win is None:
            return
        try:
            self._hide_after_id = self._widget.after(60, self._check_leave_hide)
        except Exception:
            self.hide()

    def _check_leave_hide(self) -> None:
        self._hide_after_id = None
        if self._win is None:
            return
        if self._pointer_over_target():
            return
        self.hide()

    def _show(self, _event=None) -> None:
        if not self._text:
            return
        self._cancel_hide_timer()
        if self._win is not None:
            try:
                if self._win.winfo_exists():
                    return
            except Exception:
                pass
        self.hide()
        try:
            root = self._widget.winfo_toplevel()
            if int(getattr(root, "_modal_block_depth", 0)) > 0:
                return
            self._ensure_root_bindings(self._widget)
            win = tk.Toplevel(self._widget)
            win.wm_overrideredirect(True)
            win.attributes("-topmost", True)
            win.configure(bg=THEME["border"], cursor="arrow")
            inner = tk.Frame(win, bg=THEME["surface"], padx=6, pady=3, cursor="arrow")
            inner.pack(padx=1, pady=1)
            tk.Label(
                inner,
                text=self._text,
                justify="left",
                wraplength=self._wraplength,
                bg=THEME["surface"],
                fg=THEME["text"],
                font=("Consolas", 8),
                cursor="arrow",
            ).pack()
            win.update_idletasks()
            tip_w = win.winfo_reqwidth()
            tip_h = win.winfo_reqheight()
            if self._place_right:
                anchor = self._extra_widgets[-1] if self._extra_widgets else self._widget
                x = anchor.winfo_rootx() + anchor.winfo_width() + 10
                y = anchor.winfo_rooty() + (anchor.winfo_height() - tip_h) // 2
            else:
                x = self._widget.winfo_rootx()
                y = self._widget.winfo_rooty() + self._widget.winfo_height() + 10
            if self._bounds_widget is not None:
                try:
                    if self._bounds_widget.winfo_exists() and self._bounds_widget.winfo_width() > 1:
                        bx = self._bounds_widget.winfo_rootx()
                        bw = self._bounds_widget.winfo_width()
                        left = bx + 8
                        right = bx + bw - 8
                        max_x = max(left, right - tip_w)
                        x = max(left, min(x, max_x))
                except Exception:
                    pass
            screen_w = self._widget.winfo_screenwidth()
            screen_h = self._widget.winfo_screenheight()
            if screen_w > 1:
                x = max(0, min(x, max(0, screen_w - tip_w - 8)))
            if screen_h > 1 and y + tip_h > screen_h - 8:
                y = max(0, self._widget.winfo_rooty() - tip_h - 10)
            y = max(0, y)
            win.wm_geometry(f"+{x}+{y}")
            self._last_geometry = (x, y, tip_w, tip_h)
            self._win = win
            _HoverTooltip._active_tips.add(self)
            self._poll_after_id = self._widget.after(120, self._check_still_valid)
        except Exception:
            self._win = None
            _HoverTooltip._active_tips.discard(self)

    def hide(self, _event=None) -> None:
        self._cancel_hide_timer()
        if self._poll_after_id is not None:
            try:
                self._widget.after_cancel(self._poll_after_id)
            except Exception:
                pass
            self._poll_after_id = None
        _HoverTooltip._active_tips.discard(self)
        if self._win is not None:
            try:
                if self._win.winfo_exists():
                    self._win.destroy()
            except Exception:
                pass
            self._win = None


def make_theme_toggle_images(
    color: str | None = None,
    size: int = 16,
) -> tuple[ctk.CTkImage, ctk.CTkImage]:
    """Render crisp transparent RGBA (moon, sun) CTkImages with Pillow."""
    import math
    from PIL import Image, ImageDraw

    fill_color = THEME["text"] if color is None else color
    hi = size * 4

    # Crescent moon using an alpha mask cutout.
    moon_mask = Image.new("L", (hi, hi), 0)
    md = ImageDraw.Draw(moon_mask)
    md.ellipse((hi * 0.16, hi * 0.14, hi * 0.84, hi * 0.82), fill=255)
    md.ellipse((hi * 0.36, hi * 0.08, hi * 0.96, hi * 0.68), fill=0)
    moon_img = Image.new("RGBA", (hi, hi), fill_color)
    moon_img.putalpha(moon_mask)
    moon_img = moon_img.resize((size, size), Image.Resampling.LANCZOS)

    # Sun: center circle plus 8 short radial rays.
    sun_img = Image.new("RGBA", (hi, hi), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sun_img)
    cx = cy = hi * 0.50
    r_core = hi * 0.19
    sd.ellipse((cx - r_core, cy - r_core, cx + r_core, cy + r_core), fill=fill_color)
    r_in = hi * 0.30
    r_out = hi * 0.43
    ray_w = max(3, int(round(hi * 0.085)))
    for i in range(8):
        angle = i * (math.pi / 4.0)
        x1 = cx + math.cos(angle) * r_in
        y1 = cy + math.sin(angle) * r_in
        x2 = cx + math.cos(angle) * r_out
        y2 = cy + math.sin(angle) * r_out
        sd.line((x1, y1, x2, y2), fill=fill_color, width=ray_w)
        cap_r = ray_w * 0.5
        sd.ellipse((x1 - cap_r, y1 - cap_r, x1 + cap_r, y1 + cap_r), fill=fill_color)
        sd.ellipse((x2 - cap_r, y2 - cap_r, x2 + cap_r, y2 + cap_r), fill=fill_color)
    sun_img = sun_img.resize((size, size), Image.Resampling.LANCZOS)

    return (
        ctk.CTkImage(light_image=moon_img, dark_image=moon_img, size=(size, size)),
        ctk.CTkImage(light_image=sun_img, dark_image=sun_img, size=(size, size)),
    )


def make_chevron_images(
    color: str | None = None,
    size: int = 12,
) -> tuple[ctk.CTkImage, ctk.CTkImage]:
    """Render crisp transparent RGBA (closed, open) chevron CTkImages with Pillow."""
    from PIL import Image, ImageDraw

    fill_color = THEME["text_muted"] if color is None else color
    hi = size * 4
    # Closed (right-pointing triangle)
    img_closed = Image.new("RGBA", (hi, hi), (0, 0, 0, 0))
    dc = ImageDraw.Draw(img_closed)
    dc.polygon([(hi * 0.30, hi * 0.16), (hi * 0.78, hi * 0.50), (hi * 0.30, hi * 0.84)], fill=fill_color)
    img_closed = img_closed.resize((size, size), Image.Resampling.LANCZOS)

    # Open (down-pointing triangle)
    img_open = Image.new("RGBA", (hi, hi), (0, 0, 0, 0))
    do = ImageDraw.Draw(img_open)
    do.polygon([(hi * 0.16, hi * 0.30), (hi * 0.84, hi * 0.30), (hi * 0.50, hi * 0.78)], fill=fill_color)
    img_open = img_open.resize((size, size), Image.Resampling.LANCZOS)

    return (
        ctk.CTkImage(light_image=img_closed, dark_image=img_closed, size=(size, size)),
        ctk.CTkImage(light_image=img_open, dark_image=img_open, size=(size, size)),
    )


def _widget_inside_container(widget: tk.Misc | None, container: tk.Misc | None) -> bool:
    if widget is None or container is None:
        return False
    try:
        wp = str(widget)
        cp = str(container)
        return wp == cp or wp.startswith(cp + ".")
    except Exception:
        return False


class LanguageDropdownButton(ctk.CTkFrame):
    """Custom dark rounded dropdown selector for UI language switching."""

    _active_instance: LanguageDropdownButton | None = None
    _bound_roots: set[int] = set()
    _focus_after_ids: dict[int, str] = {}

    def __init__(
        self,
        master,
        values: list[str],
        *,
        width: int = 148,
        height: int = 30,
        command: Callable[[str], None] | None = None,
    ) -> None:
        self._values = list(values)
        self._value = self._values[0] if self._values else ""
        self._on_select = command
        self._popup: ctk.CTkFrame | None = None
        self._option_buttons: list[tuple[str, ctk.CTkButton]] = []
        self._active_idx: int = 0
        self._is_open: bool = False
        self._open_root_geom: tuple[int, int, int, int] | None = None
        self._base_fg_color = THEME["surface_alt"]
        self._hover_fg_color = THEME["secondary_hover"]
        self._base_border_color = THEME["border"]
        self._popup_logical_size: tuple[int, int] = (0, 0)
        self._chev_closed, self._chev_open = make_chevron_images(THEME["text_muted"], size=12)
        super().__init__(
            master,
            width=width,
            height=height,
            corner_radius=8,
            fg_color=self._base_fg_color,
            border_width=2,
            border_color=self._base_border_color,
        )
        self.grid_propagate(False)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)

        self._text_lbl = ctk.CTkLabel(
            self,
            text=self._display_text(),
            anchor="w",
            fg_color="transparent",
            text_color=THEME["text"],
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
        self._chev_lbl.grid(row=0, column=1, sticky="e", padx=(4, 10))

        tk.Frame.configure(self, takefocus=1)
        self.configure(cursor="hand2")
        self._text_lbl.configure(cursor="hand2")
        self._chev_lbl.configure(cursor="hand2")

        for part in (self, self._text_lbl, self._chev_lbl):
            part.bind("<Enter>", lambda _e: self._set_hovered(True), add="+")
            part.bind("<Leave>", lambda _e: self._set_hovered(False), add="+")
            part.bind("<Button-1>", self._on_trigger_click, add="+")
        self.bind("<FocusIn>", lambda _e: self._set_focus_ring(True), add="+")
        self.bind("<FocusOut>", lambda _e: self._set_focus_ring(False), add="+")
        self.bind("<Return>", lambda _e: (self._toggle_popup(), "break")[1])
        self.bind("<KP_Enter>", lambda _e: (self._toggle_popup(), "break")[1])
        self.bind("<space>", lambda _e: (self._toggle_popup(), "break")[1])

    def _on_trigger_click(self, _event=None) -> str:
        self._toggle_popup()
        return "break"

    def _set_hovered(self, hovered: bool) -> None:
        try:
            super().configure(fg_color=self._hover_fg_color if hovered else self._base_fg_color)
        except Exception:
            pass

    def _set_focus_ring(self, focused: bool) -> None:
        try:
            super().configure(
                border_color=THEME["focus_ring"] if focused else self._base_border_color
            )
        except Exception:
            pass

    def apply_theme(self) -> None:
        self._destroy_popup()
        self._base_fg_color = THEME["surface_alt"]
        self._hover_fg_color = THEME["secondary_hover"]
        self._base_border_color = THEME["border"]
        self._chev_closed, self._chev_open = make_chevron_images(THEME["text_muted"], size=12)
        super().configure(fg_color=self._base_fg_color, border_color=self._base_border_color)
        self._text_lbl.configure(text_color=THEME["text"])
        self._chev_lbl.configure(image=self._chev_open if self._is_open else self._chev_closed)

    def invoke(self) -> None:
        self._toggle_popup()

    def cget(self, attribute_name: str):
        if attribute_name == "text":
            return self._display_text()
        if attribute_name == "state":
            return "normal"
        if attribute_name == "image":
            return self._chev_lbl.cget("image")
        return super().cget(attribute_name)

    def _display_text(self) -> str:
        return self._value

    def _update_label(self) -> None:
        self._text_lbl.configure(text=self._display_text())
        self._chev_lbl.configure(image=self._chev_open if self._is_open else self._chev_closed)

    def get(self) -> str:
        return self._value

    def set(self, value: str) -> None:
        self._value = str(value)
        self._update_label()

    @classmethod
    def close_active(cls) -> None:
        active = cls._active_instance
        if active is not None:
            active.close_popup()

    @classmethod
    def _ensure_root_bindings(cls, root: tk.Misc) -> None:
        rid = id(root)
        if rid in cls._bound_roots:
            return
        cls._bound_roots.add(rid)
        root.bind("<Button-1>", cls._on_root_click, add="+")
        root.bind("<Escape>", cls._on_root_escape, add="+")
        root.bind("<FocusOut>", cls._on_root_focus_out, add="+")
        root.bind("<Configure>", cls._on_root_configure, add="+")

    @classmethod
    def _on_root_click(cls, event) -> None:
        active = cls._active_instance
        if active is None or not active._is_open or active._popup is None:
            return
        if _widget_inside_container(event.widget, active._popup) or _widget_inside_container(
            event.widget, active
        ):
            return
        active.close_popup()

    @classmethod
    def _on_root_escape(cls, _event=None) -> None:
        active = cls._active_instance
        if active is not None and active._is_open:
            active.close_popup(restore_focus=True)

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
            cls._focus_after_ids[rid] = root.after(
                20, lambda r=root, k=rid: cls._check_focus_lost(r, k)
            )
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
            not _widget_inside_container(focused, active._popup)
            and not _widget_inside_container(focused, active)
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
        if (event.x, event.y, event.width, event.height) != active._open_root_geom:
            active.close_popup()

    def _get_scale(self) -> float:
        try:
            return float(self._get_widget_scaling()) or 1.0
        except Exception:
            return 1.0

    def _highlight_option(self, idx: int) -> None:
        if not self._option_buttons:
            return
        target = idx % len(self._option_buttons)
        self._active_idx = target
        for i, (val, btn) in enumerate(self._option_buttons):
            is_active = i == target
            is_current = val == self._value
            btn.configure(
                fg_color=THEME["popup_hover"] if (is_active or is_current) else "transparent",
                border_color=THEME["focus_ring"] if is_active else THEME["popup_bg"],
                border_width=1,
            )

    def _select_value(self, value: str) -> None:
        self.close_popup(restore_focus=True)
        self.set(value)
        if self._on_select is not None:
            self._on_select(value)

    def _refresh_option_styles(self) -> None:
        for val, btn in self._option_buttons:
            is_current = val == self._value
            prefix = "✓ " if is_current else "   "
            btn.configure(
                text=f"{prefix}{val}",
                text_color=THEME["accent"] if is_current else THEME["text"],
                font=ctk.CTkFont(size=12, weight="bold" if is_current else "normal"),
            )

    def _build_popup(self) -> None:
        if self._popup is not None and self._popup.winfo_exists():
            self._refresh_option_styles()
            return
        if not self._values:
            return
        root = self.winfo_toplevel()
        self._ensure_root_bindings(root)
        scale = self._get_scale()
        btn_w = int(round(self.winfo_width() / scale)) if self.winfo_width() > 1 else 148
        # Ensure all 9 native language names (e.g. Bahasa Indonesia, Português (BR)) fit cleanly.
        logical_w = max(btn_w, 178)
        row_h = 28
        logical_h = len(self._values) * (row_h + 2) + 12

        popup = ctk.CTkFrame(
            root,
            width=logical_w,
            height=logical_h,
            fg_color=THEME["popup_bg"],
            border_width=1,
            border_color=THEME["popup_border"],
            corner_radius=10,
        )
        popup.pack_propagate(False)
        # Keep popup offscreen while populating children so no black frame flashes on open.
        popup.place(x=-9999, y=-9999)

        self._option_buttons = []
        for idx, val in enumerate(self._values):
            is_current = val == self._value
            prefix = "✓ " if is_current else "   "
            btn = ctk.CTkButton(
                popup,
                text=f"{prefix}{val}",
                height=row_h,
                corner_radius=6,
                anchor="w",
                border_width=1,
                border_color=THEME["popup_bg"],
                fg_color=THEME["popup_hover"] if is_current else "transparent",
                hover_color=THEME["popup_hover"],
                text_color=THEME["accent"] if is_current else THEME["text"],
                font=ctk.CTkFont(size=12, weight="bold" if is_current else "normal"),
                command=lambda v=val: self._select_value(v),
            )
            btn.pack(fill="x", padx=5, pady=(5 if idx == 0 else 1, 5 if idx == len(self._values) - 1 else 1))
            btn.bind("<Enter>", lambda _e, i=idx: self._highlight_option(i))
            btn.bind(
                "<Up>",
                lambda _e, i=idx: (
                    self._highlight_option(i - 1),
                    self._option_buttons[self._active_idx][1].focus_set(),
                    "break",
                )[2],
            )
            btn.bind(
                "<Down>",
                lambda _e, i=idx: (
                    self._highlight_option(i + 1),
                    self._option_buttons[self._active_idx][1].focus_set(),
                    "break",
                )[2],
            )
            btn.bind("<Return>", lambda _e, v=val: (self._select_value(v), "break")[1])
            btn.bind("<KP_Enter>", lambda _e, v=val: (self._select_value(v), "break")[1])
            btn.bind("<space>", lambda _e, v=val: (self._select_value(v), "break")[1])
            btn.bind("<Escape>", lambda _e: (self.close_popup(restore_focus=True), "break")[1])
            self._option_buttons.append((val, btn))

        popup.update_idletasks()
        popup.place_forget()
        self._popup = popup
        self._popup_logical_size = (logical_w, logical_h)

    def _destroy_popup(self) -> None:
        self.close_popup()
        if self._popup is not None:
            try:
                if self._popup.winfo_exists():
                    self._popup.destroy()
            except Exception:
                pass
            self._popup = None
        self._option_buttons = []

    def close_popup(self, *, restore_focus: bool = False) -> None:
        was_open = self._is_open
        if LanguageDropdownButton._active_instance is self:
            LanguageDropdownButton._active_instance = None
        self._is_open = False
        self._open_root_geom = None
        if self._popup is not None:
            try:
                if self._popup.winfo_exists():
                    self._popup.place_forget()
            except Exception:
                pass
        if was_open:
            try:
                if self.winfo_exists():
                    self._update_label()
            except Exception:
                pass
            if restore_focus:
                try:
                    self.focus_set()
                except Exception:
                    pass

    def _toggle_popup(self) -> None:
        if self._is_open:
            self.close_popup(restore_focus=True)
            return
        if not self._values:
            return
        root = self.winfo_toplevel()
        self._ensure_root_bindings(root)
        active = LanguageDropdownButton._active_instance
        if active is not None and active is not self:
            active.close_popup()
        self._build_popup()
        assert self._popup is not None
        try:
            self.update_idletasks()
            root.update_idletasks()
        except Exception:
            pass
        scale = self._get_scale()
        logical_w, logical_h = self._popup_logical_size
        px_w = int(round(logical_w * scale))
        px_x = self.winfo_rootx() - root.winfo_rootx()
        px_y = self.winfo_rooty() - root.winfo_rooty() + self.winfo_height() + int(round(4 * scale))
        root_w = root.winfo_width()
        margin = int(round(8 * scale))
        if root_w > 0 and px_x + px_w > root_w - margin:
            px_x = max(margin, root_w - px_w - margin)
        self._open_root_geom = (root.winfo_x(), root.winfo_y(), root.winfo_width(), root.winfo_height())
        self._is_open = True
        LanguageDropdownButton._active_instance = self
        self._update_label()
        self._popup.update_idletasks()
        self._popup.place(x=px_x / scale, y=px_y / scale)
        self._popup.lift()
        try:
            cur_idx = self._values.index(self._value)
        except ValueError:
            cur_idx = 0
        self._highlight_option(cur_idx)
        try:
            self._option_buttons[cur_idx][1].focus_set()
        except Exception:
            pass


class TopBar(ctk.CTkFrame):
    def __init__(
        self,
        master,
        config: AppConfig,
        engine: YTDLPEngine,
        ui_call: Callable[[Callable], None],
        on_log: Callable[[str], None],
        on_status_changed: Callable[[], None],
        on_open_tools: Callable[[], None] | None = None,
        on_open_console: Callable[[], None] | None = None,
        on_language_changed: Callable[[str], None] | None = None,
        on_update_bridge: Callable[[], None] | None = None,
        on_theme_changed: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__(master, fg_color=THEME["surface"], corner_radius=12,
                         border_width=1, border_color=THEME["border"])
        self.app_config = config
        self.engine = engine
        self.ui_call = ui_call
        self.on_log = on_log
        self.on_status_changed = on_status_changed
        self.on_open_tools = on_open_tools
        self.on_open_console = on_open_console
        self.on_language_changed = on_language_changed
        self.on_update_bridge = on_update_bridge
        self.on_theme_changed = on_theme_changed
        self._bridge_status: BridgeStatus | None = None
        self._console_error_indicator: bool = False
        self._console_error_count: int = 0

        self.columnconfigure(1, weight=1)
        brand = ctk.CTkFrame(self, fg_color="transparent")
        brand.grid(row=0, column=0, padx=(16, 12), pady=10, sticky="w")
        self.brand_lbl = ctk.CTkLabel(
            brand,
            text="YT-SNIPER",
            font=ctk.CTkFont(size=20, weight="bold"),
            text_color=THEME["accent"],
        )
        self.brand_lbl.pack(anchor="w")
        self.subtitle_lbl = ctk.CTkLabel(
            brand, text=t("top.subtitle"), font=ctk.CTkFont(size=11), text_color=THEME["text_muted"]
        )
        self.subtitle_lbl.pack(anchor="w")

        status_wrap = ctk.CTkFrame(self, fg_color="transparent")
        status_wrap.grid(row=0, column=1, padx=6, pady=10, sticky="w")
        self.status_pill = ctk.CTkLabel(
            status_wrap,
            text="",
            corner_radius=10,
            height=28,
            padx=12,
            font=ctk.CTkFont(size=12, weight="bold"),
            cursor="hand2",
        )
        self.status_pill.pack(side="left")
        self.status_pill.bind("<Button-1>", lambda _e: self._open_tools())
        self._tooltip = _HoverTooltip(self.status_pill)

        self.update_bridge_btn = ctk.CTkButton(
            status_wrap,
            text=t("top.btn.update_bridge"),
            height=28,
            width=124,
            corner_radius=10,
            fg_color=THEME["coral"],
            hover_color=THEME["coral_hover"],
            text_color=THEME["on_coral"],
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self._on_update_bridge_clicked,
        )
        self._bridge_tooltip = _HoverTooltip(self.update_bridge_btn)

        actions = ctk.CTkFrame(self, fg_color="transparent")
        actions.grid(row=0, column=2, padx=(6, 16), pady=10, sticky="e")
        self._moon_icon, self._sun_icon = make_theme_toggle_images(THEME["text"], size=16)
        self.theme_btn = ctk.CTkButton(
            actions,
            text="",
            width=30,
            height=30,
            corner_radius=8,
            border_width=2,
            border_color=THEME["border"],
            fg_color=THEME["surface_alt"],
            hover_color=THEME["secondary_hover"],
            image=self._moon_icon if is_dark_theme() else self._sun_icon,
            command=self._toggle_theme,
        )
        self.theme_btn.pack(side="left", padx=(0, 8))
        self._refresh_theme_button()

        self.lang_menu = LanguageDropdownButton(
            actions,
            values=[lbl for _, lbl in SUPPORTED_LANGUAGES],
            width=148,
            height=30,
            command=self._on_lang_selected,
        )
        self.lang_menu.set(get_language_label())
        self.lang_menu.pack(side="left", padx=(0, 8))

        self.tools_btn = ctk.CTkButton(
            actions,
            text=t("top.btn.tools_cookies"),
            width=140,
            height=30,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            text_color=THEME["on_secondary"],
            command=self._open_tools,
        )
        self.tools_btn.pack(side="left", padx=(0, 8))
        self._tools_tooltip = _HoverTooltip(self.tools_btn)
        self._tools_tooltip.set_text("Ctrl+T")

        self.console_btn = ctk.CTkButton(
            actions,
            text=t("top.btn.console"),
            width=96,
            height=30,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            text_color=THEME["on_secondary"],
            command=self._open_console,
        )
        self._console_btn_default_text_color = THEME["on_secondary"]
        self._console_btn_default_border_color = THEME["border"]
        self.console_btn.pack(side="left")
        self._console_tooltip = _HoverTooltip(self.console_btn)
        self._console_tooltip.set_text("Ctrl+L")

        self.refresh()

    # ---------------------------------------------------------------- actions
    def _open_tools(self) -> None:
        self._tooltip.hide()
        if self.on_open_tools is not None:
            self.on_open_tools()

    def _open_console(self) -> None:
        self._tooltip.hide()
        if self.on_open_console is not None:
            self.on_open_console()

    def _on_update_bridge_clicked(self) -> None:
        self._bridge_tooltip.hide()
        if self.on_update_bridge is not None:
            self.on_update_bridge()

    def _refresh_bridge_tooltip(self) -> None:
        status = self._bridge_status
        if status is None or not status.needs_update:
            self._bridge_tooltip.set_text("")
            return
        if status.reason == "streamgrab_outdated":
            tip = t("top.tooltip.bridge_streamgrab_outdated", min_version=status.min_streamgrab_version)
        elif status.reason == "bridge_version_mismatch":
            tip = t("top.tooltip.bridge_version_mismatch", bridge_version=status.expected_bridge_version)
        else:
            tip = t("top.tooltip.bridge_out_of_sync")
        self._bridge_tooltip.set_text(tip)

    def set_bridge_status(self, status: BridgeStatus | None) -> None:
        self._bridge_status = status
        if status is not None and status.needs_update:
            self.update_bridge_btn.configure(
                text=t("top.btn.update_bridge"),
                fg_color=THEME["coral"],
                hover_color=THEME["coral_hover"],
            )
            self._refresh_bridge_tooltip()
            if not self.update_bridge_btn.winfo_manager():
                self.update_bridge_btn.pack(side="left", padx=(8, 0))
        else:
            self._bridge_tooltip.hide()
            self._bridge_tooltip.set_text("")
            if self.update_bridge_btn.winfo_manager():
                self.update_bridge_btn.pack_forget()

    @property
    def console_error_count(self) -> int:
        return self._console_error_count

    @property
    def has_console_error_indicator(self) -> bool:
        return self._console_error_indicator

    def _refresh_console_btn(self) -> None:
        if self._console_error_count > 0:
            self.console_btn.configure(
                text=t("console.errors_count", count=self._console_error_count),
                text_color=THEME["error"],
                width=96,
                border_width=1,
                border_color=THEME["error"],
            )
        else:
            self.console_btn.configure(
                text=t("top.btn.console"),
                text_color=self._console_btn_default_text_color,
                width=96,
                border_width=0,
                border_color=self._console_btn_default_border_color,
            )

    def set_console_error_count(self, count: int) -> None:
        n = max(0, int(count))
        if n == self._console_error_count:
            return
        self._console_error_count = n
        self._console_error_indicator = n > 0
        self._refresh_console_btn()

    def set_console_error_indicator(self, has_error: bool) -> None:
        self.set_console_error_count(max(1, self._console_error_count) if has_error else 0)

    def _toggle_theme(self) -> None:
        next_mode = "light" if is_dark_theme() else "dark"
        if self.on_theme_changed is not None:
            self.on_theme_changed(next_mode)

    def _refresh_theme_button(self) -> None:
        dark = is_dark_theme()
        self.theme_btn.configure(
            image=self._moon_icon if dark else self._sun_icon,
            fg_color=THEME["surface_alt"],
            hover_color=THEME["secondary_hover"],
            border_color=THEME["border"],
        )

    def _on_lang_selected(self, label: str) -> None:
        code = code_from_label(label)
        if self.on_language_changed is not None:
            self.on_language_changed(code)

    # ------------------------------------------------------------------ status
    def apply_language(self) -> None:
        self.subtitle_lbl.configure(text=t("top.subtitle"))
        self.lang_menu.set(get_language_label())
        self.tools_btn.configure(text=t("top.btn.tools_cookies"))
        self._tools_tooltip.set_text("Ctrl+T")
        self._console_tooltip.set_text("Ctrl+L")
        self._refresh_theme_button()
        self.update_bridge_btn.configure(text=t("top.btn.update_bridge"))
        self._refresh_bridge_tooltip()
        self._refresh_console_btn()
        self.refresh()

    def apply_theme(self) -> None:
        self.configure(fg_color=THEME["surface"], border_color=THEME["border"])
        self.brand_lbl.configure(text_color=THEME["accent"])
        self.subtitle_lbl.configure(text_color=THEME["text_muted"])
        self._moon_icon, self._sun_icon = make_theme_toggle_images(THEME["text"], size=16)
        self._refresh_theme_button()
        self.lang_menu.apply_theme()
        self.tools_btn.configure(
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            text_color=THEME["on_secondary"],
        )
        self.console_btn.configure(
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
        )
        self._console_btn_default_text_color = THEME["on_secondary"]
        self._console_btn_default_border_color = THEME["border"]
        self._refresh_console_btn()
        self.update_bridge_btn.configure(
            fg_color=THEME["coral"],
            hover_color=THEME["coral_hover"],
            text_color=THEME["on_coral"],
        )
        self.refresh()
        _HoverTooltip.hide_for_parent()

    def refresh(self) -> None:
        env = self.app_config.check_environment()
        ff_ready = env.ffmpeg_ok and env.ffprobe_ok
        core_ok = env.yt_dlp_ok and ff_ready
        all_ok = core_ok and env.deno_ok and env.aria2c_ok
        if all_ok:
            self.status_level = "ready"
            self.status_pill.configure(
                text=f"● {t('top.status.ready')}",
                fg_color=THEME["success"],
                text_color=THEME["on_success"],
            )
        elif core_ok:
            self.status_level = "limited"
            self.status_pill.configure(
                text=f"● {t('top.status.limited')}",
                fg_color=THEME["warning"],
                text_color=THEME["on_warning"],
            )
        else:
            self.status_level = "missing"
            self.status_pill.configure(
                text=f"⚠ {t('top.status.missing_critical')}",
                fg_color=THEME["error"],
                text_color=THEME["on_error"],
            )

        cookies_status = getattr(env, "cookies_status", "valid" if env.cookies_ok else "not_set")
        if cookies_status == "valid":
            cookies_line = t("dialog.tools.cookies_status_valid")
        elif cookies_status == "invalid":
            cookies_line = t("dialog.tools.cookies_status_invalid")
        else:
            cookies_line = t("dialog.tools.cookies_status_not_set")
        lines = [
            t("top.tooltip.title"),
            f"• yt-dlp:  {t('dialog.tools.status_ready', source=self.app_config.yt_dlp_source) if env.yt_dlp_ok else t('dialog.tools.status_missing')}",
            f"• ffmpeg:  {t('dialog.tools.status_ready', source=self.app_config.ffmpeg_source) if ff_ready else t('dialog.tools.status_missing')}",
            f"• aria2c:  {t('dialog.tools.status_ready', source=self.app_config.aria2c_source) if env.aria2c_ok else t('dialog.tools.status_optional')}",
            f"• deno:    {t('dialog.tools.status_ready', source=self.app_config.deno_source) if env.deno_ok else t('dialog.tools.status_optional')}",
            f"• Cookies: {cookies_line}",
        ]
        self._tooltip.set_text("\n".join(lines))
        self.on_status_changed()

    def select_cookies_interactive(self) -> str:
        """Open file picker, attach selected cookies.txt, and return 'cancelled', 'valid', or 'invalid'."""
        path = filedialog.askopenfilename(
            title=t("top.dialog.cookies_title"),
            filetypes=[
                (t("top.dialog.cookies_filter_cookies"), "*.txt"),
                (t("top.dialog.cookies_filter_all"), "*.*"),
            ],
        )
        if not path:
            return "cancelled"
        src = Path(path)
        dest = self.app_config.default_cookies_path
        if messagebox.askyesno(
            t("top.dialog.import_title"),
            t("top.dialog.import_msg", dest=dest),
        ):
            try:
                if src.resolve() != dest.resolve():
                    shutil.copyfile(src, dest)
                self.app_config.set_cookies_path(dest)
            except OSError as e:
                messagebox.showerror(t("top.dialog.copy_failed"), str(e))
                self.app_config.set_cookies_path(src)
        else:
            self.app_config.set_cookies_path(src)
        self.refresh()
        self.on_log(t("top.log.using_cookies", path=self.app_config.cookies_path))
        env = self.app_config.check_environment()
        return env.cookies_status if env.cookies_status in ("valid", "invalid") else ("valid" if env.cookies_ok else "invalid")

    def select_cookies(self) -> bool:
        return self.select_cookies_interactive() == "valid"

    def shutdown(self) -> None:
        self._tooltip.hide()
        self._bridge_tooltip.hide()
        self.lang_menu.close_popup()
