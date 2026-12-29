"""
    uv run python -m evals.score <analysis.json> [--key evals/keys/<name>.json]
    uv run python -m evals.score --all [data/processed]

--all: per contract, newest review by generated_at, matched to key by file name; totals printed.

Risks match on the quoted sentence, so clause numbering does not matter. Findings that match
nothing in the key are listed for a person to check; they are not counted as wrong.
"""

import argparse
import json
import re
import sys
from pathlib import Path

DEFAULT_KEY = Path(__file__).with_name("services_agreement.json")
KEY_DIR = Path(__file__).with_name("keys")
REVIEW_DIR = Path(__file__).parents[1] / "data" / "processed"
CATEGORIES = ("risks", "compliance", "missing_clauses", "playbook")


def _norm(text: str) -> str:
    text = text.lower().replace("\u2019", "'")
    text = re.sub(r"[\u2010-\u2015]", "-", text)
    return re.sub(r"\s+", " ", text).strip(" .\"'")


def _same_sentence(excerpt: str, quote: str) -> bool:
    a, b = _norm(excerpt), _norm(quote)
    return len(a) >= 20 and (a in b or b in a)


def _ran(analysis: dict, category: str, step: str) -> bool:
    """Empty counts as ran; any `step:` error marks it failed."""
    if category not in analysis:
        return False
    return not any(e.startswith(f"{step}:") for e in analysis.get("errors", []))


def score(analysis: dict, key: dict) -> dict:
    """Per category: found (of total), the expected items missed, and unmatched findings.
    Category omitted when its step failed, wholly or partly."""
    result = {}
    if _ran(analysis, "risks", "risk"):
        risks = analysis["risks"]
        quotes = {
            r["name"]: [r["quote"], r.get("also", r["quote"])] for r in key["risks"]
        }
        matched = {
            name: [
                f for f in risks if any(_same_sentence(f["excerpt"], q) for q in wanted)
            ]
            for name, wanted in quotes.items()
        }
        used = [f for found in matched.values() for f in found]
        result["risks"] = _part(
            [n for n, found in matched.items() if not found],
            len(quotes),
            [f"{f['clause_id']} {f['risk_type']}" for f in risks if f not in used],
        )
    for category, step, fields in (
        ("compliance", "compliance", ("regulation", "issue")),
        ("missing_clauses", "missing_clauses", ("clause_name",)),
    ):
        if _ran(analysis, category, step):
            texts = [_norm(" ".join(f[x] for x in fields)) for f in analysis[category]]
            missed = [
                e["name"]
                for e in key[category]
                if not any(word in t for word in e["any"] for t in texts)
            ]
            words = [word for e in key[category] for word in e["any"]]
            unmatched = [
                f[fields[0]]
                for f, t in zip(analysis[category], texts)
                if not any(word in t for word in words)
            ]
            result[category] = _part(missed, len(key[category]), unmatched)
    if key.get("playbook") and _ran(analysis, "playbook", "playbook"):
        got = {f["rule_id"]: f["status"] for f in analysis["playbook"]}
        checked = {r: s for r, s in key["playbook"].items() if r in got}
        missed = [
            f"{r}: said {got[r]}, should be {s}"
            for r, s in checked.items()
            if got[r] != s
        ]
        result["playbook"] = _part(missed, len(checked), [])
    return result


def _part(missed: list, total: int, unmatched: list) -> dict:
    return {
        "found": total - len(missed),
        "total": total,
        "missed": missed,
        "unmatched": unmatched,
    }


def load_keys() -> dict:
    """Keyed by `contract` field (file name)."""
    keys = [_load(path) for path in [DEFAULT_KEY, *sorted(KEY_DIR.glob("*.json"))]]
    return {key["contract"]: key for key in keys}


def latest_reviews(folder: Path, names: set) -> dict:
    """Keyed by `filename`, newest by `generated_at`; names with no review absent."""
    latest: dict = {}
    for path in folder.glob("*.analysis.json"):
        analysis = _load(path)
        name = analysis.get("filename")
        if name not in names:
            continue
        current = latest.get(name)
        if current is None or analysis["generated_at"] > current["generated_at"]:
            latest[name] = analysis
    return latest


def totals(results: list) -> dict:
    """`unmatched` is a count here, unlike `_part`."""
    summed = {}
    for category in CATEGORIES:
        parts = [r[category] for r in results if category in r]
        if parts:
            summed[category] = {
                "found": sum(p["found"] for p in parts),
                "total": sum(p["total"] for p in parts),
                "unmatched": sum(len(p["unmatched"]) for p in parts),
            }
    return summed


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _print_result(result: dict) -> None:
    for category in CATEGORIES:
        if category not in result:
            print(f"{category}: not scored")
            continue
        part = result[category]
        print(f"{category}: {part['found']}/{part['total']}")
        for item in part["missed"]:
            print(f"  missed: {item}")
        for item in part["unmatched"]:
            print(f"  check by hand: {item}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Score saved reviews against answer keys."
    )
    parser.add_argument("analysis", type=Path, nargs="?")
    parser.add_argument("--key", type=Path, default=DEFAULT_KEY)
    parser.add_argument("--all", type=Path, nargs="?", const=REVIEW_DIR)
    args = parser.parse_args()
    sys.stdout.reconfigure(errors="replace")
    if args.all is None:
        if args.analysis is None:
            parser.error("give an analysis file or --all")
        _print_result(score(_load(args.analysis), _load(args.key)))
        return
    keys = load_keys()
    reviews = latest_reviews(args.all, set(keys))
    results = []
    for name, key in keys.items():
        print(f"\n== {name}")
        if name not in reviews:
            print("no saved review")
            continue
        result = score(reviews[name], key)
        results.append(result)
        _print_result(result)
    print(f"\n== total over {len(results)} of {len(keys)} contracts")
    for category, part in totals(results).items():
        print(
            f"{category}: {part['found']}/{part['total']}, {part['unmatched']} to check by hand"
        )


if __name__ == "__main__":
    main()
