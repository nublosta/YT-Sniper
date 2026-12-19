from __future__ import annotations

import ctypes
import re
import threading
import uuid
from collections import deque
from pathlib import Path
from typing import Callable

import customtkinter as ctk

from ..clipboard import short_url_title
from ..config import THEME, AppConfig, get_icon_path
from ..engine import (
    EngineError,
    UserCancelledError,
    YTDLPEngine,
    check_disk_space,
    estimate_job_size_bytes,
    purge_stale_temp_dirs,
)
from ..i18n import SUPPORTED_CODES, detect_system_language, get_language, set_language, t
from ..models import (
    AudioTrackOption,
    DownloadJob,
    EnvironmentStatus,
    ErrorCategory,
    JobStatus,
    TranslatedError,
    VideoFormatOption,
)
from ..queue_manager import DownloadQueueManager
from ..title_localizer import get_tier2_cooldown_state, is_title_in_locale
from ..tool_updater import run_background_auto_updates
from .console_window import ConsoleLogWindow
from .dialogs import (
    AuthRequiredDialog,
    ConfirmExitDialog,
    DependencyGuideDialog,
    ErrorDialog,
    MissingDependenciesDialog,
    ToolsAndCookiesDialog,
)
from .media_card import MediaCard
from .queue_panel import QueuePanel
from .top_bar import TopBar
from .url_bar import UrlBar

BASE_WIDTH = 980
MIN_WIDTH = 860
OUTER_GRID_PAD_Y = 60
GEOMETRY_RE = re.compile(r"^(?P<w>\d+)x(?P<h>\d+)(?P<pos>[+-]-?\d+[+-]-?\d+)?$")


def _is_error_log_line(line: str, is_error: bool = False) -> bool:
    if is_error:
        return True
    stripped = (line or "").lstrip()
    return stripped.startswith(("ERROR:", "✖"))


class YTSniperApp(ctk.CTk):
    def __init__(self, app_config: AppConfig | None = None, start_hidden: bool = False) -> None:
        self.config_ = app_config if app_config is not None else AppConfig()
        initial_lang = (
            self.config_.language
            if self.config_.language
            else detect_system_language(SUPPORTED_CODES, fallback="en")
        )
        set_language(initial_lang)

        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("dark-blue")
        try:
            if hasattr(ctypes, "windll"):
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("YTSniper.App")
        except Exception:
            pass
        super().__init__(fg_color=THEME["bg"])
        self._start_hidden = bool(start_hidden)
        self._closing = False
        self._is_fetching = False
        self._tools_dialog: ToolsAndCookiesDialog | None = None
        self._console_window: ConsoleLogWindow | None = None
        self._lang_overlay: ctk.CTkFrame | None = None
        self._log_buffer: deque[str] = deque(maxlen=2000)
        self._reveal_after_id: str | None = None
        try:
            self.attributes("-alpha", 0.0)
        except Exception:
            pass
        if not self._start_hidden:
            self._reveal_after_id = self.after(300, self._reveal_window)
        self.title("YT-Sniper")
        icon_path = get_icon_path()
        if icon_path is not None:
            icon_str = str(icon_path)
            self._apply_icon(icon_str)
            self.after(250, lambda p=icon_str: self._apply_icon(p))

        self.engine = YTDLPEngine(self.config_)
        self._fetch_gen = 0
        self._pending_prompts: list[threading.Event] = []
        self._prompt_lock = threading.Lock()
        self._reported_failed_jobs: set[str] = set()
        purge_stale_temp_dirs()

        self.columnconfigure(0, weight=1)
        self.rowconfigure(3, weight=1)

        self.top_bar = TopBar(
            self,
            self.config_,
            self.engine,
            self.ui_call,
            self.log,
            self._on_env_changed,
            on_open_tools=self.open_tools_dialog,
            on_open_console=self.open_console_window,
            on_language_changed=self._on_language_changed,
        )
        self.top_bar.grid(row=0, column=0, sticky="ew", padx=14, pady=(12, 6))
        self.url_bar = UrlBar(self, self.fetch_metadata, on_add_batch=self.add_batch_urls)
        self.url_bar.grid(row=1, column=0, sticky="ew", padx=14, pady=6)
        self.media_card = MediaCard(
            self,
            self.ui_call,
            self.add_job,
            on_reset=self.url_bar.clear,
            on_cancel_fetch=self.cancel_fetch,
            is_duplicate_job=self._is_duplicate_active_or_queued,
        )
        self.media_card.grid(row=2, column=0, sticky="ew", padx=14, pady=6)
        self.bind("<Escape>", self._on_escape_key, add="+")

        self.queue = DownloadQueueManager(
            self.engine,
            on_job_updated=lambda j: self.ui_call(lambda job=j: self._on_job_updated(job)),
            on_log=lambda l: self.ui_call(lambda line=l: self.log(line)),
            on_auth_required=self._ask_auth_required,
        )
        self.queue_panel = QueuePanel(
            self,
            self.config_,
            self.queue.cancel_job,
            self.queue.clear_finished,
            log_collapsed=self.config_.log_collapsed,
            on_layout_changed=self._on_queue_layout_changed,
            on_folder_changed=self._on_download_folder_changed,
            on_clear_pending=self._clear_pending_jobs,
            on_clear_cancelled_failed=self.queue.clear_cancelled_failed,
            on_clear_all=self._clear_all_jobs,
            on_cancel_all=self._cancel_all_jobs,
            on_clear_logs=self.clear_logs,
            on_retry=self.retry_job,
        )
        self.queue_panel.grid(row=3, column=0, sticky="nsew", padx=14, pady=(6, 12))

        self._apply_initial_geometry()
        self._on_env_changed()
        env = self.config_.check_environment()
        self.log(t("log.base_dir", path=env.base_dir))
        if env.yt_dlp_ok:
            self.log(t("log.ytdlp_ready", source=self.config_.yt_dlp_source))
        else:
            self.log(t("log.ytdlp_missing"))
        if env.ffmpeg_ok and env.ffprobe_ok:
            self.log(t("log.ffmpeg_ready", source=self.config_.ffmpeg_source))
        else:
            self.log(t("log.ffmpeg_missing"))
        if env.aria2c_ok:
            self.log(t("log.aria2c_ready", source=self.config_.aria2c_source))
        if env.deno_ok:
            self.log(t("log.deno_ready", source=self.config_.deno_source))

        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self._apply_dark_titlebar()
        if not self._start_hidden:
            try:
                self.attributes("-alpha", 1.0)
            except Exception:
                pass
        self._was_hidden_or_minimized = False
        self._restore_gen = 0
        self._restore_after_id: str | None = None
        self._restore_failsafe_after_id: str | None = None
        self._in_restore_update = False
        self._restore_ready = True
        self.bind("<Unmap>", self._on_root_unmap, add="+")
        self.bind("<Map>", self._on_root_map, add="+")
        if not self._start_hidden:
            self._start_background_auto_updates()

    # ----------------------------------------------------------------- helpers
    def _start_background_auto_updates(self) -> None:
        def _worker() -> None:
            run_background_auto_updates(
                self.config_,
                on_log=lambda msg: self.ui_call(lambda m=msg: self.log(m)),
                on_updated=lambda: self.ui_call(self._on_env_changed),
            )

        threading.Thread(target=_worker, name="tool-auto-update", daemon=True).start()
    def _scale(self) -> float:
        try:
            return float(self._get_window_scaling()) or 1.0
        except Exception:
            return 1.0

    def _compute_min_height(self) -> int:
        self.update_idletasks()
        scale = self._scale()
        top_req = int(round((self.top_bar.winfo_reqheight()
                             + self.url_bar.winfo_reqheight()
                             + self.media_card.winfo_reqheight()) / scale))
        qp_req = self.queue_panel.get_required_height(scale=scale)
        return top_req + qp_req + OUTER_GRID_PAD_Y

    def _max_screen_logical_height(self) -> int:
        scale = self._scale()
        return max(600, int(round((self.winfo_screenheight() - 48) / scale)))

    def _apply_initial_geometry(self) -> None:
        min_h = self._compute_min_height()
        max_h = self._max_screen_logical_height()
        target_h = min(max_h, min_h)
        self.minsize(MIN_WIDTH, min(min_h, max_h))
        if self._start_hidden:
            self.geometry(f"{BASE_WIDTH}x{target_h}+-32000+-32000")
            return
        scale = self._scale()
        win_w_px = int(round(BASE_WIDTH * scale))
        win_h_px = int(round(target_h * scale))
        x = max(0, (self.winfo_screenwidth() - win_w_px) // 2)
        y = max(0, (self.winfo_screenheight() - win_h_px) // 2)
        self.geometry(f"{BASE_WIDTH}x{target_h}+{x}+{y}")

    def _apply_dark_titlebar(self) -> None:
        try:
            if hasattr(ctypes, "windll"):
                hwnd = ctypes.windll.user32.GetParent(self.winfo_id()) or self.winfo_id()
                val = ctypes.c_int(1)
                for attr in (20, 19):
                    ctypes.windll.dwmapi.DwmSetWindowAttribute(
                        hwnd, attr, ctypes.byref(val), ctypes.sizeof(val)
                    )
        except Exception:
            pass

    def _reveal_window(self) -> None:
        self._reveal_after_id = None
        if self._closing or self._start_hidden:
            return
        try:
            if self.winfo_exists():
                self.attributes("-alpha", 1.0)
                self.lift()
        except Exception:
            pass

    def _is_restore_tracking_active(self) -> bool:
        return bool(
            getattr(self, "_restore_ready", False)
            and getattr(self, "_window_exists", False)
            and not getattr(self, "_closing", False)
            and not getattr(self, "_start_hidden", False)
        )

    def _cancel_restore_timers(self) -> None:
        for attr in ("_restore_after_id", "_restore_failsafe_after_id"):
            aid = getattr(self, attr, None)
            if aid is not None:
                try:
                    self.after_cancel(aid)
                except Exception:
                    pass
                setattr(self, attr, None)

    def _mark_hidden_or_minimized(self) -> None:
        self._restore_gen += 1
        self._cancel_restore_timers()
        self._was_hidden_or_minimized = True
        try:
            self.attributes("-alpha", 0.0)
        except Exception:
            pass

    def withdraw(self) -> None:
        if self._is_restore_tracking_active():
            self._mark_hidden_or_minimized()
        super().withdraw()

    def iconify(self) -> None:
        if self._is_restore_tracking_active():
            self._mark_hidden_or_minimized()
        super().iconify()

    def deiconify(self) -> None:
        if getattr(self, "_closing", False):
            return
        if not self._is_restore_tracking_active():
            super().deiconify()
            return
        try:
            state = self.state()
        except Exception:
            state = ""
        was_hidden = self._was_hidden_or_minimized or (state in ("iconic", "withdrawn"))
        if not was_hidden:
            super().deiconify()
            return
        self._was_hidden_or_minimized = True
        try:
            self.attributes("-alpha", 0.0)
        except Exception:
            pass
        super().deiconify()
        self._begin_restore_reveal()

    def _on_root_unmap(self, event=None) -> None:
        if event is not None and event.widget is not self:
            return
        if not self._is_restore_tracking_active():
            return
        try:
            state = self.state()
        except Exception:
            return
        if state in ("iconic", "withdrawn"):
            self._mark_hidden_or_minimized()

    def _on_root_map(self, event=None) -> None:
        if event is not None and event.widget is not self:
            return
        if not self._is_restore_tracking_active() or self._in_restore_update:
            return
        need_reveal = self._was_hidden_or_minimized
        if not need_reveal:
            try:
                alpha = float(self.attributes("-alpha"))
            except Exception:
                alpha = 1.0
            if alpha < 1.0 and self._restore_after_id is None:
                need_reveal = True
        if need_reveal:
            self._begin_restore_reveal()

    def _begin_restore_reveal(self) -> None:
        if not self._is_restore_tracking_active() or self._in_restore_update:
            return
        self._restore_gen += 1
        gen = self._restore_gen
        self._cancel_restore_timers()
        self._was_hidden_or_minimized = False
        try:
            self.attributes("-alpha", 0.0)
        except Exception:
            pass
        self._in_restore_update = True
        try:
            self.update()
        except Exception:
            pass
        finally:
            self._in_restore_update = False
        try:
            state = self.state()
        except Exception:
            state = ""
        if (
            not self._is_restore_tracking_active()
            or not self.winfo_exists()
            or gen != self._restore_gen
            or self._was_hidden_or_minimized
            or state in ("iconic", "withdrawn")
        ):
            return
        self._restore_after_id = self.after(60, lambda g=gen: self._finish_restore_reveal(g, failsafe=False))
        self._restore_failsafe_after_id = self.after(220, lambda g=gen: self._finish_restore_reveal(g, failsafe=True))

    def _finish_restore_reveal(self, gen: int, failsafe: bool = False) -> None:
        if failsafe:
            self._restore_failsafe_after_id = None
        else:
            self._restore_after_id = None
        if not self._is_restore_tracking_active() or gen != self._restore_gen:
            return
        try:
            if not self.winfo_exists() or self.state() in ("iconic", "withdrawn"):
                return
            if not failsafe:
                self.update_idletasks()
                self.attributes("-alpha", 1.0)
                if self._restore_failsafe_after_id is not None:
                    try:
                        self.after_cancel(self._restore_failsafe_after_id)
                    except Exception:
                        pass
                    self._restore_failsafe_after_id = None
            else:
                self.attributes("-alpha", 1.0)
        except Exception:
            pass

    def _apply_icon(self, icon_path: str) -> None:
        if self._closing:
            return
        try:
            if self.winfo_exists():
                self.iconbitmap(icon_path)
        except Exception:
            pass

    def ui_call(self, fn) -> None:
        """Marshal a callable onto the Tk main thread (safe from worker threads)."""
        if self._closing:
            return
        try:
            self.after(0, fn)
        except (RuntimeError, Exception):
            pass

    def log(self, line: str, is_error: bool = False) -> None:
        self._log_buffer.append(line)
        win = getattr(self, "_console_window", None)
        if win is not None and win.winfo_exists():
            win.append_line(line)
        elif (
            hasattr(self, "top_bar")
            and not self.top_bar.has_console_error_indicator
            and _is_error_log_line(line, is_error=is_error)
        ):
            self.top_bar.set_console_error_indicator(True)

    def clear_logs(self) -> None:
        self._log_buffer.clear()
        win = getattr(self, "_console_window", None)
        if win is not None and win.winfo_exists():
            win.clear_display()
        if hasattr(self, "top_bar"):
            self.top_bar.set_console_error_indicator(False)

    def _on_console_closed(self) -> None:
        self._console_window = None

    def open_console_window(self) -> ConsoleLogWindow | None:
        if self._closing:
            return None
        if hasattr(self, "top_bar"):
            self.top_bar.set_console_error_indicator(False)
        win = self._console_window
        if win is not None and win.winfo_exists():
            win.show()
            return win
        win = ConsoleLogWindow(
            self,
            initial_lines=list(self._log_buffer),
            on_clear=self.clear_logs,
            on_closed=self._on_console_closed,
        )
        self._console_window = win
        win.show()
        return win

    def _on_env_changed(self) -> None:
        if hasattr(self, "media_card"):
            env = self.config_.check_environment()
            self.media_card.set_environment(env.yt_dlp_ok, env.aria2c_ok, env.cookies_ok)

    def _get_lang_overlay(self) -> ctk.CTkFrame:
        overlay = self._lang_overlay
        if overlay is not None:
            try:
                if overlay.winfo_exists():
                    return overlay
            except Exception:
                pass
        overlay = ctk.CTkFrame(
            self,
            fg_color=THEME["bg"],
            corner_radius=0,
            border_width=0,
        )
        self._lang_overlay = overlay
        return overlay

    def _on_language_changed(self, lang_code: str) -> None:
        active = set_language(lang_code)
        self.config_.set_language(active)
        overlay = self._get_lang_overlay()
        try:
            overlay.place(relx=0, rely=0, relwidth=1, relheight=1)
            overlay.lift()
            self.update_idletasks()
        except Exception:
            pass
        try:
            self.top_bar.apply_language()
            self.url_bar.apply_language()
            self.media_card.apply_language()
            self.queue_panel.apply_language()
            if self._console_window is not None and self._console_window.winfo_exists():
                self._console_window.apply_language()
        finally:
            try:
                self.update_idletasks()
            except Exception:
                pass
            try:
                overlay.place_forget()
            except Exception:
                pass
            try:
                self.update_idletasks()
            except Exception:
                pass

    def _on_download_folder_changed(self, target: Path) -> None:
        self.log(t("log.download_dir_changed", path=str(target)))

    def _adjust_window_height(self, delta: int) -> None:
        self.update_idletasks()
        min_h = self._compute_min_height()
        max_h = self._max_screen_logical_height()
        clamped_min = min(min_h, max_h)
        self.minsize(MIN_WIDTH, clamped_min)
        try:
            if self.state() == "zoomed":
                return
            m = GEOMETRY_RE.match(self.geometry())
            if not m:
                return
            scale = self._scale()
            cur_w_logical = max(MIN_WIDTH, int(round(int(m.group("w")) / scale)))
            cur_h_logical = int(round(int(m.group("h")) / scale))
            pos = m.group("pos") or ""
            target_h = max(clamped_min, min(max_h, cur_h_logical + delta))
            self.geometry(f"{cur_w_logical}x{target_h}{pos}")
            self.update_idletasks()
        except Exception:
            pass

    def _on_queue_layout_changed(self, list_visible: bool) -> None:
        block_h = self.queue_panel.get_list_block_height(scale=self._scale())
        if list_visible:
            self._last_list_delta = block_h
            self._adjust_window_height(block_h)
        else:
            delta = getattr(self, "_last_list_delta", block_h)
            self._last_list_delta = 0
            self._adjust_window_height(-delta)

    # ------------------------------------------------------------------ modals
    def _reload_environment(self) -> EnvironmentStatus:
        self.top_bar.refresh()
        return self.config_.check_environment()

    def _is_duplicate_active_or_queued(self, job: DownloadJob) -> bool:
        return self.queue.has_matching_active_or_queued(job)

    def _sync_queue_mode(self) -> None:
        busy = self.queue.has_active_or_pending()
        self.url_bar.set_queue_mode(busy)
        self.media_card.set_queue_mode(busy)
        self.queue_panel.set_cancel_all_enabled(busy)

    def _cancel_all_jobs(self) -> list[str]:
        ids = self.queue.cancel_all()
        self._sync_queue_mode()
        return ids

    def _clear_pending_jobs(self) -> list[str]:
        ids = self.queue.clear_pending()
        if ids:
            self.log(t("log.pending_cleared", count=len(ids)))
        self._sync_queue_mode()
        return ids

    def _clear_all_jobs(self) -> list[str]:
        ids = self.queue.clear_all()
        self._sync_queue_mode()
        return ids

    def _on_tools_closed(self) -> None:
        self._tools_dialog = None

    def open_tools_dialog(self) -> None:
        if self._closing:
            return
        if self._tools_dialog is not None and self._tools_dialog.winfo_exists():
            try:
                self._tools_dialog.lift()
                self._tools_dialog.focus_force()
            except Exception:
                pass
            return
        dlg = ToolsAndCookiesDialog(
            self,
            self.config_,
            self.engine,
            self.ui_call,
            self.log,
            self._reload_environment,
            self.top_bar.select_cookies,
            self.show_dependency_guide,
            on_closed=self._on_tools_closed,
            trigger_widgets=[self.top_bar.tools_btn, self.top_bar.status_pill],
        )
        self._tools_dialog = dlg
        dlg.show()

    def show_dependency_guide(self, dep_key: str) -> str:
        if self._closing:
            return "cancel"
        dlg = DependencyGuideDialog(self, dep_key, self.config_, self._reload_environment)
        return dlg.show()

    def _ask_on_ui_thread(self, dialog_fn: Callable[[], bool], default: bool = False) -> bool:
        if self._closing:
            return default
        if threading.current_thread() is threading.main_thread():
            return dialog_fn()
        ev = threading.Event()
        holder = [default]
        with self._prompt_lock:
            self._pending_prompts.append(ev)

        def run() -> None:
            try:
                if not self._closing:
                    holder[0] = dialog_fn()
            finally:
                ev.set()

        self.ui_call(run)
        ev.wait()
        with self._prompt_lock:
            if ev in self._pending_prompts:
                self._pending_prompts.remove(ev)
        return holder[0]

    def _ask_auth_required(self) -> bool:
        def prompt() -> bool:
            if AuthRequiredDialog(self).show() != "select_cookies":
                return False
            return self.top_bar.select_cookies()

        return self._ask_on_ui_thread(prompt, default=False)

    # ------------------------------------------------------------------ actions
    def _on_escape_key(self, _event=None) -> None:
        if self._is_fetching:
            self.cancel_fetch()

    def _finish_fetch(self, token: int, gen: int | None = None) -> None:
        if gen is not None and gen != self._fetch_gen:
            return
        if token == self.media_card._token:
            self._is_fetching = False
            self.url_bar.set_busy(False)

    def cancel_fetch(self) -> bool:
        """Cancel the active metadata fetch, kill yt-dlp subprocess, and reset UI immediately."""
        if not self._is_fetching:
            return False
        self._fetch_gen += 1
        self._is_fetching = False
        self.engine.cancel_fetch()
        self.url_bar.set_busy(False)
        self.media_card.reset_preview(clear_url=False)
        self.log("[fetch] Cancelled by user")
        return True

    def _get_missing_critical_deps(self, env: EnvironmentStatus | None = None) -> list[str]:
        status = env if env is not None else self.config_.check_environment()
        missing: list[str] = []
        if not status.yt_dlp_ok:
            missing.append("yt-dlp")
        if not (status.ffmpeg_ok and status.ffprobe_ok):
            missing.append("ffmpeg / ffprobe")
        return missing

    def _ensure_critical_deps_or_prompt(self, fallback_missing: list[str] | None = None) -> bool:
        missing = self._get_missing_critical_deps()
        if not missing and fallback_missing:
            missing = list(fallback_missing)
        if not missing:
            return True
        if MissingDependenciesDialog(self, missing).show() == "open_tools":
            self.open_tools_dialog()
        return False

    def fetch_metadata(self, url: str) -> None:
        if self._is_fetching:
            return
        if not self._ensure_critical_deps_or_prompt():
            return

        self._fetch_gen += 1
        gen = self._fetch_gen
        self._is_fetching = True
        self.url_bar.set_busy(True)
        token = self.media_card.begin_loading(url)
        self.log(t("log.fetching", url=url))
        localize_on = bool(self.media_card.localize_title_switch.get())
        target_lang = get_language()

        def _is_stale() -> bool:
            return self._closing or gen != self._fetch_gen or token != self.media_card._token

        def work() -> None:
            tier1_probe_result: tuple[str | None, str | None] | None = None
            tier1_checked = False
            try:
                meta = self.engine.fetch_metadata(
                    url,
                    on_log=lambda l: self.ui_call(lambda line=l: None if _is_stale() else self.log(line)),
                    on_auth_required=lambda: False if _is_stale() else self._ask_auth_required(),
                    localize_title=localize_on,
                    target_lang=target_lang,
                    is_cancelled=lambda: self._closing or gen != self._fetch_gen,
                )
                if _is_stale():
                    return
                orig_title = meta.original_title or meta.title
                if not is_title_in_locale(orig_title, target_lang):
                    if localize_on:
                        tier1_checked = True
                        if meta.title != orig_title or meta.thumbnail_url != meta.original_thumbnail_url:
                            tier1_probe_result = (meta.title, meta.thumbnail_url)
                    elif get_tier2_cooldown_state()[0]:
                        tier1_probe_result = self.engine.check_tier1_localization(
                            meta, target_lang=target_lang
                        )
                        tier1_checked = True
                if _is_stale():
                    return
            except UserCancelledError:
                def on_cancelled() -> None:
                    if _is_stale():
                        return
                    self.media_card.show_cancelled(token)
                    self._finish_fetch(token, gen)
                    self.log("[fetch] Cancelled by user")

                self.ui_call(on_cancelled)
                return
            except EngineError as e:
                translated = e.translated

                def show_err() -> None:
                    if _is_stale():
                        return
                    self.media_card.show_error(token, translated.reason)
                    self._finish_fetch(token, gen)
                    self.log(t("log.fetch_failed", reason=translated.reason), is_error=True)
                    if translated.category == ErrorCategory.DEPENDENCY_MISSING:
                        self._ensure_critical_deps_or_prompt(fallback_missing=["yt-dlp"])
                    else:
                        ErrorDialog(self, translated).show()

                self.ui_call(show_err)
                return
            except Exception as e:  # noqa: BLE001
                msg = str(e)
                translated = TranslatedError(ErrorCategory.UNKNOWN, msg, msg)

                def show_unexpected() -> None:
                    if _is_stale():
                        return
                    self.media_card.show_error(token, msg)
                    self._finish_fetch(token, gen)
                    self.log(t("log.fetch_failed", reason=msg), is_error=True)
                    ErrorDialog(self, translated).show()

                self.ui_call(show_unexpected)
                return

            def show_ok() -> None:
                if _is_stale():
                    return
                self.media_card.show_metadata(
                    token,
                    meta,
                    tier1_probe_result=tier1_probe_result,
                    tier1_checked=tier1_checked,
                )
                self._finish_fetch(token, gen)
                self.log(t("log.loaded", title=meta.title))

            self.ui_call(show_ok)

        threading.Thread(target=work, daemon=True).start()

    def retry_job(self, job_id: str) -> None:
        with self.queue._lock:
            existing = self.queue._jobs.get(job_id)
        if existing is None or existing.status not in (JobStatus.CANCELLED, JobStatus.FAILED):
            return
        est_bytes = estimate_job_size_bytes(existing)
        ok, disk_err = check_disk_space(self.config_.downloads_dir, est_bytes)
        if not ok and disk_err is not None:
            self.log(f"✖ {disk_err.reason}", is_error=True)
            ErrorDialog(self, disk_err).show()
            return
        self._reported_failed_jobs.discard(job_id)
        retried = self.queue.retry_job(job_id)
        if retried is not None:
            self.log(t("log.queued", title=retried.title))
            self._sync_queue_mode()

    def _ensure_download_deps(self) -> bool:
        return self._ensure_critical_deps_or_prompt()

    def add_job(self, job: DownloadJob, has_separate_audio: bool) -> None:
        if self._is_fetching or self.media_card.is_fetching or job.video_option is None:
            return
        if self.queue.has_matching_active_or_queued(job):
            self.media_card.refresh_action_state()
            return
        if not self._ensure_download_deps():
            return
        est_bytes = estimate_job_size_bytes(job)
        ok, disk_err = check_disk_space(self.config_.downloads_dir, est_bytes)
        if not ok and disk_err is not None:
            self.log(f"✖ {disk_err.reason}", is_error=True)
            ErrorDialog(self, disk_err).show()
            return
        self.queue.enqueue(job, has_separate_audio)
        self.url_bar.mark_urls_seen([job.url])
        self.url_bar.clear()
        self.log(t("log.queued", title=job.title))
        self._sync_queue_mode()

    def add_batch_urls(self, urls: list[str]) -> None:
        """Queue one or more URLs using the active MediaCard quality/audio/subtitle/MKV preset."""
        if self._is_fetching or self.media_card.is_fetching:
            return
        clean_urls = list(dict.fromkeys(u.strip() for u in urls if u and u.strip()))
        if not clean_urls:
            return
        if not self._ensure_download_deps():
            return

        preset = self.media_card.get_batch_preset()
        meta = self.media_card.meta
        jobs: list[DownloadJob] = []

        for url in clean_urls:
            if meta is not None and url == meta.url:
                v = next(
                    (o for o in meta.video_options if o.label == self.media_card.video_menu.get()),
                    meta.video_options[0],
                )
                sel_audios = self.media_card.audio_picker.get_selected()
                if not sel_audios and meta.audio_options:
                    sel_audios = [meta.audio_options[0]]
                sel_subs = [] if v.is_audio_only else self.media_card.sub_picker.get_selected()
                jobs.append(
                    DownloadJob(
                        job_id=uuid.uuid4().hex[:8],
                        url=url,
                        title=meta.title,
                        video_option=v,
                        selected_audios=sel_audios,
                        selected_subtitles=sel_subs,
                        keep_mkv=bool(preset["keep_mkv"]),
                        has_separate_audio=meta.has_separate_audio,
                        remove_sponsors=bool(preset.get("remove_sponsors", False)),
                        localize_title=bool(preset.get("localize_title", False)),
                    )
                )
            else:
                if preset["is_audio_only"]:
                    v_opt = VideoFormatOption(t("media.audio_only"), None, None, None, None, is_audio_only=True)
                else:
                    sel = f"bv*[height<={preset['height']}]" if preset["height"] else "bv*"
                    v_opt = VideoFormatOption(preset["quality_label"], preset["height"], None, sel, sel)
                if preset["audio_langs"]:
                    a_opts = [
                        AudioTrackOption(
                            lang.upper(),
                            lang,
                            "",
                            f"ba[language^={lang}]",
                            f"ba[language^={lang}][ext=m4a]",
                        )
                        for lang in preset["audio_langs"]
                    ]
                else:
                    a_opts = [AudioTrackOption(t("media.audio_auto"), "", "", "bestaudio", "bestaudio[ext=m4a]")]
                jobs.append(
                    DownloadJob(
                        job_id=uuid.uuid4().hex[:8],
                        url=url,
                        title=short_url_title(url),
                        video_option=v_opt,
                        selected_audios=a_opts,
                        selected_subtitles=list(preset["subtitles"]),
                        keep_mkv=bool(preset["keep_mkv"]),
                        has_separate_audio=True,
                        remove_sponsors=bool(preset.get("remove_sponsors", False)),
                    )
                )

        total_est = sum(estimate_job_size_bytes(j) for j in jobs)
        ok, disk_err = check_disk_space(self.config_.downloads_dir, total_est)
        if not ok and disk_err is not None:
            self.log(f"✖ {disk_err.reason}", is_error=True)
            ErrorDialog(self, disk_err).show()
            return

        for j in jobs:
            self.queue.enqueue(j, j.has_separate_audio)
        self.url_bar.mark_urls_seen([j.url for j in jobs])
        self.url_bar.clear()
        if len(jobs) >= 2:
            self.log(t("log.batch_queued", count=len(jobs)))
        else:
            self.log(t("log.queued", title=jobs[0].title))
        self._sync_queue_mode()

    def _on_job_updated(self, job: DownloadJob) -> None:
        self.queue_panel.update_job(job)
        self._sync_queue_mode()
        if job.status == JobStatus.FAILED and job.job_id not in self._reported_failed_jobs:
            self._reported_failed_jobs.add(job.job_id)
            reason = job.error_message or t("err.download_failed")
            self.log(f"✖ {reason}", is_error=True)
            translated = TranslatedError(
                ErrorCategory.UNKNOWN,
                reason,
                job.raw_error_log or reason,
            )
            ErrorDialog(self, translated).show()

    def _confirm_exit_with_active_downloads(self) -> bool:
        return ConfirmExitDialog(self).show() == "exit"

    def on_close(self, force: bool = False) -> None:
        if self._closing or getattr(self, "_confirming_exit", False):
            return
        if not force and self.queue.has_active_or_pending():
            self._confirming_exit = True
            try:
                should_exit = self._confirm_exit_with_active_downloads()
            finally:
                self._confirming_exit = False
            if not should_exit:
                return
        self._closing = True
        self._fetch_gen += 1
        self.engine.cancel_fetch()
        if self._reveal_after_id is not None:
            try:
                self.after_cancel(self._reveal_after_id)
            except Exception:
                pass
            self._reveal_after_id = None
        self._cancel_restore_timers()
        with self._prompt_lock:
            for ev in self._pending_prompts:
                ev.set()
        if self._tools_dialog is not None and self._tools_dialog.winfo_exists():
            try:
                self._tools_dialog._finish("close")
            except Exception:
                pass
        self._tools_dialog = None
        if self._console_window is not None and self._console_window.winfo_exists():
            try:
                self._console_window.close()
            except Exception:
                pass
        self._console_window = None
        ToolsAndCookiesDialog.cleanup_root(self)
        self.top_bar.shutdown()
        self.url_bar.shutdown()
        self.media_card.shutdown()
        self.queue_panel.shutdown()
        self.queue.shutdown()
        self.destroy()
