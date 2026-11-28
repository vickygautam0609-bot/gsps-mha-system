import os
import io
from urllib.parse import unquote
from datetime import datetime
from dateutil.relativedelta import relativedelta
import streamlit as st
import pandas as pd
import psycopg2
import bcrypt
import plotly.express as px
from reportlab.lib.pagesizes import letter, landscape
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib import colors
from supabase import create_client

# --- PAGE CONFIG ---
st.set_page_config(
    page_title="GSPS MHA Record Management System",
    page_icon="📡",
    layout="wide",
    initial_sidebar_state="expanded"
)

# --- STABLE LAYOUT, TAB ALIGNMENT & BUTTON-ONLY CLICK CSS ---
st.markdown(
    """
    <style>
    .stApp {
        animation: fadeIn 0.25s ease-in-out;
    }
    @keyframes fadeIn {
        from { opacity: 0.95; }
        to { opacity: 1; }
    }
    
    [data-testid="stTabs"] {
        margin-top: 0px !important;
    }
    [data-testid="stTabs"] [data-baseweb="tab-list"] {
        gap: 8px;
        background-color: transparent;
    }
    [data-testid="stTabs"] [data-baseweb="tab"] {
        height: 42px;
        white-space: pre-wrap;
        background-color: #f8f9fa;
        border-radius: 4px 4px 0px 0px;
        font-weight: 600;
        color: #1f538d;
    }
    [data-testid="stTabs"] [aria-selected="true"] {
        background-color: #1f538d !important;
        color: white !important;
    }

    [data-testid="stFileUploader"] section {
        pointer-events: none !important;
        background-color: transparent !important;
        border: none !important;
        padding: 0px !important;
        min-height: unset !important;
    }
    [data-testid="stFileUploader"] section button {
        pointer-events: auto !important;
        background-color: #1f538d !important;
        color: white !important;
        border-radius: 4px !important;
        padding: 0.35rem 0.75rem !important;
        border: none !important;
        font-size: 0px !important;
    }
    [data-testid="stFileUploader"] section button:hover {
        background-color: #163d6b !important;
        color: white !important;
    }
    [data-testid="stFileUploader"] section button::after {
        content: "📁 UPLOAD" !important;
        font-size: 13px !important;
        font-weight: bold !important;
        color: white !important;
    }
    [data-testid="stFileUploader"] [data-testid="stMarkdownContainer"] {
        display: none !important;
    }
    [data-testid="stFileUploader"] small {
        display: none !important;
    }
    div.stButton > button {
        background-color: #1f538d !important;
        color: white !important;
        border: none !important;
    }
    div.stButton > button:hover {
        background-color: #163d6b !important;
        color: white !important;
    }
    [data-testid="stDataEditor"] [role="columnheader"] {
        background-color: #1f538d !important;
        color: white !important;
    }
    </style>
    """,
    unsafe_allow_html=True
)

# --- SUPABASE STORAGE & DATABASE SETUP ---
@st.cache_resource
def get_supabase_client():
    url = st.secrets["SUPABASE_URL"]
    storage_key = st.secrets.get("SUPABASE_SERVICE_ROLE_KEY") or st.secrets["SUPABASE_KEY"]
    return create_client(url, storage_key)

supabase_client = get_supabase_client()
BUCKET_NAME = "noc_documents"

@st.cache_resource
def get_db_connection():
    db_url = st.secrets["SUPABASE_DB_URL"]
    if "sslmode" not in db_url:
        separator = "&" if "?" in db_url else "?"
        db_url = f"{db_url}{separator}sslmode=require"
        
    try:
        conn = psycopg2.connect(db_url)
        conn.autocommit = True
        return conn
    except Exception as e:
        st.error("🚨 **Database Connection Error!**")
        st.code(f"Technical Error: {e}", language="text")
        st.stop()

conn = get_db_connection()
cursor = conn.cursor()

cursor.execute("""
    CREATE TABLE IF NOT EXISTS n_records (
        record_id SERIAL PRIMARY KEY,
        mha_noc_number TEXT,
        mha_noc_date TEXT,
        organisation TEXT,
        validity TEXT,
        gsps_number TEXT,
        allowed_region TEXT,
        mha_noc_copy TEXT,
        status TEXT DEFAULT 'ACTIVE',
        created_by TEXT DEFAULT 'System',
        modified_by TEXT DEFAULT 'System'
    )
""")

cursor.execute("""
    CREATE TABLE IF NOT EXISTS users (
        user_id SERIAL PRIMARY KEY,
        name TEXT,
        username TEXT UNIQUE,
        password TEXT,
        role TEXT,
        p_entry INTEGER DEFAULT 1,
        p_reports INTEGER DEFAULT 1,
        p_trash INTEGER DEFAULT 1,
        p_users INTEGER DEFAULT 0,
        status TEXT DEFAULT 'ACTIVE'
    )
""")

# Check and update schema for existing user tables if columns are missing
cursor.execute("SELECT column_name FROM information_schema.columns WHERE table_name='users'")
user_cols = [col[0] for col in cursor.fetchall()]
if "p_entry" not in user_cols:
    cursor.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS p_entry INTEGER DEFAULT 1")
    cursor.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS p_reports INTEGER DEFAULT 1")
    cursor.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS p_trash INTEGER DEFAULT 1")
    cursor.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS p_users INTEGER DEFAULT 0")
if "status" not in user_cols:
    cursor.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS status TEXT DEFAULT 'ACTIVE'")

# --- SECURITY & PASSWORD HELPERS ---
def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')

def verify_password(password: str, hashed: str) -> bool:
    try:
        if hashed.startswith('$2b$') or hashed.startswith('$2a$'):
            return bcrypt.checkpw(password.encode('utf-8'), hashed.encode('utf-8'))
        else:
            if password.strip() == hashed.strip():
                new_hashed = hash_password(password)
                cursor.execute("UPDATE users SET password = %s WHERE password = %s", (new_hashed, hashed))
                return True
            return False
    except Exception:
        return False

# Insert default admin user if table is empty
cursor.execute("SELECT COUNT(*) FROM users WHERE username = 'ADMIN'")
if cursor.fetchone()[0] == 0:
    default_admin_hash = hash_password("admin123")
    cursor.execute(
        "INSERT INTO users (name, username, password, role, p_entry, p_reports, p_trash, p_users, status) VALUES (%s, %s, %s, %s, 1, 1, 1, 1, 'ACTIVE')",
        ("Administrator", "ADMIN", default_admin_hash, "Administrator"),
    )
else:
    cursor.execute(
        "UPDATE users SET p_users = 1, role = 'Administrator', status = 'ACTIVE' WHERE username = 'ADMIN'"
    )

# --- SESSION STATE INITIALIZATION ---
if "logged_in" not in st.session_state:
    st.session_state.logged_in = False
    st.session_state.name = ""
    st.session_state.role = ""
    st.session_state.username = ""
    st.session_state.p_entry = 1
    st.session_state.p_reports = 1
    st.session_state.p_trash = 1
    st.session_state.p_users = 0

if "show_forgot_password" not in st.session_state:
    st.session_state.show_forgot_password = False

for key, default_val in [
    ("f_noc", ""), ("f_date", ""), ("f_org", ""), 
    ("f_val_y", 0), ("f_val_m", 0), ("f_val_d", 0), 
    ("f_gsps", ""), ("f_reg", ""), 
    ("f_pdf", ""), ("fetch_id_input", ""), 
    ("last_fetched_id", ""), 
    ("upload_reset_counter", 0), ("trigger_reset", False),
    ("load_noc", ""), ("load_date", ""), ("load_org", ""),
    ("load_val_y", 0), ("load_val_m", 0), ("load_val_d", 0),
    ("load_gsps", ""), ("load_reg", ""), ("load_pdf", ""),
    ("new_user_name", ""), ("new_user_uname", ""), ("new_user_pwd", ""),
    ("new_user_role", "Basic User"), ("new_p_entry", True), 
    ("new_p_reports", True), ("new_p_trash", True), ("new_p_users", False),
    ("new_user_counter", 0)
]:
    if key not in st.session_state:
        st.session_state[key] = default_val

# --- SECURITY CHECK: DROP ACTIVE SESSIONS IF MARKED INACTIVE ---
if st.session_state.logged_in:
    cursor.execute("SELECT status FROM users WHERE username = %s", (st.session_state.username,))
    u_status_row = cursor.fetchone()
    if not u_status_row or u_status_row[0] != 'ACTIVE':
        st.session_state.logged_in = False
        st.error("⚠️ Your account has been deactivated by an administrator. Session terminated.")
        st.stop()

# ==========================================
# AUTHENTICATION / LOGIN SCREEN & SECURE RESET
# ==========================================
if not st.session_state.logged_in:
    st.markdown("<h2 style='text-align: center; color: #1f538d;'>GSPS MHA Record Management System</h2>", unsafe_allow_html=True)
    
    col1, col2, col3 = st.columns([1, 1.2, 1])
    with col2:
        if not st.session_state.show_forgot_password:
            st.markdown("<h4 style='text-align: center; color: gray;'>Please log in to continue</h4>", unsafe_allow_html=True)
            with st.form("login_form"):
                uname = st.text_input("Username").strip().upper()
                pwd = st.text_input("Password", type="password")
                submit = st.form_submit_button("Login", use_container_width=True)
                
                if submit:
                    cursor.execute("SELECT name, role, username, p_entry, p_reports, p_trash, p_users, status, password FROM users WHERE username = %s", (uname,))
                    user = cursor.fetchone()
                    if user and verify_password(pwd.strip(), user[8]):
                        if user[7] != 'ACTIVE':
                            st.error("⚠️ Your account is inactive. Please contact the administrator.")
                        else:
                            st.session_state.logged_in = True
                            st.session_state.name = user[0]
                            st.session_state.role = user[1]
                            st.session_state.username = user[2]
                            st.session_state.p_entry = user[3]
                            st.session_state.p_reports = user[4]
                            st.session_state.p_trash = user[5]
                            st.session_state.p_users = 1 if user[1] == 'Administrator' else user[6]
                            
                            st.session_state["f_noc"] = ""
                            st.session_state["f_date"] = ""
                            st.session_state["f_org"] = ""
                            st.session_state["f_val_y"] = 0
                            st.session_state["f_val_m"] = 0
                            st.session_state["f_val_d"] = 0
                            st.session_state["f_gsps"] = ""
                            st.session_state["f_reg"] = ""
                            st.session_state["f_pdf"] = ""
                            st.session_state["upload_reset_counter"] += 1

                            st.toast(f"Welcome back, {user[0]}!", icon="👋")
                            st.rerun()
                    else:
                        st.error("Invalid username or password!")
            
            if st.button("🔑 Change / Reset Password?", use_container_width=True):
                st.session_state.show_forgot_password = True
                st.rerun()
        else:
            st.markdown("<h4 style='text-align: center; color: gray;'>Secure Password Change</h4>", unsafe_allow_html=True)
            with st.form("forgot_pw_form"):
                f_uname = st.text_input("Username").strip().upper()
                f_name = st.text_input("Full Name").strip()
                old_pwd = st.text_input("Old (Current) Password", type="password")
                new_reset_pwd = st.text_input("New Password", type="password")
                confirm_reset_pwd = st.text_input("Confirm New Password", type="password")
                
                reset_submit = st.form_submit_button("Update Password", use_container_width=True)
                back_btn = st.form_submit_button("Back to Login", use_container_width=True)
                
                if back_btn:
                    st.session_state.show_forgot_password = False
                    st.rerun()

                if reset_submit:
                    if not f_uname or not f_name or not old_pwd or not new_reset_pwd or not confirm_reset_pwd:
                        st.error("Please fill out all fields, including your old password.")
                    elif new_reset_pwd != confirm_reset_pwd:
                        st.error("New passwords do not match!")
                    else:
                        cursor.execute("SELECT user_id, name, password FROM users WHERE username = %s", (f_uname,))
                        db_user = cursor.fetchone()
                        if db_user and db_user[1].strip().lower() == f_name.lower() and verify_password(old_pwd.strip(), db_user[2]):
                            new_hashed_pwd = hash_password(new_reset_pwd.strip())
                            cursor.execute("UPDATE users SET password = %s WHERE username = %s", (new_hashed_pwd, f_uname))
                            st.success("✅ Password updated successfully! Please log in with your new password.")
                            st.session_state.show_forgot_password = False
                            st.rerun()
                        else:
                            st.error("⚠️ Verification failed: Incorrect Username, Full Name, or Old Password.")
    st.stop()

# ==========================================
# MAIN DASHBOARD (AFTER LOGIN)
# ==========================================
title_banner = f"""
    <div style="background-color: #1f538d; padding: 12px 20px; border-radius: 6px; display: flex; justify-content: space-between; align-items: center; color: white;">
        <h3 style="margin: 0;">GSPS MHA Record Management System</h3>
        <span style="font-size: 16px; font-weight: bold; color: #ffeb3b;">👤 {st.session_state.role}: {st.session_state.name}</span>
    </div>
"""
st.markdown(title_banner, unsafe_allow_html=True)
st.write("")

with st.sidebar:
    st.write(f"Welcome, **{st.session_state.name}**")
    if st.button("🚪 Logout", use_container_width=True):
        st.session_state.logged_
