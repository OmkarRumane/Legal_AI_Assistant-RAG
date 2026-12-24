"""Questions about one contract, answered with clause citations."""

from typing import Literal

from pydantic import BaseModel, Field

from apps.api.models.common import LLMOutput


class QuestionRequest(BaseModel):
    question: str = Field(min_length=3, max_length=1000)


class Citation(LLMOutput):
    clause_id: str
    excerpt: str = Field(
        description="Exact quote (one sentence or less) supporting the answer"
    )


class DraftAnswer(LLMOutput):
    answer: str = Field(
        description="Plain-English answer based only on the clauses given"
    )
    answered_from_contract: bool = Field(
        description="False if the clauses do not answer the question"
    )
    citations: list[Citation] = Field(default_factory=list)


class ContractAnswer(BaseModel):
    question: str
    answer: str
    status: Literal["answered", "not_in_contract", "unverified"] = Field(
        description="answered = backed by at least one verified quote; not_in_contract = the "
        "contract doesn't address it; unverified = the model answered but none of its quotes "
        "could be found in the contract, so treat the answer with caution"
    )
    citations: list[Citation] = Field(default_factory=list)
    clauses_consulted: list[str] = Field(default_factory=list)
