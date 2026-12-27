from __future__ import annotations

import ctypes
import os
import re
import sys
import tempfile
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog

from ..config import THEME, apply_titlebar_theme, get_journal_icon_path, get_settings_path, set_theme
from ..i18n import set_language, t
from ..log_sanitizer import sanitize_log_text
from ..theme import read_theme_from_settings, resolve_startup_theme
from .keyboard import bind_tab_traversal, install_focus_rings_recursive
from .top_bar import make_chevron_images

_JOURNAL_APP_USER_MODEL_ID = "YTSniper.Journal"
_LOG_WRITE_LOCK = threading.Lock()
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_SYNCHRONIZE = 0x00100000
_STILL_ACTIVE = 259


def create_session_log_path(pid: int | None = None) -> Path:
    """Return a user-scoped session log file path for sharing with the standalone Journal viewer."""
    proc_id = os.getpid() if pid is None else int(pid)
    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        log_dir = Path(local_appdata) / "YT-Sniper" / "logs"
    else:
        log_dir = Path(tempfile.gettempdir()) / "YT-Sniper"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        log_dir = Path(tempfile.gettempdir())
    return (log_dir / f"session-{proc_id}.log").resolve()


def append_log_line(log_path: Path, formatted_line: str) -> None:
    """Thread-safely append one already-formatted line to the shared session log file."""
    if not formatted_line:
        return
    with _LOG_WRITE_LOCK:
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with log_path.open("a", encoding="utf-8", newline="\n") as fh:
                fh.write(formatted_line + "\n")
        except OSError:
            pass


def truncate_log_file(log_path: Path) -> None:
    """Clear/truncate the shared session log file safely."""
    with _LOG_WRITE_LOCK:
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_path.write_text("", encoding="utf-8")
        except OSError:
            pass


def build_export_filename(ext: str, now: datetime | None = None) -> str:
    """Return a timestamped default filename for exporting Journal logs."""
    norm_ext = ".txt" if str(ext or "").strip().lower().lstrip(".") == "txt" else ".log"
    ts = now if now is not None else datetime.now()
    return f"yt-sniper-journal-{ts.strftime('%Y%m%d-%H%M%S')}{norm_ext}"


def export_journal_text(dest_path: str | Path, text: str) -> Path:
    """Write Journal text to dest_path using UTF-8 encoding."""
    target = Path(dest_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="\n")
    return target


def is_parent_process_alive(parent_pid: int) -> bool:
    """Return True if parent_pid is still running (or if parent_pid <= 0)."""
    if parent_pid <= 0:
        return True
    if sys.platform == "win32":
        try:
            from ctypes import wintypes

            kernel32 = ctypes.windll.kernel32
            kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            kernel32.GetExitCodeProcess.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL

            handle = kernel32.OpenProcess(
                _PROCESS_QUERY_LIMITED_INFORMATION | _SYNCHRONIZE,
                False,
                parent_pid,
            )
            if not handle:
                return False
            try:
                exit_code = wintypes.DWORD(0)
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return False
                return int(exit_code.value) == _STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(parent_pid, 0)
        return True
    except OSError:
        return False


class JournalLogTailer:
    """Incremental UTF-8 file tailer that detects file truncation/clearing."""

    def __init__(self, log_path: Path) -> None:
        self.log_path = Path(log_path)
        self._offset: int = 0
        self._remainder: str = ""

    def reset(self) -> None:
        self._offset = 0
        self._remainder = ""

    def poll(self) -> tuple[bool, list[str]]:
        """Read newly appended lines. Returns (was_cleared, new_lines)."""
        try:
            if not self.log_path.is_file():
                if self._offset > 0:
                    self.reset()
                    return True, []
                return False, []
            size = self.log_path.stat().st_size
            cleared = False
            if size < self._offset:
                self.reset()
                cleared = True
            if size == self._offset:
                return cleared, []
            with self.log_path.open("rb") as fh:
                fh.seek(self._offset)
                chunk = fh.read()
                self._offset = fh.tell()
        except OSError:
            return False, []

        if not chunk:
            return cleared, []
        text = self._remainder + chunk.decode("utf-8", errors="replace")
        lines = text.split("\n")
        if text.endswith("\n"):
            self._remainder = ""
            lines = lines[:-1]
        else:
            self._remainder = lines.pop()
        return cleared, [line.rstrip("\r") for line in lines]


def _win32_set_clipboard_text(hwnd: int, text: str) -> bool:
    if sys.platform != "win32":
        return False
    try:
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        cf_unicodetext = 13
        gmem_moveable = 0x0002

        user32.OpenClipboard.argtypes = [wintypes.HWND]
        user32.OpenClipboard.restype = wintypes.BOOL
        user32.EmptyClipboard.argtypes = []
        user32.EmptyClipboard.restype = wintypes.BOOL
        user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
        user32.SetClipboardData.restype = wintypes.HANDLE
        user32.CloseClipboard.argtypes = []
        user32.CloseClipboard.restype = wintypes.BOOL

        kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
        kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
        kernel32.GlobalLock.restype = wintypes.LPVOID
        kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        kernel32.GlobalUnlock.restype = wintypes.BOOL
        kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
        kernel32.GlobalFree.restype = wintypes.HGLOBAL

        raw = (text + "\0").encode("utf-16-le")
        if not user32.OpenClipboard(hwnd or None):
            return False
        try:
            user32.EmptyClipboard()
            hmem = kernel32.GlobalAlloc(gmem_moveable, len(raw))
            if not hmem:
                return False
            ptr = kernel32.GlobalLock(hmem)
            if not ptr:
                kernel32.GlobalFree(hmem)
                return False
            ctypes.memmove(ptr, raw, len(raw))
            kernel32.GlobalUnlock(hmem)
            if not user32.SetClipboardData(cf_unicodetext, hmem):
                kernel32.GlobalFree(hmem)
                return False
            return True
        finally:
            user32.CloseClipboard()
    except Exception:
        return False


_LEVEL_TAG_RE = re.compile(r"\[\s*(ERROR|ERR|WARN|OK|INFO|DEBUG)\s*\]")
_USER_PROFILE_RE = re.compile(r"[A-Za-z]:[\\/]Users[\\/][^\\/\s]+", re.IGNORECASE)


def _format_display_line(line: str) -> str:
    """Shorten Windows user profile paths for display without mutating raw log lines."""
    return _USER_PROFILE_RE.sub("%USERPROFILE%", line)


def _line_tag(line: str) -> str | None:
    if line.startswith("─── ") or (len(line) >= 10 and set(line) == {"-"}):
        return "sep"
    match = _LEVEL_TAG_RE.search(line)
    if match:
        lvl = match.group(1)
        if lvl in ("ERROR", "ERR"):
            return "error"
        if lvl == "WARN":
            return "warn"
        if lvl == "OK":
            return "ok"
    stripped = line.lstrip()
    if stripped.startswith(("ERROR:", "FATAL:", "Traceback (most recent call last):", "✖")):
        return "error"
    return None


def _matches_log_filter(line: str, filter_mode: str) -> bool:
    """Return True if a raw log line matches the active filter ('all', 'errors', 'warnings')."""
    if filter_mode == "all":
        return True
    tag = _line_tag(line)
    if filter_mode == "errors":
        return tag == "error"
    if filter_mode == "warnings":
        return tag == "warn"
    return True


def _configure_journal_textbox(raw_tb: tk.Text) -> None:
    """Apply valid tk.Text layout options and hanging-indent tags for readability."""
    raw_tb.configure(padx=12, pady=10, spacing1=2, spacing2=2, spacing3=4)
    raw_tb.tag_configure("body", foreground=THEME["text"], lmargin1=0, lmargin2=24)
    raw_tb.tag_configure("sep", foreground=THEME["log_sep"], lmargin1=0, lmargin2=0)
    raw_tb.tag_configure("error", foreground=THEME["log_error"], lmargin1=0, lmargin2=24)
    raw_tb.tag_configure("warn", foreground=THEME["log_warn"], lmargin1=0, lmargin2=24)
    raw_tb.tag_configure("ok", foreground=THEME["log_ok"], lmargin1=0, lmargin2=24)


def run_journal_viewer(
    log_path: str | Path,
    *,
    parent_pid: int = 0,
    lang: str | None = None,
    theme: str | None = None,
    settings_path: str | Path | None = None,
) -> int:
    """Launch the standalone Journal viewer GUI process."""
    if lang:
        set_language(lang)

    resolved_settings = Path(settings_path) if settings_path else get_settings_path()
    initial_theme = set_theme(theme or resolve_startup_theme(resolved_settings))
    current_theme: list[str] = [initial_theme]
    last_settings_mtime: list[int] = [0]
    try:
        if resolved_settings.is_file():
            last_settings_mtime[0] = resolved_settings.stat().st_mtime_ns
    except OSError:
        pass

    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(_JOURNAL_APP_USER_MODEL_ID)
        except Exception:
            pass

    import customtkinter as ctk

    ctk.set_appearance_mode(initial_theme)
    ctk.set_default_color_theme("dark-blue")

    path = Path(log_path)
    tailer = JournalLogTailer(path)
    closing = [False]
    copy_flash_id: list[str | None] = [None]
    export_flash_id: list[str | None] = [None]
    clear_state: list[str] = ["idle"]
    clear_timer_id: list[str | None] = [None]
    poll_log_id: list[str | None] = [None]
    poll_parent_id: list[str | None] = [None]
    export_menu_open: list[bool] = [False]
    export_menu_idx: list[int] = [0]
    raw_lines: list[str] = []
    active_filter: list[str] = ["all"]

    root = ctk.CTk(fg_color=THEME["bg"])
    root.title(t("console.window.title"))
    root.geometry("760x460")
    root.minsize(520, 300)

    icon_path = get_journal_icon_path()
    if icon_path is not None:
        icon_str = str(icon_path)
        try:
            root.iconbitmap(icon_str)
        except Exception:
            pass
        root.after(250, lambda p=icon_str: root.iconbitmap(p) if root.winfo_exists() else None)

    if sys.platform == "win32":
        try:
            root.update_idletasks()
            apply_titlebar_theme(root, initial_theme)
        except Exception:
            pass

    root.columnconfigure(0, weight=1)
    root.rowconfigure(2, weight=1)

    toolbar = ctk.CTkFrame(
        root,
        fg_color=THEME["surface"],
        corner_radius=10,
        border_width=1,
        border_color=THEME["border"],
    )
    toolbar.grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 6))
    toolbar.columnconfigure(0, weight=1)

    header_lbl = ctk.CTkLabel(
        toolbar,
        text=t("top.btn.console"),
        font=ctk.CTkFont(size=14, weight="bold"),
        anchor="w",
    )
    header_lbl.grid(row=0, column=0, padx=12, pady=8, sticky="w")

    def _restore_copy_btn() -> None:
        copy_flash_id[0] = None
        if closing[0]:
            return
        try:
            copy_all_btn.configure(
                text=t("queue.log.copy_all"),
                fg_color=THEME["secondary"],
                hover_color=THEME["secondary_hover"],
            )
        except Exception:
            pass

    def _write_clip(text: str) -> bool:
        sanitized = sanitize_log_text(text)
        if not sanitized:
            return False
        hwnd = 0
        if sys.platform == "win32":
            try:
                wid = int(root.winfo_id())
                hwnd = int(ctypes.windll.user32.GetParent(wid)) or wid
            except Exception:
                hwnd = 0
        if _win32_set_clipboard_text(hwnd, sanitized):
            return True
        try:
            root.clipboard_clear()
            root.clipboard_append(sanitized)
            root.update_idletasks()
            return True
        except Exception:
            return False

    def _copy_all() -> None:
        text = "\n".join(raw_lines)
        if text and _write_clip(text):
            if copy_flash_id[0] is not None:
                try:
                    root.after_cancel(copy_flash_id[0])
                except Exception:
                    pass
                copy_flash_id[0] = None
            copy_all_btn.configure(
                text=t("dialog.btn.copied"),
                fg_color=THEME["success"],
                hover_color=THEME["success"],
            )
            copy_flash_id[0] = root.after(1200, _restore_copy_btn)

    def _cancel_clear_timer() -> None:
        if clear_timer_id[0] is not None:
            try:
                root.after_cancel(clear_timer_id[0])
            except Exception:
                pass
            clear_timer_id[0] = None

    def _restore_clear_btn() -> None:
        _cancel_clear_timer()
        clear_state[0] = "idle"
        if closing[0]:
            return
        try:
            clear_btn.configure(
                text=t("queue.log.clear"),
                fg_color=THEME["secondary"],
                hover_color=THEME["secondary_hover"],
                text_color=THEME["on_secondary"],
            )
        except Exception:
            pass

    def _clear_all() -> None:
        if clear_state[0] == "idle":
            _cancel_clear_timer()
            clear_state[0] = "confirm"
            clear_btn.configure(
                text=t("queue.log.clear_confirm"),
                fg_color=THEME["warning"],
                hover_color=THEME["warning_hover"],
                text_color=THEME["on_warning"],
            )
            clear_timer_id[0] = root.after(3000, _restore_clear_btn)
            return
        if clear_state[0] != "confirm":
            return
        _cancel_clear_timer()
        truncate_log_file(path)
        tailer.reset()
        raw_lines.clear()
        textbox.configure(state="normal")
        textbox.delete("1.0", "end")
        textbox.configure(state="disabled")
        clear_state[0] = "cleared"
        clear_btn.configure(
            text=t("queue.log.cleared"),
            fg_color=THEME["success"],
            hover_color=THEME["success"],
            text_color=THEME["on_success"],
        )
        clear_timer_id[0] = root.after(1200, _restore_clear_btn)

    export_chev_pair: list[tuple[object, object]] = [make_chevron_images(THEME["on_secondary"], size=12)]

    def _export_btn_text(*, opened: bool = False) -> str:
        return t("queue.log.export")

    def _set_export_chevron(opened: bool) -> None:
        try:
            closed_img, open_img = export_chev_pair[0]
            export_btn.configure(image=open_img if opened else closed_img)
        except Exception:
            pass

    def _cancel_export_flash() -> None:
        if export_flash_id[0] is not None:
            try:
                root.after_cancel(export_flash_id[0])
            except Exception:
                pass
            export_flash_id[0] = None

    def _restore_export_btn() -> None:
        _cancel_export_flash()
        if closing[0]:
            return
        try:
            closed_img, open_img = export_chev_pair[0]
            export_btn.configure(
                text=_export_btn_text(opened=export_menu_open[0]),
                image=open_img if export_menu_open[0] else closed_img,
                fg_color=THEME["secondary"],
                hover_color=THEME["secondary_hover"],
                text_color=THEME["on_secondary"],
            )
        except Exception:
            pass

    export_menu = ctk.CTkFrame(
        root,
        fg_color=THEME["popup_bg"],
        corner_radius=8,
        border_width=1,
        border_color=THEME["popup_border"],
        height=68,
    )
    # Lock explicit size so the dropdown renders at its final height on the very first frame.
    export_menu.pack_propagate(False)
    export_menu_btns: list[ctk.CTkButton] = []

    def _highlight_export_option(idx: int) -> None:
        if not export_menu_btns:
            return
        target = idx % len(export_menu_btns)
        export_menu_idx[0] = target
        for i, ob in enumerate(export_menu_btns):
            active = i == target
            ob.configure(
                fg_color=THEME["popup_hover"] if active else "transparent",
                border_color=THEME["focus_ring"] if active else THEME["popup_bg"],
                border_width=2,
            )

    def _close_export_menu(*, restore_focus: bool = False) -> None:
        if not export_menu_open[0]:
            return
        export_menu_open[0] = False
        try:
            export_menu.place_forget()
        except Exception:
            pass
        if not closing[0] and export_flash_id[0] is None:
            try:
                export_btn.configure(text=_export_btn_text(opened=False))
                _set_export_chevron(False)
            except Exception:
                pass
        if restore_focus and not closing[0]:
            try:
                export_btn.focus_set()
            except Exception:
                pass

    def _do_export(ext: str) -> None:
        _close_export_menu(restore_focus=True)
        filetypes = (
            [(f"Text files (*.txt)", "*.txt"), ("All files (*.*)", "*.*")]
            if ext == ".txt"
            else [("Log files (*.log)", "*.log"), ("All files (*.*)", "*.*")]
        )
        chosen = filedialog.asksaveasfilename(
            parent=root,
            title=t("queue.log.export_dialog_title"),
            initialfile=build_export_filename(ext),
            defaultextension=ext,
            filetypes=filetypes,
        )
        if not chosen:
            return
        text = "\n".join(raw_lines)
        try:
            export_journal_text(chosen, text)
        except OSError:
            _cancel_export_flash()
            export_btn.configure(
                text=t("queue.log.export_failed"),
                image=None,
                fg_color=THEME["error"],
                hover_color=THEME["error"],
                text_color="#FFFFFF",
            )
            export_flash_id[0] = root.after(1800, _restore_export_btn)
            return
        _cancel_export_flash()
        export_btn.configure(
            text=t("queue.log.exported"),
            image=None,
            fg_color=THEME["success"],
            hover_color=THEME["success"],
            text_color="#FFFFFF",
        )
        export_flash_id[0] = root.after(1200, _restore_export_btn)

    def _toggle_export_menu() -> None:
        if export_menu_open[0]:
            _close_export_menu(restore_focus=True)
            return
        if clear_state[0] == "confirm":
            _restore_clear_btn()
        try:
            root.update_idletasks()
            rx = root.winfo_rootx()
            ry = root.winfo_rooty()
            bx = export_btn.winfo_rootx() - rx
            by = export_btn.winfo_rooty() - ry + export_btn.winfo_height() + 4
            bw = max(export_btn.winfo_width(), 1)
            scale = float(root._get_window_scaling()) or 1.0
            x_log = int(round(bx / scale))
            y_log = int(round(by / scale))
            w_log = int(round(bw / scale))
            export_menu.configure(width=w_log, height=68)
            export_menu.update_idletasks()
            export_menu.place(x=x_log, y=y_log)
            export_menu.lift()
            export_menu_open[0] = True
            export_btn.configure(text=_export_btn_text(opened=True))
            _set_export_chevron(True)
            _highlight_export_option(0)
            export_menu_btns[0].focus_set()
        except Exception:
            _close_export_menu(restore_focus=False)

    opt_log_btn = ctk.CTkButton(
        export_menu,
        text=t("queue.log.export_log"),
        height=28,
        corner_radius=6,
        anchor="w",
        border_width=2,
        border_color=THEME["surface_alt"],
        fg_color="transparent",
        hover_color=THEME["secondary_hover"],
        text_color=THEME["text"],
        font=ctk.CTkFont(size=12),
        command=lambda: _do_export(".log"),
    )
    opt_log_btn.pack(fill="x", padx=4, pady=(4, 2))
    opt_txt_btn = ctk.CTkButton(
        export_menu,
        text=t("queue.log.export_txt"),
        height=28,
        corner_radius=6,
        anchor="w",
        border_width=2,
        border_color=THEME["surface_alt"],
        fg_color="transparent",
        hover_color=THEME["secondary_hover"],
        text_color=THEME["text"],
        font=ctk.CTkFont(size=12),
        command=lambda: _do_export(".txt"),
    )
    opt_txt_btn.pack(fill="x", padx=4, pady=(2, 4))
    export_menu_btns.extend((opt_log_btn, opt_txt_btn))

    for idx_opt, ob in enumerate(export_menu_btns):
        ob.bind("<Enter>", lambda _e, i=idx_opt: _highlight_export_option(i))
        ob.bind("<Up>", lambda _e, i=idx_opt: (_highlight_export_option(i - 1), export_menu_btns[export_menu_idx[0]].focus_set(), "break")[2])
        ob.bind("<Down>", lambda _e, i=idx_opt: (_highlight_export_option(i + 1), export_menu_btns[export_menu_idx[0]].focus_set(), "break")[2])
        ob.bind("<Return>", lambda _e, i=idx_opt: (export_menu_btns[i].invoke(), "break")[1])
        ob.bind("<KP_Enter>", lambda _e, i=idx_opt: (export_menu_btns[i].invoke(), "break")[1])
        ob.bind("<space>", lambda _e, i=idx_opt: (export_menu_btns[i].invoke(), "break")[1])
        ob.bind("<Escape>", lambda _e: (_close_export_menu(restore_focus=True), "break")[1])

    # Keep a fixed width computed from the label so toggling chevron never shifts neighbor buttons.
    export_btn_w = max(116, len(t("queue.log.export")) * 8 + 42)
    export_btn = ctk.CTkButton(
        toolbar,
        text=_export_btn_text(opened=False),
        image=export_chev_pair[0][0],
        compound="left",
        width=export_btn_w,
        height=28,
        fg_color=THEME["secondary"],
        hover_color=THEME["secondary_hover"],
        text_color=THEME["on_secondary"],
        command=_toggle_export_menu,
    )
    export_btn.grid(row=0, column=1, padx=(4, 4), pady=8)

    copy_all_btn = ctk.CTkButton(
        toolbar,
        text=t("queue.log.copy_all"),
        width=0,
        height=28,
        fg_color=THEME["secondary"],
        hover_color=THEME["secondary_hover"],
        text_color=THEME["on_secondary"],
        command=_copy_all,
    )
    copy_all_btn.grid(row=0, column=2, padx=(0, 4), pady=8)

    clear_btn = ctk.CTkButton(
        toolbar,
        text=t("queue.log.clear"),
        width=0,
        height=28,
        fg_color=THEME["secondary"],
        hover_color=THEME["secondary_hover"],
        text_color=THEME["on_secondary"],
        command=_clear_all,
    )
    clear_btn.grid(row=0, column=3, padx=(0, 12), pady=8)

    # Slim pill-button filter bar directly under the header toolbar.
    filter_bar = ctk.CTkFrame(root, fg_color="transparent")
    filter_bar.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 6))

    filter_btns: dict[str, ctk.CTkButton] = {}
    filter_colors = {
        "all": (THEME["accent"], THEME["accent_hover"]),
        "errors": (THEME["error"], "#DC2626"),
        "warnings": (THEME["warning"], "#D97706"),
    }

    def _insert_display_line(line: str) -> None:
        tag = _line_tag(line) or "body"
        display = _format_display_line(line)
        raw_tb.insert("end", display + "\n", (tag,))

    def _render_filtered_logs() -> None:
        textbox.configure(state="normal")
        textbox.delete("1.0", "end")
        mode = active_filter[0]
        for line in raw_lines:
            if _matches_log_filter(line, mode):
                _insert_display_line(line)
        raw_tb.see("end")
        textbox.configure(state="disabled")

    def _style_filter_buttons() -> None:
        mode = active_filter[0]
        for key, btn in filter_btns.items():
            if key == mode:
                if key == "errors":
                    fg, hov, txt_col = THEME["error"], THEME["error_hover"], THEME["on_error"]
                elif key == "warnings":
                    fg, hov, txt_col = THEME["warning"], THEME["warning_hover"], THEME["on_warning"]
                else:
                    fg, hov, txt_col = THEME["accent"], THEME["accent_hover"], THEME["on_accent"]
            else:
                fg, hov, txt_col = THEME["secondary"], THEME["secondary_hover"], THEME["text"]
            btn.configure(fg_color=fg, hover_color=hov, text_color=txt_col, border_color=THEME["bg"])

    def _set_filter(mode: str) -> None:
        if mode not in filter_btns:
            return
        active_filter[0] = mode
        _style_filter_buttons()
        _render_filtered_logs()

    for col_idx, (mode_key, label_key) in enumerate(
        (
            ("all", "queue.log.filter_all"),
            ("errors", "queue.log.filter_errors"),
            ("warnings", "queue.log.filter_warnings"),
        )
    ):
        fbtn = ctk.CTkButton(
            filter_bar,
            text=t(label_key),
            width=0,
            height=24,
            corner_radius=12,
            border_width=2,
            border_color=THEME["bg"],
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            text_color=THEME["text"],
            font=ctk.CTkFont(size=11, weight="bold"),
            command=lambda m=mode_key: _set_filter(m),
        )
        fbtn.grid(row=0, column=col_idx, padx=(0, 6))
        filter_btns[mode_key] = fbtn

    filter_all_btn = filter_btns["all"]
    filter_err_btn = filter_btns["errors"]
    filter_warn_btn = filter_btns["warnings"]

    textbox = ctk.CTkTextbox(
        root,
        fg_color=THEME["surface"],
        border_width=1,
        border_color=THEME["border"],
        corner_radius=10,
        font=ctk.CTkFont(family="Consolas", size=12),
        wrap="word",
        state="disabled",
    )
    textbox.grid(row=2, column=0, sticky="nsew", padx=12, pady=(0, 12))

    raw_tb = textbox._textbox
    _configure_journal_textbox(raw_tb)
    _set_filter("all")

    def _select_all(_e=None) -> str:
        raw_tb.focus_set()
        raw_tb.tag_add("sel", "1.0", "end-1c")
        return "break"

    def _copy_sel(_e=None) -> str:
        try:
            text = raw_tb.get("sel.first", "sel.last")
        except tk.TclError:
            text = ""
        if text:
            _write_clip(text)
        return "break"

    def _on_ctrl(event) -> str | None:
        code = getattr(event, "keycode", None)
        if code == 67:  # C
            return _copy_sel()
        if code == 65:  # A
            return _select_all()
        return None

    raw_tb.bind("<Control-KeyPress>", _on_ctrl)
    ctx_menu = tk.Menu(
        root,
        tearoff=0,
        bg=THEME["surface"],
        fg=THEME["text"],
        activebackground=THEME["accent"],
        activeforeground="#FFFFFF",
        bd=0,
        relief="flat",
    )
    ctx_menu.add_command(label=t("queue.log.copy_selected"), command=_copy_sel)
    ctx_menu.add_command(label=t("queue.log.copy_all"), command=_copy_all)
    ctx_menu.add_separator()
    ctx_menu.add_command(label=t("queue.log.clear"), command=_clear_all)
    raw_tb.bind(
        "<Button-3>",
        lambda e: (ctx_menu.tk_popup(e.x_root, e.y_root), ctx_menu.grab_release(), "break")[2],
    )

    install_focus_rings_recursive(root)
    nav_widgets = [
        export_btn,
        copy_all_btn,
        clear_btn,
        filter_all_btn,
        filter_err_btn,
        filter_warn_btn,
        raw_tb,
    ]
    bind_tab_traversal(root, lambda: nav_widgets, enable_arrows=True)
    for btn in (export_btn, copy_all_btn, clear_btn, filter_all_btn, filter_err_btn, filter_warn_btn):
        btn.bind("<Return>", lambda _e, b=btn: (b.invoke(), "break")[1])
        btn.bind("<KP_Enter>", lambda _e, b=btn: (b.invoke(), "break")[1])
        btn.bind("<space>", lambda _e, b=btn: (b.invoke(), "break")[1])

    def _on_any_click(event) -> None:
        clicked = getattr(event, "widget", None)
        if clicked is None:
            return
        clicked_path = str(clicked)
        if export_menu_open[0]:
            menu_path = str(export_menu)
            exp_path = str(export_btn)
            in_menu = clicked_path == menu_path or clicked_path.startswith(menu_path + ".")
            in_btn = clicked_path == exp_path or clicked_path.startswith(exp_path + ".")
            if not in_menu and not in_btn:
                _close_export_menu(restore_focus=False)
        if clear_state[0] == "confirm":
            clear_path = str(clear_btn)
            if not (clicked_path == clear_path or clicked_path.startswith(clear_path + ".")):
                _restore_clear_btn()

    root.bind("<Button-1>", _on_any_click, add="+")

    def _shutdown() -> None:
        if closing[0]:
            return
        closing[0] = True
        for holder in (copy_flash_id, export_flash_id, clear_timer_id, poll_log_id, poll_parent_id):
            if holder[0] is not None:
                try:
                    root.after_cancel(holder[0])
                except Exception:
                    pass
                holder[0] = None
        try:
            root.destroy()
        except Exception:
            pass

    def _poll_log() -> None:
        poll_log_id[0] = None
        if closing[0]:
            return
        cleared, new_lines = tailer.poll()
        if cleared or new_lines:
            at_bottom = raw_tb.yview()[1] >= 0.98
            textbox.configure(state="normal")
            if cleared:
                raw_lines.clear()
                textbox.delete("1.0", "end")
            mode = active_filter[0]
            appended_any = False
            for line in new_lines:
                raw_lines.append(line)
                if _matches_log_filter(line, mode):
                    _insert_display_line(line)
                    appended_any = True
            if at_bottom and appended_any:
                raw_tb.see("end")
            textbox.configure(state="disabled")
        poll_log_id[0] = root.after(150, _poll_log)

    def _apply_journal_theme(mode: str) -> None:
        set_theme(mode)
        current_theme[0] = mode
        ctk.set_appearance_mode(mode)
        root.configure(fg_color=THEME["bg"])
        toolbar.configure(fg_color=THEME["surface"], border_color=THEME["border"])
        header_lbl.configure(text_color=THEME["text"])
        export_chev_pair[0] = make_chevron_images(THEME["on_secondary"], size=12)
        export_menu.configure(fg_color=THEME["popup_bg"], border_color=THEME["popup_border"])
        for ob in export_menu_btns:
            ob.configure(
                text_color=THEME["text"],
                hover_color=THEME["popup_hover"],
                border_color=THEME["popup_bg"],
            )
        _restore_export_btn()
        if copy_flash_id[0] is None:
            copy_all_btn.configure(
                fg_color=THEME["secondary"],
                hover_color=THEME["secondary_hover"],
                text_color=THEME["on_secondary"],
            )
        if clear_state[0] == "idle":
            clear_btn.configure(
                fg_color=THEME["secondary"],
                hover_color=THEME["secondary_hover"],
                text_color=THEME["on_secondary"],
            )
        _style_filter_buttons()
        textbox.configure(fg_color=THEME["surface"], border_color=THEME["border"])
        _configure_journal_textbox(raw_tb)
        try:
            ctx_menu.configure(
                bg=THEME["popup_bg"],
                fg=THEME["text"],
                activebackground=THEME["accent"],
                activeforeground=THEME["on_accent"],
            )
        except Exception:
            pass
        apply_titlebar_theme(root, mode)

    def _poll_parent() -> None:
        poll_parent_id[0] = None
        if closing[0]:
            return
        if parent_pid > 0 and not is_parent_process_alive(parent_pid):
            _shutdown()
            return
        try:
            new_theme = resolve_startup_theme(resolved_settings)
            if new_theme != current_theme[0]:
                _apply_journal_theme(new_theme)
        except OSError:
            pass
        poll_parent_id[0] = root.after(500, _poll_parent)

    def _on_escape(_e=None) -> str | None:
        if export_menu_open[0]:
            _close_export_menu(restore_focus=True)
            return "break"
        _shutdown()
        return "break"

    root.protocol("WM_DELETE_WINDOW", _shutdown)
    root.bind("<Escape>", _on_escape)
    _poll_log()
    if parent_pid > 0:
        poll_parent_id[0] = root.after(500, _poll_parent)
    root.mainloop()
    return 0
