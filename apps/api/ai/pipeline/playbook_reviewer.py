"""Playbook reviewer: checks the contract against each rule of the company playbook.

1. The rules are mapped to the clauses that deal with their topic, reading the full text
   of every clause (one call per batch of clauses).
2. One call per mapped rule judges those clauses against the rule's standard and fallback
   positions. These run concurrently. Rules with no matching clause are reported as
   "not_addressed" without an LLM call.

A review uses the playbook sent with it, else the built-in default.
"""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from itertools import zip_longest
from typing import Any, Optional

from loguru import logger

from apps.api.ai.pipeline.contract_steps import strip_fences
from apps.api.ai.pipeline.review_agent import batch_clauses, render_clauses
from apps.api.ai.prompts.playbook_prompts import (
    PLAYBOOK_MAP_PROMPT,
    PLAYBOOK_RULE_PROMPT,
)
from apps.api.core.llm import invoke_with_retry, structured_output
from apps.api.db.playbook_store import load_default_playbook
from apps.api.models.analysis import Clause, ContractProfile
from apps.api.models.playbook import (
    Playbook,
    PlaybookAssessment,
    PlaybookFinding,
    PlaybookRule,
    RuleClauseMap,
)

MAX_CLAUSES_PER_RULE = 4
MAX_RULE_CONTEXT_CHARS = 8000
MAX_WORKERS = 4

NOT_ADDRESSED = "No clause in the contract deals with this topic."
ABSENCE_MEETS = (
    "No clause deals with this topic, which is consistent with our standard position."
)


def _one_line(text: Optional[str]) -> str:
    return " ".join((text or "").split())


def _severity(rule: PlaybookRule, status: str) -> Optional[str]:
    """Deviating or missing = the rule's severity. Meeting only the fallback is an accepted
    compromise, so it is always Low whatever the rule's severity. Meeting the standard = None."""
    if status in ("deviates", "not_addressed", "needs_review"):
        return rule.severity_if_violated
    if status == "fallback":
        return "Low"
    return None


class PlaybookReviewer:
    def __init__(
        self,
        llm: Any,
        playbook_loader: Callable[[], Playbook] = load_default_playbook,
        max_workers: int = MAX_WORKERS,
    ):
        self.map_llm = structured_output(llm, RuleClauseMap)
        self.rule_llm = structured_output(llm, PlaybookAssessment)
        self.playbook_loader = playbook_loader
        self.max_workers = max_workers

    # -- step 1 ---------------------------------------------------------------------------
    def _map_rules(
        self, rules: list[PlaybookRule], clauses: list[Clause], profile: str
    ) -> dict[str, list[str]]:
        rules_text = "\n".join(f"- {r.rule_id}: {_one_line(r.topic)}" for r in rules)
        found: dict[str, list[list[str]]] = {r.rule_id: [] for r in rules}
        for batch in batch_clauses(clauses):
            result = invoke_with_retry(
                self.map_llm,
                PLAYBOOK_MAP_PROMPT.format(
                    profile=profile, rules=rules_text, clauses=render_clauses(batch)
                ),
            )
            valid_ids = {c.clause_id for c in batch}
            for item in result.items:
                if item.rule_id in found:
                    ids = [cid for cid in item.clause_ids if cid in valid_ids]
                    found[item.rule_id].append(ids)
        # take turns between batches, so early clauses can't crowd out later ones
        mapping = {}
        for rule_id, per_batch in found.items():
            turns = [cid for group in zip_longest(*per_batch) for cid in group if cid]
            mapping[rule_id] = list(dict.fromkeys(turns))[:MAX_CLAUSES_PER_RULE]
        return mapping

    # -- step 2 ---------------------------------------------------------------------------
    def _assess_rule(
        self, rule: PlaybookRule, rule_clauses: list[Clause], profile: str
    ) -> PlaybookFinding:
        context: list[Clause] = []
        size = 0
        for clause in rule_clauses:
            if context and size + len(clause.text) > MAX_RULE_CONTEXT_CHARS:
                break
            context.append(clause)
            size += len(clause.text)

        prompt = PLAYBOOK_RULE_PROMPT.format(
            profile=profile,
            topic=_one_line(rule.topic),
            standard=_one_line(rule.standard_position),
            fallback=_one_line(rule.fallback_position)
            or "none: the standard is required",
            clauses=render_clauses(context),
        )
        assessment: PlaybookAssessment = invoke_with_retry(self.rule_llm, prompt)

        if assessment.status == "not_addressed":
            return self._absent(rule)
        return PlaybookFinding(
            rule_id=rule.rule_id,
            topic=rule.topic,
            status=assessment.status,
            severity=_severity(rule, assessment.status),
            rule_severity=rule.severity_if_violated,
            clause_id=assessment.clause_id,
            excerpt=assessment.excerpt,
            standard_position=rule.standard_position,
            explanation=assessment.explanation,
            suggested_change=assessment.suggested_change
            if assessment.status in ("fallback", "deviates")
            else None,
        )

    @staticmethod
    def _absent(rule: PlaybookRule) -> PlaybookFinding:
        status = "meets" if rule.absence_meets else "not_addressed"
        return PlaybookFinding(
            rule_id=rule.rule_id,
            topic=rule.topic,
            status=status,
            severity=_severity(rule, status),
            rule_severity=rule.severity_if_violated,
            based_on_absence=True,
            standard_position=rule.standard_position,
            explanation=ABSENCE_MEETS if rule.absence_meets else NOT_ADDRESSED,
        )

    def review(
        self,
        clauses: list[Clause],
        profile: Optional[ContractProfile],
        profile_text: str,
        done: Optional[dict[str, PlaybookFinding]] = None,
        playbook: Optional[Playbook] = None,
    ) -> tuple[Optional[str], list[PlaybookFinding], list[str]]:
        """Return (playbook_name, findings in rule order, errors).

        Rules in done keep that finding and are not checked again."""
        playbook = playbook or self.playbook_loader()
        contract_type = profile.contract_type if profile else None
        rules = [r for r in playbook.rules if r.applies(contract_type)]
        if not rules or not clauses:
            return playbook.name, [], []

        results: dict[str, PlaybookFinding] = {
            r.rule_id: done[r.rule_id] for r in rules if done and r.rule_id in done
        }
        pending = [r for r in rules if r.rule_id not in results]
        if not pending:
            return playbook.name, [results[r.rule_id] for r in rules], []

        profile_text = strip_fences(profile_text)
        try:
            mapping = self._map_rules(pending, clauses, profile_text)
        except Exception as exc:  # LLM/network/validation error
            logger.warning(f"playbook mapping failed: {exc}")
            return (
                playbook.name,
                list(results.values()),
                [f"playbook: could not match rules to clauses ({type(exc).__name__})"],
            )

        by_id = {c.clause_id: c for c in clauses}
        errors: list[str] = []

        to_assess = []
        for rule in pending:
            if mapping[rule.rule_id]:
                to_assess.append(rule)
            else:
                results[rule.rule_id] = self._absent(rule)

        def assess(rule: PlaybookRule):
            try:
                rule_clauses = [by_id[cid] for cid in mapping[rule.rule_id]]
                return (
                    rule.rule_id,
                    self._assess_rule(rule, rule_clauses, profile_text),
                    None,
                )
            except Exception as exc:
                logger.warning(f"playbook rule {rule.rule_id} failed: {exc}")
                return (
                    rule.rule_id,
                    None,
                    f"playbook: rule '{rule.topic}' could not be checked ({type(exc).__name__})",
                )

        with ThreadPoolExecutor(max_workers=self.max_workers) as pool:
            for rule_id, finding, error in pool.map(assess, to_assess):
                if finding:
                    results[rule_id] = finding
                if error:
                    errors.append(error)

        ordered = [results[r.rule_id] for r in rules if r.rule_id in results]
        return playbook.name, ordered, errors
