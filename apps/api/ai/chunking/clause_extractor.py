"""Split a contract into clauses so every part of it gets reviewed.

Deterministic (no LLM). A line starts a new clause only if it looks like a heading AND its
number continues the clause numbering so far:
  - "7. Termination", "7) Termination", "12.3 Payment terms", or a bare "7." line
  - "Section 4 Fees", "Clause 12.1: Notices", "ARTICLE IV - Payment", "Article 2"
"Continues" means next number at the same level (6 → 7, 6.2 → 6.3), one level deeper
(6 → 6.1) or back up a level (6.3 → 7). A skipped number (a deleted clause: 2 → 4) is accepted
only if the expected one never appears later. That keeps numbered lists inside a clause
("1. Return ... 2. Destroy ...") and wrapped PDF lines ("3.5 Lakhs shall be paid") from
being mistaken for headings. Text with no usable numbering falls back to paragraph groups.
Very long clauses are split into parts so each fits in a prompt.

Ids follow the contract's own numbers ("9. Termination" is C9, its second part C9-p2); the
preamble is C0. Unnumbered text is counted from C1.
"""

import re

from apps.api.models.analysis import Clause

MAX_CLAUSE_CHARS = 4000
FALLBACK_GROUP_CHARS = 1500
MIN_HEADINGS = 2
MAX_HEADING_CHARS = 200
MAX_SKIPPED_NUMBERS = 2

_NUMERIC = re.compile(r"^([0-9]{1,3}(?:\.[0-9]{1,3}){0,3})([.)])?(?:\s+(.*))?$")
_WORD = re.compile(
    r"^(section|clause|article)\s+([0-9]{1,3}(?:\.[0-9]{1,3}){0,3}|[IVXLC]{1,7})\b\.?\s*(.*)$",
    re.IGNORECASE,
)
# Words that show "Section 3 ..." / "15. March" is a reference or value, not a heading
_NOT_A_TITLE = re.compile(
    r"^(of|hereof|herein|hereunder|above|below|shall|applies|and|or|to|in|per|percent|%|"
    r"lakhs?|crores?|days?|months?|years?|hours?|january|february|march|april|may|june|"
    r"july|august|september|october|november|december)\b",
    re.IGNORECASE,
)
_MINOR_WORDS = {"a", "an", "and", "at", "by", "for", "from", "in", "of", "on", "or", "the", "to", "with"}
_ROMAN = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}


def _roman_to_int(value: str) -> int:
    total = 0
    for i, ch in enumerate(value.upper()):
        n = _ROMAN[ch]
        nxt = _ROMAN[value.upper()[i + 1]] if i + 1 < len(value) else 0
        total += -n if n < nxt else n
    return total


def _parse_number(raw: str) -> tuple[int, ...]:
    if raw.replace(".", "").isdigit():
        return tuple(int(p) for p in raw.split("."))
    return (_roman_to_int(raw),)


def _is_value_or_reference(title: str) -> bool:
    if not _NOT_A_TITLE.match(title):
        return False
    words = re.findall(r"[^\W_]+", title)
    title_cased = all(w[0].isupper() or w in _MINOR_WORDS for w in words)
    return len(words) < 2 or not title_cased or any(c.isdigit() for c in title)


def _candidate(line: str) -> tuple[tuple[int, ...], str] | None:
    """Return (number, title) if the line is shaped like a heading."""
    stripped = line.strip()
    if not stripped:
        return None
    # a long line is a heading only if it is a whole numbered clause ("4. The Vendor shall...")
    long_line = len(stripped) > MAX_HEADING_CHARS

    m = _WORD.match(stripped)
    if m and not long_line:
        rest = m.group(3).strip()
        title = rest.lstrip(".:-–—) ").strip()
        separated = rest[:1] in {":", "-", "–", "—", ")"}
        if rest and not separated and (not title[:1].isupper() or _is_value_or_reference(title)):
            return None  # "Section 3 of the IT Act applies."
        return _parse_number(m.group(2)), title

    m = _NUMERIC.match(stripped)
    if m:
        number, punct, title = m.group(1), m.group(2), (m.group(3) or "").strip()
        if not punct and ("." not in number or long_line):
            return None  # "2026 Annual fee", "30 days"
        if title:
            if not (title[:1].isupper() or title[:1] in "\"'“("):
                return None
            if _is_value_or_reference(title):
                return None  # "3.5 Lakhs shall be paid", "15. March 2026"
        return _parse_number(number), title
    return None


def _continues(prev: tuple[int, ...] | None, cur: tuple[int, ...]) -> bool:
    if prev is None:
        return cur[-1] == 1 or cur == (0,)  # numbering starts at 1 (or 1.1)
    if cur == prev + (1,):  # one level deeper: 6 → 6.1
        return True
    for depth in range(len(prev), 0, -1):  # same level or back up: 6.2 → 6.3, 6.3 → 7
        if cur == prev[: depth - 1] + (prev[depth - 1] + 1,):
            return True
    return False


def _skips(prev: tuple[int, ...] | None, cur: tuple[int, ...], later: set) -> bool:
    """True if cur jumps over a number or two that appears nowhere later (a deleted clause)."""
    if prev is None:
        return False
    for depth in range(len(prev), 0, -1):
        head, last = prev[: depth - 1], prev[depth - 1]
        if len(cur) == depth and cur[:-1] == head:
            if 1 < cur[-1] - last <= MAX_SKIPPED_NUMBERS + 1:
                return not any(head + (n,) in later for n in range(last + 1, cur[-1]))
    return False


def _hard_split(text: str, limit: int) -> list[str]:
    return [text[i : i + limit] for i in range(0, len(text), limit)]


def _split_long(heading: str, text: str) -> list[tuple[str, str]]:
    if len(text) <= MAX_CLAUSE_CHARS:
        return [(heading, text)]
    pieces: list[str] = []
    for piece in re.split(r"(?<=[.;:])\s+|\n{2,}", text):
        pieces.extend(
            _hard_split(piece, MAX_CLAUSE_CHARS) if len(piece) > MAX_CLAUSE_CHARS else [piece]
        )
    parts, current = [], ""
    for piece in pieces:
        if current and len(current) + len(piece) + 1 > MAX_CLAUSE_CHARS:
            parts.append(current)
            current = ""
        current = f"{current} {piece}".strip()
    if current:
        parts.append(current)
    return [(f"{heading} (part {i}/{len(parts)})", p) for i, p in enumerate(parts, 1)]


def _paragraph_groups(text: str) -> list[tuple[str, str]]:
    groups, current = [], ""
    for para in (p.strip() for p in re.split(r"\n\s*\n", text)):
        if not para:
            continue
        if current and len(current) + len(para) > FALLBACK_GROUP_CHARS:
            groups.append(current)
            current = ""
        current = f"{current}\n\n{para}".strip()
    if current:
        groups.append(current)
    return [(f"Paragraph group {i}", g) for i, g in enumerate(groups, 1)]


def extract_clauses(text: str) -> list[Clause]:
    lines = text.splitlines()
    sections: list[list] = []  # [heading, body_lines, needs_title, number]
    preamble: list[str] = []
    prev_number: tuple[int, ...] | None = None

    candidates = [_candidate(line) for line in lines]
    for position, (line, found) in enumerate(zip(lines, candidates)):
        if found and (
            _continues(prev_number, found[0])
            or _skips(
                prev_number,
                found[0],
                {c[0] for c in candidates[position + 1 :] if c},
            )
        ):
            prev_number = found[0]
            number = ".".join(str(n) for n in found[0])
            heading = line.strip()
            if len(heading) > MAX_HEADING_CHARS:
                heading = f"Clause {number}"  # body text in a heading would mislead matching
            sections.append([heading, [line.strip()], not found[1], number])
            continue
        target = sections[-1][1] if sections else preamble
        target.append(line)
        # A bare "7." heading takes its title from the next non-empty line
        if sections and sections[-1][2] and line.strip():
            sections[-1][0] = f"{sections[-1][0]} {line.strip()}"
            sections[-1][2] = False

    if len(sections) < MIN_HEADINGS:
        raw = [(str(i), h, body) for i, (h, body) in enumerate(_paragraph_groups(text), 1)]
    else:
        raw = []
        preamble_text = "\n".join(preamble).strip()
        if preamble_text:
            raw.append(("0", "Preamble", preamble_text))
        for heading, body, _, number in sections:
            raw.append((number, heading, "\n".join(body).strip()))

    clauses: list[Clause] = []
    for number, heading, body in raw:
        for part, (part_heading, part_text) in enumerate(_split_long(heading, body), 1):
            if part_text.strip():
                clause_id = f"C{number}" if part == 1 else f"C{number}-p{part}"
                clauses.append(Clause(clause_id=clause_id, heading=part_heading, text=part_text))
    return clauses
