from __future__ import annotations

import math
import os
import tkinter as tk
import tkinter.font as tkfont
from pathlib import Path
from tkinter import filedialog
from typing import Callable

import customtkinter as ctk

from ..config import THEME
from ..i18n import t
from ..models import DownloadJob, JobStatus
from .keyboard import install_focus_rings_recursive
from .top_bar import _HoverTooltip

STATUS_COLORS = {
    JobStatus.QUEUED: THEME["text_muted"],
    JobStatus.WAITING_LIVE: THEME["warning"],
    JobStatus.DOWNLOADING: THEME["info"],
    JobStatus.MERGING: THEME["warning"],
    JobStatus.PAUSED: THEME["warning"],
    JobStatus.COMPLETED: THEME["success"],
    JobStatus.CANCELLED: THEME["text_muted"],
    JobStatus.FAILED: THEME["error"],
}
FINISHED = (JobStatus.COMPLETED, JobStatus.CANCELLED, JobStatus.FAILED)
QUEUE_LIST_HEIGHT = 112


def _status_label(status: JobStatus) -> str:
    return t(f"queue.status.{status.name.lower()}")


def job_summary(job: DownloadJob) -> str:
    if len(job.selected_audios) == 1:
        a0 = job.selected_audios[0]
        audio = t("media.audio_auto") if a0.best_format_id == "bestaudio" else a0.label
    elif len(job.selected_audios) >= 2:
        audio = t("queue.summary.audio_tracks", count=len(job.selected_audios))
    else:
        audio = t("queue.summary.best_audio")
    video_lbl = t("media.audio_only") if job.video_option.is_audio_only else job.video_option.label
    parts = [video_lbl, audio]
    if job.selected_subtitles and not job.video_option.is_audio_only:
        codes = ", ".join(s.lang_code for s in job.selected_subtitles[:3])
        if len(job.selected_subtitles) > 3:
            codes += "…"
        sub_key = "queue.summary.sub_plural" if len(job.selected_subtitles) > 1 else "queue.summary.sub_singular"
        parts.append(t(sub_key, count=len(job.selected_subtitles), codes=codes))
    parts.append("MKV" if job.keep_mkv else "MP4")
    return " • ".join(parts)


def _resolve_job_detail(job: DownloadJob) -> str:
    if job.status == JobStatus.FAILED:
        if job.error_key:
            return t(job.error_key, **job.error_kwargs)
        return job.error_message or job.progress.detail or ""
    if job.progress.detail_key:
        return t(job.progress.detail_key, **job.progress.detail_kwargs)
    if job.status == JobStatus.CANCELLED and job.error_key:
        return t(job.error_key, **job.error_kwargs)
    return job.error_message or job.progress.detail or ""


def _widget_inside(widget: tk.Misc | None, container: tk.Misc | None) -> bool:
    if widget is None or container is None:
        return False
    try:
        w_path = str(widget)
        c_path = str(container)
        return w_path == c_path or w_path.startswith(c_path + ".")
    except Exception:
        return False


def _format_display_path(path: Path, max_len: int = 24) -> str:
    text = str(path)
    if len(text) <= max_len:
        return text
    drive, _ = os.path.splitdrive(text)
    tail = path.name or text[-18:]
    prefix = f"{drive}\\…" if drive else "…"
    candidate = f"{prefix}\\{tail}"
    if len(candidate) <= max_len:
        return candidate
    return f"…{text[-(max_len - 1):]}"


class JobRow(ctk.CTkFrame):
    def __init__(
        self,
        master,
        job: DownloadJob,
        on_cancel: Callable[[str], None],
        on_retry: Callable[[str], None] | None = None,
        on_download_now: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__(master, fg_color=THEME["surface_alt"], corner_radius=8)
        self.job = job
        self._on_retry = on_retry
        self._on_download_now = on_download_now
        self.columnconfigure(0, weight=1)
        self.title = ctk.CTkLabel(self, text=job.title, anchor="w", font=ctk.CTkFont(weight="bold"))
        self.title.grid(row=0, column=0, padx=12, pady=(8, 0), sticky="ew")
        self.sub = ctk.CTkLabel(self, text=job_summary(job), anchor="w", text_color=THEME["text_muted"],
                                font=ctk.CTkFont(size=11))
        self.sub.grid(row=1, column=0, padx=12, pady=(0, 8), sticky="ew")
        self.download_now_btn = ctk.CTkButton(
            self,
            text=t("queue.btn.download_now"),
            height=26,
            corner_radius=6,
            fg_color=THEME["secondary"],
            hover_color=THEME["accent"],
            text_color=THEME["on_secondary"],
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self._handle_download_now,
        )
        self.download_now_btn.grid(row=0, column=1, rowspan=2, padx=(4, 4))
        self.download_now_btn.grid_remove()
        self.badge = ctk.CTkLabel(self, text="", font=ctk.CTkFont(size=12, weight="bold"), width=110)
        self.badge.grid(row=0, column=2, rowspan=2, padx=6)
        self.cancel_btn = ctk.CTkButton(
            self,
            text="✕",
            width=30,
            height=28,
            fg_color=THEME["secondary"],
            hover_color=THEME["error"],
            text_color=THEME["on_secondary"],
            command=lambda: on_cancel(job.job_id),
        )
        self.cancel_btn.grid(row=0, column=3, rowspan=2, padx=(0, 10))
        self.retry_btn = ctk.CTkButton(
            self,
            text="↻",
            width=30,
            height=28,
            fg_color=THEME["secondary"],
            hover_color=THEME["accent"],
            text_color=THEME["on_secondary"],
            font=ctk.CTkFont(size=14, weight="bold"),
            command=self._handle_retry,
        )
        self.retry_btn.grid(row=0, column=3, rowspan=2, padx=(0, 10))
        self._retry_tooltip = _HoverTooltip(self.retry_btn)
        self._retry_tooltip.set_text(t("queue.tooltip.retry"))
        self.retry_btn.grid_remove()
        self.update_job(job)
        install_focus_rings_recursive(self)

    def _handle_download_now(self) -> None:
        if self._on_download_now is not None:
            self._on_download_now(self.job.job_id)

    def _handle_retry(self) -> None:
        self._retry_tooltip.hide()
        if self._on_retry is not None:
            self._on_retry(self.job.job_id)

    def apply_theme(self) -> None:
        self.configure(fg_color=THEME["surface_alt"])
        self.title.configure(text_color=THEME["text"])
        self.sub.configure(text_color=THEME["text_muted"])
        self.download_now_btn.configure(
            fg_color=THEME["secondary"],
            hover_color=THEME["accent"],
            text_color=THEME["on_secondary"],
        )
        self.cancel_btn.configure(
            fg_color=THEME["secondary"],
            hover_color=THEME["error"],
            text_color=THEME["on_secondary"],
        )
        self.retry_btn.configure(
            fg_color=THEME["secondary"],
            hover_color=THEME["accent"],
            text_color=THEME["on_secondary"],
        )
        self.update_job(self.job)

    def apply_language(self) -> None:
        self._retry_tooltip.set_text(t("queue.tooltip.retry"))
        self.download_now_btn.configure(text=t("queue.btn.download_now"))
        self.update_job(self.job)

    def update_job(self, job: DownloadJob) -> None:
        self.job = job
        self.title.configure(text=job.title)
        text = _status_label(job.status)
        if job.status in (JobStatus.DOWNLOADING, JobStatus.MERGING, JobStatus.PAUSED):
            text += f" {job.progress.percent:.0f}%"
        self.badge.configure(text=text, text_color=STATUS_COLORS[job.status])
        if job.status == JobStatus.FAILED:
            err_text = _resolve_job_detail(job)
            self.sub.configure(text=(err_text or job_summary(job))[:140],
                               text_color=THEME["error"] if err_text else THEME["text_muted"])
        elif job.status == JobStatus.WAITING_LIVE:
            wait_text = _resolve_job_detail(job) or t("queue.waiting_live")
            self.sub.configure(text=wait_text, text_color=THEME["warning"])
        else:
            self.sub.configure(text=job_summary(job), text_color=THEME["text_muted"])
        if job.status == JobStatus.QUEUED and self._on_download_now is not None:
            self.download_now_btn.grid()
        else:
            self.download_now_btn.grid_remove()
        if job.status in (JobStatus.CANCELLED, JobStatus.FAILED):
            self.cancel_btn.grid_remove()
            if self._on_retry is not None:
                self.retry_btn.grid()
            else:
                self.retry_btn.grid_remove()
        elif job.status == JobStatus.COMPLETED:
            self.cancel_btn.grid_remove()
            self.retry_btn.grid_remove()
        else:
            self.retry_btn.grid_remove()
            self.cancel_btn.grid()

    def destroy(self) -> None:
        try:
            self._retry_tooltip.hide()
        except Exception:
            pass
        super().destroy()


class QueuePanel(ctk.CTkFrame):
    _active_clear_panel: QueuePanel | None = None
    _bound_roots: set[int] = set()

    def __init__(
        self,
        master,
        config,
        on_cancel: Callable[[str], None],
        on_clear: Callable[[], list[str]],
        log_collapsed: bool = False,
        on_toggle_log: Callable[[bool], None] | None = None,
        on_layout_changed: Callable[[bool], None] | None = None,
        on_folder_changed: Callable[[Path], None] | None = None,
        on_clear_pending: Callable[[], list[str]] | None = None,
        on_clear_cancelled_failed: Callable[[], list[str]] | None = None,
        on_clear_all: Callable[[], list[str]] | None = None,
        on_cancel_all: Callable[[], list[str]] | None = None,
        on_clear_logs: Callable[[], None] | None = None,
        on_retry: Callable[[str], None] | None = None,
        on_pause: Callable[[str], None] | None = None,
        on_resume: Callable[[str], None] | None = None,
        on_download_now: Callable[[str], None] | None = None,
        get_queue_order: Callable[[], list[str]] | None = None,
    ) -> None:
        super().__init__(master, fg_color=THEME["surface"], corner_radius=12,
                         border_width=1, border_color=THEME["border"])
        self.app_config = config
        self.on_cancel = on_cancel
        self.on_clear = on_clear
        self.on_clear_finished = on_clear
        self.on_clear_cancelled_failed = on_clear_cancelled_failed
        self.on_clear_pending = on_clear_pending
        self.on_clear_all = on_clear_all
        self.on_cancel_all = on_cancel_all
        self.on_clear_logs = on_clear_logs
        self.on_retry = on_retry
        self.on_pause = on_pause
        self.on_resume = on_resume
        self.on_download_now = on_download_now
        self.get_queue_order = get_queue_order
        self.on_toggle_log = on_toggle_log
        self.on_layout_changed = on_layout_changed
        self.on_folder_changed = on_folder_changed
        self.rows: dict[str, JobRow] = {}
        self._row_order: dict[str, int] = {}
        self._row_seq: int = 0
        self._active_id: str | None = None
        self._last_job: DownloadJob | None = None
        self._log_collapsed: bool = bool(log_collapsed)
        self._list_visible: bool = False
        self._cancel_all_enabled: bool = False
        self._clear_menu_open: bool = False
        self._clear_popup: ctk.CTkFrame | None = None
        self._clear_opt_all: ctk.CTkButton | None = None
        self._clear_sep_top: tk.Frame | None = None
        self._clear_sep_bottom: tk.Frame | None = None
        self._clear_opt_finished: ctk.CTkButton | None = None
        self._clear_opt_cancelled_failed: ctk.CTkButton | None = None
        self._clear_opt_pending: ctk.CTkButton | None = None
        self._clear_opt_logs: ctk.CTkButton | None = None

        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)

        self._header_frame = ctk.CTkFrame(self, fg_color="transparent")
        self._header_frame.grid(row=0, column=0, sticky="ew", padx=16, pady=(10, 4))
        self._header_frame.columnconfigure(1, weight=1, minsize=0)
        self.header_lbl = ctk.CTkLabel(self._header_frame, text=t("queue.header"),
                                       font=ctk.CTkFont(size=15, weight="bold"))
        self.header_lbl.grid(row=0, column=0, sticky="w")
        self._path_slot = ctk.CTkFrame(self._header_frame, fg_color="transparent", height=28, width=1)
        self._path_slot.grid(row=0, column=1, padx=8, sticky="ew")
        self._path_slot.pack_propagate(False)
        self.path_lbl = ctk.CTkLabel(
            self._path_slot,
            text=f"→ {_format_display_path(config.downloads_dir)}",
            text_color=THEME["text_muted"],
            font=ctk.CTkFont(size=11),
            anchor="w",
        )
        self.path_lbl.pack(fill="both", expand=True)
        self.cancel_all_btn = ctk.CTkButton(
            self._header_frame,
            text=t("queue.btn.cancel_all"),
            width=0,
            height=28,
            state="disabled",
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary"],
            text_color=THEME["on_secondary"],
            text_color_disabled=THEME["disabled_text"],
            command=self._cancel_all,
        )
        self.cancel_all_btn.grid(row=0, column=2, padx=3)
        self.change_folder_btn = ctk.CTkButton(
            self._header_frame,
            text=t("queue.btn.change_folder"),
            width=0,
            height=28,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            text_color=THEME["on_secondary"],
            command=self._change_folder,
        )
        self.change_folder_btn.grid(row=0, column=3, padx=3)
        self.open_folder_btn = ctk.CTkButton(
            self._header_frame,
            text=t("queue.btn.open_folder"),
            width=0,
            height=28,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            text_color=THEME["on_secondary"],
            command=self._open_folder,
        )
        self.open_folder_btn.grid(row=0, column=4, padx=3)
        self.clear_menu_btn = ctk.CTkButton(
            self._header_frame,
            text=f"{t('queue.btn.clear')} ▾",
            width=0,
            height=28,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            text_color=THEME["on_secondary"],
            command=self._toggle_clear_menu,
        )
        self.clear_menu_btn.grid(row=0, column=5, padx=(3, 0))

        # Pinned active download area (Steam-style top slot)
        self._active_frame = ctk.CTkFrame(
            self,
            fg_color=THEME["surface_alt"],
            corner_radius=8,
            border_width=1,
            border_color=THEME["border"],
        )
        self._active_frame.grid(row=1, column=0, sticky="ew", padx=16, pady=(4, 12))
        self._active_frame.columnconfigure(0, weight=1)
        self.active_title = ctk.CTkLabel(self._active_frame, text=t("queue.idle"), anchor="w",
                                         font=ctk.CTkFont(weight="bold"))
        self.active_title.grid(row=0, column=0, padx=12, pady=(8, 0), sticky="ew")
        self.active_sub = ctk.CTkLabel(self._active_frame, text="", anchor="w", text_color=THEME["text_muted"],
                                       font=ctk.CTkFont(size=11))
        self.active_sub.grid(row=1, column=0, padx=12, sticky="ew")
        self.bar = ctk.CTkProgressBar(self._active_frame, height=10, progress_color=THEME["accent"])
        self.bar.set(0)
        self.bar.grid(row=2, column=0, padx=12, pady=(6, 4), sticky="ew")
        self.stats = ctk.CTkLabel(self._active_frame, text="", anchor="w", text_color=THEME["text_muted"])
        self.stats.grid(row=3, column=0, padx=12, pady=(0, 8), sticky="ew")
        self.pause_resume_btn = ctk.CTkButton(
            self._active_frame,
            text=t("queue.btn.pause"),
            width=96,
            height=32,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            text_color=THEME["on_secondary"],
            font=ctk.CTkFont(weight="bold"),
            command=self._toggle_pause_resume,
        )
        self.pause_resume_btn.grid(row=0, column=1, rowspan=4, padx=(8, 0))
        self.pause_resume_btn.grid_remove()
        self.cancel_btn = ctk.CTkButton(
            self._active_frame,
            text=t("queue.btn.cancel"),
            width=96,
            height=32,
            state="disabled",
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary"],
            text_color=THEME["on_secondary"],
            text_color_disabled=THEME["disabled_text"],
            command=self._cancel_active,
        )
        self.cancel_btn.grid(row=0, column=2, rowspan=4, padx=(8, 12))

        self.list = ctk.CTkScrollableFrame(self, fg_color="transparent", height=QUEUE_LIST_HEIGHT)
        self.list.grid(row=2, column=0, sticky="nsew", padx=10, pady=(0, 12))
        self.list.columnconfigure(0, weight=1)
        sb = getattr(self.list, "_scrollbar", None)
        if sb is not None:
            try:
                sb.configure(height=QUEUE_LIST_HEIGHT)
                sb.grid_remove()
            except Exception:
                pass
        self.list.grid_remove()
        self._fit_header_controls()

    def get_focus_widgets(self) -> list[tk.Misc]:
        widgets: list[tk.Misc] = [
            self.cancel_all_btn,
            self.change_folder_btn,
            self.open_folder_btn,
            self.clear_menu_btn,
            self.pause_resume_btn,
            self.cancel_btn,
        ]
        ordered_rows = sorted(
            self.rows.items(),
            key=lambda kv: self._row_order.get(kv[0], 0),
        )
        for _jid, row in ordered_rows:
            widgets.extend((row.download_now_btn, row.cancel_btn, row.retry_btn))
        return widgets

    # --------------------------------------------------------------- localization
    def _measure_logical_width(self, widget, text: str, pad: int) -> int:
        try:
            scale = float(self._get_widget_scaling()) or 1.0
        except Exception:
            scale = 1.0
        lbl = getattr(widget, "_text_label", None) or getattr(widget, "_label", None)
        px = 0
        if lbl is not None:
            try:
                f = tkfont.Font(root=self.winfo_toplevel(), font=lbl.cget("font"))
                px = int(f.measure(text))
            except Exception:
                px = 0
        if px <= 0:
            px = int(len(text) * 8 * scale)
        return math.ceil(px / scale) + pad

    def _fit_header_controls(self) -> None:
        header_txt = t("queue.header")
        self.header_lbl.configure(
            text=header_txt,
            width=self._measure_logical_width(self.header_lbl, header_txt, pad=8),
        )
        for btn, txt in (
            (self.cancel_all_btn, t("queue.btn.cancel_all")),
            (self.change_folder_btn, t("queue.btn.change_folder")),
            (self.open_folder_btn, t("queue.btn.open_folder")),
            (self.clear_menu_btn, f"{t('queue.btn.clear')} ▾"),
        ):
            btn.configure(
                text=txt,
                width=self._measure_logical_width(btn, txt, pad=24),
            )
        cancel_txt = t("queue.btn.cancel")
        self.cancel_btn.configure(
            text=cancel_txt,
            width=max(96, self._measure_logical_width(self.cancel_btn, cancel_txt, pad=24)),
        )
        pause_txt = t("queue.btn.pause")
        resume_txt = t("queue.btn.resume")
        pr_w = max(
            96,
            self._measure_logical_width(self.pause_resume_btn, pause_txt, pad=24),
            self._measure_logical_width(self.pause_resume_btn, resume_txt, pad=24),
        )
        self.pause_resume_btn.configure(width=pr_w)

    def apply_language(self) -> None:
        self._fit_header_controls()

        if self._clear_opt_all is not None:
            self._clear_opt_all.configure(text=t("queue.clear_menu.all"))
        if self._clear_opt_finished is not None:
            self._clear_opt_finished.configure(text=t("queue.clear_menu.finished"))
        if self._clear_opt_cancelled_failed is not None:
            self._clear_opt_cancelled_failed.configure(text=t("queue.clear_menu.cancelled_failed"))
        if self._clear_opt_pending is not None:
            self._clear_opt_pending.configure(text=t("queue.clear_menu.pending"))
        if self._clear_opt_logs is not None:
            self._clear_opt_logs.configure(text=t("queue.clear_menu.logs"))

        for row in self.rows.values():
            row.apply_language()

        if self._last_job is not None:
            self._render_active_job(self._last_job)
        else:
            self.active_title.configure(text=t("queue.idle"))

    def _apply_cancel_all_style(self) -> None:
        if self._cancel_all_enabled:
            self.cancel_all_btn.configure(
                state="normal",
                fg_color=THEME["accent"],
                hover_color=THEME["accent_hover"],
                text_color=THEME["on_accent"],
            )
        else:
            self.cancel_all_btn.configure(
                state="disabled",
                fg_color=THEME["secondary"],
                hover_color=THEME["secondary"],
                text_color=THEME["on_secondary"],
                text_color_disabled=THEME["disabled_text"],
            )

    def set_cancel_all_enabled(self, enabled: bool) -> None:
        flag = bool(enabled)
        if flag == self._cancel_all_enabled:
            return
        self._cancel_all_enabled = flag
        self._apply_cancel_all_style()

    def _set_cancel_active_enabled(self, enabled: bool) -> None:
        if enabled:
            self.cancel_btn.configure(
                state="normal",
                fg_color=THEME["error"],
                hover_color=THEME["error_hover"],
                text_color=THEME["on_error"],
                text_color_disabled=THEME["disabled_text"],
            )
        else:
            self.cancel_btn.configure(
                state="disabled",
                fg_color=THEME["secondary"],
                hover_color=THEME["secondary"],
                text_color=THEME["on_secondary"],
                text_color_disabled=THEME["disabled_text"],
            )

    def apply_theme(self) -> None:
        self._close_clear_menu()
        if self._clear_popup is not None:
            try:
                if self._clear_popup.winfo_exists():
                    self._clear_popup.destroy()
            except Exception:
                pass
            self._clear_popup = None
        self.configure(fg_color=THEME["surface"], border_color=THEME["border"])
        self.header_lbl.configure(text_color=THEME["text"])
        self.path_lbl.configure(text_color=THEME["text_muted"])
        self._apply_cancel_all_style()
        for btn in (self.change_folder_btn, self.open_folder_btn, self.clear_menu_btn):
            btn.configure(
                fg_color=THEME["secondary"],
                hover_color=THEME["secondary_hover"],
                text_color=THEME["on_secondary"],
            )
        self._active_frame.configure(fg_color=THEME["surface_alt"], border_color=THEME["border"])
        self.active_title.configure(text_color=THEME["text"])
        self.active_sub.configure(text_color=THEME["text_muted"])
        self.stats.configure(text_color=THEME["text_muted"])
        self.bar.configure(progress_color=THEME["accent"])
        if self._last_job is not None:
            self._render_active_job(self._last_job)
        else:
            self._set_cancel_active_enabled(False)
        # Update CTkScrollableFrame canvas/frame explicitly so queue background never lags behind theme switch.
        self.list.configure(
            fg_color=THEME["surface"],
            scrollbar_button_color=THEME["secondary"],
            scrollbar_button_hover_color=THEME["secondary_hover"],
        )
        parent_canvas = getattr(self.list, "_parent_canvas", None)
        if parent_canvas is not None:
            try:
                parent_canvas.configure(bg=THEME["surface"])
            except Exception:
                pass
        parent_frame = getattr(self.list, "_parent_frame", None)
        if parent_frame is not None:
            try:
                parent_frame.configure(fg_color=THEME["surface"])
            except Exception:
                pass
        for row in self.rows.values():
            row.apply_theme()

    def get_required_height(self, scale: float = 1.0) -> int:
        """Return logical height needed for currently visible QueuePanel sections."""
        s = scale or 1.0
        h_px = (
            self._header_frame.winfo_reqheight() + int(round(14 * s))
            + self._active_frame.winfo_reqheight() + int(round((8 if self._list_visible else 16) * s))
        )
        if self._list_visible:
            list_outer = getattr(self.list, "_parent_frame", self.list)
            h_px += list_outer.winfo_reqheight() + int(round(12 * s))
        return max(140, int(round(h_px / s)))

    def get_list_block_height(self, scale: float = 1.0) -> int:
        """Logical height difference added by showing the queue list."""
        s = scale or 1.0
        list_outer = getattr(self.list, "_parent_frame", self.list)
        # Active card bottom pad shifts from 12->4 (-8) while list adds 12 bottom pad (+4 net)
        return max(60, int(round((list_outer.winfo_reqheight() + int(round(4 * s))) / s)))

    def _update_list_scrollbar(self) -> None:
        if not self._list_visible or not self.winfo_exists():
            return
        sb = getattr(self.list, "_scrollbar", None)
        canvas = getattr(self.list, "_parent_canvas", None)
        if sb is None or canvas is None:
            return
        try:
            self.list.update_idletasks()
            bbox = canvas.bbox("all")
            canvas.configure(scrollregion=bbox or (0, 0, 0, 0))
            y0, y1 = canvas.yview()
            if (y1 - y0) < 0.995:
                sb.grid()
            else:
                sb.grid_remove()
        except Exception:
            pass

    def _sync_list_visibility(self, has_visible: bool | None = None) -> None:
        was_visible = self._list_visible
        if has_visible is None:
            has_visible = any(jid != self._active_id for jid in self.rows)
        if has_visible and not was_visible:
            self._active_frame.grid_configure(pady=4)
            self.list.grid()
            self._list_visible = True
        elif not has_visible and was_visible:
            self.list.grid_remove()
            self._active_frame.grid_configure(pady=(4, 12))
            self._list_visible = False

        if has_visible:
            self._update_list_scrollbar()
            try:
                self.after_idle(self._update_list_scrollbar)
            except Exception:
                pass
        else:
            sb = getattr(self.list, "_scrollbar", None)
            if sb is not None:
                try:
                    sb.grid_remove()
                except Exception:
                    pass
            canvas = getattr(self.list, "_parent_canvas", None)
            if canvas is not None:
                try:
                    canvas.configure(scrollregion=(0, 0, 0, 0))
                    canvas.yview_moveto(0.0)
                except Exception:
                    pass

        if was_visible != has_visible and self.on_layout_changed is not None:
            try:
                self.update_idletasks()
            except Exception:
                pass
            self.on_layout_changed(has_visible)

    def _layout_queue_rows(self) -> None:
        """Keep the active download out of the scrollable list; show queued items above finished."""
        if self._active_id and self._active_id in self.rows:
            self.rows[self._active_id].grid_remove()

        order_map: dict[str, int] = {}
        if self.get_queue_order is not None:
            try:
                for pos, jid in enumerate(self.get_queue_order()):
                    order_map[jid] = pos
            except Exception:
                order_map = {}

        def _row_sort_key(item: tuple[str, JobRow]) -> tuple:
            jid, row = item
            st = row.job.status
            if st == JobStatus.QUEUED:
                return (0, order_map.get(jid, 1000000), self._row_order.get(jid, 0))
            if st == JobStatus.WAITING_LIVE:
                return (1, self._row_order.get(jid, 0), 0)
            return (2, self._row_order.get(jid, 0), 0)

        visible = [(jid, row) for jid, row in self.rows.items() if jid != self._active_id]
        visible.sort(key=_row_sort_key)
        for idx, (_jid, row) in enumerate(visible):
            row.grid(row=idx, column=0, sticky="ew", padx=4, pady=3)
        self._sync_list_visibility(has_visible=bool(visible))

    # --------------------------------------------------------------- actions
    def clear_logs(self) -> None:
        if self.on_clear_logs is not None:
            self.on_clear_logs()

    def refresh_download_dir(self) -> None:
        self.path_lbl.configure(text=f"→ {_format_display_path(self.app_config.downloads_dir)}")

    def _change_folder(self) -> None:
        initial = str(self.app_config.downloads_dir)
        chosen = filedialog.askdirectory(
            parent=self.winfo_toplevel(),
            initialdir=initial if os.path.isdir(initial) else None,
            title=t("queue.dialog.select_folder_title"),
        )
        if not chosen:
            return
        target = Path(chosen)
        if self.app_config.set_downloads_dir(target):
            self.refresh_download_dir()
            if self.on_folder_changed is not None:
                self.on_folder_changed(target)

    def _open_folder(self) -> None:
        try:
            os.startfile(self.app_config.downloads_dir)
        except OSError:
            pass

    @classmethod
    def _ensure_root_bindings(cls, root: tk.Misc) -> None:
        rid = id(root)
        if rid not in cls._bound_roots:
            root.bind("<Button-1>", cls._on_root_click, add="+")
            root.bind("<Escape>", cls._on_root_escape, add="+")
            cls._bound_roots.add(rid)

    @classmethod
    def cleanup_root(cls, root: tk.Misc) -> None:
        cls._bound_roots.discard(id(root))
        if cls._active_clear_panel is not None and cls._active_clear_panel.winfo_toplevel() is root:
            cls._active_clear_panel = None

    @classmethod
    def _on_root_click(cls, event) -> None:
        panel = cls._active_clear_panel
        if panel is None or not panel._clear_menu_open or panel._clear_popup is None:
            return
        if _widget_inside(event.widget, panel._clear_popup) or _widget_inside(event.widget, panel.clear_menu_btn):
            return
        panel._close_clear_menu()

    @classmethod
    def _on_root_escape(cls, _event=None) -> None:
        panel = cls._active_clear_panel
        if panel is not None and panel._clear_menu_open:
            panel._close_clear_menu()

    def _get_scale(self) -> float:
        try:
            return float(self._get_widget_scaling()) or 1.0
        except Exception:
            return 1.0

    def _ensure_clear_popup(self) -> ctk.CTkFrame:
        if self._clear_popup is not None and self._clear_popup.winfo_exists():
            return self._clear_popup
        root = self.winfo_toplevel()
        self._ensure_root_bindings(root)

        popup = ctk.CTkFrame(
            root,
            width=218,
            fg_color=THEME["popup_bg"],
            border_width=1,
            border_color=THEME["popup_border"],
            corner_radius=10,
        )
        popup.columnconfigure(0, weight=1)

        def run_action(fn: Callable[[], object]) -> None:
            self._close_clear_menu()
            fn()

        btn_kwargs = {
            "height": 30,
            "corner_radius": 6,
            "anchor": "w",
            "fg_color": "transparent",
            "hover_color": THEME["popup_hover"],
            "text_color": THEME["text"],
            "font": ctk.CTkFont(size=12),
        }
        self._clear_opt_all = ctk.CTkButton(
            popup,
            text=t("queue.clear_menu.all"),
            height=30,
            corner_radius=6,
            anchor="w",
            fg_color="transparent",
            hover_color=THEME["popup_hover"],
            text_color=THEME["text"],
            font=ctk.CTkFont(size=12, weight="bold"),
            command=lambda: run_action(self._clear_all),
        )
        self._clear_opt_all.grid(row=0, column=0, sticky="ew", padx=6, pady=(6, 2))

        self._clear_sep_top = tk.Frame(popup, height=1, bg=THEME["separator"], highlightthickness=0, bd=0)
        self._clear_sep_top.grid(row=1, column=0, sticky="ew", padx=8, pady=4)

        self._clear_opt_finished = ctk.CTkButton(
            popup,
            text=t("queue.clear_menu.finished"),
            command=lambda: run_action(self._clear_finished),
            **btn_kwargs,
        )
        self._clear_opt_finished.grid(row=2, column=0, sticky="ew", padx=6, pady=2)

        self._clear_opt_cancelled_failed = ctk.CTkButton(
            popup,
            text=t("queue.clear_menu.cancelled_failed"),
            command=lambda: run_action(self._clear_cancelled_failed),
            **btn_kwargs,
        )
        self._clear_opt_cancelled_failed.grid(row=3, column=0, sticky="ew", padx=6, pady=2)

        self._clear_opt_pending = ctk.CTkButton(
            popup,
            text=t("queue.clear_menu.pending"),
            command=lambda: run_action(self._clear_pending),
            **btn_kwargs,
        )
        self._clear_opt_pending.grid(row=4, column=0, sticky="ew", padx=6, pady=2)

        self._clear_sep_bottom = tk.Frame(popup, height=1, bg=THEME["separator"], highlightthickness=0, bd=0)
        self._clear_sep_bottom.grid(row=5, column=0, sticky="ew", padx=8, pady=4)

        self._clear_opt_logs = ctk.CTkButton(
            popup,
            text=t("queue.clear_menu.logs"),
            command=lambda: run_action(self.clear_logs),
            **btn_kwargs,
        )
        self._clear_opt_logs.grid(row=6, column=0, sticky="ew", padx=6, pady=(2, 6))

        self._clear_popup = popup
        return popup

    def _toggle_clear_menu(self) -> None:
        if self._clear_menu_open:
            self._close_clear_menu()
            return
        popup = self._ensure_clear_popup()
        root = self.winfo_toplevel()
        try:
            self.update_idletasks()
            popup.update_idletasks()
            scale = self._get_scale()
            rx = root.winfo_rootx()
            ry = root.winfo_rooty()
            bx = self.clear_menu_btn.winfo_rootx() - rx
            by = self.clear_menu_btn.winfo_rooty() - ry
            bw = max(1, self.clear_menu_btn.winfo_width())
            bh = max(1, self.clear_menu_btn.winfo_height())
            pw = max(218, int(round(popup.winfo_reqwidth() / scale)))
            px_logical = max(8.0, (bx + bw) / scale - pw)
            py_logical = (by + bh) / scale + 4.0
        except Exception:
            px_logical, py_logical = 16.0, 48.0
        popup.place(x=px_logical, y=py_logical)
        popup.lift()
        self._clear_menu_open = True
        QueuePanel._active_clear_panel = self

    def _close_clear_menu(self) -> None:
        if QueuePanel._active_clear_panel is self:
            QueuePanel._active_clear_panel = None
        self._clear_menu_open = False
        if self._clear_popup is not None:
            try:
                if self._clear_popup.winfo_exists():
                    self._clear_popup.place_forget()
            except Exception:
                pass

    def shutdown(self) -> None:
        self._close_clear_menu()
        if self._clear_popup is not None:
            try:
                if self._clear_popup.winfo_exists():
                    self._clear_popup.destroy()
            except Exception:
                pass
            self._clear_popup = None
        try:
            self.cleanup_root(self.winfo_toplevel())
        except Exception:
            pass

    def _remove_cleared_rows(self, cleared: list[str]) -> list[str]:
        for jid in cleared:
            row = self.rows.pop(jid, None)
            self._row_order.pop(jid, None)
            if row:
                row.destroy()
        if self._active_id is None and self._last_job is not None and self._last_job.job_id in cleared:
            self._last_job = None
            self._active_frame.configure(border_color=THEME["border"])
            self.active_title.configure(text=t("queue.idle"))
            self.active_sub.configure(text="")
            self.stats.configure(text="")
            self.bar.set(0)
            self.pause_resume_btn.grid_remove()
            self._set_cancel_active_enabled(False)
        self._layout_queue_rows()
        return cleared

    def _clear_finished(self) -> list[str]:
        return self._remove_cleared_rows(self.on_clear_finished())

    _clear = _clear_finished

    def _clear_cancelled_failed(self) -> list[str]:
        if self.on_clear_cancelled_failed is None:
            return []
        return self._remove_cleared_rows(self.on_clear_cancelled_failed())

    def _clear_pending(self) -> list[str]:
        if self.on_clear_pending is None:
            return []
        return self._remove_cleared_rows(self.on_clear_pending())

    def _clear_all(self) -> list[str]:
        if self.on_clear_all is not None:
            return self._remove_cleared_rows(self.on_clear_all())
        cleared = list(self._clear_finished())
        cleared.extend(self._clear_cancelled_failed())
        cleared.extend(self._clear_pending())
        return list(dict.fromkeys(cleared))

    def _toggle_pause_resume(self) -> None:
        if not self._active_id:
            return
        row = self.rows.get(self._active_id)
        if row is None:
            return
        if row.job.status == JobStatus.PAUSED:
            if self.on_resume is not None:
                self.on_resume(self._active_id)
        elif row.job.status in (JobStatus.DOWNLOADING, JobStatus.MERGING):
            if self.on_pause is not None:
                self.on_pause(self._active_id)

    def _cancel_active(self) -> None:
        if self._active_id:
            self.on_cancel(self._active_id)

    def _cancel_all(self) -> list[str]:
        if self.on_cancel_all is None:
            return []
        return self.on_cancel_all()

    # ---------------------------------------------------------------- updates
    def _render_active_job(self, job: DownloadJob) -> None:
        if job.status in (JobStatus.DOWNLOADING, JobStatus.MERGING):
            p = job.progress
            self._active_frame.configure(border_color=THEME["accent"])
            self.active_title.configure(text=job.title)
            stage_key = "queue.status.merging" if p.stage == "Merging" else (
                "queue.status.downloading" if p.stage == "Downloading" else "queue.status.queued"
            )
            stage_text = t("queue.starting_ytdlp") if p.stage == "Starting" else t(stage_key)
            self.active_sub.configure(text=f"{job_summary(job)} • {stage_text}")
            self.bar.set(min(1.0, p.percent / 100.0))
            if p.stage == "Starting":
                text = _resolve_job_detail(job) or t("queue.starting_stream")
            elif p.stage == "Merging":
                text = t("queue.merging_streams", percent=f"{p.percent:.1f}")
            else:
                parts = [f"{p.percent:.1f}%"]
                if p.total_size:
                    parts.append(f"({p.total_size})" if "/" in p.total_size else t("queue.of_total", total=p.total_size))
                if p.speed:
                    parts.append(f"• {p.speed}")
                if p.eta:
                    parts.append(f"• {t('queue.eta', eta=p.eta)}")
                if not (p.speed or p.eta):
                    parts.append(f"• {t('queue.starting_stream')}")
                text = " ".join(parts)
            self.stats.configure(text=text)
            if self.on_pause is not None:
                self.pause_resume_btn.configure(
                    text=t("queue.btn.pause"),
                    state="normal",
                    fg_color=THEME["secondary"],
                    hover_color=THEME["secondary_hover"],
                    text_color=THEME["on_secondary"],
                )
                self.pause_resume_btn.grid()
            else:
                self.pause_resume_btn.grid_remove()
            self._set_cancel_active_enabled(True)
        elif job.status == JobStatus.PAUSED:
            p = job.progress
            self._active_frame.configure(border_color=THEME["warning"])
            self.active_title.configure(text=job.title)
            self.active_sub.configure(text=f"{job_summary(job)} • {t('queue.status.paused')}")
            self.bar.set(min(1.0, p.percent / 100.0))
            stats_parts = [f"{p.percent:.1f}%"]
            if p.total_size:
                stats_parts.append(f"({p.total_size})" if "/" in p.total_size else t("queue.of_total", total=p.total_size))
            stats_parts.append(f"• {t('queue.status.paused')}")
            self.stats.configure(text=" ".join(stats_parts))
            if self.on_resume is not None:
                self.pause_resume_btn.configure(
                    text=t("queue.btn.resume"),
                    state="normal",
                    fg_color=THEME["accent"],
                    hover_color=THEME["accent_hover"],
                    text_color=THEME["on_accent"],
                )
                self.pause_resume_btn.grid()
            else:
                self.pause_resume_btn.grid_remove()
            self._set_cancel_active_enabled(True)
        elif self._active_id is None:
            self._active_frame.configure(border_color=THEME["border"])
            self.pause_resume_btn.grid_remove()
            self._set_cancel_active_enabled(False)
            self.bar.set(1.0 if job.status == JobStatus.COMPLETED else 0)
            self.active_title.configure(text=f"{_status_label(job.status)}: {job.title}")
            self.active_sub.configure(text=_resolve_job_detail(job))
            self.stats.configure(text="")

    def update_job(self, job: DownloadJob) -> None:
        self._last_job = job
        needs_relayout = False
        row = self.rows.get(job.job_id)
        if row is None:
            self._row_seq += 1
            self._row_order[job.job_id] = self._row_seq
            row = JobRow(
                self.list,
                job,
                self.on_cancel,
                on_retry=self.on_retry,
                on_download_now=self.on_download_now,
            )
            self.rows[job.job_id] = row
            needs_relayout = True
        else:
            old_bucket = 0 if row.job.status in (JobStatus.QUEUED, JobStatus.WAITING_LIVE) else 1
            row.update_job(job)
            new_bucket = 0 if job.status in (JobStatus.QUEUED, JobStatus.WAITING_LIVE) else 1
            if old_bucket != new_bucket or job.status == JobStatus.QUEUED:
                needs_relayout = True

        if job.status in (JobStatus.DOWNLOADING, JobStatus.MERGING, JobStatus.PAUSED):
            prev_active = self._active_id
            self._active_id = job.job_id
            self._render_active_job(job)
            if prev_active != self._active_id:
                needs_relayout = True
        elif self._active_id == job.job_id:
            self._active_id = None
            self._render_active_job(job)
            needs_relayout = True
        elif self._active_id is None and job.status not in (JobStatus.QUEUED, JobStatus.WAITING_LIVE):
            self._render_active_job(job)

        if needs_relayout:
            self._layout_queue_rows()
