import threading

import pytest

from apps.api.ai.pipeline.graph import build_pipeline
from apps.api.models.analysis import ComplianceFinding, ObligationFinding, RiskFinding


class FakeReviewer:
    def __init__(self, make_findings, errors=None):
        self.make_findings = make_findings
        self.errors = errors or []
        self.seen_clause_ids = None
        self.thread = None

    def review(self, clauses, profile="Unknown"):
        self.seen_profile = profile
        self.seen_clause_ids = [c.clause_id for c in clauses]
        self.thread = threading.get_ident()
        return self.make_findings(clauses), self.errors


def test_pipeline_reviews_every_clause_and_verifies(sample_contract):
    risk = FakeReviewer(
        lambda cs: [
            RiskFinding(
                clause_id="C3",
                excerpt="liability is unlimited for any loss",
                risk_type="Liability",
                risk_level="High",
                explanation="Uncapped",
                recommendation="Cap at fees paid",
            ),
            RiskFinding(  # hallucinated: not in the contract
                clause_id="C4",
                excerpt="terminate with 90 days notice",
                risk_type="Termination",
                risk_level="Low",
                explanation="x",
                recommendation="y",
            ),
        ]
    )
    obligation = FakeReviewer(
        lambda cs: [
            ObligationFinding(
                clause_id="C2",
                excerpt="The Client shall pay all invoices within 15 days",
                obligated_party="Client",
                obligation="Pay invoices",
                deadline="15 days",
                penalty="24% interest",
            )
        ]
    )
    compliance = FakeReviewer(
        lambda cs: [
            ComplianceFinding(
                clause_id="C0",  # wrong id, quote is really in C6
                excerpt="governed by the laws of India",
                regulation="Indian Contract Act 1872",
                issue="Check stamp duty for Maharashtra",
                severity="Medium",
                recommendation="Pay stamp duty",
            )
        ],
        errors=["compliance: clauses C2-C2 could not be analysed (TimeoutError)"],
    )

    pipeline = build_pipeline({"risk": risk, "obligation": obligation, "compliance": compliance})
    state = pipeline.invoke({"text": sample_contract, "errors": []})

    all_ids = [c.clause_id for c in state["clauses"]]
    assert len(all_ids) == 6
    for reviewer in (risk, obligation, compliance):
        assert reviewer.seen_clause_ids == all_ids

    assert [r.excerpt for r in state["risks"]] == ["liability is unlimited for any loss"]
    assert state["obligations"][0].obligated_party == "Client"
    assert state["compliance"][0].clause_id == "C5"
    assert [r.excerpt for r in state["rejected"]] == ["terminate with 90 days notice"]
    assert state["errors"] == ["compliance: clauses C2-C2 could not be analysed (TimeoutError)"]


def test_empty_document_skips_reviewers():
    reviewers = {k: FakeReviewer(lambda cs: []) for k in ("risk", "obligation", "compliance")}
    state = build_pipeline(reviewers).invoke({"text": "  ", "errors": []})

    assert state["clauses"] == []
    assert all(r.seen_clause_ids is None for r in reviewers.values())
    assert state["errors"] == ["No clauses could be extracted from the document"]


def test_missing_reviewer_is_rejected():
    with pytest.raises(ValueError, match="compliance"):
        build_pipeline({"risk": FakeReviewer(list), "obligation": FakeReviewer(list)})


class FakeClassifier:
    def __init__(self, profile, errors=None):
        self.profile, self.errors = profile, errors or []

    def classify(self, clauses):
        return self.profile, self.errors


class FakeMissingDetector:
    def __init__(self):
        self.seen_profile = None

    def detect(self, clauses, profile, checklist=None):
        from apps.api.models.analysis import MissingClause, RejectedFinding

        self.seen_profile = profile
        return (
            [
                MissingClause(
                    clause_name="Force Majeure",
                    importance="Medium",
                    why_it_matters="x",
                    suggested_wording="y",
                )
            ],
            [
                RejectedFinding(
                    category="missing_clause",
                    clause_id="-",
                    excerpt="Termination",
                    reason="present",
                )
            ],
            [],
        )


class FakeSummarizer:
    def __init__(self):
        self.seen_state = None

    def summarize(self, state, profile):
        from apps.api.models.analysis import ExecutiveSummary

        self.seen_state = dict(state)
        return ExecutiveSummary(overall_risk="High", summary="s", key_actions=["a"]), []


def test_full_pipeline_with_classifier_missing_clauses_and_summary(sample_contract):
    from apps.api.models.analysis import ContractProfile

    hallucinated = RiskFinding(
        clause_id="C4",
        excerpt="terminate with ninety days written notice",
        risk_type="Termination",
        risk_level="Low",
        explanation="x",
        recommendation="y",
    )
    real = RiskFinding(
        clause_id="C3",
        excerpt="liability is unlimited for any loss",
        risk_type="Liability",
        risk_level="High",
        explanation="Uncapped",
        recommendation="Cap it",
    )
    reviewers = {
        "risk": FakeReviewer(lambda cs: [real, hallucinated]),
        "obligation": FakeReviewer(lambda cs: []),
        "compliance": FakeReviewer(lambda cs: []),
    }
    profile = ContractProfile(
        contract_type="Services Agreement", summary="s", governing_law="India"
    )
    detector, summarizer = FakeMissingDetector(), FakeSummarizer()

    state = build_pipeline(
        reviewers,
        classifier=FakeClassifier(profile, errors=[]),
        missing_detector=detector,
        summarizer=summarizer,
    ).invoke({"text": sample_contract, "errors": []})

    # every reviewer and the detector got the classifier's profile as context
    assert all("Governing law: India" in r.seen_profile for r in reviewers.values())
    assert "Services Agreement" in detector.seen_profile
    # summary only sees verified findings
    assert [r.excerpt for r in summarizer.seen_state["risks"]] == [real.excerpt]
    assert state["executive_summary"].overall_risk == "High"
    assert state["profile"].contract_type == "Services Agreement"
    assert [m.clause_name for m in state["missing_clauses"]] == ["Force Majeure"]
    # rejections from the detector and the verifier are merged
    assert sorted(r.category for r in state["rejected"]) == ["missing_clause", "risk"]


def test_classifier_failure_does_not_stop_review(sample_contract):
    reviewers = {k: FakeReviewer(lambda cs: []) for k in ("risk", "obligation", "compliance")}
    state = build_pipeline(
        reviewers,
        classifier=FakeClassifier(None, errors=["classifier: step failed (TimeoutError)"]),
    ).invoke({"text": sample_contract, "errors": []})

    assert state["profile"] is None
    assert all(r.seen_profile == "Unknown" for r in reviewers.values())
    assert state["errors"] == ["classifier: step failed (TimeoutError)"]
    assert state["executive_summary"] is None


class FakePlaybookReviewer:
    def __init__(self, findings):
        self.findings = findings
        self.seen = None

    def review(self, clauses, profile, profile_text):
        self.seen = (len(clauses), profile, profile_text)
        return "Ours", self.findings, ["playbook: rule 'X' could not be checked (TimeoutError)"]


def test_playbook_branch_runs_and_is_verified(sample_contract):
    from apps.api.models.playbook import PlaybookFinding

    def pf(rule_id, status, excerpt=None, clause_id=None):
        return PlaybookFinding(
            rule_id=rule_id,
            topic=rule_id,
            status=status,
            clause_id=clause_id,
            excerpt=excerpt,
            standard_position="s",
            explanation="e",
        )

    playbook = FakePlaybookReviewer(
        [
            pf("cap", "deviates", "liability is unlimited for any loss", "C4"),
            pf("fm", "not_addressed"),
            pf("ip", "deviates", "the vendor owns all the deliverables", "C2"),  # invented
        ]
    )
    summarizer = FakeSummarizer()
    reviewers = {k: FakeReviewer(lambda cs: []) for k in ("risk", "obligation", "compliance")}

    state = build_pipeline(reviewers, summarizer=summarizer, playbook_reviewer=playbook).invoke(
        {"text": sample_contract, "errors": []}
    )

    assert playbook.seen == (6, None, "Unknown")
    assert state["playbook_name"] == "Ours"
    assert [(f.rule_id, f.status) for f in state["playbook"]] == [
        ("cap", "deviates"),
        ("fm", "not_addressed"),
        ("ip", "needs_review"),
    ]
    assert [r.category for r in state["rejected"]] == ["playbook"]
    assert "playbook: rule 'X' could not be checked (TimeoutError)" in state["errors"]
    # summary is written after verification, so the invented quote reaches it only as needs_review
    assert [f.status for f in summarizer.seen_state["playbook"]] == [
        "deviates",
        "not_addressed",
        "needs_review",
    ]


def test_retry_runs_only_the_failed_steps(sample_contract):
    from datetime import datetime, timezone

    from apps.api.models.analysis import ContractAnalysis

    previous = ContractAnalysis(
        document_id="d",
        generated_at=datetime.now(timezone.utc),
        clause_count=6,
        risks=[],
        obligations=[],
        compliance=[],
        errors=["risk: clauses C0-C5 could not be analysed (RateLimitError)"],
    )
    reviewers = {k: FakeReviewer(lambda cs: []) for k in ("risk", "obligation", "compliance")}
    state = build_pipeline(reviewers).invoke(
        {"text": sample_contract, "errors": [], "previous": previous}
    )

    assert reviewers["risk"].seen_clause_ids
    assert reviewers["obligation"].seen_clause_ids is None
    assert reviewers["compliance"].seen_clause_ids is None
    assert state["errors"] == []
