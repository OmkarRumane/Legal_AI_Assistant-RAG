from fastapi import APIRouter

from apps.api.db.playbook_store import load_default_playbook
from apps.api.models.playbook import Playbook

router = APIRouter(prefix="/playbook", tags=["Playbook"])


@router.get("", response_model=Playbook)
def get_default_playbook():
    """The built-in playbook. Send your own with a review to use it instead."""
    return load_default_playbook()


@router.post("/validate", response_model=Playbook)
def validate_playbook(playbook: Playbook):
    """Check a playbook and return it in its stored form. Nothing is kept on the server."""
    return playbook
