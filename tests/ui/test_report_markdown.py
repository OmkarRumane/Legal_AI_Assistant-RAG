from apps.ui.components.report_markdown import (
    DISCLAIMER,
    build_markdown_report,
    md_escape,
)


def test_report_contains_profile_summary_and_tables():
    data = {
        "document_id": "d1",
        "filename": "msa.pdf",
        "generated_at": "2026-12-02T18:00:00Z",
        "clause_count": 6,
        "profile": {
            "contract_type": "MSA",
            "summary": "Software services",
            "parties": [{"name": "Acme", "role": "Client"}],
            "governing_law": "India",
            "jurisdiction": None,
            "term": None,
        },
        "executive_summary": {
            "overall_risk": "High",
            "summary": "Liability is uncapped.",
            "key_actions": ["Cap liability", "Add force majeure"],
        },
        "risks": [
            {
                "clause_id": "C4",
                "risk_level": "High",
                "risk_type": "Liability",
                "excerpt": "liability is unlimited | for any loss",
                "explanation": "Uncapped",
                "recommendation": "Cap it",
            }
        ],
        "missing_clauses": [],
        "compliance": [],
        "obligations": [],
        "playbook_name": "Ours",
        "playbook": [
            {
                "topic": "Limitation of liability",
                "status": "deviates",
                "severity": "High",
                "clause_id": "C4",
                "explanation": "No cap",
                "suggested_change": "Cap at 1x fees",
            }
        ],
        "errors": ["compliance: clauses C2-C3 could not be analysed (TimeoutError)"],
    }

    md = build_markdown_report(data)

    assert md.startswith("# Contract review: msa.pdf")
    assert "- **Parties:** Acme (Client)" in md
    assert "- **Jurisdiction / seat:** not stated" in md
    assert "**Overall risk: High**" in md
    assert "2. Add force majeure" in md
    assert "| C4 | High | Liability | liability is unlimited \\| for any loss |" in md
    assert "Uncapped liability above \\$5,000\\." not in md
    assert "## Missing clauses\n\nNone found." in md
    assert "## Playbook check: Ours" in md
    assert "| Limitation of liability | Deviates | High | C4 | No cap | Cap at 1x fees |" in md
    assert "could not be analysed" in md
    assert md.rstrip().endswith(DISCLAIMER)


def test_report_without_profile_or_summary():
    md = build_markdown_report(
        {"document_id": "d2", "risks": [], "compliance": [], "obligations": []}
    )
    assert "# Contract review: d2" in md
    assert "Executive summary" not in md and "Contract profile" not in md


def test_md_escape_neutralises_markdown_html_and_latex():
    assert md_escape("$5,000 to $10,000") == "\\$5,000 to \\$10,000"
    assert md_escape("![x](http://evil)") == "\\!\\[x\\](http://evil)"
    assert md_escape("line1\n# head") == "line1 \\# head"
    assert md_escape("<img src=x>") == "\\<img src=x\\>"
    assert md_escape("a\\|b") == "a\\\\\\|b"
    assert md_escape(None) == ""


def test_report_says_when_the_review_is_incomplete():
    report = build_markdown_report({"errors": ["risk: step failed (RateLimitError)"]})
    assert "Incomplete review" in report
    assert "Incomplete review" not in build_markdown_report({"errors": []})
