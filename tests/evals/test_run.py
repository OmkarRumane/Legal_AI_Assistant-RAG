import pytest

from apps.api.ai.chunking.clause_extractor import extract_clauses
from apps.api.ai.pipeline.question_answerer import FULL_TEXT_LIMIT
from evals.dataset import CONTRACTS
from evals.run import gold_id, retrieval_scores, score_answer


@pytest.mark.parametrize("contract", CONTRACTS, ids=lambda c: c.name)
def test_dataset_is_long_enough_and_every_answer_has_a_clause(contract):
    clauses = extract_clauses(contract.text())
    assert sum(len(c.text) for c in clauses) > FULL_TEXT_LIMIT
    assert len(clauses) == len(contract.clauses) + 1  # preamble
    for question in contract.questions:
        if question.heading:
            assert gold_id(clauses, question.heading)


def test_scores():
    scores = retrieval_scores([1, 2, None, 5])
    assert (scores["hit@1"], scores["hit@3"], scores["hit@6"]) == (0.25, 0.5, 0.75)
    assert scores["mrr"] == pytest.approx((1 + 0.5 + 0.2) / 4)
    assert score_answer(None, "not_in_contract", []) == "correct"
    assert score_answer(None, "answered", ["C1"]) == "made_up"
    assert score_answer("C2", "answered", ["C1"]) == "wrong_clause"
    assert score_answer("C2", "unverified", []) == "unverified"
