from apps.api.ai.pipeline.verifier import verify_findings
from apps.api.models.analysis import RiskFinding


def risk(clause_id: str, excerpt: str) -> RiskFinding:
    return RiskFinding(
        clause_id=clause_id,
        excerpt=excerpt,
        risk_type="Liability",
        risk_level="High",
        explanation="x",
        recommendation="y",
    )


def test_exact_quote_is_kept_ignoring_case_space_and_quote_style(clauses):
    finding = risk("C2", "the vendor's   liability is UNLIMITED")
    kept, rejected = verify_findings("risk", [finding], clauses)
    assert kept == [finding]
    assert rejected == []


def test_wrong_clause_id_is_corrected(clauses):
    kept, rejected = verify_findings("risk", [risk("C1", "liability is unlimited")], clauses)
    assert kept[0].clause_id == "C2"
    assert rejected == []


def test_invented_quote_is_rejected(clauses):
    kept, rejected = verify_findings("risk", [risk("C2", "Vendor may sell client data")], clauses)
    assert kept == []
    assert rejected[0].reason == "excerpt not found in the contract"
    assert rejected[0].category == "risk"


def test_too_short_quote_is_rejected(clauses):
    kept, rejected = verify_findings("risk", [risk("C2", "loss")], clauses)
    assert kept == []
    assert "too short" in rejected[0].reason


def test_generic_short_quote_is_rejected(clauses):
    kept, rejected = verify_findings("risk", [risk("C1", "shall pay")], clauses)
    assert kept == [] and "too short" in rejected[0].reason


def test_ambiguous_quote_in_several_clauses_is_rejected():
    from apps.api.models.analysis import Clause

    two = [
        Clause(
            clause_id="C1", heading="1", text="The parties shall act in good faith at all times."
        ),
        Clause(
            clause_id="C2", heading="2", text="Again, the parties shall act in good faith here."
        ),
        Clause(clause_id="C3", heading="3", text="Fees are payable monthly."),
    ]
    kept, rejected = verify_findings(
        "risk", [risk("C3", "the parties shall act in good faith")], two
    )
    assert kept == []
    assert "ambiguous" in rejected[0].reason


def test_quote_with_ellipsis_matches_pieces_in_order(clauses):
    finding = risk("C2", "The Vendor's liability ... for any loss whatsoever")
    kept, _ = verify_findings("risk", [finding], clauses)
    assert kept == [finding]

    reordered = risk("C2", "for any loss whatsoever ... The Vendor's liability")
    kept, rejected = verify_findings("risk", [reordered], clauses)
    assert kept == [] and rejected


def test_word_hyphenated_across_pdf_lines_matches():
    from apps.api.models.analysis import Clause

    pdf = [
        Clause(clause_id="C1", heading="1", text="The Vendor's total liabil-\nity is unlimited.")
    ]
    kept, _ = verify_findings("risk", [risk("C1", "total liability is unlimited")], pdf)
    assert len(kept) == 1


def test_playbook_findings_need_a_real_quote_unless_not_addressed(clauses):
    from apps.api.ai.pipeline.verifier import verify_playbook_findings
    from apps.api.models.playbook import PlaybookFinding

    def pf(rule_id, status, excerpt=None, clause_id=None, **kw):
        return PlaybookFinding(
            rule_id=rule_id,
            topic=rule_id.title(),
            status=status,
            clause_id=clause_id,
            excerpt=excerpt,
            standard_position="s",
            explanation="e",
            rule_severity="High",
            **kw,
        )

    findings = [
        pf("cap", "deviates", "liability is unlimited for any loss", "C2"),
        pf("fm", "not_addressed"),
        pf("law", "meets"),  # no quote
        pf("ip", "deviates", "Vendor owns all deliverables forever", "C1"),  # invented
        pf("renewal", "meets", based_on_absence=True),
    ]
    kept, rejected = verify_playbook_findings(findings, clauses)

    # nothing disappears: unverifiable results become needs_review with the rule's severity
    assert [(f.rule_id, f.status) for f in kept] == [
        ("cap", "deviates"),
        ("fm", "not_addressed"),
        ("law", "needs_review"),
        ("ip", "needs_review"),
        ("renewal", "meets"),
    ]
    ip = kept[3]
    assert (ip.severity, ip.excerpt, ip.clause_id) == ("High", None, None)
    assert "could not be verified" in ip.explanation
    assert {r.excerpt: r.reason for r in rejected} == {
        "Law": "'meets' result gave no quote from the contract",
        "Vendor owns all deliverables forever": "excerpt not found in the contract",
    }
    assert all(r.category == "playbook" for r in rejected)


def test_quote_with_a_non_breaking_hyphen_is_kept(clauses):
    hyphenated = clauses[1].model_copy(update={"text": "Either party may give notice of non-renewal."})
    finding = risk("C2", "may give notice of non\u2011renewal")
    kept, rejected = verify_findings("risk", [finding], [hyphenated])
    assert kept == [finding]
    assert rejected == []
