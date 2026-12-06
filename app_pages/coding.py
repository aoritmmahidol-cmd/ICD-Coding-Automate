"""Unified Workbench: Split Checkpoint (Left: Imported Case Viewer | Right: Coder Control Panel) & Export."""

from __future__ import annotations

import streamlit as st

from components.batch_workbench import render_batch_coding_grid, render_batch_validation_grid
from components.coding_table import render_coding_panel
from components.document_viewer import render_document_preview
from components.summary_panel import render_summary_panel
from components.ui_helpers import (
    get_active_doc_and_cases,
    get_filtered_and_selected_case,
    navigate_to,
    render_status_badge,
    render_workflow_progress,
)
from components.validation_panel import render_validation_panel

lang = st.session_state.get("lang", "th")
active_doc, active_cases = get_active_doc_and_cases()

# Apply any pending programmatic stage switch BEFORE instantiating the segmented control
if "_target_coding_stage" in st.session_state:
    st.session_state["coding_stage"] = st.session_state.pop("_target_coding_stage")
elif "coding_stage" not in st.session_state:
    st.session_state["coding_stage"] = "coding"

st.caption(
    "จัดการครบทุกขั้นตอนในหน้าเดียว — ตรวจสอบตัวเคสที่นำเข้า แก้ไขรหัส ICD-10 / ICD-9 และข้อมูลเคสให้ถูกต้องก่อนกดอนุมัติ"
    if lang == "th"
    else "Unified workspace: imported case viewer, THCC controls, staff ICD/case editing, approval, and export."
)


def _render_case_highlights(case_row: dict, cur_lang: str) -> None:
    """Render highlighted clinical tags extracted from the imported case above the PDF viewer."""
    orig = case_row.get("original_extracted") or {}
    corr = case_row.get("user_corrections") or {}
    hn = corr.get("hn") if "hn" in corr else (orig.get("hn") or "—")
    patient = dict(orig.get("patient") or {})
    patient.update(corr.get("patient") or {})
    clinical = dict(orig.get("clinical_data") or {})
    clinical.update(corr.get("clinical_data") or {})

    pt_name = patient.get("full_name") or "—"
    gender = patient.get("gender") or "—"
    age = patient.get("age_years")
    age_txt = f"{age} ปี" if isinstance(age, int) else "—"

    with st.container(border=True):
        st.caption(
            "ข้อมูลที่ระบบสกัดได้จากหน้าเอกสาร (Highlight)"
            if cur_lang == "th"
            else "Highlighted clinical terms extracted from document"
        )
        with st.container(horizontal=True, gap="small"):
            st.badge(f"HN: {hn}", icon=":material/badge:", color="blue")
            st.badge(f"{pt_name} ({gender}, {age_txt})", icon=":material/person:", color="gray")
            if case_row.get("source_page"):
                st.badge(f"หน้า {case_row['source_page']}", icon=":material/article:", color="gray")

        pdx = clinical.get("principal_diagnosis") or "—"
        st.markdown(f":blue-badge[Principal Diagnosis] **{pdx}**")

        if clinical.get("comorbidity"):
            st.markdown(f":green-badge[Comorbidity] {', '.join(clinical['comorbidity'])}")
        if clinical.get("complications"):
            st.markdown(f":orange-badge[Complications] {', '.join(clinical['complications'])}")
        if clinical.get("other_diagnosis"):
            st.markdown(f":gray-badge[Other Diagnosis] {', '.join(clinical['other_diagnosis'])}")
        if clinical.get("procedure"):
            st.markdown(f":violet-badge[Procedure] {', '.join(clinical['procedure'])}")


if not active_doc or not active_cases:
    if st.session_state.get("last_proc_msg"):
        st.success(st.session_state.pop("last_proc_msg"), icon=":material/check_circle:")
    st.info(
        "กรุณาอัปโหลดและกดเริ่มประมวลผลเอกสารที่เมนู 'อัปโหลดและดูเอกสาร' ก่อนครับ"
        if lang == "th"
        else "Please upload and process a document first.",
        icon=":material/upload_file:",
    )
    if st.button("ไปหน้าอัปโหลดเอกสาร" if lang == "th" else "Go to upload", icon=":material/upload_file:", type="primary"):
        navigate_to("upload")
else:
    incomplete_cases = [c for c in active_cases if c["status"] == "INCOMPLETE_DATA"]
    manual_cases = [c for c in active_cases if c["status"] == "MANUAL_REVIEW_REQUIRED"]
    ready_cases = [c for c in active_cases if c["status"] == "PENDING_APPROVAL"]
    approved_cases = [c for c in active_cases if c["status"] in {"APPROVED", "COMPLETED"}]
    pending_work = len(incomplete_cases) + len(manual_cases) + len(ready_cases)

    # Compact document command header
    with st.container(border=True):
        head_l, head_r = st.columns([1.45, 1.55], vertical_alignment="center")
        with head_l:
            st.markdown(f"**{active_doc['filename']}** · {len(active_cases)} " + ("เคส" if lang == "th" else "case(s)"))
            render_status_badge(active_doc["status"], lang)
        with head_r:
            with st.container(horizontal=True, horizontal_alignment="right", vertical_alignment="center"):
                if incomplete_cases:
                    st.badge(
                        f"ข้อมูลไม่ครบ {len(incomplete_cases)}" if lang == "th" else f"Incomplete {len(incomplete_cases)}",
                        icon=":material/error:",
                        color="red",
                    )
                if manual_cases:
                    st.badge(
                        f"ตรวจเอง {len(manual_cases)}" if lang == "th" else f"Manual {len(manual_cases)}",
                        icon=":material/person_search:",
                        color="orange",
                    )
                st.badge(
                    f"รออนุมัติ {len(ready_cases)}" if lang == "th" else f"Pending {len(ready_cases)}",
                    icon=":material/pending_actions:",
                    color="blue",
                )
                st.badge(
                    f"อนุมัติ/เสร็จสิ้น {len(approved_cases)}" if lang == "th" else f"Approved {len(approved_cases)}",
                    icon=":material/check_circle:",
                    color="green",
                )
        render_workflow_progress(active_doc["status"], lang)

    # Prominent 2-stage workflow switcher
    stage = st.segmented_control(
        "ขั้นตอนการทำงาน" if lang == "th" else "Workflow stage",
        options=["coding", "summary"],
        required=True,
        key="coding_stage",
        width="stretch",
        format_func=lambda s: (
            (
                f"1. ตรวจสอบและควบคุมรหัส ICD ({pending_work} รอดำเนินการ)"
                if pending_work > 0
                else f"1. ตรวจสอบและควบคุมรหัส ICD ({len(active_cases)} เคส)"
            )
            if s == "coding"
            else f"2. สรุปผลและส่งออก ({len(approved_cases)} พร้อมส่งออก)"
        )
        if lang == "th"
        else (
            f"1. Validate & Control Panel ({pending_work} pending)"
            if s == "coding"
            else f"2. Summary & Export ({len(approved_cases)} ready)"
        ),
    )

    if st.session_state.get("last_proc_msg"):
        st.success(st.session_state.pop("last_proc_msg"), icon=":material/check_circle:")

    done_cnt = st.session_state.pop(f"batch_done_count_{active_doc['doc_id']}", None)
    if done_cnt:
        st.success(
            f"บันทึกการอนุมัติรหัสพร้อมกัน {done_cnt} เคสเรียบร้อยแล้ว"
            if lang == "th"
            else f"Batch approved {done_cnt} case(s).",
            icon=":material/task_alt:",
        )

    if stage == "coding":
        with st.container(border=True):
            bar_l, bar_r = st.columns([1.85, 1.15], vertical_alignment="bottom")
            with bar_l:
                view_mode = st.segmented_control(
                    "มุมมองการทำงาน" if lang == "th" else "View mode",
                    options=["single", "batch"],
                    default=st.session_state.get("view_mode", "single"),
                    required=True,
                    key="code_view_mode",
                    width="stretch",
                    format_func=lambda m: (
                        "หน้าจอตรวจสอบคู่ (ซ้าย-ขวา)"
                        if m == "single"
                        else f"ตารางรวม ({len(active_cases)} เคส)"
                    )
                    if lang == "th"
                    else ("Split view" if m == "single" else f"Batch ({len(active_cases)})"),
                )
                st.session_state.view_mode = view_mode

            with bar_r:
                with st.container(horizontal=True, horizontal_alignment="right", vertical_alignment="center"):
                    edit_source_data = st.toggle(
                        "แก้ไขเวชระเบียน" if lang == "th" else "Edit clinical",
                        value=st.session_state.get("edit_source_toggle", len(incomplete_cases) > 0),
                        key="toggle_edit_source",
                        help="เปิดเพื่อแก้ไข HN / คำวินิจฉัย / หัตถการ แล้วส่งตรวจสอบซ้ำเพื่อคำนวณรหัส ICD ใหม่",
                    )
                    st.session_state.edit_source_toggle = edit_source_data

                    if approved_cases:
                        if st.button(
                            f"ส่งออก ({len(approved_cases)})" if lang == "th" else f"Export ({len(approved_cases)})",
                            icon=":material/summarize:",
                            key="btn_quick_go_summary",
                        ):
                            st.session_state["_target_coding_stage"] = "summary"
                            st.rerun()

        filtered_cases, selected_case = get_filtered_and_selected_case(
            active_cases,
            lang=lang,
            key_prefix="code",
            show_focus_selector=(view_mode == "single"),
        )

        if not filtered_cases:
            pass
        elif view_mode == "batch":
            act = render_batch_coding_grid(filtered_cases, lang=lang)
            if act in {"approved", "completed"}:
                st.session_state["_target_coding_stage"] = "summary"
                st.rerun()

            if incomplete_cases or edit_source_data:
                target_val_cases = incomplete_cases if (incomplete_cases and not edit_source_data) else filtered_cases
                with st.container(border=True):
                    st.subheader(
                        (
                            f"แก้ไขข้อมูลเวชระเบียนของเคสไม่สมบูรณ์ ({len(target_val_cases)} เคส) แล้วส่งคำนวณรหัสใหม่"
                            if (incomplete_cases and not edit_source_data)
                            else "แก้ไขข้อมูลเวชระเบียนและส่งคำนวณรหัส ICD ใหม่"
                        )
                        if lang == "th"
                        else "Edit clinical data and rerun validation + coding",
                        anchor=False,
                    )
                    val_act = render_batch_validation_grid(target_val_cases, lang=lang)
                    if val_act == "revalidated":
                        st.session_state["last_proc_msg"] = (
                            "ตรวจสอบซ้ำและคำนวณรหัส ICD ใหม่เรียบร้อยแล้ว"
                            if lang == "th"
                            else "Revalidated and reassigned ICD codes."
                        )
                        st.rerun()

        else:
            # Split Checkpoint View matching the reference layout:
            # Top Checkpoint Header + Case Stepper -> Left: Imported Case / Document Viewer | Right: Control Panel
            if selected_case:
                cur_idx = next(
                    (i for i, c in enumerate(filtered_cases) if c["record_key"] == selected_case["record_key"]),
                    0,
                )

                with st.container(border=True):
                    cp_l, cp_r = st.columns([1.65, 1.35], vertical_alignment="center")
                    with cp_l:
                        st.markdown(
                            "**The Ultimate Checkpoint: การตัดสินใจขั้นสุดท้ายอยู่ที่ Coder**"
                            if lang == "th"
                            else "**The Ultimate Checkpoint: Final coding decision rests with the Coder**"
                        )
                        st.caption(
                            "AI ไม่สามารถอนุมัติงานเองได้ ระบบถูกล็อกด้วยกฎเกณฑ์ความปลอดภัยมาตรฐาน THCC"
                            if lang == "th"
                            else "AI cannot auto-approve; THCC cardinality rules lock approval until valid."
                        )
                    with cp_r:
                        nav_l, nav_c, nav_r = st.columns([1.2, 0.9, 1.2], vertical_alignment="center", gap="small")
                        if nav_l.button(
                            "ก่อนหน้า" if lang == "th" else "Prev",
                            icon=":material/chevron_left:",
                            disabled=(cur_idx <= 0),
                            width="stretch",
                            key="btn_prev_case",
                        ):
                            prev_rkey = filtered_cases[cur_idx - 1]["record_key"]
                            st.session_state.active_record_key = prev_rkey
                            st.session_state["_target_focus_record_key"] = prev_rkey
                            st.rerun()
                        with nav_c:
                            st.caption(f"เคส {cur_idx + 1} / {len(filtered_cases)}" if lang == "th" else f"{cur_idx + 1} / {len(filtered_cases)}")
                        if nav_r.button(
                            "ถัดไป" if lang == "th" else "Next",
                            icon=":material/chevron_right:",
                            icon_position="right",
                            disabled=(cur_idx >= len(filtered_cases) - 1),
                            width="stretch",
                            key="btn_next_case",
                        ):
                            next_rkey = filtered_cases[cur_idx + 1]["record_key"]
                            st.session_state.active_record_key = next_rkey
                            st.session_state["_target_focus_record_key"] = next_rkey
                            st.rerun()

                left_doc_col, right_ctrl_col = st.columns([0.95, 1.25], gap="medium")

                # LEFT COLUMN: Imported Case & Clinical PDF Viewer
                with left_doc_col:
                    with st.container(border=True):
                        dl_1, dl_2 = st.columns([1.6, 1.0], vertical_alignment="center")
                        with dl_1:
                            st.subheader(
                                ":material/description: Document Viewer — ตัวเคสที่นำเข้า"
                                if lang == "th"
                                else ":material/description: Document Viewer",
                                anchor=False,
                            )
                        with dl_2:
                            with st.container(horizontal=True, horizontal_alignment="right"):
                                st.badge(selected_case["case_id"], color="blue")

                        _render_case_highlights(selected_case, lang)

                        render_document_preview(
                            active_doc,
                            default_page=selected_case.get("source_page") or 1,
                            lang=lang,
                            key_suffix=selected_case["record_key"],
                        )

                    # Source-data editing / completeness correction stays clearly anchored under the Left Case Viewer
                    need_val_open = (selected_case["status"] == "INCOMPLETE_DATA") or edit_source_data
                    with st.expander(
                        "แก้ไขข้อมูลเวชระเบียนต้นฉบับ (บันทึกใน user_corrections)"
                        if lang == "th"
                        else "Edit clinical source record (user_corrections)",
                        icon=":material/clinical_notes:",
                        expanded=need_val_open,
                    ):
                        v_act = render_validation_panel(selected_case, lang=lang)
                        if v_act in {"next_coding", "revalidated"}:
                            st.session_state["last_proc_msg"] = (
                                "บันทึกการแก้ไขข้อมูลและคำนวณรหัส ICD ใหม่เรียบร้อยแล้ว"
                                if lang == "th"
                                else "Saved corrections and recalculated ICD codes."
                            )
                            st.rerun()

                # RIGHT COLUMN: Coder Control Panel (THCC rules + Approve / Reject / Staff ICD Editor)
                with right_ctrl_col:
                    with st.container(border=True):
                        rc_1, rc_2 = st.columns([1.3, 1.2], vertical_alignment="center")
                        with rc_1:
                            st.subheader(
                                ":material/tune: Control Panel" if lang == "th" else ":material/tune: Control Panel",
                                anchor=False,
                            )
                        with rc_2:
                            with st.container(horizontal=True, horizontal_alignment="right"):
                                render_status_badge(selected_case["status"], lang)

                        act = render_coding_panel(selected_case, lang=lang)
                        if act == "approved":
                            st.session_state["last_proc_msg"] = (
                                f"อนุมัติรหัสของ {selected_case['case_id']} เรียบร้อยแล้ว"
                                if lang == "th"
                                else f"Approved {selected_case['case_id']}."
                            )
                            st.rerun()
                        elif act == "completed":
                            st.session_state["_target_coding_stage"] = "summary"
                            st.rerun()

    else:
        focused_case = (
            next((c for c in active_cases if c["record_key"] == st.session_state.get("active_record_key")), None)
            if st.session_state.get("view_mode") == "single"
            else None
        )

        act = render_summary_panel(active_cases, active_case=focused_case, lang=lang)
        if act == "completed":
            st.rerun()
        elif act == "back_coding":
            st.session_state["_target_coding_stage"] = "coding"
            st.rerun()
        elif act and act.startswith("next_case:"):
            next_rkey = act.split("next_case:", 1)[1]
            st.session_state.active_record_key = next_rkey
            st.session_state["_target_focus_record_key"] = next_rkey
            st.session_state["_target_coding_stage"] = "coding"
            st.rerun()
