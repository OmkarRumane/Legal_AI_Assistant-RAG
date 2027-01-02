import json
import os
import time
from datetime import datetime

import pandas as pd
import requests
import streamlit as st
from components.browser_store import active_playbook
from components.report_markdown import md_escape

API_URL = os.getenv("API_URL", "http://localhost:8000/api/v1")
RISK_ICON = {"High": "🔴", "Medium": "🟠", "Low": "🟢"}
PLAYBOOK_STATUS = {
    "meets": "✅ Meets",
    "fallback": "🟡 Fallback",
    "deviates": "❌ Deviates",
    "not_addressed": "⚪ Not addressed",
    "needs_review": "🔍 Needs review",
}


POLL_SECONDS = float(os.environ.get("UI_POLL_SECONDS", "2"))
MAX_WAIT_SECONDS = 30 * 60
NOT_REACHABLE = "Could not reach the API at {url}. Is it running? ({error})"


def error_detail(response) -> str:
    try:
        detail = response.json().get("detail")
    except (ValueError, AttributeError):
        detail = None
    return str(detail or response.text or f"HTTP {response.status_code}")


def call_api(method: str, path: str, **kwargs):
    """API down -> shows an error, returns None."""
    if key := st.session_state.get("groq_key", "").strip():
        kwargs["headers"] = {"X-Groq-Api-Key": key}
    try:
        return requests.request(
            method, f"{API_URL}{path}", timeout=kwargs.pop("timeout", 60), **kwargs
        )
    except requests.RequestException as exc:
        st.error(NOT_REACHABLE.format(url=API_URL, error=type(exc).__name__))
        return None


def _wait_for_job(job: dict, title: str) -> bool:
    bar = st.progress(0.0, text=title)
    checklist = st.empty()
    waited = 0.0
    while job["status"] in ("queued", "running"):
        if waited > MAX_WAIT_SECONDS:
            st.error("This is taking unusually long. Check the API logs, then try again.")
            return False
        time.sleep(POLL_SECONDS)
        waited += POLL_SECONDS
        response = call_api("GET", f"/jobs/{job['job_id']}", timeout=30)
        if response is None:
            return False
        if response.status_code != 200:
            st.error(error_detail(response))
            return False
        job = response.json()
        step = md_escape(job["step"])
        if job.get("rate_limit_wait"):
            left = int(job["rate_limit_wait"])
            left_text = f"{left}s" if left < 90 else f"{round(left / 60)} min"
            step = f"waiting for Groq's rate limit, about {left_text} left"
        bar.progress(min(float(job["progress"]), 1.0), text=f"{title}: {step}")
        if job["steps_done"]:
            failed = job.get("steps_failed") or []
            checklist.markdown(
                "\n".join(
                    f"- ⚠️ {md_escape(s)} (had errors)" if i in failed else f"- ✓ {md_escape(s)}"
                    for i, s in enumerate(job["steps_done"])
                )
            )
    if job["status"] == "failed":
        st.error(f"{title} failed: {md_escape(job.get('error') or 'unknown error')}")
        return False
    bar.progress(1.0, text=f"{title}: done")
    return True


def _start_job(path: str, params: dict | None = None, body: dict | None = None) -> dict | None:
    response = call_api(
        "POST", path, timeout=60, params=params, **({"json": body} if body else {})
    )
    if response is None:
        return None
    if response.status_code in (200, 202):
        return response.json()
    if response.status_code == 404:
        st.error("Document not found. Upload it again on the Upload page.")
    else:
        st.error(md_escape(error_detail(response)))
    return None


def load_saved_review(document_id: str) -> dict | None:
    """The review saved on the server. Falls back to this session's copy; quiet if there is none."""
    if not document_id:
        return None
    last = st.session_state.get("last_analysis")
    cached = last if last and last.get("document_id") == document_id else None
    try:
        response = requests.request(
            "GET", f"{API_URL}/analysis/documents/{document_id}", timeout=30
        )
    except requests.RequestException:
        return cached
    if response.status_code != 200:
        return cached
    st.session_state["last_analysis"] = response.json()
    return st.session_state["last_analysis"]


def party_input(document_id: str) -> str:
    """Which side the next review is written for; kept per document across pages."""
    sides = st.session_state.setdefault("sides", {})
    key = f"party_{document_id}"
    if key not in st.session_state and document_id in sides:
        st.session_state[key] = sides[document_id]
    party = st.text_input(
        "Which side are you? (optional)",
        key=key,
        max_chars=200,
        placeholder="e.g. Client, Tenant, Employee or your company's name",
        help="Risks, missing clauses, the summary and the redline are written from this side. "
        "The built-in playbook is written for the customer; edit it if you are the supplier.",
    ).strip()
    sides[document_id] = party
    return party


def run_review(document_id: str, retry_failed: bool = False, party: str = "") -> dict | None:
    """Stores the result in session state for other pages."""
    job = _start_job(
        f"/analysis/documents/{document_id}/jobs",
        params={"retry_failed": True} if retry_failed else None,
        body={
            **({"playbook": playbook} if (playbook := active_playbook()) else {}),
            **({"party": party} if party else {}),
        },
    )
    if job is None or not _wait_for_job(job, "Reviewing the contract"):
        return None
    response = call_api("GET", f"/analysis/documents/{document_id}")
    if response is None:
        return None
    if response.status_code != 200:
        st.error(md_escape(error_detail(response)))
        return None
    data = response.json()
    st.session_state["last_analysis"] = data
    st.session_state.pop("redline", None)  # earlier redline belongs to the old review
    return data


def create_redline(document_id: str, review_generated_at: str) -> tuple[bytes, dict] | None:
    job = _start_job(
        f"/redlines/documents/{document_id}/jobs",
        params={"review_generated_at": review_generated_at},
    )
    if job is None or not _wait_for_job(job, "Drafting tracked changes"):
        return None
    response = call_api("GET", f"/redlines/documents/{document_id}")
    if response is None:
        return None
    if response.status_code != 200:
        st.error(md_escape(error_detail(response)))
        return None
    built_from = response.headers.get("X-Review-Generated-At", "")
    if not _same_time(built_from, review_generated_at):
        st.error("The redline on the server was built from a different review. Try again.")
        return None
    try:
        stats = json.loads(response.headers.get("X-Redline-Stats", "{}"))
    except ValueError:
        stats = {}
    return response.content, stats


def _same_time(a: str, b: str) -> bool:
    try:
        return datetime.fromisoformat(a.replace("Z", "+00:00")) == datetime.fromisoformat(
            b.replace("Z", "+00:00")
        )
    except (ValueError, AttributeError):
        return False


ANSWER_STATUS = {
    "answered": ("✅", "Answered from the contract"),
    "not_in_contract": ("⚪", "Not covered by this contract"),
    "unverified": (
        "⚠️",
        "Unverified: the quotes behind this answer could not be found in the contract",
    ),
}


def ask_question(document_id: str, question: str) -> dict | None:
    with st.spinner("Reading the relevant clauses…"):
        response = call_api(
            "POST",
            f"/analysis/documents/{document_id}/questions",
            json={"question": question},
            timeout=1500,
        )
    if response is None:
        return None
    if response.status_code == 200:
        return response.json()
    if response.status_code == 404:
        st.error("Document not found. Upload it again on the Upload page.")
    else:
        st.error(md_escape(error_detail(response)))
    return None


def show_answer(answer: dict) -> None:
    icon, label = ANSWER_STATUS.get(answer.get("status"), ("", ""))
    with st.container(border=True):
        st.markdown(f"**Q: {md_escape(answer['question'])}**")
        st.markdown(md_escape(answer["answer"]))
        st.caption(f"{icon} {label}")
        for citation in answer.get("citations", []):
            st.markdown(
                f"> **{md_escape(citation['clause_id'])}**: “{md_escape(citation['excerpt'])}”"
            )


def show_table(title: str, rows: list[dict], columns: list[str], incomplete: bool = False) -> None:
    st.markdown(f"#### {title} ({len(rows)})")
    if rows:
        frame = pd.DataFrame(rows)
        st.dataframe(frame[[c for c in columns if c in frame]], width="stretch", hide_index=True)
    else:
        _empty(incomplete)


def show_profile_and_summary(data: dict) -> None:
    profile = data.get("profile")
    if profile:
        st.markdown(
            f"**{md_escape(profile['contract_type'])}**: {md_escape(profile['summary'])}"
        )
        cols = st.columns(3)
        parties = ", ".join(
            f"{md_escape(p['name'])} ({md_escape(p['role'])})" for p in profile.get("parties", [])
        )
        cols[0].markdown(f"**Parties**  \n{parties or 'not stated'}")
        cols[1].markdown(f"**Governing law**  \n{md_escape(profile.get('governing_law') or 'not stated')}")
        cols[2].markdown(
            f"**Jurisdiction / seat**  \n{md_escape(profile.get('jurisdiction') or 'not stated')}"
        )

    summary = data.get("executive_summary")
    if summary:
        level = summary["overall_risk"]
        st.markdown(f"### {RISK_ICON.get(level, '')} Overall risk: {md_escape(level)}")
        st.markdown(md_escape(summary["summary"]))
        if summary.get("key_actions"):
            st.markdown("**Key actions**")
            for i, action in enumerate(summary["key_actions"], 1):
                st.markdown(f"{i}. {md_escape(action)}")


def show_playbook(data: dict, only_gaps: bool = False) -> None:
    findings = data.get("playbook") or []
    if not findings:
        return
    counts = {s: sum(f["status"] == s for f in findings) for s in PLAYBOOK_STATUS}
    st.markdown(f"#### 📘 Playbook check: {md_escape(data.get('playbook_name') or 'playbook')}")
    st.caption(" · ".join(f"{label}: {counts[s]}" for s, label in PLAYBOOK_STATUS.items()))
    rows = [
        {**f, "status": PLAYBOOK_STATUS.get(f["status"], f["status"])}
        for f in findings
        if not only_gaps or f["status"] != "meets"
    ]
    if rows:
        columns = [
            "topic",
            "status",
            "severity",
            "clause_id",
            "excerpt",
            "explanation",
            "suggested_change",
        ]
        frame = pd.DataFrame(rows)
        st.dataframe(frame[[c for c in columns if c in frame]], width="stretch", hide_index=True)


ERROR_HINTS = {
    "NotFoundError": "the Groq model in `LLM_MODEL` doesn't exist any more (Groq retires models "
    "regularly; see console.groq.com/docs/models)",
    "AuthenticationError": "your Groq API key is invalid",
    "PermissionDeniedError": "your Groq API key can't use this model",
    "RateLimitError": "Groq's limit for your key was hit; if the daily limit is used up this takes "
    "hours, after which Retry failed steps finishes the review",
    "APIConnectionError": "the API couldn't reach Groq; check the internet connection",
    "APITimeoutError": "Groq took too long to answer; try again",
}


def _diagnose(errors: list[str]) -> str:
    for name, hint in ERROR_HINTS.items():
        if any(name in e for e in errors):
            return f"Likely cause: {hint}."
    return "Details are in the API terminal log."


def _nothing_analysed(data: dict) -> bool:
    keys = ("risks", "obligations", "compliance", "missing_clauses", "playbook")
    return (
        bool(data.get("errors"))
        and not data.get("profile")
        and not data.get("executive_summary")
        and not any(data.get(k) for k in keys)
    )


def show_review_status(data: dict) -> bool:
    """False = no results to show."""
    name = md_escape(data.get("filename") or "the document")
    errors = data.get("errors") or []
    if _nothing_analysed(data):
        st.error(
            f"The AI steps failed, so {name} was not analysed. {_diagnose(errors)} "
            "Fix it and run the review again."
        )
        with st.expander("Error details"):
            for error in errors:
                st.write(f"- {md_escape(error)}")
        return False
    if errors:
        st.warning(
            f"Reviewed {data['clause_count']} clauses of {name}, but {len(errors)} step(s) "
            f"failed, so results may be incomplete. {_diagnose(errors)}"
        )
        with st.expander("Failed steps"):
            for error in errors:
                st.write(f"- {md_escape(error)}")
        if st.button("Retry failed steps", help="Keeps the results that already worked."):
            if run_review(data["document_id"], retry_failed=True, party=data.get("party") or ""):
                st.rerun()
    else:
        side = f" for {md_escape(data['party'])}" if data.get("party") else ""
        st.success(f"Reviewed {data['clause_count']} clauses of {name}{side}.")
    return True


def _empty(incomplete: bool) -> None:
    if incomplete:
        st.write("None found, but some steps failed, so this may be incomplete.")
    else:
        st.write("None found.")


def _field(label: str, value) -> None:
    if value:
        st.markdown(f"**{label}:** {md_escape(value)}")


def show_risks(risks: list[dict], incomplete: bool) -> None:
    if not risks:
        _empty(incomplete)
    order = list(RISK_ICON)
    for risk in sorted(
        risks, key=lambda r: order.index(r["risk_level"]) if r["risk_level"] in order else 3
    ):
        title = (
            f"{RISK_ICON.get(risk['risk_level'], '')} {md_escape(risk['risk_level'])} · "
            f"{md_escape(risk.get('clause_id'))} · {md_escape(risk.get('risk_type'))}"
        )
        with st.expander(title, expanded=risk["risk_level"] == "High"):
            if risk.get("excerpt"):
                st.markdown(f"> {md_escape(risk['excerpt'])}")
            _field("Why it matters", risk.get("explanation"))
            _field("Recommendation", risk.get("recommendation"))


def show_missing(clauses: list[dict], incomplete: bool) -> None:
    if not clauses:
        _empty(incomplete)
    for clause in clauses:
        title = (
            f"{RISK_ICON.get(clause.get('importance'), '')} {md_escape(clause['clause_name'])}"
        )
        with st.expander(title):
            _field("Importance", clause.get("importance"))
            _field("Why it matters", clause.get("why_it_matters"))
            _field("Suggested wording", clause.get("suggested_wording"))


def _count(data: dict, step: str, count: int):
    """n/a when nothing was found only because that step failed."""
    failed = any(e.startswith(f"{step}:") for e in data.get("errors") or [])
    return "n/a" if failed and not count else count


def show_results(data: dict, report: bool = False) -> None:
    """report=True narrows to High/Medium risks and playbook gaps."""
    incomplete = bool(data.get("errors"))
    risks = data["risks"]
    if report:
        risks = [r for r in risks if r["risk_level"] in ("High", "Medium")]
    missing = data.get("missing_clauses", [])
    playbook = data.get("playbook") or []
    gaps = sum(f["status"] != "meets" for f in playbook)

    overall = (data.get("executive_summary") or {}).get("overall_risk")
    metrics = [
        ("Overall risk", f"{RISK_ICON.get(overall, '')} {overall}" if overall else "n/a"),
        ("High risks", _count(data, "risk", sum(r["risk_level"] == "High" for r in risks))),
        ("Missing clauses", _count(data, "missing_clauses", len(missing))),
        ("Playbook gaps", _count(data, "playbook", gaps)),
        ("Compliance", _count(data, "compliance", len(data["compliance"]))),
    ]
    for column, (label, value) in zip(st.columns(len(metrics)), metrics):
        column.metric(label, value, border=True)

    summary, book, risk_tab, missing_tab, compliance, obligations = st.tabs(
        [
            "Summary",
            f"Playbook ({gaps})",
            f"{'Top risks' if report else 'Risks'} ({len(risks)})",
            f"Missing clauses ({len(missing)})",
            f"Compliance ({len(data['compliance'])})",
            f"Obligations ({len(data['obligations'])})",
        ]
    )
    with summary:
        show_profile_and_summary(data)
    with book:
        if playbook:
            show_playbook(data, only_gaps=report)
        else:
            _empty(incomplete)
    with risk_tab:
        show_risks(risks, incomplete)
    with missing_tab:
        if data.get("checklist"):
            st.caption(f"Checked against the {md_escape(data['checklist'])} checklist.")
        show_missing(missing, incomplete)
    with compliance:
        show_table(
            "📜 Compliance",
            data["compliance"],
            ["clause_id", "severity", "regulation", "issue", "recommendation", "excerpt"],
            incomplete,
        )
    with obligations:
        show_table(
            "📅 Obligations",
            data["obligations"],
            ["clause_id", "obligated_party", "obligation", "deadline", "penalty", "excerpt"],
            incomplete,
        )


def show_analysis(data: dict) -> None:
    if not show_review_status(data):
        return
    show_results(data)
    if data.get("rejected"):
        with st.expander(f"🚫 {len(data['rejected'])} findings removed by the verifier"):
            st.dataframe(pd.DataFrame(data["rejected"]), width="stretch", hide_index=True)
