import streamlit as st
from components.analysis_view import call_api, error_detail
from components.report_markdown import md_escape

st.header("📄 Upload a contract")
st.caption("PDF, DOCX or XLSX. Scanned PDFs are read with OCR when Tesseract is installed, which takes longer.")

uploaded_file = st.file_uploader("Contract or compliance document", type=["pdf", "docx", "xlsx"])

if uploaded_file and st.button("Upload document", type="primary"):
    st.session_state.pop("just_uploaded", None)
    with st.spinner("Uploading document..."):
        response = call_api(
            "POST",
            "/documents/upload",
            timeout=900,
            files={"file": (uploaded_file.name, uploaded_file.getvalue(), uploaded_file.type)},
        )
    if response is not None:
        if response.status_code == 200:
            metadata = response.json()["metadata"]
            st.session_state["last_document_id"] = metadata["document_id"]
            st.session_state["last_document_name"] = metadata["filename"]
            st.session_state["just_uploaded"] = metadata
        else:
            st.error(md_escape(error_detail(response)))

metadata = st.session_state.get("just_uploaded")
if metadata:
    with st.container(border=True):
        st.success(f"Uploaded {md_escape(metadata['filename'])}")
        st.caption(f"Document ID: {md_escape(metadata['document_id'])}")
        if st.button("Continue to review →"):
            st.switch_page("views/analyze.py")

current = st.session_state.get("last_document_id")
if current and st.button("🗑️ Delete my contract from the server"):
    response = call_api("DELETE", f"/documents/{current}")
    if response is not None and response.status_code in (204, 404):
        for name in ("last_document_id", "last_document_name", "last_analysis"):
            st.session_state.pop(name, None)
        for name in ("just_uploaded", "redline"):
            st.session_state.pop(name, None)
        st.success("Deleted the contract and its review.")
    elif response is not None:
        st.error(md_escape(error_detail(response)))
