from __future__ import annotations

import shutil
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Callable

import customtkinter as ctk

from ..bridge import BridgeStatus
from ..config import THEME, AppConfig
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
    ) -> None:
        self._widget = widget
        self._extra_widgets = tuple(extra_widgets)
        self._text = ""
        self._wraplength = wraplength
        self._bounds_widget = bounds_widget
        self._win: tk.Toplevel | None = None
        self._poll_after_id: str | None = None
        self._last_geometry: tuple[int, int, int, int] | None = None
        self._hover_targets: tuple[tk.Misc, ...] = (widget, *self._extra_widgets)
        for target in self._hover_targets:
            target.bind("<Enter>", self._show, add="+")
            target.bind("<Leave>", self.hide, add="+")
            target.bind("<ButtonPress>", self.hide, add="+")
            target.bind("<Button-1>", self.hide, add="+")
            target.bind("<Destroy>", self.hide, add="+")
            # CustomTkinter buttons/labels dispatch clicks to internal canvas/label children.
            for attr in ("_canvas", "_text_label", "_image_label"):
                child = getattr(target, attr, None)
                if child is not None:
                    try:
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

    def _show(self, _event=None) -> None:
        if not self._text:
            return
        self.hide()
        try:
            root = self._widget.winfo_toplevel()
            if int(getattr(root, "_modal_block_depth", 0)) > 0:
                return
            self._ensure_root_bindings(self._widget)
            win = tk.Toplevel(self._widget)
            win.wm_overrideredirect(True)
            win.attributes("-topmost", True)
            win.configure(bg=THEME["border"])
            inner = tk.Frame(win, bg=THEME["surface"], padx=10, pady=8)
            inner.pack(padx=1, pady=1)
            tk.Label(
                inner,
                text=self._text,
                justify="left",
                wraplength=self._wraplength,
                bg=THEME["surface"],
                fg=THEME["text"],
                font=("Consolas", 9),
            ).pack()
            win.update_idletasks()
            tip_w = win.winfo_reqwidth()
            tip_h = win.winfo_reqheight()
            x = self._widget.winfo_rootx()
            y = self._widget.winfo_rooty() + self._widget.winfo_height() + 6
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
                y = max(0, self._widget.winfo_rooty() - tip_h - 6)
            win.wm_geometry(f"+{x}+{y}")
            self._last_geometry = (x, y, tip_w, tip_h)
            self._win = win
            _HoverTooltip._active_tips.add(self)
            self._poll_after_id = self._widget.after(120, self._check_still_valid)
        except Exception:
            self._win = None
            _HoverTooltip._active_tips.discard(self)

    def hide(self, _event=None) -> None:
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
        self._bridge_status: BridgeStatus | None = None
        self._console_error_indicator: bool = False
        self._console_error_count: int = 0

        self.columnconfigure(1, weight=1)
        brand = ctk.CTkFrame(self, fg_color="transparent")
        brand.grid(row=0, column=0, padx=(16, 12), pady=10, sticky="w")
        ctk.CTkLabel(brand, text="YT-SNIPER", font=ctk.CTkFont(size=20, weight="bold"),
                     text_color=THEME["accent"]).pack(anchor="w")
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
            text_color="#FFFFFF",
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self._on_update_bridge_clicked,
        )
        self._bridge_tooltip = _HoverTooltip(self.update_bridge_btn)

        actions = ctk.CTkFrame(self, fg_color="transparent")
        actions.grid(row=0, column=2, padx=(6, 16), pady=10, sticky="e")
        self.lang_menu = ctk.CTkOptionMenu(
            actions,
            values=[lbl for _, lbl in SUPPORTED_LANGUAGES],
            width=142,
            height=30,
            dynamic_resizing=False,
            fg_color=THEME["surface_alt"],
            button_color=THEME["secondary"],
            button_hover_color=THEME["secondary_hover"],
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
            command=self._open_console,
        )
        self._console_btn_default_text_color = self.console_btn.cget("text_color")
        self._console_btn_default_border_color = self.console_btn.cget("border_color")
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
        self.update_bridge_btn.configure(text=t("top.btn.update_bridge"))
        self._refresh_bridge_tooltip()
        self._refresh_console_btn()
        self.refresh()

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
                text_color="#06120D",
            )
        elif core_ok:
            self.status_level = "limited"
            self.status_pill.configure(
                text=f"● {t('top.status.limited')}",
                fg_color=THEME["warning"],
                text_color="#06120D",
            )
        else:
            self.status_level = "missing"
            self.status_pill.configure(
                text=f"⚠ {t('top.status.missing_critical')}",
                fg_color=THEME["error"],
                text_color="#FFFFFF",
            )

        lines = [
            t("top.tooltip.title"),
            f"• yt-dlp:  {t('dialog.tools.status_ready', source=self.app_config.yt_dlp_source) if env.yt_dlp_ok else t('dialog.tools.status_missing')}",
            f"• ffmpeg:  {t('dialog.tools.status_ready', source=self.app_config.ffmpeg_source) if ff_ready else t('dialog.tools.status_missing')}",
            f"• aria2c:  {t('dialog.tools.status_ready', source=self.app_config.aria2c_source) if env.aria2c_ok else t('dialog.tools.status_optional')}",
            f"• deno:    {t('dialog.tools.status_ready', source=self.app_config.deno_source) if env.deno_ok else t('dialog.tools.status_optional')}",
            f"• {t('top.badge.cookies_fallback') if env.cookies_ok else t('top.badge.cookies_missing')}",
        ]
        self._tooltip.set_text("\n".join(lines))
        self.on_status_changed()

    def select_cookies(self) -> bool:
        path = filedialog.askopenfilename(
            title=t("top.dialog.cookies_title"),
            filetypes=[
                (t("top.dialog.cookies_filter_cookies"), "*.txt"),
                (t("top.dialog.cookies_filter_all"), "*.*"),
            ],
        )
        if not path:
            return False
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
        return self.app_config.check_environment().cookies_ok

    def shutdown(self) -> None:
        self._tooltip.hide()
        self._bridge_tooltip.hide()
