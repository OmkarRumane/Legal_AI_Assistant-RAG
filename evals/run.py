"""Score clause retrieval, and optionally the AI answers, on the made-up contracts.

uv run python -m evals.run              retrieval only (local, no Groq key)
uv run python -m evals.run --answers    also asks Groq and scores the answers
"""

import argparse
import json
import tempfile
from collections import Counter

from apps.api.ai.chunking.clause_extractor import extract_clauses
from apps.api.ai.pipeline.question_answerer import (
    MAX_SELECTED_CLAUSES,
    QuestionAnswerer,
)
from apps.api.ai.rag import embeddings
from apps.api.ai.rag.clause_index import ClauseIndex
from apps.api.models.analysis import Clause
from evals.dataset import CONTRACTS, Contract


def gold_id(clauses: list[Clause], heading: str) -> str:
    return next(c.clause_id for c in clauses if c.heading.split(". ", 1)[-1] == heading)


def retrieval_scores(ranks: list[int | None]) -> dict[str, float]:
    """ranks: 1-based position of the right clause, None if it was not retrieved."""
    total = len(ranks)
    return {
        "hit@1": sum(r == 1 for r in ranks) / total,
        "hit@3": sum(r is not None and r <= 3 for r in ranks) / total,
        f"hit@{MAX_SELECTED_CLAUSES}": sum(r is not None for r in ranks) / total,
        "mrr": sum(1 / r for r in ranks if r) / total,
    }


def score_answer(expected: str | None, status: str, cited: list[str]) -> str:
    if expected is None:
        return "correct" if status == "not_in_contract" else "made_up"
    if status == "answered":
        return "correct" if expected in cited else "wrong_clause"
    return "missed" if status == "not_in_contract" else "unverified"


def evaluate(contract: Contract, index: ClauseIndex, answerer: QuestionAnswerer | None):
    clauses = extract_clauses(contract.text())
    ranks, outcomes = [], []
    for question in contract.questions:
        expected = gold_id(clauses, question.heading) if question.heading else None
        if expected:
            found = index.search(
                contract.name, question.text, clauses, MAX_SELECTED_CLAUSES
            )
            ids = [c.clause_id for c in found]
            rank = ids.index(expected) + 1 if expected in ids else None
            ranks.append(rank)
            if rank != 1:
                print(f"  rank {rank}: {question.text} (want {question.heading})")
        if answerer:
            answer = answerer.answer(contract.name, question.text, clauses, "Unknown")
            outcome = score_answer(
                expected, answer.status, [c.clause_id for c in answer.citations]
            )
            outcomes.append(outcome)
            if outcome != "correct":
                print(f"  {outcome}: {question.text} -> {answer.answer}")
    return ranks, outcomes


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--answers", action="store_true", help="also score Groq answers"
    )
    args = parser.parse_args()

    answerer = None
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        index = ClauseIndex(folder, embeddings.embed_passages, embeddings.embed_query)
        if args.answers:
            from apps.api.core.llm import get_llm

            answerer = QuestionAnswerer(get_llm(), index)
        all_ranks, all_outcomes = [], []
        for contract in CONTRACTS:
            print(contract.name, flush=True)
            ranks, outcomes = evaluate(contract, index, answerer)
            all_ranks += ranks
            all_outcomes += outcomes

    scores = {k: round(v, 3) for k, v in retrieval_scores(all_ranks).items()}
    print(f"retrieval over {len(all_ranks)} questions: {json.dumps(scores)}")
    if answerer:
        print(
            f"answers over {len(all_outcomes)} questions: {dict(Counter(all_outcomes))}"
        )


if __name__ == "__main__":
    main()
