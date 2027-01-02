import json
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
from apps.api.db.metadata_store import (
    AnalysisNotFoundError,
    load_analysis,
    load_document,
    save_analysis,
)
from apps.api.db.playbook_store import load_default_playbook, playbook_key
from apps.api.models.playbook import Playbook
from apps.api.models.analysis import (
    ComplianceFindings,
    ContractAnalysis,
    ContractProfile,
    ExecutiveSummary,
    MissingClauses,
    ObligationFindings,
    RiskFindings,
)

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


def _load_previous(document_id: str) -> Optional[ContractAnalysis]:
    """The saved review, if its clause ids still apply."""
    try:
        raw = load_analysis(document_id)
        if "clause_numbering" not in json.loads(raw):
            return None
        return ContractAnalysis.model_validate_json(raw)
    except (AnalysisNotFoundError, ValueError):
        return None


def _found(analysis: ContractAnalysis) -> bool:
    return any(
        (analysis.risks, analysis.obligations, analysis.compliance,
         analysis.missing_clauses, analysis.playbook)
    )


class ReviewFailedError(Exception):
    user_facing = True  # our message: safe to show on a failed job


class ContractReviewService:
    def __init__(self, pipeline):
        self.pipeline = pipeline

    @classmethod
    def default(cls, api_key: Optional[str] = None) -> "ContractReviewService":
        llm = get_llm(api_key)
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
        self,
        document_id: str,
        progress: Optional[Callable[..., None]] = None,
        retry_failed: bool = False,
        playbook: Optional[Playbook] = None,
        party: Optional[str] = None,
    ) -> ContractAnalysis:
        """Raises DocumentNotFoundError.

        progress(step, fraction, failed): called per finished pipeline step."""
        document = load_document(document_id)
        key = playbook_key(playbook or load_default_playbook())
        inputs: dict = {"text": document["text"], "errors": []}
        if playbook:
            inputs["custom_playbook"] = playbook
        if party:
            inputs["party"] = party
        # a review written for the other side can't be topped up: run everything again
        if (
            retry_failed
            and (previous := _load_previous(document_id))
            and previous.party == party
        ):
            inputs["previous"] = previous
            inputs["reuse_playbook"] = previous.playbook_key == key
        total = len(STEP_LABELS)
        finished = 0
        state: dict = {}
        for mode, chunk in self.pipeline.stream(
            inputs, stream_mode=["updates", "values"]
        ):
            if mode == "values":
                state = chunk  # full state; last = result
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
            party=party,
            profile=state.get("profile"),
            executive_summary=state.get("executive_summary"),
            risks=state.get("risks") or [],
            obligations=state.get("obligations") or [],
            compliance=state.get("compliance") or [],
            missing_clauses=state.get("missing_clauses") or [],
            checklist=state.get("checklist"),
            playbook_name=state.get("playbook_name"),
            playbook_key=state.get("playbook_key") or key,
            playbook=state.get("playbook") or [],
            rejected=state.get("rejected") or [],
            errors=state.get("errors") or [],
        )
        saved = _load_previous(document_id)
        if analysis.errors and saved and _found(saved) and not _found(analysis):
            raise ReviewFailedError(
                "The new review failed, so your earlier results were kept. "
                "Check your Groq key and its limit, then try again."
            )
        save_analysis(document_id, analysis.model_dump_json())
        return analysis


@lru_cache(maxsize=64)
def get_contract_review_service(api_key: Optional[str] = None) -> ContractReviewService:
    return ContractReviewService.default(api_key)
