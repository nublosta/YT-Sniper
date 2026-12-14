from __future__ import annotations

import ctypes
import threading
from typing import Callable

import customtkinter as ctk

from ..config import THEME, AppConfig, get_icon_path
from ..engine import EngineError, UserCancelledError, YTDLPEngine, purge_stale_temp_dirs
from ..models import DownloadJob, EnvironmentStatus, ErrorCategory, JobStatus, TranslatedError
from ..queue_manager import DownloadQueueManager
from .dialogs import AuthRequiredDialog, DependencyGuideDialog, ErrorDialog
from .media_card import MediaCard
from .queue_panel import QueuePanel
from .top_bar import TopBar
from .url_bar import UrlBar


class YTSniperApp(ctk.CTk):
    def __init__(self) -> None:
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("dark-blue")
        try:
            if hasattr(ctypes, "windll"):
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("YTSniper.App")
        except Exception:
            pass
        super().__init__(fg_color=THEME["bg"])
        self.title("YT-Sniper")
        self.geometry("1000x780")
        self.minsize(880, 680)

        self._closing = False
        icon_path = get_icon_path()
        if icon_path is not None:
            icon_str = str(icon_path)
            self._apply_icon(icon_str)
            self.after(250, lambda p=icon_str: self._apply_icon(p))

        self.config_ = AppConfig()
        self.engine = YTDLPEngine(self.config_)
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
            on_missing_dep=self.show_dependency_guide,
        )
        self.top_bar.grid(row=0, column=0, sticky="ew", padx=14, pady=(14, 8))
        self.url_bar = UrlBar(self, self.fetch_metadata)
        self.url_bar.grid(row=1, column=0, sticky="ew", padx=14, pady=6)
        self.media_card = MediaCard(self, self.ui_call, self.add_job)
        self.media_card.grid(row=2, column=0, sticky="ew", padx=14, pady=6)

        self.queue = DownloadQueueManager(
            self.engine,
            on_job_updated=lambda j: self.ui_call(lambda job=j: self._on_job_updated(job)),
            on_log=lambda l: self.ui_call(lambda line=l: self.queue_panel.append_log(line)),
            on_auth_required=self._ask_auth_required,
        )
        self.queue_panel = QueuePanel(self, self.config_, self.queue.cancel_job, self.queue.clear_finished)
        self.queue_panel.grid(row=3, column=0, sticky="nsew", padx=14, pady=(6, 14))

        self._on_env_changed()
        env = self.config_.check_environment()
        self.log(f"Base directory: {env.base_dir}")
        if env.yt_dlp_ok:
            self.log(f"yt-dlp ready ({self.config_.yt_dlp_source})")
        else:
            self.log("yt-dlp not found in app folder or system PATH.")
        if env.ffmpeg_ok and env.ffprobe_ok:
            self.log(f"ffmpeg + ffprobe ready ({self.config_.ffmpeg_source})")
        else:
            self.log("ffmpeg/ffprobe missing in app folder or system PATH — merging will be blocked until installed.")
        if env.aria2c_ok:
            self.log(f"aria2c ready ({self.config_.aria2c_source})")
        if env.deno_ok:
            self.log(f"deno ready ({self.config_.deno_source})")

        self.protocol("WM_DELETE_WINDOW", self.on_close)

    # ----------------------------------------------------------------- helpers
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

    def log(self, line: str) -> None:
        self.queue_panel.append_log(line) if hasattr(self, "queue_panel") else None

    def _on_env_changed(self) -> None:
        if hasattr(self, "media_card"):
            env = self.config_.check_environment()
            self.media_card.set_environment(env.yt_dlp_ok, env.aria2c_ok, env.cookies_ok)

    # ------------------------------------------------------------------ modals
    def _reload_environment(self) -> EnvironmentStatus:
        self.top_bar.refresh()
        return self.config_.check_environment()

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
    def fetch_metadata(self, url: str) -> None:
        env = self.config_.check_environment()
        if not env.yt_dlp_ok:
            res = self.show_dependency_guide("yt-dlp")
            if res != "reloaded" or not self.config_.check_environment().yt_dlp_ok:
                return

        token = self.media_card.begin_loading(url)
        self.url_bar.set_busy(True)
        self.log(f"Fetching metadata: {url}")

        def work() -> None:
            try:
                meta = self.engine.fetch_metadata(
                    url,
                    on_log=lambda l: self.ui_call(lambda line=l: self.log(line)),
                    on_auth_required=self._ask_auth_required,
                )
            except UserCancelledError:
                self.ui_call(lambda: (
                    self.media_card.show_cancelled(token),
                    self.url_bar.set_busy(False),
                    self.log("Fetch cancelled by user."),
                ))
                return
            except EngineError as e:
                translated = e.translated

                def show_err() -> None:
                    self.media_card.show_error(token, translated.reason)
                    self.url_bar.set_busy(False)
                    self.log(f"Fetch failed: {translated.reason}")
                    if translated.category == ErrorCategory.DEPENDENCY_MISSING:
                        self.show_dependency_guide("yt-dlp")
                    else:
                        ErrorDialog(self, translated).show()

                self.ui_call(show_err)
                return
            except Exception as e:  # noqa: BLE001
                msg = str(e)
                translated = TranslatedError(ErrorCategory.UNKNOWN, msg, msg)
                self.ui_call(lambda: (
                    self.media_card.show_error(token, msg),
                    self.url_bar.set_busy(False),
                    self.log(f"Fetch failed: {msg}"),
                    ErrorDialog(self, translated).show(),
                ))
                return

            self.ui_call(lambda: (
                self.media_card.show_metadata(token, meta),
                self.url_bar.set_busy(False),
                self.log(f"Loaded: {meta.title}"),
            ))

        threading.Thread(target=work, daemon=True).start()

    def add_job(self, job: DownloadJob, has_separate_audio: bool) -> None:
        env = self.config_.check_environment()
        if not env.yt_dlp_ok:
            res = self.show_dependency_guide("yt-dlp")
            if res != "reloaded" or not self.config_.check_environment().yt_dlp_ok:
                return
        env = self.config_.check_environment()
        if not (env.ffmpeg_ok and env.ffprobe_ok):
            res = self.show_dependency_guide("ffmpeg")
            env = self.config_.check_environment()
            if res != "reloaded" or not (env.ffmpeg_ok and env.ffprobe_ok):
                return
        self.queue.enqueue(job, has_separate_audio)
        self.log(f"Queued: {job.title}")

    def _on_job_updated(self, job: DownloadJob) -> None:
        self.queue_panel.update_job(job)
        if job.status == JobStatus.FAILED and job.job_id not in self._reported_failed_jobs:
            self._reported_failed_jobs.add(job.job_id)
            translated = TranslatedError(
                ErrorCategory.UNKNOWN,
                job.error_message or "Download failed.",
                job.raw_error_log or job.error_message,
            )
            ErrorDialog(self, translated).show()

    def on_close(self) -> None:
        self._closing = True
        with self._prompt_lock:
            for ev in self._pending_prompts:
                ev.set()
        self.url_bar.shutdown()
        self.media_card.shutdown()
        self.queue.shutdown()
        self.destroy()
