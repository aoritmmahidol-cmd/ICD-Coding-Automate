"""Coding Summary panel powered by Skill `icd-summarize-and-save` (file exports only)."""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

import pandas as pd
import streamlit as st

from services.skill_runner import _load_summarize_module, run_summarize_and_save
from services.workflow_controller import approve_case_codes, batch_approve_cases


def _build_confirmed_case_items(cases: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for c in cases:
        orig = c.get("original_extracted") or {}
        corr = c.get("user_corrections") or {}
        clinical = dict(orig.get("clinical_data") or {})
        clinical.update(corr.get("clinical_data") or {})
        hn = corr.get("hn") if "hn" in corr else orig.get("hn")
        items.append({
            "record_key": c["record_key"],
            "case_id": c["case_id"],
            "hn": hn,
            "status": c.get("status"),
            "clinical_data": clinical,
            "confirmed_codes": c["confirmed_codes"],
        })
    return items


def render_summary_panel(
    cases: List[Dict[str, Any]],
    active_case: Optional[Dict[str, Any]] = None,
    lang: str = "th",
) -> Optional[str]:
    """Display Skill `icd-summarize-and-save` table matching approved rows + Excel/CSV/JSON/HTML exports."""
    next_pending = next(
        (
            c
            for c in cases
            if c.get("status") in {"INCOMPLETE_DATA", "MANUAL_REVIEW_REQUIRED", "PENDING_APPROVAL"}
            and (not active_case or c["record_key"] != active_case["record_key"])
        ),
        None,
    )

    if active_case:
        rkey = active_case["record_key"]
        status = active_case.get("status")
        conf = active_case.get("confirmed_codes")
        orig = active_case.get("original_extracted") or {}
        corr = active_case.get("user_corrections") or {}
        hn = corr.get("hn", orig.get("hn")) or "—"

        if status == "APPROVED" and conf:
            st.success(
                "ตรวจสอบสรุปด้านล่าง แล้วกดปิดงานเป็น COMPLETED หรือไปเคสถัดไป"
                if lang == "th"
                else "Review below, mark Completed, or jump to the next case.",
                title=f"อนุมัติรหัสของ {active_case['case_id']} (HN: {hn}) เรียบร้อยแล้ว" if lang == "th" else f"{active_case['case_id']} approved",
                icon=":material/check_circle:",
            )
        elif status == "COMPLETED" and conf:
            st.success(
                f"{active_case['case_id']} (HN: {hn}) ดำเนินการเสร็จสมบูรณ์แล้ว"
                if lang == "th"
                else f"{active_case['case_id']} (HN: {hn}) completed.",
                title="เสร็จสมบูรณ์ (COMPLETED)" if lang == "th" else "Completed",
                icon=":material/task_alt:",
            )
        else:
            st.warning(
                f"สถานะปัจจุบันคือ {status} กรุณากลับไปขั้นตอนกำหนดรหัสเพื่ออนุมัติก่อน"
                if lang == "th"
                else f"Current status is {status}. Approve codes first.",
                title=f"{active_case['case_id']} ยังไม่ได้รับการอนุมัติ" if lang == "th" else f"{active_case['case_id']} not approved yet",
                icon=":material/schedule:",
            )

        with st.container(horizontal=True):
            if status == "APPROVED" and conf:
                if st.button(
                    "ยืนยันเสร็จสมบูรณ์" if lang == "th" else "Mark completed",
                    icon=":material/task_alt:",
                    type="primary",
                    key=f"sum_complete_{rkey}",
                ):
                    approve_case_codes(
                        record_key=rkey,
                        confirmed_icd10=conf.get("icd10", []),
                        confirmed_icd9=conf.get("icd9", []),
                        reviewer_note=conf.get("reviewer_note", ""),
                        finalize_completed=True,
                    )
                    return "completed"
            if next_pending is not None:
                if st.button(
                    f"ไปเคสถัดไป ({next_pending['case_id']})" if lang == "th" else f"Next case ({next_pending['case_id']})",
                    icon=":material/arrow_forward:",
                    type="primary" if status == "COMPLETED" else "secondary",
                    key=f"sum_next_{rkey}",
                ):
                    return f"next_case:{next_pending['record_key']}"
            if st.button(
                "กลับไปแก้ไขรหัส" if lang == "th" else "Back to edit codes",
                icon=":material/arrow_back:",
                key=f"sum_back_{rkey}",
            ):
                return "back_coding"

    approved_cases = [c for c in cases if c.get("status") in {"APPROVED", "COMPLETED"} and c.get("confirmed_codes")]

    if not approved_cases:
        st.info(
            "ยังไม่มีเคสที่ได้รับการอนุมัติในเอกสารนี้ กรุณากลับไปตรวจสอบและอนุมัติรหัสก่อนครับ"
            if lang == "th"
            else "No approved cases yet. Approve codes first.",
            icon=":material/info:",
        )
        return None

    confirmed_items = _build_confirmed_case_items(approved_cases)
    summary_payload = run_summarize_and_save(confirmed_items)
    stats = summary_payload.get("statistics") or {}
    summary_rows = summary_payload.get("summary_rows") or []

    mod = _load_summarize_module()
    csv_bytes = mod.build_summary_csv_bytes(summary_rows)
    xlsx_bytes = mod.build_summary_excel_bytes(summary_rows)
    html_str = mod.build_summary_html(summary_payload)

    with st.container(horizontal=True, vertical_alignment="center"):
        st.badge("Skill: icd-summarize-and-save", icon=":material/check_circle:", color="green")
        st.badge(f"เคสที่สรุป {stats.get('total_cases', 0)}/{len(cases)}", icon=":material/folder:", color="blue")
        st.badge(f"ICD-10 รวม {stats.get('total_icd10_codes', 0)}", icon=":material/medical_services:", color="primary")
        st.badge(f"ICD-9 รวม {stats.get('total_icd9_codes', 0)}", icon=":material/healing:", color="primary")

    st.subheader(
        "ตารางสรุปผลการให้รหัสที่อนุมัติแล้ว" if lang == "th" else "Approved coding summary table",
        anchor=False,
    )
    st.caption(
        "รูปแบบตารางตรงตามข้อมูลที่อนุมัติ (แยกแถวตามคำวินิจฉัยและหัตถการเรียงตาม Case — Principal 1 รหัส, Secondary ≤ 12, Procedure ≤ 20)"
        if lang == "th"
        else "Tabular layout matching the approved workbench rows (Principal = 1, Secondary ≤ 12, Procedure ≤ 20)."
    )

    df_summary = pd.DataFrame(summary_rows, columns=mod.SUMMARY_COLUMNS)
    st.dataframe(
        df_summary,
        hide_index=True,
        width="stretch",
        height=min(560, 95 + 36 * len(summary_rows)),
        alt="Approved ICD-10 and ICD-9 coding summary table",
    )

    pending_complete = [c for c in approved_cases if c.get("status") == "APPROVED"]
    if pending_complete:
        if st.button(
            f"ปิดงานเคสที่อนุมัติแล้วทั้งหมด ({len(pending_complete)} เคส) เป็นเสร็จสมบูรณ์"
            if lang == "th"
            else f"Mark all approved cases ({len(pending_complete)}) as completed",
            icon=":material/task_alt:",
            type="primary",
            key=f"btn_mark_all_done_{approved_cases[0]['doc_id']}",
        ):
            batch_approve_cases(
                [
                    {
                        "record_key": c["record_key"],
                        "confirmed_icd10": (c.get("confirmed_codes") or {}).get("icd10", []),
                        "confirmed_icd9": (c.get("confirmed_codes") or {}).get("icd9", []),
                        "reviewer_note": (c.get("confirmed_codes") or {}).get("reviewer_note", ""),
                    }
                    for c in pending_complete
                ],
                finalize_completed=True,
            )
            return "completed"

    st.subheader("ส่งออกไฟล์สรุปผล" if lang == "th" else "Export files", anchor=False)
    col1, col2, col3, col4 = st.columns(4)
    with col1:
        if xlsx_bytes is not None:
            st.download_button(
                "ดาวน์โหลด Excel (.xlsx)" if lang == "th" else "Download Excel (.xlsx)",
                data=xlsx_bytes,
                file_name="icd_coding_summary.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                icon=":material/table_view:",
                type="primary",
                width="stretch",
            )
    with col2:
        st.download_button(
            "ดาวน์โหลด CSV" if lang == "th" else "Download CSV",
            data=csv_bytes,
            file_name="icd_coding_summary.csv",
            mime="text/csv",
            icon=":material/download:",
            width="stretch",
        )
    with col3:
        st.download_button(
            "ดาวน์โหลด JSON" if lang == "th" else "Download JSON",
            data=json.dumps(summary_payload, ensure_ascii=False, indent=2).encode("utf-8"),
            file_name="icd_coding_summary.json",
            mime="application/json",
            icon=":material/data_object:",
            width="stretch",
        )
    with col4:
        st.download_button(
            "รายงานพิมพ์ (HTML/PDF)" if lang == "th" else "Printable report (HTML)",
            data=html_str.encode("utf-8"),
            file_name="icd_coding_summary_report.html",
            mime="text/html",
            icon=":material/print:",
            width="stretch",
        )

    return None
