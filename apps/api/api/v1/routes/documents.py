from fastapi import APIRouter, File, HTTPException, UploadFile

from apps.api.db.metadata_store import DocumentNotFoundError, delete_document
from apps.api.services.document_service import DocumentService

router = APIRouter(prefix="/documents", tags=["Documents"])


@router.post("/upload")
def upload_document(file: UploadFile = File(...)):
    try:
        result = DocumentService.process_document(file)
        return {"message": "Document uploaded successfully", "metadata": result["metadata"]}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete("/{document_id}", status_code=204)
def remove_document(document_id: str):
    """Delete the contract and everything made from it."""
    try:
        delete_document(document_id)
    except DocumentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
