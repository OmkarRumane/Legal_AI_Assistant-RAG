"""Active playbook storage.

The repo ships a default playbook. Once a user saves their own (from the Playbook page or
PUT /playbook), it is stored in data/playbook.json and used instead. Deleting that file,
or calling reset_playbook(), returns to the default.
"""

import hashlib
import os
import tempfile
from pathlib import Path
from typing import Optional

from loguru import logger
from pydantic import ValidationError

from apps.api.models.playbook import Playbook

DEFAULT_PLAYBOOK_PATH = Path(__file__).resolve().parents[1] / "playbooks" / "default_playbook.json"
CUSTOM_PLAYBOOK_PATH = "data/playbook.json"


def load_default_playbook() -> Playbook:
    return Playbook.model_validate_json(DEFAULT_PLAYBOOK_PATH.read_text(encoding="utf-8"))


def _load_custom() -> tuple[Optional[Playbook], Optional[str]]:
    """Return (playbook, problem). Both None when no custom playbook is saved."""
    path = Path(CUSTOM_PLAYBOOK_PATH)
    try:
        return Playbook.model_validate_json(path.read_text(encoding="utf-8")), None
    except FileNotFoundError:
        return None, None
    except (OSError, ValidationError, ValueError) as exc:
        return (
            None,
            f"Your saved playbook ({CUSTOM_PLAYBOOK_PATH}) is invalid, so the default is used: {exc}",
        )


def load_playbook() -> tuple[Playbook, bool]:
    """Return (playbook, is_custom). A corrupt custom file falls back to the default."""
    playbook, problem = _load_custom()
    if playbook:
        return playbook, True
    if problem:
        logger.warning(problem)
    return load_default_playbook(), False


def custom_playbook_problem() -> Optional[str]:
    """Why the saved playbook can't be used, if it can't; for showing in the UI."""
    return _load_custom()[1]


def save_playbook(playbook: Playbook) -> None:
    directory = os.path.dirname(CUSTOM_PLAYBOOK_PATH) or "."
    os.makedirs(directory, exist_ok=True)
    # unique temp file + atomic replace: concurrent saves can't interleave or leave half a file
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=directory, suffix=".tmp", delete=False
    ) as tmp:
        tmp.write(playbook.model_dump_json(indent=2))
    os.replace(tmp.name, CUSTOM_PLAYBOOK_PATH)


def reset_playbook() -> None:
    Path(CUSTOM_PLAYBOOK_PATH).unlink(missing_ok=True)


def playbook_key(playbook: Playbook) -> str:
    """Changes whenever any rule changes."""
    return hashlib.sha256(playbook.model_dump_json().encode()).hexdigest()[:16]
