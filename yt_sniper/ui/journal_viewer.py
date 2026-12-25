from __future__ import annotations

import ctypes
import os
import re
import sys
import tempfile
import threading
import tkinter as tk
from pathlib import Path

from ..config import THEME, get_journal_icon_path
from ..i18n import set_language, t
from ..log_sanitizer import sanitize_log_text
from .keyboard import bind_tab_traversal, install_focus_rings_recursive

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


def run_journal_viewer(
    log_path: str | Path,
    *,
    parent_pid: int = 0,
    lang: str | None = None,
) -> int:
    """Launch the standalone Journal viewer GUI process."""
    if lang:
        set_language(lang)

    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(_JOURNAL_APP_USER_MODEL_ID)
        except Exception:
            pass

    import customtkinter as ctk

    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("dark-blue")

    path = Path(log_path)
    tailer = JournalLogTailer(path)
    closing = [False]
    copy_flash_id: list[str | None] = [None]
    clear_state: list[str] = ["idle"]
    clear_timer_id: list[str | None] = [None]
    poll_log_id: list[str | None] = [None]
    poll_parent_id: list[str | None] = [None]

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
            wid = int(root.winfo_id())
            hwnd = int(ctypes.windll.user32.GetParent(wid)) or wid
            val = ctypes.c_int(1)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, 20, ctypes.byref(val), ctypes.sizeof(val)
            )
        except Exception:
            pass

    root.columnconfigure(0, weight=1)
    root.rowconfigure(1, weight=1)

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
        text = textbox.get("1.0", "end-1c")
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
                text_color="#FFFFFF",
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
                hover_color="#D97706",
                text_color="#111827",
            )
            clear_timer_id[0] = root.after(3000, _restore_clear_btn)
            return
        if clear_state[0] != "confirm":
            return
        _cancel_clear_timer()
        truncate_log_file(path)
        tailer.reset()
        textbox.configure(state="normal")
        textbox.delete("1.0", "end")
        textbox.configure(state="disabled")
        clear_state[0] = "cleared"
        clear_btn.configure(
            text=t("queue.log.cleared"),
            fg_color=THEME["success"],
            hover_color=THEME["success"],
            text_color="#FFFFFF",
        )
        clear_timer_id[0] = root.after(1200, _restore_clear_btn)

    copy_all_btn = ctk.CTkButton(
        toolbar,
        text=t("queue.log.copy_all"),
        width=0,
        height=28,
        fg_color=THEME["secondary"],
        hover_color=THEME["secondary_hover"],
        command=_copy_all,
    )
    copy_all_btn.grid(row=0, column=1, padx=(4, 4), pady=8)

    clear_btn = ctk.CTkButton(
        toolbar,
        text=t("queue.log.clear"),
        width=0,
        height=28,
        fg_color=THEME["secondary"],
        hover_color=THEME["secondary_hover"],
        command=_clear_all,
    )
    clear_btn.grid(row=0, column=2, padx=(0, 12), pady=8)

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
    textbox.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 12))

    raw_tb = textbox._textbox
    raw_tb.tag_configure("sep", foreground=THEME["text_muted"])
    raw_tb.tag_configure("error", foreground=THEME["error"])
    raw_tb.tag_configure("warn", foreground=THEME["warning"])
    raw_tb.tag_configure("ok", foreground=THEME["success"])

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
    bind_tab_traversal(
        root,
        lambda: [copy_all_btn, clear_btn, raw_tb],
        enable_arrows=True,
    )
    for btn in (copy_all_btn, clear_btn):
        btn.bind("<Return>", lambda _e, b=btn: (b.invoke(), "break")[1])
        btn.bind("<KP_Enter>", lambda _e, b=btn: (b.invoke(), "break")[1])
        btn.bind("<space>", lambda _e, b=btn: (b.invoke(), "break")[1])

    def _on_any_click(event) -> None:
        if clear_state[0] != "confirm":
            return
        clicked = getattr(event, "widget", None)
        if clicked is None:
            return
        clear_path = str(clear_btn)
        clicked_path = str(clicked)
        if clicked_path == clear_path or clicked_path.startswith(clear_path + "."):
            return
        _restore_clear_btn()

    root.bind("<Button-1>", _on_any_click, add="+")

    def _shutdown() -> None:
        if closing[0]:
            return
        closing[0] = True
        for holder in (copy_flash_id, clear_timer_id, poll_log_id, poll_parent_id):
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
                textbox.delete("1.0", "end")
            for line in new_lines:
                tag = _line_tag(line)
                if tag:
                    raw_tb.insert("end", line + "\n", (tag,))
                else:
                    raw_tb.insert("end", line + "\n")
            if at_bottom:
                raw_tb.see("end")
            textbox.configure(state="disabled")
        poll_log_id[0] = root.after(150, _poll_log)

    def _poll_parent() -> None:
        poll_parent_id[0] = None
        if closing[0]:
            return
        if parent_pid > 0 and not is_parent_process_alive(parent_pid):
            _shutdown()
            return
        poll_parent_id[0] = root.after(500, _poll_parent)

    root.protocol("WM_DELETE_WINDOW", _shutdown)
    root.bind("<Escape>", lambda _e: _shutdown())
    _poll_log()
    if parent_pid > 0:
        poll_parent_id[0] = root.after(500, _poll_parent)
    root.mainloop()
    return 0
