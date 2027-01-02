"""Write tracked changes (Word "redlines") and margin comments into a .docx.

python-docx has no API for tracked changes, so insertions and deletions are written as
<w:ins>/<w:del> elements directly. Word, LibreOffice and Google Docs show them as normal
tracked changes that the user can accept or reject one by one.

Safety rules, because this edits legal documents:
- An edit is placed only inside its own clause (the paragraphs from that clause's first line
  up to the next clause), and only if its text occurs there exactly once.
- Only "simple" paragraphs are edited: plain runs of text. A paragraph containing anything
  else (existing tracked changes, fields, hyperlinks, footnote references, bookmarks, images,
  content controls, comments ...) is never rebuilt; the edit is reported as not placed, so
  nothing in the user's file is silently lost.
- Run formatting is preserved character by character; inserted text takes the formatting of
  the text it replaces.
- Revision ids continue above the highest id already in the document.
"""

import copy
import re
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from itertools import count
from typing import Optional

from docx import Document
from docx.document import Document as DocumentType
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph
from docx.text.run import Run

from apps.api.utils.docx_text import numbered_paragraphs, with_label
from apps.api.utils.text_utils import find_span

AUTHOR = "AI Legal Assistant"
INITIALS = "AI"

# characters XML 1.0 can't contain (e.g. form feeds from PDF text): lxml refuses them
_XML_INVALID = re.compile("[^\u0009\u000a\u000d -퟿-�\U00010000-\U0010ffff]")

_SIMPLE_PARAGRAPH_CHILDREN = {qn("w:pPr"), qn("w:r"), qn("w:proofErr")}
_SIMPLE_RUN_CHILDREN = {qn("w:rPr"), qn("w:t"), qn("w:lastRenderedPageBreak")}


def xml_safe(text: str) -> str:
    return _XML_INVALID.sub("", text)


@dataclass
class TextEdit:
    original: str  # text in the document to delete (exact, modulo whitespace/quotes/case)
    replacement: str  # text to insert in its place ("" = pure deletion)
    comment: str  # shown as a margin comment
    clause_id: Optional[str] = None  # restricts placement to that clause's paragraphs


@dataclass
class NewSection:
    heading: str
    text: str
    comment: str


@dataclass
class RedlineResult:
    applied: list[TextEdit] = field(default_factory=list)
    unplaced: list[tuple[TextEdit, str]] = field(default_factory=list)  # (edit, reason)


class _Revisions:
    """Shared id counter and author/date stamp for all revisions written to one document."""

    def __init__(self, doc: DocumentType, author: str):
        existing = [
            int(value)
            for element in doc.element.iter()
            if (value := element.get(qn("w:id"))) is not None and value.lstrip("-").isdigit()
        ]
        self._ids = count(max(existing, default=0) + 1)
        self.author = author
        self.date = (
            datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        )

    def mark(self, tag: str) -> OxmlElement:
        element = OxmlElement(tag)
        element.set(qn("w:id"), str(next(self._ids)))
        element.set(qn("w:author"), self.author)
        element.set(qn("w:date"), self.date)
        return element


def _revisions(doc: DocumentType, author: str) -> _Revisions:
    # one counter per document, so apply_edits and append_sections never reuse an id
    revisions = getattr(doc, "_ai_redline_revisions", None)
    if revisions is None:
        revisions = _Revisions(doc, author)
        doc._ai_redline_revisions = revisions
    return revisions


def _run(text: str, rpr, deleted: bool = False) -> OxmlElement:
    r = OxmlElement("w:r")
    if rpr is not None:
        r.append(copy.deepcopy(rpr))
    t = OxmlElement("w:delText" if deleted else "w:t")
    t.set(qn("xml:space"), "preserve")
    t.text = xml_safe(text)
    r.append(t)
    return r


def _simple_runs(paragraph: Paragraph) -> Optional[list[tuple[object, str]]]:
    """[(rPr, text)] for a paragraph made only of plain text runs; None if it has anything
    else that a rebuild could destroy."""
    runs = []
    for child in paragraph._p:
        if child.tag not in _SIMPLE_PARAGRAPH_CHILDREN:
            return None
        if child.tag != qn("w:r"):
            continue
        if any(grandchild.tag not in _SIMPLE_RUN_CHILDREN for grandchild in child):
            return None
        rpr = child.find(qn("w:rPr"))
        runs.append((rpr, "".join(t.text or "" for t in child.iter(qn("w:t")))))
    return runs


def build_document_from_sections(sections: list[tuple[str, str]]) -> DocumentType:
    """For PDF/XLSX uploads: a plain .docx with one bold heading + body paragraphs per clause.
    Hard line wraps inside a paragraph (typical of PDF text) are joined back together."""
    doc = Document()
    for heading, text in sections:
        body = text
        first_line, _, rest = text.partition("\n")
        if first_line.strip() == heading.strip():
            body = rest  # clause text starts with its own heading line
        if heading and heading != "Preamble":
            doc.add_paragraph().add_run(xml_safe(heading)).bold = True
        for block in re.split(r"\n\s*\n", body):
            joined = " ".join(line.strip() for line in block.splitlines() if line.strip())
            if joined:
                doc.add_paragraph(xml_safe(joined))
    return doc


def locate_clauses(
    paragraphs: list[str], clauses: list[tuple[str, str]]
) -> dict[str, tuple[int, int]]:
    """Map clause_id -> (first paragraph index, end index) by finding each clause's first line,
    in document order. Clauses whose start can't be found are left out."""
    starts: list[tuple[str, int]] = []
    cursor = 0
    for clause_id, text in clauses:
        first_line = next((line.strip() for line in text.splitlines() if line.strip()), "")
        probe = first_line[:80]
        if not probe:
            continue
        for index in range(cursor, len(paragraphs)):
            if find_span(paragraphs[index], probe):
                starts.append((clause_id, index))
                cursor = index + 1
                break
    ranges = {}
    for position, (clause_id, start) in enumerate(starts):
        end = starts[position + 1][1] if position + 1 < len(starts) else len(paragraphs)
        ranges[clause_id] = (start, max(end, start + 1))
    return ranges


def _occurrences(text: str, needle: str) -> list[tuple[int, int]]:
    found, offset = [], 0
    while (span := find_span(text[offset:], needle)) is not None:
        found.append((span[0] + offset, span[1] + offset))
        offset += span[1]
    return found


def _move_comment_out(anchor: OxmlElement, first: OxmlElement, last: OxmlElement) -> None:
    """python-docx puts the comment range and reference next to the anchor run, i.e. inside
    <w:ins>/<w:del>. Move them around the whole change so accepting or rejecting it doesn't
    delete the comment."""
    start = anchor.getprevious()
    end = anchor.getnext()
    reference = end.getnext() if end is not None else None
    if start is None or start.tag != qn("w:commentRangeStart") or reference is None:
        return
    first.addprevious(start)
    last.addnext(reference)
    last.addnext(end)


def _rewrite_paragraph(
    paragraph: Paragraph,
    runs: list[tuple[object, str]],
    spans: list[tuple[int, int, TextEdit]],
    revisions: _Revisions,
) -> list[tuple[OxmlElement, OxmlElement, OxmlElement, TextEdit]]:
    """Rebuild a simple paragraph with deletions/insertions, keeping each character's run
    formatting. Returns (anchor run, first element, last element, edit) per change."""
    text = "".join(t for _, t in runs)
    owner = [i for i, (_, t) in enumerate(runs) for _ in t]  # run index of each character

    def pieces(start: int, end: int) -> list[tuple[object, str]]:
        out, i = [], start
        while i < end:
            j = i
            while j < end and owner[j] == owner[i]:
                j += 1
            out.append((runs[owner[i]][0], text[i:j]))
            i = j
        return out

    p = paragraph._p
    for child in list(p):
        if child.tag != qn("w:pPr"):
            p.remove(child)

    changes = []
    position = 0
    for start, end, edit in sorted(spans, key=lambda s: s[0]):
        for rpr, chunk in pieces(position, start):
            p.append(_run(chunk, rpr))
        deletion = revisions.mark("w:del")
        for rpr, chunk in pieces(start, end):
            deletion.append(_run(chunk, rpr, deleted=True))
        p.append(deletion)
        anchor, last = deletion[0], deletion
        if edit.replacement.strip():
            insertion = revisions.mark("w:ins")
            insertion.append(_run(edit.replacement, runs[owner[start]][0]))
            p.append(insertion)
            anchor, last = insertion[0], insertion
        changes.append((anchor, deletion, last, edit))
        position = end
    for rpr, chunk in pieces(position, len(text)):
        p.append(_run(chunk, rpr))
    return changes


def _without_list_number(edit: TextEdit, labels: list[str]) -> TextEdit:
    """A quote may start with a number Word draws itself: it is not in the paragraph's text."""
    for label in labels:
        prefix = f"{label} "
        if label and edit.original.startswith(prefix):
            return replace(
                edit,
                original=edit.original[len(prefix) :],
                replacement=edit.replacement.removeprefix(prefix),
            )
    return edit


def apply_edits(
    doc: DocumentType,
    edits: list[TextEdit],
    clauses: Optional[list[tuple[str, str]]] = None,
    author: str = AUTHOR,
) -> RedlineResult:
    """Place each edit where its original text occurs exactly once within its clause (or the
    whole document if the clause can't be located). Everything else is reported unplaced."""
    result = RedlineResult()
    revisions = _revisions(doc, author)
    numbered = numbered_paragraphs(doc)
    paragraphs = [p for p, _ in numbered]
    # clause text carries Word's list numbers, so match clause starts against the same
    ranges = locate_clauses([with_label(label, p.text) for p, label in numbered], clauses or [])
    simple = {i: _simple_runs(p) for i, p in enumerate(paragraphs)}
    planned: dict[int, list[tuple[int, int, TextEdit]]] = {}

    for edit in edits:
        start, end = ranges.get(edit.clause_id, (0, len(paragraphs)))
        edit = _without_list_number(edit, [label for _, label in numbered[start:end]])
        matches = [
            (index, span)
            for index in range(start, end)
            for span in _occurrences(paragraphs[index].text, edit.original)
        ]
        if not matches:
            result.unplaced.append((edit, "text not found in the clause"))
            continue
        if len(matches) > 1:
            result.unplaced.append((edit, "text appears more than once in the clause"))
            continue
        index, _ = matches[0]
        runs = simple[index]
        if runs is None:
            result.unplaced.append(
                (edit, "paragraph contains fields, links, notes or existing tracked changes")
            )
            continue
        # recompute the span on the plain-run text (identical to paragraph.text when simple)
        span = find_span("".join(t for _, t in runs), edit.original)
        taken = planned.get(index, [])
        if span is None or any(span[0] < e and s < span[1] for s, e, _ in taken):
            result.unplaced.append((edit, "overlaps another change"))
            continue
        planned.setdefault(index, []).append((span[0], span[1], edit))
        result.applied.append(edit)

    for index, spans in planned.items():
        paragraph = paragraphs[index]
        for anchor, first, last, edit in _rewrite_paragraph(
            paragraph, simple[index], spans, revisions
        ):
            if edit.comment:
                doc.add_comment(
                    Run(anchor, paragraph),
                    text=xml_safe(edit.comment),
                    author=author,
                    initials=INITIALS,
                )
                _move_comment_out(anchor, first, last)
    return result


def append_sections(
    doc: DocumentType, sections: list[NewSection], title: str, author: str = AUTHOR
) -> None:
    """Add proposed new clauses at the end of the document as tracked insertions (including
    the paragraph marks, so rejecting them leaves no empty paragraphs)."""
    if not sections:
        return
    revisions = _revisions(doc, author)

    def inserted_paragraph(text: str, bold: bool = False) -> tuple[Paragraph, OxmlElement]:
        paragraph = doc.add_paragraph()
        mark_rpr = OxmlElement("w:rPr")
        mark_rpr.append(revisions.mark("w:ins"))
        paragraph._p.get_or_add_pPr().append(mark_rpr)
        rpr = None
        if bold:
            rpr = OxmlElement("w:rPr")
            rpr.append(OxmlElement("w:b"))
        insertion = revisions.mark("w:ins")
        insertion.append(_run(text, rpr))
        paragraph._p.append(insertion)
        return paragraph, insertion

    inserted_paragraph(title, bold=True)
    for section in sections:
        paragraph, insertion = inserted_paragraph(section.heading, bold=True)
        if section.comment:
            anchor = insertion[0]
            doc.add_comment(
                Run(anchor, paragraph),
                text=xml_safe(section.comment),
                author=author,
                initials=INITIALS,
            )
            _move_comment_out(anchor, insertion, insertion)
        for block in re.split(r"\n\s*\n", section.text.strip()):
            if block.strip():
                inserted_paragraph(" ".join(block.split()))
