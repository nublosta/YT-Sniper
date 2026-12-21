from __future__ import annotations

from collections import deque
import threading
from typing import Callable

from .clipboard import _VIDEO_ID_RE
from .engine import EngineError, YTDLPEngine, cleanup_staging_dir, get_job_staging_dir
from .i18n import get_language, t
from .log_sanitizer import format_task_separator
from .models import DownloadJob, DownloadProgress, JobStatus, VideoMetadata
from .title_localizer import is_title_in_locale

ACTIVE_OR_QUEUED_STATUSES = (
    JobStatus.QUEUED,
    JobStatus.WAITING_LIVE,
    JobStatus.DOWNLOADING,
    JobStatus.MERGING,
    JobStatus.PAUSED,
)


class _PendingQueue:
    """Thread-synchronized deque wrapper preserving .put() compatibility for tests."""

    def __init__(self, cond: threading.Condition) -> None:
        self._cond = cond
        self._items: deque[DownloadJob | None] = deque()

    def put(self, item: DownloadJob | None) -> None:
        with self._cond:
            self._items.append(item)
            self._cond.notify_all()

    def put_raw(self, item: DownloadJob | None) -> None:
        self._items.append(item)

    def put_front_raw(self, item: DownloadJob) -> None:
        self._items.appendleft(item)

    def popleft_raw(self) -> DownloadJob | None:
        return self._items.popleft()

    def remove_job_raw(self, job_id: str) -> None:
        self._items = deque(j for j in self._items if j is None or j.job_id != job_id)

    def insert_after_raw(self, job: DownloadJob, after_job_id: str | None) -> None:
        self.remove_job_raw(job.job_id)
        if not after_job_id:
            self._items.appendleft(job)
            return
        lst = list(self._items)
        for idx, existing in enumerate(lst):
            if existing is not None and existing.job_id == after_job_id:
                lst.insert(idx + 1, job)
                self._items = deque(lst)
                return
        self._items.appendleft(job)

    def order_ids_raw(self) -> list[str]:
        return [j.job_id for j in self._items if j is not None]

    def __bool__(self) -> bool:
        return bool(self._items)

    def __len__(self) -> int:
        return len(self._items)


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
    """Sequential background download queue with live waiting, pause/resume, and preemption."""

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
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._queue = _PendingQueue(self._cond)
        self._jobs: dict[str, DownloadJob] = {}
        self._cancelled_ids: set[str] = set()
        self._localize_lock = threading.Lock()
        self._active_id: str | None = None
        self._paused_job_id: str | None = None
        self._soft_interrupt_mode: dict[str, str] = {}
        self._preempt_target_id: str | None = None
        self._live_stop_events: dict[str, threading.Event] = {}
        self.live_poll_interval_s: float = 90.0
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

    def get_pending_order(self) -> list[str]:
        """Return ordered job IDs currently waiting in the pending deque."""
        with self._lock:
            return self._queue.order_ids_raw()

    def has_active_or_pending(self) -> bool:
        """Return True while a download is active, paused, waiting on live, or queued."""
        with self._lock:
            if self._active_id is not None or self._paused_job_id is not None:
                return True
            return any(j.status in ACTIVE_OR_QUEUED_STATUSES for j in self._jobs.values())

    def has_matching_active_or_queued(self, job: DownloadJob) -> bool:
        """Return True if an active, paused, waiting, or queued job has the exact same configuration."""
        target_sig = job_config_signature(job)
        with self._lock:
            return any(
                existing.status in ACTIVE_OR_QUEUED_STATUSES
                and job_config_signature(existing) == target_sig
                for existing in self._jobs.values()
            )

    def _stop_live_watcher(self, job_id: str) -> None:
        ev = self._live_stop_events.pop(job_id, None)
        if ev is not None:
            ev.set()

    def _start_live_watcher(self, job: DownloadJob) -> None:
        stop_ev = threading.Event()
        with self._lock:
            prev = self._live_stop_events.pop(job.job_id, None)
            if prev is not None:
                prev.set()
            self._live_stop_events[job.job_id] = stop_ev

        def _watch() -> None:
            while True:
                interval = max(0.01, float(self.live_poll_interval_s))
                if stop_ev.wait(timeout=interval):
                    return
                with self._lock:
                    if (
                        self._stopping
                        or job.job_id in self._cancelled_ids
                        or job.status != JobStatus.WAITING_LIVE
                    ):
                        self._live_stop_events.pop(job.job_id, None)
                        return
                try:
                    status = self.engine.probe_live_status(job.url, use_cookies=job.force_cookies)
                except Exception:
                    status = None
                if status in ("post_live", "was_live", "not_live"):
                    notify = False
                    with self._cond:
                        if (
                            not self._stopping
                            and job.job_id not in self._cancelled_ids
                            and job.status == JobStatus.WAITING_LIVE
                        ):
                            self._live_stop_events.pop(job.job_id, None)
                            job.live_status = status
                            job.wait_for_live_end = False
                            job.status = JobStatus.QUEUED
                            job.progress = DownloadProgress()
                            self._queue.put_raw(job)
                            self._cond.notify_all()
                            notify = True
                    if notify:
                        self.on_log(f"[live] Stream finished — queued: {job.title}")
                        self.on_job_updated(job)
                    return

        threading.Thread(target=_watch, name=f"live-wait-{job.job_id}", daemon=True).start()

    def enqueue(self, job: DownloadJob, has_separate_audio: bool = True) -> None:
        job.has_separate_audio = has_separate_audio
        if job.wait_for_live_end and job.live_status in ("is_live", "is_upcoming"):
            with self._lock:
                job.status = JobStatus.WAITING_LIVE
                job.progress = DownloadProgress(
                    stage="Waiting",
                    detail=t("queue.waiting_live"),
                    detail_key="queue.waiting_live",
                )
                self._jobs[job.job_id] = job
            self._start_live_watcher(job)
            self.on_job_updated(job)
            return
        with self._lock:
            self._jobs[job.job_id] = job
        self._queue.put(job)
        self.on_job_updated(job)

    def pause_job(self, job_id: str) -> bool:
        """Pause the actively downloading job while keeping .part files and holding queued items."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or self._active_id != job_id:
                return False
            if job.status not in (JobStatus.DOWNLOADING, JobStatus.MERGING):
                return False
            self._paused_job_id = job_id
            self._soft_interrupt_mode[job_id] = "pause"
            job.is_resuming = True
            job.status = JobStatus.PAUSED
            job.progress = DownloadProgress(
                percent=job.progress.percent,
                total_size=job.progress.total_size,
                stage="Paused",
                detail=t("queue.status.paused"),
                detail_key="queue.status.paused",
            )
        self.engine.soft_interrupt_active_download()
        self.on_job_updated(job)
        return True

    def resume_job(self, job_id: str) -> bool:
        """Resume a paused job from its preserved .part file."""
        with self._cond:
            job = self._jobs.get(job_id)
            if job is None or job.status != JobStatus.PAUSED:
                return False
            if self._paused_job_id == job_id:
                self._paused_job_id = None
            self._soft_interrupt_mode.pop(job_id, None)
            self._cancelled_ids.discard(job_id)
            job.is_resuming = True
            job.status = JobStatus.QUEUED
            job.progress = DownloadProgress(
                percent=job.progress.percent,
                total_size=job.progress.total_size,
                stage="Queued",
                detail="",
            )
            self._queue.remove_job_raw(job_id)
            self._queue.put_front_raw(job)
            self._cond.notify_all()
        self.on_job_updated(job)
        return True

    def prioritize_job(self, job_id: str) -> bool:
        """Start a queued job immediately, softly pausing any active job without deleting .part files."""
        demoted_paused: DownloadJob | None = None
        should_soft_interrupt = False
        with self._cond:
            job = self._jobs.get(job_id)
            if job is None or job.status != JobStatus.QUEUED:
                return False
            self._queue.remove_job_raw(job_id)
            if self._paused_job_id is not None:
                paused_id = self._paused_job_id
                self._paused_job_id = None
                self._soft_interrupt_mode.pop(paused_id, None)
                paused_job = self._jobs.get(paused_id)
                if paused_job is not None and paused_job.status == JobStatus.PAUSED:
                    paused_job.is_resuming = True
                    paused_job.status = JobStatus.QUEUED
                    paused_job.progress = DownloadProgress(
                        percent=paused_job.progress.percent,
                        total_size=paused_job.progress.total_size,
                        stage="Queued",
                        detail="",
                    )
                    self._queue.remove_job_raw(paused_id)
                    self._queue.put_front_raw(paused_job)
                    demoted_paused = paused_job
                self._queue.put_front_raw(job)
                self._cond.notify_all()
            elif self._active_id is not None and self._active_id != job_id:
                active_id = self._active_id
                active_job = self._jobs.get(active_id)
                if active_job is not None:
                    active_job.is_resuming = True
                self._soft_interrupt_mode[active_id] = "preempt"
                self._preempt_target_id = job_id
                self._queue.put_front_raw(job)
                should_soft_interrupt = True
            else:
                self._queue.put_front_raw(job)
                self._cond.notify_all()
        if should_soft_interrupt:
            self.engine.soft_interrupt_active_download()
        if demoted_paused is not None:
            self.on_job_updated(demoted_paused)
        self.on_job_updated(job)
        return True

    def cancel_current(self) -> None:
        with self._lock:
            active = self._active_id
        if active:
            self.cancel_job(active)

    def cancel_job(self, job_id: str) -> None:
        was_paused = False
        is_active = False
        with self._cond:
            job = self._jobs.get(job_id)
            if job is None or job.status in (JobStatus.COMPLETED, JobStatus.CANCELLED, JobStatus.FAILED):
                return
            self._stop_live_watcher(job_id)
            self._cancelled_ids.add(job_id)
            self._soft_interrupt_mode.pop(job_id, None)
            self._queue.remove_job_raw(job_id)
            is_active = self._active_id == job_id
            was_paused = job.status == JobStatus.PAUSED or self._paused_job_id == job_id
            job.status = JobStatus.CANCELLED
            job.is_resuming = False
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
            if self._paused_job_id == job_id:
                self._paused_job_id = None
            self._cond.notify_all()
        if is_active:
            self.engine.cancel_active_download()
        if was_paused:
            cleanup_staging_dir(get_job_staging_dir(job_id))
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
            self._soft_interrupt_mode.pop(job_id, None)
            job.status = JobStatus.QUEUED
            job.is_resuming = False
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
        """Cancel and remove all queued/waiting jobs without stopping the active download."""
        with self._lock:
            ids = [
                i for i, j in self._jobs.items()
                if j.status in (JobStatus.QUEUED, JobStatus.WAITING_LIVE) and i != self._active_id
            ]
            for i in ids:
                self._stop_live_watcher(i)
                self._cancelled_ids.add(i)
                self._queue.remove_job_raw(i)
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
        """Remove all non-active jobs (completed, cancelled, failed, pending, waiting, paused)."""
        paused_cleanups: list[str] = []
        with self._cond:
            ids = [i for i in self._jobs if i != self._active_id]
            for i in ids:
                self._stop_live_watcher(i)
                self._queue.remove_job_raw(i)
                job = self._jobs.pop(i)
                if job.status in (JobStatus.QUEUED, JobStatus.WAITING_LIVE, JobStatus.PAUSED):
                    self._cancelled_ids.add(i)
                    if job.status == JobStatus.PAUSED or self._paused_job_id == i:
                        paused_cleanups.append(i)
                        if self._paused_job_id == i:
                            self._paused_job_id = None
                    job.status = JobStatus.CANCELLED
                    job.is_resuming = False
                    job.error_key = "err.cancelled_by_user"
                    job.error_kwargs = {}
                    job.progress = DownloadProgress(
                        stage="Cancelled",
                        detail=t("err.cancelled_by_user"),
                        detail_key="err.cancelled_by_user",
                    )
            self._cond.notify_all()
        for jid in paused_cleanups:
            cleanup_staging_dir(get_job_staging_dir(jid))
        return ids

    def cancel_all(self) -> list[str]:
        """Cancel all active (downloading/merging), paused, waiting, and queued jobs."""
        cancelled_jobs: list[DownloadJob] = []
        active_job: DownloadJob | None = None
        paused_cleanups: list[str] = []
        with self._cond:
            active_id = self._active_id
            for jid, job in self._jobs.items():
                if jid == active_id or job.status in (JobStatus.DOWNLOADING, JobStatus.MERGING):
                    self._cancelled_ids.add(jid)
                    self._soft_interrupt_mode.pop(jid, None)
                    job.status = JobStatus.CANCELLED
                    job.is_resuming = False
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
                elif job.status in (JobStatus.QUEUED, JobStatus.WAITING_LIVE, JobStatus.PAUSED):
                    self._stop_live_watcher(jid)
                    self._cancelled_ids.add(jid)
                    self._soft_interrupt_mode.pop(jid, None)
                    self._queue.remove_job_raw(jid)
                    if job.status == JobStatus.PAUSED or self._paused_job_id == jid:
                        paused_cleanups.append(jid)
                        if self._paused_job_id == jid:
                            self._paused_job_id = None
                    job.status = JobStatus.CANCELLED
                    job.is_resuming = False
                    job.error_key = "err.cancelled_by_user"
                    job.error_kwargs = {}
                    job.progress = DownloadProgress(
                        percent=job.progress.percent,
                        stage="Cancelled",
                        detail=t("err.cancelled_by_user"),
                        detail_key="err.cancelled_by_user",
                    )
                    cancelled_jobs.append(job)
            self._preempt_target_id = None
            self._cond.notify_all()

        cancelled_ids = [j.job_id for j in cancelled_jobs]
        if active_job is not None:
            self.engine.cancel_active_download()
            cancelled_ids.insert(0, active_job.job_id)
            self.on_job_updated(active_job)

        for jid in paused_cleanups:
            cleanup_staging_dir(get_job_staging_dir(jid))
        for job in cancelled_jobs:
            self.on_job_updated(job)
        return cancelled_ids

    def shutdown(self) -> None:
        with self._cond:
            self._stopping = True
            for ev in list(self._live_stop_events.values()):
                ev.set()
            self._live_stop_events.clear()
            for job in self._jobs.values():
                if job.status in ACTIVE_OR_QUEUED_STATUSES:
                    self._cancelled_ids.add(job.job_id)
                    job.status = JobStatus.CANCELLED
                    job.error_key = "err.cancelled_by_user"
                    job.error_kwargs = {}
            self._active_id = None
            self._paused_job_id = None
            self._preempt_target_id = None
            self._queue.put_raw(None)
            self._cond.notify_all()
        self.engine.cancel_active_download()
        if self._worker.is_alive() and threading.current_thread() is not self._worker:
            self._worker.join(timeout=2.0)

    def _run(self) -> None:
        while True:
            with self._cond:
                while not self._stopping and (self._paused_job_id is not None or not self._queue):
                    self._cond.wait()
                if self._stopping:
                    return
                job = self._queue.popleft_raw()
                if job is None or self._stopping:
                    return
                if job.job_id in self._cancelled_ids or job.status == JobStatus.CANCELLED:
                    continue
                self._active_id = job.job_id
                self._soft_interrupt_mode.pop(job.job_id, None)
                job.status = JobStatus.DOWNLOADING
            self.on_job_updated(job)

            def is_cancelled(jid: str = job.job_id) -> bool:
                with self._lock:
                    return self._stopping or jid in self._cancelled_ids

            def is_soft_interrupted(jid: str = job.job_id) -> bool:
                with self._lock:
                    return jid in self._soft_interrupt_mode

            def on_progress(p: DownloadProgress, job=job, _ic=is_cancelled, _is=is_soft_interrupted) -> None:
                if _ic() or _is():
                    return
                job.progress = p
                job.status = JobStatus.MERGING if p.stage == "Merging" else JobStatus.DOWNLOADING
                self.on_job_updated(job)

            self._localize_job_title_if_needed(job, is_cancelled=is_cancelled)

            if is_cancelled():
                status, msg = JobStatus.CANCELLED, t("err.cancelled_by_user")
            elif is_soft_interrupted():
                status, msg = JobStatus.PAUSED, ""
            else:
                self.on_log(format_task_separator(job.job_id, job.title))
                try:
                    status, msg = self.engine.run_download(
                        job,
                        on_progress,
                        self.on_log,
                        job.has_separate_audio,
                        on_auth_required=self.on_auth_required,
                        is_cancelled=is_cancelled,
                        is_soft_interrupted=is_soft_interrupted,
                    )
                except EngineError as e:
                    job.error_key = e.translated.reason_key
                    job.error_kwargs = dict(e.translated.reason_kwargs)
                    job.raw_error_log = e.translated.raw_log
                    status, msg = JobStatus.FAILED, str(e)
                except Exception as e:  # noqa: BLE001
                    status, msg = JobStatus.FAILED, str(e)

            with self._cond:
                cancelled_now = self._stopping or job.job_id in self._cancelled_ids
                soft_mode = self._soft_interrupt_mode.pop(job.job_id, None)
                if cancelled_now:
                    status, msg = JobStatus.CANCELLED, t("err.cancelled_by_user")
                    job.status = status
                    job.is_resuming = False
                    job.error_message = ""
                    job.error_key = job.error_key or "err.cancelled_by_user"
                    job.progress = DownloadProgress(
                        percent=job.progress.percent,
                        stage=status.value,
                        detail=msg,
                        detail_key="err.cancelled_by_user",
                    )
                    if self._active_id == job.job_id:
                        self._active_id = None
                    self._cond.notify_all()
                elif soft_mode == "pause" or (status == JobStatus.PAUSED and self._paused_job_id == job.job_id):
                    job.status = JobStatus.PAUSED
                    job.is_resuming = True
                    job.error_message = ""
                    job.progress = DownloadProgress(
                        percent=job.progress.percent,
                        total_size=job.progress.total_size,
                        stage="Paused",
                        detail=t("queue.status.paused"),
                        detail_key="queue.status.paused",
                    )
                    if self._active_id == job.job_id:
                        self._active_id = None
                    self._paused_job_id = job.job_id
                elif soft_mode == "preempt":
                    target_id = self._preempt_target_id
                    self._preempt_target_id = None
                    job.status = JobStatus.QUEUED
                    job.is_resuming = True
                    job.error_message = ""
                    job.progress = DownloadProgress(
                        percent=job.progress.percent,
                        total_size=job.progress.total_size,
                        stage="Queued",
                        detail="",
                    )
                    self._queue.insert_after_raw(job, target_id)
                    if self._active_id == job.job_id:
                        self._active_id = None
                    self._cond.notify_all()
                else:
                    job.status = status
                    job.error_message = msg if status == JobStatus.FAILED else ""
                    if status == JobStatus.COMPLETED:
                        job.is_resuming = False
                        job.progress = DownloadProgress(percent=100.0, stage="Completed", detail=job.output_path)
                    elif status == JobStatus.CANCELLED:
                        job.is_resuming = False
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
                    if self._active_id == job.job_id:
                        self._active_id = None
                    self._cond.notify_all()
            self.on_job_updated(job)
