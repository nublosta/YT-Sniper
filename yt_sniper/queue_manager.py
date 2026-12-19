from __future__ import annotations

import queue
import threading
from typing import Callable

from .clipboard import _VIDEO_ID_RE
from .engine import EngineError, YTDLPEngine
from .i18n import get_language, t
from .models import DownloadJob, DownloadProgress, JobStatus, VideoMetadata
from .title_localizer import is_title_in_locale

ACTIVE_OR_QUEUED_STATUSES = (
    JobStatus.QUEUED,
    JobStatus.DOWNLOADING,
    JobStatus.MERGING,
)


def _canonical_url_key(url: str) -> str:
    raw = (url or "").strip()
    m = _VIDEO_ID_RE.search(raw)
    if m:
        return f"yt:{m.group(1)}"
    return raw


def job_config_signature(job: DownloadJob) -> tuple:
    """Return a canonical signature of a job's URL and format/option configuration."""
    v = job.video_option
    if v is None:
        v_sig: tuple = ()
    elif v.is_audio_only:
        v_sig = (True, None, None, "", "")
    else:
        v_sig = (
            False,
            v.height,
            v.fps,
            str(v.best_format_id or ""),
            str(v.mp4_format_id or ""),
        )

    audio_sig = tuple(
        (
            str(a.best_format_id or ""),
            str(a.m4a_format_id or ""),
            str(a.language or "").lower(),
            str(a.role or "").lower(),
            bool(a.is_auto_dub),
        )
        for a in (job.selected_audios or [])
    )

    if v is not None and v.is_audio_only:
        sub_sig: tuple = ()
    else:
        sub_sig = tuple(sorted(str(s.lang_code or "").lower() for s in (job.selected_subtitles or [])))

    return (
        _canonical_url_key(job.url),
        v_sig,
        audio_sig,
        sub_sig,
        bool(job.keep_mkv),
        bool(job.remove_sponsors),
        bool(job.localize_title),
    )


class DownloadQueueManager:
    """Sequential background download queue. Callbacks fire from the worker thread."""

    def __init__(
        self,
        engine: YTDLPEngine,
        on_job_updated: Callable[[DownloadJob], None],
        on_log: Callable[[str], None],
        on_auth_required: Callable[[], bool] | None = None,
    ) -> None:
        self.engine = engine
        self.on_job_updated = on_job_updated
        self.on_log = on_log
        self.on_auth_required = on_auth_required
        self._queue: queue.Queue[DownloadJob | None] = queue.Queue()
        self._jobs: dict[str, DownloadJob] = {}
        self._cancelled_ids: set[str] = set()
        self._lock = threading.Lock()
        self._localize_lock = threading.Lock()
        self._active_id: str | None = None
        self._stopping = False
        self._worker = threading.Thread(target=self._run, name="download-worker", daemon=True)
        self._worker.start()

    def _localize_job_title_if_needed(
        self,
        job: DownloadJob,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> None:
        """Localize a batch-queued job's title once before/while queued."""
        if not job.localize_title or not job.needs_title_localization:
            return
        with self._localize_lock:
            if not job.localize_title or not job.needs_title_localization:
                return
            if (
                self._stopping
                or job.status == JobStatus.CANCELLED
                or job.job_id in self._cancelled_ids
                or (is_cancelled is not None and is_cancelled())
            ):
                return
            lang = get_language()
            orig_title = (job.title or "").strip()
            if not orig_title or is_title_in_locale(orig_title, lang):
                job.needs_title_localization = False
                return
            stub = VideoMetadata(
                url=job.url,
                title=orig_title,
                channel="",
                duration_seconds=None,
                duration_text="",
                thumbnail_url=None,
                video_options=[],
                audio_options=[],
                has_separate_audio=job.has_separate_audio,
                original_title=orig_title,
            )
            try:
                res = self.engine.localize_metadata(stub, target_lang=lang, on_log=self.on_log)
            except Exception:
                job.needs_title_localization = False
                return
            job.needs_title_localization = False
            if (
                self._stopping
                or job.status == JobStatus.CANCELLED
                or job.job_id in self._cancelled_ids
                or (is_cancelled is not None and is_cancelled())
            ):
                return
            new_title = (getattr(res, "title", "") or "").strip()
            if new_title and new_title != job.title:
                job.title = new_title
                self.on_job_updated(job)

    def localize_queued_jobs_async(self, jobs: list[DownloadJob]) -> None:
        """Localize titles for newly queued batch jobs on a background thread."""
        targets = [j for j in jobs if j.localize_title and j.needs_title_localization]
        if not targets:
            return

        def _work() -> None:
            for job in targets:
                if self._stopping:
                    return
                with self._lock:
                    if job.job_id in self._cancelled_ids or job.status == JobStatus.CANCELLED:
                        continue
                self._localize_job_title_if_needed(job)

        threading.Thread(target=_work, name="batch-title-localize", daemon=True).start()

    def has_active_or_pending(self) -> bool:
        """Return True while a download is active or at least one job is queued."""
        with self._lock:
            if self._active_id is not None:
                return True
            return any(j.status in ACTIVE_OR_QUEUED_STATUSES for j in self._jobs.values())

    def has_matching_active_or_queued(self, job: DownloadJob) -> bool:
        """Return True if an active or queued job has the exact same configuration."""
        target_sig = job_config_signature(job)
        with self._lock:
            return any(
                existing.status in ACTIVE_OR_QUEUED_STATUSES
                and job_config_signature(existing) == target_sig
                for existing in self._jobs.values()
            )

    def enqueue(self, job: DownloadJob, has_separate_audio: bool = True) -> None:
        job.has_separate_audio = has_separate_audio
        with self._lock:
            self._jobs[job.job_id] = job
        self._queue.put(job)
        self.on_job_updated(job)

    def cancel_current(self) -> None:
        with self._lock:
            active = self._active_id
        if active:
            self.cancel_job(active)

    def cancel_job(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.status in (JobStatus.COMPLETED, JobStatus.CANCELLED, JobStatus.FAILED):
                return
            self._cancelled_ids.add(job_id)
            is_active = self._active_id == job_id
            job.status = JobStatus.CANCELLED
            job.error_key = "err.cancelled_by_user"
            job.error_kwargs = {}
            job.progress = DownloadProgress(
                percent=job.progress.percent,
                stage="Cancelled",
                detail=t("err.cancelled_by_user"),
                detail_key="err.cancelled_by_user",
            )
            if is_active:
                self._active_id = None
        if is_active:
            self.engine.cancel_active_download()
        self.on_job_updated(job)

    def clear_finished(self) -> list[str]:
        """Remove completed jobs only, preserving cancelled/failed items for retry."""
        with self._lock:
            ids = [i for i, j in self._jobs.items() if j.status == JobStatus.COMPLETED]
            for i in ids:
                del self._jobs[i]
        return ids

    def clear_cancelled_failed(self) -> list[str]:
        """Remove cancelled and failed jobs without touching completed or queued items."""
        targets = (JobStatus.CANCELLED, JobStatus.FAILED)
        with self._lock:
            ids = [i for i, j in self._jobs.items() if j.status in targets]
            for i in ids:
                del self._jobs[i]
        return ids

    def retry_job(self, job_id: str) -> DownloadJob | None:
        """Re-queue an existing cancelled or failed DownloadJob with its original settings."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.status not in (JobStatus.CANCELLED, JobStatus.FAILED):
                return None
            self._cancelled_ids.discard(job_id)
            job.status = JobStatus.QUEUED
            job.error_message = ""
            job.error_key = ""
            job.error_kwargs = {}
            job.raw_error_log = ""
            job.output_path = ""
            job.progress = DownloadProgress()
        self._queue.put(job)
        self.on_job_updated(job)
        return job

    def clear_pending(self) -> list[str]:
        """Cancel and remove all queued jobs waiting in line without stopping the active download."""
        with self._lock:
            ids = [i for i, j in self._jobs.items() if j.status == JobStatus.QUEUED and i != self._active_id]
            for i in ids:
                job = self._jobs.pop(i)
                job.status = JobStatus.CANCELLED
                job.error_key = "err.cancelled_by_user"
                job.error_kwargs = {}
                job.progress = DownloadProgress(
                    stage="Cancelled",
                    detail=t("err.cancelled_by_user"),
                    detail_key="err.cancelled_by_user",
                )
        return ids

    def clear_all(self) -> list[str]:
        """Remove all non-active jobs (completed, cancelled, failed, and pending) from the queue."""
        with self._lock:
            ids = [i for i in self._jobs if i != self._active_id]
            for i in ids:
                job = self._jobs.pop(i)
                if job.status == JobStatus.QUEUED:
                    job.status = JobStatus.CANCELLED
                    job.error_key = "err.cancelled_by_user"
                    job.error_kwargs = {}
                    job.progress = DownloadProgress(
                        stage="Cancelled",
                        detail=t("err.cancelled_by_user"),
                        detail_key="err.cancelled_by_user",
                    )
        return ids

    def cancel_all(self) -> list[str]:
        """Cancel all active (downloading/merging) and queued jobs."""
        cancelled_jobs: list[DownloadJob] = []
        active_job: DownloadJob | None = None
        with self._lock:
            active_id = self._active_id
            for jid, job in self._jobs.items():
                if jid == active_id or job.status in (JobStatus.DOWNLOADING, JobStatus.MERGING):
                    self._cancelled_ids.add(jid)
                    job.status = JobStatus.CANCELLED
                    job.error_key = "err.cancelled_by_user"
                    job.error_kwargs = {}
                    job.progress = DownloadProgress(
                        percent=job.progress.percent,
                        stage="Cancelled",
                        detail=t("err.cancelled_by_user"),
                        detail_key="err.cancelled_by_user",
                    )
                    active_job = job
                    if self._active_id == jid:
                        self._active_id = None
                elif job.status == JobStatus.QUEUED:
                    self._cancelled_ids.add(jid)
                    job.status = JobStatus.CANCELLED
                    job.error_key = "err.cancelled_by_user"
                    job.error_kwargs = {}
                    job.progress = DownloadProgress(
                        percent=job.progress.percent,
                        stage="Cancelled",
                        detail=t("err.cancelled_by_user"),
                        detail_key="err.cancelled_by_user",
                    )
                    cancelled_jobs.append(job)

        cancelled_ids = [j.job_id for j in cancelled_jobs]
        if active_job is not None:
            self.engine.cancel_active_download()
            cancelled_ids.insert(0, active_job.job_id)
            self.on_job_updated(active_job)

        for job in cancelled_jobs:
            self.on_job_updated(job)
        return cancelled_ids

    def shutdown(self) -> None:
        self._stopping = True
        self.engine.cancel_active_download()
        with self._lock:
            for job in self._jobs.values():
                if job.status in ACTIVE_OR_QUEUED_STATUSES:
                    job.status = JobStatus.CANCELLED
                    job.error_key = "err.cancelled_by_user"
                    job.error_kwargs = {}
            self._active_id = None
        self._queue.put(None)
        if self._worker.is_alive() and threading.current_thread() is not self._worker:
            self._worker.join(timeout=2.0)

    def _run(self) -> None:
        while True:
            job = self._queue.get()
            if job is None or self._stopping:
                return
            with self._lock:
                if job.job_id in self._cancelled_ids or job.status == JobStatus.CANCELLED:
                    continue
                self._active_id = job.job_id
                job.status = JobStatus.DOWNLOADING
            self.on_job_updated(job)

            def is_cancelled(jid: str = job.job_id) -> bool:
                with self._lock:
                    return self._stopping or jid in self._cancelled_ids

            def on_progress(p: DownloadProgress, job=job, _is_cancelled=is_cancelled) -> None:
                if _is_cancelled():
                    return
                job.progress = p
                job.status = JobStatus.MERGING if p.stage == "Merging" else JobStatus.DOWNLOADING
                self.on_job_updated(job)

            self._localize_job_title_if_needed(job, is_cancelled=is_cancelled)

            if is_cancelled():
                status, msg = JobStatus.CANCELLED, t("err.cancelled_by_user")
            else:
                try:
                    status, msg = self.engine.run_download(
                        job,
                        on_progress,
                        self.on_log,
                        job.has_separate_audio,
                        on_auth_required=self.on_auth_required,
                        is_cancelled=is_cancelled,
                    )
                except EngineError as e:
                    job.error_key = e.translated.reason_key
                    job.error_kwargs = dict(e.translated.reason_kwargs)
                    job.raw_error_log = e.translated.raw_log
                    status, msg = JobStatus.FAILED, str(e)
                except Exception as e:  # noqa: BLE001
                    status, msg = JobStatus.FAILED, str(e)

            if is_cancelled():
                status, msg = JobStatus.CANCELLED, t("err.cancelled_by_user")

            job.status = status
            job.error_message = msg if status == JobStatus.FAILED else ""
            if status == JobStatus.COMPLETED:
                job.progress = DownloadProgress(percent=100.0, stage="Completed", detail=job.output_path)
            elif status == JobStatus.CANCELLED:
                job.error_key = job.error_key or "err.cancelled_by_user"
                job.progress = DownloadProgress(
                    percent=job.progress.percent,
                    stage=status.value,
                    detail=msg or t("err.cancelled_by_user"),
                    detail_key="err.cancelled_by_user",
                )
            else:
                job.progress = DownloadProgress(
                    percent=job.progress.percent,
                    stage=status.value,
                    detail=msg,
                    detail_key=job.error_key,
                    detail_kwargs=dict(job.error_kwargs),
                )
            with self._lock:
                if self._active_id == job.job_id:
                    self._active_id = None
            self.on_job_updated(job)
