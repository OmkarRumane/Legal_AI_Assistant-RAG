from docx import Document

from apps.api.utils.docx_text import numbered_paragraphs, with_label


def load_docx_text(file_path: str) -> str:
    """Body and table text in reading order, with Word's automatic list numbers."""
    doc = Document(file_path)
    return "\n".join(with_label(label, p.text) for p, label in numbered_paragraphs(doc))
