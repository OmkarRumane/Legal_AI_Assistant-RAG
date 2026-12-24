"""Answer questions about one uploaded contract."""

from functools import lru_cache

from pydantic import ValidationError

from apps.api.ai.chunking.clause_extractor import extract_clauses
from apps.api.ai.pipeline.contract_steps import profile_to_text
from apps.api.ai.pipeline.question_answerer import QuestionAnswerer
from apps.api.ai.rag.clause_index import get_clause_index
from apps.api.core.llm import get_llm
from apps.api.db.metadata_store import (
    AnalysisNotFoundError,
    load_analysis,
    load_document,
)
from apps.api.models.analysis import ContractAnalysis
from apps.api.models.question import ContractAnswer


class QuestionService:
    def __init__(self, answerer: QuestionAnswerer):
        self.answerer = answerer

    def ask(self, document_id: str, question: str) -> ContractAnswer:
        """Raises DocumentNotFoundError if the document was never uploaded."""
        document = load_document(document_id)
        clauses = extract_clauses(document["text"])
        profile = "Unknown"
        try:  # a finished review gives useful context (parties, governing law), if there is one
            analysis = ContractAnalysis.model_validate_json(load_analysis(document_id))
            profile = profile_to_text(analysis.profile)
        except (AnalysisNotFoundError, ValidationError):
            pass
        return self.answerer.answer(document_id, question, clauses, profile)


@lru_cache(maxsize=64)
def get_question_service(api_key: str | None = None) -> QuestionService:
    return QuestionService(QuestionAnswerer(get_llm(api_key), get_clause_index()))
