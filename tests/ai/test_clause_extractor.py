import pytest

from apps.api.ai.chunking import clause_extractor
from apps.api.ai.chunking.clause_extractor import extract_clauses


def test_numbered_contract_is_split_into_clauses(sample_contract):
    clauses = extract_clauses(sample_contract)

    headings = [c.heading for c in clauses]
    assert headings == [
        "Preamble",
        "1. Services",
        "2. Payment",
        "3. Liability",
        "4. Termination",
        "5. Governing Law",
    ]
    assert [c.clause_id for c in clauses] == ["C0", "C1", "C2", "C3", "C4", "C5"]
    assert "unlimited" in clauses[3].text


def test_whole_contract_is_covered(sample_contract):
    joined = " ".join(c.text for c in extract_clauses(sample_contract))
    for phrase in ["Acme Pvt Ltd", "Schedule A", "24% per annum", "without notice", "Mumbai"]:
        assert phrase in joined


def test_section_and_article_headings():
    text = "Section 1 Definitions\nTerms.\nSection 2 Fees\nFees apply.\nARTICLE III Notices\nIn writing."
    assert [c.heading for c in extract_clauses(text)] == [
        "Section 1 Definitions",
        "Section 2 Fees",
        "ARTICLE III Notices",
    ]


def test_numbers_in_sentences_are_not_headings():
    text = "1. Fees\nThe fee is fixed.\n2026 Annual review applies.\n2. Term\nOne year."
    clauses = extract_clauses(text)
    assert [c.heading for c in clauses] == ["1. Fees", "2. Term"]
    assert "2026 Annual review" in clauses[0].text


def test_unnumbered_text_falls_back_to_paragraph_groups():
    text = "First paragraph about payment.\n\nSecond paragraph about delivery."
    clauses = extract_clauses(text)
    assert len(clauses) == 1
    assert clauses[0].heading == "Paragraph group 1"
    assert "delivery" in clauses[0].text


def test_long_clause_is_split_into_parts(monkeypatch):
    monkeypatch.setattr(clause_extractor, "MAX_CLAUSE_CHARS", 60)
    text = "1. Scope\n" + " ".join(f"Sentence number {i}." for i in range(10)) + "\n2. Fees\nNone."
    clauses = extract_clauses(text)
    scope_parts = [c for c in clauses if c.heading.startswith("1. Scope")]
    assert len(scope_parts) > 1
    assert scope_parts[0].heading.endswith(f"(part 1/{len(scope_parts)})")
    assert all(len(c.text) <= 60 for c in scope_parts)


def test_empty_text_gives_no_clauses():
    assert extract_clauses("   \n  ") == []


def test_numbered_list_inside_a_clause_stays_in_that_clause():
    text = (
        "1. Definitions\nTerms.\n"
        "2. Confidentiality\nOn termination the Recipient shall:\n"
        "1. Return all documents.\n2. Destroy all copies.\n"
        "3. Term\nTwo years."
    )
    clauses = extract_clauses(text)
    assert [c.heading for c in clauses] == ["1. Definitions", "2. Confidentiality", "3. Term"]
    assert "Destroy all copies" in clauses[1].text


def test_references_to_sections_are_not_headings():
    text = (
        "Section 1 Scope\nSection 3 of the IT Act applies.\nClause 3 of Schedule B applies.\n"
        "Section 2 Fees\nFees apply."
    )
    clauses = extract_clauses(text)
    assert [c.heading for c in clauses] == ["Section 1 Scope", "Section 2 Fees"]
    assert "IT Act" in clauses[0].text


def test_wrapped_pdf_lines_with_numbers_are_not_headings():
    text = (
        "1. Fees\nThe Client shall pay Rs.\n3.5 Lakhs shall be paid upfront and\n"
        "10.5 Per cent interest on delay, first due on\n15. March 2026.\n"
        "2. Term\nOne year."
    )
    clauses = extract_clauses(text)
    assert [c.heading for c in clauses] == ["1. Fees", "2. Term"]
    assert "3.5 Lakhs" in clauses[0].text and "15. March 2026" in clauses[0].text


def test_sub_clauses_and_going_back_up_a_level():
    text = "1. Scope\nA.\n1.1 Services\nB.\n1.2 Exclusions\nC.\n2. Fees\nD."
    assert [c.heading for c in extract_clauses(text)] == [
        "1. Scope",
        "1.1 Services",
        "1.2 Exclusions",
        "2. Fees",
    ]


def test_bare_number_heading_takes_title_from_next_line():
    text = "1.\nDefinitions\nTerms.\n2.\nPayment\nPay on time."
    clauses = extract_clauses(text)
    assert [c.heading for c in clauses] == ["1. Definitions", "2. Payment"]
    assert "Pay on time" in clauses[1].text


def test_single_huge_sentence_is_hard_split(monkeypatch):
    monkeypatch.setattr(clause_extractor, "MAX_CLAUSE_CHARS", 50)
    text = "1. Scope\n" + "word " * 60 + "\n2. Fees\nNone."
    parts = [c for c in extract_clauses(text) if c.heading.startswith("1. Scope")]
    assert len(parts) > 1
    assert all(len(c.text) <= 50 for c in parts)


def test_ids_follow_the_contract_numbering(monkeypatch):
    monkeypatch.setattr(clause_extractor, "MAX_CLAUSE_CHARS", 60)
    text = (
        "Agreement.\n1. Scope\n1.1 Services\nB.\n2. Fees\n"
        + " ".join(f"Sentence number {i}." for i in range(5))
    )
    ids = [c.clause_id for c in extract_clauses(text)]
    assert ids[:4] == ["C0", "C1", "C1.1", "C2"]
    assert ids[4] == "C2-p2"


@pytest.mark.parametrize(
    "heading", ["Hours and Leave", "Days of Work", "To the Vendor", "Months of Service"]
)
def test_headings_starting_with_a_unit_or_preposition_are_clauses(heading):
    text = f"1. Appointment\nRole.\n2. {heading}\nDetails.\n3. Benefits\nMore."

    assert [c.clause_id for c in extract_clauses(text)] == ["C1", "C2", "C3"]


@pytest.mark.parametrize("line", ["2. Lakhs shall be paid", "2. March 2026", "2. Days"])
def test_wrapped_values_are_not_headings(line):
    text = f"1. Fees\nThe fee is\n{line}\n2. Term\nOne year."

    assert [c.heading for c in extract_clauses(text)] == ["1. Fees", "2. Term"]
