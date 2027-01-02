"""Word numbering and tables, clause splitting and previews, retry, unreadable files, Excel."""

import io
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest
from docx import Document
from fastapi.testclient import TestClient
from openpyxl import Workbook

from apps.api.ai.chunking.clause_extractor import extract_clauses
from apps.api.ai.loaders.docx_loader import load_docx_text
from apps.api.ai.loaders.excel_loader import load_excel_text
from apps.api.ai.pipeline.contract_steps import render_clause_outline
from apps.api.ai.pipeline.graph import build_pipeline
from apps.api.ai.pipeline.playbook_reviewer import PlaybookReviewer
from apps.api.main import app
from apps.api.models.analysis import Clause, ContractAnalysis, RiskFinding
from apps.api.models.playbook import (
    PlaybookRule,
    RuleClauseMap,
    RuleClauses,
)
from apps.api.utils.docx_redline import TextEdit, apply_edits


def auto_numbered(path):
    doc = Document()
    for title in ("Services", "Payment", "Liability"):
        doc.add_paragraph(title, style="List Number")
        doc.add_paragraph(f"This is the {title} wording.")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).merge(table.cell(0, 1)).text = "Charges"
    table.cell(1, 0).text = "Delay penalty"
    table.cell(1, 1).text = "INR 50,000"
    doc.add_paragraph("Termination", style="List Number")
    doc.save(path)
    return str(path)


def test_docx_keeps_word_numbering_and_tables_in_reading_order(tmp_path):
    text = load_docx_text(auto_numbered(tmp_path / "a.docx"))

    assert text.splitlines() == [
        "1. Services",
        "This is the Services wording.",
        "2. Payment",
        "This is the Payment wording.",
        "3. Liability",
        "This is the Liability wording.",
        "Charges",  # merged cell appears once
        "Delay penalty",
        "INR 50,000",
        "4. Termination",
    ]
    assert [c.clause_id for c in extract_clauses(text)] == ["C1", "C2", "C3", "C4"]


def test_redline_places_edits_in_auto_numbered_clauses(tmp_path):
    doc = Document()
    for sentence in ("The Vendor shall deliver.", "The Client shall pay in 90 days."):
        doc.add_paragraph(sentence, style="List Number")
    doc.save(tmp_path / "b.docx")
    clauses = extract_clauses(load_docx_text(str(tmp_path / "b.docx")))

    result = apply_edits(
        Document(tmp_path / "b.docx"),
        # the model quotes the number it saw, which Word draws itself
        [
            TextEdit(
                "2. The Client shall pay in 90 days.",
                "2. The Client shall pay in 30 days.",
                "faster",
                "C2",
            )
        ],
        clauses=[(c.clause_id, c.text) for c in clauses],
    )

    assert [e.replacement for e in result.applied] == ["The Client shall pay in 30 days."]
    assert not result.unplaced


def test_long_numbered_paragraphs_are_clauses_with_short_headings():
    long = "The parties agree that this obligation applies. " * 8
    clauses = extract_clauses(f"1. {long}\n2. {long}")

    assert [(c.clause_id, c.heading) for c in clauses] == [("C1", "Clause 1"), ("C2", "Clause 2")]


@pytest.mark.parametrize(
    "numbers, expected",
    [
        ((1, 2, 4, 5), ["C1", "C2", "C4", "C5"]),  # clause 3 was deleted
        ((1, 2, 5), ["C1", "C2", "C5"]),
        ((1, 2, 4, 3, 4), ["C1", "C2", "C3", "C4"]),  # "4." is not a gap: 3 follows
        ((1, 2, 40), ["C1", "C2"]),
    ],
)
def test_skipped_clause_numbers(numbers, expected):
    text = "\n".join(f"{n}. Heading {n}\nWording {n}." for n in numbers)

    assert [c.clause_id for c in extract_clauses(text)] == expected


def test_outline_shows_topics_raised_late_in_a_long_clause():
    text = "The parties agree. " * 100 + "The Vendor shall not work for a competitor."
    clause = Clause(clause_id="C1", heading="1. General", text=text)

    assert "competitor" in render_clause_outline([clause])
    # over budget: abridged, but every sentence still starts somewhere in the preview
    varied = "Fees are due monthly and in advance of each service period. " * 5
    clause.text = varied + "The Vendor shall not work for a competitor."
    assert "competitor" in render_clause_outline([clause], budget=280)


def test_playbook_mapper_reads_the_full_text_of_every_batch():
    clauses = [
        Clause(clause_id=f"C{n}", heading=f"{n}. General", text="The parties agree. " * 300)
        for n in (1, 2)
    ]
    clauses[1].text += "The Vendor shall not compete."
    map_llm = MagicMock()
    map_llm.invoke.side_effect = lambda prompt: RuleClauseMap(
        items=[RuleClauses(rule_id="nc", clause_ids=["C2"] if "compete" in prompt else [])]
    )
    llm = MagicMock()
    llm.with_structured_output.return_value = map_llm
    rule = PlaybookRule(rule_id="nc", topic="Non-compete", standard_position="None")

    mapping = PlaybookReviewer(llm)._map_rules([rule], clauses, "Unknown")

    assert map_llm.invoke.call_count == 2
    assert mapping == {"nc": ["C2"]}


def test_retry_keeps_earlier_findings_for_batches_that_fail_this_time():
    def finding(cid):
        return RiskFinding(
            clause_id=cid,
            excerpt=f"The parties agree to term {cid[1:]}.",
            risk_type="x",
            risk_level="High",
            explanation="e",
            recommendation="r",
        )

    failed_first = "risk: clauses C2-C2 could not be analysed (RateLimitError)"
    failed_now = "risk: clauses C1-C1 could not be analysed (RateLimitError)"
    previous = ContractAnalysis(
        document_id="d",
        generated_at=datetime.now(timezone.utc),
        clause_count=2,
        risks=[finding("C1")],
        obligations=[],
        compliance=[],
        errors=[failed_first],
    )
    reviewers = {name: MagicMock() for name in ("risk", "obligation", "compliance")}
    for reviewer in reviewers.values():
        reviewer.review.return_value = ([], [])
    reviewers["risk"].review.return_value = ([finding("C2")], [failed_now])

    out = build_pipeline(reviewers).invoke(
        {
            "text": "1. A\nThe parties agree to term 1.\n2. B\nThe parties agree to term 2.",
            "errors": [],
            "previous": previous,
        }
    )

    assert sorted(f.clause_id for f in out["risks"]) == ["C1", "C2"]


@pytest.mark.parametrize("name", ["bad.pdf", "bad.docx", "bad.xlsx"])
def test_unreadable_upload_is_a_clear_400(name, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    response = TestClient(app).post(
        "/api/v1/documents/upload", files={"file": (name, io.BytesIO(b"not a real file"))}
    )

    assert response.status_code == 400
    assert "could not be read" in response.json()["detail"]
    assert not list((tmp_path / "data" / "uploads").iterdir())


def test_excel_keeps_zeros_and_uses_saved_formula_results(tmp_path):
    book = Workbook()
    book.active.append(["Late fee percent", 0, None])
    book.active.append(["Total", "=100+200"])
    book.save(tmp_path / "s.xlsx")

    # never opened in Excel, so there is no saved result: the formula is kept
    assert load_excel_text(str(tmp_path / "s.xlsx")) == "Late fee percent 0\nTotal =100+200"
