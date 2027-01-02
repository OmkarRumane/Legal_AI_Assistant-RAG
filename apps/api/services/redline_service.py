import io
import json
from datetime import datetime
from functools import lru_cache
from typing import Callable, Optional

from docx import Document
from pydantic import ValidationError

from apps.api.ai.chunking.clause_extractor import extract_clauses
from apps.api.ai.pipeline.contract_steps import profile_to_text
from apps.api.ai.pipeline.redline_drafter import RedlineDrafter
from apps.api.core.llm import get_llm
from apps.api.db.metadata_store import (
    AnalysisNotFoundError,
    RedlineNotFoundError,
    find_upload,
    load_analysis,
    load_document,
    load_redline,
    save_redline,
)
from apps.api.models.analysis import ContractAnalysis
from apps.api.models.redline import RedlineDownload, RedlineStats
from apps.api.utils.docx_redline import (
    NewSection,
    TextEdit,
    append_sections,
    apply_edits,
    build_document_from_sections,
)

ADDITIONS_TITLE = "Proposed additional clauses"


class ReviewChangedError(Exception):
    user_facing = True  # our message: safe to show on a failed job


class RedlineService:
    def __init__(self, drafter: RedlineDrafter):
        self.drafter = drafter

    @staticmethod
    def load_review(document_id: str) -> ContractAnalysis:
        try:
            return ContractAnalysis.model_validate_json(load_analysis(document_id))
        except ValidationError as exc:
            raise AnalysisNotFoundError(
                "The saved review was made by an older version of the app"
            ) from exc

    def build(
        self,
        document_id: str,
        progress: Optional[Callable[..., None]] = None,
        expected_review_at: Optional[datetime] = None,
    ) -> tuple[bytes, str, RedlineStats]:
        """Saves the redline for later download.

        Raises DocumentNotFoundError (unknown document), AnalysisNotFoundError (not reviewed).
        progress(step, fraction): called as clauses are drafted."""
        analysis = self.load_review(document_id)
        if expected_review_at is not None and analysis.generated_at != expected_review_at:
            raise ReviewChangedError(
                "The contract was reviewed again since this page loaded. "
                "Reload the review, then create the redline."
            )
        if "clause_numbering" not in json.loads(load_analysis(document_id)):
            raise ReviewChangedError(
                "This review uses the old clause numbers. Run the review again, "
                "then create the redline."
            )
        document = load_document(document_id)
        clauses = extract_clauses(document["text"])

        total = max(self.drafter.count_steps(analysis, clauses), 1) + 1  # +1: writing the file
        done = 0

        def step(message: str, failed: bool = False) -> None:
            nonlocal done
            done += 1
            if progress:
                progress(message, min(done / total, 0.99), failed=failed)

        profile = profile_to_text(analysis.profile, analysis.party)
        plan = self.drafter.plan(analysis, clauses, profile, step)

        upload = find_upload(document_id)
        if upload and upload.lower().endswith(".docx"):
            doc = Document(upload)  # user's own file: keeps formatting
        else:
            doc = build_document_from_sections([(c.heading, c.text) for c in clauses])

        result = apply_edits(
            doc,
            [TextEdit(e.original, e.replacement, e.comment, e.clause_id) for e in plan.edits],
            clauses=[(c.clause_id, c.text) for c in clauses],
        )
        append_sections(
            doc,
            [NewSection(a.heading, a.text, a.reason) for a in plan.additions],
            ADDITIONS_TITLE,
        )

        buffer = io.BytesIO()
        doc.save(buffer)
        stem = (analysis.filename or document_id).rsplit(".", 1)[0]
        filename = f"{stem}_redline.docx"
        stats = RedlineStats(
            edits_applied=len(result.applied),
            clauses_added=len(plan.additions),
            not_placed=len(result.unplaced),
            skipped=plan.skipped
            + [
                f"{edit.clause_id}: change not placed ({reason})"
                for edit, reason in result.unplaced
            ],
            errors=plan.errors,
        )
        content = buffer.getvalue()
        save_redline(
            document_id,
            content,
            RedlineDownload(
                filename=filename, stats=stats, review_generated_at=analysis.generated_at
            ).model_dump(mode="json"),
        )
        if progress:
            progress("Wrote the redlined Word file", 0.99)
        return content, filename, stats

    @staticmethod
    def latest(document_id: str) -> tuple[bytes, RedlineDownload]:
        """Raises RedlineNotFoundError."""
        content, info = load_redline(document_id)
        try:
            return content, RedlineDownload.model_validate(info)
        except ValidationError as exc:
            raise RedlineNotFoundError(
                f"No usable redline for document {document_id}; create it again"
            ) from exc


@lru_cache(maxsize=64)
def get_redline_service(api_key: Optional[str] = None) -> RedlineService:
    return RedlineService(RedlineDrafter(get_llm(api_key)))
