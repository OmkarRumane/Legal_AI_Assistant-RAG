"""Answer a question about one contract, citing (and verifying) the clauses relied on.

Short contracts are answered from their full text. Longer ones are answered from the clauses
retrieved from this document's vector index (RAG). Every citation's quote must be found in the cited clause; an answer with no
verified citation is marked "unverified" rather than shown as fact.
"""

from typing import Any

from apps.api.ai.pipeline.contract_steps import strip_fences
from apps.api.ai.pipeline.review_agent import render_clauses
from apps.api.ai.pipeline.verifier import verify_findings
from apps.api.ai.prompts.question_prompts import ANSWER_PROMPT
from apps.api.ai.rag.clause_index import ClauseIndex
from apps.api.core.llm import invoke_with_retry, structured_output
from apps.api.models.analysis import Clause
from apps.api.models.question import ContractAnswer, DraftAnswer

FULL_TEXT_LIMIT = 10000  # contracts shorter than this skip retrieval
MAX_SELECTED_CLAUSES = 6
MAX_CONTEXT_CHARS = 12000

NOTHING_RELEVANT = (
    "I couldn't find a clause in this contract that deals with that question."
)


def _limit(clauses: list[Clause], max_chars: int) -> list[Clause]:
    kept, size = [], 0
    for clause in clauses:
        if kept and size + len(clause.text) > max_chars:
            break
        kept.append(clause)
        size += len(clause.text)
    return kept


class QuestionAnswerer:
    def __init__(self, llm: Any, index: ClauseIndex):
        self.answer_llm = structured_output(llm, DraftAnswer)
        self.index = index

    def _select(self, document_id: str, question: str, clauses: list[Clause]) -> list[Clause]:
        if sum(len(c.text) for c in clauses) <= FULL_TEXT_LIMIT:
            return clauses
        return self.index.search(document_id, question, clauses, MAX_SELECTED_CLAUSES)

    def answer(
        self, document_id: str, question: str, clauses: list[Clause], profile: str
    ) -> ContractAnswer:
        question = strip_fences(" ".join(question.split()))
        selected = _limit(self._select(document_id, question, clauses), MAX_CONTEXT_CHARS)
        consulted = [c.clause_id for c in selected]
        if not selected:
            return ContractAnswer(
                question=question, answer=NOTHING_RELEVANT, status="not_in_contract"
            )

        draft: DraftAnswer = invoke_with_retry(
            self.answer_llm,
            ANSWER_PROMPT.format(
                question=question,
                profile=strip_fences(profile),
                clauses=render_clauses(selected),
            ),
        )
        # quotes are checked against the clauses the model actually saw
        verified, _ = verify_findings("question", draft.citations, selected)

        if not draft.answered_from_contract:
            status = "not_in_contract"
            verified = []  # don't show "supporting" quotes next to "not covered"
        elif verified:
            status = "answered"
        else:
            status = "unverified"
        return ContractAnswer(
            question=question,
            answer=draft.answer.strip(),
            status=status,
            citations=verified,
            clauses_consulted=consulted,
        )
