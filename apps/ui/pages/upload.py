import os
import streamlit as st
import requests

API_URL = os.getenv("API_URL", "http://localhost:8000/api/v1")


st.header("📄 Upload Legal Document")

uploaded_file = st.file_uploader(
    "Upload contract or compliance document",
    type=["pdf", "docx", "xlsx"]
)

if uploaded_file:
    if st.button("Upload Document"):
        with st.spinner("Uploading document..."):
            response = requests.post(
                f"{API_URL}/documents/upload",
                files={"file": uploaded_file}
            )

        if response.status_code == 200:
            metadata = response.json()["metadata"]
            st.session_state["last_document_id"] = metadata["document_id"]
            st.session_state["last_document_name"] = metadata["filename"]
            st.success("Document uploaded. Open the Analyze page to run a full contract review.")
            st.json(metadata)
        else:
            st.error(response.text)
