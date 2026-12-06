"""Validation panel component for Data Validation & Verified Corrections."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import streamlit as st

from services.workflow_controller import revalidate_case_with_corrections


def _effective_fields(case_row: Dict[str, Any]) -> Dict[str, Any]:
    orig = case_row.get("original_extracted") or {}
    corr = case_row.get("user_corrections") or {}
    patient = dict(orig.get("patient") or {})
    patient.update(corr.get("patient") or {})
    clinical = dict(orig.get("clinical_data") or {})
    clinical.update(corr.get("clinical_data") or {})
    return {
        "hn": corr.get("hn") if "hn" in corr else orig.get("hn"),
        "patient": patient,
        "clinical_data": clinical,
        "coder_additional_conditions": corr.get("coder_additional_conditions") or "",
    }


def render_validation_panel(case_row: Dict[str, Any], lang: str = "th") -> Optional[str]:
    """Render completeness alerts, original vs corrected fields, and Revalidate action."""
    validation = case_row.get("validation") or {}
    v_status = validation.get("status", "UNKNOWN")
    errors: List[str] = validation.get("errors") or []
    warnings: List[str] = validation.get("warnings") or []

    if v_status == "FAIL":
        st.error(
            "\n".join(f"• {e}" for e in errors) or ("พบข้อผิดพลาดที่ต้องแก้ไข" if lang == "th" else "Validation errors found."),
            title=f"ไม่ผ่านเกณฑ์ความครบถ้วน ({len(errors)} รายการ)" if lang == "th" else f"Validation failed ({len(errors)} error(s))",
            icon=":material/error:",
        )
    elif v_status == "PASS_WITH_WARNINGS":
        st.warning(
            "\n".join(f"• {w}" for w in warnings),
            title=f"ผ่านเกณฑ์แบบมีคำเตือน ({len(warnings)} ข้อสังเกต)" if lang == "th" else f"Passed with {len(warnings)} warning(s)",
            icon=":material/warning:",
        )
    elif v_status == "PASS":
        st.success(
            "ข้อมูลบังคับ (HN และ Principal Diagnosis) ครบถ้วนพร้อมส่งต่อ" if lang == "th" else "All required fields (HN and Principal Diagnosis) are present.",
            title="ผ่านเกณฑ์ความครบถ้วน (PASS)" if lang == "th" else "Validation passed (PASS)",
            icon=":material/check_circle:",
        )

    eff = _effective_fields(case_row)
    orig = case_row.get("original_extracted") or {}

    with st.expander(
        "ดูข้อมูลต้นฉบับที่ AI สกัดได้ (ไม่ถูกเขียนทับ)" if lang == "th" else "View original extracted data (preserved)",
        icon=":material/history:",
        expanded=False,
    ):
        st.json({
            "hn": orig.get("hn"),
            "patient": orig.get("patient"),
            "clinical_data": orig.get("clinical_data"),
        })

    st.subheader(
        "ตรวจสอบและแก้ไขข้อมูลที่ยืนยันแล้ว" if lang == "th" else "Review and verified corrections",
        anchor=False,
    )

    rkey = case_row["record_key"]
    with st.form(key=f"val_form_{rkey}"):
        c1, c2 = st.columns(2)
        with c1:
            hn_val = st.text_input("HN *", value=eff["hn"] or "", placeholder="เช่น 67-010482")
            name_val = st.text_input("ชื่อ-นามสกุล" if lang == "th" else "Patient name", value=eff["patient"].get("full_name") or "")
        with c2:
            gender_val = st.text_input("เพศ" if lang == "th" else "Gender", value=eff["patient"].get("gender") or "")
            age_raw = eff["patient"].get("age_years")
            age_val = st.number_input(
                "อายุ (ปี)" if lang == "th" else "Age (years)",
                min_value=0,
                max_value=130,
                value=int(age_raw) if isinstance(age_raw, (int, float)) else 0,
            )

        pdx_val = st.text_area(
            "Principal Diagnosis *" if lang == "th" else "Principal diagnosis *",
            value=eff["clinical_data"].get("principal_diagnosis") or "",
            height=72,
        )

        col_a, col_b = st.columns(2)
        with col_a:
            comorb_val = st.text_area(
                "Comorbidity (1 รายการต่อบรรทัด)" if lang == "th" else "Comorbidity (one per line)",
                value="\n".join(eff["clinical_data"].get("comorbidity") or []),
                height=78,
            )
            other_val = st.text_area(
                "Other Diagnosis (1 รายการต่อบรรทัด)" if lang == "th" else "Other diagnosis (one per line)",
                value="\n".join(eff["clinical_data"].get("other_diagnosis") or []),
                height=86,
            )
        with col_b:
            comp_val = st.text_area(
                "Complications (1 รายการต่อบรรทัด)" if lang == "th" else "Complications (one per line)",
                value="\n".join(eff["clinical_data"].get("complications") or []),
                height=78,
            )
            proc_val = st.text_area(
                "Procedure (1 รายการต่อบรรทัด)" if lang == "th" else "Procedure (one per line)",
                value="\n".join(eff["clinical_data"].get("procedure") or []),
                height=86,
            )

        cond_val = st.text_input(
            "เงื่อนไขเพิ่มเติมจาก Coder" if lang == "th" else "Coder additional conditions",
            value=eff["coder_additional_conditions"],
        )

        submitted = st.form_submit_button(
            "ตรวจสอบซ้ำ (Revalidate)" if lang == "th" else "Revalidate",
            icon=":material/refresh:",
            type="primary",
            width="stretch",
        )

    if submitted:
        def _lines(txt: str) -> List[str]:
            return [ln.strip() for ln in txt.splitlines() if ln.strip()]

        corrections = {
            "hn": hn_val.strip() or None,
            "patient": {
                "full_name": name_val.strip() or None,
                "gender": gender_val.strip() or None,
                "age_years": int(age_val) if age_val > 0 else None,
            },
            "clinical_data": {
                "principal_diagnosis": pdx_val.strip() or None,
                "comorbidity": _lines(comorb_val),
                "complications": _lines(comp_val),
                "other_diagnosis": _lines(other_val),
                "procedure": _lines(proc_val),
            },
            "coder_additional_conditions": cond_val.strip() or None,
        }
        updated = revalidate_case_with_corrections(rkey, corrections)
        if updated.get("status") == "INCOMPLETE_DATA":
            st.warning(
                "ยังมีฟิลด์บังคับไม่ครบถ้วน กรุณาตรวจสอบอีกครั้ง" if lang == "th" else "Required fields are still missing.",
                icon=":material/warning:",
            )
            return "revalidated"
        return "next_coding"

    if v_status in {"PASS", "PASS_WITH_WARNINGS"}:
        if st.button(
            "ถัดไป: ไปกำหนดรหัส ICD" if lang == "th" else "Next: ICD coding review",
            icon=":material/arrow_forward:",
            type="primary",
            width="stretch",
            key=f"btn_next_coding_{rkey}",
        ):
            return "next_coding"

    return None
