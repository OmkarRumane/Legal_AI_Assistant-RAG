import json

import requests
import streamlit as st
from components.analysis_view import call_api, error_detail
from components.browser_store import change, library, parse
from components.playbook_table import to_frame, to_rules
from components.report_markdown import md_escape

SEVERITIES = ["High", "Medium", "Low"]
DEFAULT = "Built-in default"

st.header("📘 Playbook")
st.caption(
    "Your standard positions. Every contract review checks each rule and reports whether the "
    "contract meets it, only meets the fallback, deviates, or doesn't address it. Your "
    "playbooks are saved in this browser only."
)


def counted(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def location(loc: list) -> str:
    parts = [str(p) for p in loc[1:]]
    if len(loc) > 2 and loc[1] == "rules" and isinstance(loc[2], int):
        parts[:2] = [f"rule {loc[2] + 1}"]
    return " → ".join(parts)


def checked(response: requests.Response | None) -> dict | None:
    if response is None:
        return None
    if response.status_code == 200:
        return response.json()
    if response.status_code == 422:
        problems = [
            f"{location(e.get('loc', []))}: {e.get('msg')}"
            for e in response.json().get("detail", [])
        ]
        st.error("The playbook was not saved:\n\n" + "\n".join(f"- {p}" for p in problems))
        return None
    st.error(md_escape(error_detail(response)))
    return None


if "default_playbook" not in st.session_state:
    loaded = checked(call_api("GET", "/playbook", timeout=30))
    if loaded:
        st.session_state["default_playbook"] = loaded

default = st.session_state.get("default_playbook")
if default:
    current = library()
    saved, active = current["saved"], current["active"]
    if saved:
        options = ["", *saved]
        chosen = st.selectbox(
            "Playbook used for reviews",
            options,
            index=options.index(active),
            format_func=lambda name: name or DEFAULT,
            key=f"playbook_choice_{active}",
        )
        if chosen != active:
            change(chosen)
            st.rerun()
    playbook = saved.get(active) or default
    if notice := st.session_state.pop("playbook_notice", None):
        st.success(notice)
    st.info(
        "Using **your playbook**. Save under a new name to keep another one."
        if active
        else "Using the **built-in default** playbook. Edit the table and save to make it yours."
    )
    name = st.text_input("Playbook name", value=playbook["name"], key=f"playbook_name_{active}")
    edited = st.data_editor(
        to_frame(playbook["rules"]),
        num_rows="dynamic",
        width="stretch",
        hide_index=True,
        key=f"playbook_editor_{active}",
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

    col1, col2, col3 = st.columns(3)
    if col1.button("💾 Save playbook", type="primary"):
        mine = checked(
            call_api(
                "POST",
                "/playbook/validate",
                json={"name": name.strip() or "My playbook", "rules": to_rules(edited)},
                timeout=30,
            )
        )
        if mine:
            change(mine["name"], upsert={mine["name"]: mine})
            st.session_state["playbook_notice"] = (
                f"Saved {counted(len(mine['rules']), 'rule')}. They apply to your next review."
            )
            st.rerun()
    if col2.button("🗑️ Delete this playbook", disabled=not active):
        change("", remove=active)
        st.rerun()
    col3.download_button(
        "⬇️ Download a copy",
        data=json.dumps({"active": active, "saved": saved or {default["name"]: default}}, indent=2),
        file_name="playbooks.json",
        mime="application/json",
    )

    with st.expander("Bring playbooks from another browser"):
        backup = st.file_uploader("A downloaded playbooks.json", type=["json"])
        if backup and st.button("Import"):
            imported = parse(backup.getvalue().decode("utf-8", errors="replace"))["saved"]
            valid = {}
            for item in imported.values():
                mine = checked(call_api("POST", "/playbook/validate", json=item, timeout=30))
                if mine:
                    valid[mine["name"]] = mine
            if valid:
                change(active, upsert=valid)
                st.session_state["playbook_notice"] = f"Imported {counted(len(valid), 'playbook')}."
                st.rerun()
            else:
                st.error("No playbooks were found in that file.")
