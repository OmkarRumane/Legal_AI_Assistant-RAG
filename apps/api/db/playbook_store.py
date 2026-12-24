"""Playbook storage: the built-in default plus any number of saved ones, one of them active.

Saved playbooks live in data/playbooks/<id>.json and the active id in data/playbooks/active.
A data/playbook.json written by an earlier version is listed with the id "saved".
"""

import hashlib
import os
import re
import tempfile
from pathlib import Path
from typing import Optional

from loguru import logger
from pydantic import ValidationError

from apps.api.models.playbook import Playbook

DEFAULT_PLAYBOOK_PATH = Path(__file__).resolve().parents[1] / "playbooks" / "default_playbook.json"
CUSTOM_PLAYBOOK_PATH = "data/playbook.json"
DEFAULT_ID = "default"
LEGACY_ID = "saved"


def load_default_playbook() -> Playbook:
    return Playbook.model_validate_json(DEFAULT_PLAYBOOK_PATH.read_text(encoding="utf-8"))


def _directory() -> Path:
    return Path(CUSTOM_PLAYBOOK_PATH).parent / "playbooks"


def _path_for(playbook_id: str) -> Path:
    if playbook_id == LEGACY_ID:
        return Path(CUSTOM_PLAYBOOK_PATH)
    return _directory() / f"{playbook_id}.json"


def _read(path: Path) -> tuple[Optional[Playbook], Optional[str]]:
    """Return (playbook, problem). Both None when there is no such file."""
    try:
        return Playbook.model_validate_json(path.read_text(encoding="utf-8")), None
    except FileNotFoundError:
        return None, None
    except (OSError, ValidationError, ValueError) as exc:
        return None, f"Your saved playbook ({path.name}) is invalid, so the default is used: {exc}"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # unique temp file + atomic replace: concurrent saves can't interleave or leave half a file
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False
    ) as tmp:
        tmp.write(text)
    os.replace(tmp.name, path)


def list_playbooks() -> dict[str, str]:
    """Saved playbooks that can be read, as {id: name}."""
    paths = {LEGACY_ID: Path(CUSTOM_PLAYBOOK_PATH)}
    paths.update({p.stem: p for p in sorted(_directory().glob("*.json"))})
    found = {playbook_id: _read(path)[0] for playbook_id, path in paths.items()}
    return {playbook_id: p.name for playbook_id, p in found.items() if p}


def active_id() -> str:
    try:
        chosen = (_directory() / "active").read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        chosen = LEGACY_ID if Path(CUSTOM_PLAYBOOK_PATH).exists() else DEFAULT_ID
    valid = chosen in (DEFAULT_ID, LEGACY_ID) or re.fullmatch(r"[a-z0-9-]+", chosen)
    return chosen if valid else DEFAULT_ID


def set_active(playbook_id: str) -> None:
    """Raises KeyError if there is no such playbook."""
    if playbook_id != DEFAULT_ID and playbook_id not in list_playbooks():
        raise KeyError(playbook_id)
    _write(_directory() / "active", playbook_id)


def load_playbook() -> tuple[Playbook, bool]:
    """Return (playbook, is_custom). A corrupt or missing saved file falls back to the default."""
    chosen = active_id()
    if chosen != DEFAULT_ID:
        playbook, problem = _read(_path_for(chosen))
        if playbook:
            return playbook, True
        if problem:
            logger.warning(problem)
    return load_default_playbook(), False


def custom_playbook_problem() -> Optional[str]:
    """Why the active playbook can't be used, if it can't; for showing in the UI."""
    chosen = active_id()
    return None if chosen == DEFAULT_ID else _read(_path_for(chosen))[1]


def save_playbook(playbook: Playbook) -> None:
    """Save under the playbook's name and make it active. A new name makes a new playbook."""
    playbook_id = re.sub(r"[^a-z0-9]+", "-", playbook.name.lower()).strip("-")[:60] or "playbook"
    if playbook_id in (DEFAULT_ID, LEGACY_ID):
        playbook_id = f"my-{playbook_id}"
    if active_id() == LEGACY_ID and list_playbooks().get(LEGACY_ID) == playbook.name:
        playbook_id = LEGACY_ID
    _write(_path_for(playbook_id), playbook.model_dump_json(indent=2))
    _write(_directory() / "active", playbook_id)


def reset_playbook() -> None:
    """Delete the active saved playbook and go back to the default."""
    chosen = active_id()
    if chosen != DEFAULT_ID:
        _path_for(chosen).unlink(missing_ok=True)
    _write(_directory() / "active", DEFAULT_ID)


def playbook_key(playbook: Playbook) -> str:
    """Changes whenever any rule changes."""
    return hashlib.sha256(playbook.model_dump_json().encode()).hexdigest()[:16]
