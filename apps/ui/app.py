import streamlit as st
from components import browser_store
from components.report_markdown import md_escape


def home() -> None:
    st.title("⚖️ AI Legal Assistant")
    st.caption("Contract risk, obligations and compliance analysis")
    steps = [
        ("views/upload.py", "1. Upload", "Add a contract as PDF, DOCX or XLSX.", "📄"),
        ("views/analyze.py", "2. Analyze", "Review every clause and ask questions.", "🔍"),
        ("views/reports.py", "3. Report", "Download the report and a redlined Word file.", "📊"),
    ]
    for column, (page, title, text, icon) in zip(st.columns(3), steps):
        with column.container(border=True):
            st.subheader(title)
            st.write(text)
            st.page_link(page, label="Open", icon=icon)
    st.caption(
        "Contract text is sent to Groq for analysis. This is an automated aid, not legal advice."
    )


st.set_page_config(page_title="AI Legal Assistant", page_icon="⚖️", layout="wide")

page = st.navigation(
    [
        st.Page(home, title="Home", icon="🏠", default=True),
        st.Page("views/upload.py", title="Upload", icon="📄"),
        st.Page("views/analyze.py", title="Analyze", icon="🔍"),
        st.Page("views/reports.py", title="Reports", icon="📊"),
        st.Page("views/playbook.py", title="Playbook", icon="📘"),
    ]
)
with st.sidebar:
    st.text_input(
        "Your Groq API key",
        type="password",
        key="groq_key",
        help="Free at console.groq.com/keys. Used only for your requests and never saved.",
    )
    browser_store.sync()
page.run()
if st.session_state.get("last_document_name"):
    st.sidebar.caption(f"Last uploaded: {md_escape(st.session_state['last_document_name'])}")
