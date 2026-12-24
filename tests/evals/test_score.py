import json

from apps.api.db.playbook_store import load_default_playbook
from evals.score import DEFAULT_KEY, score

KEY = json.loads(DEFAULT_KEY.read_text(encoding="utf-8"))


def test_key_covers_every_default_playbook_rule():
    assert set(KEY["playbook"]) == {r.rule_id for r in load_default_playbook().rules}


def test_counts_hits_misses_and_leaves_unrun_parts_out():
    analysis = {
        "risks": [
            {"clause_id": "C7", "risk_type": "Liability",
             "excerpt": "The Client\u2019s liability under this Agreement shall be unlimited"},
            {"clause_id": "C1", "risk_type": "Vague", "excerpt": "something else entirely here"},
        ],
        "playbook": [
            {"rule_id": "indemnity", "status": "deviates"},
            {"rule_id": "governing-law", "status": "not_addressed"},
        ],
        "compliance": [],
    }

    result = score(analysis, KEY)

    assert result["risks"]["found"] == 1
    assert result["risks"]["unmatched"] == ["C1 Vague"]
    assert result["playbook"]["found"] == 1 and result["playbook"]["total"] == 2
    assert "compliance" not in result and "missing_clauses" not in result
