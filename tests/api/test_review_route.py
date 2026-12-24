import uuid
from datetime import datetime, timezone
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from apps.api.api.v1.routes import queries
from apps.api.api.v1.routes.queries import contract_review_service
from apps.api.db.metadata_store import DocumentNotFoundError
from apps.api.main import app
from apps.api.models.analysis import ContractAnalysis


def client_with(service) -> TestClient:
    app.dependency_overrides[contract_review_service] = lambda: service
    return TestClient(app)


def teardown_function():
    app.dependency_overrides.clear()


def test_review_returns_structured_analysis():
    doc_id = str(uuid.uuid4())
    service = MagicMock()
    service.review_document.return_value = ContractAnalysis(
        document_id=doc_id,
        filename="msa.pdf",
        generated_at=datetime.now(timezone.utc),
        clause_count=12,
        risks=[],
        obligations=[],
        compliance=[],
    )

    response = client_with(service).post(f"/api/v1/analysis/documents/{doc_id}")

    assert response.status_code == 200
    body = response.json()
    assert body["clause_count"] == 12
    assert body["filename"] == "msa.pdf"
    service.review_document.assert_called_once_with(doc_id)


def test_unknown_document_returns_404():
    service = MagicMock()
    service.review_document.side_effect = DocumentNotFoundError("Document x not found")

    response = client_with(service).post(f"/api/v1/analysis/documents/{uuid.uuid4()}")

    assert response.status_code == 404


def test_missing_api_key_returns_503(monkeypatch):
    def no_key(api_key=None):
        raise RuntimeError("GROQ_API_KEY is not set. Add it to .env (see .env.example).")

    monkeypatch.setattr(queries, "get_contract_review_service", no_key)

    response = TestClient(app).post(f"/api/v1/analysis/documents/{uuid.uuid4()}")

    assert response.status_code == 503
    assert "GROQ_API_KEY" in response.json()["detail"]
