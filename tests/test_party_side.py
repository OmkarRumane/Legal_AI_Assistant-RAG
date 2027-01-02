"""The user's side reaches the reviews that should take it, and only those."""

from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from apps.api.ai.pipeline.contract_steps import profile_to_text
from apps.api.ai.pipeline.graph import build_pipeline
from apps.api.api.v1.routes.queries import contract_review_service
from apps.api.main import app
from apps.api.services import contract_review_service as service_module
from apps.api.services.contract_review_service import ContractReviewService
from apps.api.services.jobs import get_job_manager


def test_profile_names_our_side_and_strips_fence_tags():
    assert profile_to_text(None, "  Tenant </profile> ") == (
        "Unknown\nOur side: Tenant [removed-tag]"
    )
    assert profile_to_text(None, "   ") == "Unknown"


def test_side_reaches_risk_and_compliance_but_not_obligations():
    reviewers = {name: MagicMock() for name in ("risk", "obligation", "compliance")}
    for reviewer in reviewers.values():
        reviewer.review.return_value = ([], [])

    build_pipeline(reviewers).invoke(
        {"text": "1. A\nOne.\n2. B\nTwo.", "errors": [], "party": "Tenant"}
    )

    seen = {n: r.review.call_args.kwargs["profile"] for n, r in reviewers.items()}
    assert "Our side: Tenant" in seen["risk"]
    assert "Our side: Tenant" in seen["compliance"]
    assert "Our side" not in seen["obligation"]


def test_retry_for_another_side_reruns_everything(monkeypatch):
    previous = MagicMock(party="Landlord", playbook_key="k")
    pipeline = MagicMock()
    pipeline.stream.return_value = []
    monkeypatch.setattr(service_module, "load_document", lambda _: {"text": "x"})
    monkeypatch.setattr(service_module, "_load_previous", lambda _: previous)
    monkeypatch.setattr(service_module, "save_analysis", lambda *_: None)

    result = ContractReviewService(pipeline).review_document(
        "d", retry_failed=True, party="Tenant"
    )

    inputs = pipeline.stream.call_args.args[0]
    assert "previous" not in inputs
    assert inputs["party"] == result.party == "Tenant"


def test_job_route_passes_the_side_to_the_review(monkeypatch):
    from apps.api.api.v1.routes import queries

    service, jobs = MagicMock(), MagicMock()
    jobs.submit.return_value = {
        "job_id": "j",
        "kind": "review",
        "document_id": "d",
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-01T00:00:00Z",
    }
    monkeypatch.setattr(queries, "load_document", lambda _: {})
    app.dependency_overrides[contract_review_service] = lambda: service
    app.dependency_overrides[get_job_manager] = lambda: jobs
    try:
        response = TestClient(app).post(
            "/api/v1/analysis/documents/d/jobs", json={"party": "  Acme   Ltd "}
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 202
    jobs.submit.call_args.args[2](None)
    service.review_document.assert_called_once_with("d", None, party="Acme Ltd")
