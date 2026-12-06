"""Shared UI helpers for consistent badges, steppers, and case selection."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import streamlit as st

from services.database import get_document, list_cases_for_document

STATUS_BADGE_MAP: Dict[str, Tuple[str, str, str]] = {
    "UPLOADED": ("อัปโหลดแล้ว", "gray", ":material/upload_file:"),
    "VALIDATING": ("กำลังตรวจสอบข้อมูล", "blue", ":material/sync:"),
    "INCOMPLETE_DATA": ("ข้อมูลไม่สมบูรณ์", "red", ":material/error:"),
    "VALIDATED": ("ข้อมูลครบถ้วน", "green", ":material/verified:"),
    "CODING_IN_PROGRESS": ("กำลังกำหนดรหัส ICD", "blue", ":material/autorenew:"),
    "MANUAL_REVIEW_REQUIRED": ("ต้องให้ Coder ตรวจสอบเอง", "orange", ":material/person_search:"),
    "PENDING_APPROVAL": ("รอ Coder อนุมัติ", "blue", ":material/pending_actions:"),
    "APPROVED": ("อนุมัติรหัสแล้ว", "green", ":material/check_circle:"),
    "COMPLETED": ("เสร็จสมบูรณ์", "green", ":material/task_alt:"),
    "ERROR": ("เกิดข้อผิดพลาด", "red", ":material/report:"),
}


def render_status_badge(status: str, lang: str = "th") -> None:
    th_label, color, icon = STATUS_BADGE_MAP.get(status, (status, "gray", ":material/info:"))
    label = f"{th_label} ({status})" if lang == "th" else status
    st.badge(label, icon=icon, color=color)  # type: ignore[arg-type]


def render_workflow_progress(status: str, lang: str = "th") -> None:
    """Render clean native step indicators using Streamlit containers & badges."""
    steps = [
        ("1. อัปโหลด" if lang == "th" else "1. Upload", ":material/upload_file:"),
        ("2. ตรวจข้อมูล & วิเคราะห์โรคหลัก" if lang == "th" else "2. Validate & Analyze Dx", ":material/fact_check:"),
        ("3. กำหนดรหัส & อนุมัติ" if lang == "th" else "3. Code & Approve", ":material/rate_review:"),
        ("4. สรุปผลและส่งออก" if lang == "th" else "4. Summary & Export", ":material/summarize:"),
    ]
    active_idx = 0
    if status in {"VALIDATING", "INCOMPLETE_DATA", "VALIDATED", "CODING_IN_PROGRESS"}:
        active_idx = 1
    elif status in {"PENDING_APPROVAL", "MANUAL_REVIEW_REQUIRED"}:
        active_idx = 2
    elif status in {"APPROVED", "COMPLETED"}:
        active_idx = 3

    with st.container(horizontal=True, gap="small"):
        for idx, (label, icon) in enumerate(steps):
            if idx < active_idx:
                st.badge(label, icon=":material/check:", color="green", width="stretch")
            elif idx == active_idx:
                if status in {"INCOMPLETE_DATA", "ERROR"}:
                    color = "red"
                elif status == "MANUAL_REVIEW_REQUIRED":
                    color = "orange"
                elif status == "COMPLETED":
                    color = "green"
                else:
                    color = "blue"
                st.badge(label, icon=icon, color=color, width="stretch")  # type: ignore[arg-type]
            else:
                st.badge(label, icon=icon, color="gray", width="stretch")


def get_active_doc_and_cases() -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]]]:
    doc_id = st.session_state.get("active_doc_id")
    if not doc_id:
        return None, []
    doc = get_document(doc_id)
    if not doc:
        return None, []
    return doc, list_cases_for_document(doc_id)


def filter_cases_by_query(cases: List[Dict[str, Any]], query: str) -> List[Dict[str, Any]]:
    """Filter cases by HN (primary), Case ID, patient name, or principal diagnosis."""
    q = (query or "").strip().lower()
    if not q:
        return cases
    q_norm = q.replace("-", "").replace(" ", "")
    matched: List[Dict[str, Any]] = []
    for c in cases:
        orig = c.get("original_extracted") or {}
        corr = c.get("user_corrections") or {}
        hn = str(corr.get("hn") if "hn" in corr else (orig.get("hn") or "")).strip()
        hn_low = hn.lower()
        hn_norm = hn_low.replace("-", "").replace(" ", "")
        case_id = str(c.get("case_id") or "").lower()
        patient = dict(orig.get("patient") or {})
        patient.update(corr.get("patient") or {})
        name = str(patient.get("full_name") or "").lower()
        clinical = dict(orig.get("clinical_data") or {})
        clinical.update(corr.get("clinical_data") or {})
        pdx = str(clinical.get("principal_diagnosis") or "").lower()

        if (
            q in hn_low
            or (q_norm and q_norm in hn_norm)
            or q in case_id
            or q in name
            or q in pdx
        ):
            matched.append(c)
    return matched


def get_filtered_and_selected_case(
    cases: List[Dict[str, Any]],
    lang: str = "th",
    key_prefix: str = "main",
    show_focus_selector: bool = True,
) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Render HN search + status filter + optional focus selector synced across pages."""
    if not cases:
        return [], None

    if show_focus_selector:
        c_search, c_select = st.columns([1.25, 1.55], vertical_alignment="bottom")
    else:
        c_search = st.container()
        c_select = None

    with c_search:
        search_q = st.text_input(
            "ค้นหาด้วยเลข HN (หรือ Case / ชื่อ / คำวินิจฉัย)"
            if lang == "th"
            else "Search by HN (or Case / Name / Diagnosis)",
            placeholder="เช่น 67-010482 หรือ 010482" if lang == "th" else "e.g. 67-010482",
            type="search",
            icon=":material/search:",
            live=True,
            key=f"hn_search_{key_prefix}",
        )

    searched_cases = filter_cases_by_query(cases, search_q or "")

    cnt_inc = sum(1 for c in searched_cases if c["status"] == "INCOMPLETE_DATA")
    cnt_manual = sum(1 for c in searched_cases if c["status"] == "MANUAL_REVIEW_REQUIRED")
    cnt_pend = sum(1 for c in searched_cases if c["status"] == "PENDING_APPROVAL")
    cnt_app = sum(1 for c in searched_cases if c["status"] == "APPROVED")
    cnt_comp = sum(1 for c in searched_cases if c["status"] == "COMPLETED")

    filter_opt = st.segmented_control(
        "กรองสถานะเคส" if lang == "th" else "Filter by status",
        options=["ALL", "INCOMPLETE_DATA", "MANUAL_REVIEW_REQUIRED", "PENDING_APPROVAL", "APPROVED", "COMPLETED"],
        default="ALL",
        required=True,
        key=f"filter_{key_prefix}",
        format_func=lambda x: {
            "ALL": f"ทั้งหมด ({len(searched_cases)})",
            "INCOMPLETE_DATA": f"ไม่สมบูรณ์ ({cnt_inc})",
            "MANUAL_REVIEW_REQUIRED": f"ตรวจเอง ({cnt_manual})",
            "PENDING_APPROVAL": f"รออนุมัติ ({cnt_pend})",
            "APPROVED": f"อนุมัติแล้ว ({cnt_app})",
            "COMPLETED": f"เสร็จสมบูรณ์ ({cnt_comp})",
        }[x]
        if lang == "th"
        else {
            "ALL": f"All ({len(searched_cases)})",
            "INCOMPLETE_DATA": f"Incomplete ({cnt_inc})",
            "MANUAL_REVIEW_REQUIRED": f"Manual ({cnt_manual})",
            "PENDING_APPROVAL": f"Pending ({cnt_pend})",
            "APPROVED": f"Approved ({cnt_app})",
            "COMPLETED": f"Completed ({cnt_comp})",
        }[x],
        width="stretch",
    )

    if filter_opt == "ALL" or not filter_opt:
        filtered = searched_cases
    else:
        filtered = [c for c in searched_cases if c["status"] == filter_opt]

    if not filtered:
        if c_select is not None:
            with c_select:
                st.selectbox(
                    "เคสที่กำลังโฟกัส" if lang == "th" else "Focused case",
                    options=["—"],
                    disabled=True,
                    key=f"focus_empty_{key_prefix}",
                )
        if (search_q or "").strip() and not searched_cases:
            st.info(
                f"ไม่พบเคสที่ตรงกับเลข HN / คำค้น '{search_q.strip()}'"
                if lang == "th"
                else f"No cases match '{search_q.strip()}'.",
                icon=":material/search_off:",
            )
        elif filter_opt == "INCOMPLETE_DATA":
            st.success(
                "ไม่มีเคสที่มีข้อมูลไม่สมบูรณ์ — เคสทั้งหมดผ่านการตรวจสอบความครบถ้วนแล้ว"
                if lang == "th"
                else "No incomplete cases — all cases passed completeness validation.",
                icon=":material/check_circle:",
            )
        else:
            st.info(
                "ไม่มีเคสที่ตรงกับสถานะที่เลือกในขณะนี้"
                if lang == "th"
                else "No cases match the selected status filter.",
                icon=":material/filter_list_off:",
            )
        return [], None

    def _case_label(c: Dict[str, Any]) -> str:
        orig = c.get("original_extracted") or {}
        corr = c.get("user_corrections") or {}
        hn = corr.get("hn", orig.get("hn")) or "ไม่มี HN"
        pdx = (
            (corr.get("clinical_data") or {}).get("principal_diagnosis")
            or (orig.get("clinical_data") or {}).get("principal_diagnosis")
            or "ไม่มีโรคหลัก"
        )
        return f"{c['case_id']} · HN {hn} · {pdx[:36]} [{c['status']}]"

    case_keys = [c["record_key"] for c in filtered]
    sel_key = f"focus_case_{key_prefix}"
    pending_target = st.session_state.pop("_target_focus_record_key", None)
    if pending_target and pending_target in case_keys:
        st.session_state[sel_key] = pending_target
        st.session_state.active_record_key = pending_target
    elif st.session_state.get(sel_key) not in case_keys:
        if st.session_state.get("active_record_key") in case_keys:
            st.session_state[sel_key] = st.session_state["active_record_key"]
        else:
            st.session_state[sel_key] = case_keys[0]

    if c_select is not None:
        with c_select:
            chosen = st.selectbox(
                "เคสที่กำลังโฟกัส" if lang == "th" else "Focused case",
                options=case_keys,
                key=sel_key,
                format_func=lambda k: _case_label(next(c for c in filtered if c["record_key"] == k)),
            )
    else:
        chosen = st.session_state[sel_key]

    st.session_state.active_record_key = chosen
    selected = next(c for c in filtered if c["record_key"] == chosen)
    return filtered, selected


def navigate_to(page_key: str) -> None:
    if page_key == "summary":
        st.session_state["_target_coding_stage"] = "summary"
    elif page_key in {"coding", "validation"}:
        st.session_state["_target_coding_stage"] = "coding"

    pages = st.session_state.get("_nav_pages") or {}
    target = pages.get(page_key)
    if target is not None:
        st.switch_page(target)
