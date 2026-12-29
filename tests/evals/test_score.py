import json

import pytest

from apps.api.ai.chunking.clause_extractor import extract_clauses
from apps.api.db.playbook_store import load_default_playbook
from evals.build_contracts import SOURCE
from evals.score import DEFAULT_KEY, KEY_DIR, latest_reviews, load_keys, score, totals

KEY = json.loads(DEFAULT_KEY.read_text(encoding="utf-8"))


def test_key_covers_every_default_playbook_rule():
    assert set(KEY["playbook"]) == {r.rule_id for r in load_default_playbook().rules}


def test_counts_hits_and_misses():
    analysis = {
        "risks": [
            {
                "clause_id": "C7",
                "risk_type": "Liability",
                "excerpt": "The Client\u2019s liability under this Agreement shall be unlimited",
            },
            {
                "clause_id": "C1",
                "risk_type": "Vague",
                "excerpt": "something else entirely here",
            },
        ],
        "playbook": [
            {"rule_id": "indemnity", "status": "deviates"},
            {"rule_id": "governing-law", "status": "not_addressed"},
        ],
        "compliance": [],
        "errors": [],
    }

    result = score(analysis, KEY)

    assert result["risks"]["found"] == 1
    assert result["risks"]["unmatched"] == ["C1 Vague"]
    assert result["playbook"]["found"] == 1 and result["playbook"]["total"] == 2
    assert result["compliance"]["found"] == 0 and result["compliance"]["total"] == 2
    assert "missing_clauses" not in result


def test_empty_result_from_a_failed_step_is_not_scored():
    analysis = {
        "risks": [],
        "missing_clauses": [],
        "errors": ["risk: clauses C1-C4 could not be analysed (RateLimitError)"],
    }

    result = score(analysis, KEY)

    assert "risks" not in result
    assert result["missing_clauses"]["found"] == 0


def test_totals_use_the_newest_review_of_each_contract(tmp_path):
    for index, (when, excerpt) in enumerate(
        [
            ("2026-01-01", "something else entirely here"),
            ("2026-02-01", KEY["risks"][0]["quote"]),
        ]
    ):
        review = {
            "filename": KEY["contract"],
            "generated_at": when,
            "risks": [{"clause_id": "C1", "risk_type": "Vague", "excerpt": excerpt}],
        }
        (tmp_path / f"{index}.analysis.json").write_text(
            json.dumps(review), encoding="utf-8"
        )

    reviews = latest_reviews(tmp_path, set(load_keys()))
    summed = totals([score(reviews[KEY["contract"]], KEY)])

    assert summed["risks"] == {"found": 1, "total": len(KEY["risks"]), "unmatched": 0}


@pytest.mark.parametrize("path", sorted(KEY_DIR.glob("*.json")), ids=lambda p: p.stem)
def test_key_matches_its_contract(path):
    key = json.loads(path.read_text(encoding="utf-8"))
    text = (SOURCE / f"{path.stem}.txt").read_text(encoding="utf-8")
    rules = {r.rule_id for r in load_default_playbook().rules}

    assert key["contract"] == f"{path.stem}.docx"
    assert len(extract_clauses(text)) >= 5
    for risk in key["risks"]:
        for quote in (risk["quote"], risk.get("also", risk["quote"])):
            assert len(quote) >= 20 and quote in text, risk["name"]
    assert set(key.get("playbook", {})) <= rules


def test_a_partly_failed_step_is_not_scored():
    analysis = {
        "playbook": [{"rule_id": "indemnity", "status": "deviates"}],
        "errors": ["playbook: rule 'Renewal' could not be checked (RateLimitError)"],
    }

    assert "playbook" not in score(analysis, KEY)


def test_compliance_and_missing_clause_findings_outside_the_key_are_listed():
    analysis = {
        "compliance": [{"regulation": "Stamp Act", "issue": "unstamped"}],
        "missing_clauses": [{"clause_name": "Warranties"}],
    }
    key = {"risks": [], "compliance": [], "missing_clauses": []}

    result = score(analysis, key)

    assert result["compliance"]["unmatched"] == ["Stamp Act"]
    assert result["missing_clauses"]["unmatched"] == ["Warranties"]
