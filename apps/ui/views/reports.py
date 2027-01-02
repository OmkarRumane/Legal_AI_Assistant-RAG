import json

import streamlit as st
from components.analysis_view import (
    create_redline,
    load_saved_review,
    party_input,
    run_review,
    show_results,
    show_review_status,
)
from components.report_markdown import build_markdown_report, md_escape

st.header("📊 Contract Review Report")
st.caption("Executive summary and full findings for one contract, ready to download and share.")

document_id = st.text_input(
    "Document ID",
    value=st.session_state.get("last_document_id", ""),
    help="Filled in automatically after you upload a document on the Upload page.",
)

saved = load_saved_review(document_id.strip())
party = party_input(document_id.strip())
data = None
# a saved review is shown as it is: running one again costs AI calls, so say so on the button
if st.button(
    "Run the review again" if saved else "Generate report",
    type="secondary" if saved else "primary",
    disabled=not document_id.strip(),
):
    data = run_review(document_id.strip(), party=party)
elif data := saved:
    st.caption("Showing the saved review.")

if data and show_review_status(data):
    show_results(data, report=True)

    name = (data.get("filename") or "contract").rsplit(".", 1)[0]
    col1, col2 = st.columns(2)
    col1.download_button(
        "⬇️ Download report (Markdown)",
        data=build_markdown_report(data),
        file_name=f"{name}_review.md",
        mime="text/markdown",
    )
    col2.download_button(
        "⬇️ Download data (JSON)",
        data=json.dumps(data, indent=2, ensure_ascii=False),
        file_name=f"{name}_review.json",
        mime="application/json",
    )

    st.divider()
    st.subheader("📝 Redlined Word file")
    st.caption(
        "Tracked changes and margin comments that fix the playbook gaps, High/Medium risks and "
        "compliance issues, plus proposed missing clauses. Open it in Word or Google Docs and "
        "accept or reject each change. A DOCX upload is marked up directly; a PDF or Excel "
        "upload is first rebuilt as a plain Word document."
    )
    if st.button("Create redlined Word file"):
        created = create_redline(data["document_id"], data["generated_at"])
        if created:
            st.session_state["redline"] = (data["document_id"], data["generated_at"], *created)

    redline = st.session_state.get("redline")
    if redline and redline[:2] == (data["document_id"], data["generated_at"]):
        *_, content, stats = redline
        st.success(
            f"{stats.get('edits_applied', 0)} changes and {stats.get('clauses_added', 0)} new "
            "clauses drafted."
        )
        for note in stats.get("errors", []):
            st.warning(md_escape(note))
        if stats.get("not_placed") or stats.get("skipped"):
            with st.expander("Changes that could not be placed"):
                st.write(
                    f"{stats.get('not_placed', 0)} drafted changes could not be located in the file."
                )
                for note in stats.get("skipped", []):
                    st.write(f"- {md_escape(note)}")
                hidden = stats.get("skipped_total", 0) - len(stats.get("skipped", []))
                if hidden > 0:
                    st.write(f"…and {hidden} more.")
        st.download_button(
            "⬇️ Download redlined contract (.docx)",
            data=content,
            file_name=f"{name}_redline.docx",
            mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
