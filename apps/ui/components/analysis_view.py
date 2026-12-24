"""Streamlit rendering for a ContractAnalysis API response, shared by the Analyze and Reports pages."""

import json
import os
import time
from datetime import datetime

import pandas as pd
import requests
import streamlit as st
from components.report_markdown import md_escape

API_URL = "http://localhost:8000/api/v1"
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


def _detail(response) -> str:
    try:
        detail = response.json().get("detail")
    except (ValueError, AttributeError):
        detail = None
    return str(detail or response.text or f"HTTP {response.status_code}")


def _call(method: str, path: str, **kwargs):
    """requests call that shows a clear error (and returns None) if the API is down."""
    try:
        return requests.request(
            method, f"{API_URL}{path}", timeout=kwargs.pop("timeout", 60), **kwargs
        )
    except requests.RequestException as exc:
        st.error(NOT_REACHABLE.format(url=API_URL, error=type(exc).__name__))
        return None


def _wait_for_job(job: dict, title: str) -> bool:
    """Poll a background job, showing a progress bar and the steps finished so far."""
    bar = st.progress(0.0, text=title)
    checklist = st.empty()
    waited = 0.0
    while job["status"] in ("queued", "running"):
        if waited > MAX_WAIT_SECONDS:
            st.error("This is taking unusually long. Check the API logs, then try again.")
            return False
        time.sleep(POLL_SECONDS)
        waited += POLL_SECONDS
        response = _call("GET", f"/jobs/{job['job_id']}", timeout=30)
        if response is None:
            return False
        if response.status_code != 200:
            st.error(_detail(response))
            return False
        job = response.json()
        bar.progress(min(float(job["progress"]), 1.0), text=f"{title}: {md_escape(job['step'])}")
        if job["steps_done"]:
            failed = job.get("steps_failed") or []
            checklist.markdown(
                "\n".join(
                    f"- ⚠️ {md_escape(s)} (had errors)" if s in failed else f"- ✓ {md_escape(s)}"
                    for s in job["steps_done"]
                )
            )
    if job["status"] == "failed":
        st.error(f"{title} failed: {md_escape(job.get('error') or 'unknown error')}")
        return False
    bar.progress(1.0, text=f"{title}: done")
    return True


def _start_job(path: str, params: dict | None = None) -> dict | None:
    response = _call("POST", path, timeout=60, params=params)
    if response is None:
        return None
    if response.status_code in (200, 202):
        return response.json()
    if response.status_code == 404:
        st.error("Document not found. Upload it again on the Upload page.")
    else:
        st.error(md_escape(_detail(response)))
    return None


def run_review(document_id: str) -> dict | None:
    """Run the review as a background job with live progress; store the result in session
    state so other pages can reuse it."""
    job = _start_job(f"/analysis/documents/{document_id}/jobs")
    if job is None or not _wait_for_job(job, "Reviewing the contract"):
        return None
    response = _call("GET", f"/analysis/documents/{document_id}")
    if response is None:
        return None
    if response.status_code != 200:
        st.error(md_escape(_detail(response)))
        return None
    data = response.json()
    st.session_state["last_analysis"] = data
    st.session_state.pop("redline", None)  # any earlier redline belongs to the old review
    return data


def create_redline(document_id: str, review_generated_at: str) -> tuple[bytes, dict] | None:
    """Draft the redlined Word file for the review on screen, as a background job.
    Returns (docx bytes, stats) or None."""
    job = _start_job(
        f"/redlines/documents/{document_id}/jobs",
        params={"review_generated_at": review_generated_at},
    )
    if job is None or not _wait_for_job(job, "Drafting tracked changes"):
        return None
    response = _call("GET", f"/redlines/documents/{document_id}")
    if response is None:
        return None
    if response.status_code != 200:
        st.error(md_escape(_detail(response)))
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
        response = _call(
            "POST",
            f"/analysis/documents/{document_id}/questions",
            json={"question": question},
            timeout=900,
        )
    if response is None:
        return None
    if response.status_code == 200:
        return response.json()
    if response.status_code == 404:
        st.error("Document not found. Upload it again on the Upload page.")
    else:
        st.error(md_escape(_detail(response)))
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
    elif incomplete:
        st.write("None found, but some steps failed, so this may be incomplete.")
    else:
        st.write("None found.")


def show_profile_and_summary(data: dict) -> None:
    profile = data.get("profile")
    if profile:
        st.markdown(f"**{profile['contract_type']}**: {profile['summary']}")
        cols = st.columns(3)
        parties = ", ".join(f"{p['name']} ({p['role']})" for p in profile.get("parties", []))
        cols[0].markdown(f"**Parties**  \n{parties or 'not stated'}")
        cols[1].markdown(f"**Governing law**  \n{profile.get('governing_law') or 'not stated'}")
        cols[2].markdown(
            f"**Jurisdiction / seat**  \n{profile.get('jurisdiction') or 'not stated'}"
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
    "AuthenticationError": "the `GROQ_API_KEY` in .env is invalid",
    "PermissionDeniedError": "the `GROQ_API_KEY` in .env can't use this model",
    "RateLimitError": "Groq's rate limit was hit; wait a minute and try again",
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
    """Say whether the review succeeded. False if there are no results to show."""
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
        for error in errors:
            st.warning(md_escape(error))
    else:
        st.success(f"Reviewed {data['clause_count']} clauses of {name}.")
    return True


def show_analysis(data: dict) -> None:
    if not show_review_status(data):
        return
    incomplete = bool(data.get("errors"))
    show_profile_and_summary(data)
    show_playbook(data)
    show_table(
        "⚠️ Risks",
        data["risks"],
        ["clause_id", "risk_level", "risk_type", "excerpt", "explanation", "recommendation"],
        incomplete,
    )
    show_table(
        "🧩 Missing clauses",
        data.get("missing_clauses", []),
        ["clause_name", "importance", "why_it_matters", "suggested_wording"],
        incomplete,
    )
    show_table(
        "📜 Compliance",
        data["compliance"],
        ["clause_id", "severity", "regulation", "issue", "recommendation", "excerpt"],
        incomplete,
    )
    show_table(
        "📅 Obligations",
        data["obligations"],
        ["clause_id", "obligated_party", "obligation", "deadline", "penalty", "excerpt"],
        incomplete,
    )
    if data.get("rejected"):
        with st.expander(f"🚫 {len(data['rejected'])} findings removed by the verifier"):
            st.dataframe(pd.DataFrame(data["rejected"]), width="stretch", hide_index=True)
