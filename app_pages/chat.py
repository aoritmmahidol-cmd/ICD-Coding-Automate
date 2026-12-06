"""Dedicated AI Assistant workspace with side-by-side document preview."""

from __future__ import annotations

import streamlit as st

from components.chat_interface import render_chat_panel
from components.document_viewer import render_document_preview
from components.ui_helpers import get_active_doc_and_cases, get_filtered_and_selected_case, navigate_to

lang = st.session_state.get("lang", "th")
active_doc, active_cases = get_active_doc_and_cases()

st.caption(
    "สอบถามผลการตรวจสอบ ข้อมูลที่ขาด เหตุผลของรหัสที่แนะนำ ค้นหาฐานความรู้ หรือแจ้งข้อมูลเพิ่มเติม (ต้องกดยืนยันก่อนแก้ไขเสมอ)"
    if lang == "th"
    else "Ask about validation, code evidence, search authorized references, or submit verified updates."
)

if not active_doc or not active_cases:
    st.info(
        "กรุณาอัปโหลดและประมวลผลเอกสารก่อนเริ่มสนทนากับผู้ช่วย AI"
        if lang == "th"
        else "Upload and process a document before chatting.",
        icon=":material/upload_file:",
    )
    if st.button("ไปหน้าอัปโหลดเอกสาร" if lang == "th" else "Go to upload", icon=":material/upload_file:", type="primary"):
        navigate_to("upload")
else:
    _, selected_case = get_filtered_and_selected_case(active_cases, lang=lang, key_prefix="chat")

    col_chat, col_doc = st.columns([1.35, 1.0], gap="medium")
    with col_chat:
        with st.container(border=True):
            if render_chat_panel(selected_case, lang=lang, container_height=430):
                st.rerun()
    with col_doc:
        with st.container(border=True):
            st.subheader("ตัวอย่างเอกสารอ้างอิง" if lang == "th" else "Source document", anchor=False)
            render_document_preview(active_doc, default_page=(selected_case or {}).get("source_page") or 1, lang=lang)
