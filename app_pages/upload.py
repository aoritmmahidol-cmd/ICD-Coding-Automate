"""Upload & Document Preview page."""

from __future__ import annotations

import pathlib
import time

import pandas as pd
import streamlit as st

from components.document_viewer import render_document_preview
from components.file_upload import handle_file_upload
from components.ui_helpers import get_active_doc_and_cases, navigate_to, render_status_badge, render_workflow_progress
from services.database import list_cases_for_document, list_documents
from services.workflow_controller import process_document

BASE_DIR = pathlib.Path(__file__).resolve().parents[1]
SAMPLE_50_PDF = BASE_DIR / "sample_data" / "จำลองข้อมูลผู้ป่วยนอก_50เคส_EN.pdf"

lang = st.session_state.get("lang", "th")
st.caption(
    "อัปโหลดไฟล์เวชระเบียนผู้ป่วยนอก (PDF, รูปภาพ, TXT, JSON) ตรวจสอบตัวอย่าง และกดเริ่มประมวลผล AI Workflow"
    if lang == "th"
    else "Upload outpatient medical records, preview pages, and start the AI workflow."
)

col_up, col_prev = st.columns([1.0, 1.35], gap="large")

with col_up:
    with st.container(border=True):
        st.subheader("นำเข้าไฟล์เวชระเบียน" if lang == "th" else "Upload medical record", anchor=False)
        uploaded = st.file_uploader(
            "ลากและวางไฟล์หรือเลือกไฟล์" if lang == "th" else "Drag and drop or browse",
            type=["pdf", "png", "jpg", "jpeg", "txt", "json"],
            key="opd_uploader",
        )
        if uploaded is not None:
            sig = f"{uploaded.name}:{uploaded.size}"
            if st.session_state.get("last_uploaded_sig") != sig:
                meta = handle_file_upload(uploaded.getvalue(), uploaded.name)
                st.session_state.last_uploaded_sig = sig
                st.session_state.active_doc_id = meta["doc_id"]
                st.session_state.active_record_key = None
                st.success(f"อัปโหลด {uploaded.name} สำเร็จ" if lang == "th" else f"Uploaded {uploaded.name}", icon=":material/check_circle:")
                st.rerun()

        if SAMPLE_50_PDF.exists():
            if st.button(
                "โหลดไฟล์ทดสอบมาตรฐาน (50 เคส PDF)" if lang == "th" else "Load 50-case synthetic PDF",
                icon=":material/science:",
                width="stretch",
            ):
                meta = handle_file_upload(SAMPLE_50_PDF.read_bytes(), SAMPLE_50_PDF.name)
                st.session_state.active_doc_id = meta["doc_id"]
                st.session_state.active_record_key = None
                st.rerun()

    active_doc, active_cases = get_active_doc_and_cases()
    if active_doc:
        with st.container(border=True):
            st.subheader("สถานะและการประมวลผล" if lang == "th" else "Processing controls", anchor=False)
            st.markdown(f"**{active_doc['filename']}**")
            render_status_badge(active_doc["status"], lang)
            render_workflow_progress(active_doc["status"], lang)

            if active_doc.get("error_message"):
                st.error(active_doc["error_message"], icon=":material/error:")

            if st.button(
                "เริ่มประมวลผล AI Workflow" if lang == "th" else "Start AI workflow",
                icon=":material/play_arrow:",
                type="primary",
                width="stretch",
            ):
                with st.spinner(
                    "กำลังสกัดข้อมูล ตรวจสอบความครบถ้วน และค้นหารหัสจากฐานความรู้..."
                    if lang == "th"
                    else "Extracting, validating, and assigning ICD codes..."
                ):
                    t0 = time.time()
                    result = process_document(active_doc["doc_id"], active_doc["file_path"])
                    elapsed = time.time() - t0

                if result.get("status") == "ERROR":
                    st.error(result.get("error", "Processing failed"), icon=":material/error:")
                else:
                    cases = result.get("cases") or []
                    if cases:
                        st.session_state.active_record_key = cases[0]["record_key"]
                        st.session_state.view_mode = "batch" if len(cases) > 1 else "single"
                    st.session_state["last_proc_msg"] = (
                        f"ประมวลผลสำเร็จ {len(cases)} เคส ({elapsed:.2f} วินาที)"
                        if lang == "th"
                        else f"Processed {len(cases)} case(s) in {elapsed:.2f}s"
                    )
                    if result.get("status") == "INCOMPLETE_DATA":
                        st.session_state.edit_source_toggle = True
                    else:
                        st.session_state.edit_source_toggle = False
                    navigate_to("coding")

with col_prev:
    active_doc, active_cases = get_active_doc_and_cases()
    with st.container(border=True):
        st.subheader("ตัวอย่างเอกสาร" if lang == "th" else "Document preview", anchor=False)
        if active_doc:
            focused = next(
                (c for c in active_cases if c["record_key"] == st.session_state.get("active_record_key")),
                active_cases[0] if active_cases else None,
            )
            render_document_preview(active_doc, default_page=(focused or {}).get("source_page") or 1, lang=lang)
        else:
            st.caption("เลือกหรืออัปโหลดเอกสารทางด้านซ้ายเพื่อแสดงตัวอย่าง" if lang == "th" else "Upload or select a document to preview.")

# Document history section inside Upload & Preview page
all_docs = list_documents()
with st.container(border=True):
    st.subheader(
        f"ประวัติรายการเอกสารในระบบ ({len(all_docs)})" if lang == "th" else f"Document history ({len(all_docs)})",
        anchor=False,
    )
    if not all_docs:
        st.caption("ยังไม่มีประวัติเอกสารที่อัปโหลด" if lang == "th" else "No uploaded documents yet.")
    else:
        st.caption(
            "คลิกเลือกแถวในตารางเพื่อสลับมาดูตัวอย่างหรือประมวลผลเอกสารนั้นทันที"
            if lang == "th"
            else "Click any row to switch active document preview and controls."
        )
        hist_rows = []
        for d in all_docs:
            c_list = list_cases_for_document(d["doc_id"])
            hist_rows.append({
                "กำลังเลือก": "✓" if d["doc_id"] == st.session_state.get("active_doc_id") else "",
                "ชื่อเอกสาร": d["filename"],
                "ประเภท": d["file_type"].upper(),
                "ขนาด (KB)": round((d.get("file_size") or 0) / 1024, 1),
                "จำนวนหน้า": d.get("page_count", 1),
                "จำนวนเคส": len(c_list),
                "สถานะ": d["status"],
                "อัปเดตล่าสุด": d["updated_at"][:19].replace("T", " "),
            })

        event = st.dataframe(
            pd.DataFrame(hist_rows),
            hide_index=True,
            width="stretch",
            key="upload_doc_history_table",
            on_select="rerun",
            selection_mode="single-row",
            alt="History table of uploaded documents",
        )
        sel_rows = event.selection.rows if hasattr(event, "selection") else []
        if sel_rows:
            chosen_doc = all_docs[sel_rows[0]]["doc_id"]
            if chosen_doc != st.session_state.get("last_upload_hist_sel"):
                st.session_state["last_upload_hist_sel"] = chosen_doc
                if chosen_doc != st.session_state.get("active_doc_id"):
                    st.session_state.active_doc_id = chosen_doc
                    st.session_state.active_record_key = None
                    st.rerun()
