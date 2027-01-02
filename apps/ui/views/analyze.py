import streamlit as st
from components.analysis_view import (
    ask_question,
    load_saved_review,
    party_input,
    run_review,
    show_analysis,
    show_answer,
)

st.header("🔍 Contract Analysis")

# --- Full clause-by-clause review (agent pipeline) ---------------------------------
st.subheader("📑 Full contract review")
st.caption(
    "The contract is classified, then every clause is reviewed by the risk, obligation and "
    "compliance agents in parallel, missing clauses are flagged, findings whose quotes can't be "
    "found in the contract are removed, and an executive summary is written."
)

document_id = st.text_input(
    "Document ID",
    value=st.session_state.get("last_document_id", ""),
    help="Filled in automatically after you upload a document on the Upload page.",
)

party = party_input(document_id.strip())

if st.button("Review whole contract", type="primary"):
    if not document_id.strip():
        st.warning("Upload a document first or paste its document ID.")
    else:
        data = run_review(document_id.strip(), party=party)
        if data:
            show_analysis(data)
elif saved := load_saved_review(document_id.strip()):
    st.caption("Showing the saved review. Click the button to run it again.")
    show_analysis(saved)

st.divider()

# --- Questions about this contract -----------------------------------------------
st.subheader("💬 Ask about this contract")
st.caption(
    "Answers come only from this contract and cite the clauses they rely on. Each quote is "
    "checked against the contract text."
)

with st.form("ask", clear_on_submit=True):
    question = st.text_input(
        "Your question", placeholder="e.g. Can we terminate early, and with how much notice?"
    )
    asked = st.form_submit_button("Ask")

if asked:
    if not document_id.strip():
        st.warning("Upload a document first or paste its document ID.")
    elif len(question.strip()) < 3:
        st.warning("Please type a question.")
    else:
        answer = ask_question(document_id.strip(), question.strip())
        if answer:
            history = st.session_state.setdefault("qa", {}).setdefault(document_id.strip(), [])
            history.insert(0, answer)

for answer in st.session_state.get("qa", {}).get(document_id.strip(), []):
    show_answer(answer)
