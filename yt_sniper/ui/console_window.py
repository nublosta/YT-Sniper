from __future__ import annotations

import ctypes
import tkinter as tk
from typing import Callable, Iterable

import customtkinter as ctk

from ..config import THEME, get_icon_path
from ..i18n import t


class ConsoleLogWindow(ctk.CTkToplevel):
    """Standalone dark-themed Console Log window with build-then-reveal presentation."""

    def __init__(
        self,
        master,
        initial_lines: Iterable[str] = (),
        on_clear: Callable[[], None] | None = None,
        on_closed: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(master, fg_color=THEME["bg"])
        self._on_clear = on_clear
        self._on_closed = on_closed
        self._destroyed = False
        self._reveal_gen = 0
        self._reveal_after_id: str | None = None
        self._failsafe_reveal_after_id: str | None = None
        self._icon_after_id: str | None = None
        self._flush_after_id: str | None = None
        self._pending_lines: list[str] = []
        self._win_w = 760
        self._win_h = 460

        self.withdraw()
        try:
            self.attributes("-alpha", 0.0)
        except Exception:
            pass

        self.title(t("console.window.title"))
        self.resizable(True, True)
        self.minsize(520, 300)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda _e: self.close())

        icon_path = get_icon_path()
        if icon_path is not None:
            icon_str = str(icon_path)
            self._apply_icon(icon_str)
            self._icon_after_id = self.after(250, lambda p=icon_str: self._apply_icon(p))

        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        toolbar = ctk.CTkFrame(
            self,
            fg_color=THEME["surface"],
            corner_radius=10,
            border_width=1,
            border_color=THEME["border"],
        )
        toolbar.grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 6))
        toolbar.columnconfigure(0, weight=1)

        self.header_lbl = ctk.CTkLabel(
            toolbar,
            text=t("top.btn.console"),
            font=ctk.CTkFont(size=14, weight="bold"),
            anchor="w",
        )
        self.header_lbl.grid(row=0, column=0, padx=12, pady=8, sticky="ew")

        self.copy_all_btn = ctk.CTkButton(
            toolbar,
            text=t("queue.log.copy_all"),
            width=0,
            height=28,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            command=self._copy_all_logs,
        )
        self.copy_all_btn.grid(row=0, column=1, padx=(4, 4), pady=8)

        self.clear_btn = ctk.CTkButton(
            toolbar,
            text=t("queue.log.clear"),
            width=0,
            height=28,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            command=self._clear_clicked,
        )
        self.clear_btn.grid(row=0, column=2, padx=(0, 12), pady=8)

        body = ctk.CTkFrame(
            self,
            fg_color=THEME["surface"],
            corner_radius=10,
            border_width=1,
            border_color=THEME["border"],
        )
        body.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 12))
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)

        self.textbox = ctk.CTkTextbox(
            body,
            fg_color=THEME["bg"],
            text_color=THEME["text"],
            font=ctk.CTkFont(family="Consolas", size=12),
            wrap="word",
        )
        self.textbox.grid(row=0, column=0, sticky="nsew", padx=8, pady=8)
        self.textbox.configure(state="disabled")
        self.textbox.bind("<Button-1>", lambda _e: self.textbox._textbox.focus_set())
        self.textbox.bind("<Control-KeyPress>", self._on_ctrl_key)
        self.textbox.bind("<<Copy>>", lambda _e: self._copy_selection())
        self.textbox.bind("<Button-3>", self._show_context_menu)
        self._context_menu = self._build_context_menu()

        lines = list(initial_lines)
        if lines:
            self.textbox.configure(state="normal")
            self.textbox.insert("end", "\n".join(lines) + "\n")
            self.textbox.see("end")
            self.textbox.configure(state="disabled")

    # ----------------------------------------------------------------- helpers
    def _apply_icon(self, icon_path: str) -> None:
        if self._destroyed:
            return
        try:
            if self.winfo_exists():
                self.iconbitmap(icon_path)
        except Exception:
            pass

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

    def _position_window(self) -> None:
        if getattr(self.master, "_start_hidden", False):
            self.geometry(f"{self._win_w}x{self._win_h}+-32000+-32000")
            return
        try:
            self.update_idletasks()
            m = self.master
            if m is not None and m.winfo_exists():
                mx = m.winfo_rootx()
                my = m.winfo_rooty()
                mw = m.winfo_width() or self._win_w
                mh = m.winfo_height() or self._win_h
                x = max(0, mx + (mw - self._win_w) // 2)
                y = max(0, my + (mh - self._win_h) // 2)
            else:
                x = max(0, (self.winfo_screenwidth() - self._win_w) // 2)
                y = max(0, (self.winfo_screenheight() - self._win_h) // 2)
            self.geometry(f"{self._win_w}x{self._win_h}+{x}+{y}")
        except Exception:
            pass

    def _reveal_opaque(self, gen: int) -> None:
        self._reveal_after_id = None
        if self._destroyed or gen != self._reveal_gen:
            return
        if self._failsafe_reveal_after_id is not None:
            try:
                self.after_cancel(self._failsafe_reveal_after_id)
            except Exception:
                pass
            self._failsafe_reveal_after_id = None
        try:
            if not self.winfo_exists() or getattr(self.master, "_start_hidden", False):
                return
            self.update_idletasks()
            self.attributes("-alpha", 1.0)
            self.lift()
            self.focus_force()
        except Exception:
            pass

    def _ensure_visible(self, gen: int) -> None:
        self._failsafe_reveal_after_id = None
        if self._destroyed or gen != self._reveal_gen:
            return
        try:
            if self.winfo_exists() and not getattr(self.master, "_start_hidden", False):
                self.attributes("-alpha", 1.0)
                self.lift()
        except Exception:
            pass

    # --------------------------------------------------------------- lifecycle
    def show(self) -> None:
        if self._destroyed:
            return
        try:
            if self.state() == "normal" and (
                getattr(self.master, "_start_hidden", False) or float(self.attributes("-alpha")) > 0.0
            ):
                self.focus_existing()
                return
        except Exception:
            pass

        self._reveal_gen += 1
        gen = self._reveal_gen
        self._cancel_reveal_timers()
        try:
            self.attributes("-alpha", 0.0)
        except Exception:
            pass

        self.update_idletasks()
        self._position_window()
        self.update_idletasks()

        self._windows_set_titlebar_color_called = False
        self._withdraw_called_after_windows_set_titlebar_color = False
        self._apply_dark_titlebar()

        try:
            tk.Toplevel.deiconify(self)
        except Exception:
            pass
        try:
            self.textbox.see("end")
            self.update()
        except Exception:
            pass
        if self._destroyed or gen != self._reveal_gen or not self.winfo_exists():
            return

        if not getattr(self.master, "_start_hidden", False):
            self._reveal_after_id = self.after(60, lambda g=gen: self._reveal_opaque(g))
            self._failsafe_reveal_after_id = self.after(220, lambda g=gen: self._ensure_visible(g))

    def focus_existing(self) -> None:
        if self._destroyed:
            return
        try:
            if not self.winfo_exists():
                return
            if self.state() in ("iconic", "withdrawn"):
                tk.Toplevel.deiconify(self)
            if not getattr(self.master, "_start_hidden", False):
                self.attributes("-alpha", 1.0)
            self.lift()
            self.focus_force()
        except Exception:
            pass

    def close(self) -> None:
        if self._destroyed:
            return
        self._destroyed = True
        self._reveal_gen += 1
        self._cancel_reveal_timers()
        if self._icon_after_id is not None:
            try:
                self.after_cancel(self._icon_after_id)
            except Exception:
                pass
            self._icon_after_id = None
        if self._flush_after_id is not None:
            try:
                self.after_cancel(self._flush_after_id)
            except Exception:
                pass
            self._flush_after_id = None
        self._pending_lines.clear()
        menu = getattr(self, "_context_menu", None)
        if menu is not None:
            try:
                menu.destroy()
            except Exception:
                pass
            self._context_menu = None
        if self._on_closed is not None:
            try:
                self._on_closed()
            except Exception:
                pass
        try:
            if self.winfo_exists():
                self.destroy()
        except Exception:
            pass

    # ------------------------------------------------------------- log helpers
    def _flush_pending(self) -> None:
        self._flush_after_id = None
        if self._destroyed or not self._pending_lines:
            return
        lines = self._pending_lines[:]
        self._pending_lines.clear()
        try:
            if not self.winfo_exists():
                return
            self.textbox.configure(state="normal")
            self.textbox.insert("end", "\n".join(lines) + "\n")
            self.textbox.see("end")
            self.textbox.configure(state="disabled")
        except Exception:
            pass

    def append_line(self, line: str) -> None:
        if self._destroyed:
            return
        self._pending_lines.append(line)
        if self._flush_after_id is None:
            try:
                if self.winfo_exists():
                    self._flush_after_id = self.after_idle(self._flush_pending)
            except Exception:
                self._flush_after_id = None

    def clear_display(self) -> None:
        if self._flush_after_id is not None:
            try:
                self.after_cancel(self._flush_after_id)
            except Exception:
                pass
            self._flush_after_id = None
        self._pending_lines.clear()
        if self._destroyed:
            return
        try:
            if not self.winfo_exists():
                return
            self.textbox.configure(state="normal")
            self.textbox.delete("1.0", "end")
            self.textbox.configure(state="disabled")
        except Exception:
            pass

    def apply_language(self) -> None:
        if self._destroyed:
            return
        try:
            if not self.winfo_exists():
                return
            self.title(t("console.window.title"))
            self.header_lbl.configure(text=t("top.btn.console"))
            self.copy_all_btn.configure(text=t("queue.log.copy_all"))
            self.clear_btn.configure(text=t("queue.log.clear"))
            old_menu = getattr(self, "_context_menu", None)
            if old_menu is not None:
                try:
                    old_menu.destroy()
                except Exception:
                    pass
            self._context_menu = self._build_context_menu()
        except Exception:
            pass

    def _clear_clicked(self) -> None:
        if self._on_clear is not None:
            self._on_clear()
        else:
            self.clear_display()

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
        menu.add_command(label=t("queue.log.copy_selected"), command=self._copy_selection)
        menu.add_command(label=t("queue.log.copy_all"), command=self._copy_all_logs)
        menu.add_separator()
        menu.add_command(label=t("queue.log.clear"), command=self._clear_clicked)
        return menu

    def _show_context_menu(self, event) -> str:
        self.textbox._textbox.focus_set()
        try:
            self._context_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._context_menu.grab_release()
        return "break"

    def _on_ctrl_key(self, event) -> str | None:
        code = getattr(event, "keycode", None)
        if code == 67:  # C - Copy
            return self._copy_selection()
        if code == 65:  # A - Select All
            return self._select_all()
        return None

    def _select_all(self) -> str:
        self.textbox._textbox.focus_set()
        self.textbox._textbox.tag_add("sel", "1.0", "end-1c")
        return "break"

    def _copy_selection(self) -> str:
        try:
            text = self.textbox._textbox.get("sel.first", "sel.last")
        except tk.TclError:
            text = ""
        if text:
            self.clipboard_clear()
            self.clipboard_append(text)
        return "break"

    def _copy_all_logs(self) -> None:
        text = self.textbox.get("1.0", "end-1c")
        if text:
            self.clipboard_clear()
            self.clipboard_append(text)
