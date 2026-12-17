from __future__ import annotations

import os
import tkinter as tk
from pathlib import Path
from tkinter import filedialog
from typing import Callable

import customtkinter as ctk

from ..config import THEME
from ..i18n import t
from ..models import DownloadJob, JobStatus
from .top_bar import _HoverTooltip

STATUS_COLORS = {
    JobStatus.QUEUED: THEME["text_muted"],
    JobStatus.DOWNLOADING: THEME["info"],
    JobStatus.MERGING: THEME["warning"],
    JobStatus.COMPLETED: THEME["success"],
    JobStatus.CANCELLED: THEME["text_muted"],
    JobStatus.FAILED: THEME["error"],
}
FINISHED = (JobStatus.COMPLETED, JobStatus.CANCELLED, JobStatus.FAILED)
QUEUE_LIST_HEIGHT = 72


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


def _format_display_path(path: Path, max_len: int = 34) -> str:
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
    ) -> None:
        super().__init__(master, fg_color=THEME["surface_alt"], corner_radius=8)
        self.job = job
        self._on_retry = on_retry
        self.columnconfigure(0, weight=1)
        self.title = ctk.CTkLabel(self, text=job.title, anchor="w", font=ctk.CTkFont(weight="bold"))
        self.title.grid(row=0, column=0, padx=12, pady=(8, 0), sticky="ew")
        self.sub = ctk.CTkLabel(self, text=job_summary(job), anchor="w", text_color=THEME["text_muted"],
                                font=ctk.CTkFont(size=11))
        self.sub.grid(row=1, column=0, padx=12, pady=(0, 8), sticky="ew")
        self.badge = ctk.CTkLabel(self, text="", font=ctk.CTkFont(size=12, weight="bold"), width=110)
        self.badge.grid(row=0, column=1, rowspan=2, padx=6)
        self.cancel_btn = ctk.CTkButton(self, text="✕", width=30, height=28, fg_color=THEME["secondary"],
                                        hover_color=THEME["error"], command=lambda: on_cancel(job.job_id))
        self.cancel_btn.grid(row=0, column=2, rowspan=2, padx=(0, 10))
        self.retry_btn = ctk.CTkButton(
            self,
            text="↻",
            width=30,
            height=28,
            fg_color=THEME["secondary"],
            hover_color=THEME["accent"],
            font=ctk.CTkFont(size=14, weight="bold"),
            command=self._handle_retry,
        )
        self.retry_btn.grid(row=0, column=2, rowspan=2, padx=(0, 10))
        self._retry_tooltip = _HoverTooltip(self.retry_btn)
        self._retry_tooltip.set_text(t("queue.tooltip.retry"))
        self.retry_btn.grid_remove()
        self.update_job(job)

    def _handle_retry(self) -> None:
        self._retry_tooltip.hide()
        if self._on_retry is not None:
            self._on_retry(self.job.job_id)

    def apply_language(self) -> None:
        self._retry_tooltip.set_text(t("queue.tooltip.retry"))
        self.update_job(self.job)

    def update_job(self, job: DownloadJob) -> None:
        self.job = job
        text = _status_label(job.status)
        if job.status in (JobStatus.DOWNLOADING, JobStatus.MERGING):
            text += f" {job.progress.percent:.0f}%"
        self.badge.configure(text=text, text_color=STATUS_COLORS[job.status])
        if job.status == JobStatus.FAILED:
            err_text = _resolve_job_detail(job)
            self.sub.configure(text=(err_text or job_summary(job))[:140],
                               text_color=THEME["error"] if err_text else THEME["text_muted"])
        else:
            self.sub.configure(text=job_summary(job), text_color=THEME["text_muted"])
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
        on_retry: Callable[[str], None] | None = None,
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
        self.on_retry = on_retry
        self.on_toggle_log = on_toggle_log
        self.on_layout_changed = on_layout_changed
        self.on_folder_changed = on_folder_changed
        self.rows: dict[str, JobRow] = {}
        self._row_order: dict[str, int] = {}
        self._row_seq: int = 0
        self._active_id: str | None = None
        self._last_job: DownloadJob | None = None
        self._log_collapsed: bool = bool(log_collapsed)
        self._last_expanded_log_h_px: int = 0
        self._has_unseen_error: bool = False
        self._list_visible: bool = False
        self._clear_menu_open: bool = False
        self._clear_popup: ctk.CTkFrame | None = None
        self._clear_opt_all: ctk.CTkButton | None = None
        self._clear_sep_top: ctk.CTkFrame | None = None
        self._clear_opt_finished: ctk.CTkButton | None = None
        self._clear_opt_cancelled_failed: ctk.CTkButton | None = None
        self._clear_opt_pending: ctk.CTkButton | None = None
        self._clear_opt_logs: ctk.CTkButton | None = None

        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=0)
        self.rowconfigure(4, weight=0 if self._log_collapsed else 1)

        self._header_frame = ctk.CTkFrame(self, fg_color="transparent")
        self._header_frame.grid(row=0, column=0, sticky="ew", padx=16, pady=(10, 4))
        self._header_frame.columnconfigure(1, weight=1)
        self.header_lbl = ctk.CTkLabel(self._header_frame, text=t("queue.header"),
                                       font=ctk.CTkFont(size=15, weight="bold"))
        self.header_lbl.grid(row=0, column=0)
        self.path_lbl = ctk.CTkLabel(
            self._header_frame,
            text=f"→ {_format_display_path(config.downloads_dir)}",
            text_color=THEME["text_muted"],
            font=ctk.CTkFont(size=11),
            anchor="w",
        )
        self.path_lbl.grid(row=0, column=1, padx=8, sticky="ew")
        self.change_folder_btn = ctk.CTkButton(
            self._header_frame,
            text=t("queue.btn.change_folder"),
            width=0,
            height=28,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            command=self._change_folder,
        )
        self.change_folder_btn.grid(row=0, column=2, padx=3)
        self.open_folder_btn = ctk.CTkButton(
            self._header_frame,
            text=t("queue.btn.open_folder"),
            width=0,
            height=28,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            command=self._open_folder,
        )
        self.open_folder_btn.grid(row=0, column=3, padx=3)
        self.clear_menu_btn = ctk.CTkButton(
            self._header_frame,
            text=f"{t('queue.btn.clear')} ▾",
            width=0,
            height=28,
            fg_color=THEME["secondary"],
            hover_color=THEME["secondary_hover"],
            command=self._toggle_clear_menu,
        )
        self.clear_menu_btn.grid(row=0, column=4, padx=(3, 0))

        # Pinned active download area (Steam-style top slot)
        self._active_frame = ctk.CTkFrame(
            self,
            fg_color=THEME["surface_alt"],
            corner_radius=8,
            border_width=1,
            border_color=THEME["border"],
        )
        self._active_frame.grid(row=1, column=0, sticky="ew", padx=16, pady=4)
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
        self.cancel_btn = ctk.CTkButton(self._active_frame, text=t("queue.btn.cancel"), width=96, height=32,
                                        state="disabled", fg_color=THEME["error"], hover_color="#B91C1C",
                                        command=self._cancel_active)
        self.cancel_btn.grid(row=0, column=1, rowspan=4, padx=12)

        self.list = ctk.CTkScrollableFrame(self, fg_color="transparent", height=QUEUE_LIST_HEIGHT)
        self.list.grid(row=2, column=0, sticky="ew", padx=10, pady=(0, 4))
        self.list.columnconfigure(0, weight=1)
        sb = getattr(self.list, "_scrollbar", None)
        if sb is not None:
            try:
                sb.configure(height=QUEUE_LIST_HEIGHT)
                sb.grid_remove()
            except Exception:
                pass
        self.list.grid_remove()

        # Collapsible Console Log bar
        self._log_bar = ctk.CTkFrame(self, fg_color="transparent")
        self._log_bar.grid(row=3, column=0, sticky="ew", padx=16,
                           pady=(4, 10) if self._log_collapsed else (4, 4))
        self.log_toggle_btn = ctk.CTkButton(
            self._log_bar,
            text=t("queue.log.toggle_collapsed" if self._log_collapsed else "queue.log.toggle_expanded"),
            height=24,
            width=140,
            anchor="w",
            fg_color="transparent",
            hover_color=THEME["surface_alt"],
            text_color=THEME["text_muted"],
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self.toggle_log,
        )
        self.log_toggle_btn.grid(row=0, column=0, sticky="w")

        self.log_error_badge = ctk.CTkLabel(
            self._log_bar,
            text=t("queue.log.error_badge"),
            corner_radius=8,
            height=20,
            padx=8,
            fg_color=THEME["error"],
            text_color="#FFFFFF",
            font=ctk.CTkFont(size=10, weight="bold"),
        )
        self.log_error_badge.grid(row=0, column=1, padx=(8, 0), sticky="w")
        self.log_error_badge.grid_remove()

        self.log = ctk.CTkTextbox(self, height=104, fg_color=THEME["bg"], text_color=THEME["text_muted"],
                                  font=ctk.CTkFont(family="Consolas", size=11))
        self.log.grid(row=4, column=0, sticky="nsew", padx=16, pady=(0, 12))
        self.log.configure(state="disabled")
        self.log.bind("<Button-1>", lambda _e: self.log._textbox.focus_set())
        self.log.bind("<Control-KeyPress>", self._on_log_ctrl_key)
        self.log.bind("<<Copy>>", lambda _e: self._copy_log_selection())
        self.log.bind("<Button-3>", self._show_log_context_menu)
        self._log_menu = self._build_log_context_menu()

        if self._log_collapsed:
            self.log.grid_remove()

    # --------------------------------------------------------------- localization
    def apply_language(self) -> None:
        self.header_lbl.configure(text=t("queue.header"))
        self.change_folder_btn.configure(text=t("queue.btn.change_folder"))
        self.open_folder_btn.configure(text=t("queue.btn.open_folder"))
        self.clear_menu_btn.configure(text=f"{t('queue.btn.clear')} ▾")
        self.cancel_btn.configure(text=t("queue.btn.cancel"))
        self.log_toggle_btn.configure(
            text=t("queue.log.toggle_collapsed" if self._log_collapsed else "queue.log.toggle_expanded")
        )
        self.log_error_badge.configure(text=t("queue.log.error_badge"))

        old_log_menu = getattr(self, "_log_menu", None)
        if old_log_menu is not None:
            try:
                old_log_menu.destroy()
            except Exception:
                pass
        self._log_menu = self._build_log_context_menu()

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

    # --------------------------------------------------------------- log toggle
    @property
    def is_log_collapsed(self) -> bool:
        return self._log_collapsed

    @property
    def is_log_expanded(self) -> bool:
        return not self._log_collapsed

    def toggle_log(self) -> None:
        self.set_log_collapsed(not self._log_collapsed, notify=True)

    def get_required_height(self, scale: float = 1.0) -> int:
        """Return logical height needed for currently visible QueuePanel sections."""
        s = scale or 1.0
        h_px = (
            self._header_frame.winfo_reqheight() + int(round(14 * s))
            + self._active_frame.winfo_reqheight() + int(round(8 * s))
            + self._log_bar.winfo_reqheight() + int(round((14 if self._log_collapsed else 8) * s))
        )
        if self._list_visible:
            list_outer = getattr(self.list, "_parent_frame", self.list)
            h_px += list_outer.winfo_reqheight() + int(round(4 * s))
        if not self._log_collapsed:
            h_px += self.log.winfo_reqheight() + int(round(12 * s))
        return max(140, int(round(h_px / s)))

    def get_log_block_height(self, scale: float = 1.0, for_collapse: bool = False) -> int:
        """Logical height difference between expanded and collapsed Console Log states."""
        s = scale or 1.0
        base_log_h = self.log.winfo_reqheight()
        if for_collapse and self._last_expanded_log_h_px > 0:
            base_log_h = max(base_log_h, self._last_expanded_log_h_px)
        # CTkTextbox height + bottom pad difference (12 + 4 - 10 = 6)
        log_h = base_log_h + int(round(6 * s))
        return max(80, int(round(log_h / s)))

    def get_list_block_height(self, scale: float = 1.0) -> int:
        """Logical height occupied by the queue list when shown."""
        s = scale or 1.0
        list_outer = getattr(self.list, "_parent_frame", self.list)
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
            self.list.grid()
            self._list_visible = True
        elif not has_visible and was_visible:
            self.list.grid_remove()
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

        if self._log_collapsed and self.log.winfo_manager():
            self.log.grid_remove()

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

        visible = [(jid, row) for jid, row in self.rows.items() if jid != self._active_id]
        visible.sort(
            key=lambda item: (
                0 if item[1].job.status == JobStatus.QUEUED else 1,
                self._row_order.get(item[0], 0),
            )
        )
        for idx, (_jid, row) in enumerate(visible):
            row.grid(row=idx, column=0, sticky="ew", padx=4, pady=3)
        self._sync_list_visibility(has_visible=bool(visible))

    def set_log_collapsed(self, collapsed: bool, notify: bool = True) -> None:
        self._log_collapsed = bool(collapsed)
        self.log_toggle_btn.configure(
            text=t("queue.log.toggle_collapsed" if self._log_collapsed else "queue.log.toggle_expanded")
        )
        if self._log_collapsed:
            if self.log.winfo_manager() == "grid":
                cur_log_h = self.log.winfo_height()
                if cur_log_h > 1:
                    self._last_expanded_log_h_px = cur_log_h
            self.rowconfigure(4, weight=0)
            self.log.grid_remove()
            self._log_bar.grid_configure(pady=(4, 10))
        else:
            self._clear_error_badge()
            self._log_bar.grid_configure(pady=(4, 4))
            self.rowconfigure(4, weight=1)
            self.log.grid()
            self.log.see("end")
        if notify and self.on_toggle_log is not None:
            self.on_toggle_log(self._log_collapsed)

    def _clear_error_badge(self) -> None:
        self._has_unseen_error = False
        self.log_error_badge.grid_remove()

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
        menu.add_command(label=t("queue.log.copy_selected"), command=self._copy_log_selection)
        menu.add_command(label=t("queue.log.copy_all"), command=self._copy_all_logs)
        menu.add_separator()
        menu.add_command(label=t("queue.log.clear"), command=self.clear_logs)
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
        self._clear_error_badge()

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
            fg_color="#1E222D",
            border_width=1,
            border_color="#323848",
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
            "hover_color": "#2A3142",
            "text_color": THEME["text"],
            "font": ctk.CTkFont(size=12),
        }
        self._clear_opt_all = ctk.CTkButton(
            popup,
            text=t("queue.clear_menu.all"),
            command=lambda: run_action(self._clear_all),
            **btn_kwargs,
        )
        self._clear_opt_all.grid(row=0, column=0, sticky="ew", padx=6, pady=(6, 2))

        self._clear_sep_top = ctk.CTkFrame(popup, height=1, fg_color="#323848", corner_radius=0)
        self._clear_sep_top.grid(row=1, column=0, sticky="ew", padx=8, pady=3)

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

        ctk.CTkFrame(popup, height=1, fg_color="#323848", corner_radius=0).grid(
            row=5, column=0, sticky="ew", padx=8, pady=3
        )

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
            self.cancel_btn.configure(state="disabled")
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

    def _cancel_active(self) -> None:
        if self._active_id:
            self.on_cancel(self._active_id)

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
            self.cancel_btn.configure(state="normal")
        elif self._active_id is None:
            self._active_frame.configure(border_color=THEME["border"])
            self.cancel_btn.configure(state="disabled")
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
            row = JobRow(self.list, job, self.on_cancel, on_retry=self.on_retry)
            self.rows[job.job_id] = row
            needs_relayout = True
        else:
            old_bucket = 0 if row.job.status == JobStatus.QUEUED else 1
            row.update_job(job)
            new_bucket = 0 if job.status == JobStatus.QUEUED else 1
            if old_bucket != new_bucket:
                needs_relayout = True

        if job.status in (JobStatus.DOWNLOADING, JobStatus.MERGING):
            prev_active = self._active_id
            self._active_id = job.job_id
            self._render_active_job(job)
            if prev_active != self._active_id:
                needs_relayout = True
        elif self._active_id == job.job_id:
            self._active_id = None
            self._render_active_job(job)
            needs_relayout = True
        elif self._active_id is None and job.status != JobStatus.QUEUED:
            self._render_active_job(job)

        if needs_relayout:
            self._layout_queue_rows()

    def append_log(self, line: str, is_error: bool = False) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", line + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")
        if self._log_collapsed and (is_error or line.startswith(("ERROR", "✖"))):
            self._has_unseen_error = True
            self.log_error_badge.grid()
