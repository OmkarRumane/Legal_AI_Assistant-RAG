import pytest

from apps.api.db import playbook_store
from apps.api.db.playbook_store import load_playbook, reset_playbook, save_playbook
from apps.api.models.playbook import Playbook, PlaybookRule


@pytest.fixture(autouse=True)
def tmp_custom(tmp_path, monkeypatch):
    path = tmp_path / "data" / "playbook.json"
    monkeypatch.setattr(playbook_store, "CUSTOM_PLAYBOOK_PATH", str(path))
    return path


def custom() -> Playbook:
    return Playbook(
        name="Ours",
        rules=[PlaybookRule(rule_id="cap", topic="Cap", standard_position="1x fees")],
    )


def test_default_until_saved_then_custom_then_reset():
    playbook, is_custom = load_playbook()
    assert not is_custom and len(playbook.rules) >= 10

    save_playbook(custom())
    playbook, is_custom = load_playbook()
    assert is_custom and playbook == custom()

    reset_playbook()
    assert load_playbook()[1] is False
    reset_playbook()  # idempotent


def test_corrupt_custom_file_falls_back_to_default(tmp_custom):
    tmp_custom.parent.mkdir(parents=True)
    tmp_custom.write_text("{not json", encoding="utf-8")
    playbook, is_custom = load_playbook()
    assert not is_custom and len(playbook.rules) >= 10


def test_several_playbooks_can_be_saved_and_switched():
    ours, theirs = custom(), custom().model_copy(update={"name": "Vendor side"})
    save_playbook(ours)
    save_playbook(theirs)
    assert playbook_store.list_playbooks() == {"ours": "Ours", "vendor-side": "Vendor side"}
    assert load_playbook()[0].name == "Vendor side"

    playbook_store.set_active("ours")
    assert load_playbook()[0].name == "Ours"
    reset_playbook()
    assert playbook_store.list_playbooks() == {"vendor-side": "Vendor side"}
    with pytest.raises(KeyError):
        playbook_store.set_active("../secret")


def test_playbook_saved_by_an_earlier_version_is_still_used(tmp_custom):
    tmp_custom.parent.mkdir(parents=True)
    tmp_custom.write_text(custom().model_dump_json(), encoding="utf-8")
    assert load_playbook() == (custom(), True)
    assert playbook_store.list_playbooks() == {"saved": "Ours"}
