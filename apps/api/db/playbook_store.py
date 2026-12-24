"""The built-in default playbook. Users' own playbooks stay in their browser and are sent with
each review, so the server stores none."""

import hashlib
from pathlib import Path

from apps.api.models.playbook import Playbook

DEFAULT_PLAYBOOK_PATH = Path(__file__).resolve().parents[1] / "playbooks" / "default_playbook.json"


def load_default_playbook() -> Playbook:
    return Playbook.model_validate_json(DEFAULT_PLAYBOOK_PATH.read_text(encoding="utf-8"))


def playbook_key(playbook: Playbook) -> str:
    """Changes whenever any rule changes."""
    return hashlib.sha256(playbook.model_dump_json().encode()).hexdigest()[:16]
