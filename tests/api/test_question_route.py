import uuid
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from apps.api.api.v1.routes import queries
from apps.api.db.metadata_store import DocumentNotFoundError
from apps.api.main import app
from apps.api.models.question import ContractAnswer


def client_with(service) -> TestClient:
    app.dependency_overrides[queries.question_service] = lambda: service
    return TestClient(app)


def teardown_function():
    app.dependency_overrides.clear()


def test_answer_is_returned():
    service = MagicMock()
    service.ask.return_value = ContractAnswer(question="q?", answer="Two years.", status="answered")
    doc_id = str(uuid.uuid4())
    response = client_with(service).post(
        f"/api/v1/analysis/documents/{doc_id}/questions", json={"question": "How long?"}
    )
    assert response.status_code == 200 and response.json()["status"] == "answered"
    service.ask.assert_called_once_with(doc_id, "How long?")


def test_validation_unknown_document_and_missing_key(monkeypatch):
    service = MagicMock()
    url = f"/api/v1/analysis/documents/{uuid.uuid4()}/questions"
    assert client_with(service).post(url, json={"question": "?"}).status_code == 422
    assert client_with(service).post(url, json={"question": "x" * 1001}).status_code == 422

    service.ask.side_effect = DocumentNotFoundError("nope")
    assert client_with(service).post(url, json={"question": "How long?"}).status_code == 404

    app.dependency_overrides.clear()

    def no_key(api_key=None):
        raise RuntimeError("GROQ_API_KEY is not set.")

    monkeypatch.setattr(queries, "get_question_service", no_key)
    assert TestClient(app).post(url, json={"question": "How long?"}).status_code == 503


def test_legacy_routes_are_gone():
    client = TestClient(app)
    assert client.post("/api/v1/analysis/", json={"query": "x"}).status_code in (404, 405)
    assert client.post("/api/v1/reports/generate", json={"query": "x"}).status_code == 404


def test_ai_failure_is_a_502_with_a_short_message():
    service = MagicMock()
    service.ask.side_effect = TimeoutError("connect timeout to api.groq.com /secret/path")
    response = client_with(service).post(
        f"/api/v1/analysis/documents/{uuid.uuid4()}/questions", json={"question": "How long?"}
    )
    assert response.status_code == 502
    assert response.json()["detail"] == (
        "The AI service could not answer right now (TimeoutError). Try again."
    )
