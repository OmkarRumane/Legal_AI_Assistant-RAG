import threading
import time

import pytest

from apps.api.services.jobs import JobManager


def wait_until_finished(manager: JobManager, job_id: str, timeout: float = 5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = manager.get(job_id)
        if job.status in ("done", "failed"):
            return job
        time.sleep(0.01)
    raise AssertionError("job did not finish")


@pytest.fixture
def manager():
    jm = JobManager(max_workers=2)
    yield jm
    jm.shutdown()


def test_job_reports_progress_and_finishes(manager):
    def work(progress):
        progress("Split the contract into clauses", 0.2)
        progress("Risk review", 0.6)
        progress("Late step reported lower", 0.1)  # progress never goes backwards

    job = manager.submit("review", "doc-1", work)
    assert job.status == "queued"

    done = wait_until_finished(manager, job.job_id)
    assert done.status == "done" and done.progress == 1.0 and done.step == "Finished"
    assert done.steps_done == [
        "Split the contract into clauses",
        "Risk review",
        "Late step reported lower",
    ]
    assert done.updated_at >= done.created_at


def test_failure_is_recorded_on_the_job(manager):
    def work(progress):
        progress("Split the contract into clauses", 0.2)
        raise RuntimeError("Groq rate limit")

    failed = wait_until_finished(manager, manager.submit("review", "doc-1", work).job_id)
    # unknown errors may carry paths or model output: only the type is shown
    assert (failed.status, failed.step) == ("failed", "Failed")
    assert failed.error == "RuntimeError: the step failed. Details are in the API log."
    assert failed.progress == 0.2


def test_our_own_error_messages_are_shown(manager):
    class Changed(Exception):
        user_facing = True

    def not_found(progress):
        raise LookupError("Document d not found")

    def changed(progress):
        raise Changed("The contract was reviewed again")

    assert wait_until_finished(manager, manager.submit("review", "a", not_found).job_id).error == (
        "Document d not found"
    )
    assert wait_until_finished(manager, manager.submit("review", "b", changed).job_id).error == (
        "The contract was reviewed again"
    )


def test_different_key_starts_a_new_job(manager):
    release = threading.Event()
    first = manager.submit("review", "doc-1", lambda p: release.wait(5), key="playbook-v1")
    second = manager.submit("review", "doc-1", lambda p: None, key="playbook-v2")
    assert second.job_id != first.job_id
    assert manager.active("review", "doc-1") is not None
    release.set()


def test_shutdown_cancels_queued_and_stops_running_jobs():
    jm = JobManager(max_workers=1)
    started, release = threading.Event(), threading.Event()

    def running(progress):
        started.set()
        release.wait(5)
        progress("next step", 0.5)  # raises: the API is shutting down

    first = jm.submit("review", "a", running)
    queued = jm.submit("review", "b", lambda p: None)
    started.wait(5)
    jm.shutdown()
    release.set()

    assert jm.get(queued.job_id).status == "failed"
    stopped = wait_until_finished(jm, first.job_id)
    assert stopped.status == "failed" and "shut down" in stopped.error
    late = jm.submit("review", "c", lambda p: None)
    assert (late.status, late.error) == ("failed", "The API is shutting down")


def test_same_document_and_kind_reuses_the_running_job(manager):
    release = threading.Event()

    def slow(progress):
        release.wait(5)

    first = manager.submit("review", "doc-1", slow)
    again = manager.submit("review", "doc-1", slow)
    other_kind = manager.submit("redline", "doc-1", lambda p: None)
    assert again.job_id == first.job_id
    assert other_kind.job_id != first.job_id

    release.set()
    wait_until_finished(manager, first.job_id)
    after = manager.submit("review", "doc-1", lambda p: None)
    assert after.job_id != first.job_id  # finished jobs are not reused


def test_old_finished_jobs_are_pruned():
    jm = JobManager(max_workers=1, max_jobs=3)
    ids = []
    for i in range(6):
        job = jm.submit("review", f"doc-{i}", lambda p: None)
        wait_until_finished(jm, job.job_id)
        ids.append(job.job_id)
    jm.shutdown()
    assert jm.get(ids[0]) is None
    assert jm.get(ids[-1]) is not None


def test_unknown_job(manager):
    assert manager.get("nope") is None


def test_failed_steps_are_recorded_separately():
    manager = JobManager(max_workers=1)

    def work(progress):
        progress("Risk review", 0.5, failed=True)
        progress("Compliance review", 0.9)

    job = manager.submit("review", "doc", work)
    manager._pool.shutdown(wait=True)

    done = manager.get(job.job_id)
    assert done.steps_done == ["Risk review", "Compliance review"]
    assert done.steps_failed == ["Risk review"]
