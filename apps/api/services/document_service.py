from datetime import datetime, timezone

from loguru import logger

from apps.api.ai.chunking.clause_extractor import extract_clauses
from apps.api.ai.loaders.docx_loader import load_docx_text
from apps.api.ai.loaders.excel_loader import load_excel_text
from apps.api.ai.loaders.pdf_loader import load_pdf_text
from apps.api.ai.rag.clause_index import get_clause_index
from apps.api.db.metadata_store import save_document
from apps.api.models.document import DocumentMetadata
from apps.api.utils.file_utils import save_uploaded_file

SUPPORTED_EXTENSIONS = {"pdf", "docx", "xlsx"}


class DocumentService:
    @staticmethod
    def process_document(file):
        extension = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""

        # Validate before writing anything to disk
        if extension not in SUPPORTED_EXTENSIONS:
            raise ValueError(f"Unsupported file format '.{extension}'. Supported: PDF, DOCX, XLSX")

        file_path, document_id = save_uploaded_file(file)

        page_count = None

        if extension == "pdf":
            text, page_count = load_pdf_text(file_path)
        elif extension == "docx":
            text = load_docx_text(file_path)
        else:  # xlsx
            text = load_excel_text(file_path)

        if not text.strip():
            raise ValueError(
                "No text could be extracted from this document "
                "(it may be a scanned PDF or image-only file)"
            )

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
        except Exception as exc:  # questions index on demand, so the upload still succeeds
            logger.warning(f"could not index document {document_id}: {type(exc).__name__}: {exc}")

        return {"metadata": metadata, "text": text}
