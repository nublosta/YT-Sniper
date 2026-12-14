from __future__ import annotations

import queue
import threading
from typing import Callable

from .engine import YTDLPEngine
from .models import DownloadJob, DownloadProgress, JobStatus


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
        self._lock = threading.Lock()
        self._active_id: str | None = None
        self._stopping = False
        self._worker = threading.Thread(target=self._run, name="download-worker", daemon=True)
        self._worker.start()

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
            is_active = self._active_id == job_id
        if job is None or job.status in (JobStatus.COMPLETED, JobStatus.CANCELLED, JobStatus.FAILED):
            return
        if is_active:
            self.engine.cancel_active_download()
        else:
            job.status = JobStatus.CANCELLED
            job.progress = DownloadProgress(stage="Cancelled")
            self.on_job_updated(job)

    def clear_finished(self) -> list[str]:
        done = (JobStatus.COMPLETED, JobStatus.CANCELLED, JobStatus.FAILED)
        with self._lock:
            ids = [i for i, j in self._jobs.items() if j.status in done]
            for i in ids:
                del self._jobs[i]
        return ids

    def shutdown(self) -> None:
        self._stopping = True
        self.engine.cancel_active_download()
        self._queue.put(None)

    def _run(self) -> None:
        while True:
            job = self._queue.get()
            if job is None or self._stopping:
                return
            if job.status == JobStatus.CANCELLED:
                continue
            with self._lock:
                self._active_id = job.job_id
            job.status = JobStatus.DOWNLOADING
            self.on_job_updated(job)

            def on_progress(p: DownloadProgress, job=job) -> None:
                job.progress = p
                job.status = JobStatus.MERGING if p.stage == "Merging" else JobStatus.DOWNLOADING
                self.on_job_updated(job)

            try:
                status, msg = self.engine.run_download(
                    job,
                    on_progress,
                    self.on_log,
                    job.has_separate_audio,
                    on_auth_required=self.on_auth_required,
                )
            except Exception as e:  # noqa: BLE001
                status, msg = JobStatus.FAILED, str(e)

            job.status = status
            job.error_message = msg if status == JobStatus.FAILED else ""
            if status == JobStatus.COMPLETED:
                job.progress = DownloadProgress(percent=100.0, stage="Completed", detail=job.output_path)
            else:
                job.progress = DownloadProgress(percent=job.progress.percent, stage=status.value, detail=msg)
            with self._lock:
                self._active_id = None
            self.on_job_updated(job)
