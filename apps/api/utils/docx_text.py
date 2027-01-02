"""Every paragraph of a .docx in reading order, with the list number Word shows for it.

Word stores automatic numbering ("1.", "1.1", "(a)") apart from the paragraph text, so it has
to be rebuilt: without it a contract numbered by Word looks unnumbered. The text loader and the
redline writer both use this, so they see the same paragraphs with the same numbers.
"""

import re
from typing import Iterator, Optional

from docx.document import Document as DocumentType
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph

# containers whose paragraphs are part of the body text
_CONTAINERS = {qn(f"w:{tag}") for tag in ("tbl", "tr", "tc", "sdt", "sdtContent", "customXml")}
_ROMAN = (
    (1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"),
    (50, "l"), (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i"),
)  # fmt: skip


def _elements(parent) -> Iterator:
    for child in parent.iterchildren():
        if child.tag == qn("w:p"):
            yield child
        elif child.tag in _CONTAINERS:
            yield from _elements(child)


def _val(element, path: str) -> Optional[str]:
    for tag in path.split("/"):
        element = element.find(qn(tag)) if element is not None else None
    return element.get(qn("w:val")) if element is not None else None


def _roman(number: int) -> str:
    out = ""
    for value, letters in _ROMAN:
        count, number = divmod(number, value)
        out += letters * count
    return out


def _format(number: int, style: str) -> str:
    if style in ("lowerLetter", "upperLetter") and number > 0:
        letters = chr(ord("a") + (number - 1) % 26) * ((number - 1) // 26 + 1)
        return letters.upper() if style == "upperLetter" else letters
    if style in ("lowerRoman", "upperRoman") and number > 0:
        return _roman(number).upper() if style == "upperRoman" else _roman(number)
    if style == "decimalZero":
        return f"{number:02d}"
    return str(number)


class _Numbering:
    """Counts list items the way Word does, paragraph by paragraph in document order."""

    def __init__(self, doc: DocumentType):
        try:
            root = doc.part.numbering_part.element
        except (KeyError, NotImplementedError, AttributeError):  # no lists in this file
            root = None
        abstracts = {
            a.get(qn("w:abstractNumId")): a
            for a in (root.findall(qn("w:abstractNum")) if root is not None else [])
        }
        self.lists: dict[str, tuple[str, dict[int, dict], dict[int, int]]] = {}
        for num in root.findall(qn("w:num")) if root is not None else []:
            abstract_id = _val(num, "w:abstractNumId")
            abstract = abstracts.get(abstract_id)
            if abstract is None:
                continue
            levels = {
                int(level.get(qn("w:ilvl"))): {
                    "start": int(_val(level, "w:start") or 1),
                    "format": _val(level, "w:numFmt") or "decimal",
                    "text": _val(level, "w:lvlText") or "",
                    "legal": level.find(qn("w:isLgl")) is not None,
                }
                for level in abstract.findall(qn("w:lvl"))
            }
            overrides = {
                int(o.get(qn("w:ilvl"))): int(_val(o, "w:startOverride"))
                for o in num.findall(qn("w:lvlOverride"))
                if _val(o, "w:startOverride") is not None
            }
            self.lists[num.get(qn("w:numId"))] = (abstract_id, levels, overrides)
        self.styles = {s.get(qn("w:styleId")): s for s in doc.styles.element.findall(qn("w:style"))}
        self.counters: dict[str, dict[int, int]] = {}
        self.restarted: set[tuple[str, int]] = set()

    def _properties(self, p) -> tuple[Optional[str], int]:
        """(numId, level) from the paragraph itself, else from its style and that style's base."""
        num_id = _val(p, "w:pPr/w:numPr/w:numId")
        level = _val(p, "w:pPr/w:numPr/w:ilvl")
        style_id, seen = _val(p, "w:pPr/w:pStyle"), set()
        while style_id in self.styles and style_id not in seen:
            seen.add(style_id)
            style = self.styles[style_id]
            num_id = num_id or _val(style, "w:pPr/w:numPr/w:numId")
            level = level or _val(style, "w:pPr/w:numPr/w:ilvl")
            style_id = _val(style, "w:basedOn")
        return num_id, int(level or 0)

    def label(self, p) -> str:
        """The number shown before this paragraph; "" for plain text and bullets."""
        num_id, level = self._properties(p)
        if num_id not in self.lists:
            return ""
        abstract_id, levels, overrides = self.lists[num_id]
        if level not in levels:
            return ""
        counters = self.counters.setdefault(abstract_id, {})
        if level in overrides and (num_id, level) not in self.restarted:
            self.restarted.add((num_id, level))
            counters.pop(level, None)
        start = overrides.get(level, levels[level]["start"])
        counters[level] = counters[level] + 1 if level in counters else start
        for deeper in [k for k in counters if k > level]:
            del counters[deeper]
        spec = levels[level]
        if spec["format"] in ("bullet", "none"):
            return ""

        def value(match: re.Match) -> str:
            index = int(match.group(1)) - 1
            if index not in levels:
                return ""
            number = counters.get(index, levels[index]["start"])
            return _format(number, "decimal" if spec["legal"] else levels[index]["format"])

        label = re.sub(r"%([1-9])", value, spec["text"]).strip()
        # a bare "3" would read as a value, not a clause number
        return f"{label}." if label.isdigit() else label


def numbered_paragraphs(doc: DocumentType) -> list[tuple[Paragraph, str]]:
    """[(paragraph, list number)] for the body and its tables, in reading order."""
    numbering = _Numbering(doc)
    result = []
    for element in _elements(doc.element.body):
        paragraph = Paragraph(element, doc._body)
        label = numbering.label(element)
        result.append((paragraph, label if paragraph.text.strip() else ""))
    return result


def with_label(label: str, text: str) -> str:
    return f"{label} {text}" if label else text
