import io
import uuid
from datetime import datetime, timezone

import pytest
from docx import Document
from docx.oxml.ns import qn

from apps.api.db import metadata_store
from apps.api.db.metadata_store import (
    AnalysisNotFoundError,
    save_analysis,
    save_document,
)
from apps.api.models.analysis import ContractAnalysis
from apps.api.models.redline import NewClause, PlannedEdit, RedlinePlan
from apps.api.services.redline_service import RedlineService

TEXT = "1. Liability\nThe Vendor's liability is unlimited.\n2. Term\nThis Agreement renews automatically."


class FakeDrafter:
    def __init__(self):
        self.seen = None

    @staticmethod
    def count_steps(analysis, clauses):
        return 1

    def plan(self, analysis, clauses, profile, progress=None):
        self.seen = ([c.clause_id for c in clauses], profile)
        if progress:
            progress("Drafted changes for 1. Liability")
        return RedlinePlan(
            edits=[
                PlannedEdit(
                    clause_id="C1",
                    original="The Vendor's liability is unlimited.",
                    replacement="Liability is capped at 12 months' fees.",
                    comment="Playbook: cap. Uncapped.",
                ),
                PlannedEdit(clause_id="C2", original="not in file", replacement="x", comment="c"),
            ],
            additions=[NewClause(heading="Force Majeure", text="FM text.", reason="Missing")],
            skipped=["C9: clause no longer matches the document text"],
        )


@pytest.fixture
def stored(tmp_path, monkeypatch):
    monkeypatch.setattr(metadata_store, "PROCESSED_DIR", str(tmp_path / "processed"))
    monkeypatch.setattr(metadata_store, "UPLOAD_DIR", str(tmp_path / "uploads"))
    doc_id = str(uuid.uuid4())
    save_document(doc_id, {"filename": "msa.pdf"}, TEXT)
    save_analysis(
        doc_id,
        ContractAnalysis(
            document_id=doc_id,
            filename="msa.pdf",
            generated_at=datetime.now(timezone.utc),
            clause_count=2,
            risks=[],
            obligations=[],
            compliance=[],
        ).model_dump_json(),
    )
    return doc_id, tmp_path


def revisions(content: bytes, tag: str) -> list[str]:
    doc = Document(io.BytesIO(content))
    text_tag = "w:delText" if tag == "w:del" else "w:t"
    return ["".join(t.text for t in e.iter(qn(text_tag))) for e in doc.element.body.iter(qn(tag))]


def test_pdf_upload_is_rebuilt_and_redlined(stored):
    doc_id, _ = stored
    drafter = FakeDrafter()

    steps = []
    content, filename, stats = RedlineService(drafter).build(
        doc_id, lambda step, fraction, failed=False: steps.append((step, fraction))
    )

    assert filename == "msa_redline.docx"
    assert steps == [
        ("Drafted changes for 1. Liability", 0.5),
        ("Wrote the redlined Word file", 0.99),
    ]
    latest_content, info = RedlineService.latest(doc_id)
    assert (latest_content, info.filename, info.stats) == (content, filename, stats)
    assert drafter.seen == (["C1", "C2"], "Unknown")
    assert revisions(content, "w:del") == ["The Vendor's liability is unlimited."]
    assert revisions(content, "w:ins")[0] == "Liability is capped at 12 months' fees."
    assert "Force Majeure" in revisions(content, "w:ins")
    assert (stats.edits_applied, stats.clauses_added, stats.not_placed) == (1, 1, 1)
    assert stats.skipped == [
        "C9: clause no longer matches the document text",
        "C2: change not placed (text not found in the clause)",
    ]


def test_docx_upload_is_marked_up_in_place(stored):
    doc_id, tmp_path = stored
    original = Document()
    original.add_paragraph("Cover note kept as is.", style="Title")
    original.add_paragraph("The Vendor's liability is unlimited.")
    (tmp_path / "uploads").mkdir()
    original.save(tmp_path / "uploads" / f"{doc_id}.docx")

    content, _, stats = RedlineService(FakeDrafter()).build(doc_id)

    result = Document(io.BytesIO(content))
    assert result.paragraphs[0].text == "Cover note kept as is."
    assert result.paragraphs[0].style.name == "Title"
    assert stats.edits_applied == 1
    assert [c.text for c in result.comments][0] == "Playbook: cap. Uncapped."


def test_not_reviewed_yet(stored, tmp_path):
    doc_id = str(uuid.uuid4())
    save_document(doc_id, {"filename": "x.pdf"}, TEXT)
    with pytest.raises(AnalysisNotFoundError):
        RedlineService(FakeDrafter()).build(doc_id)


def test_review_saved_by_an_older_version_asks_for_a_new_review(stored):
    doc_id, _ = stored
    save_analysis(doc_id, '{"document_id": "x"}')
    with pytest.raises(AnalysisNotFoundError, match="older version"):
        RedlineService(FakeDrafter()).build(doc_id)


def test_latest_without_a_redline(stored):
    from apps.api.db.metadata_store import RedlineNotFoundError

    doc_id, _ = stored
    with pytest.raises(RedlineNotFoundError):
        RedlineService.latest(doc_id)


def test_redline_refused_if_the_review_changed(stored):
    from datetime import datetime, timezone

    from apps.api.services.redline_service import ReviewChangedError

    doc_id, _ = stored
    with pytest.raises(ReviewChangedError):
        RedlineService(FakeDrafter()).build(
            doc_id, expected_review_at=datetime(2020, 1, 1, tzinfo=timezone.utc)
        )


def test_review_with_old_clause_numbers_is_refused(stored):
    import json
    from unittest.mock import MagicMock

    from apps.api.services.redline_service import ReviewChangedError

    doc_id, _ = stored
    old = json.loads(metadata_store.load_analysis(doc_id))
    del old["clause_numbering"]
    save_analysis(doc_id, ContractAnalysis(**old).model_dump_json(exclude={"clause_numbering"}))

    with pytest.raises(ReviewChangedError, match="old clause numbers"):
        RedlineService(MagicMock()).build(doc_id)
