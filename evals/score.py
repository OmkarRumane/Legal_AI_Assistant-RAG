"""Score a saved review against an answer key.

    uv run python -m evals.score <analysis.json> [--key evals/services_agreement.json]

Risks match on the quoted sentence, so clause numbering does not matter. Findings that match
nothing in the key are listed for a person to check; they are not counted as wrong.
"""

import argparse
import json
import re
import sys
from pathlib import Path

DEFAULT_KEY = Path(__file__).with_name("services_agreement.json")


def _norm(text: str) -> str:
    text = text.lower().replace("\u2019", "'")
    text = re.sub(r"[\u2010-\u2015]", "-", text)
    return re.sub(r"\s+", " ", text).strip(" .\"'")


def _same_sentence(excerpt: str, quote: str) -> bool:
    a, b = _norm(excerpt), _norm(quote)
    return len(a) >= 20 and (a in b or b in a)


def score(analysis: dict, key: dict) -> dict:
    """Per category: found (of total), the expected items missed, and unmatched findings.
    A category with no results in the review is left out: it did not run."""
    result = {}
    if risks := analysis.get("risks"):
        quotes = {r["name"]: [r["quote"], r.get("also", r["quote"])] for r in key["risks"]}
        matched = {
            name: [f for f in risks if any(_same_sentence(f["excerpt"], q) for q in wanted)]
            for name, wanted in quotes.items()
        }
        used = [f for found in matched.values() for f in found]
        result["risks"] = _part(
            [n for n, found in matched.items() if not found],
            len(quotes),
            [f"{f['clause_id']} {f['risk_type']}" for f in risks if f not in used],
        )
    for category, fields in (
        ("compliance", ("regulation", "issue")),
        ("missing_clauses", ("clause_name",)),
    ):
        if findings := analysis.get(category):
            texts = [_norm(" ".join(f[x] for x in fields)) for f in findings]
            missed = [
                e["name"] for e in key[category]
                if not any(word in t for word in e["any"] for t in texts)
            ]
            result[category] = _part(missed, len(key[category]), [])
    if playbook := analysis.get("playbook"):
        got = {f["rule_id"]: f["status"] for f in playbook}
        checked = {r: s for r, s in key["playbook"].items() if r in got}
        missed = [
            f"{r}: said {got[r]}, should be {s}" for r, s in checked.items() if got[r] != s
        ]
        result["playbook"] = _part(missed, len(checked), [])
    return result


def _part(missed: list, total: int, unmatched: list) -> dict:
    return {"found": total - len(missed), "total": total, "missed": missed, "unmatched": unmatched}


def main() -> None:
    parser = argparse.ArgumentParser(description="Score a saved review against an answer key.")
    parser.add_argument("analysis", type=Path)
    parser.add_argument("--key", type=Path, default=DEFAULT_KEY)
    args = parser.parse_args()
    sys.stdout.reconfigure(errors="replace")
    result = score(
        json.loads(args.analysis.read_text(encoding="utf-8")),
        json.loads(args.key.read_text(encoding="utf-8")),
    )
    for category in ("risks", "compliance", "missing_clauses", "playbook"):
        if category not in result:
            print(f"{category}: not run")
            continue
        part = result[category]
        print(f"{category}: {part['found']}/{part['total']}")
        for item in part["missed"]:
            print(f"  missed: {item}")
        for item in part["unmatched"]:
            print(f"  check by hand: {item}")


if __name__ == "__main__":
    main()
