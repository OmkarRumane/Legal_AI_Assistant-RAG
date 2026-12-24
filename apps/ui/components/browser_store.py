"""Each user's playbooks, kept in their own browser (localStorage). The server stores none."""

import json

import streamlit as st

_JS = """
const sent = new WeakMap();
export default function ({ data, parentElement, setStateValue }) {
  const key = "ai-legal-assistant.playbooks";
  const read = () => localStorage.getItem(key) || "{}";
  const ops = data.ops || [];
  if (ops.length) {
    let library;
    try { library = JSON.parse(read()); } catch { library = {}; }
    library.saved = library.saved || {};
    for (const op of ops) {
      if (op.upsert) library.saved = { ...library.saved, ...op.upsert };
      if (op.remove) delete library.saved[op.remove];
      library.active = op.active;
    }
    localStorage.setItem(key, JSON.stringify(library));
    sent.set(parentElement, read());
    return;
  }
  const value = read();
  if (sent.get(parentElement) !== value) {
    sent.set(parentElement, value);
    setStateValue("library", value);
  }
}
"""

_component = st.components.v2.component("playbook_library", js=_JS)


def parse(text: str) -> dict:
    """{"active": name or "", "saved": {name: playbook}}; anything malformed is dropped."""
    try:
        data = json.loads(text)
        saved = {
            str(name): playbook
            for name, playbook in data["saved"].items()
            if isinstance(playbook, dict) and isinstance(playbook.get("rules"), list)
        }
        active = data.get("active", "")
    except (ValueError, KeyError, TypeError, AttributeError):
        return {"active": "", "saved": {}}
    return {"active": active if active in saved else "", "saved": saved}


def sync() -> None:
    """Load the library from the browser once, then send it each change."""
    library = st.session_state.get("library")
    result = _component(
        key="playbook_library",
        data={"ops": st.session_state.pop("library_ops", [])},
        on_library_change=lambda: None,
    )
    stored = getattr(result, "library", None)
    if library is None and stored is not None:
        st.session_state["library"] = parse(stored)
        st.rerun()


def library() -> dict:
    return st.session_state.get("library") or {"active": "", "saved": {}}


def active_playbook() -> dict | None:
    current = library()
    return current["saved"].get(current["active"])


def change(active: str, upsert: dict | None = None, remove: str | None = None) -> None:
    """Apply one change here and queue it for the browser, leaving other tabs' playbooks alone."""
    current = library()
    saved = {**current["saved"], **(upsert or {})}
    saved.pop(remove, None)
    st.session_state["library"] = {"active": active, "saved": saved}
    op = {"active": active, "upsert": upsert, "remove": remove}
    st.session_state["library_ops"] = [*st.session_state.get("library_ops", []), op]
