from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from loguru import logger
from pydantic import BaseModel, Field

from apps.api.api.v1.deps import groq_key
from apps.api.core.llm import key_bucket, resolve_key

from apps.api.db.metadata_store import (
    AnalysisNotFoundError,
    DocumentNotFoundError,
    load_analysis,
    load_document,
)
from apps.api.db.playbook_store import load_default_playbook, playbook_key
from apps.api.models.playbook import Playbook
from apps.api.models.analysis import ContractAnalysis
from apps.api.models.question import ContractAnswer, QuestionRequest
from apps.api.services.contract_review_service import (
    ContractReviewService,
    ReviewFailedError,
    get_contract_review_service,
)
from apps.api.services.jobs import Job, JobManager, get_job_manager
from apps.api.services.question_service import QuestionService, get_question_service

router = APIRouter(prefix="/analysis", tags=["Analysis"])


class ReviewOptions(BaseModel):
    playbook: Optional[Playbook] = None
    party: Optional[str] = Field(
        None,
        max_length=200,
        description="The side you are on, e.g. 'Tenant' or your company's name",
    )


def contract_review_service(api_key: Optional[str] = Depends(groq_key)) -> ContractReviewService:
    try:
        return get_contract_review_service(api_key)
    except RuntimeError as exc:  # e.g. GROQ_API_KEY missing
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/documents/{document_id}", response_model=ContractAnalysis)
def review_document(
    document_id: str,
    service: ContractReviewService = Depends(contract_review_service),
):
    """Clause-by-clause review of one uploaded document by the agent pipeline."""
    try:
        return service.review_document(document_id)
    except ReviewFailedError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except DocumentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/documents/{document_id}/jobs", response_model=Job, status_code=202)
def start_review_job(
    document_id: str,
    retry_failed: bool = False,
    options: Optional[ReviewOptions] = None,
    api_key: Optional[str] = Depends(groq_key),
    service: ContractReviewService = Depends(contract_review_service),
    jobs: JobManager = Depends(get_job_manager),
):
    """Start the review in the background. Poll GET /jobs/{job_id} for progress, then fetch
    the result from GET /analysis/documents/{document_id}. If a review of this document is
    already running, that job is returned instead of starting another. retry_failed reruns only
    the steps the saved review reports errors for."""
    try:
        load_document(document_id)  # fail fast with 404 instead of inside the job
    except DocumentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    custom = options.playbook if options else None
    extras: dict = {"retry_failed": True} if retry_failed else {}
    if custom:
        extras["playbook"] = custom
    party = " ".join(((options.party if options else None) or "").split())
    if party:
        extras["party"] = party
    # a running review is reused only for the same key, playbook and mode
    bucket = key_bucket(resolve_key(api_key))
    return jobs.submit(
        "review",
        document_id,
        lambda progress: service.review_document(document_id, progress, **extras),
        key=f"{bucket}:{playbook_key(custom or load_default_playbook())}:{retry_failed}:{party}",
        bucket=bucket,
    )


@router.get("/documents/{document_id}", response_model=ContractAnalysis)
def get_latest_review(document_id: str):
    """The most recent completed review of this document."""
    try:
        return ContractAnalysis.model_validate_json(load_analysis(document_id))
    except (DocumentNotFoundError, AnalysisNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:  # saved by an older version of the app
        raise HTTPException(
            status_code=404, detail="The saved review is from an older version; run it again."
        ) from exc


def question_service(api_key: Optional[str] = Depends(groq_key)) -> QuestionService:
    try:
        return get_question_service(api_key)
    except RuntimeError as exc:  # e.g. GROQ_API_KEY missing
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/documents/{document_id}/questions", response_model=ContractAnswer)
def ask_question(
    document_id: str,
    request: QuestionRequest,
    service: QuestionService = Depends(question_service),
):
    """Answer a question about this contract only, citing the clauses relied on. Each quote is
    checked against the contract; status says whether the answer is backed by one."""
    try:
        return service.ask(document_id, request.question)
    except DocumentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:  # LLM/network failure after retry: details stay in the log
        logger.exception("question answering failed")
        raise HTTPException(
            status_code=502,
            detail=f"The AI service could not answer right now ({type(exc).__name__}). Try again.",
        ) from exc
