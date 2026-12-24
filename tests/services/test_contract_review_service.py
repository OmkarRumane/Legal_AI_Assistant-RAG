import uuid
from unittest.mock import MagicMock, patch

import pytest

from apps.api.db import metadata_store
from apps.api.db.metadata_store import save_document
from apps.api.services import contract_review_service as crs


def test_review_document_maps_pipeline_state(sample_contract):
    doc_id = str(uuid.uuid4())
    pipeline = MagicMock()
    final_state = {
        "clauses": [object()] * 6,
        "risks": [],
        "obligations": [],
        "compliance": [],
        "rejected": [],
        "missing_clauses": [],
        "profile": None,
        "executive_summary": None,
        "errors": ["risk: clauses C1-C2 could not be analysed (TimeoutError)"],
    }
    pipeline.stream.return_value = [
        ("updates", {"extract_clauses": {}}),
        ("values", {"clauses": []}),
        ("updates", {"risk_review": {}, "compliance_review": {}}),
        ("values", final_state),
    ]
    steps = []

    with (
        patch.object(
            crs,
            "load_document",
            return_value={"metadata": {"filename": "msa.docx"}, "text": sample_contract},
        ),
        patch.object(crs, "save_analysis") as save_analysis,
    ):
        result = crs.ContractReviewService(pipeline).review_document(
            doc_id, lambda step, fraction, failed=False: steps.append((step, round(fraction, 2)))
        )

    saved_id, saved_json = save_analysis.call_args.args
    assert saved_id == doc_id
    assert crs.ContractAnalysis.model_validate_json(saved_json) == result

    pipeline.stream.assert_called_once_with(
        {"text": sample_contract, "errors": []}, stream_mode=["updates", "values"]
    )
    assert steps == [
        ("Split the contract into clauses", 0.11),
        ("Risk review", 0.22),
        ("Compliance review", 0.33),
    ]
    assert result.document_id == doc_id
    assert result.filename == "msa.docx"
    assert result.clause_count == 6
    assert result.errors == ["risk: clauses C1-C2 could not be analysed (TimeoutError)"]
    assert result.generated_at.tzinfo is not None


def test_retry_passes_the_saved_review_to_the_pipeline(sample_contract, tmp_path, monkeypatch):
    monkeypatch.setattr(metadata_store, "PROCESSED_DIR", str(tmp_path))
    doc_id = str(uuid.uuid4())
    save_document(doc_id, {"filename": "msa.docx"}, sample_contract)
    pipeline = MagicMock()
    pipeline.stream.return_value = [("values", {"clauses": []})]
    service = crs.ContractReviewService(pipeline)

    first = service.review_document(doc_id, retry_failed=True)
    assert "previous" not in pipeline.stream.call_args.args[0]

    service.review_document(doc_id, retry_failed=True)
    inputs = pipeline.stream.call_args.args[0]
    assert inputs["previous"] == first
    assert inputs["reuse_playbook"] is True


def test_failed_rerun_keeps_the_earlier_results(sample_contract, tmp_path, monkeypatch):
    monkeypatch.setattr(metadata_store, "PROCESSED_DIR", str(tmp_path))
    doc_id = str(uuid.uuid4())
    save_document(doc_id, {"filename": "msa.docx"}, sample_contract)
    pipeline = MagicMock()
    missing = {"clause_name": "Force Majeure", "importance": "High",
               "why_it_matters": "x", "suggested_wording": "y"}
    service = crs.ContractReviewService(pipeline)
    pipeline.stream.return_value = [("values", {"clauses": [], "missing_clauses": [missing]})]
    service.review_document(doc_id)

    pipeline.stream.return_value = [("values", {"clauses": [], "errors": ["risk: x"]})]
    with pytest.raises(crs.ReviewFailedError):
        service.review_document(doc_id)
    assert "Force Majeure" in metadata_store.load_analysis(doc_id)
