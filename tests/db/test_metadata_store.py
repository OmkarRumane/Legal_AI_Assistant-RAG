import uuid

import pytest

from apps.api.ai.rag.clause_index import get_clause_index
from apps.api.db import metadata_store
from apps.api.db.metadata_store import (
    DocumentNotFoundError,
    delete_document,
    load_document,
    save_document,
)


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setattr(metadata_store, "PROCESSED_DIR", str(tmp_path))


def test_round_trip():
    doc_id = str(uuid.uuid4())
    save_document(doc_id, {"filename": "nda.pdf"}, "Clause 1. Confidentiality ₹ 10,000")
    assert load_document(doc_id) == {
        "metadata": {"filename": "nda.pdf"},
        "text": "Clause 1. Confidentiality ₹ 10,000",
    }


def test_unknown_document():
    with pytest.raises(DocumentNotFoundError):
        load_document(str(uuid.uuid4()))


@pytest.mark.parametrize("bad_id", ["../../.env", "abc", "", "0" * 32])
def test_non_uuid_ids_are_rejected(bad_id):
    with pytest.raises(DocumentNotFoundError):
        load_document(bad_id)


@pytest.mark.parametrize("form", ["{%s}", "urn:uuid:%s", "UPPER"])
def test_non_canonical_uuid_forms_are_rejected(form):
    doc_id = str(uuid.uuid4())
    variant = doc_id.upper() if form == "UPPER" else form % doc_id
    with pytest.raises(DocumentNotFoundError):
        load_document(variant)


def test_analysis_round_trip_and_missing(tmp_path, monkeypatch):
    from apps.api.db.metadata_store import (
        AnalysisNotFoundError,
        load_analysis,
        save_analysis,
        save_document,
    )

    doc_id = str(uuid.uuid4())
    with pytest.raises(AnalysisNotFoundError):
        load_analysis(doc_id)
    save_document(doc_id, {}, "text")
    save_analysis(doc_id, '{"ok": true}')
    assert load_analysis(doc_id) == '{"ok": true}'


def test_find_upload(tmp_path, monkeypatch):
    from apps.api.db.metadata_store import find_upload

    uploads = tmp_path / "uploads"
    monkeypatch.setattr(metadata_store, "UPLOAD_DIR", str(uploads))
    doc_id = str(uuid.uuid4())
    assert find_upload(doc_id) is None
    uploads.mkdir()
    (uploads / f"{uuid.uuid4()}.pdf").write_bytes(b"other")
    (uploads / f"{doc_id}.DOCX").write_bytes(b"mine")
    assert find_upload(doc_id).endswith(f"{doc_id}.DOCX")
    with pytest.raises(DocumentNotFoundError):
        find_upload("../secrets")


def test_delete_and_purge_remove_everything_for_a_document(tmp_path, monkeypatch):
    import os
    import uuid

    from apps.api.db import metadata_store as store

    monkeypatch.setattr(store, "PROCESSED_DIR", str(tmp_path / "processed"))
    monkeypatch.setattr(store, "UPLOAD_DIR", str(tmp_path / "uploads"))
    old, new = str(uuid.uuid4()), str(uuid.uuid4())
    for doc_id in (old, new):
        store.save_document(doc_id, {}, "text")
        store.save_analysis(doc_id, "{}")
    past = 1_000_000
    os.utime(tmp_path / "processed" / f"{old}.json", (past, past))

    assert store.purge_documents(24) == 1
    assert sorted(os.listdir(tmp_path / "processed")) == sorted(
        [f"{new}.json", f"{new}.analysis.json"]
    )
    store.delete_document(new)
    assert os.listdir(tmp_path / "processed") == []


def test_results_are_not_written_back_after_delete_and_orphans_expire(tmp_path, monkeypatch):
    import os
    import uuid

    import pytest

    from apps.api.db import metadata_store as store

    monkeypatch.setattr(store, "PROCESSED_DIR", str(tmp_path))
    monkeypatch.setattr(store, "UPLOAD_DIR", str(tmp_path / "uploads"))
    doc_id = str(uuid.uuid4())
    store.save_document(doc_id, {}, "text")
    store.delete_document(doc_id)
    with pytest.raises(store.DocumentNotFoundError):
        store.save_analysis(doc_id, "{}")
    with pytest.raises(store.DocumentNotFoundError):
        store.save_redline(doc_id, b"x", {})

    for name in (f"{doc_id}.redline-abc.docx", "tmp123.tmp", ".gitkeep"):
        (tmp_path / name).write_text("x")
        os.utime(tmp_path / name, (1_000_000, 1_000_000))
    store.purge_documents(24)
    assert os.listdir(tmp_path) == [".gitkeep"]


def test_deleting_a_document_removes_its_indexed_clauses(clauses, tmp_path, monkeypatch):
    monkeypatch.setattr(metadata_store, "UPLOAD_DIR", str(tmp_path / "uploads"))
    doc_id = str(uuid.uuid4())
    save_document(doc_id, {"filename": "nda.pdf"}, "text")
    get_clause_index().index(doc_id, clauses)

    delete_document(doc_id)

    assert get_clause_index().collection.get(where={"document_id": doc_id})["ids"] == []
