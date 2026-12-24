from fastapi import APIRouter, Depends, HTTPException
from loguru import logger

from apps.api.db.metadata_store import (
    AnalysisNotFoundError,
    DocumentNotFoundError,
    load_analysis,
    load_document,
)
from apps.api.db.playbook_store import load_playbook, playbook_key
from apps.api.models.analysis import ContractAnalysis
from apps.api.models.question import ContractAnswer, QuestionRequest
from apps.api.services.contract_review_service import (
    ContractReviewService,
    get_contract_review_service,
)
from apps.api.services.jobs import Job, JobManager, get_job_manager
from apps.api.services.question_service import QuestionService, get_question_service

router = APIRouter(prefix="/analysis", tags=["Analysis"])


def contract_review_service() -> ContractReviewService:
    try:
        return get_contract_review_service()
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
    except DocumentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/documents/{document_id}/jobs", response_model=Job, status_code=202)
def start_review_job(
    document_id: str,
    retry_failed: bool = False,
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
    # a running review is reused only if the playbook hasn't changed since it started
    playbook, _ = load_playbook()
    key = f"{playbook_key(playbook)}:{retry_failed}"
    return jobs.submit(
        "review",
        document_id,
        lambda progress: service.review_document(
            document_id, progress, **({"retry_failed": True} if retry_failed else {})
        ),
        key=key,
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


def question_service() -> QuestionService:
    try:
        return get_question_service()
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
