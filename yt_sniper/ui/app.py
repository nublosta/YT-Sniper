from __future__ import annotations

import threading

import customtkinter as ctk

from ..config import THEME, AppConfig
from ..engine import YTDLPEngine, purge_stale_temp_dirs
from ..models import DownloadJob
from ..queue_manager import DownloadQueueManager
from .media_card import MediaCard
from .queue_panel import QueuePanel
from .top_bar import TopBar
from .url_bar import UrlBar


class YTSniperApp(ctk.CTk):
    def __init__(self) -> None:
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("dark-blue")
        super().__init__(fg_color=THEME["bg"])
        self.title("YT-Sniper")
        self.geometry("1000x780")
        self.minsize(880, 680)

        self.config_ = AppConfig()
        self.engine = YTDLPEngine(self.config_)
        self._closing = False
        purge_stale_temp_dirs()

        self.columnconfigure(0, weight=1)
        self.rowconfigure(3, weight=1)

        self.top_bar = TopBar(self, self.config_, self.engine, self.ui_call, self.log, self._on_env_changed)
        self.top_bar.grid(row=0, column=0, sticky="ew", padx=14, pady=(14, 8))
        self.url_bar = UrlBar(self, self.fetch_metadata)
        self.url_bar.grid(row=1, column=0, sticky="ew", padx=14, pady=6)
        self.media_card = MediaCard(self, self.ui_call, self.add_job)
        self.media_card.grid(row=2, column=0, sticky="ew", padx=14, pady=6)

        self.queue = DownloadQueueManager(
            self.engine,
            on_job_updated=lambda j: self.ui_call(lambda: self.queue_panel.update_job(j)),
            on_log=lambda l: self.ui_call(lambda: self.queue_panel.append_log(l)),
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
        if env.ffmpeg_ok:
            self.log(f"ffmpeg ready ({self.config_.ffmpeg_source})")
        else:
            self.log("ffmpeg not found in app folder or system PATH — merging may fail.")
        if env.aria2c_ok:
            self.log(f"aria2c ready ({self.config_.aria2c_source})")

        self.protocol("WM_DELETE_WINDOW", self.on_close)

    # ----------------------------------------------------------------- helpers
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

    # ------------------------------------------------------------------ actions
    def fetch_metadata(self, url: str) -> None:
        token = self.media_card.begin_loading(url)
        self.url_bar.set_busy(True)
        self.log(f"Fetching metadata: {url}")

        def work() -> None:
            try:
                meta = self.engine.fetch_metadata(
                    url, on_log=lambda l: self.ui_call(lambda line=l: self.log(line))
                )
            except Exception as e:  # noqa: BLE001
                msg = str(e)
                self.ui_call(lambda: (self.media_card.show_error(token, msg), self.url_bar.set_busy(False),
                                      self.log(f"Fetch failed: {msg}")))
                return
            self.ui_call(lambda: (self.media_card.show_metadata(token, meta), self.url_bar.set_busy(False),
                                  self.log(f"Loaded: {meta.title}")))

        threading.Thread(target=work, daemon=True).start()

    def add_job(self, job: DownloadJob, has_separate_audio: bool) -> None:
        self.queue.enqueue(job, has_separate_audio)
        self.log(f"Queued: {job.title}")

    def on_close(self) -> None:
        self._closing = True
        self.url_bar.shutdown()
        self.media_card.shutdown()
        self.queue.shutdown()
        self.destroy()
