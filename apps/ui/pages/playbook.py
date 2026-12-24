import os
import requests
import streamlit as st
from components.playbook_table import to_frame, to_rules

API_URL = os.getenv("API_URL", "http://localhost:8000/api/v1")
SEVERITIES = ["High", "Medium", "Low"]

st.header("📘 Playbook")
st.caption(
    "Your company's standard positions. Every contract review checks each rule and reports "
    "whether the contract meets it, only meets the fallback, deviates, or doesn't address it."
)


def api(method: str, json: dict | None = None) -> dict | None:
    try:
        response = requests.request(method, f"{API_URL}/playbook", json=json, timeout=30)
    except requests.RequestException as exc:
        st.error(f"Could not reach the API at {API_URL}. Is it running? ({type(exc).__name__})")
        return None
    if response.status_code == 200:
        return response.json()
    if response.status_code == 422:
        problems = [
            f"{' → '.join(str(p) for p in e.get('loc', [])[1:])}: {e.get('msg')}"
            for e in response.json().get("detail", [])
        ]
        st.error("The playbook was not saved:\n\n" + "\n".join(f"- {p}" for p in problems))
        return None
    st.error(response.text)
    return None


if "playbook" not in st.session_state:
    loaded = api("GET")
    if loaded:
        st.session_state["playbook"] = loaded

data = st.session_state.get("playbook")
if data:
    playbook = data["playbook"]
    if data.get("warning"):
        st.warning(data["warning"])
    st.info(
        "Using **your saved playbook**."
        if data["is_custom"]
        else "Using the **built-in default** playbook. Edit the table and save to make it yours."
    )
    name = st.text_input("Playbook name", value=playbook["name"])
    edited = st.data_editor(
        to_frame(playbook["rules"]),
        num_rows="dynamic",
        width="stretch",
        hide_index=True,
        key="playbook_editor",
        column_config={
            "rule_id": st.column_config.TextColumn(
                "Rule ID", help="Short unique id; filled from the topic if blank"
            ),
            "topic": st.column_config.TextColumn("Topic", required=True),
            "standard_position": st.column_config.TextColumn(
                "Standard position",
                help="What you want the contract to say",
                required=True,
                width="large",
            ),
            "fallback_position": st.column_config.TextColumn(
                "Fallback position",
                help="The most you will accept; leave blank if none",
                width="large",
            ),
            "severity_if_violated": st.column_config.SelectboxColumn(
                "Severity if violated", options=SEVERITIES, required=True
            ),
            "absence_meets": st.column_config.CheckboxColumn(
                "No clause is OK",
                help="Tick if a contract with no clause on this topic meets your position "
                "(e.g. no auto-renewal, no non-compete)",
            ),
            "applies_to": st.column_config.TextColumn(
                "Applies to",
                help="Comma-separated contract types (e.g. services, NDA). Blank = all",
            ),
        },
    )

    col1, col2 = st.columns(2)
    if col1.button("💾 Save playbook", type="primary"):
        saved = api("PUT", {"name": name.strip() or "Company playbook", "rules": to_rules(edited)})
        if saved:
            st.session_state["playbook"] = saved
            st.success(
                f"Saved {len(saved['playbook']['rules'])} rules. They apply to the next review."
            )
    if col2.button("↩️ Restore default playbook", disabled=not data["is_custom"]):
        restored = api("DELETE")
        if restored:
            st.session_state["playbook"] = restored
            st.rerun()
