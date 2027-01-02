import os
from datetime import datetime, timezone
from pathlib import Path

from loguru import logger

from apps.api.ai.chunking.clause_extractor import extract_clauses
from apps.api.ai.loaders.docx_loader import load_docx_text
from apps.api.ai.loaders.excel_loader import load_excel_text
from apps.api.ai.loaders.pdf_loader import load_pdf_text
from apps.api.ai.rag.clause_index import get_clause_index
from apps.api.core.config import settings
from apps.api.db.metadata_store import purge_documents, save_document
from apps.api.models.document import DocumentMetadata
from apps.api.utils.file_utils import save_uploaded_file

SUPPORTED_EXTENSIONS = {"pdf", "docx", "xlsx"}
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_TEXT_CHARS = 400_000  # bounds what one contract can cost in AI calls


class DocumentService:
    @staticmethod
    def process_document(file):
        extension = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""

        # Validate before writing anything to disk
        if extension not in SUPPORTED_EXTENSIONS:
            raise ValueError(f"Unsupported file format '.{extension}'. Supported: PDF, DOCX, XLSX")

        if file.file.seek(0, os.SEEK_END) > MAX_UPLOAD_BYTES:
            raise ValueError("The file is larger than 10 MB")
        file.file.seek(0)
        if settings.public_mode:
            purge_documents(settings.retention_hours)

        file_path, document_id = save_uploaded_file(file)
        try:
            return DocumentService._extract(file, extension, file_path, document_id)
        except Exception:
            Path(file_path).unlink(missing_ok=True)  # nothing usable: don't keep the upload
            raise

    @staticmethod
    def _extract(file, extension, file_path, document_id):
        page_count = None

        try:
            if extension == "pdf":
                text, page_count = load_pdf_text(file_path)
            elif extension == "docx":
                text = load_docx_text(file_path)
            else:  # xlsx
                text = load_excel_text(file_path)
        except ValueError:
            raise
        except Exception as exc:  # each parser has its own errors for a broken file
            logger.warning(f"unreadable {extension} upload: {type(exc).__name__}: {exc}")
            raise ValueError(
                f"This file could not be read. It may be damaged, password-protected, "
                f"or not really a {extension.upper()} file."
            ) from exc

        if not text.strip():
            raise ValueError(
                "No text could be extracted from this document "
                "(it may be a scanned PDF or image-only file)"
            )

        if len(text) > MAX_TEXT_CHARS:
            raise ValueError("This contract is too long to review")

        metadata = DocumentMetadata(
            document_id=document_id,
            filename=file.filename,
            file_type=extension,
            uploaded_at=datetime.now(timezone.utc),
            size_kb=round(len(text.encode("utf-8")) / 1024, 2),
            page_count=page_count,
        )

        # Keep the full text: reviews, questions and redlines all work from it
        save_document(document_id, metadata.model_dump(mode="json"), text)

        try:
            get_clause_index().index(document_id, extract_clauses(text))
        except Exception as exc:
            logger.warning(f"could not index document {document_id}: {type(exc).__name__}: {exc}")

        return {"metadata": metadata, "text": text}
