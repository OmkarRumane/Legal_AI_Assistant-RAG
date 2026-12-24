import streamlit as st
from components.report_markdown import md_escape


def home() -> None:
    st.title("⚖️ AI Legal Assistant")
    st.caption("Contract risk, obligations and compliance analysis")
    steps = [
        ("pages/upload.py", "1. Upload", "Add a contract as PDF, DOCX or XLSX.", "📄"),
        ("pages/analyze.py", "2. Analyze", "Review every clause and ask questions.", "🔍"),
        ("pages/reports.py", "3. Report", "Download the report and a redlined Word file.", "📊"),
    ]
    for column, (page, title, text, icon) in zip(st.columns(3), steps):
        with column.container(border=True):
            st.subheader(title)
            st.write(text)
            st.page_link(page, label="Open", icon=icon)


st.set_page_config(page_title="AI Legal Assistant", page_icon="⚖️", layout="wide")

page = st.navigation(
    [
        st.Page(home, title="Home", icon="🏠", default=True),
        st.Page("pages/upload.py", title="Upload", icon="📄"),
        st.Page("pages/analyze.py", title="Analyze", icon="🔍"),
        st.Page("pages/reports.py", title="Reports", icon="📊"),
        st.Page("pages/playbook.py", title="Playbook", icon="📘"),
    ]
)
page.run()
if st.session_state.get("last_document_name"):
    st.sidebar.caption(f"Last uploaded: {md_escape(st.session_state['last_document_name'])}")
