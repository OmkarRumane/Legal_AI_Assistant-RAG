"""Single-call pipeline steps: classifier, missing-clause detector and executive summary.

Each step makes one structured LLM call and returns (result_or_None, errors). A failure is
reported in errors rather than stopping the pipeline.
"""

import json
import re
from typing import Any

from loguru import logger

from apps.api.ai.pipeline.review_agent import render_clauses
from apps.api.core.llm import invoke_with_retry, structured_output
from apps.api.models.analysis import (
    Clause,
    ContractProfile,
    ExecutiveSummary,
    MissingClause,
    RejectedFinding,
)

PROFILE_MAX_CHARS = 6000
PROFILE_KEY_CLAUSE_CHARS = 3000
# The summary digest is one call, so an oversized one doesn't just run slow - a low-tier Groq
# account has a small per-minute token budget shared by the whole review, and a single request
# over that budget fails outright (413 Payload Too Large) no matter how many times it's retried.
# The summary only needs the gist of the worst issues (already sorted most-severe-first), not
# every finding verbatim, so both the count per category and each field's length are capped.
# Contract text sent to the missing-clause check, which has to see every clause in one call.
OUTLINE_MAX_CHARS = 12000
MIN_PREVIEW_CHARS = 160
MIN_SENTENCE_CHARS = 40
MAX_SUMMARY_FINDINGS = 8
MAX_SUMMARY_FIELD_CHARS = 160

_KEY_CLAUSE = re.compile(
    r"govern|applicable law|jurisdiction|arbitrat|\bterm\b|effective date|commence",
    re.IGNORECASE,
)


class _StructuredStep:
    def __init__(self, name: str, prompt: str, schema: type, llm: Any):
        self.name = name
        self.prompt = prompt
        self.structured_llm = structured_output(llm, schema)

    def _call(self, **fields: str) -> tuple[Any, list[str]]:
        try:
            prompt = self.prompt.format(**fields)
            return invoke_with_retry(self.structured_llm, prompt), []
        except Exception as exc:  # LLM/network/validation error
            logger.warning(f"{self.name} step failed: {exc}")
            return None, [f"{self.name}: step failed ({type(exc).__name__})"]


def profile_to_text(profile: ContractProfile | None, party: str | None = None) -> str:
    """Rendered for prompts. Values come from contract text or the user, so prompt fence tags
    are removed. party is the side the review is written for."""
    text = "Unknown" if profile is None else _profile_lines(profile)
    if party and party.strip():
        text += f"\nOur side: {' '.join(party.split())}"
    return strip_fences(text)


def _profile_lines(profile: ContractProfile) -> str:
    parties = ", ".join(f"{p.name} ({p.role})" for p in profile.parties) or "not stated"
    return "\n".join(
        [
            f"Type: {profile.contract_type}",
            f"Purpose: {profile.summary}",
            f"Parties: {parties}",
            f"Governing law: {profile.governing_law or 'not stated'}",
            f"Jurisdiction / seat: {profile.jurisdiction or 'not stated'}",
            f"Effective date: {profile.effective_date or 'not stated'}",
            f"Term: {profile.term or 'not stated'}",
        ]
    )


def select_profile_clauses(clauses: list[Clause]) -> list[Clause]:
    """Clauses about governing law, jurisdiction or term first, then the opening clauses.

    Kept in document order. Governing law usually sits near the end, so it is picked first
    and the size budget can't push it out.
    """
    chosen: set[str] = set()
    extra = 0
    for clause in clauses:
        if _KEY_CLAUSE.search(clause.heading) or _KEY_CLAUSE.search(clause.text[:300]):
            if extra + len(clause.text) <= PROFILE_KEY_CLAUSE_CHARS:
                chosen.add(clause.clause_id)
                extra += len(clause.text)

    size = 0
    for index, clause in enumerate(clauses):
        if clause.clause_id in chosen:
            continue
        if size + len(clause.text) > PROFILE_MAX_CHARS and index > 0:
            continue
        chosen.add(clause.clause_id)
        size += len(clause.text)
        if size >= PROFILE_MAX_CHARS:
            break
    return [c for c in clauses if c.clause_id in chosen]


class ContractClassifier(_StructuredStep):
    def classify(
        self, clauses: list[Clause]
    ) -> tuple[ContractProfile | None, list[str]]:
        return self._call(clauses=render_clauses(select_profile_clauses(clauses)))


# The model sometimes reports a clause as "missing" when the contract has it under a heading.
# A claim is dropped only if ONE clause heading contains every significant word of the missing
# clause's name (compared by word stem, plus a few synonyms). "Governing Law" is dropped when
# there is a "12. Governing Law" heading, but "Termination for Convenience" is kept when the
# only heading is "Termination". Body text is not used: generic words there cause false drops.
_STOPWORDS = {
    "clause",
    "clauses",
    "provision",
    "provisions",
    "the",
    "of",
    "and",
    "or",
    "for",
    "a",
    "an",
    "on",
    "to",
    "in",
    "by",
    "with",
    "missing",
    "section",
    "terms",
}
_SYNONYMS = {
    "dispute": {"arbitr", "disput"},
    "resolution": {"resolu", "arbitr"},
    "governing": {"govern", "applic"},
    "law": {"law", "laws"},
    "indemnity": {"indemn"},
    "confidentiality": {"confid", "non-di"},
}


def _stems(text: str) -> set[str]:
    return {
        w[:6] for w in re.findall(r"[a-z][a-z-]+", text.lower()) if w not in _STOPWORDS
    }


def _name_terms(name: str) -> list[set[str]]:
    terms = []
    for word in re.findall(r"[a-z][a-z-]+", name.lower()):
        if word in _STOPWORDS:
            continue
        terms.append(_SYNONYMS.get(word, set()) | {word[:6]})
    return terms


def drop_present_clauses(
    items: list[MissingClause], clauses: list[Clause]
) -> tuple[list[MissingClause], list[RejectedFinding]]:
    headings = [(c.clause_id, c.heading, _stems(c.heading)) for c in clauses]
    kept, rejected = [], []
    for item in items:
        terms = _name_terms(item.clause_name)
        match = next(
            (
                (cid, heading)
                for cid, heading, stems in headings
                if terms and all(term & stems for term in terms)
            ),
            None,
        )
        if match:
            rejected.append(
                RejectedFinding(
                    category="missing_clause",
                    clause_id=match[0],
                    excerpt=item.clause_name,
                    reason=f"contract already has a clause headed '{match[1]}'",
                )
            )
        else:
            kept.append(item)
    return kept, rejected


_FENCE = re.compile(r"</?\s*(contract|findings|profile|question)\s*>", re.IGNORECASE)


def strip_fences(text: str) -> str:
    return _FENCE.sub("[removed-tag]", text)


def _shares(lengths: list[int], budget: int) -> list[int]:
    """Split the budget between clauses; what short ones don't need goes to longer ones."""
    shares = [0] * len(lengths)
    order = sorted(range(len(lengths)), key=lengths.__getitem__)
    for done, index in enumerate(order):
        shares[index] = min(lengths[index], budget // (len(order) - done))
        budget -= shares[index]
    return [max(share, MIN_PREVIEW_CHARS) for share in shares]


def _abridge(text: str, limit: int) -> str:
    """The text if it fits, else the opening words of its sentences, so a topic raised late in
    a long clause still shows. With too many sentences to fit, they are sampled evenly from
    the first to the last."""
    if len(text) <= limit:
        return text
    gap = " … "
    sentences = re.split(r"(?<=[.;:])\s+", text)
    each = max(limit // len(sentences) - len(gap), MIN_SENTENCE_CHARS)
    fits = max((limit + len(gap)) // (each + len(gap)), 2)
    if len(sentences) > fits:
        step = (len(sentences) - 1) / (fits - 1)
        sentences = [sentences[round(i * step)] for i in range(fits)]
    return gap.join(s[:each] for s in sentences)


def render_clause_outline(clauses: list[Clause], budget: int = OUTLINE_MAX_CHARS) -> str:
    """One line per clause: id, heading and as much of its text as the budget allows
    (untrusted text is de-fenced)."""
    texts = [re.sub(r"\s+", " ", c.text) for c in clauses]
    lines = []
    for c, text, share in zip(clauses, texts, _shares([len(t) for t in texts], budget)):
        preview = _abridge(text, share)
        lines.append(
            f"[{c.clause_id}] {c.heading}" + (f" :: {preview}" if preview else "")
        )
    return _FENCE.sub("[removed-tag]", "\n".join(lines))


class MissingClauseDetector(_StructuredStep):
    def detect(
        self, clauses: list[Clause], profile: str, checklist: list[str] | None = None
    ) -> tuple[list[MissingClause], list[RejectedFinding], list[str]]:
        result, errors = self._call(
            clauses=render_clause_outline(clauses),
            profile=profile,
            checklist="\n".join(f"- {item}" for item in checklist or []) or "none",
        )
        if result is None:
            return [], [], errors
        kept, rejected = drop_present_clauses(result.items, clauses)
        return kept, rejected, errors


def _shrink(row: dict) -> dict:
    """Drop the verbatim quote (the summary only needs clause_id, per its prompt) and cap
    every remaining text field, so one finding can't blow the whole digest's size budget."""
    shrunk = {}
    for key, value in row.items():
        if key == "excerpt":
            continue
        if isinstance(value, str) and len(value) > MAX_SUMMARY_FIELD_CHARS:
            value = value[: MAX_SUMMARY_FIELD_CHARS - 1].rstrip() + "…"
        shrunk[key] = value
    return shrunk


def findings_digest(state: dict[str, Any]) -> str:
    """Compact JSON of verified findings for the summary, most severe first, capped."""
    order = {"High": 0, "Medium": 1, "Low": 2}

    def dump(items: list[Any], level_field: str | None) -> list[dict]:
        rows = [i.model_dump() for i in items]
        if level_field:
            rows.sort(key=lambda r: order.get(r.get(level_field), 3))
        return [_shrink(row) for row in rows[:MAX_SUMMARY_FINDINGS]]

    digest = {
        "risks": dump(state.get("risks") or [], "risk_level"),
        "compliance": dump(state.get("compliance") or [], "severity"),
        "missing_clauses": dump(state.get("missing_clauses") or [], "importance"),
        "obligations": dump(state.get("obligations") or [], None),
        "playbook_gaps": dump(
            [f for f in state.get("playbook") or [] if f.status != "meets"], "severity"
        ),
    }
    return _FENCE.sub("[removed-tag]", json.dumps(digest, ensure_ascii=False, indent=1))


class ExecutiveSummarizer(_StructuredStep):
    def summarize(
        self, state: dict[str, Any], profile: str
    ) -> tuple[ExecutiveSummary | None, list[str]]:
        return self._call(findings=findings_digest(state), profile=profile)
