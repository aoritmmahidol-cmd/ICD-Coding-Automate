"""ICD Coding Automate — Multi-Page Streamlit Entrypoint with Left Sidebar Menu."""

from __future__ import annotations

import streamlit as st

from components.ui_helpers import render_status_badge
from services.database import init_db, list_documents
from services.knowledge_indexer import ensure_indexes

st.set_page_config(
    page_title="ICD Coding Automate",
    page_icon=":material/medical_services:",
    layout="wide",
)

init_db()
if "kb_ready" not in st.session_state:
    with st.spinner("กำลังเตรียมฐานความรู้ ICD-10 และ ICD-9..."):
        ensure_indexes(force_rebuild=False)
    st.session_state.kb_ready = True

if "lang" not in st.session_state:
    st.session_state.lang = "th"
if "active_doc_id" not in st.session_state:
    docs_init = list_documents()
    st.session_state.active_doc_id = docs_init[0]["doc_id"] if docs_init else None
if "active_record_key" not in st.session_state:
    st.session_state.active_record_key = None

lang = st.session_state.lang

# Define flat left-sidebar navigation pages (menu names only, no module groupings)
p_dashboard = st.Page(
    "app_pages/dashboard.py",
    title="ภาพรวมระบบ" if lang == "th" else "Dashboard",
    icon=":material/dashboard:",
    default=True,
    help="ดูภาพรวมจำนวนเอกสาร สถานะการประมวลผล และกราฟวิเคราะห์ข้อมูล",
)
p_upload = st.Page(
    "app_pages/upload.py",
    title="อัปโหลดและดูเอกสาร" if lang == "th" else "Upload & Preview",
    icon=":material/upload_file:",
    help="อัปโหลดไฟล์ PDF รูปภาพ TXT หรือ JSON แสดงตัวอย่างเอกสาร และเริ่มรัน AI Workflow",
)
p_coding = st.Page(
    "app_pages/coding.py",
    title="ตรวจสอบ กำหนดรหัส และส่งออก" if lang == "th" else "Code, Review & Export",
    icon=":material/medical_services:",
    help="ตรวจสอบความครบถ้วน กำหนดและอนุมัติรหัส ICD-10/ICD-9 พร้อมสรุปผลและส่งออก Excel/CSV/JSON/HTML ในหน้าเดียว",
)

st.session_state["_nav_pages"] = {
    "dashboard": p_dashboard,
    "upload": p_upload,
    "validation": p_coding,
    "coding": p_coding,
    "summary": p_coding,
}

current_page = st.navigation([p_dashboard, p_upload, p_coding], position="sidebar")

# Shared Sidebar Controls (below navigation menu)
with st.sidebar:
    lang_choice = st.segmented_control(
        "ภาษา / Language",
        options=["th", "en"],
        default=st.session_state.lang,
        required=True,
        format_func=lambda x: "ไทย" if x == "th" else "English",
        width="stretch",
        key="sidebar_lang_ctrl",
    )
    if lang_choice and lang_choice != st.session_state.lang:
        st.session_state.lang = lang_choice
        st.rerun()

    docs = list_documents()
    if docs:
        doc_map = {d["doc_id"]: d for d in docs}
        if st.session_state.active_doc_id not in doc_map:
            st.session_state.active_doc_id = docs[0]["doc_id"]
        selected_id = st.selectbox(
            "เอกสารที่กำลังใช้งาน" if lang == "th" else "Active document",
            options=list(doc_map.keys()),
            index=list(doc_map.keys()).index(st.session_state.active_doc_id),
            format_func=lambda k: f"{doc_map[k]['filename']}",
            key="sidebar_doc_select",
        )
        if selected_id != st.session_state.active_doc_id:
            st.session_state.active_doc_id = selected_id
            st.session_state.active_record_key = None
            st.rerun()
        render_status_badge(doc_map[selected_id]["status"], lang)

# Shared Page Header
st.title(current_page.title, icon=current_page.icon)
current_page.run()
