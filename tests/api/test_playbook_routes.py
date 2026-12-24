from fastapi.testclient import TestClient

from apps.api.main import app

client = TestClient(app)


def test_get_returns_default_playbook():
    assert len(client.get("/api/v1/playbook").json()["rules"]) >= 10


def test_validate_normalizes_and_keeps_nothing():
    mine = {
        "name": "Ours",
        "rules": [{"rule_id": "Cap", "topic": "Cap", "standard_position": "1x fees"}],
    }
    checked = client.post("/api/v1/playbook/validate", json=mine)
    assert checked.status_code == 200
    assert checked.json()["rules"][0]["rule_id"] == "cap"
    assert client.get("/api/v1/playbook").json()["name"] != "Ours"


def test_invalid_playbook_is_rejected():
    rule = {"rule_id": "a", "topic": "A", "standard_position": "s"}
    bad = {"name": "x", "rules": [rule, {**rule, "rule_id": "A"}]}
    assert client.post("/api/v1/playbook/validate", json=bad).status_code == 422
