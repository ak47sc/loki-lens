import streamlit as st
import requests

st.set_page_config(page_title="LokiLens Dashboard", layout="wide", initial_sidebar_state="expanded")

# API Configuration
API_BASE_URL = "http://localhost:8000/api/v1"

def fetch_issues():
    """Fetch issues from the backend API, fallback to MOCK_DATA if failed."""
    try:
        # Increase the limit to ensure all tickets are fetched
        response = requests.get(f"{API_BASE_URL}/issues", params={"limit": 500}, timeout=5)
        if response.status_code == 200:
            data = response.json()
            if data:
                return data
    except Exception as e:
        st.sidebar.error(f"API connection failed. Using mock data. ({e})")
    return []

def update_issue_status(ticket_id, new_status):
    """Update issue status via backend API."""
    try:
        response = requests.patch(f"{API_BASE_URL}/issues/{ticket_id}/status", params={"new_status": new_status})
        if response.status_code == 200:
            return True
        else:
            st.error(f"Failed to update status: {response.text}")
    except Exception as e:
        st.error(f"Error updating status API: {e}")
    return False

def fetch_chat_history(ticket_id):
    """Fetch chat history for a given ticket."""
    try:
        response = requests.get(f"{API_BASE_URL}/issues/{ticket_id}/chat", timeout=5)
        if response.status_code == 200:
            return response.json()
    except Exception as e:
        st.sidebar.error(f"Failed to fetch chat history: {e}")
    return []

def send_chat_message(ticket_id, message):
    """Send user message to AI and fetch reply."""
    try:
        response = requests.post(
            f"{API_BASE_URL}/issues/{ticket_id}/chat", 
            json={"message": message}, 
            timeout=120
        )
        if response.status_code == 200:
            return response.json().get("reply", "No reply found.")
        else:
            st.error(f"Failed to send message: {response.text}")
    except Exception as e:
        st.error(f"Error communicating with AI service: {e}")
    return "AI Service Error"

# --- State Management ---
if "issues" not in st.session_state:
    st.session_state.issues = fetch_issues()

if "selected_issue_id" not in st.session_state:
    st.session_state.selected_issue_id = None

if "chat_history" not in st.session_state:
    st.session_state.chat_history = []


# Helper functions
def select_issue(issue_id):
    st.session_state.selected_issue_id = issue_id
    st.session_state.chat_history = fetch_chat_history(issue_id)

def mark_resolved(issue_id):
    if update_issue_status(issue_id, "resolved"):
        # Update session state locally without performing a full API reload to keep UI snappy
        for issue in st.session_state.issues:
            if issue["id"] == issue_id:
                issue["status"] = "resolved"
        st.session_state.selected_issue_id = None
        st.rerun()

# --- Sidebar Layout ---
with st.sidebar:
    st.title("LokiLens Workspace")
    if st.button("🔄 Refresh Data", use_container_width=True):
        st.session_state.issues = fetch_issues()
        st.rerun()
        
    st.divider()

    # Filter Issues
    active_issues = [iss for iss in st.session_state.issues if iss.get("status", "open") != "resolved"]
    resolved_issues = [iss for iss in st.session_state.issues if iss.get("status") == "resolved"]
    
    # Group Active Issues by 'source_service'
    active_grouped = {}
    for iss in active_issues:
        srv = iss.get("source_service", "Unknown Service")
        active_grouped.setdefault(srv, []).append(iss)
        
    resolved_grouped = {}
    for iss in resolved_issues:
        srv = iss.get("source_service", "Unknown Service")
        resolved_grouped.setdefault(srv, []).append(iss)

    st.subheader("🔴 Active Issues")
    if not active_grouped:
        st.caption("No active issues.")
        
    # Render Active Dropdowns (Expanders)
    for service, issues in active_grouped.items():
        with st.expander(f"{service} ({len(issues)})", expanded=True):
            for issue in issues:
                btn_label = f"[{issue['severity']}] {issue['title'][:35]}..."
                if st.button(btn_label, key=f"act_{issue['id']}", use_container_width=True):
                    select_issue(issue['id'])

    st.divider()

    st.subheader("🟢 Resolved Issues")
    if not resolved_grouped:
        st.caption("No resolved issues.")
        
    for service, issues in resolved_grouped.items():
        with st.expander(f"{service} ({len(issues)})", expanded=False):
            for issue in issues:
                btn_label = f"[{issue['severity']}] {issue['title'][:35]}..."
                if st.button(btn_label, key=f"res_{issue['id']}", use_container_width=True):
                    select_issue(issue['id'])


# --- Main Area Layout ---
# Grab the full issue object that is currently selected
selected_issue = next((i for i in st.session_state.issues if i.get("id") == st.session_state.selected_issue_id), None)

if not selected_issue:
    # 1. No Issue Selected View
    st.info("👈 Select an issue from the sidebar to view the Root Cause Analysis (RCA).")

else:
    # 2. Selected Issue RCA View
    col1, col2 = st.columns([3, 1])
    
    with col1:
        st.title(selected_issue.get("title", 'Untitled Issue'))
        st.markdown(
            f"**Severity:** `{selected_issue.get('severity', 'UNKNOWN')}` | "
            f"**Error Type:** `{selected_issue.get('error_type', 'unknown')}` | "
            f"**Occurrences:** `{selected_issue.get('occurrence_count', 0)}`"
        )
        
    with col2:
        if selected_issue.get("status") != "resolved":
            if st.button("✅ Mark as Resolved", type="primary", use_container_width=True):
                mark_resolved(selected_issue["id"])
        else:
            st.success("Issue is Resolved")

    st.divider()
    
    tab1, tab2 = st.tabs(["💡 AI RCA & Fix", "⚙️ Raw JSON & Metadata"])
    
    with tab1:
        st.subheader("Root Cause Analysis")
        st.write(selected_issue.get("rca_analysis", "No RCA provided for this ticket."))
        
        st.subheader("Suggested Fix")
        st.info(selected_issue.get("suggested_fix", "No fix available."))
        
        st.subheader("Sample Log")
        st.code(selected_issue.get("sample_log", "N/A"), language="text")
        
    with tab2:
        st.subheader("Metadata")
        st.markdown(f"""
        - **Cluster Hash:** `{selected_issue.get('cluster_hash')}`
        - **Service:** `{selected_issue.get('source_service')}`
        - **First Seen:** `{selected_issue.get('first_seen')}`
        - **Last Seen:** `{selected_issue.get('last_seen')}`
        - **Source File:** `{selected_issue.get('source_file')}`
        """)
        
        st.subheader("Raw JSON Object")
        st.json(selected_issue)

    # --- Bottom Section: Chat Area ---
    st.divider()
    st.subheader("💬 Discuss this issue with LokiLens AI")
    st.caption("Ask questions about the RCA, logs, or ask the AI to query Loki and search the codebase.")
    
    chat_box = st.container()
    
    # Render all previous chat history for this ticket
    with chat_box:
        for msg in st.session_state.chat_history:
            with st.chat_message(msg["role"]):
                st.write(msg["content"])
                
    # Input Area
    if prompt := st.chat_input("E.g., 'What lines in the codebase correlate to this error?'"):
        # Append User Msg
        st.session_state.chat_history.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.write(prompt)
            
        with st.chat_message("assistant"):
            with st.spinner("AI is thinking..."):
                reply = send_chat_message(selected_issue["id"], prompt)
            st.write(reply)
            
        st.session_state.chat_history.append({"role": "assistant", "content": reply})
