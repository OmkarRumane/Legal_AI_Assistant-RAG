"""LangGraph pipeline for full-contract review.

                                ┌─> risk_review ─────────┐
                                ├─> obligation_review ───┤
    extract_clauses ─> classify ┼─> compliance_review ───┼─> verify ─> summarize ─> END
                                ├─> missing_clauses ─────┤
                                └─> playbook_review ─────┘

- classify: contract type, parties, governing law (fed to every reviewer as context)
- the reviewers run in parallel (same superstep) over every clause
- missing_clauses: standard clauses this type of contract should have but doesn't
- playbook_review: each company playbook rule -> meets / fallback / deviates / not addressed
- verify: drops findings whose quotes are not in the contract
- summarize: executive summary built only from the verified findings

Given a "previous" analysis, only the steps it reports errors for run again.

classifier, missing-clause detector, playbook reviewer and summarizer are optional so the core review still
works (and tests stay small) without them.
"""

import operator
import re
from typing import Annotated, Any, Optional, Protocol, TypedDict

from langgraph.graph import END, START, StateGraph

from apps.api.ai.checklists import pick_checklist
from apps.api.ai.chunking.clause_extractor import extract_clauses
from apps.api.ai.pipeline.contract_steps import profile_to_text
from apps.api.ai.pipeline.verifier import verify_findings, verify_playbook_findings
from apps.api.models.analysis import (
    Clause,
    ContractAnalysis,
    ContractProfile,
    ExecutiveSummary,
    MissingClause,
    RejectedFinding,
)
from apps.api.models.playbook import Playbook


class Reviewer(Protocol):
    def review(
        self, clauses: list[Clause], profile: str = "Unknown"
    ) -> tuple[list[Any], list[str]]: ...


class PipelineState(TypedDict, total=False):
    text: str
    previous: Optional[ContractAnalysis]
    reuse_playbook: bool
    custom_playbook: Optional[Playbook]
    party: Optional[str]
    playbook_key: Optional[str]
    clauses: list[Clause]
    profile: Optional[ContractProfile]
    risks: list[Any]
    obligations: list[Any]
    compliance: list[Any]
    missing_clauses: list[MissingClause]
    playbook_name: Optional[str]
    checklist: Optional[str]
    playbook: list[Any]
    executive_summary: Optional[ExecutiveSummary]
    # Written by parallel branches (and later steps), so they need reducers to merge
    rejected: Annotated[list[RejectedFinding], operator.add]
    errors: Annotated[list[str], operator.add]


REVIEW_KEYS = {"risk": "risks", "obligation": "obligations", "compliance": "compliance"}


def _succeeded(previous: Optional[ContractAnalysis], step: str) -> bool:
    return previous is not None and not any(e.startswith(f"{step}:") for e in previous.errors)


def _rejected_before(previous: ContractAnalysis, category: str) -> list[RejectedFinding]:
    return [r for r in previous.rejected if r.category == category]


_FAILED_RANGE = re.compile(r"clauses (\S+) could not be analysed")


def _keep_earlier(new: list, earlier: list, errors: list[str], clauses: list[Clause]) -> list:
    """New findings, plus the earlier ones for clauses that could not be analysed this time."""
    order = [c.clause_id for c in clauses]
    failed: set[str] = set()
    for error in errors:
        match = _FAILED_RANGE.search(error)
        ids = match.group(1) if match else ""
        # "first-last"; ids can contain "-" themselves (C9-p2), so match them whole
        for i, first in enumerate(order):
            if ids.startswith(f"{first}-") and ids[len(first) + 1 :] in order:
                failed.update(order[i : order.index(ids[len(first) + 1 :]) + 1])
    if not failed:  # can't tell what failed: lose nothing
        return [*new, *(f for f in earlier if f not in new)]
    return [*new, *(f for f in earlier if f.clause_id in failed and f not in new)]


def build_pipeline(
    reviewers: dict[str, Reviewer],
    classifier: Any = None,
    missing_detector: Any = None,
    summarizer: Any = None,
    playbook_reviewer: Any = None,
):
    """reviewers maps 'risk' / 'obligation' / 'compliance' to an agent with .review()."""
    missing = set(REVIEW_KEYS) - set(reviewers)
    if missing:
        raise ValueError(f"Missing reviewers: {sorted(missing)}")

    def extract(state: PipelineState) -> dict:
        clauses = extract_clauses(state["text"])
        if not clauses:
            return {"clauses": [], "errors": ["No clauses could be extracted from the document"]}
        return {"clauses": clauses}

    def classify(state: PipelineState) -> dict:
        clauses = state.get("clauses") or []
        if classifier is None or not clauses:
            return {"profile": None}
        previous = state.get("previous")
        if _succeeded(previous, "classifier") and previous.profile:
            return {"profile": previous.profile}
        profile, errors = classifier.classify(clauses)
        return {"profile": profile, "errors": errors}

    def make_review_node(category: str):
        def node(state: PipelineState) -> dict:
            clauses = state.get("clauses") or []
            if not clauses:
                return {REVIEW_KEYS[category]: []}
            previous = state.get("previous")
            if _succeeded(previous, category):
                return {
                    REVIEW_KEYS[category]: getattr(previous, REVIEW_KEYS[category]),
                    "rejected": _rejected_before(previous, category),
                }
            # obligations are facts about both parties; the other reviews take our side
            party = None if category == "obligation" else state.get("party")
            findings, errors = reviewers[category].review(
                clauses, profile=profile_to_text(state.get("profile"), party)
            )
            if previous and errors:
                earlier = getattr(previous, REVIEW_KEYS[category])
                findings = _keep_earlier(findings, earlier, errors, clauses)
            return {REVIEW_KEYS[category]: findings, "errors": errors}

        return node

    def find_missing(state: PipelineState) -> dict:
        clauses = state.get("clauses") or []
        if missing_detector is None or not clauses:
            return {"missing_clauses": []}
        previous = state.get("previous")
        if _succeeded(previous, "missing_clauses"):
            return {
                "missing_clauses": previous.missing_clauses,
                "checklist": previous.checklist,
                "rejected": _rejected_before(previous, "missing_clause"),
            }
        profile = state.get("profile")
        checklist = pick_checklist(profile.contract_type if profile else None)
        items, rejected, errors = missing_detector.detect(
            clauses,
            profile_to_text(profile, state.get("party")),
            **({"checklist": checklist.items} if checklist else {}),
        )
        if previous and errors and not items:
            items = previous.missing_clauses
        return {
            "missing_clauses": items,
            "checklist": checklist.name if checklist else None,
            "rejected": rejected,
            "errors": errors,
        }

    def check_playbook(state: PipelineState) -> dict:
        clauses = state.get("clauses") or []
        if playbook_reviewer is None or not clauses:
            return {"playbook_name": None, "playbook": []}
        previous = state.get("previous") if state.get("reuse_playbook") else None
        done = {f.rule_id: f for f in previous.playbook} if previous else {}
        if done and _succeeded(previous, "playbook"):
            return {
                "playbook_name": previous.playbook_name,
                "playbook": previous.playbook,
                "rejected": _rejected_before(previous, "playbook"),
            }
        name, findings, errors = playbook_reviewer.review(
            clauses,
            state.get("profile"),
            profile_to_text(state.get("profile")),
            **({"done": done} if done else {}),
            **({"playbook": state["custom_playbook"]} if state.get("custom_playbook") else {}),
        )
        earlier = state.get("previous")
        if errors and not findings and earlier and earlier.playbook:
            return {
                "playbook_name": earlier.playbook_name,
                "playbook": earlier.playbook,
                "playbook_key": earlier.playbook_key,
                "errors": errors,
            }
        return {
            "playbook_name": name,
            "playbook": findings,
            "rejected": _rejected_before(previous, "playbook") if done else [],
            "errors": errors,
        }

    def verify(state: PipelineState) -> dict:
        clauses = state.get("clauses") or []
        update: dict[str, Any] = {}
        rejected: list[RejectedFinding] = []
        for category, key in REVIEW_KEYS.items():
            kept, dropped = verify_findings(category, state.get(key) or [], clauses)
            update[key] = kept
            rejected.extend(dropped)
        kept, dropped = verify_playbook_findings(state.get("playbook") or [], clauses)
        update["playbook"] = kept
        rejected.extend(dropped)
        update["rejected"] = rejected
        return update

    def summarize(state: PipelineState) -> dict:
        if summarizer is None or not state.get("clauses"):
            return {"executive_summary": None}
        previous = state.get("previous")
        if _succeeded(previous, "summary") and previous.executive_summary:
            keys = [*REVIEW_KEYS.values(), "missing_clauses", "playbook", "profile"]
            if all(state.get(k) == getattr(previous, k) for k in keys):
                return {"executive_summary": previous.executive_summary}
        summary, errors = summarizer.summarize(
            state, profile_to_text(state.get("profile"), state.get("party"))
        )
        return {"executive_summary": summary, "errors": errors}

    branches = [f"{c}_review" for c in REVIEW_KEYS] + ["missing_clauses", "playbook_review"]

    graph = StateGraph(PipelineState)
    graph.add_node("extract_clauses", extract)
    graph.add_node("classify", classify)
    graph.add_node("missing_clauses", find_missing)
    graph.add_node("playbook_review", check_playbook)
    graph.add_node("verify", verify)
    graph.add_node("summarize", summarize)
    graph.add_edge(START, "extract_clauses")
    graph.add_edge("extract_clauses", "classify")
    for category in REVIEW_KEYS:
        graph.add_node(f"{category}_review", make_review_node(category))
    for branch in branches:
        graph.add_edge("classify", branch)
    graph.add_edge(branches, "verify")  # waits for every branch
    graph.add_edge("verify", "summarize")
    graph.add_edge("summarize", END)
    return graph.compile()
