import threading
import time
import uuid
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from apps.api.api.v1.routes import jobs as job_routes
from apps.api.api.v1.routes import queries, redlines
from apps.api.db import metadata_store
from apps.api.db.metadata_store import save_analysis, save_document
from apps.api.main import app
from apps.api.models.analysis import ContractAnalysis
from apps.api.services.jobs import JobManager, get_job_manager


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(metadata_store, "PROCESSED_DIR", str(tmp_path / "processed"))
    monkeypatch.setattr(metadata_store, "UPLOAD_DIR", str(tmp_path / "uploads"))
    jobs = JobManager(max_workers=1)
    review, redline = MagicMock(), MagicMock()
    app.dependency_overrides[get_job_manager] = lambda: jobs
    app.dependency_overrides[queries.contract_review_service] = lambda: review
    app.dependency_overrides[redlines.redline_service] = lambda: redline
    yield TestClient(app), jobs, review, redline
    app.dependency_overrides.clear()
    jobs.shutdown()


def analysis(doc_id: str) -> ContractAnalysis:
    return ContractAnalysis(
        document_id=doc_id,
        generated_at=datetime.now(timezone.utc),
        clause_count=4,
        risks=[],
        obligations=[],
        compliance=[],
    )


def poll(client, job_id, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        body = client.get(f"/api/v1/jobs/{job_id}").json()
        if body["status"] in ("done", "failed"):
            return body
        time.sleep(0.01)
    raise AssertionError("job did not finish")


def test_review_job_runs_and_result_can_be_fetched(env):
    client, _, review, _ = env
    doc_id = str(uuid.uuid4())
    save_document(doc_id, {"filename": "a.pdf"}, "1. Fees\nPay.")

    def run(document_id, progress):
        progress("Split the contract into clauses", 0.5)
        save_analysis(document_id, analysis(document_id).model_dump_json())

    review.review_document.side_effect = run

    started = client.post(f"/api/v1/analysis/documents/{doc_id}/jobs")
    assert started.status_code == 202 and started.json()["kind"] == "review"

    job = poll(client, started.json()["job_id"])
    assert job["status"] == "done" and job["steps_done"] == ["Split the contract into clauses"]
    result = client.get(f"/api/v1/analysis/documents/{doc_id}")
    assert result.status_code == 200 and result.json()["clause_count"] == 4


def test_review_job_for_unknown_document_is_404_and_no_job_starts(env):
    client, jobs, review, _ = env
    response = client.post(f"/api/v1/analysis/documents/{uuid.uuid4()}/jobs")
    assert response.status_code == 404
    review.review_document.assert_not_called()


def test_latest_review_404_before_any_review(env):
    client, *_ = env
    doc_id = str(uuid.uuid4())
    save_document(doc_id, {"filename": "a.pdf"}, "text")
    assert client.get(f"/api/v1/analysis/documents/{doc_id}").status_code == 404


def test_failed_job_reports_the_error(env):
    client, _, review, _ = env
    doc_id = str(uuid.uuid4())
    save_document(doc_id, {"filename": "a.pdf"}, "text")
    review.review_document.side_effect = RuntimeError("Groq rate limit")

    job = poll(client, client.post(f"/api/v1/analysis/documents/{doc_id}/jobs").json()["job_id"])
    assert job["status"] == "failed"
    assert job["error"] == "RuntimeError: the step failed. Details are in the API log."


def test_redline_job_needs_a_review_first_then_file_can_be_downloaded(env):
    client, _, _, redline = env
    doc_id = str(uuid.uuid4())
    save_document(doc_id, {"filename": "a.pdf"}, "text")

    assert client.post(f"/api/v1/redlines/documents/{doc_id}/jobs").status_code == 409
    assert client.get(f"/api/v1/redlines/documents/{doc_id}").status_code == 404

    review = analysis(doc_id)
    save_analysis(doc_id, review.model_dump_json())
    seen = {}

    def build(document_id, progress, expected_review_at):
        from apps.api.db.metadata_store import save_redline
        from apps.api.models.redline import RedlineDownload, RedlineStats

        seen["expected"] = expected_review_at
        stats = RedlineStats(edits_applied=2, clauses_added=0, not_placed=0)
        info = RedlineDownload(
            filename="a_redline.docx", stats=stats, review_generated_at=review.generated_at
        )
        save_redline(document_id, b"PK-docx", info.model_dump(mode="json"))

    redline.build.side_effect = build
    shown = review.generated_at.isoformat()
    started = client.post(
        f"/api/v1/redlines/documents/{doc_id}/jobs", params={"review_generated_at": shown}
    )
    assert started.status_code == 202
    assert poll(client, started.json()["job_id"])["status"] == "done"
    assert seen["expected"] == review.generated_at

    download = client.get(f"/api/v1/redlines/documents/{doc_id}")
    assert download.status_code == 200 and download.content == b"PK-docx"
    assert "a_redline.docx" in download.headers["content-disposition"]
    assert download.headers["x-review-generated-at"] == review.generated_at.isoformat()


def test_redline_for_an_outdated_review_is_refused(env):
    client, *_ = env
    doc_id = str(uuid.uuid4())
    save_document(doc_id, {"filename": "a.pdf"}, "text")
    save_analysis(doc_id, analysis(doc_id).model_dump_json())

    response = client.post(
        f"/api/v1/redlines/documents/{doc_id}/jobs",
        params={"review_generated_at": "2020-01-01T00:00:00+00:00"},
    )
    assert response.status_code == 409
    assert "reviewed again" in response.json()["detail"]


def test_redline_refused_while_a_review_is_running(env):
    import threading

    client, jobs, review, _ = env
    doc_id = str(uuid.uuid4())
    save_document(doc_id, {"filename": "a.pdf"}, "text")
    save_analysis(doc_id, analysis(doc_id).model_dump_json())
    release = threading.Event()
    review.review_document.side_effect = lambda d, p: release.wait(5)

    client.post(f"/api/v1/analysis/documents/{doc_id}/jobs")
    response = client.post(f"/api/v1/redlines/documents/{doc_id}/jobs")
    release.set()

    assert response.status_code == 409
    assert "still running" in response.json()["detail"]


def test_unknown_job_is_404(env):
    client, *_ = env
    assert client.get("/api/v1/jobs/nope").status_code == 404


def test_running_job_reports_the_rate_limit_wait(env, monkeypatch):
    client, jobs, _, _ = env
    monkeypatch.setattr(job_routes, "cooldown_remaining", lambda bucket: 41.2)
    release = threading.Event()
    job = jobs.submit("review", str(uuid.uuid4()), lambda progress: release.wait(5))
    try:
        while jobs.get(job.job_id).status != "running":
            time.sleep(0.01)
        assert client.get(f"/api/v1/jobs/{job.job_id}").json()["rate_limit_wait"] == 42
    finally:
        release.set()
    assert poll(client, job.job_id)["rate_limit_wait"] == 0


def test_public_mode_limits_jobs_per_key(monkeypatch):
    import threading

    import pytest

    from apps.api.services import jobs as job_module

    monkeypatch.setattr(job_module.settings, "public_mode", True)
    manager = job_module.JobManager()
    release = threading.Event()
    for doc in ("a", "b"):
        manager.submit("review", doc, lambda progress: release.wait(5), bucket="mine")
    with pytest.raises(job_module.TooManyJobsError):
        manager.submit("review", "c", lambda progress: None, bucket="mine")
    manager.submit("review", "c", lambda progress: None, bucket="other")
    release.set()
    manager.shutdown()
