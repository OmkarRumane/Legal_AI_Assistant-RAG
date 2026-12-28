"""Text helpers shared by the verifier and the redline writer."""

import re
from typing import Optional

QUOTE_DASH_TABLE = str.maketrans(
    dict.fromkeys("\u201c\u201d", '"')
    | dict.fromkeys("\u2018\u2019", "'")
    | dict.fromkeys("\u2010\u2011\u2012\u2013\u2014\u2015\u2212", "-")
    | {"\u00a0": " "}
)


def _normalized_with_map(text: str) -> tuple[str, list[int]]:
    """Lower-case text with quotes/dashes unified and whitespace runs collapsed to one space,
    plus, for each normalized character, the index of the raw character it came from."""
    chars: list[str] = []
    index_map: list[int] = []
    previous_space = False
    for i, ch in enumerate(text.translate(QUOTE_DASH_TABLE)):
        if ch.isspace():
            if previous_space:
                continue
            ch = " "
            previous_space = True
        else:
            previous_space = False
        for lowered in ch.lower():  # e.g. "İ".lower() is two characters
            chars.append(lowered)
            index_map.append(i)
    return "".join(chars), index_map


def find_span(text: str, needle: str) -> Optional[tuple[int, int]]:
    """Find needle in text ignoring case, whitespace differences and quote/dash styles.

    Returns (start, end) indexes into the ORIGINAL text, or None if not found (or ambiguous
    because it is empty)."""
    target = re.sub(r"\s+", " ", needle.translate(QUOTE_DASH_TABLE)).strip().lower()
    if not target:
        return None
    normalized, index_map = _normalized_with_map(text)
    position = normalized.find(target)
    if position < 0:
        return None
    start = index_map[position]
    end = index_map[position + len(target) - 1] + 1
    return start, end
