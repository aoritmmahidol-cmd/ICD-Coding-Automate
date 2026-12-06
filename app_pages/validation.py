"""Step 1: Data Validation & Verified Corrections page."""

from __future__ import annotations

import streamlit as st

from components.batch_workbench import render_batch_validation_grid
from components.ui_helpers import (
    get_active_doc_and_cases,
    get_filtered_and_selected_case,
    navigate_to,
    render_status_badge,
    render_workflow_progress,
)
from components.validation_panel import render_validation_panel
from services.database import list_cases_for_document

lang = st.session_state.get("lang", "th")
active_doc, active_cases = get_active_doc_and_cases()

st.caption(
    "ผลลัพธ์จากสกิล icd-receive-validate-data — ตรวจสอบความครบถ้วน แก้ไขข้อมูลที่ขาด และตรวจสอบซ้ำ"
    if lang == "th"
    else "Results from icd-receive-validate-data — review completeness, apply verified corrections, and revalidate."
)

if not active_doc or not active_cases:
    st.info(
        "กรุณาอัปโหลดและกดเริ่มประมวลผลเอกสารที่เมนู 'อัปโหลดและดูเอกสาร' ก่อนครับ"
        if lang == "th"
        else "Please upload and process a document first.",
        icon=":material/upload_file:",
    )
    if st.button("ไปหน้าอัปโหลดเอกสาร" if lang == "th" else "Go to upload", icon=":material/upload_file:", type="primary"):
        navigate_to("upload")
else:
    with st.container(border=True):
        st.markdown(f"**{active_doc['filename']}** · {len(active_cases)} เคส")
        render_status_badge(active_doc["status"], lang)
        render_workflow_progress(active_doc["status"], lang)

    mode_col, _ = st.columns([2, 1])
    with mode_col:
        view_mode = st.segmented_control(
            "รูปแบบการทำงาน" if lang == "th" else "View mode",
            options=["batch", "single"],
            default=st.session_state.get("view_mode", "batch" if len(active_cases) > 1 else "single"),
            required=True,
            key="val_view_mode",
            format_func=lambda m: (
                f"ตารางรวมทุกเคส ({len(active_cases)} เคส)" if m == "batch" else "ดูแก้ไขรายเคส"
            )
            if lang == "th"
            else ("Batch table" if m == "batch" else "Single-case form"),
        )
        st.session_state.view_mode = view_mode

    filtered_cases, selected_case = get_filtered_and_selected_case(active_cases, lang=lang, key_prefix="val")

    if not filtered_cases:
        pass
    elif view_mode == "batch":
        act = render_batch_validation_grid(filtered_cases, lang=lang)
        if act == "revalidated":
            refreshed = list_cases_for_document(active_doc["doc_id"])
            if all(c["status"] != "INCOMPLETE_DATA" for c in refreshed):
                navigate_to("coding")
            st.rerun()
        elif act == "next_coding":
            navigate_to("coding")
    else:
        if selected_case:
            act = render_validation_panel(selected_case, lang=lang)
            if act == "next_coding":
                navigate_to("coding")
            elif act == "revalidated":
                st.rerun()
