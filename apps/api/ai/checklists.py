"""Built-in checklists of what each type of contract should cover."""

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Optional

from pydantic import BaseModel

CHECKLISTS_PATH = Path(__file__).resolve().parents[1] / "checklists" / "checklists.json"


class Checklist(BaseModel):
    name: str
    matches: list[str]
    items: list[str]


@lru_cache(maxsize=1)
def load_checklists() -> list[Checklist]:
    return [Checklist(**c) for c in json.loads(CHECKLISTS_PATH.read_text(encoding="utf-8"))]


def pick_checklist(contract_type: Optional[str]) -> Optional[Checklist]:
    """The first checklist whose words appear in the contract type."""
    kind = (contract_type or "").lower()
    return next(
        (
            checklist
            for checklist in load_checklists()
            if any(re.search(rf"\b{re.escape(word)}\b", kind) for word in checklist.matches)
        ),
        None,
    )
