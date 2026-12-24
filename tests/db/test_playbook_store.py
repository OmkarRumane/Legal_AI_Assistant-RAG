from apps.api.db.playbook_store import load_default_playbook, playbook_key


def test_default_playbook_loads_and_its_key_follows_the_rules():
    playbook = load_default_playbook()
    assert len(playbook.rules) >= 10
    fewer = playbook.model_copy(update={"rules": playbook.rules[1:]})
    assert playbook_key(playbook) != playbook_key(fewer)
