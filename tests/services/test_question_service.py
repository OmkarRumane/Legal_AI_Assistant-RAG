import uuid
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from apps.api.db import metadata_store
from apps.api.db.metadata_store import (
    DocumentNotFoundError,
    save_analysis,
    save_document,
)
from apps.api.models.analysis import ContractAnalysis, ContractProfile
from apps.api.services.question_service import QuestionService


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setattr(metadata_store, "PROCESSED_DIR", str(tmp_path))


def test_uses_clauses_and_review_profile_when_available():
    doc_id = str(uuid.uuid4())
    save_document(doc_id, {"filename": "a.pdf"}, "1. Term\nTwo years.\n2. Fees\nMonthly.")
    answerer = MagicMock()
    service = QuestionService(answerer)

    service.ask(doc_id, "How long?")
    document_id, question, clauses, profile = answerer.answer.call_args.args
    assert document_id == doc_id
    assert question == "How long?" and [c.clause_id for c in clauses] == ["C1", "C2"]
    assert profile == "Unknown"  # not reviewed yet

    save_analysis(
        doc_id,
        ContractAnalysis(
            document_id=doc_id,
            generated_at=datetime.now(timezone.utc),
            clause_count=2,
            profile=ContractProfile(contract_type="Lease", summary="s", governing_law="India"),
            risks=[],
            obligations=[],
            compliance=[],
        ).model_dump_json(),
    )
    service.ask(doc_id, "How long?")
    assert "Type: Lease" in answerer.answer.call_args.args[3]


def test_unknown_document():
    with pytest.raises(DocumentNotFoundError):
        QuestionService(MagicMock()).ask(str(uuid.uuid4()), "How long?")
