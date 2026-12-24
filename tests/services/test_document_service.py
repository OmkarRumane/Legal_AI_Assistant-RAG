import io
from unittest.mock import MagicMock, patch

import pytest

from apps.api.services import document_service as ds


def make_upload(name: str, content: bytes = b"data"):
    upload = MagicMock()
    upload.filename = name
    upload.file = io.BytesIO(content)
    return upload


def test_unsupported_format_is_rejected_before_saving():
    with patch.object(ds, "save_uploaded_file") as save:
        with pytest.raises(ValueError, match="Unsupported"):
            ds.DocumentService.process_document(make_upload("notes.txt"))
        save.assert_not_called()


def test_upload_text_is_stored_for_review():
    with (
        patch.object(ds, "save_uploaded_file", return_value=("x.docx", "doc-123")),
        patch.object(ds, "load_docx_text", return_value="Clause 1. The Supplier shall deliver."),
        patch.object(ds, "save_document") as save_document,
    ):
        result = ds.DocumentService.process_document(make_upload("contract.docx"))

    assert result["metadata"].document_id == "doc-123"
    assert result["metadata"].file_type == "docx"
    save_document.assert_called_once()
    saved_id, saved_metadata, saved_text = save_document.call_args.args
    assert saved_id == "doc-123"
    assert saved_metadata["filename"] == "contract.docx"
    assert saved_text == "Clause 1. The Supplier shall deliver."


def test_empty_document_is_rejected_and_not_stored():
    with (
        patch.object(ds, "save_uploaded_file", return_value=("x.pdf", "doc-1")),
        patch.object(ds, "load_pdf_text", return_value=("  \n ", 3)),
        patch.object(ds, "save_document") as save_document,
    ):
        with pytest.raises(ValueError, match="No text"):
            ds.DocumentService.process_document(make_upload("scan.pdf"))
    save_document.assert_not_called()


@pytest.mark.parametrize("index_fails", [False, True])
def test_upload_indexes_clauses_and_survives_an_index_failure(index_fails):
    index = MagicMock()
    if index_fails:
        index.index.side_effect = RuntimeError("model download failed")
    with (
        patch.object(ds, "save_uploaded_file", return_value=("x.docx", "doc-9")),
        patch.object(ds, "load_docx_text", return_value="1. Term\nTwo years.\n2. Fees\nMonthly."),
        patch.object(ds, "save_document"),
        patch.object(ds, "get_clause_index", return_value=index),
    ):
        result = ds.DocumentService.process_document(make_upload("contract.docx"))

    assert result["metadata"].document_id == "doc-9"
    document_id, clauses = index.index.call_args.args
    assert document_id == "doc-9" and [c.clause_id for c in clauses] == ["C1", "C2"]
