"""Draft redlines from a finished review.

Issues come from the verified review (playbook gaps, High/Medium risks and compliance issues,
missing clauses). They are grouped by clause, and one LLM call per clause drafts exact edits;
one more call drafts any missing clauses. Every edit's "original" text must be found in the
clause, otherwise it is skipped, so the Word file never gets a change it can't anchor.
"""

from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Optional

from loguru import logger

from apps.api.ai.pipeline.contract_steps import strip_fences
from apps.api.ai.prompts.redline_prompts import (
    CLAUSE_REDLINE_PROMPT,
    NEW_CLAUSES_PROMPT,
)
from apps.api.core.llm import invoke_with_retry, structured_output
from apps.api.models.analysis import Clause, ContractAnalysis
from apps.api.models.redline import (
    ClauseEdits,
    NewClause,
    NewClauses,
    PlannedEdit,
    RedlineIssue,
    RedlinePlan,
)
from apps.api.utils.text_utils import find_span

MAX_CLAUSES = 15
MAX_NEW_CLAUSES = 8
MAX_WORKERS = 4
REDLINE_SEVERITIES = {"High", "Medium"}
_RANK = {"High": 0, "Medium": 1, "Low": 2}


def collect_issues(
    analysis: ContractAnalysis,
) -> tuple[dict[str, list[RedlineIssue]], list[RedlineIssue]]:
    """Return (issues by clause_id, topics missing from the contract)."""
    by_clause: dict[str, list[RedlineIssue]] = {}
    missing: list[RedlineIssue] = []

    def add(issue: RedlineIssue) -> None:
        if issue.clause_id:
            by_clause.setdefault(issue.clause_id, []).append(issue)
        else:
            missing.append(issue)

    for f in analysis.playbook:
        severity = f.severity or f.rule_severity
        if f.status in ("deviates", "fallback") and f.clause_id:
            add(
                RedlineIssue(
                    clause_id=f.clause_id,
                    severity=severity,
                    source=f"Playbook: {f.topic} ({f.status})",
                    problem=f.explanation,
                    target=f.suggested_change or f.standard_position,
                )
            )
        elif f.status == "not_addressed" and severity in REDLINE_SEVERITIES:
            add(
                RedlineIssue(
                    severity=severity,
                    source=f"Playbook: {f.topic} (not addressed)",
                    problem=f.explanation,
                    target=f.standard_position,
                )
            )
        # needs_review results are unverified, so they are left for a human

    for r in analysis.risks:
        if r.risk_level in REDLINE_SEVERITIES:
            add(
                RedlineIssue(
                    clause_id=r.clause_id,
                    severity=r.risk_level,
                    source=f"Risk: {r.risk_type} ({r.risk_level})",
                    problem=r.explanation,
                    target=r.recommendation,
                )
            )
    for c in analysis.compliance:
        if c.severity in REDLINE_SEVERITIES:
            add(
                RedlineIssue(
                    clause_id=c.clause_id,
                    severity=c.severity,
                    source=f"Compliance: {c.regulation} ({c.severity})",
                    problem=c.issue,
                    target=c.recommendation,
                )
            )
    for m in analysis.missing_clauses:
        if m.importance in REDLINE_SEVERITIES:
            add(
                RedlineIssue(
                    severity=m.importance,
                    source=f"Missing clause: {m.clause_name} ({m.importance})",
                    problem=m.why_it_matters,
                    target=m.suggested_wording,
                )
            )
    return by_clause, missing


def render_issues(issues: list[RedlineIssue]) -> str:
    """One line per issue (internal newlines collapsed), with prompt fence tags removed."""
    lines = [
        " ".join(f"- [{i.source}] Problem: {i.problem} | Wanted: {i.target}".split())
        for i in issues
    ]
    return strip_fences("\n".join(lines))


class RedlineDrafter:
    def __init__(self, llm: Any, max_workers: int = MAX_WORKERS):
        self.clause_llm = structured_output(llm, ClauseEdits)
        self.new_clause_llm = structured_output(llm, NewClauses)
        self.max_workers = max_workers

    def _draft_clause(
        self, clause: Clause, issues: list[RedlineIssue], profile: str
    ) -> tuple[list[PlannedEdit], list[str]]:
        result: ClauseEdits = invoke_with_retry(
            self.clause_llm,
            CLAUSE_REDLINE_PROMPT.format(
                profile=profile,
                issues=render_issues(issues),
                clause_id=clause.clause_id,
                clause=strip_fences(clause.text),
            ),
        )
        sources = "; ".join(dict.fromkeys(i.source for i in issues))
        planned: list[PlannedEdit] = []
        skipped: list[str] = []
        taken: list[tuple[int, int]] = []
        for edit in result.edits:
            span = find_span(clause.text, edit.original)
            if span is None:
                skipped.append(
                    f"{clause.clause_id}: suggested edit quoted text not found in the clause"
                )
                continue
            if " ".join(edit.replacement.split()) == " ".join(
                clause.text[span[0] : span[1]].split()
            ):
                continue  # no-op edit
            if any(span[0] < end and start < span[1] for start, end in taken):
                skipped.append(f"{clause.clause_id}: overlapping edit dropped")
                continue
            taken.append(span)
            planned.append(
                PlannedEdit(
                    clause_id=clause.clause_id,
                    original=clause.text[span[0] : span[1]],
                    replacement=edit.replacement.strip(),
                    comment=f"{sources}. {edit.reason}".strip(),
                )
            )
        return planned, skipped

    def _draft_new_clauses(
        self, missing: list[RedlineIssue], profile: str
    ) -> tuple[list[NewClause], list[str]]:
        missing = sorted(missing, key=lambda i: _RANK.get(i.severity, 3))
        try:
            result: NewClauses = invoke_with_retry(
                self.new_clause_llm,
                NEW_CLAUSES_PROMPT.format(
                    profile=profile,
                    issues=render_issues(missing),
                    max_clauses=MAX_NEW_CLAUSES,
                ),
            )
            return result.clauses[:MAX_NEW_CLAUSES], []
        except Exception as exc:
            logger.warning(f"new clause drafting failed: {exc}")
            # fall back to the wording the missing-clause detector already suggested
            fallback = [
                NewClause(
                    heading=i.source.split(": ", 1)[-1].rsplit(" (", 1)[0],
                    text=i.target,
                    reason=i.problem,
                )
                for i in missing
                if i.source.startswith("Missing clause")
            ][:MAX_NEW_CLAUSES]
            return fallback, [
                f"redline: new clauses could not be drafted ({type(exc).__name__}); used suggested wording"
            ]

    def plan(
        self,
        analysis: ContractAnalysis,
        clauses: list[Clause],
        profile: str,
        progress: Optional[Callable[..., None]] = None,
    ) -> RedlinePlan:
        """progress(message, failed) is called as each clause (and the new-clause step) is drafted."""
        by_clause, missing = collect_issues(analysis)
        clause_by_id = {c.clause_id: c for c in clauses}
        order = {c.clause_id: i for i, c in enumerate(clauses)}
        plan = RedlinePlan()

        unknown = [cid for cid in by_clause if cid not in clause_by_id]
        for cid in unknown:
            plan.skipped.append(f"{cid}: clause no longer matches the document text")
            del by_clause[cid]

        ranked = sorted(
            by_clause,
            key=lambda cid: (
                min(_RANK.get(i.severity, 3) for i in by_clause[cid]),
                order[cid],
            ),
        )
        for cid in ranked[MAX_CLAUSES:]:
            plan.skipped.append(
                f"{cid}: not redlined (limit of {MAX_CLAUSES} clauses per run)"
            )
        chosen = sorted(ranked[:MAX_CLAUSES], key=order.get)
        profile = strip_fences(profile)

        def work(cid: str):
            try:
                edits, skipped = self._draft_clause(
                    clause_by_id[cid], by_clause[cid], profile
                )
                return edits, skipped, None
            except Exception as exc:
                logger.warning(f"redline for {cid} failed: {exc}")
                return (
                    [],
                    [],
                    f"redline: clause {cid} could not be drafted ({type(exc).__name__})",
                )

        with ThreadPoolExecutor(max_workers=self.max_workers) as pool:
            for cid, (edits, skipped, error) in zip(
                chosen, pool.map(work, chosen), strict=True
            ):
                plan.edits.extend(edits)
                plan.skipped.extend(skipped)
                if error:
                    plan.errors.append(error)
                if progress:
                    progress(
                        f"Drafted changes for {clause_by_id[cid].heading[:60]}",
                        failed=bool(error),
                    )

        if missing:
            plan.additions, errors = self._draft_new_clauses(missing, profile)
            plan.errors.extend(errors)
            if progress:
                progress(
                    f"Drafted {len(plan.additions)} missing clauses",
                    failed=bool(errors),
                )
        return plan

    @staticmethod
    def count_steps(analysis: ContractAnalysis, clauses: list[Clause]) -> int:
        """How many progress messages plan() will send (for a progress bar)."""
        by_clause, missing = collect_issues(analysis)
        ids = {c.clause_id for c in clauses}
        known = sum(1 for cid in by_clause if cid in ids)
        return min(known, MAX_CLAUSES) + (1 if missing else 0)
