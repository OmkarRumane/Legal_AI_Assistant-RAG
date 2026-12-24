"""Verifier: keep only findings whose quoted excerpt really appears in the contract.

This is the main guard against hallucinated findings.
- Matching ignores case, whitespace, quote/dash styles and words hyphenated across PDF lines.
- Quotes shortened with "..." / "…" match if every piece appears in that order.
- Quotes must be long enough to be meaningful (MIN_EXCERPT_CHARS and MIN_EXCERPT_WORDS).
- If the quote is in a different clause than cited, the citation is corrected only when
  exactly one clause contains it; otherwise the finding is rejected as ambiguous.
"""

import re
from typing import Any

from apps.api.models.analysis import Clause, RejectedFinding

MIN_EXCERPT_CHARS = 20
MIN_EXCERPT_WORDS = 3

_TRANSLATE = str.maketrans({"“": '"', "”": '"', "‘": "'", "’": "'", "–": "-", "—": "-", " ": " "})
_ELLIPSIS = re.compile(r"\.{3,}|…")


def _normalize(text: str) -> str:
    text = text.translate(_TRANSLATE)
    text = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", text)  # "liabil-\nity" -> "liability"
    text = re.sub(r"\s+", " ", text.lower())
    return text.strip(" .;:,\"'")


def _pieces(excerpt: str) -> list[str]:
    return [p for p in (_normalize(part) for part in _ELLIPSIS.split(excerpt)) if p]


def _contains_in_order(text: str, pieces: list[str]) -> bool:
    position = 0
    for piece in pieces:
        found = text.find(piece, position)
        if found < 0:
            return False
        position = found + len(piece)
    return True


def verify_findings(
    category: str, findings: list[Any], clauses: list[Clause]
) -> tuple[list[Any], list[RejectedFinding]]:
    normalized = {c.clause_id: _normalize(c.text) for c in clauses}
    kept: list[Any] = []
    rejected: list[RejectedFinding] = []

    for finding in findings:
        pieces = _pieces(finding.excerpt)
        joined = " ".join(pieces)

        if len(joined) < MIN_EXCERPT_CHARS or len(joined.split()) < MIN_EXCERPT_WORDS:
            reason = "excerpt too short to verify"
        elif _contains_in_order(normalized.get(finding.clause_id, ""), pieces):
            kept.append(finding)
            continue
        else:
            matches = [cid for cid, text in normalized.items() if _contains_in_order(text, pieces)]
            if len(matches) == 1:
                kept.append(finding.model_copy(update={"clause_id": matches[0]}))
                continue
            reason = (
                "excerpt found in several clauses; citation is ambiguous"
                if matches
                else "excerpt not found in the contract"
            )

        rejected.append(
            RejectedFinding(
                category=category,
                clause_id=finding.clause_id,
                excerpt=finding.excerpt,
                reason=reason,
            )
        )

    return kept, rejected


def verify_playbook_findings(
    findings: list[Any], clauses: list[Clause]
) -> tuple[list[Any], list[RejectedFinding]]:
    """Check the quote behind each playbook result.

    Results based on the topic being absent need no quote. Any other result whose quote is
    missing or not in the contract is NOT dropped (that would hide a possible High gap): it is
    downgraded to "needs_review" with the rule's severity, and also listed in rejected.
    """
    kept: list[Any] = []
    rejected: list[RejectedFinding] = []
    for finding in findings:
        if finding.based_on_absence or finding.status in ("not_addressed", "needs_review"):
            kept.append(finding)
            continue

        reason = None
        if not finding.excerpt or not finding.clause_id:
            reason = f"'{finding.status}' result gave no quote from the contract"
        else:
            verified, dropped = verify_findings("playbook", [finding], clauses)
            if verified:
                kept.append(verified[0])
                continue
            reason = dropped[0].reason

        rejected.append(
            RejectedFinding(
                category="playbook",
                clause_id=finding.clause_id or "-",
                excerpt=finding.excerpt or finding.topic,
                reason=reason,
            )
        )
        kept.append(
            finding.model_copy(
                update={
                    "status": "needs_review",
                    "severity": finding.rule_severity,
                    "clause_id": None,
                    "excerpt": None,
                    "explanation": (
                        f"The AI said '{finding.status}' but its quote could not be verified "
                        f"({reason}). Check this topic manually. AI note: {finding.explanation}"
                    ),
                }
            )
        )
    return kept, rejected
