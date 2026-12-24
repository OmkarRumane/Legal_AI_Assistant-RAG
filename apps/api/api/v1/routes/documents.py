from fastapi import APIRouter, File, HTTPException, UploadFile

from apps.api.services.document_service import DocumentService

router = APIRouter(prefix="/documents", tags=["Documents"])


@router.post("/upload")
def upload_document(file: UploadFile = File(...)):
    try:
        result = DocumentService.process_document(file)
        return {"message": "Document uploaded successfully", "metadata": result["metadata"]}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
