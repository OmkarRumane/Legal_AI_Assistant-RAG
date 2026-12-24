from unittest.mock import MagicMock, patch

from apps.api.ai.loaders import pdf_loader


def test_image_only_pages_do_not_crash():
    text_page, image_page = MagicMock(), MagicMock()
    text_page.extract_text.return_value = "Section 1"
    image_page.extract_text.return_value = None

    with patch.object(pdf_loader, "PdfReader") as reader:
        reader.return_value.pages = [text_page, image_page]
        text, pages = pdf_loader.load_pdf_text("any.pdf")

    assert pages == 2
    assert "Section 1" in text


def test_scanned_page_is_read_with_ocr(monkeypatch):
    scan = MagicMock()
    scan.extract_text.return_value = ""
    image = MagicMock(data=b"png")
    image.name = "scan.png"
    scan.images = [image]
    monkeypatch.setattr(pdf_loader, "find_tesseract", lambda: "tesseract")
    run = MagicMock(return_value=MagicMock(stdout=b"1. Payment terms"))
    monkeypatch.setattr(pdf_loader.subprocess, "run", run)

    with patch.object(pdf_loader, "PdfReader") as reader:
        reader.return_value.pages = [scan]
        text, _ = pdf_loader.load_pdf_text("any.pdf")

    assert "1. Payment terms" in text
    assert run.call_args.args[0][0] == "tesseract"


def test_scan_without_tesseract_stays_empty(monkeypatch):
    scan = MagicMock()
    scan.extract_text.return_value = ""
    monkeypatch.setattr(pdf_loader, "find_tesseract", lambda: None)

    with patch.object(pdf_loader, "PdfReader") as reader:
        reader.return_value.pages = [scan]
        assert pdf_loader.load_pdf_text("any.pdf")[0].strip() == ""
