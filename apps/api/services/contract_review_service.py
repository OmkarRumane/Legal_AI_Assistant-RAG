"""Runs the clause-by-clause agent pipeline on one uploaded document."""

from datetime import datetime, timezone
from functools import lru_cache
from typing import Callable, Optional

from apps.api.ai.pipeline.contract_steps import (
    ContractClassifier,
    ExecutiveSummarizer,
    MissingClauseDetector,
)
from apps.api.ai.pipeline.graph import build_pipeline
from apps.api.ai.pipeline.playbook_reviewer import PlaybookReviewer
from apps.api.ai.pipeline.review_agent import ClauseReviewAgent
from apps.api.ai.prompts.clause_review_prompts import (
    COMPLIANCE_CLAUSE_PROMPT,
    OBLIGATION_CLAUSE_PROMPT,
    RISK_CLAUSE_PROMPT,
)
from apps.api.ai.prompts.contract_profile_prompts import (
    MISSING_CLAUSES_PROMPT,
    PROFILE_PROMPT,
    SUMMARY_PROMPT,
)
from apps.api.core.llm import get_llm
from apps.api.db.metadata_store import load_document, save_analysis
from apps.api.models.analysis import (
    ComplianceFindings,
    ContractAnalysis,
    ContractProfile,
    ExecutiveSummary,
    MissingClauses,
    ObligationFindings,
    RiskFindings,
)

# Shown to the user as each pipeline step finishes
STEP_LABELS = {
    "extract_clauses": "Split the contract into clauses",
    "classify": "Identified contract type, parties and governing law",
    "risk_review": "Risk review",
    "obligation_review": "Obligations extracted",
    "compliance_review": "Compliance review",
    "missing_clauses": "Checked for missing clauses",
    "playbook_review": "Checked against your playbook",
    "verify": "Verified quotes against the contract",
    "summarize": "Wrote the executive summary",
}


class ContractReviewService:
    def __init__(self, pipeline):
        self.pipeline = pipeline

    @classmethod
    def default(cls) -> "ContractReviewService":
        llm = get_llm()
        return cls(
            build_pipeline(
                {
                    "risk": ClauseReviewAgent("risk", RISK_CLAUSE_PROMPT, RiskFindings, llm),
                    "obligation": ClauseReviewAgent(
                        "obligation", OBLIGATION_CLAUSE_PROMPT, ObligationFindings, llm
                    ),
                    "compliance": ClauseReviewAgent(
                        "compliance", COMPLIANCE_CLAUSE_PROMPT, ComplianceFindings, llm
                    ),
                },
                classifier=ContractClassifier("classifier", PROFILE_PROMPT, ContractProfile, llm),
                missing_detector=MissingClauseDetector(
                    "missing_clauses", MISSING_CLAUSES_PROMPT, MissingClauses, llm
                ),
                summarizer=ExecutiveSummarizer("summary", SUMMARY_PROMPT, ExecutiveSummary, llm),
                playbook_reviewer=PlaybookReviewer(llm),
            )
        )

    def review_document(
        self, document_id: str, progress: Optional[Callable[..., None]] = None
    ) -> ContractAnalysis:
        """Raises DocumentNotFoundError if the document was never uploaded.

        progress(step, fraction, failed) is called as each pipeline step finishes."""
        document = load_document(document_id)
        total = len(STEP_LABELS)
        finished = 0
        state: dict = {}
        for mode, chunk in self.pipeline.stream(
            {"text": document["text"], "errors": []}, stream_mode=["updates", "values"]
        ):
            if mode == "values":
                state = chunk  # full state after each step; the last one is the result
            elif progress is not None:
                for node, update in chunk.items():
                    finished += 1
                    progress(
                        STEP_LABELS.get(node, node),
                        min(finished / total, 0.99),
                        failed=bool((update or {}).get("errors")),
                    )
        analysis = ContractAnalysis(
            document_id=document_id,
            filename=document.get("metadata", {}).get("filename"),
            generated_at=datetime.now(timezone.utc),
            clause_count=len(state.get("clauses") or []),
            profile=state.get("profile"),
            executive_summary=state.get("executive_summary"),
            risks=state.get("risks") or [],
            obligations=state.get("obligations") or [],
            compliance=state.get("compliance") or [],
            missing_clauses=state.get("missing_clauses") or [],
            playbook_name=state.get("playbook_name"),
            playbook=state.get("playbook") or [],
            rejected=state.get("rejected") or [],
            errors=state.get("errors") or [],
        )
        save_analysis(document_id, analysis.model_dump_json())
        return analysis


@lru_cache(maxsize=1)
def get_contract_review_service() -> ContractReviewService:
    """Shared instance: builds the LLM client and graph once per process."""
    return ContractReviewService.default()
