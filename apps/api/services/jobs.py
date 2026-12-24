"""Background jobs (contract review, redline drafting) in an in-process thread pool.

In memory: API restart loses running jobs; finished results are already on disk.
Multi-worker deployment needs a shared queue (e.g. Redis/RQ).
Shutdown: queued jobs cancelled, running jobs stop at next progress update; both marked failed.
An LLM call already in flight has to return first.
"""

import threading
import uuid
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from functools import lru_cache
from typing import Callable, Literal, Optional

from loguru import logger
from pydantic import BaseModel, Field

from apps.api.core.config import settings

JobKind = Literal["review", "redline"]
JobStatus = Literal["queued", "running", "done", "failed"]
ProgressFn = Callable[..., None]  # (step just finished, fraction 0..1, failed=False)

MAX_JOBS_KEPT = 200
MAX_WORKERS = 16  # jobs mostly wait on Groq
MAX_PUBLIC_JOBS_PER_KEY = 2  # one user's waiting jobs must not fill the pool

# Other errors are reported by type only: messages may contain file paths or model output.
SAFE_ERROR_TYPES: tuple[type[Exception], ...] = (LookupError,)


class JobCancelledError(Exception):
    pass


def public_error(exc: Exception) -> str:
    safe = isinstance(exc, (JobCancelledError, *SAFE_ERROR_TYPES)) or getattr(
        exc, "user_facing", False
    )
    if safe and str(exc).strip():
        return str(exc).strip()[:300]
    return f"{type(exc).__name__}: the step failed. Details are in the API log."


class TooManyJobsError(Exception):
    pass


class Job(BaseModel):
    job_id: str
    kind: JobKind
    document_id: str
    key: str = Field("", description="Inputs fingerprint; a running job is reused only if equal")
    bucket: str = Field("", exclude=True, description="Rate-limit bucket of the key used")
    status: JobStatus = "queued"
    progress: float = Field(0.0, ge=0.0, le=1.0)
    step: str = "Waiting to start"
    steps_done: list[str] = Field(default_factory=list)
    steps_failed: list[int] = Field(default_factory=list, description="Indexes into steps_done")
    error: Optional[str] = None
    rate_limit_wait: int = Field(0, description="Seconds left in a rate-limit pause")
    created_at: datetime
    updated_at: datetime


def _now() -> datetime:
    return datetime.now(timezone.utc)


class JobManager:
    def __init__(self, max_workers: int = MAX_WORKERS, max_jobs: int = MAX_JOBS_KEPT):
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="job")
        self._jobs: OrderedDict[str, Job] = OrderedDict()
        self._lock = threading.Lock()
        self._max_jobs = max_jobs
        self._cancelled = threading.Event()

    def get(self, job_id: str) -> Optional[Job]:
        with self._lock:
            return self._jobs.get(job_id)

    def _update(self, job_id: str, **changes) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                self._jobs[job_id] = job.model_copy(update={**changes, "updated_at": _now()})

    def _prune(self) -> None:
        """Caller holds the lock."""
        finished = [jid for jid, j in self._jobs.items() if j.status in ("done", "failed")]
        while len(self._jobs) > self._max_jobs and finished:
            self._jobs.pop(finished.pop(0), None)

    def active(self, kind: JobKind, document_id: str) -> Optional[Job]:
        with self._lock:
            return next(
                (
                    job
                    for job in self._jobs.values()
                    if job.kind == kind
                    and job.document_id == document_id
                    and job.status in ("queued", "running")
                ),
                None,
            )

    def submit(
        self,
        kind: JobKind,
        document_id: str,
        work: Callable[[ProgressFn], None],
        key: str = "",
        bucket: str = "",
    ) -> Job:
        """Same kind + document + key already queued/running -> returns that job, starts nothing."""
        with self._lock:
            for job in self._jobs.values():
                if (
                    job.kind == kind
                    and job.document_id == document_id
                    and job.key == key
                    and job.status in ("queued", "running")
                ):
                    return job
            if settings.public_mode and bucket:
                active = sum(
                    j.bucket == bucket and j.status in ("queued", "running")
                    for j in self._jobs.values()
                )
                if active >= MAX_PUBLIC_JOBS_PER_KEY:
                    raise TooManyJobsError(
                        "You already have reviews running. Wait for one to finish."
                    )
            now = _now()
            job = Job(
                job_id=str(uuid.uuid4()),
                kind=kind,
                document_id=document_id,
                key=key,
                bucket=bucket,
                created_at=now,
                updated_at=now,
            )
            self._jobs[job.job_id] = job
            self._prune()
        try:
            self._pool.submit(self._run, job.job_id, work)
        except RuntimeError:  # pool already shut down
            self._update(
                job.job_id, status="failed", step="Failed", error="The API is shutting down"
            )
            return self.get(job.job_id) or job
        return job

    def _run(self, job_id: str, work: Callable[[ProgressFn], None]) -> None:
        if self._cancelled.is_set():
            self._update(job_id, status="failed", step="Failed", error="The API was shut down")
            return
        self._update(job_id, status="running", step="Starting")

        def progress(step: str, fraction: float, failed: bool = False) -> None:
            if self._cancelled.is_set():
                raise JobCancelledError("The API was shut down before this job finished")
            with self._lock:
                job = self._jobs.get(job_id)
                if job is None:
                    return
                self._jobs[job_id] = job.model_copy(
                    update={
                        "step": step,
                        "progress": max(job.progress, min(max(fraction, 0.0), 1.0)),
                        "steps_done": [*job.steps_done, step],
                        "steps_failed": [
                            *job.steps_failed,
                            *([len(job.steps_done)] if failed else []),
                        ],
                        "updated_at": _now(),
                    }
                )

        try:
            work(progress)
        except Exception as exc:
            logger.exception(f"job {job_id} failed")
            self._update(job_id, status="failed", error=public_error(exc), step="Failed")
            return
        self._update(job_id, status="done", progress=1.0, step="Finished")

    def shutdown(self) -> None:
        self._cancelled.set()
        self._pool.shutdown(wait=False, cancel_futures=True)
        with self._lock:  # cancelled futures never run
            for job_id, job in list(self._jobs.items()):
                if job.status == "queued":
                    self._jobs[job_id] = job.model_copy(
                        update={
                            "status": "failed",
                            "step": "Failed",
                            "error": "The API was shut down",
                            "updated_at": _now(),
                        }
                    )


@lru_cache(maxsize=1)
def get_job_manager() -> JobManager:
    return JobManager()
