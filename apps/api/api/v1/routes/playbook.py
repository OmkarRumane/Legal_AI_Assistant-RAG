from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from apps.api.db.playbook_store import (
    active_id,
    custom_playbook_problem,
    list_playbooks,
    load_playbook,
    reset_playbook,
    save_playbook,
    set_active,
)
from apps.api.models.playbook import Playbook

router = APIRouter(prefix="/playbook", tags=["Playbook"])


class PlaybookResponse(BaseModel):
    playbook: Playbook
    is_custom: bool
    warning: Optional[str] = None
    id: str
    saved: dict[str, str]


class ActivePlaybook(BaseModel):
    id: str


def _current() -> PlaybookResponse:
    playbook, is_custom = load_playbook()
    return PlaybookResponse(
        playbook=playbook,
        is_custom=is_custom,
        warning=custom_playbook_problem(),
        id=active_id() if is_custom else "default",
        saved=list_playbooks(),
    )


@router.get("", response_model=PlaybookResponse)
def get_playbook():
    """The playbook used for reviews, and the saved ones you can switch to."""
    return _current()


@router.put("", response_model=PlaybookResponse)
def update_playbook(playbook: Playbook):
    """Save a playbook under its name and use it. It applies to the next review."""
    save_playbook(playbook)
    return _current()


@router.put("/active", response_model=PlaybookResponse)
def choose_playbook(choice: ActivePlaybook):
    """Use another saved playbook, or "default", from the next review on."""
    try:
        set_active(choice.id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="No such playbook") from exc
    return _current()


@router.delete("", response_model=PlaybookResponse)
def delete_active_playbook():
    """Delete the saved playbook in use and go back to the built-in default."""
    reset_playbook()
    return _current()
