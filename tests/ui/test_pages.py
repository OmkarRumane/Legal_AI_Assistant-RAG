import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

UI_DIR = Path(__file__).resolve().parents[2] / "apps" / "ui"
DOC_ID = "11111111-1111-1111-1111-111111111111"

ANALYSIS = {
    "document_id": DOC_ID,
    "filename": "msa.pdf",
    "generated_at": "2026-12-02T18:00:00Z",
    "clause_count": 6,
    "profile": {
        "contract_type": "MSA",
        "summary": "Software services",
        "parties": [{"name": "Acme", "role": "Client"}],
        "governing_law": "India",
        "jurisdiction": "Mumbai",
        "effective_date": None,
        "term": None,
    },
    "executive_summary": {
        "overall_risk": "High",
        "summary": "Uncapped liability.",
        "key_actions": ["Cap liability"],
    },
    "risks": [
        {
            "clause_id": "C4",
            "excerpt": "liability is unlimited for any loss",
            "risk_type": "Liability",
            "risk_level": "High",
            "explanation": "x",
            "recommendation": "y",
        }
    ],
    "obligations": [],
    "compliance": [],
    "missing_clauses": [
        {
            "clause_name": "Force Majeure",
            "importance": "Medium",
            "why_it_matters": "x",
            "suggested_wording": "y",
        }
    ],
    "playbook_name": "Ours",
    "playbook": [
        {
            "rule_id": "cap",
            "topic": "Limitation of liability",
            "status": "deviates",
            "severity": "High",
            "clause_id": "C4",
            "excerpt": "liability is unlimited for any loss",
            "standard_position": "1x fees",
            "explanation": "No cap",
            "suggested_change": "Add a cap",
        },
        {
            "rule_id": "law",
            "topic": "Governing law",
            "status": "meets",
            "severity": None,
            "clause_id": "C6",
            "excerpt": "laws of India",
            "standard_position": "Indian law",
            "explanation": "ok",
            "suggested_change": None,
        },
    ],
    "rejected": [],
    "errors": [],
}


class FakeAPI:
    def __init__(
        self, analysis=None, redline=None, fail_job=None, start_status=202, start_body=None, saved=False
    ):
        self.analysis = analysis or ANALYSIS
        self.redline = redline
        self.fail_job = fail_job
        self.start_status = start_status
        self.start_body = start_body
        self.calls: list[tuple[str, str]] = []
        self.polls = 0
        self.saved = saved

    @staticmethod
    def response(status=200, body=None, content=b"", headers=None):
        r = MagicMock(status_code=status, content=content, text=str(body))
        r.json.return_value = body
        r.headers = headers or {}
        return r

    def job(self, status, progress=0.5, steps=None, error=None):
        return {
            "job_id": "job-1",
            "kind": "review",
            "document_id": DOC_ID,
            "status": status,
            "progress": progress,
            "step": (steps or ["Queued"])[-1],
            "steps_done": steps or [],
            "error": error,
            "created_at": "2026-12-02T18:00:00Z",
            "updated_at": "2026-12-02T18:00:00Z",
        }

    def __call__(self, method, url, **kwargs):
        path = url.split("/api/v1", 1)[1]
        self.calls.append((method, path))
        if method == "POST" and path.endswith("/jobs"):
            return self.response(self.start_status, self.start_body or self.job("queued", 0.0))
        if method == "GET" and path.startswith("/jobs/"):
            self.polls += 1
            if self.polls == 1:
                return self.response(
                    200, self.job("running", 0.4, ["Split the contract into clauses"])
                )
            if self.fail_job:
                return self.response(200, self.job("failed", 0.4, error=self.fail_job))
            return self.response(
                200, self.job("done", 1.0, ["Split the contract into clauses", "Risk review"])
            )
        if method == "GET" and path.startswith("/analysis/documents/"):
            if not self.saved and ("POST", f"{path}/jobs") not in self.calls:
                return self.response(404, {"detail": "not reviewed yet"})
            return self.response(200, self.analysis)
        if method == "GET" and path.startswith("/redlines/documents/"):
            content, stats, review_at = self.redline
            headers = {"X-Redline-Stats": stats, "X-Review-Generated-At": review_at}
            return self.response(200, None, content=content, headers=headers)
        raise AssertionError(f"unexpected call {method} {path}")


@pytest.fixture(autouse=True)
def no_polling_delay(monkeypatch):
    monkeypatch.setenv("UI_POLL_SECONDS", "0")


def run_page(page: str, api, *buttons: str) -> AppTest:
    with patch("requests.request", side_effect=api):
        app = AppTest.from_file(str(UI_DIR / "views" / page), default_timeout=30)
        app.session_state["last_document_id"] = DOC_ID
        app.run()
        for label in buttons:
            next(b for b in app.button if b.label == label).click().run()
    return app


@pytest.fixture(autouse=True)
def ui_on_path(monkeypatch):
    # mirrors `streamlit run apps/ui/app.py`: apps/ui on sys.path
    monkeypatch.syspath_prepend(str(UI_DIR))
    yield
    for name in [m for m in sys.modules if m.startswith("components")]:
        sys.modules.pop(name)


@pytest.mark.parametrize(
    "page, button", [("analyze.py", "Review whole contract"), ("reports.py", "Generate report")]
)
def test_page_runs_review_job_with_progress_and_shows_summary(page, button):
    api = FakeAPI()
    app = run_page(page, api, button)

    assert not app.exception
    # the Reports page looks for a saved review before it draws its button, on the click too
    lookups = 2 if page == "reports.py" else 1
    assert api.calls == [
        *[("GET", f"/analysis/documents/{DOC_ID}")] * lookups,
        ("POST", f"/analysis/documents/{DOC_ID}/jobs"),
        ("GET", "/jobs/job-1"),
        ("GET", "/jobs/job-1"),
        ("GET", f"/analysis/documents/{DOC_ID}"),
    ]
    text = " ".join(m.value for m in app.markdown)
    assert "Overall risk: High" in text
    assert "✓ Risk review" in text
    assert any("Liability" in e.label for e in app.expander)
    assert any("Force Majeure" in e.label for e in app.expander)


def test_missing_api_key_shows_clear_error():
    api = FakeAPI(start_status=503, start_body={"detail": "GROQ_API_KEY is not set."})
    app = run_page("analyze.py", api, "Review whole contract")
    assert [e.value for e in app.error] == ["GROQ\\_API\\_KEY is not set."]


def test_failed_job_shows_its_error():
    app = run_page("analyze.py", FakeAPI(fail_job="Groq rate limit"), "Review whole contract")
    assert not app.exception
    assert [e.value for e in app.error] == ["Reviewing the contract failed: Groq rate limit"]


def test_api_not_running_shows_clear_error():
    import requests

    app = run_page(
        "analyze.py",
        MagicMock(side_effect=requests.ConnectionError("refused")),
        "Review whole contract",
    )
    assert not app.exception
    assert "Could not reach the API" in app.error[0].value


def test_analyze_page_shows_playbook_results():
    app = run_page("analyze.py", FakeAPI(), "Review whole contract")

    assert "Playbook check: Ours" in " ".join(m.value for m in app.markdown)
    playbook_table = app.dataframe[0].value
    assert list(playbook_table["status"]) == ["❌ Deviates", "✅ Meets"]


def test_playbook_page_saves_rules_in_the_session_library():
    rules = [
        {
            "rule_id": "cap",
            "topic": "Cap",
            "standard_position": "1x fees",
            "fallback_position": None,
            "severity_if_violated": "High",
            "applies_to": ["services", "nda"],
        }
    ]
    default = {"name": "Default", "rules": rules}
    calls = []

    def api(method, url, **kwargs):
        calls.append((method, url.split("/api/v1", 1)[1]))
        return FakeAPI.response(200, kwargs.get("json") or default)

    with patch("requests.request", side_effect=api):
        app = AppTest.from_file(str(UI_DIR / "views" / "playbook.py"), default_timeout=30)
        app.run()
        next(b for b in app.button if "Save playbook" in b.label).click().run()

    assert not app.exception
    assert calls == [("GET", "/playbook"), ("POST", "/playbook/validate")]
    saved = app.session_state["library"]["saved"]["Default"]["rules"]
    assert saved == [{**rules[0], "absence_meets": False}]
    assert "Saved 1 rule." in app.success[0].value


def test_playbook_page_numbers_a_rejected_rule_from_one():
    default = {"name": "Default", "rules": []}
    problem = {"loc": ["body", "rules", 1, "topic"], "msg": "Field required"}

    def api(method, url, **kwargs):
        if method == "GET":
            return FakeAPI.response(200, default)
        return FakeAPI.response(422, {"detail": [problem]})

    with patch("requests.request", side_effect=api):
        app = AppTest.from_file(str(UI_DIR / "views" / "playbook.py"), default_timeout=30)
        app.run()
        next(b for b in app.button if "Save playbook" in b.label).click().run()

    assert "rule 2 → topic: Field required" in app.error[0].value


def test_review_sends_the_users_key_and_playbook():
    mine = {"name": "Ours", "rules": [{"rule_id": "a", "topic": "A", "standard_position": "s"}]}
    api = FakeAPI()
    sent = []

    def spy(method, url, **kwargs):
        sent.append(kwargs)
        return api(method, url, **kwargs)

    with patch("requests.request", side_effect=spy):
        app = AppTest.from_file(str(UI_DIR / "views" / "analyze.py"), default_timeout=30)
        app.session_state["last_document_id"] = DOC_ID
        app.session_state["groq_key"] = "gsk_mine"
        app.session_state["library"] = {"active": "Ours", "saved": {"Ours": mine}}
        app.run()
        next(b for b in app.button if b.label == "Review whole contract").click().run()

    post = next(k for k in sent if "json" in k)
    assert post["json"] == {"playbook": mine}
    assert post["headers"] == {"X-Groq-Api-Key": "gsk_mine"}


def test_blank_cells_are_not_saved_as_nan():
    import pandas as pd

    from apps.ui.components.playbook_table import to_rules

    frame = pd.DataFrame(
        [
            {
                "rule_id": None,
                "topic": "Cap",
                "standard_position": "1x",
                "fallback_position": float("nan"),
                "severity_if_violated": None,
                "absence_meets": None,
                "applies_to": float("nan"),
            },
            {
                "rule_id": float("nan"),
                "topic": float("nan"),
                "standard_position": None,
                "fallback_position": None,
                "severity_if_violated": float("nan"),
                "absence_meets": None,
                "applies_to": None,
            },
        ]
    )
    assert to_rules(frame) == [
        {
            "rule_id": "Cap",
            "topic": "Cap",
            "standard_position": "1x",
            "fallback_position": None,
            "severity_if_violated": "Medium",
            "absence_meets": False,
            "applies_to": [],
        }
    ]


def test_reports_page_creates_redline_download():
    stats = (
        '{"edits_applied": 3, "clauses_added": 1, "not_placed": 1, '
        '"skipped": ["C9: x"], "skipped_total": 1, "errors": []}'
    )
    api = FakeAPI(redline=(b"PK-docx", stats, ANALYSIS["generated_at"]))
    app = run_page("reports.py", api, "Generate report", "Create redlined Word file")

    assert not app.exception
    assert ("POST", f"/redlines/documents/{DOC_ID}/jobs") in api.calls
    assert api.calls[-1] == ("GET", f"/redlines/documents/{DOC_ID}")
    assert "3 changes and 1 new clauses drafted." in app.success[-1].value


def test_redline_built_from_another_review_is_not_offered():
    stats = '{"edits_applied": 1, "clauses_added": 0, "not_placed": 0, "skipped": [], "errors": []}'
    api = FakeAPI(redline=(b"PK-docx", stats, "2020-01-01T00:00:00Z"))
    app = run_page("reports.py", api, "Generate report", "Create redlined Word file")

    assert "different review" in app.error[-1].value
    assert not any("changes and" in s.value for s in app.success)


def test_question_is_answered_with_citations_and_kept_in_history():
    answer = {
        "question": "Can we terminate early?",
        "answer": "Yes, on 30 days' notice under C2. Fees: $5,000.",
        "status": "answered",
        "citations": [
            {"clause_id": "C2", "excerpt": "Either party may terminate on 30 days notice"}
        ],
        "clauses_consulted": ["C2"],
    }
    calls = []

    def api(method, url, **kwargs):
        if method == "GET":
            return FakeAPI.response(404, {"detail": "not reviewed yet"})
        calls.append((method, url.split("/api/v1", 1)[1], kwargs.get("json")))
        return FakeAPI.response(200, answer)

    with patch("requests.request", side_effect=api):
        app = AppTest.from_file(str(UI_DIR / "views" / "analyze.py"), default_timeout=30)
        app.session_state["last_document_id"] = DOC_ID
        app.run()
        next(t for t in app.text_input if t.label == "Your question").input("Can we terminate early?")
        app.button[1].click().run()  # form's Ask button

    assert not app.exception
    assert calls == [
        ("POST", f"/analysis/documents/{DOC_ID}/questions", {"question": "Can we terminate early?"})
    ]
    text = " ".join(m.value for m in app.markdown)
    assert "**Q: Can we terminate early?**" in text
    assert "\\$5,000" in text  # else rendered as LaTeX
    assert "**C2**" in text
    assert app.session_state["qa"][DOC_ID][0]["status"] == "answered"


def test_review_where_every_ai_step_failed_shows_an_error_not_success():
    failed = {
        **ANALYSIS,
        "profile": None,
        "executive_summary": None,
        "risks": [],
        "obligations": [],
        "compliance": [],
        "missing_clauses": [],
        "playbook": [],
        "errors": [
            "classifier: step failed (NotFoundError)",
            "risk: clauses C1-C13 could not be analysed (NotFoundError)",
        ],
    }
    app = run_page("analyze.py", FakeAPI(analysis=failed), "Review whole contract")

    assert not app.exception
    assert not app.success
    assert "was not analysed" in app.error[0].value
    assert "`LLM_MODEL`" in app.error[0].value


def test_partial_failure_is_a_warning():
    partial = {
        **ANALYSIS,
        "errors": ["compliance: clauses C2-C3 could not be analysed (RateLimitError)"],
    }
    app = run_page("analyze.py", FakeAPI(analysis=partial), "Review whole contract")

    assert not app.success
    assert "1 step(s) failed" in app.warning[0].value
    assert "Groq's limit" in app.warning[0].value


def test_reports_page_warns_when_a_step_failed():
    partial = {
        **ANALYSIS,
        "risks": [],
        "errors": ["risk: clauses C1-C13 could not be analysed (RateLimitError)"],
    }
    app = run_page("reports.py", FakeAPI(analysis=partial), "Generate report")

    assert not app.exception
    assert "1 step(s) failed" in app.warning[0].value
    assert any("risk: clauses C1-C13" in m.value for m in app.expander[0].markdown)
    assert any("may be incomplete" in m.value for m in app.markdown)
    assert [m.value for m in app.metric][1] == "n/a"


def test_reports_page_shows_no_report_when_every_step_failed():
    failed = {
        **ANALYSIS,
        "profile": None,
        "executive_summary": None,
        "risks": [],
        "obligations": [],
        "compliance": [],
        "missing_clauses": [],
        "playbook": [],
        "errors": ["classifier: step failed (RateLimitError)"],
    }
    app = run_page("reports.py", FakeAPI(analysis=failed), "Generate report")

    assert not app.exception
    assert "was not analysed" in app.error[0].value
    assert "Create redlined Word file" not in [b.label for b in app.button]


def test_progress_list_marks_failed_steps():
    class FailedStepAPI(FakeAPI):
        def job(self, *args, **kwargs):
            return {**super().job(*args, **kwargs), "steps_failed": [1]}

    app = run_page("analyze.py", FailedStepAPI(), "Review whole contract")

    text = " ".join(m.value for m in app.markdown)
    assert "⚠️ Risk review (had errors)" in text
    assert "✓ Split the contract into clauses" in text


def test_progress_bar_says_when_waiting_for_the_rate_limit():
    class WaitingAPI(FakeAPI):
        def job(self, status, *args, **kwargs):
            job = super().job(status, *args, **kwargs)
            return {**job, "rate_limit_wait": 30} if status == "running" else job

    with patch("streamlit.progress") as progress:
        run_page("analyze.py", WaitingAPI(), "Review whole contract")

    texts = [c.kwargs["text"] for c in progress.return_value.progress.call_args_list]
    assert "Reviewing the contract: waiting for Groq's rate limit, about 30s left" in texts


@pytest.mark.parametrize("page", ["analyze.py", "reports.py"])
def test_saved_review_is_shown_without_running_it_again(page):
    api = FakeAPI(saved=True)
    app = run_page(page, api)

    assert not app.exception
    assert api.calls == [("GET", f"/analysis/documents/{DOC_ID}")]
    assert "Overall risk: High" in " ".join(m.value for m in app.markdown)
    assert [m.value for m in app.metric][1] == "1"


def test_home_page_loads():
    # AppTest has no browser, so the storage component is stubbed
    with patch("streamlit.components.v2.component", return_value=lambda **kwargs: None):
        app = AppTest.from_file(str(UI_DIR / "app.py"), default_timeout=30).run()

    assert not app.exception
    assert [s.value for s in app.subheader] == ["1. Upload", "2. Analyze", "3. Report"]


def test_saved_review_comes_back_after_switching_documents():
    other = "22222222-2222-2222-2222-222222222222"

    def api(method, url, **kwargs):
        doc = url.rsplit("/", 1)[1]
        return FakeAPI.response(200, {**ANALYSIS, "document_id": doc})

    with patch("requests.request", side_effect=api):
        app = AppTest.from_file(str(UI_DIR / "views" / "analyze.py"), default_timeout=30)
        app.session_state["last_document_id"] = DOC_ID
        app.run()
        for doc in (other, DOC_ID):
            app.text_input[0].input(doc).run()
            assert app.session_state["last_analysis"]["document_id"] == doc
            assert app.metric


def test_failed_upload_clears_the_previous_success():
    file = MagicMock(type="application/pdf", getvalue=lambda: b"x")
    file.name = "a.pdf"
    ok = FakeAPI.response(200, {"metadata": {"document_id": DOC_ID, "filename": "a.pdf"}})
    bad = FakeAPI.response(400, {"detail": "Unsupported file"})

    with (
        patch("streamlit.file_uploader", return_value=file),
        patch("requests.request", side_effect=[ok, bad]),
    ):
        app = AppTest.from_file(str(UI_DIR / "views" / "upload.py"), default_timeout=30)
        app.run()
        app.button[0].click().run()
        assert "Uploaded a" in app.success[0].value
        app.button[0].click().run()

    assert not app.success
    assert app.error[0].value == "Unsupported file"


def test_retry_button_reruns_only_failed_steps():
    partial = {**ANALYSIS, "errors": ["risk: clauses C1-C13 could not be analysed (X)"]}
    api = FakeAPI(analysis=partial, saved=True)
    seen = []

    def spy(method, url, **kwargs):
        seen.append((method, kwargs.get("params")))
        return api(method, url, **kwargs)

    run_page("analyze.py", spy, "Retry failed steps")

    assert ("POST", {"retry_failed": True}) in seen


@pytest.mark.parametrize(
    "stored", ["", "[]", '{"saved": 3}', '{"active": "x", "saved": {"x": {"rules": "no"}}}']
)
def test_broken_browser_storage_is_ignored(stored):
    from components.browser_store import parse

    assert parse(stored) == {"active": "", "saved": {}}


def test_reports_page_does_not_offer_to_generate_over_a_saved_review():
    api = FakeAPI(saved=True)
    app = run_page("reports.py", api)

    labels = [b.label for b in app.button]
    assert "Run the review again" in labels
    assert "Generate report" not in labels
    assert all(method == "GET" for method, _ in api.calls)


def test_chosen_side_is_sent_with_the_review():
    api = FakeAPI()
    sent = []

    def spy(method, url, **kwargs):
        if method == "POST":
            sent.append(kwargs.get("json"))
        return api(method, url, **kwargs)

    with patch("requests.request", side_effect=spy):
        app = AppTest.from_file(str(UI_DIR / "views" / "analyze.py"), default_timeout=30)
        app.session_state["last_document_id"] = DOC_ID
        app.run()
        next(t for t in app.text_input if t.label.startswith("Which side")).input("Client").run()
        next(b for b in app.button if b.label == "Review whole contract").click().run()

    assert not app.exception
    assert sent == [{"party": "Client"}]
