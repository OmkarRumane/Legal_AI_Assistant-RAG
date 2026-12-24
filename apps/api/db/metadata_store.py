"""Stores each uploaded document's metadata and extracted text as JSON under data/processed.

The clause-by-clause pipeline needs the full text of one specific document, which the
vector store cannot give back reliably, so we keep it here keyed by document_id.
"""

import json
import os
import tempfile
import threading
import time
import uuid
from typing import Any, Optional

from loguru import logger

from apps.api.ai.rag.clause_index import get_clause_index

PROCESSED_DIR = "data/processed"
UPLOAD_DIR = "data/uploads"  # same folder file_utils.save_uploaded_file writes to
_delete_lock = threading.RLock()  # a job must not write results back while its document is deleted


class DocumentNotFoundError(LookupError):
    pass


def _require(document_id: str) -> None:
    if not os.path.exists(_path_for(document_id)):
        raise DocumentNotFoundError(f"Document {document_id} not found")


def _path_for(document_id: str) -> str:
    # document_ids are UUIDs we generate; rejecting anything else blocks path traversal
    try:
        canonical = str(uuid.UUID(document_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise DocumentNotFoundError(f"Invalid document id: {document_id!r}") from exc
    if canonical != document_id:  # reject "{...}", "urn:uuid:...", undashed or uppercase forms
        raise DocumentNotFoundError(f"Invalid document id: {document_id!r}")
    return os.path.join(PROCESSED_DIR, f"{document_id}.json")


def save_document(document_id: str, metadata: dict[str, Any], text: str) -> None:
    os.makedirs(PROCESSED_DIR, exist_ok=True)
    with open(_path_for(document_id), "w", encoding="utf-8") as f:
        json.dump({"metadata": metadata, "text": text}, f, ensure_ascii=False, default=str)


def load_document(document_id: str) -> dict[str, Any]:
    path = _path_for(document_id)
    if not os.path.exists(path):
        raise DocumentNotFoundError(f"Document {document_id} not found")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


class AnalysisNotFoundError(LookupError):
    pass


def _analysis_path(document_id: str) -> str:
    return _path_for(document_id).removesuffix(".json") + ".analysis.json"


def save_analysis(document_id: str, analysis_json: str) -> None:
    """Keep the latest review so follow-up steps (e.g. redlines) don't re-run the LLM."""
    with _delete_lock:
        _require(document_id)
        os.makedirs(PROCESSED_DIR, exist_ok=True)
        # temp file + atomic replace: a redline request never reads a half-written review
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=PROCESSED_DIR, suffix=".tmp", delete=False
        ) as tmp:
            tmp.write(analysis_json)
        os.replace(tmp.name, _analysis_path(document_id))


def load_analysis(document_id: str) -> str:
    path = _analysis_path(document_id)
    if not os.path.exists(path):
        raise AnalysisNotFoundError(f"Document {document_id} has not been reviewed yet")
    with open(path, encoding="utf-8") as f:
        return f.read()


def find_upload(document_id: str) -> Optional[str]:
    """Path of the original uploaded file (data/uploads/<id>.<ext>), if it still exists."""
    _path_for(document_id)  # validates the id
    if not os.path.isdir(UPLOAD_DIR):
        return None
    for name in sorted(os.listdir(UPLOAD_DIR)):
        stem, _, _ = name.partition(".")
        if stem == document_id:
            return os.path.join(UPLOAD_DIR, name)
    return None


class RedlineNotFoundError(LookupError):
    pass


def _redline_info_path(document_id: str) -> str:
    return _path_for(document_id).removesuffix(".json") + ".redline.json"


def _atomic_write(path: str, data, binary: bool) -> None:
    os.makedirs(PROCESSED_DIR, exist_ok=True)
    kwargs = {"mode": "wb"} if binary else {"mode": "w", "encoding": "utf-8"}
    with tempfile.NamedTemporaryFile(
        dir=PROCESSED_DIR, suffix=".tmp", delete=False, **kwargs
    ) as tmp:
        tmp.write(data)
    os.replace(tmp.name, path)


def save_redline(document_id: str, content: bytes, info: dict[str, Any]) -> None:
    """Keep the latest redline for download.

    The .docx gets a new unique name on every build and the small info file (stats + that
    name) is replaced last, atomically. A reader therefore always sees a matching pair."""
    with _delete_lock:
        _require(document_id)
        info_path = _redline_info_path(document_id)
        previous = None
        if os.path.exists(info_path):
            try:
                with open(info_path, encoding="utf-8") as f:
                    previous = json.load(f).get("content_file")
            except (OSError, ValueError):
                previous = None
        content_file = f"{document_id}.redline-{uuid.uuid4().hex[:12]}.docx"
        _atomic_write(os.path.join(PROCESSED_DIR, content_file), content, binary=True)
        _atomic_write(
            info_path, json.dumps({**info, "content_file": content_file}, default=str), binary=False
        )
        if previous and previous != content_file and os.path.basename(previous) == previous:
            try:
                os.remove(os.path.join(PROCESSED_DIR, previous))
            except OSError:
                pass


def load_redline(document_id: str) -> tuple[bytes, dict[str, Any]]:
    """Return (docx bytes, info). Raises RedlineNotFoundError if missing or unreadable."""
    try:
        with open(_redline_info_path(document_id), encoding="utf-8") as f:
            info = json.load(f)
        content_file = info["content_file"]
        if os.path.basename(content_file) != content_file:
            raise ValueError("bad content file name")
        with open(os.path.join(PROCESSED_DIR, content_file), "rb") as f:
            return f.read(), info
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RedlineNotFoundError(
            f"No redline has been created for document {document_id}"
        ) from exc


def delete_document(document_id: str) -> None:
    """Remove the upload and everything derived from it. Raises DocumentNotFoundError."""
    with _delete_lock:
        _require(document_id)
        _unindex(document_id)
        for directory in (UPLOAD_DIR, PROCESSED_DIR):
            for name in os.listdir(directory) if os.path.isdir(directory) else []:
                if name.startswith(f"{document_id}."):
                    _remove(os.path.join(directory, name))


def _unindex(document_id: str) -> None:
    try:
        get_clause_index().delete(document_id)
    except Exception as exc:
        logger.warning(
            f"could not remove {document_id} from the index: {type(exc).__name__}: {exc}"
        )


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:  # already gone, or still open on Windows: the next purge retries
        pass


def _age_ok(path: str, cutoff: float) -> bool:
    try:
        return os.path.getmtime(path) >= cutoff
    except OSError:
        return True


def purge_documents(max_age_hours: float) -> int:
    """Delete documents uploaded more than max_age_hours ago, and old files left without a
    document. Returns how many documents expired."""
    cutoff = time.time() - max_age_hours * 3600
    with _delete_lock:
        files = [
            (name, os.path.join(directory, name))
            for directory in (UPLOAD_DIR, PROCESSED_DIR)
            if os.path.isdir(directory)
            for name in os.listdir(directory)
        ]
        expired = 0
        for name, path in files:
            document_id = name.partition(".")[0]
            if name == f"{document_id}.json" and not _age_ok(path, cutoff):
                try:
                    delete_document(document_id)
                    expired += 1
                except DocumentNotFoundError:
                    pass
        for name, path in files:
            document_id = name.partition(".")[0]
            try:
                _require(document_id)
            except DocumentNotFoundError:
                ours = name.endswith(".tmp") or _is_id(document_id)
                if ours and os.path.isfile(path) and not _age_ok(path, cutoff):
                    _remove(path)
    return expired


def _is_id(value: str) -> bool:
    try:
        return str(uuid.UUID(value)) == value
    except ValueError:
        return False
