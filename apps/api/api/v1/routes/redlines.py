import json
from datetime import datetime
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from apps.api.api.v1.deps import groq_key
from apps.api.core.llm import key_bucket, resolve_key
from apps.api.db.metadata_store import (
    AnalysisNotFoundError,
    DocumentNotFoundError,
    RedlineNotFoundError,
    load_document,
)
from apps.api.models.redline import RedlineStats
from apps.api.services.jobs import Job, JobManager, get_job_manager
from apps.api.services.redline_service import (
    RedlineService,
    ReviewChangedError,
    get_redline_service,
)

router = APIRouter(prefix="/redlines", tags=["Redlines"])

MAX_HEADER_NOTES = 15
DOCX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def redline_service(api_key: Optional[str] = Depends(groq_key)) -> RedlineService:
    try:
        return get_redline_service(api_key)
    except RuntimeError as exc:  # e.g. GROQ_API_KEY missing
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def _docx_response(
    content: bytes, filename: str, stats: RedlineStats, review_at: Optional[datetime] = None
) -> Response:
    # keep the header small (proxies often cap headers at ~8 KB)
    header = stats.model_dump()
    header["skipped_total"] = len(stats.skipped)
    header["skipped"] = [s[:200] for s in stats.skipped[:MAX_HEADER_NOTES]]
    header["errors"] = [e[:200] for e in stats.errors[:MAX_HEADER_NOTES]]
    return Response(
        content=content,
        media_type=DOCX_MEDIA_TYPE,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
            "X-Redline-Stats": json.dumps(header, ensure_ascii=True),
            "X-Review-Generated-At": review_at.isoformat() if review_at else "",
            "Access-Control-Expose-Headers": "X-Redline-Stats, X-Review-Generated-At",
        },
    )


REVIEW_AT_HELP = (
    "generated_at of the review shown to the user. If the saved review is different (the "
    "contract was reviewed again), the request is refused with 409 instead of silently "
    "redlining another review."
)


def _check_review(document_id: str, review_generated_at: Optional[datetime]) -> datetime:
    """404/409 unless the document has a saved review (matching the one shown, if given).
    Returns that review's generated_at."""
    try:
        load_document(document_id)
        analysis = RedlineService.load_review(document_id)
    except DocumentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AnalysisNotFoundError as exc:
        raise HTTPException(
            status_code=409, detail=f"{exc}. Run the contract review first."
        ) from exc
    if review_generated_at is not None and analysis.generated_at != review_generated_at:
        raise HTTPException(
            status_code=409,
            detail="The contract was reviewed again since this page loaded. "
            "Reload the review, then create the redline.",
        )
    return analysis.generated_at


@router.post("/documents/{document_id}")
def create_redline(
    document_id: str,
    review_generated_at: Optional[datetime] = Query(None, description=REVIEW_AT_HELP),
    service: RedlineService = Depends(redline_service),
):
    """Word file of the contract with tracked changes and comments fixing the issues found in
    its latest review. Run the review first. This waits for the whole draft; the UI uses
    POST /redlines/documents/{document_id}/jobs instead to show progress.

    The X-Redline-Stats header carries a JSON summary (edits applied, clauses added, ...)."""
    review_at = _check_review(document_id, review_generated_at)
    try:
        content, filename, stats = service.build(document_id, expected_review_at=review_at)
    except DocumentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (AnalysisNotFoundError, ReviewChangedError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _docx_response(content, filename, stats, review_at)


@router.post("/documents/{document_id}/jobs", response_model=Job, status_code=202)
def start_redline_job(
    document_id: str,
    review_generated_at: Optional[datetime] = Query(None, description=REVIEW_AT_HELP),
    api_key: Optional[str] = Depends(groq_key),
    service: RedlineService = Depends(redline_service),
    jobs: JobManager = Depends(get_job_manager),
):
    """Draft the redline in the background. Poll GET /jobs/{job_id}, then download the file
    from GET /redlines/documents/{document_id}."""
    _check_review(document_id, review_generated_at)
    if jobs.active("review", document_id):
        raise HTTPException(
            status_code=409,
            detail="A review of this contract is still running. Create the redline when it finishes.",
        )
    bucket = key_bucket(resolve_key(api_key))
    return jobs.submit(
        "redline",
        document_id,
        lambda progress: service.build(document_id, progress, review_generated_at),
        key=f"{bucket}:{review_generated_at.isoformat() if review_generated_at else ''}",
        bucket=bucket,
    )


@router.get("/documents/{document_id}")
def download_latest_redline(document_id: str):
    """Download the most recently created redline for this document."""
    try:
        content, info = RedlineService.latest(document_id)
    except (DocumentNotFoundError, RedlineNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return _docx_response(content, info.filename, info.stats, info.review_generated_at)
