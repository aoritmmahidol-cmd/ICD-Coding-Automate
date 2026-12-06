"""Control Panel component: THCC cardinality rules, Approve controls, and staff ICD editing."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import pandas as pd
import streamlit as st

from services.knowledge_indexer import lookup_code_entry, search_icd10, search_icd9
from services.skill_runner import (
    MAX_PRINCIPAL_CODES,
    MAX_PROCEDURE_CODES,
    MAX_SECONDARY_CODES,
    validate_code_cardinality,
)
from services.workflow_controller import approve_case_codes


def _clean_cell(val: Any) -> str:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return ""
    s = str(val).strip()
    return "" if s.lower() == "nan" else s


def format_coding_results(coding_json: dict) -> dict:
    icd10 = coding_json.get("coding", {}).get("icd10", [])
    icd9 = coding_json.get("coding", {}).get("icd9", [])
    return {"icd10": icd10, "icd9": icd9}


def _effective_clinical(case_row: Dict[str, Any]) -> Dict[str, Any]:
    orig = case_row.get("original_extracted") or {}
    corr = case_row.get("user_corrections") or {}
    clinical = dict(orig.get("clinical_data") or {})
    clinical.update(corr.get("clinical_data") or {})
    return clinical


def _candidates_to_df(
    candidates: List[Dict[str, Any]],
    confirmed_items: Optional[List[Dict[str, Any]]] = None,
    extra_manual_items: Optional[List[Dict[str, Any]]] = None,
    code_col_label: str = "รหัส",
    term_col_label: str = "ข้อความในเวชระเบียน",
) -> pd.DataFrame:
    confirmed_map = {
        str(x.get("code", "")).strip().lower(): x
        for x in (confirmed_items or [])
        if str(x.get("code", "")).strip()
    }
    has_confirmed = bool(confirmed_items is not None and len(confirmed_items) > 0)

    rows = []
    seen_codes = set()
    for c in candidates:
        code = str(c.get("code", "")).strip()
        c_low = code.lower()
        seen_codes.add(c_low)
        selected = (c_low in confirmed_map) if has_confirmed else bool(c.get("selected", False))
        rows.append({
            "เลือก": selected,
            code_col_label: code,
            term_col_label: c.get("documented_term", ""),
            "คำอธิบาย (Description)": c.get("description", ""),
            "ประเภทฟิลด์": c.get("source_field", ""),
            "เอกสารอ้างอิง": f"{c.get('reference_source', '')} (หน้า {c.get('reference_page', '-')})",
            "ความเชื่อมั่น": round(float(c.get("confidence", 0.0)), 2),
        })

    # Include any codes confirmed earlier or added manually by staff
    kind = "icd10" if code_col_label == "ICD-10" else "icd9"
    for item in [*(confirmed_map.values()), *(extra_manual_items or [])]:
        code = _clean_cell(item.get("code"))
        c_low = code.lower()
        if not code or c_low in seen_codes:
            continue
        seen_codes.add(c_low)
        doc_term = _clean_cell(item.get("documented_term")) or "Coder manual entry"
        desc = _clean_cell(item.get("description"))
        ref_txt = _clean_cell(item.get("reference"))
        role_txt = _clean_cell(item.get("role")) or (
            "procedure" if kind == "icd9" else "secondary_diagnosis"
        )
        ref_lookup = lookup_code_entry(kind, code)
        if ref_lookup:
            if not desc or desc.lower().startswith("advance"):
                desc = ref_lookup["description"]
            if not ref_txt:
                ref_txt = ref_lookup["reference"]
        rows.append({
            "เลือก": True,
            code_col_label: code,
            term_col_label: doc_term,
            "คำอธิบาย (Description)": desc,
            "ประเภทฟิลด์": role_txt,
            "เอกสารอ้างอิง": ref_txt or "Coder confirmed",
            "ความเชื่อมั่น": 1.0,
        })

    if not rows:
        return pd.DataFrame(
            columns=["เลือก", code_col_label, term_col_label, "คำอธิบาย (Description)", "ประเภทฟิลด์", "เอกสารอ้างอิง", "ความเชื่อมั่น"]
        )
    return pd.DataFrame(rows)


def _render_rule_row(label: str, count_text: str, ok: bool, color_ok: str = "blue") -> None:
    """Render a compact pill-style THCC cardinality row matching the Control Panel design."""
    with st.container(
        border=True,
        horizontal=True,
        horizontal_alignment="distribute",
        vertical_alignment="center",
    ):
        st.markdown(f"**{label}**")
        st.badge(
            count_text,
            icon=":material/check_circle:" if ok else ":material/error:",
            color=color_ok if ok else "red",  # type: ignore[arg-type]
        )


def render_coding_panel(case_row: Dict[str, Any], lang: str = "th") -> Optional[str]:
    """Render right-side Control Panel: THCC counts, Approve controls, and staff ICD editor."""
    coding = case_row.get("coding")
    status = case_row.get("status")
    rkey = case_row["record_key"]
    conf = case_row.get("confirmed_codes") or {}
    orig = case_row.get("original_extracted") or {}
    corr = case_row.get("user_corrections") or {}

    if not coding:
        st.info(
            "เคสนี้ต้องผ่านการตรวจสอบข้อมูลครบถ้วนก่อนจึงจะกำหนดรหัสได้ (กรุณาแก้ไข HN / Principal Diagnosis ทางด้านซ้ายแล้วกดตรวจสอบซ้ำ)"
            if lang == "th"
            else "Case must pass completeness validation before coding.",
            title="ยังไม่มีผลลัพธ์การกำหนดรหัส" if lang == "th" else "No coding results yet",
            icon=":material/info:",
        )
        return None

    if status == "MANUAL_REVIEW_REQUIRED" or coding.get("manual_review_required"):
        st.warning(
            coding.get("manual_review_reason") or "กรุณาตรวจสอบและแก้ไขหรือเพิ่มรหัส ICD ด้วยตนเองด้านล่าง",
            title="ต้องให้ Coder ตรวจสอบเพิ่มเติมด้วยตนเอง" if lang == "th" else "Manual review required",
            icon=":material/person_search:",
        )

    # Reserved top slots so THCC rule pills & Approve actions appear at the TOP
    # of the Control Panel while reading LIVE selections from the editors below.
    rule_slot = st.container()
    action_slot = st.container()

    c10_list = coding.get("icd10_candidates") or []
    c9_list = coding.get("icd9_candidates") or []
    manual_10_key = f"manual_added_10_{rkey}"
    manual_9_key = f"manual_added_9_{rkey}"
    ed_ver_key = f"editor_ver_{rkey}"
    ed_ver = st.session_state.get(ed_ver_key, 0)

    # Collapsible/Expandable Staff ICD Editor Section
    need_edit_open = status in {"MANUAL_REVIEW_REQUIRED", "PENDING_APPROVAL"}
    with st.expander(
        "แก้ไข / กำหนดรหัส ICD-10 และ ICD-9 โดยเจ้าหน้าที่" if lang == "th" else "Staff ICD-10 & ICD-9 editor",
        icon=":material/edit_note:",
        expanded=need_edit_open,
    ):
        # Reference search with one-click insert into table
        st.caption(
            "ค้นหารหัสจากฐานความรู้มาตรฐาน (V1.pdf / icd-9.pdf) เพื่อเพิ่มเข้าตาราง หรือแก้ไข/ติ๊กเลือกในตารางด้านล่างโดยตรง"
            if lang == "th"
            else "Search reference PDFs to add codes or edit directly in the tables below."
        )
        ref_sys = st.segmented_control(
            "ระบบรหัส" if lang == "th" else "Code system",
            options=["ICD-10", "ICD-9"],
            default="ICD-10",
            required=True,
            width="stretch",
            key=f"ref_sys_{rkey}",
        )
        ref_query = st.text_input(
            "ค้นหารหัสหรือคำวินิจฉัย (เช่น L60.0, Ingrowing nail, Radiotherapy)"
            if lang == "th"
            else "Search reference code or term",
            key=f"ref_q_{rkey}",
        )

        if ref_query:
            hits = (
                search_icd10(ref_query, top_k=5, min_score=0.20)
                if ref_sys == "ICD-10"
                else search_icd9(ref_query, top_k=5, min_score=0.20)
            )
            if hits:
                for idx, h in enumerate(hits):
                    h_l, h_r = st.columns([3.2, 1.1], vertical_alignment="center")
                    with h_l:
                        st.markdown(
                            f"- **`{h['code']}`** — {h['description']}  \n"
                            f"  `{h['reference_source']}` หน้า {h['reference_page']} ({h['confidence']:.0%})"
                        )
                    with h_r:
                        if st.button(
                            "+ เพิ่มรหัส",
                            key=f"add_hit_{rkey}_{ref_sys}_{idx}_{h['code']}",
                            width="stretch",
                        ):
                            target_list_key = manual_10_key if ref_sys == "ICD-10" else manual_9_key
                            cur = list(st.session_state.get(target_list_key, []))
                            role_guess = "procedure" if ref_sys == "ICD-9" else "principal_diagnosis"
                            if ref_sys == "ICD-10" and any(x.get("selected") for x in c10_list):
                                role_guess = "secondary_diagnosis"
                            cur.append({
                                "code": h["code"],
                                "description": h["description"],
                                "documented_term": ref_query.strip(),
                                "reference": f"{h['reference_source']} (หน้า {h['reference_page']})",
                                "role": role_guess,
                            })
                            st.session_state[target_list_key] = cur
                            st.session_state[ed_ver_key] = ed_ver + 1
                            st.rerun()
            else:
                st.caption("ไม่พบรหัสที่ตรงคำค้นในฐานความรู้" if lang == "th" else "No matching reference codes found.")

        st.markdown("**ตารางรหัสโรค (ICD-10)**" if lang == "th" else "**ICD-10 codes**")
        df10 = _candidates_to_df(
            c10_list,
            confirmed_items=conf.get("icd10") if (conf and not conf.get("rejected")) else None,
            extra_manual_items=st.session_state.get(manual_10_key, []),
            code_col_label="ICD-10",
            term_col_label="คำวินิจฉัย",
        )
        edited10 = st.data_editor(
            df10,
            key=f"editor_icd10_{rkey}_{status}_{ed_ver}",
            num_rows="dynamic",
            width="stretch",
            hide_index=True,
            alt="ICD-10 candidate codes table",
            column_config={
                "เลือก": st.column_config.CheckboxColumn("เลือก", default=True, width="small"),
                "ICD-10": st.column_config.TextColumn("ICD-10", width="small"),
                "ประเภทฟิลด์": st.column_config.SelectboxColumn(
                    "บทบาท",
                    options=[
                        "principal_diagnosis",
                        "comorbidity",
                        "complications",
                        "other_diagnosis",
                        "external_cause",
                        "counselling_or_factor",
                        "secondary_diagnosis",
                    ],
                    default="secondary_diagnosis",
                ),
                "ความเชื่อมั่น": st.column_config.ProgressColumn("ความเชื่อมั่น", min_value=0.0, max_value=1.0, format="%.2f"),
            },
        )

        st.markdown("**ตารางรหัสหัตถการ (ICD-9)**" if lang == "th" else "**ICD-9 procedures**")
        df9 = _candidates_to_df(
            c9_list,
            confirmed_items=conf.get("icd9") if (conf and not conf.get("rejected")) else None,
            extra_manual_items=st.session_state.get(manual_9_key, []),
            code_col_label="ICD-9",
            term_col_label="หัตถการ",
        )
        edited9 = st.data_editor(
            df9,
            key=f"editor_icd9_{rkey}_{status}_{ed_ver}",
            num_rows="dynamic",
            width="stretch",
            hide_index=True,
            alt="ICD-9 candidate codes table",
            column_config={
                "เลือก": st.column_config.CheckboxColumn("เลือก", default=True, width="small"),
                "ICD-9": st.column_config.TextColumn("ICD-9", width="small"),
                "ความเชื่อมั่น": st.column_config.ProgressColumn("ความเชื่อมั่น", min_value=0.0, max_value=1.0, format="%.2f"),
            },
        )

    # Expandable Clinical Evidence & Audit Guidelines
    clinical = _effective_clinical(case_row)
    analysis = case_row.get("analysis") or {}
    guideline_hints = coding.get("guideline_hints") or []
    all_cands = c10_list + c9_list

    with st.expander(
        f"หลักฐานจากเอกสารอ้างอิง & แนวทาง สปสช. ปี 2562 ({len(all_cands) + len(guideline_hints)} รายการ)"
        if lang == "th"
        else f"Evidence & audit guidelines ({len(all_cands) + len(guideline_hints)})",
        icon=":material/menu_book:",
    ):
        if analysis:
            sec = analysis.get("secondary_classification") or {}
            st.caption(
                f"หมวดหมู่: **{analysis.get('clinical_category', '—')}** · "
                f"โรคหลักที่วิเคราะห์: `{analysis.get('core_condition') or analysis.get('confirmed_principal')}`"
            )
            for rule in analysis.get("coding_rules_applied") or []:
                st.markdown(f"- {rule}")
            if sec.get("counselling_or_factors"):
                st.markdown(f"- **ปัจจัย/คัดกรอง/ติดตามผล:** {', '.join(sec['counselling_or_factors'])}")
        for idx, item in enumerate(all_cands[:10], start=1):
            st.markdown(
                f"{idx}. **`{item['code']}`** ({item['system']}) — {item['description']}  \n"
                f"   อ้างอิง `{item['reference_source']}` หน้า **{item['reference_page']}** | `{item['evidence_snippet'][:160]}`"
            )
        for idx, g in enumerate(guideline_hints, start=1):
            codes_txt = ", ".join((g.get("icd10_codes") or []) + (g.get("icd9_codes") or [])) or "—"
            st.markdown(
                f"• **{g['title']}** (`{g['source']}` หน้า **{g['page']}**) · รหัส: `{codes_txt}`  \n"
                f"  > {g['excerpt'][:220]}"
            )

    # Transparency & Audit Trail (bottom Control Panel card matching screenshot)
    with st.expander(
        "ความโปร่งใสของข้อมูล: เปรียบเทียบ original_extracted vs user_corrections"
        if lang == "th"
        else "Data transparency: original_extracted vs user_corrections",
        icon=":material/verified_user:",
    ):
        st.caption(
            "ระบบแยกจัดเก็บข้อมูลต้นฉบับที่ AI สกัดได้ (`original_extracted`) ออกจากข้อมูลที่เจ้าหน้าที่แก้ไข (`user_corrections`) และผลยืนยัน (`confirmed_codes`) ในฐานข้อมูล SQLite เพื่อตรวจสอบย้อนหลังได้ 100%"
            if lang == "th"
            else "SQLite stores original_extracted, user_corrections, and confirmed_codes separately."
        )
        t_l, t_r = st.columns(2)
        with t_l:
            st.markdown("**`original_extracted` (AI ต้นฉบับ)**")
            st.json({
                "hn": orig.get("hn"),
                "patient": orig.get("patient"),
                "clinical_data": orig.get("clinical_data"),
            })
        with t_r:
            st.markdown("**`user_corrections` (เจ้าหน้าที่แก้ไข)**")
            st.json(corr if corr else {"status": "ยังไม่มีการแก้ไขข้อมูลเวชระเบียนต้นฉบับ"})

    def _extract_selected(
        df: pd.DataFrame,
        system_name: str,
        code_col: str,
        term_col: str,
    ) -> List[Dict[str, Any]]:
        chosen: List[Dict[str, Any]] = []
        if df is None or df.empty:
            return chosen
        kind = "icd10" if system_name == "ICD-10" else "icd9"
        for _, row in df.iterrows():
            code_val = _clean_cell(row.get(code_col))
            if bool(row.get("เลือก")) and code_val:
                desc_val = _clean_cell(row.get("คำอธิบาย (Description)"))
                term_val = _clean_cell(row.get(term_col))
                ref_val = _clean_cell(row.get("เอกสารอ้างอิง"))
                role_val = _clean_cell(row.get("ประเภทฟิลด์")) or (
                    "procedure" if kind == "icd9" else "secondary_diagnosis"
                )
                if not desc_val or not ref_val:
                    ref_lookup = lookup_code_entry(kind, code_val)
                    if ref_lookup:
                        desc_val = desc_val or ref_lookup["description"]
                        ref_val = ref_val or ref_lookup["reference"]
                chosen.append({
                    "code": code_val,
                    "description": desc_val,
                    "documented_term": term_val,
                    "reference": ref_val,
                    "system": system_name,
                    "role": role_val,
                })
        return chosen

    preview10 = _extract_selected(edited10, "ICD-10", "ICD-10", "คำวินิจฉัย")
    preview9 = _extract_selected(edited9, "ICD-9", "ICD-9", "หัตถการ")
    ok_card, card_errs, counts = validate_code_cardinality(preview10, preview9)

    # Populate TOP THCC Rule Cards
    with rule_slot:
        _render_rule_row(
            "รหัสโรคหลัก (Principal Diagnosis):" if lang == "th" else "Principal Diagnosis:",
            f"{counts['principal']}/{MAX_PRINCIPAL_CODES}",
            ok=(counts["principal"] == MAX_PRINCIPAL_CODES),
            color_ok="green",
        )
        _render_rule_row(
            "รหัสโรคร่วม (Secondary Diagnosis):" if lang == "th" else "Secondary Diagnosis:",
            f"{counts['secondary']}/{MAX_SECONDARY_CODES}",
            ok=(counts["secondary"] <= MAX_SECONDARY_CODES),
            color_ok="blue",
        )
        _render_rule_row(
            "รหัสหัตถการ (Procedure):" if lang == "th" else "Procedure:",
            f"{counts['procedure']}/{MAX_PROCEDURE_CODES}",
            ok=(counts["procedure"] <= MAX_PROCEDURE_CODES),
            color_ok="blue",
        )

    # Populate TOP Action Controls (Edit until valid -> Approve)
    with action_slot:
        if not ok_card:
            st.error(
                "\n".join(f"• {e}" for e in card_errs),
                title="ปุ่ม Approve ถูกล็อกตามเกณฑ์ THCC" if lang == "th" else "THCC cardinality check failed",
                icon=":material/lock:",
            )

        st.caption(
            "หากรหัสที่ AI เสนอยังไม่ถูกต้อง กรุณาแก้ไขรหัส ICD-10 / ICD-9 ด้านล่าง หรือแก้ไขข้อมูลเวชระเบียนฝั่งซ้ายให้ครบถ้วนก่อนกด Approve"
            if lang == "th"
            else "If suggested codes are not ready to approve, edit the ICD-10/ICD-9 tables below or source data on the left first."
        )

        reviewer_note = st.text_input(
            "หมายเหตุผู้ตรวจรหัส" if lang == "th" else "Coder review note",
            value=conf.get("reviewer_note", ""),
            placeholder="ระบุหมายเหตุหรือรายละเอียดการแก้ไขเพิ่มเติม (ถ้ามี)" if lang == "th" else "Optional reviewer note",
            key=f"rev_note_{rkey}",
        )

        approve_clicked = st.button(
            "Approve (อนุมัติ)" if lang == "th" else "Approve",
            icon=":material/check_circle:",
            type="primary",
            disabled=not ok_card,
            width="stretch",
            key=f"btn_approve_{rkey}",
        )

        complete_clicked = st.button(
            "อนุมัติและส่งไปสรุปผล" if lang == "th" else "Approve and export",
            icon=":material/task_alt:",
            disabled=not ok_card,
            width="stretch",
            help="อนุมัติรหัสที่เลือกและเปิดหน้าสรุปผล/ส่งออกทันที" if lang == "th" else "Approve and jump to Summary & Export",
            key=f"btn_complete_{rkey}",
        )

        if approve_clicked or complete_clicked:
            approve_case_codes(
                record_key=rkey,
                confirmed_icd10=preview10,
                confirmed_icd9=preview9,
                reviewer_note=reviewer_note,
                finalize_completed=complete_clicked,
            )
            st.session_state.pop(manual_10_key, None)
            st.session_state.pop(manual_9_key, None)
            return "completed" if complete_clicked else "approved"

    return None
