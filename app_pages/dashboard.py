"""Dashboard page: system KPIs and analytical charts (no duplicate document queue table)."""

from __future__ import annotations

from collections import Counter

import pandas as pd
import streamlit as st

from components.ui_helpers import get_active_doc_and_cases, navigate_to, render_status_badge
from services.database import get_dashboard_metrics, list_cases_for_document, list_documents

lang = st.session_state.get("lang", "th")
metrics = get_dashboard_metrics()
docs = list_documents()
active_doc, active_cases = get_active_doc_and_cases()

# Gather all cases across documents for system-wide analytics
all_cases = []
for d in docs:
    all_cases.extend(list_cases_for_document(d["doc_id"]))

approved_only_cases = sum(1 for c in all_cases if c.get("status") == "APPROVED")
completed_only_cases = sum(1 for c in all_cases if c.get("status") == "COMPLETED")

st.caption(
    "ภาพรวมสถิติและกราฟวิเคราะห์สถานะเคส รหัส ICD-10 และ ICD-9 ทั้งระบบ (จัดการรายการเอกสารได้ที่เมนู 'อัปโหลดและดูเอกสาร')"
    if lang == "th"
    else "System-wide KPIs and analytics for case statuses, ICD-10 diagnoses, and ICD-9 procedures."
)

# 4 KPI cards with uniform height and icons
k1, k2, k3, k4 = st.columns(4)
k1.metric(
    "เอกสารทั้งหมด" if lang == "th" else "Total documents",
    metrics["total_documents"],
    f"{metrics['total_cases']} เคส" if lang == "th" else f"{metrics['total_cases']} cases",
    icon=":material/folder:",
    border=True,
    height="stretch",
)
k2.metric(
    "กำลังประมวลผล" if lang == "th" else "Processing",
    metrics["processing"],
    icon=":material/sync:",
    border=True,
    height="stretch",
)
k3.metric(
    "รอตรวจสอบ / ทบทวน" if lang == "th" else "Needs review",
    metrics["requiring_review"],
    f"{metrics['review_cases']} เคส" if lang == "th" else f"{metrics['review_cases']} cases",
    icon=":material/pending_actions:",
    border=True,
    height="stretch",
)
k4.metric(
    "อนุมัติ / เสร็จสมบูรณ์" if lang == "th" else "Approved / Completed",
    metrics["completed_documents"],
    f"อนุมัติ {approved_only_cases} · เสร็จ {completed_only_cases} เคส"
    if lang == "th"
    else f"Approved {approved_only_cases} · Completed {completed_only_cases}",
    icon=":material/task_alt:",
    border=True,
    height="stretch",
)

if not all_cases:
    with st.container(border=True):
        st.info(
            "ยังไม่มีข้อมูลเคสสำหรับสร้างกราฟ กรุณาไปที่เมนู 'อัปโหลดและดูเอกสาร' เพื่อนำเข้าและประมวลผลไฟล์เวชระเบียน"
            if lang == "th"
            else "No processed cases yet. Go to Upload & Preview to import and process a medical record.",
            icon=":material/analytics:",
        )
        if st.button(
            "ไปหน้าอัปโหลดและดูเอกสาร" if lang == "th" else "Go to upload",
            icon=":material/upload_file:",
            type="primary",
        ):
            navigate_to("upload")
else:
    scope = st.segmented_control(
        "ขอบเขตข้อมูลกราฟ" if lang == "th" else "Chart scope",
        options=["all", "active"],
        default="all",
        required=True,
        key="dash_chart_scope",
        format_func=lambda s: (
            f"ทุกเอกสารในระบบ ({len(all_cases)} เคส)"
            if s == "all"
            else f"เฉพาะเอกสารที่เลือก ({len(active_cases)} เคส)"
        )
        if lang == "th"
        else ("All documents" if s == "all" else "Active document only"),
    )

    scoped_cases = all_cases if (scope == "all" or not active_cases) else active_cases

    # Row 1 of charts: Case Status Distribution & Document Readiness Overview
    ch1, ch2 = st.columns(2, gap="medium")

    with ch1:
        with st.container(border=True):
            st.subheader("สัดส่วนสถานะเคสทั้งหมด" if lang == "th" else "Case status breakdown", anchor=False)
            status_order = [
                ("INCOMPLETE_DATA", "ข้อมูลไม่สมบูรณ์"),
                ("MANUAL_REVIEW_REQUIRED", "ต้องตรวจเอง"),
                ("PENDING_APPROVAL", "รออนุมัติ"),
                ("APPROVED", "อนุมัติแล้ว"),
                ("COMPLETED", "เสร็จสมบูรณ์"),
            ]
            cnt_by_status = Counter(c.get("status") for c in scoped_cases)
            status_df = pd.DataFrame([
                {
                    "สถานะ": f"{th_lbl} ({code})" if lang == "th" else code,
                    "จำนวนเคส": cnt_by_status.get(code, 0),
                }
                for code, th_lbl in status_order
            ])
            st.bar_chart(
                status_df,
                x="สถานะ",
                y="จำนวนเคส",
                horizontal=True,
                height=260,
                alt="Horizontal bar chart showing case counts across workflow statuses including Approved and Completed",
            )

    with ch2:
        with st.container(border=True):
            st.subheader("ความพร้อมของการจับคู่รหัสอัตโนมัติ" if lang == "th" else "Coding automation readiness", anchor=False)
            if active_doc:
                with st.container(horizontal=True, vertical_alignment="center"):
                    st.caption(f"เอกสารที่ใช้งานอยู่: **{active_doc['filename']}**" if lang == "th" else f"Active: **{active_doc['filename']}**")
                    render_status_badge(active_doc["status"], lang)

            auto_ready = sum(1 for c in scoped_cases if c.get("status") in {"PENDING_APPROVAL", "APPROVED", "COMPLETED"})
            manual_need = sum(1 for c in scoped_cases if c.get("status") == "MANUAL_REVIEW_REQUIRED")
            inc_need = sum(1 for c in scoped_cases if c.get("status") == "INCOMPLETE_DATA")
            readiness_df = pd.DataFrame([
                {"กลุ่ม": "พร้อม/อนุมัติแล้ว" if lang == "th" else "Auto-coded / Approved", "จำนวนเคส": auto_ready},
                {"กลุ่ม": "ต้องตรวจรหัสเอง" if lang == "th" else "Manual review", "จำนวนเคส": manual_need},
                {"กลุ่ม": "ข้อมูลไม่สมบูรณ์" if lang == "th" else "Incomplete data", "จำนวนเคส": inc_need},
            ])
            st.bar_chart(
                readiness_df,
                x="กลุ่ม",
                y="จำนวนเคส",
                height=230,
                alt="Bar chart comparing auto-coded, manual review, and incomplete cases",
            )

    # Row 2 of charts: Top ICD-10 & Top ICD-9 codes
    icd10_counts: Counter = Counter()
    icd9_counts: Counter = Counter()
    for c in scoped_cases:
        conf = c.get("confirmed_codes") or {}
        if conf:
            for x in conf.get("icd10") or []:
                if x.get("code"):
                    icd10_counts[x["code"]] += 1
            for x in conf.get("icd9") or []:
                if x.get("code"):
                    icd9_counts[x["code"]] += 1
        else:
            coding = (c.get("coding") or {}).get("coding") or {}
            for code in coding.get("icd10") or []:
                icd10_counts[code] += 1
            for code in coding.get("icd9") or []:
                icd9_counts[code] += 1

    ch3, ch4 = st.columns(2, gap="medium")
    with ch3:
        with st.container(border=True):
            st.subheader("10 อันดับรหัส ICD-10 ที่พบบ่อย" if lang == "th" else "Top 10 ICD-10 codes", anchor=False)
            if icd10_counts:
                top10_df = pd.DataFrame(
                    [{"รหัส ICD-10": k, "จำนวนเคส": v} for k, v in icd10_counts.most_common(10)]
                )
                st.bar_chart(
                    top10_df,
                    x="รหัส ICD-10",
                    y="จำนวนเคส",
                    horizontal=True,
                    height=260,
                    alt="Top 10 most frequent ICD-10 diagnosis codes",
                )
            else:
                st.caption("ยังไม่มีรหัส ICD-10" if lang == "th" else "No ICD-10 codes yet.")

    with ch4:
        with st.container(border=True):
            st.subheader("10 อันดับรหัส ICD-9 ที่พบบ่อย" if lang == "th" else "Top 10 ICD-9 codes", anchor=False)
            if icd9_counts:
                top9_df = pd.DataFrame(
                    [{"รหัส ICD-9": k, "จำนวนเคส": v} for k, v in icd9_counts.most_common(10)]
                )
                st.bar_chart(
                    top9_df,
                    x="รหัส ICD-9",
                    y="จำนวนเคส",
                    horizontal=True,
                    height=260,
                    alt="Top 10 most frequent ICD-9 procedure codes",
                )
            else:
                st.caption("ยังไม่มีรหัส ICD-9" if lang == "th" else "No ICD-9 codes yet.")

    with st.container(horizontal=True):
        if st.button("อัปโหลดและดูเอกสาร" if lang == "th" else "Upload & preview", icon=":material/upload_file:"):
            navigate_to("upload")
        if st.button(
            "เปิดหน้าตรวจสอบ กำหนดรหัส และส่งออก" if lang == "th" else "Open code, review & export",
            icon=":material/medical_services:",
            type="primary",
        ):
            navigate_to("coding")
        if st.button("ไปดูสรุปผลและส่งออก" if lang == "th" else "Go to summary & export", icon=":material/summarize:"):
            navigate_to("summary")
