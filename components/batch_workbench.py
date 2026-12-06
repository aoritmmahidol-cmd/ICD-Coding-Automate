"""Batch Workbench component: multi-row per case (1 row per diagnosis/procedure), no extra columns."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
import streamlit as st

from services.knowledge_indexer import lookup_code_entry
from services.skill_runner import (
    MAX_PRINCIPAL_CODES,
    MAX_PROCEDURE_CODES,
    MAX_SECONDARY_CODES,
    validate_code_cardinality,
)
from services.workflow_controller import batch_approve_cases, revalidate_case_with_corrections


def _effective_case(c: Dict[str, Any]) -> Dict[str, Any]:
    orig = c.get("original_extracted") or {}
    corr = c.get("user_corrections") or {}
    patient = dict(orig.get("patient") or {})
    patient.update(corr.get("patient") or {})
    clinical = dict(orig.get("clinical_data") or {})
    clinical.update(corr.get("clinical_data") or {})

    diagnoses: List[str] = []
    if clinical.get("principal_diagnosis"):
        diagnoses.append(str(clinical["principal_diagnosis"]).strip())
    for field in ("comorbidity", "complications", "other_diagnosis"):
        for item in clinical.get(field) or []:
            s = str(item).strip()
            if s and s not in diagnoses:
                diagnoses.append(s)

    procedures = [str(p).strip() for p in (clinical.get("procedure") or []) if str(p).strip()]
    return {
        "hn": corr.get("hn") if "hn" in corr else (orig.get("hn") or ""),
        "full_name": patient.get("full_name") or "",
        "principal_diagnosis": clinical.get("principal_diagnosis") or "",
        "diagnoses": diagnoses,
        "procedure": procedures,
    }


def _parse_code_list(raw: Any) -> List[str]:
    if raw is None:
        return []
    parts = [p.strip() for p in re.split(r"[,;\n]+", str(raw)) if p.strip()]
    seen: List[str] = []
    for p in parts:
        if p not in seen:
            seen.append(p)
    return seen


def _resolve_confirmed_entries(
    code_term_pairs: List[Tuple[str, str, str]],
    candidates: List[Dict[str, Any]],
    kind: str,
) -> List[Dict[str, Any]]:
    cand_map = {str(c.get("code", "")).lower(): c for c in candidates}
    sys_label = "ICD-10" if kind == "icd10" else "ICD-9"
    out: List[Dict[str, Any]] = []
    seen_codes = set()
    for code, term, role in code_term_pairs:
        c_low = code.lower()
        if c_low in seen_codes:
            continue
        seen_codes.add(c_low)
        if c_low in cand_map:
            item = cand_map[c_low]
            entry = {
                "code": item["code"],
                "description": item.get("description", ""),
                "documented_term": term or item.get("documented_term", ""),
                "reference": f"{item.get('reference_source', '')} (หน้า {item.get('reference_page', '-')})",
                "system": sys_label,
                "role": role,
            }
            out.append(entry)
        else:
            ref = lookup_code_entry(kind, code)
            if ref:
                out.append({
                    "code": ref["code"],
                    "description": ref["description"],
                    "documented_term": term or "Coder manual entry",
                    "reference": ref["reference"],
                    "system": sys_label,
                    "role": role,
                })
            else:
                out.append({
                    "code": code,
                    "description": "(Coder specified)",
                    "documented_term": term or "Coder manual entry",
                    "reference": "Manual review",
                    "system": sys_label,
                    "role": role,
                })
    return out


def _best_code_for_term(
    term: str,
    candidates: List[Dict[str, Any]],
    confirmed_list: List[Dict[str, Any]],
    has_confirmed: bool = False,
    kind: str = "icd10",
) -> Tuple[str, str]:
    """Return best matched code(s) and reference page label for one specific diagnosis or procedure term."""
    t_low = term.lower().strip()
    if has_confirmed:
        # Strict sync with Single-Case view: once approved/confirmed, show ONLY confirmed codes
        matched_conf: List[str] = []
        term_words = set(re.findall(r"[a-z0-9]+", t_low))
        for x in confirmed_list:
            doc_t = (x.get("documented_term") or "").strip()
            if doc_t.lower() in {"nan", "none", "null", ""}:
                doc_t = ""
            if doc_t and doc_t.lower() == t_low:
                matched_conf.append(x["code"])
            elif not doc_t:
                desc = (x.get("description") or "").lower()
                ref = lookup_code_entry(kind, x.get("code", ""))
                if ref:
                    desc = f"{desc} {ref['description'].lower()}"
                desc_words = set(re.findall(r"[a-z0-9]+", desc))
                if term_words & desc_words:
                    matched_conf.append(x["code"])
        if matched_conf:
            return ", ".join(matched_conf), "ยืนยันแล้ว"
        return "", ""

    matched_cands = [
        c
        for c in candidates
        if (c.get("documented_term") or "").lower().strip() == t_low and c.get("selected")
    ]
    if matched_cands:
        codes = ", ".join(c["code"] for c in matched_cands)
        pages = ", ".join(f"p.{c.get('reference_page')}" for c in matched_cands if c.get("reference_page"))
        return codes, pages
    return "", ""


def evaluate_batch_completion_readiness(
    edited_df: pd.DataFrame,
    case_lookup: Dict[str, Dict[str, Any]],
) -> Tuple[bool, str]:
    """Check whether ALL cases (grouped across multi-row items) are complete, checked, and coded."""
    if edited_df is None or edited_df.empty:
        return False, "ไม่มีรายการเคสให้ปิดงาน"

    grouped: Dict[str, List[pd.Series]] = {}
    for _, row in edited_df.iterrows():
        rkey = str(row.get("_rkey") or "")
        if rkey:
            grouped.setdefault(rkey, []).append(row)

    incomplete_cnt = 0
    unchecked_cnt = 0
    missing_code_cnt = 0
    cardinality_err_cnt = 0

    for rkey, rows_for_case in grouped.items():
        c_row = case_lookup.get(rkey, {})
        if c_row.get("status") == "INCOMPLETE_DATA":
            incomplete_cnt += 1
            continue

        is_checked = any(bool(r.get("อนุมัติ")) for r in rows_for_case)
        if not is_checked:
            unchecked_cnt += 1
            continue

        principal_c10: List[str] = []
        secondary_c10: List[str] = []
        all_c9: List[str] = []
        has_proc = False
        has_note = False
        for idx_r, r in enumerate(rows_for_case):
            is_primary = idx_r == 0
            codes10 = _parse_code_list(r.get("ICD-10"))
            if is_primary:
                principal_c10.extend(codes10)
            else:
                secondary_c10.extend(codes10)
            all_c9.extend(_parse_code_list(r.get("ICD-9")))
            if str(r.get("หัตถการ") or "").strip():
                has_proc = True
            if str(r.get("หมายเหตุ") or "").strip():
                has_note = True

        if len(principal_c10) != MAX_PRINCIPAL_CODES or len(secondary_c10) > MAX_SECONDARY_CODES or len(all_c9) > MAX_PROCEDURE_CODES:
            cardinality_err_cnt += 1
        elif has_proc and not all_c9 and not has_note:
            missing_code_cnt += 1

    reasons = []
    if incomplete_cnt > 0:
        reasons.append(f"ข้อมูลไม่สมบูรณ์ {incomplete_cnt} เคส")
    if unchecked_cnt > 0:
        reasons.append(f"ยังไม่ได้ติ๊กอนุมัติ {unchecked_cnt} เคส")
    if cardinality_err_cnt > 0:
        reasons.append(f"จำนวนรหัสไม่ตรงเกณฑ์ (Principal=1, Secondary≤12, Procedure≤20) {cardinality_err_cnt} เคส")
    if missing_code_cnt > 0:
        reasons.append(f"ยังขาดรหัส ICD-9 (หรือหมายเหตุ) {missing_code_cnt} เคส")

    if reasons:
        return False, " · ".join(reasons)
    return True, ""


def render_batch_validation_grid(cases: List[Dict[str, Any]], lang: str = "th") -> Optional[str]:
    """Render all cases in one editable validation table for batch correction & revalidation."""
    incomplete_count = sum(1 for c in cases if c.get("status") == "INCOMPLETE_DATA")
    if incomplete_count > 0:
        st.warning(
            f"พบ {incomplete_count} เคสที่มีข้อมูลไม่ครบถ้วน แก้ไขได้โดยตรงในตารางแล้วกดตรวจสอบซ้ำทีเดียว"
            if lang == "th"
            else f"{incomplete_count} case(s) have incomplete data. Edit below and batch revalidate.",
            title="ต้องแก้ไขข้อมูลบางเคส" if lang == "th" else "Incomplete cases found",
            icon=":material/warning:",
        )
    else:
        st.success(
            f"ผ่านเกณฑ์ความครบถ้วนครบทั้ง {len(cases)} เคส พร้อมไปขั้นตอนกำหนดรหัส"
            if lang == "th"
            else f"All {len(cases)} cases passed completeness validation.",
            title="ข้อมูลครบถ้วนทั้งหมด" if lang == "th" else "All cases validated",
            icon=":material/check_circle:",
        )

    rows = []
    for c in cases:
        eff = _effective_case(c)
        val = c.get("validation") or {}
        issues = (val.get("errors") or []) + (val.get("warnings") or [])
        rows.append({
            "_rkey": c["record_key"],
            "Case": c["case_id"],
            "สถานะ": c["status"],
            "HN": eff["hn"],
            "ชื่อ-นามสกุล": eff["full_name"],
            "Principal Diagnosis": eff["principal_diagnosis"],
            "Procedure (คั่นด้วย ;)": "; ".join(eff["procedure"]),
            "ปัญหาที่พบ": " | ".join(issues) if issues else "—",
        })

    df = pd.DataFrame(rows)
    edited_df = st.data_editor(
        df,
        key=f"batch_val_grid_{cases[0]['doc_id']}_{len(cases)}",
        width="stretch",
        hide_index=True,
        height=min(540, 90 + 36 * len(rows)),
        disabled=["_rkey", "Case", "สถานะ", "ปัญหาที่พบ"],
        column_config={"_rkey": None},
        alt="Batch validation editor table for all cases",
    )

    c1, c2 = st.columns(2)
    reval_clicked = c1.button(
        "บันทึกและตรวจสอบซ้ำทุกเคสที่แก้ไข" if lang == "th" else "Save and revalidate modified cases",
        icon=":material/refresh:",
        type="primary",
        width="stretch",
    )
    next_clicked = c2.button(
        "ถัดไป: กำหนดรหัสและอนุมัติรวม" if lang == "th" else "Next: Batch coding and approval",
        icon=":material/arrow_forward:",
        width="stretch",
    )

    if reval_clicked:
        changed = 0
        for idx, row in edited_df.iterrows():
            orig_row = rows[idx]
            if (
                str(row["HN"]).strip() != str(orig_row["HN"]).strip()
                or str(row["ชื่อ-นามสกุล"]).strip() != str(orig_row["ชื่อ-นามสกุล"]).strip()
                or str(row["Principal Diagnosis"]).strip() != str(orig_row["Principal Diagnosis"]).strip()
                or str(row["Procedure (คั่นด้วย ;)"]).strip() != str(orig_row["Procedure (คั่นด้วย ;)"]).strip()
            ):
                changed += 1
                procs = [p.strip() for p in str(row["Procedure (คั่นด้วย ;)"]).split(";") if p.strip()]
                revalidate_case_with_corrections(
                    orig_row["_rkey"],
                    {
                        "hn": str(row["HN"]).strip() or None,
                        "patient": {"full_name": str(row["ชื่อ-นามสกุล"]).strip() or None},
                        "clinical_data": {
                            "principal_diagnosis": str(row["Principal Diagnosis"]).strip() or None,
                            "procedure": procs,
                        },
                    },
                )
        if changed == 0:
            st.caption("ยังไม่มีแถวที่มีการแก้ไข" if lang == "th" else "No rows were modified.")
            return None
        return "revalidated"

    if next_clicked:
        return "next_coding"
    return None


def render_batch_coding_grid(cases: List[Dict[str, Any]], lang: str = "th") -> Optional[str]:
    """Render all cases expanding multiple diagnoses/procedures onto separate rows grouped by Case."""
    doc_id = cases[0]["doc_id"]
    select_mode_key = f"batch_select_mode_{doc_id}"
    if select_mode_key not in st.session_state:
        st.session_state[select_mode_key] = "ready"

    incomplete_cnt = sum(1 for c in cases if c.get("status") == "INCOMPLETE_DATA")
    manual_cnt = sum(1 for c in cases if c.get("status") == "MANUAL_REVIEW_REQUIRED")
    pending_cnt = sum(1 for c in cases if c.get("status") == "PENDING_APPROVAL")
    approved_only_cnt = sum(1 for c in cases if c.get("status") == "APPROVED")
    completed_cnt = sum(1 for c in cases if c.get("status") == "COMPLETED")

    with st.container(horizontal=True, vertical_alignment="center"):
        st.badge(f"พร้อมอนุมัติ (AI เติมรหัสแล้ว) {pending_cnt}", icon=":material/pending_actions:", color="blue")
        st.badge(f"รอเจ้าหน้าที่ใส่รหัส {manual_cnt}", icon=":material/person_search:", color="orange")
        if incomplete_cnt:
            st.badge(f"ข้อมูลไม่สมบูรณ์ {incomplete_cnt}", icon=":material/error:", color="red")
        st.badge(f"อนุมัติแล้ว {approved_only_cnt}", icon=":material/check_circle:", color="green")
        st.badge(f"เสร็จสมบูรณ์ {completed_cnt}", icon=":material/task_alt:", color="green")
        st.caption(
            "แสดงผลรวมทั้ง 3 กลุ่มในตารางเดียว · เกณฑ์: Principal = 1 · Secondary = 0–12 · Procedure = 0–20"
            if lang == "th"
            else "Unified triage & coding table · Rules: Principal = 1 · Secondary = 0–12 · Procedure = 0–20."
        )

    q1, q2, q3 = st.columns(3)
    if q1.button("เลือกเคสที่พร้อมทั้งหมด" if lang == "th" else "Select all ready", icon=":material/check_box:", width="stretch"):
        st.session_state[select_mode_key] = "ready"
        st.rerun()
    if q2.button("เลือกทุกเคสที่ผ่านตรวจ" if lang == "th" else "Select all validated", icon=":material/done_all:", width="stretch"):
        st.session_state[select_mode_key] = "all_validated"
        st.rerun()
    if q3.button("ล้างการเลือก" if lang == "th" else "Clear selection", icon=":material/check_box_outline_blank:", width="stretch"):
        st.session_state[select_mode_key] = "none"
        st.rerun()

    sel_mode = st.session_state[select_mode_key]
    rows: List[Dict[str, Any]] = []
    case_lookup: Dict[str, Dict[str, Any]] = {}

    for c in cases:
        case_lookup[c["record_key"]] = c
        eff = _effective_case(c)
        coding = c.get("coding") or {}
        conf = c.get("confirmed_codes") or {}
        status = c.get("status")

        c10_cands = coding.get("icd10_candidates") or []
        c9_cands = coding.get("icd9_candidates") or []
        has_confirmed = bool(conf)
        conf10 = conf.get("icd10") or []
        conf9 = conf.get("icd9") or []

        dx_list = eff["diagnoses"] or [""]
        proc_list = eff["procedure"] or [""]
        num_rows = max(len(dx_list), len(proc_list), 1)

        if sel_mode == "none":
            checked = False
        elif sel_mode == "all_validated":
            checked = status in {"PENDING_APPROVAL", "MANUAL_REVIEW_REQUIRED", "APPROVED", "COMPLETED"}
        else:
            checked = status in {"PENDING_APPROVAL", "APPROVED", "COMPLETED"}

        used_c10_codes = set()
        used_c9_codes = set()

        val_obj = c.get("validation") or {}
        errs = val_obj.get("errors") or []
        warns = val_obj.get("warnings") or []
        if status == "INCOMPLETE_DATA":
            triage_note = f"❌ ข้อมูลไม่สมบูรณ์: {', '.join(errs) or 'กรุณากรอก HN / Principal Diagnosis'}"
        elif status == "MANUAL_REVIEW_REQUIRED":
            reason = coding.get("manual_review_reason") or "กรุณาตรวจสอบและใส่รหัสเพิ่มเติม"
            triage_note = f"⚠ รอเจ้าหน้าที่: {reason}"
        elif status == "PENDING_APPROVAL":
            triage_note = "✓ ครบถ้วน · AI เติมรหัสแล้ว" + (f" (เตือน: {'; '.join(warns)})" if warns else "")
        elif status == "APPROVED":
            triage_note = "✓ อนุมัติรหัสแล้ว"
        elif status == "COMPLETED":
            triage_note = "✓ เสร็จสมบูรณ์"
        else:
            triage_note = ""

        for r_idx in range(num_rows):
            dx_term = dx_list[r_idx] if r_idx < len(dx_list) else ""
            proc_term = proc_list[r_idx] if r_idx < len(proc_list) else ""

            c10_code, c10_ref = _best_code_for_term(dx_term, c10_cands, conf10, has_confirmed=has_confirmed, kind="icd10") if dx_term else ("", "")
            c9_code, c9_ref = _best_code_for_term(proc_term, c9_cands, conf9, has_confirmed=has_confirmed, kind="icd9") if proc_term else ("", "")

            for x in _parse_code_list(c10_code):
                used_c10_codes.add(x.lower())
            for x in _parse_code_list(c9_code):
                used_c9_codes.add(x.lower())

            # On row 0, include any remaining confirmed codes (e.g., manual additions)
            if r_idx == 0 and conf10:
                extra10 = [x["code"] for x in conf10 if x["code"].lower() not in used_c10_codes]
                if extra10:
                    c10_code = ", ".join(([c10_code] if c10_code else []) + extra10)
            if r_idx == 0 and conf9:
                extra9 = [x["code"] for x in conf9 if x["code"].lower() not in used_c9_codes]
                if extra9:
                    c9_code = ", ".join(([c9_code] if c9_code else []) + extra9)

            refs = [r for r in (f"ICD10 {c10_ref}" if c10_ref and c10_ref != "ยืนยันแล้ว" else "", f"ICD9 {c9_ref}" if c9_ref and c9_ref != "ยืนยันแล้ว" else "") if r]

            rows.append({
                "_rkey": c["record_key"],
                "อนุมัติ": checked if r_idx == 0 else False,
                "Case": c["case_id"],
                "ICD-10": c10_code,
                "คำวินิจฉัย": dx_term,
                "ICD-9": c9_code,
                "หัตถการ": proc_term,
                "สถานะ": status,
                "ผลการตรวจ / ปัญหาที่พบ": triage_note,
                "HN": eff["hn"],
                "อ้างอิง": ", ".join(refs) or "—",
                "หมายเหตุ": conf.get("reviewer_note", "") if r_idx == 0 else "",
            })

    display_order = [
        "อนุมัติ",
        "Case",
        "ICD-10",
        "คำวินิจฉัย",
        "ICD-9",
        "หัตถการ",
        "สถานะ",
        "ผลการตรวจ / ปัญหาที่พบ",
        "HN",
        "อ้างอิง",
        "หมายเหตุ",
    ]

    df = pd.DataFrame(rows)
    edited_df = st.data_editor(
        df,
        key=f"batch_code_grid_{doc_id}_{sel_mode}_{len(cases)}_{len(rows)}",
        width="stretch",
        hide_index=True,
        height=min(580, 95 + 36 * len(rows)),
        column_order=display_order,
        disabled=["_rkey", "Case", "คำวินิจฉัย", "หัตถการ", "สถานะ", "ผลการตรวจ / ปัญหาที่พบ", "HN", "อ้างอิง"],
        column_config={
            "_rkey": None,
            "อนุมัติ": st.column_config.CheckboxColumn("อนุมัติ", default=False),
        },
        alt="Batch ICD coding and approval editor table",
    )

    can_complete_all, lock_reason = evaluate_batch_completion_readiness(edited_df, case_lookup)

    b1, b2 = st.columns(2)
    approve_all_clicked = b1.button(
        "อนุมัติเคสที่เลือก" if lang == "th" else "Approve selected cases",
        icon=":material/check_circle:",
        type="primary",
        width="stretch",
    )
    complete_all_clicked = b2.button(
        "อนุมัติและปิดงานทั้งหมด" if lang == "th" else "Approve and complete all",
        icon=":material/task_alt:",
        disabled=not can_complete_all,
        help=(
            f"ล็อกไว้จนกว่าทุกเคสจะครบถ้วนและมีรหัส: {lock_reason}"
            if (not can_complete_all and lang == "th")
            else ("ทุกเคสพร้อมปิดงานแล้ว" if lang == "th" else "All cases ready to complete")
        ),
        width="stretch",
    )

    if not can_complete_all:
        st.caption(
            f"🔒 ปุ่ม 'อนุมัติและปิดงานทั้งหมด' ล็อกไว้ชั่วคราว ({lock_reason}) — สามารถกด 'อนุมัติเคสที่เลือก' เพื่อบันทึกเคสที่พร้อมก่อนได้"
            if lang == "th"
            else f"🔒 'Approve and complete all' is locked ({lock_reason}). You can still approve ready selected cases."
        )

    if approve_all_clicked or complete_all_clicked:
        grouped_rows: Dict[str, List[pd.Series]] = {}
        for _, row in edited_df.iterrows():
            rkey = str(row.get("_rkey") or "")
            if rkey:
                grouped_rows.setdefault(rkey, []).append(row)

        approvals: List[Dict[str, Any]] = []
        validation_errors: List[str] = []
        for rkey, r_list in grouped_rows.items():
            if not any(bool(r.get("อนุมัติ")) for r in r_list):
                continue
            c_row = case_lookup[rkey]
            if c_row.get("status") == "INCOMPLETE_DATA":
                continue
            coding = c_row.get("coding") or {}
            eff = _effective_case(c_row)
            c10_pairs: List[Tuple[str, str, str]] = []
            c9_pairs: List[Tuple[str, str, str]] = []
            notes: List[str] = []
            for idx_r, r in enumerate(r_list):
                is_primary = idx_r == 0
                role_10 = "principal_diagnosis" if is_primary else "secondary_diagnosis"
                dx_t = str(r.get("คำวินิจฉัย") or "").strip() or (eff["principal_diagnosis"] if is_primary else "")
                pr_t = str(r.get("หัตถการ") or "").strip()
                for code in _parse_code_list(r.get("ICD-10")):
                    c10_pairs.append((code, dx_t, role_10))
                for code in _parse_code_list(r.get("ICD-9")):
                    c9_pairs.append((code, pr_t, "procedure"))
                note_s = str(r.get("หมายเหตุ") or "").strip()
                if note_s and note_s not in notes:
                    notes.append(note_s)

            resolved10 = _resolve_confirmed_entries(c10_pairs, coding.get("icd10_candidates") or [], "icd10")
            resolved9 = _resolve_confirmed_entries(c9_pairs, coding.get("icd9_candidates") or [], "icd9")
            ok_card, card_errs, _ = validate_code_cardinality(resolved10, resolved9)
            if not ok_card:
                validation_errors.append(f"**{c_row['case_id']}**: {'; '.join(card_errs)}")
                continue

            approvals.append({
                "record_key": rkey,
                "confirmed_icd10": resolved10,
                "confirmed_icd9": resolved9,
                "reviewer_note": "; ".join(notes),
            })

        if validation_errors:
            st.error(
                "\n".join(f"• {e}" for e in validation_errors),
                title="ไม่สามารถอนุมัติได้ — จำนวนรหัสไม่ตรงตามเกณฑ์" if lang == "th" else "Code cardinality rule violation",
                icon=":material/error:",
            )
            return None

        if not approvals:
            st.warning(
                "กรุณาติ๊กเลือกอย่างน้อย 1 เคสที่ผ่านการตรวจสอบข้อมูลแล้ว" if lang == "th" else "Select at least 1 validated case.",
                icon=":material/warning:",
            )
            return None

        batch_approve_cases(approvals, finalize_completed=complete_all_clicked)
        st.session_state[f"batch_done_count_{doc_id}"] = len(approvals)
        return "completed" if complete_all_clicked else "approved"

    return None
