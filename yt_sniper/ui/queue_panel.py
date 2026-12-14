from __future__ import annotations

import os
import tkinter as tk
from typing import Callable

import customtkinter as ctk

from ..config import THEME
from ..models import DownloadJob, JobStatus

STATUS_COLORS = {
    JobStatus.QUEUED: THEME["text_muted"],
    JobStatus.DOWNLOADING: THEME["info"],
    JobStatus.MERGING: THEME["warning"],
    JobStatus.COMPLETED: THEME["success"],
    JobStatus.CANCELLED: THEME["text_muted"],
    JobStatus.FAILED: THEME["error"],
}
FINISHED = (JobStatus.COMPLETED, JobStatus.CANCELLED, JobStatus.FAILED)


def job_summary(job: DownloadJob) -> str:
    if len(job.selected_audios) == 1:
        audio = job.selected_audios[0].label
    elif len(job.selected_audios) >= 2:
        audio = f"{len(job.selected_audios)} audio tracks"
    else:
        audio = "Best Audio"
    parts = [job.video_option.label, audio]
    if job.selected_subtitles and not job.video_option.is_audio_only:
        codes = ", ".join(s.lang_code for s in job.selected_subtitles[:3])
        if len(job.selected_subtitles) > 3:
            codes += "…"
        noun = "subs" if len(job.selected_subtitles) > 1 else "sub"
        parts.append(f"{len(job.selected_subtitles)} {noun} ({codes})")
    parts.append("MKV" if job.keep_mkv else "MP4")
    return " • ".join(parts)


class JobRow(ctk.CTkFrame):
    def __init__(self, master, job: DownloadJob, on_cancel: Callable[[str], None]) -> None:
        super().__init__(master, fg_color=THEME["surface_alt"], corner_radius=8)
        self.job = job
        self.columnconfigure(0, weight=1)
        self.title = ctk.CTkLabel(self, text=job.title, anchor="w", font=ctk.CTkFont(weight="bold"))
        self.title.grid(row=0, column=0, padx=12, pady=(8, 0), sticky="ew")
        self.sub = ctk.CTkLabel(self, text=job_summary(job), anchor="w", text_color=THEME["text_muted"],
                                font=ctk.CTkFont(size=11))
        self.sub.grid(row=1, column=0, padx=12, pady=(0, 8), sticky="ew")
        self.badge = ctk.CTkLabel(self, text="", font=ctk.CTkFont(size=12, weight="bold"), width=90)
        self.badge.grid(row=0, column=1, rowspan=2, padx=6)
        self.cancel_btn = ctk.CTkButton(self, text="✕", width=30, height=28, fg_color=THEME["secondary"],
                                        hover_color=THEME["error"], command=lambda: on_cancel(job.job_id))
        self.cancel_btn.grid(row=0, column=2, rowspan=2, padx=(0, 10))
        self.update_job(job)

    def update_job(self, job: DownloadJob) -> None:
        text = job.status.value
        if job.status in (JobStatus.DOWNLOADING, JobStatus.MERGING):
            text += f" {job.progress.percent:.0f}%"
        self.badge.configure(text=text, text_color=STATUS_COLORS[job.status])
        if job.status == JobStatus.FAILED and job.error_message:
            self.sub.configure(text=job.error_message[:140], text_color=THEME["error"])
        if job.status in FINISHED:
            self.cancel_btn.grid_remove()


class QueuePanel(ctk.CTkFrame):
    def __init__(self, master, config, on_cancel: Callable[[str], None], on_clear: Callable[[], list[str]]) -> None:
        super().__init__(master, fg_color=THEME["surface"], corner_radius=12,
                         border_width=1, border_color=THEME["border"])
        self.app_config = config
        self.on_cancel = on_cancel
        self.on_clear = on_clear
        self.rows: dict[str, JobRow] = {}
        self._active_id: str | None = None

        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)

        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=16, pady=(12, 4))
        header.columnconfigure(1, weight=1)
        ctk.CTkLabel(header, text="Download Queue", font=ctk.CTkFont(size=15, weight="bold")).grid(row=0, column=0)
        ctk.CTkLabel(header, text=f"→ {config.downloads_dir}", text_color=THEME["text_muted"],
                     font=ctk.CTkFont(size=11)).grid(row=0, column=1, padx=10, sticky="w")
        ctk.CTkButton(header, text="Open Folder", width=100, height=28, fg_color=THEME["secondary"],
                      hover_color=THEME["secondary_hover"], command=self._open_folder).grid(row=0, column=2, padx=4)
        ctk.CTkButton(header, text="Clear Finished", width=110, height=28, fg_color=THEME["secondary"],
                      hover_color=THEME["secondary_hover"], command=self._clear).grid(row=0, column=3, padx=4)
        self.clear_logs_btn = ctk.CTkButton(header, text="Clear Logs", width=92, height=28, fg_color=THEME["secondary"],
                                            hover_color=THEME["secondary_hover"], command=self.clear_logs)
        self.clear_logs_btn.grid(row=0, column=4)

        # Active download area
        active = ctk.CTkFrame(self, fg_color=THEME["surface_alt"], corner_radius=8)
        active.grid(row=1, column=0, sticky="ew", padx=16, pady=6)
        active.columnconfigure(0, weight=1)
        self.active_title = ctk.CTkLabel(active, text="Idle — no active download", anchor="w",
                                         font=ctk.CTkFont(weight="bold"))
        self.active_title.grid(row=0, column=0, padx=12, pady=(10, 0), sticky="ew")
        self.active_sub = ctk.CTkLabel(active, text="", anchor="w", text_color=THEME["text_muted"],
                                       font=ctk.CTkFont(size=11))
        self.active_sub.grid(row=1, column=0, padx=12, sticky="ew")
        self.bar = ctk.CTkProgressBar(active, height=10, progress_color=THEME["accent"])
        self.bar.set(0)
        self.bar.grid(row=2, column=0, padx=12, pady=(8, 4), sticky="ew")
        self.stats = ctk.CTkLabel(active, text="", anchor="w", text_color=THEME["text_muted"])
        self.stats.grid(row=3, column=0, padx=12, pady=(0, 10), sticky="ew")
        self.cancel_btn = ctk.CTkButton(active, text="Cancel", width=90, height=32, state="disabled",
                                        fg_color=THEME["error"], hover_color="#B91C1C", command=self._cancel_active)
        self.cancel_btn.grid(row=0, column=1, rowspan=4, padx=12)

        self.list = ctk.CTkScrollableFrame(self, fg_color="transparent", height=120)
        self.list.grid(row=2, column=0, sticky="nsew", padx=10, pady=(0, 4))
        self.list.columnconfigure(0, weight=1)

        self.log = ctk.CTkTextbox(self, height=90, fg_color=THEME["bg"], text_color=THEME["text_muted"],
                                  font=ctk.CTkFont(family="Consolas", size=11))
        self.log.grid(row=3, column=0, sticky="ew", padx=16, pady=(4, 14))
        self.log.configure(state="disabled")
        self.log.bind("<Button-1>", lambda _e: self.log._textbox.focus_set())
        self.log.bind("<Control-KeyPress>", self._on_log_ctrl_key)
        self.log.bind("<<Copy>>", lambda _e: self._copy_log_selection())
        self.log.bind("<Button-3>", self._show_log_context_menu)
        self._log_menu = self._build_log_context_menu()

    # --------------------------------------------------------------- actions
    def _build_log_context_menu(self) -> tk.Menu:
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
        menu.add_command(label="Copy Selected", command=self._copy_log_selection)
        menu.add_command(label="Copy All Logs", command=self._copy_all_logs)
        menu.add_separator()
        menu.add_command(label="Clear Logs", command=self.clear_logs)
        return menu

    def _show_log_context_menu(self, event) -> str:
        self.log._textbox.focus_set()
        try:
            self._log_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._log_menu.grab_release()
        return "break"

    def _on_log_ctrl_key(self, event) -> str | None:
        code = getattr(event, "keycode", None)
        if code == 67:  # C - Copy
            return self._copy_log_selection()
        if code == 65:  # A - Select All
            return self._select_all_logs()
        return None

    def _select_all_logs(self) -> str:
        self.log._textbox.focus_set()
        self.log._textbox.tag_add("sel", "1.0", "end-1c")
        return "break"

    def _copy_log_selection(self) -> str:
        try:
            text = self.log._textbox.get("sel.first", "sel.last")
        except tk.TclError:
            text = ""
        if text:
            self.clipboard_clear()
            self.clipboard_append(text)
        return "break"

    def _copy_all_logs(self) -> None:
        text = self.log.get("1.0", "end-1c")
        if text:
            self.clipboard_clear()
            self.clipboard_append(text)

    def clear_logs(self) -> None:
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
    def _open_folder(self) -> None:
        try:
            os.startfile(self.app_config.downloads_dir)
        except OSError:
            pass

    def _clear(self) -> None:
        for jid in self.on_clear():
            row = self.rows.pop(jid, None)
            if row:
                row.destroy()

    def _cancel_active(self) -> None:
        if self._active_id:
            self.on_cancel(self._active_id)

    # ---------------------------------------------------------------- updates
    def update_job(self, job: DownloadJob) -> None:
        row = self.rows.get(job.job_id)
        if row is None:
            row = JobRow(self.list, job, self.on_cancel)
            row.grid(sticky="ew", padx=4, pady=3)
            self.rows[job.job_id] = row
        else:
            row.update_job(job)

        if job.status in (JobStatus.DOWNLOADING, JobStatus.MERGING):
            self._active_id = job.job_id
            p = job.progress
            self.active_title.configure(text=job.title)
            self.active_sub.configure(text=f"{job_summary(job)} • {p.stage}")
            self.bar.set(min(1.0, p.percent / 100.0))
            if p.stage == "Starting":
                text = p.detail or "Starting stream..."
            elif p.stage == "Merging":
                text = f"{p.percent:.1f}% • Merging streams..."
            else:
                parts = [f"{p.percent:.1f}%"]
                if p.total_size:
                    parts.append(f"({p.total_size})" if "/" in p.total_size else f"of {p.total_size}")
                if p.speed:
                    parts.append(f"• {p.speed}")
                if p.eta:
                    parts.append(f"• ETA {p.eta}")
                if not (p.speed or p.eta):
                    parts.append("• Starting stream...")
                text = " ".join(parts)
            self.stats.configure(text=text)
            self.cancel_btn.configure(state="normal")
        elif self._active_id == job.job_id:
            self._active_id = None
            self.cancel_btn.configure(state="disabled")
            self.bar.set(1.0 if job.status == JobStatus.COMPLETED else 0)
            self.active_title.configure(text=f"{job.status.value}: {job.title}")
            self.active_sub.configure(text=job.error_message or job.progress.detail or "")
            self.stats.configure(text="")

    def append_log(self, line: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", line + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")
