from __future__ import annotations

import ctypes
import os
import re
import subprocess
import sys
import threading
import uuid
from collections import deque
from pathlib import Path
from typing import Callable

import customtkinter as ctk

from .. import __version__
from ..bridge import (
    BridgeStatus,
    detect_bridge_status,
    read_bridge_manifest,
    resolve_launch_command,
    write_bridge_manifest,
)
from ..clipboard import (
    build_channel_tab_url,
    classify_youtube_url,
    extract_channel_base_and_tab,
    is_valid_http_url,
    normalize_youtube_url,
    short_url_title,
)
from ..single_instance import focus_existing_window
from ..config import THEME, AppConfig, apply_titlebar_theme, detect_windows_app_theme, get_base_dir, get_icon_path, set_theme
from ..engine import (
    DEFAULT_PLAYLIST_LIMIT,
    EngineError,
    UserCancelledError,
    YTDLPEngine,
    build_playlist_batch_video_options,
    check_disk_space,
    estimate_job_size_bytes,
    is_single_author_playlist,
    purge_stale_temp_dirs,
)
from ..i18n import SUPPORTED_CODES, detect_system_language, get_language, set_language, t
from ..log_sanitizer import LogFormatter
from ..models import (
    AudioTrackOption,
    DownloadJob,
    EnvironmentStatus,
    ErrorCategory,
    JobStatus,
    PlaylistEntry,
    TranslatedError,
    VideoFormatOption,
    VideoMetadata,
)
from ..queue_manager import DownloadQueueManager
from ..title_localizer import (
    Tier1CacheStatus,
    Tier1PrefetchCache,
    get_tier2_cooldown_state,
    is_title_in_locale,
    localize_video_metadata,
)
from ..tool_updater import run_background_auto_updates
from .console_window import ConsoleLogWindow
from .journal_viewer import append_log_line, create_session_log_path, truncate_log_file
from .dialogs import (
    AuthRequiredDialog,
    ConfirmExitDialog,
    DarkModal,
    DependencyGuideDialog,
    ErrorDialog,
    MissingDependenciesDialog,
    PlaylistModeDialog,
    PlaylistSelectDialog,
    ToolsAndCookiesDialog,
)
from .keyboard import ALT_STATE_MASK, bind_tab_traversal, install_focus_rings_recursive, match_ctrl_letter
from .media_card import MediaCard, _MediaDropdownBase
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
    return stripped.startswith("✖")


def _is_critical_auto_update_log(msg: str) -> bool:
    low = (msg or "").lower()
    if not low.startswith("[auto-update]"):
        return False
    if any(
        phrase in low
        for phrase in (
            "no available upgrade found",
            "no newer package versions",
            "no applicable upgrade found",
            "no installed package found",
            "up to date",
            "skipped",
        )
    ):
        return False
    return any(
        pat in low
        for pat in ("environment probe failed:", " update failed:", " error:")
    )


class YTSniperApp(ctk.CTk):
    def __init__(
        self,
        app_config: AppConfig | None = None,
        start_hidden: bool = False,
        initial_fetch_url: str | None = None,
        bridge_status_provider: Callable[[], BridgeStatus] | None = None,
        defer_reveal: bool = False,
    ) -> None:
        self.config_ = app_config if app_config is not None else AppConfig()
        initial_lang = (
            self.config_.language
            if self.config_.language
            else detect_system_language(SUPPORTED_CODES, fallback="en")
        )
        set_language(initial_lang)

        initial_theme = set_theme(self.config_.theme)
        ctk.set_appearance_mode(initial_theme)
        ctk.set_default_color_theme("dark-blue")
        try:
            if hasattr(ctypes, "windll"):
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("YTSniper.App")
        except Exception:
            pass
        super().__init__(fg_color=THEME["bg"])
        self._start_hidden = bool(start_hidden)
        self._defer_reveal = bool(defer_reveal)
        self._initial_fetch_url = (initial_fetch_url or "").strip() or None
        self._bridge_status_provider = bridge_status_provider
        self._bridge_status: BridgeStatus | None = None
        self._topmost_after_id: str | None = None
        self._initial_fetch_after_id: str | None = None
        self._theme_poll_after_id: str | None = None
        self._closing = False
        self._is_fetching = False
        self._tools_dialog: ToolsAndCookiesDialog | None = None
        self._console_window: ConsoleLogWindow | None = None
        self._journal_proc: subprocess.Popen | None = None
        self._journal_log_path: Path = create_session_log_path(os.getpid())
        truncate_log_file(self._journal_log_path)
        self._active_modal: DarkModal | None = None
        self._lang_overlay: ctk.CTkFrame | None = None
        self._log_buffer: deque[str] = deque(maxlen=2000)
        self._log_formatter = LogFormatter(verbose=False)
        self._critical_error_count: int = 0
        self._reveal_after_id: str | None = None
        # Keep the window withdrawn and transparent while widgets are built
        # so no half-rendered skeleton flashes behind the startup splash.
        try:
            self.attributes("-alpha", 0.0)
        except Exception:
            pass
        if not self._start_hidden:
            try:
                self.withdraw()
            except Exception:
                pass
        if not self._start_hidden and not self._defer_reveal:
            self._reveal_after_id = self.after(300, self._reveal_window)
        self.title("YT-Sniper")
        icon_path = get_icon_path()
        if icon_path is not None:
            icon_str = str(icon_path)
            self._apply_icon(icon_str)
            self.after(250, lambda p=icon_str: self._apply_icon(p))

        self.engine = YTDLPEngine(self.config_)
        self.tier1_cache = Tier1PrefetchCache()
        self._fetch_gen = 0
        self._playlist_wizard_active: bool = False
        self._playlist_wizard_is_channel: bool = False
        self._playlist_wizard_entries: list[PlaylistEntry] = []
        self._playlist_wizard_index: int = 0
        self._playlist_prefetch_gen: int = 0
        self._show_probe_gen: int = 0
        self._show_probe_timeout_s: float = 15.0
        self._show_probe_timeout_id: str | None = None
        self._playlist_prefetch_lock = threading.Lock()
        self._playlist_prefetch_cache: dict[
            str, tuple[VideoMetadata, tuple[str | None, str | None] | None, bool]
        ] = {}
        self._pending_prompts: list[threading.Event] = []
        self._prompt_lock = threading.Lock()
        self._reported_failed_jobs: set[str] = set()
        self._reported_completed_jobs: set[str] = set()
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
            on_update_bridge=self.update_bridge,
            on_theme_changed=self._on_theme_changed,
        )
        self.top_bar.grid(row=0, column=0, sticky="ew", padx=14, pady=(12, 6))
        self.url_bar = UrlBar(
            self,
            self.fetch_metadata,
            on_add_batch=self.add_batch_urls,
            app_config=self.config_,
        )
        self.url_bar.grid(row=1, column=0, sticky="ew", padx=14, pady=6)
        self.media_card = MediaCard(
            self,
            self.ui_call,
            self.add_job,
            on_reset=self.url_bar.clear,
            on_cancel_fetch=self.cancel_fetch,
            is_duplicate_job=self._is_duplicate_active_or_queued,
            on_add_playlist_batch=self.add_playlist_batch_jobs,
            on_skip_playlist_item=self.skip_playlist_wizard_current,
            on_exit_playlist=self.exit_playlist_wizard,
            on_apply_channel_remaining=self.apply_channel_settings_to_remaining,
            tier1_cache=self.tier1_cache,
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
            on_pause=self._pause_active_job,
            on_resume=self._resume_paused_job,
            on_download_now=self._download_job_now,
            get_queue_order=self.queue.get_pending_order,
        )
        self.queue_panel.grid(row=3, column=0, sticky="nsew", padx=14, pady=(6, 12))

        self._apply_initial_geometry()
        install_focus_rings_recursive(self)
        self._step_focus = bind_tab_traversal(
            self,
            self._get_focus_order,
            enable_arrows=True,
            can_arrow_navigate=self._can_arrow_navigate,
        )
        self.bind_all("<Control-Return>", self._on_hotkey_ctrl_enter, add="+")
        self.bind_all("<Control-KP_Enter>", self._on_hotkey_ctrl_enter, add="+")
        self.bind_all("<Control-KeyPress>", self._on_global_ctrl_key, add="+")
        self._on_env_changed()
        env = self.config_.check_environment()
        self.log(f"[init] Base folder: {env.base_dir}")
        if env.yt_dlp_ok:
            self.log(f"[deps] yt-dlp ready ({self.config_.yt_dlp_source})")
        else:
            self.log("[deps] yt-dlp not found in app folder or system PATH")
        if env.ffmpeg_ok and env.ffprobe_ok:
            self.log(f"[deps] ffmpeg + ffprobe ready ({self.config_.ffmpeg_source})")
        else:
            self.log("[deps] ffmpeg/ffprobe missing in app folder or system PATH — merging blocked until installed")
        if env.aria2c_ok:
            self.log(f"[deps] aria2c ready ({self.config_.aria2c_source})")
        if env.deno_ok:
            self.log(f"[deps] deno ready ({self.config_.deno_source})")

        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self._apply_dark_titlebar()
        if not self._start_hidden and not self._defer_reveal:
            self.reveal_ready()
        self._was_hidden_or_minimized = False
        self._restore_gen = 0
        self._restore_after_id: str | None = None
        self._restore_failsafe_after_id: str | None = None
        self._in_restore_update = False
        self._restore_ready = True
        self.bind("<Unmap>", self._on_root_unmap, add="+")
        self.bind("<Map>", self._on_root_map, add="+")
        if self._bridge_status_provider is not None:
            self.refresh_bridge_status()
        elif not self._start_hidden:
            self._start_background_auto_updates()
            self._start_background_bridge_check()
        if not self._start_hidden:
            self._schedule_theme_poll()
        if self._initial_fetch_url and not self._defer_reveal:
            pending_url = self._initial_fetch_url
            self._initial_fetch_url = None
            self._initial_fetch_after_id = self.after(
                150, lambda u=pending_url: self.handle_external_fetch(u)
            )

    # ----------------------------------------------------------------- helpers
    def _start_background_auto_updates(self) -> None:
        def _worker() -> None:
            run_background_auto_updates(
                self.config_,
                on_log=lambda msg: self.ui_call(
                    lambda m=msg: self.log(m, is_error=_is_critical_auto_update_log(m))
                ),
                on_updated=lambda: self.ui_call(self._on_env_changed),
            )

        threading.Thread(target=_worker, name="tool-auto-update", daemon=True).start()

    def _start_background_bridge_check(self) -> None:
        def _worker() -> None:
            status = detect_bridge_status()
            self.ui_call(lambda s=status: self._apply_bridge_status(s))

        threading.Thread(target=_worker, name="bridge-status-check", daemon=True).start()

    def _apply_bridge_status(self, status: BridgeStatus) -> None:
        if self._closing:
            return
        self._bridge_status = status
        if hasattr(self, "top_bar"):
            self.top_bar.set_bridge_status(status)

    def refresh_bridge_status(self) -> BridgeStatus:
        provider = self._bridge_status_provider
        status = provider() if provider is not None else detect_bridge_status()
        self._apply_bridge_status(status)
        return status

    def _show_bridge_notice(self, message: str) -> None:
        dlg = DarkModal(self, title=t("dialog.bridge.title"), width=480, height=200)
        ctk.CTkLabel(
            dlg.card,
            text=t("dialog.bridge.title"),
            font=ctk.CTkFont(size=15, weight="bold"),
            text_color=THEME["coral"],
            anchor="w",
        ).grid(row=0, column=0, sticky="ew", padx=18, pady=(16, 6))
        ctk.CTkLabel(
            dlg.card,
            text=message,
            font=ctk.CTkFont(size=12),
            text_color=THEME["text"],
            anchor="w",
            justify="left",
            wraplength=430,
        ).grid(row=1, column=0, sticky="ew", padx=18, pady=(0, 14))
        btns = ctk.CTkFrame(dlg.card, fg_color="transparent")
        btns.grid(row=2, column=0, sticky="ew", padx=18, pady=(0, 16))
        ctk.CTkButton(
            btns,
            text=t("dialog.btn.ok"),
            width=96,
            height=32,
            fg_color=THEME["coral"],
            hover_color=THEME["coral_hover"],
            text_color="#FFFFFF",
            command=lambda: dlg._finish("ok"),
        ).pack(side="right")
        dlg.show()

    def update_bridge(self) -> BridgeStatus:
        """Sync bridge.json with the current executable and re-check StreamGrab compatibility."""
        old_manifest = read_bridge_manifest()
        old_ver = str(old_manifest.get("version") or "?") if old_manifest else None
        old_exe = str(old_manifest.get("exe_path") or "?") if old_manifest else None
        new_exe, _new_args = resolve_launch_command()
        try:
            written = write_bridge_manifest()
            if old_manifest is not None:
                self.log(
                    f"[bridge] Updated bridge.json ({written}): "
                    f"v{old_ver} · {old_exe} -> v{__version__} · {new_exe}"
                )
            else:
                self.log(f"[bridge] Registered bridge.json ({written}): v{__version__} · {new_exe}")
        except OSError as exc:
            self.log(f"✖ {exc}", is_error=True)
        status = self.refresh_bridge_status()
        if status.needs_update:
            if status.reason == "streamgrab_outdated":
                msg = t(
                    "dialog.bridge.streamgrab_outdated",
                    current=status.streamgrab.version or "?",
                    required=status.min_streamgrab_version,
                )
                self.log(
                    t(
                        "log.bridge_streamgrab_outdated",
                        current=status.streamgrab.version or "?",
                        required=status.min_streamgrab_version,
                    ),
                    is_error=True,
                )
                if not self._start_hidden:
                    self._show_bridge_notice(msg)
            elif status.reason == "bridge_version_mismatch":
                msg = t(
                    "dialog.bridge.version_mismatch",
                    current=status.streamgrab.bridge_version or "?",
                    required=status.expected_bridge_version,
                )
                self.log(
                    t(
                        "log.bridge_version_mismatch",
                        current=status.streamgrab.bridge_version or "?",
                        required=status.expected_bridge_version,
                    ),
                    is_error=True,
                )
                if not self._start_hidden:
                    self._show_bridge_notice(msg)
        return status

    def _clear_topmost(self) -> None:
        self._topmost_after_id = None
        if self._closing:
            return
        try:
            if self.winfo_exists():
                self.attributes("-topmost", False)
        except Exception:
            pass

    def bring_to_front(self) -> None:
        """Restore and focus the main window when triggered via single-instance IPC."""
        if self._closing or self._start_hidden:
            return
        try:
            state = self.state()
            if state in ("iconic", "withdrawn"):
                self.deiconify()
            self.attributes("-alpha", 1.0)
            self.lift()
            self.attributes("-topmost", True)
            if self._topmost_after_id is not None:
                try:
                    self.after_cancel(self._topmost_after_id)
                except Exception:
                    pass
            self._topmost_after_id = self.after(80, self._clear_topmost)
            self.focus_force()
        except Exception:
            pass
        focus_existing_window("YT-Sniper")

    def handle_external_fetch(self, raw_url: str) -> bool:
        """Accept a URL from --fetch CLI flag or IPC and route it into the fetch flow."""
        self._initial_fetch_after_id = None
        if not getattr(self, "_defer_reveal", False):
            self.bring_to_front()
        cleaned = str(raw_url or "").strip()
        if not cleaned:
            return False
        norm = normalize_youtube_url(cleaned)
        url = norm if norm is not None else (cleaned if is_valid_http_url(cleaned) else None)
        if url is None:
            self.url_bar._show_validation_error("url.invalid_input")
            return False
        self.log(f"[bridge] Received URL from StreamGrab: {url}")
        self.url_bar._set_text(url)
        self.url_bar._clear_validation_error()
        if classify_youtube_url(url) == "channel_playlists":
            self.url_bar._show_validation_error("url.select_specific_playlist")
            return False
        if self._is_fetching:
            self.cancel_fetch()
        self.fetch_metadata(url)
        return True

    def handle_ipc_message(self, msg: dict[str, object]) -> None:
        """Dispatch a validated IPC payload on the Tk main thread."""
        if self._closing:
            return
        action = str(msg.get("action") or "").strip().lower()
        if action == "fetch":
            self.handle_external_fetch(str(msg.get("url") or ""))
        elif action == "focus":
            self.bring_to_front()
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
        apply_titlebar_theme(self)

    def reveal_ready(self) -> None:
        """Finish layout offscreen and reveal the fully painted main window atomically."""
        if self._reveal_after_id is not None:
            try:
                self.after_cancel(self._reveal_after_id)
            except Exception:
                pass
            self._reveal_after_id = None
        if self._closing or self._start_hidden:
            return
        try:
            if not self.winfo_exists():
                return
            self.update_idletasks()
            if self.state() in ("iconic", "withdrawn"):
                self.deiconify()
            self.update_idletasks()
            self.update()
            self.attributes("-alpha", 1.0)
            self.lift()
            self.attributes("-topmost", True)
            if self._topmost_after_id is not None:
                try:
                    self.after_cancel(self._topmost_after_id)
                except Exception:
                    pass
            self._topmost_after_id = self.after(150, self._clear_topmost)
            self.focus_force()
            self._kbd_focus_visible = False
            self.url_bar.entry.focus_set()
            # Defer --fetch execution until after the first complete opaque frame is shown.
            self._defer_reveal = False
            if self._initial_fetch_url:
                pending_url = self._initial_fetch_url
                self._initial_fetch_url = None
                self._initial_fetch_after_id = self.after(
                    150, lambda u=pending_url: self.handle_external_fetch(u)
                )
        except Exception:
            pass

    def _reveal_window(self) -> None:
        self._reveal_after_id = None
        self.reveal_ready()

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

    @property
    def critical_error_count(self) -> int:
        return self._critical_error_count

    def _sync_console_error_count(self) -> None:
        if hasattr(self, "top_bar"):
            self.top_bar.set_console_error_count(self._critical_error_count)
        win = getattr(self, "_console_window", None)
        if win is not None:
            try:
                if win.winfo_exists():
                    win.set_error_count(self._critical_error_count)
            except Exception:
                pass

    def log(self, line: str, is_error: bool = False) -> None:
        critical = _is_error_log_line(line, is_error=is_error)
        formatted = self._log_formatter.format_line(line, is_error=critical)
        if formatted is not None:
            self._log_buffer.append(formatted)
            append_log_line(self._journal_log_path, formatted)
            win = getattr(self, "_console_window", None)
            if win is not None and win.winfo_exists():
                win.append_line(formatted)
        if critical:
            self._critical_error_count += 1
            self._sync_console_error_count()

    def clear_logs(self) -> None:
        self._log_buffer.clear()
        self._critical_error_count = 0
        truncate_log_file(self._journal_log_path)
        win = getattr(self, "_console_window", None)
        if win is not None and win.winfo_exists():
            win.clear_display()
        self._sync_console_error_count()

    def _on_console_closed(self) -> None:
        self._console_window = None

    def _terminate_journal_process(self) -> None:
        proc = getattr(self, "_journal_proc", None)
        self._journal_proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        try:
            self._journal_log_path.unlink(missing_ok=True)
        except OSError:
            pass

    def open_console_window(self) -> ConsoleLogWindow | None:
        if self._closing:
            return None
        if self._start_hidden:
            return None
        proc = self._journal_proc
        if proc is not None and proc.poll() is None:
            focus_existing_window(t("console.window.title"))
            return None
        if getattr(sys, "frozen", False):
            cmd = [
                sys.executable,
                "--journal-viewer",
                str(self._journal_log_path),
                "--parent-pid",
                str(os.getpid()),
                "--lang",
                get_language(),
                "--theme",
                self.config_.theme,
                "--settings-path",
                str(self.config_.settings_path),
            ]
        else:
            cmd = [
                sys.executable,
                str((get_base_dir() / "main.py").resolve()),
                "--journal-viewer",
                str(self._journal_log_path),
                "--parent-pid",
                str(os.getpid()),
                "--lang",
                get_language(),
                "--theme",
                self.config_.theme,
                "--settings-path",
                str(self.config_.settings_path),
            ]
        try:
            creationflags = 0
            if sys.platform == "win32":
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            self._journal_proc = subprocess.Popen(
                cmd,
                close_fds=True,
                creationflags=creationflags,
            )
        except Exception:
            self._journal_proc = None
        return None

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

    def _schedule_theme_poll(self) -> None:
        if self._closing or self._start_hidden:
            return
        if self._theme_poll_after_id is not None:
            return
        try:
            self._theme_poll_after_id = self.after(2500, self._poll_windows_theme)
        except Exception:
            self._theme_poll_after_id = None

    def _poll_windows_theme(self) -> None:
        self._theme_poll_after_id = None
        if self._closing or self._start_hidden:
            return
        if self.config_.follow_system_theme:
            os_theme = detect_windows_app_theme()
            if os_theme != self.config_.theme:
                self.config_.theme = os_theme
                self._apply_live_theme(os_theme)
        self._schedule_theme_poll()

    def _apply_live_theme(self, mode: str) -> None:
        from .top_bar import LanguageDropdownButton, _HoverTooltip

        active = set_theme(mode)
        try:
            _HoverTooltip.hide_for_parent()
        except Exception:
            pass
        try:
            LanguageDropdownButton.close_active()
        except Exception:
            pass
        overlay = self._get_lang_overlay()
        try:
            overlay.configure(fg_color=THEME["bg"])
            overlay.place(relx=0, rely=0, relwidth=1, relheight=1)
            overlay.lift()
            self.update_idletasks()
        except Exception:
            pass
        try:
            ctk.set_appearance_mode(active)
            self.configure(fg_color=THEME["bg"])
            apply_titlebar_theme(self, active)
            self.top_bar.apply_theme()
            self.url_bar.apply_theme()
            self.media_card.apply_theme()
            self.queue_panel.apply_theme()
            if self._tools_dialog is not None and self._tools_dialog.winfo_exists():
                self._tools_dialog.apply_theme()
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

    def _on_theme_changed(self, mode: str) -> None:
        active = self.config_.set_theme(mode, disable_follow=True)
        self._apply_live_theme(active)

    def _on_follow_theme_changed(self, follow: bool) -> None:
        resolved = self.config_.set_follow_system_theme(follow)
        self._apply_live_theme(resolved)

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
        self.log(f"[init] Download folder changed: {target}")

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

    def _pause_active_job(self, job_id: str) -> None:
        self.queue.pause_job(job_id)
        self._sync_queue_mode()

    def _resume_paused_job(self, job_id: str) -> None:
        self.queue.resume_job(job_id)
        self._sync_queue_mode()

    def _download_job_now(self, job_id: str) -> None:
        self.queue.prioritize_job(job_id)
        self._sync_queue_mode()

    def _cancel_all_jobs(self) -> list[str]:
        ids = self.queue.cancel_all()
        self._sync_queue_mode()
        return ids

    def _clear_pending_jobs(self) -> list[str]:
        ids = self.queue.clear_pending()
        if ids:
            self.log(f"[queue] Cleared {len(ids)} pending job(s)")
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
            self.top_bar.select_cookies_interactive,
            self.show_dependency_guide,
            on_closed=self._on_tools_closed,
            trigger_widgets=[self.top_bar.tools_btn, self.top_bar.status_pill],
            on_update_bridge=self.update_bridge,
            on_theme_changed=self._on_theme_changed,
            on_follow_theme_changed=self._on_follow_theme_changed,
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

    def _get_focus_order(self) -> list:
        widgets = [
            self.top_bar.update_bridge_btn,
            self.top_bar.theme_btn,
            self.top_bar.lang_menu,
            self.top_bar.tools_btn,
            self.top_bar.console_btn,
            self.url_bar.entry,
            self.url_bar.fetch_btn,
            self.url_bar.paste_btn,
            self.url_bar.auto_switch,
            self.media_card.reset_btn,
            self.media_card.skip_btn,
            self.media_card.video_menu,
            self.media_card.audio_picker,
            self.media_card.sub_picker,
            self.media_card.mkv_switch,
            self.media_card.localize_title_switch,
            self.media_card.sponsorblock_switch,
            self.media_card.download_btn,
            self.media_card.apply_remaining_btn,
        ]
        widgets.extend(self.queue_panel.get_focus_widgets())
        return widgets

    def _widget_in_window(self, widget, win) -> bool:
        if widget is None or win is None:
            return False
        try:
            w_path = str(widget)
            win_path = str(win)
            return w_path == win_path or w_path.startswith(win_path + ".")
        except Exception:
            return False

    def _has_open_dropdown(self) -> bool:
        active_dd = getattr(_MediaDropdownBase, "_active_instance", None)
        if active_dd is not None and getattr(active_dd, "_is_open", False):
            return True
        active_clear = getattr(QueuePanel, "_active_clear_panel", None)
        if active_clear is not None and getattr(active_clear, "_clear_menu_open", False):
            return True
        try:
            if self.grab_current() is not None:
                return True
        except Exception:
            pass
        try:
            lang_menu = getattr(self.top_bar, "lang_menu", None)
            if lang_menu is not None and getattr(lang_menu, "_is_open", False):
                return True
            dd = getattr(lang_menu, "_dropdown_menu", None) if lang_menu is not None else None
            if dd is not None and dd.winfo_exists() and dd.winfo_ismapped():
                return True
        except Exception:
            pass
        return False

    def _can_arrow_navigate(self) -> bool:
        return (not self._closing) and (not self._has_active_modal()) and (not self._has_open_dropdown())

    def _has_active_modal(self) -> bool:
        td = self._tools_dialog
        if td is not None:
            try:
                if td.winfo_exists():
                    return True
            except Exception:
                pass
        try:
            if self.grab_current() is not None:
                return True
        except Exception:
            pass
        try:
            for child in self.winfo_children():
                if isinstance(child, DarkModal) and child.winfo_exists():
                    return True
        except Exception:
            pass
        return False

    def _on_hotkey_ctrl_enter(self, _event=None) -> str | None:
        if self._closing or not self.winfo_exists():
            return None
        if self._has_active_modal() or self._is_fetching:
            return "break"
        if self.media_card.meta is not None and str(self.media_card.download_btn.cget("state")) == "normal":
            self.media_card.download_btn.invoke()
        return "break"

    def _on_hotkey_ctrl_shift_v(self, _event=None) -> str | None:
        if self._closing or not self.winfo_exists():
            return None
        if self._has_active_modal() or self._is_fetching:
            return "break"
        self.url_bar.paste_and_fetch()
        return "break"

    def _on_hotkey_ctrl_l(self, _event=None) -> str | None:
        if self._closing or not self.winfo_exists():
            return None
        try:
            if self.grab_current() is not None:
                return "break"
        except Exception:
            pass
        win = self._console_window
        if win is not None:
            try:
                if win.winfo_exists():
                    try:
                        focused = self.focus_get()
                    except Exception:
                        focused = None
                    if self._widget_in_window(focused, win):
                        win.close()
                    else:
                        self.open_console_window()
                    return "break"
            except Exception:
                pass
        self.open_console_window()
        return "break"

    def _on_hotkey_ctrl_t(self, _event=None) -> str | None:
        if self._closing or not self.winfo_exists():
            return None
        td = self._tools_dialog
        if td is not None:
            try:
                if td.winfo_exists():
                    try:
                        focused = self.focus_get()
                    except Exception:
                        focused = None
                    if self._widget_in_window(focused, td):
                        td.close()
                    else:
                        self.open_tools_dialog()
                    return "break"
            except Exception:
                pass
        if self._has_active_modal():
            return "break"
        self.open_tools_dialog()
        return "break"

    def _on_global_ctrl_key(self, event) -> str | None:
        if self._closing or not self.winfo_exists():
            return None
        state = int(getattr(event, "state", 0) or 0)
        if state & ALT_STATE_MASK:  # ignore AltGr / Alt combos (not Win32 NumLock 0x0008)
            return None
        keysym = str(getattr(event, "keysym", "") or "").lower()
        if keysym in ("return", "kp_enter"):
            return self._on_hotkey_ctrl_enter()
        if match_ctrl_letter(event, keycode=86, letters=("v", "cyrillic_em"), require_shift=True):
            return self._on_hotkey_ctrl_shift_v()
        if match_ctrl_letter(event, keycode=76, letters=("l", "cyrillic_de"), require_shift=False):
            return self._on_hotkey_ctrl_l()
        if match_ctrl_letter(event, keycode=84, letters=("t", "cyrillic_ie"), require_shift=False):
            return self._on_hotkey_ctrl_t()
        return None

    def _finish_fetch(self, token: int, gen: int | None = None) -> None:
        if gen is not None and gen != self._fetch_gen:
            return
        if token == self.media_card._token:
            self._is_fetching = False
            self.url_bar.set_busy(False)

    def _cancel_show_probe_timeout(self) -> None:
        aid = self._show_probe_timeout_id
        self._show_probe_timeout_id = None
        if aid is not None:
            try:
                self.after_cancel(aid)
            except Exception:
                pass

    def cancel_fetch(self) -> bool:
        """Cancel the active metadata fetch, kill yt-dlp subprocess, and reset UI immediately."""
        if not self._is_fetching:
            return False
        self._fetch_gen += 1
        self._show_probe_gen += 1
        self._cancel_show_probe_timeout()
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
        if classify_youtube_url(url) == "channel_playlists":
            self.url_bar._show_validation_error("url.select_specific_playlist")
            return
        if not self._ensure_critical_deps_or_prompt():
            return
        if self._playlist_wizard_active:
            self.exit_playlist_wizard(cancelled=False, reset_card=False)
        self._start_metadata_fetch(url)

    def _start_metadata_fetch(self, url: str, *, allow_playlist_flow: bool = True) -> None:
        self._fetch_gen += 1
        gen = self._fetch_gen
        self._is_fetching = True
        self.url_bar.set_busy(True)
        token = self.media_card.begin_loading(url)
        self.log(f"[meta] Fetching metadata: {url}")
        localize_on = bool(self.media_card.localize_title_switch.get())
        target_lang = get_language()
        url_kind = classify_youtube_url(url)
        ch_info = extract_channel_base_and_tab(url) if (allow_playlist_flow and url_kind == "channel_root") else None
        fetch_url = build_channel_tab_url(ch_info[0], "videos") if ch_info is not None else url

        def _is_stale() -> bool:
            return self._closing or gen != self._fetch_gen or token != self.media_card._token

        def work() -> None:
            tier1_probe_result: tuple[str | None, str | None] | None = None
            tier1_checked = False
            try:
                meta = self.engine.fetch_metadata(
                    fetch_url,
                    on_log=lambda l: self.ui_call(lambda line=l: None if _is_stale() else self.log(line)),
                    on_auth_required=lambda: False if _is_stale() else self._ask_auth_required(),
                    localize_title=localize_on,
                    target_lang=target_lang,
                    is_cancelled=lambda: self._closing or gen != self._fetch_gen,
                    playlist_limit=self.config_.playlist_preview_limit,
                    tier1_cache=self.tier1_cache,
                )
                if ch_info is not None:
                    meta.is_playlist = True
                    meta.is_show = False
                    meta.playlist_kind = "channel_root"
                    meta.url = ch_info[0]
                if _is_stale():
                    return
                if not meta.is_playlist:
                    orig_title = meta.original_title or meta.title
                    if not is_title_in_locale(orig_title, target_lang):
                        if localize_on:
                            tier1_checked = True
                            if meta.title != orig_title or meta.thumbnail_url != meta.original_thumbnail_url:
                                tier1_probe_result = (meta.title, meta.thumbnail_url)
                        elif get_tier2_cooldown_state()[0]:
                            tier1_probe_result = self.engine.check_tier1_localization(
                                meta, target_lang=target_lang, tier1_cache=self.tier1_cache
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
                    self.log("[meta] Cancelled by user")

                self.ui_call(on_cancelled)
                return
            except EngineError as e:
                translated = e.translated

                def show_err() -> None:
                    if _is_stale():
                        return
                    self.media_card.show_error(token, translated.reason)
                    self._finish_fetch(token, gen)
                    self.log(f"[meta] Fetch failed: {translated.reason}", is_error=True)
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
                    self.log(f"[meta] Fetch failed: {msg}", is_error=True)
                    ErrorDialog(self, translated).show()

                self.ui_call(show_unexpected)
                return

            def show_ok() -> None:
                if _is_stale():
                    return
                if allow_playlist_flow and meta.is_playlist:
                    self._finish_fetch(token, gen)
                    self._handle_playlist_loaded(meta)
                    return
                self.media_card.show_metadata(
                    token,
                    meta,
                    tier1_probe_result=tier1_probe_result,
                    tier1_checked=tier1_checked,
                    prefetch_tier1=True,
                )
                self._finish_fetch(token, gen)
                self.log(f"[meta] Loaded: {meta.title}")
                if self._playlist_wizard_active:
                    self._schedule_next_playlist_prefetch()

            self.ui_call(show_ok)

        threading.Thread(target=work, daemon=True).start()

    # ---------------------------------------------------------------- playlists
    def _active_cookies_path(self) -> Path | None:
        env = self.config_.check_environment()
        if env.cookies_ok and env.cookies_path and env.cookies_path.is_file():
            return env.cookies_path
        return None

    def _prompt_playlist_mode(self, meta: VideoMetadata) -> str:
        target_lang = get_language()
        first_50 = list(meta.entries[:50])
        needs_prefetch = any(
            bool(e.url)
            and not is_title_in_locale(e.title, target_lang)
            and self.tier1_cache.get(e.url, target_lang) is None
            for e in first_50
        )
        prefetch_runner: Callable[[threading.Event], None] | None = None
        if needs_prefetch:
            cookies_path = self._active_cookies_path()
            items = [(e.url, e.title) for e in first_50]

            def _run_prefetch(cancel_ev: threading.Event) -> None:
                self.tier1_cache.prefetch_batch(
                    items,
                    target_lang,
                    max_items=50,
                    max_workers=6,
                    cancel_event=cancel_ev,
                    cookies_path=cookies_path,
                )

            prefetch_runner = _run_prefetch
        author_check: Callable[[], bool] | None = None
        if meta.playlist_kind not in ("channel_root", "channel_tab"):
            author_check = lambda: is_single_author_playlist(meta.entries, meta.channel)
        return PlaylistModeDialog(
            self,
            meta,
            prefetch_runner=prefetch_runner,
            author_check=author_check,
        ).show()

    def _prompt_playlist_selection(self, meta: VideoMetadata, mode: str) -> list[PlaylistEntry] | None:
        is_ch_root = meta.playlist_kind == "channel_root"
        cookies_path = self._active_cookies_path()

        def _log_translate(msg: str) -> None:
            if self._closing:
                return
            self.ui_call(lambda m=msg: None if self._closing else self.log(m))

        def _localize_entry(
            entry: PlaylistEntry,
            target_lang: str,
            cancel_ev: threading.Event | None = None,
            entry_index: int | None = None,
        ):
            return localize_video_metadata(
                entry.url,
                entry.title,
                entry.thumbnail_url,
                target_lang,
                cookies_path=cookies_path,
                on_log=_log_translate,
                tier1_cache=self.tier1_cache,
                cancel_event=cancel_ev,
                entry_index=entry_index,
            )

        def _translate_tier2_entry(
            entry: PlaylistEntry,
            target_lang: str,
            cancel_ev: threading.Event | None = None,
            entry_index: int | None = None,
        ):
            return localize_video_metadata(
                entry.url,
                entry.title,
                entry.thumbnail_url,
                target_lang,
                cookies_path=cookies_path,
                on_log=_log_translate,
                tier1_cache=self.tier1_cache,
                skip_tier1=True,
                cancel_event=cancel_ev,
                entry_index=entry_index,
            )

        def _check_tier1_entry(entry: PlaylistEntry, target_lang: str):
            cached = self.tier1_cache.get_or_fetch(
                entry.url,
                target_lang,
                entry.title,
                cookies_path=cookies_path,
                on_log=None,
            )
            if cached.status == Tier1CacheStatus.HIT:
                return cached.title, cached.thumbnail_url
            return None, None

        def _prefetch_tab_tier1(entries: list[PlaylistEntry], target_lang: str, cancel_ev: threading.Event) -> None:
            self.tier1_cache.prefetch_batch(
                [(e.url, e.title) for e in entries[:50]],
                target_lang,
                max_items=50,
                max_workers=6,
                cancel_event=cancel_ev,
                cookies_path=cookies_path,
            )

        dlg = PlaylistSelectDialog(
            self,
            meta,
            mode=mode,
            default_select_all=not is_ch_root,
            channel_base_url=meta.url if is_ch_root else None,
            on_load_all=lambda target_url: self.engine.fetch_metadata(
                target_url,
                on_log=lambda l: self.ui_call(lambda line=l: self.log(line)),
                playlist_limit=None,
                track_active=True,
            ),
            on_fetch_tab=lambda tab_url, limit: self.engine.fetch_metadata(
                tab_url,
                on_log=lambda l: self.ui_call(lambda line=l: self.log(line)),
                playlist_limit=limit,
                track_active=True,
            ),
            on_cancel_load=self.engine.cancel_fetch,
            initial_localize_titles=bool(self.media_card.localize_title_switch.get()),
            # Initial prefetch stays Tier 1 only; active user toggle runs progressive Tier 2/3 fallback.
            on_localize_entry=_localize_entry,
            on_check_tier1_entry=_check_tier1_entry,
            tier1_cache=self.tier1_cache,
            on_translate_tier2_entry=_translate_tier2_entry,
            on_prefetch_tab_tier1=_prefetch_tab_tier1,
            on_log=_log_translate,
            on_open_console=self.open_console_window,
            preview_limit=self.config_.playlist_preview_limit,
        )
        if dlg.show() != "ok":
            return None
        self.media_card.set_localize_titles_enabled(dlg.localize_titles_enabled)
        return list(dlg.selected_entries)

    @staticmethod
    def _list_log_tag(meta: VideoMetadata) -> str:
        return "channel" if meta.playlist_kind in ("channel_root", "channel_tab") else "playlist"

    def _handle_playlist_loaded(self, meta: VideoMetadata) -> None:
        count = meta.entry_count or len(meta.entries)
        tag = self._list_log_tag(meta)
        self.log(f"[{tag}] Loaded: {meta.title} ({count} items)")
        is_ch_root = meta.playlist_kind == "channel_root"
        if not meta.entries and not is_ch_root:
            self.media_card.reset_preview(clear_url=False)
            return
        mode = self._prompt_playlist_mode(meta)
        if mode not in ("batch", "individual"):
            self.media_card.reset_preview(clear_url=False)
            self.log(f"[{tag}] Cancelled")
            return
        is_ch = meta.playlist_kind in ("channel_root", "channel_tab")
        if is_ch_root:
            selected = self._prompt_playlist_selection(meta, "individual")
            if not selected:
                self.media_card.reset_preview(clear_url=False)
                self.log(f"[{tag}] Cancelled")
                return
            self._start_playlist_individual_wizard(selected, is_channel=True)
            return
        selected = self._prompt_playlist_selection(meta, mode)
        if not selected:
            self.media_card.reset_preview(clear_url=False)
            self.log(f"[{tag}] Cancelled")
            return
        if mode == "batch" and not is_single_author_playlist(selected, meta.channel):
            mode = "individual"
        if mode == "batch":
            total_dur = sum(e.duration_seconds for e in selected if e.duration_seconds) or None
            batch_meta = VideoMetadata(
                url=meta.url,
                title=meta.title,
                channel=meta.channel,
                duration_seconds=total_dur,
                duration_text="",
                thumbnail_url=meta.thumbnail_url,
                video_options=build_playlist_batch_video_options(),
                audio_options=[AudioTrackOption(t("media.audio_auto"), "", "", "bestaudio", "bestaudio[ext=m4a]")],
                has_separate_audio=True,
                subtitles=[],
                is_playlist=True,
                is_show=True,
                playlist_kind="show",
                entry_count=len(selected),
                entries=list(selected),
            )
            self.media_card.set_playlist_wizard_state(None, None)
            token = (
                self.media_card._token
                if self.media_card.is_fetching
                else self.media_card.begin_loading(meta.url)
            )
            self._fetch_gen += 1
            gen = self._fetch_gen
            self._is_fetching = True
            self.url_bar.set_busy(True)
            self._probe_show_batch_tracks(batch_meta, selected[0], token, gen)
            return
        self._start_playlist_individual_wizard(selected, is_channel=is_ch)

    def _probe_show_batch_tracks(
        self,
        batch_meta: VideoMetadata,
        first_entry: PlaylistEntry,
        token: int,
        gen: int,
    ) -> None:
        """Probe the first selected /show/ episode while keeping the loading card visible."""
        self._cancel_show_probe_timeout()
        self._show_probe_gen += 1
        probe_gen = self._show_probe_gen
        default_audio = AudioTrackOption(t("media.audio_auto"), "", "", "bestaudio", "bestaudio[ext=m4a]")
        committed = [False]
        commit_lock = threading.Lock()

        def _is_stale() -> bool:
            return (
                self._closing
                or probe_gen != self._show_probe_gen
                or gen != self._fetch_gen
                or token != self.media_card._token
            )

        def _commit_on_ui(
            probed_audios: list[AudioTrackOption],
            probed_subs: list,
        ) -> None:
            if _is_stale():
                return
            self._cancel_show_probe_timeout()
            batch_meta.audio_options = probed_audios
            batch_meta.subtitles = probed_subs
            self.media_card.show_metadata(token, batch_meta)
            self._finish_fetch(token, gen)

        def _try_commit(
            probed_audios: list[AudioTrackOption],
            probed_subs: list,
            *,
            on_ui_thread: bool = False,
        ) -> None:
            with commit_lock:
                if committed[0]:
                    return
                committed[0] = True
            if on_ui_thread:
                _commit_on_ui(probed_audios, probed_subs)
            else:
                self.ui_call(lambda: _commit_on_ui(probed_audios, probed_subs))

        def _on_timeout() -> None:
            self._show_probe_timeout_id = None
            if _is_stale():
                return
            self.engine.cancel_fetch()
            self.log("[playlist] First-episode track probe timed out — using default audio.")
            _try_commit([default_audio], [], on_ui_thread=True)

        timeout_ms = max(1, int(round(self._show_probe_timeout_s * 1000)))
        self._show_probe_timeout_id = self.after(timeout_ms, _on_timeout)

        def _work() -> None:
            try:
                first_meta = self.engine.fetch_metadata(
                    first_entry.url,
                    localize_title=False,
                    is_cancelled=_is_stale,
                    track_active=True,
                )
            except UserCancelledError:
                return
            except Exception as exc:  # noqa: BLE001
                if _is_stale():
                    return
                msg = f"[playlist] First-episode track probe failed ({exc}) — using default audio."
                self.ui_call(lambda m=msg: None if _is_stale() else self.log(m))
                _try_commit([default_audio], [])
                return
            if _is_stale():
                return
            probed_audios: list[AudioTrackOption] = []
            seen_langs: set[str] = set()
            for a in first_meta.audio_options:
                lang = (a.language or "").strip()
                if not lang or a.best_format_id == "bestaudio":
                    continue
                if lang.lower() in seen_langs:
                    continue
                seen_langs.add(lang.lower())
                probed_audios.append(
                    AudioTrackOption(
                        label=a.label,
                        language=lang,
                        role=a.role,
                        best_format_id=f"ba[language^={lang}]",
                        m4a_format_id=f"ba[language^={lang}][ext=m4a]",
                        bitrate_kbps=a.bitrate_kbps,
                        note_label=a.note_label,
                        is_auto_dub=a.is_auto_dub,
                    )
                )
            if not probed_audios:
                probed_audios = [default_audio]
            batch_meta.original_language = first_meta.original_language
            probed_subs = list(first_meta.subtitles)
            _try_commit(probed_audios, probed_subs)

        threading.Thread(target=_work, name="show-batch-probe", daemon=True).start()

    def _build_batch_jobs_from_preset(self, entries: list[PlaylistEntry], preset: dict) -> list[DownloadJob]:
        """Build DownloadJob items for entries using a shared MediaCard preset."""
        is_audio_only = bool(preset.get("is_audio_only", False))
        height = preset.get("height")
        q_label = str(preset.get("quality_label") or t("media.quality_best"))
        if is_audio_only:
            v_opt = VideoFormatOption(t("media.audio_only"), None, None, None, None, is_audio_only=True)
        else:
            sel = f"bv*[height<={height}]" if height else "bv*"
            v_opt = VideoFormatOption(q_label, height, None, sel, sel)
        default_opt = AudioTrackOption(t("media.audio_auto"), "", "", "bestaudio", "bestaudio[ext=m4a]")
        selected_audio_objs = list(preset.get("selected_audios") or [])
        audio_langs = list(preset.get("audio_langs") or [])
        if selected_audio_objs:
            a_opts: list[AudioTrackOption] = []
            for a in selected_audio_objs:
                lang = (getattr(a, "language", "") or "").strip()
                if lang:
                    a_opts.append(
                        AudioTrackOption(
                            label=a.label or lang.upper(),
                            language=lang,
                            role=a.role,
                            best_format_id=f"ba[language^={lang}]",
                            m4a_format_id=f"ba[language^={lang}][ext=m4a]",
                            bitrate_kbps=a.bitrate_kbps,
                            note_label=a.note_label,
                            is_auto_dub=a.is_auto_dub,
                        )
                    )
                else:
                    a_opts.append(default_opt)
        elif audio_langs:
            lang_opts = [
                AudioTrackOption(
                    lang.upper(),
                    lang,
                    "",
                    f"ba[language^={lang}]",
                    f"ba[language^={lang}][ext=m4a]",
                )
                for lang in audio_langs
            ]
            a_opts = ([default_opt] + lang_opts) if preset.get("include_default_audio") else lang_opts
        else:
            a_opts = [default_opt]
        subs = [] if is_audio_only else list(preset.get("subtitles") or [])
        keep_mkv = bool(preset.get("keep_mkv", False))
        remove_sponsors = bool(preset.get("remove_sponsors", False))
        localize_title = bool(preset.get("localize_title", False))

        return [
            DownloadJob(
                job_id=uuid.uuid4().hex[:8],
                url=entry.url,
                title=entry.title,
                video_option=v_opt,
                selected_audios=list(a_opts),
                selected_subtitles=list(subs),
                keep_mkv=keep_mkv,
                has_separate_audio=True,
                remove_sponsors=remove_sponsors,
                localize_title=localize_title,
                needs_title_localization=localize_title,
            )
            for entry in entries
        ]

    def add_playlist_batch_jobs(self, entries: list[PlaylistEntry], preset: dict) -> None:
        """Enqueue all selected playlist entries with shared MediaCard batch settings."""
        if self._is_fetching or self.media_card.is_fetching or not entries:
            return
        if not self._ensure_download_deps():
            return
        jobs = self._build_batch_jobs_from_preset(entries, preset)
        localize_title = bool(preset.get("localize_title", False))
        total_est = sum(estimate_job_size_bytes(j) for j in jobs)
        ok, disk_err = check_disk_space(self.config_.downloads_dir, total_est)
        if not ok and disk_err is not None:
            self.log(f"✖ {disk_err.reason}", is_error=True)
            ErrorDialog(self, disk_err).show()
            return
        for j in jobs:
            self.queue.enqueue(j, True)
        if localize_title:
            self.queue.localize_queued_jobs_async(jobs)
        self.url_bar.mark_urls_seen([j.url for j in jobs])
        self.media_card.reset_preview(clear_url=True)
        self.log(f"[playlist] Batch queued: {len(jobs)} items")
        self._sync_queue_mode()

    def apply_channel_settings_to_remaining(self) -> int:
        """Explicitly copy current video settings to the remaining selected channel videos."""
        if (
            not self._playlist_wizard_active
            or not self._playlist_wizard_is_channel
            or self._is_fetching
            or self.media_card.is_fetching
            or self.media_card.is_localizing
            or self.media_card.meta is None
        ):
            return 0
        remaining_entries = list(self._playlist_wizard_entries[self._playlist_wizard_index + 1 :])
        if not remaining_entries:
            return 0
        if not self._ensure_download_deps():
            return 0
        current_job = self.media_card.build_current_job()
        preset = self.media_card.get_batch_preset()
        remaining_jobs = self._build_batch_jobs_from_preset(remaining_entries, preset)
        to_enqueue: list[tuple[DownloadJob, bool]] = []
        if current_job is not None and not self.queue.has_matching_active_or_queued(current_job):
            to_enqueue.append((current_job, self.media_card.meta.has_separate_audio))
        for rj in remaining_jobs:
            to_enqueue.append((rj, True))
        if not to_enqueue:
            return 0
        total_est = sum(estimate_job_size_bytes(j) for j, _ in to_enqueue)
        ok, disk_err = check_disk_space(self.config_.downloads_dir, total_est)
        if not ok and disk_err is not None:
            self.log(f"✖ {disk_err.reason}", is_error=True)
            ErrorDialog(self, disk_err).show()
            return 0
        for j, has_sep in to_enqueue:
            self.queue.enqueue(j, has_sep)
        if bool(preset.get("localize_title", False)) and remaining_jobs:
            self.queue.localize_queued_jobs_async(remaining_jobs)
        self.url_bar.mark_urls_seen([j.url for j, _ in to_enqueue])
        self.exit_playlist_wizard(cancelled=False, reset_card=True)
        self.log(f"[channel] Batch queued: {len(to_enqueue)} items")
        self._sync_queue_mode()
        return len(to_enqueue)

    def _start_playlist_individual_wizard(
        self,
        entries: list[PlaylistEntry],
        *,
        is_channel: bool = False,
    ) -> None:
        self._playlist_prefetch_gen += 1
        with self._playlist_prefetch_lock:
            self._playlist_prefetch_cache.clear()
        self._playlist_wizard_active = True
        self._playlist_wizard_is_channel = bool(is_channel)
        self._playlist_wizard_entries = list(entries)
        self._playlist_wizard_index = 0
        self._load_playlist_wizard_current()

    def _schedule_next_playlist_prefetch(self) -> None:
        if not self._playlist_wizard_active:
            return
        next_idx = self._playlist_wizard_index + 1
        if next_idx >= len(self._playlist_wizard_entries):
            return
        entry = self._playlist_wizard_entries[next_idx]
        with self._playlist_prefetch_lock:
            if entry.url in self._playlist_prefetch_cache:
                return
        prefetch_gen = self._playlist_prefetch_gen
        localize_on = bool(self.media_card.localize_title_switch.get())
        target_lang = get_language()

        def _prefetch() -> None:
            try:
                if self._closing or prefetch_gen != self._playlist_prefetch_gen:
                    return
                meta = self.engine.fetch_metadata(
                    entry.url,
                    localize_title=localize_on,
                    target_lang=target_lang,
                    is_cancelled=lambda: self._closing or prefetch_gen != self._playlist_prefetch_gen,
                    track_active=False,
                    tier1_cache=self.tier1_cache,
                )
                if self._closing or prefetch_gen != self._playlist_prefetch_gen:
                    return
                t1_res: tuple[str | None, str | None] | None = None
                t1_checked = False
                orig_title = meta.original_title or meta.title
                if not is_title_in_locale(orig_title, target_lang):
                    if localize_on:
                        t1_checked = True
                        if meta.title != orig_title or meta.thumbnail_url != meta.original_thumbnail_url:
                            t1_res = (meta.title, meta.thumbnail_url)
                    elif get_tier2_cooldown_state()[0]:
                        t1_res = self.engine.check_tier1_localization(
                            meta, target_lang=target_lang, tier1_cache=self.tier1_cache
                        )
                        t1_checked = True
                if self._closing or prefetch_gen != self._playlist_prefetch_gen:
                    return
                with self._playlist_prefetch_lock:
                    if prefetch_gen == self._playlist_prefetch_gen:
                        self._playlist_prefetch_cache[entry.url] = (meta, t1_res, t1_checked)
            except Exception:
                return

        threading.Thread(target=_prefetch, name="playlist-prefetch", daemon=True).start()

    def _load_playlist_wizard_current(self) -> None:
        if not self._playlist_wizard_active:
            return
        total = len(self._playlist_wizard_entries)
        if self._playlist_wizard_index >= total:
            self.exit_playlist_wizard(cancelled=False)
            return
        entry = self._playlist_wizard_entries[self._playlist_wizard_index]
        self.media_card.set_playlist_wizard_state(
            self._playlist_wizard_index + 1,
            total,
            allow_apply_remaining=self._playlist_wizard_is_channel,
        )
        with self._playlist_prefetch_lock:
            cached = self._playlist_prefetch_cache.pop(entry.url, None)
        if cached is not None:
            meta, t1_res, t1_checked = cached
            tok = self.media_card._token + 1
            self.media_card._token = tok
            self.media_card.show_metadata(
                tok,
                meta,
                tier1_probe_result=t1_res,
                tier1_checked=t1_checked,
                prefetch_tier1=True,
            )
            self.log(f"[meta] Loaded: {meta.title}")
            self._schedule_next_playlist_prefetch()
            return
        self._start_metadata_fetch(entry.url, allow_playlist_flow=False)

    def skip_playlist_wizard_current(self) -> None:
        """Remove/skip only the current video in Individual playlist mode without queuing it."""
        if not self._playlist_wizard_active:
            return
        if self._is_fetching:
            self._fetch_gen += 1
            self._is_fetching = False
            self.engine.cancel_fetch()
            self.url_bar.set_busy(False)
        if self._playlist_wizard_index < len(self._playlist_wizard_entries):
            skipped = self._playlist_wizard_entries.pop(self._playlist_wizard_index)
            tag = "channel" if self._playlist_wizard_is_channel else "playlist"
            self.log(f"[{tag}] Skipped: {skipped.title}")
        if self._playlist_wizard_index < len(self._playlist_wizard_entries):
            self._load_playlist_wizard_current()
        else:
            self.exit_playlist_wizard(cancelled=False)

    def exit_playlist_wizard(self, *, cancelled: bool = True, reset_card: bool = True) -> None:
        """Exit the Individual playlist wizard and clear remaining entries."""
        was_active = self._playlist_wizard_active
        tag = "channel" if self._playlist_wizard_is_channel else "playlist"
        self._playlist_wizard_active = False
        self._playlist_wizard_is_channel = False
        self._playlist_wizard_entries = []
        self._playlist_wizard_index = 0
        self._playlist_prefetch_gen += 1
        with self._playlist_prefetch_lock:
            self._playlist_prefetch_cache.clear()
        if self._is_fetching:
            self._fetch_gen += 1
            self._is_fetching = False
            self.engine.cancel_fetch()
            self.url_bar.set_busy(False)
        self.media_card.set_playlist_wizard_state(None, None)
        if reset_card:
            self.media_card.reset_preview(clear_url=not cancelled)
        if was_active:
            self.log(f"[{tag}] Cancelled" if cancelled else f"[{tag}] Finished")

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
            self.log(f"[download] Queued: {retried.title}")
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
        self.log(f"[download] Queued: {job.title}")
        self._sync_queue_mode()
        if self._playlist_wizard_active:
            self._playlist_wizard_index += 1
            if self._playlist_wizard_index < len(self._playlist_wizard_entries):
                self._load_playlist_wizard_current()
            else:
                self.exit_playlist_wizard(cancelled=False)
            return
        self.url_bar.clear()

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
                        channel=str(getattr(meta, "channel", "") or ""),
                        upload_date=str(getattr(meta, "upload_date", "") or ""),
                        description=str(getattr(meta, "description", "") or ""),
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
            self.log(f"[playlist] Batch queued: {len(jobs)} items")
        else:
            self.log(f"[download] Queued: {jobs[0].title}")
        self._sync_queue_mode()

    def _on_job_updated(self, job: DownloadJob) -> None:
        self.queue_panel.update_job(job)
        self._sync_queue_mode()
        if job.status == JobStatus.COMPLETED and job.job_id not in self._reported_completed_jobs:
            self._reported_completed_jobs.add(job.job_id)
            self.log(f"[download] Completed: {job.title}")
        elif job.status == JobStatus.FAILED and job.job_id not in self._reported_failed_jobs:
            self._reported_failed_jobs.add(job.job_id)
            reason = job.error_message or t("err.download_failed")
            self.log(f"[download] Failed: {reason}", is_error=True)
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
        self._show_probe_gen += 1
        self._cancel_show_probe_timeout()
        self.engine.cancel_fetch()
        if self._reveal_after_id is not None:
            try:
                self.after_cancel(self._reveal_after_id)
            except Exception:
                pass
            self._reveal_after_id = None
        for attr in ("_topmost_after_id", "_initial_fetch_after_id", "_theme_poll_after_id"):
            aid = getattr(self, attr, None)
            if aid is not None:
                try:
                    self.after_cancel(aid)
                except Exception:
                    pass
                setattr(self, attr, None)
        self._cancel_restore_timers()
        self._terminate_journal_process()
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
