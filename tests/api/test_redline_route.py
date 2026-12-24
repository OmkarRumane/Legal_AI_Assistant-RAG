import json
import uuid
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from apps.api.api.v1.routes import redlines
from apps.api.main import app
from apps.api.models.redline import RedlineStats


@pytest.fixture(autouse=True)
def reviewed_document(tmp_path, monkeypatch):
    """Every test gets a stored document with a saved review."""
    from datetime import datetime, timezone

    from apps.api.db import metadata_store
    from apps.api.db.metadata_store import save_analysis, save_document
    from apps.api.models.analysis import ContractAnalysis

    monkeypatch.setattr(metadata_store, "PROCESSED_DIR", str(tmp_path))
    doc_id = str(uuid.uuid4())
    save_document(doc_id, {"filename": "a.pdf"}, "text")
    review = ContractAnalysis(
        document_id=doc_id,
        generated_at=datetime.now(timezone.utc),
        clause_count=1,
        risks=[],
        obligations=[],
        compliance=[],
    )
    save_analysis(doc_id, review.model_dump_json())
    return doc_id, review


def client_with(service) -> TestClient:
    app.dependency_overrides[redlines.redline_service] = lambda: service
    return TestClient(app)


def teardown_function():
    app.dependency_overrides.clear()


def test_returns_docx_with_stats_header(reviewed_document):
    doc_id, review = reviewed_document
    service = MagicMock()
    service.build.return_value = (
        b"PK-docx-bytes",
        "Master Services Agreement_redline.docx",
        RedlineStats(edits_applied=3, clauses_added=1, not_placed=0, skipped=[], errors=[]),
    )
    response = client_with(service).post(f"/api/v1/redlines/documents/{doc_id}")

    assert response.status_code == 200
    assert response.content == b"PK-docx-bytes"
    assert response.headers["x-review-generated-at"] == review.generated_at.isoformat()
    assert response.headers["content-type"].startswith(redlines.DOCX_MEDIA_TYPE)
    assert "Master%20Services%20Agreement_redline.docx" in response.headers["content-disposition"]
    assert json.loads(response.headers["x-redline-stats"])["edits_applied"] == 3


def test_not_reviewed_is_409_and_unknown_is_404():
    from apps.api.db.metadata_store import save_document

    unreviewed = str(uuid.uuid4())
    save_document(unreviewed, {"filename": "b.pdf"}, "text")
    service = MagicMock()
    response = client_with(service).post(f"/api/v1/redlines/documents/{unreviewed}")
    assert response.status_code == 409
    assert "Run the contract review first" in response.json()["detail"]

    unknown = client_with(service).post(f"/api/v1/redlines/documents/{uuid.uuid4()}")
    assert unknown.status_code == 404
    service.build.assert_not_called()


def test_missing_key_is_503(monkeypatch, reviewed_document):
    def no_key(api_key=None):
        raise RuntimeError("GROQ_API_KEY is not set.")

    monkeypatch.setattr(redlines, "get_redline_service", no_key)
    response = TestClient(app).post(f"/api/v1/redlines/documents/{uuid.uuid4()}")
    assert response.status_code == 503


def test_stats_header_is_capped(reviewed_document):
    doc_id, _ = reviewed_document
    service = MagicMock()
    service.build.return_value = (
        b"PK",
        "x_redline.docx",
        RedlineStats(
            edits_applied=0,
            clauses_added=0,
            not_placed=0,
            skipped=[f"C{i}: " + "x" * 500 for i in range(100)],
            errors=[],
        ),
    )
    response = client_with(service).post(f"/api/v1/redlines/documents/{doc_id}")
    stats = json.loads(response.headers["x-redline-stats"])
    assert stats["skipped_total"] == 100
    assert len(stats["skipped"]) == redlines.MAX_HEADER_NOTES
    assert len(response.headers["x-redline-stats"]) < 4000
