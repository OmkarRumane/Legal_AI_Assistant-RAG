"""PDF text. Pages with no selectable text (scans) are read with Tesseract, if installed."""

import os
import shutil
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Optional

from loguru import logger
from pypdf import PdfReader

MAX_OCR_PAGES = 50
OCR_TIMEOUT_SECONDS = 60
_WINDOWS_DEFAULT = r"C:\Program Files\Tesseract-OCR\tesseract.exe"


@lru_cache(maxsize=1)
def find_tesseract() -> Optional[str]:
    found = os.environ.get("TESSERACT_CMD") or shutil.which("tesseract")
    if found:
        return found
    return _WINDOWS_DEFAULT if os.path.exists(_WINDOWS_DEFAULT) else None


def _ocr_image(tesseract: str, name: str, data: bytes) -> str:
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / f"page{Path(name).suffix}"
        path.write_bytes(data)
        result = subprocess.run(
            [tesseract, str(path), "stdout"],
            capture_output=True,
            timeout=OCR_TIMEOUT_SECONDS,
            check=True,
        )
    return result.stdout.decode("utf-8", errors="replace")


def _ocr_page(tesseract: str, page) -> str:
    try:
        return "\n".join(_ocr_image(tesseract, i.name, i.data) for i in page.images).strip()
    except Exception as exc:  # unsupported image, or Tesseract failed or timed out
        logger.warning(f"OCR failed on a page: {type(exc).__name__}: {exc}")
        return ""


def load_pdf_text(file_path: str) -> tuple[str, int]:
    reader = PdfReader(file_path)
    text = ""
    scanned = 0

    for page in reader.pages:
        # extract_text() can return None for image-only pages
        page_text = page.extract_text() or ""
        if not page_text.strip() and (tesseract := find_tesseract()):
            scanned += 1
            if scanned > MAX_OCR_PAGES:
                raise ValueError(f"Too many scanned pages to read (limit {MAX_OCR_PAGES})")
            page_text = _ocr_page(tesseract, page)
        text += page_text + "\n"

    return text, len(reader.pages)
