"""Context-aware AI Chat Controller for ICD Coding Automate.

Maintains separate conversation history per case (``record_key``) in SQLite.
Safety guarantees:
- Understands current workflow status, validation errors/warnings, extracted
  clinical fields, and candidate ICD-10 / ICD-9 codes with PDF evidence.
- Never modifies medical records or confirmed codes automatically; returns an
  explicit ``suggested_action`` requiring Coder confirmation in the UI.
- Never invents ICD codes; reference searches query only authorized PDF indexes.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import uuid
from typing import Any, Dict, List, Optional

from services.database import add_db_chat_message, init_db, load_db_chat_messages
from services.knowledge_indexer import get_knowledge_inventory, search_guidelines, search_icd10, search_icd9


def add_chat_message(
    case_id: str,
    role: str,
    content: str,
    suggested_action: Optional[Dict[str, Any]] = None,
    db_path: Optional[pathlib.Path] = None,
) -> Dict[str, Any]:
    init_db(db_path)
    return add_db_chat_message(
        msg_id=str(uuid.uuid4()),
        record_key=case_id,
        role=role,
        content=content,
        suggested_action=suggested_action,
        db_path=db_path,
    )


def get_chat_history(case_id: str, db_path: Optional[pathlib.Path] = None) -> List[Dict[str, Any]]:
    init_db(db_path)
    return load_db_chat_messages(case_id, db_path=db_path)


def _effective_case_view(case_row: Dict[str, Any]) -> Dict[str, Any]:
    orig = case_row.get("original_extracted") or {}
    corr = case_row.get("user_corrections") or {}
    patient = dict(orig.get("patient") or {})
    patient.update(corr.get("patient") or {})
    clinical = dict(orig.get("clinical_data") or {})
    clinical.update(corr.get("clinical_data") or {})
    return {
        "case_id": case_row.get("case_id"),
        "status": case_row.get("status"),
        "hn": corr.get("hn", orig.get("hn")),
        "patient": patient,
        "clinical_data": clinical,
        "validation": case_row.get("validation") or {},
        "diagnosis_analysis": case_row.get("analysis") or {},
        "coding": case_row.get("coding") or {},
        "confirmed_codes": case_row.get("confirmed_codes"),
        "coder_additional_conditions": corr.get("coder_additional_conditions"),
    }


def _extract_verified_correction_proposal(user_msg: str) -> Optional[Dict[str, Any]]:
    """Detect structured user-provided corrections in chat without applying them."""
    corrections: Dict[str, Any] = {}

    m_hn = re.search(r"(?:hn|รหัสผู้ป่วย)\s*[:=]\s*([A-Za-z0-9\-]+)", user_msg, flags=re.IGNORECASE)
    if m_hn:
        corrections["hn"] = m_hn.group(1).strip()

    m_pdx = re.search(
        r"(?:principal\s*diagnosis|โรคหลัก|คำวินิจฉัยหลัก)\s*[:=]\s*(.+)",
        user_msg,
        flags=re.IGNORECASE,
    )
    if m_pdx:
        corrections.setdefault("clinical_data", {})["principal_diagnosis"] = m_pdx.group(1).strip()

    m_proc = re.search(r"(?:procedure|หัตถการ)\s*[:=]\s*(.+)", user_msg, flags=re.IGNORECASE)
    if m_proc:
        items = [x.strip() for x in re.split(r"[;,]", m_proc.group(1)) if x.strip()]
        corrections.setdefault("clinical_data", {})["procedure"] = items

    m_cond = re.search(
        r"(?:condition|เงื่อนไขเพิ่มเติม|หมายเหตุ|note)\s*[:=]\s*(.+)",
        user_msg,
        flags=re.IGNORECASE,
    )
    if m_cond:
        corrections["coder_additional_conditions"] = m_cond.group(1).strip()

    return corrections or None


def _extract_search_query(user_msg: str) -> Optional[str]:
    patterns = [
        r"(?:ค้นหา(?:รหัส)?|search(?:\s+code|\s+reference)?|lookup|หา(?:รหัส)?)\s*[:\-]?\s*(.+)",
    ]
    for pat in patterns:
        m = re.search(pat, user_msg, flags=re.IGNORECASE)
        if m:
            q = m.group(1).strip().strip("\"'")
            if q:
                return q
    return None


def _call_llm_if_configured(case_view: Dict[str, Any], user_msg: str, lang: str) -> Optional[str]:
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        return None
    try:
        import requests

        sys_prompt = (
            "You are an AI Medical Coding Assistant inside 'ICD Coding Automate'. "
            "Answer in Thai by default (or English if user asks in English). "
            "Use ONLY the provided case context and reference evidence. "
            "NEVER invent ICD-10 or ICD-9 codes not present in the context. "
            "Remind the Coder that human confirmation is required before any changes."
        )
        ctx = json.dumps(case_view, ensure_ascii=False)[:6000]
        resp = requests.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={
                "model": os.getenv("OPENAI_CHAT_MODEL", "gpt-4o-mini"),
                "temperature": 0.2,
                "messages": [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": f"Case context:\n{ctx}\n\nCoder question ({lang}): {user_msg}"},
                ],
            },
            timeout=30,
        )
        if resp.ok:
            return resp.json()["choices"][0]["message"]["content"].strip()
    except Exception:
        return None
    return None


def generate_assistant_reply(
    case_row: Optional[Dict[str, Any]],
    user_msg: str,
    lang: str = "th",
) -> Dict[str, Any]:
    """Generate a grounded, context-aware assistant reply + optional suggested action."""
    if not case_row:
        msg = (
            "กรุณาอัปโหลดและเลือกเคสเวชระเบียนก่อนเริ่มสนทนาครับ"
            if lang == "th"
            else "Please upload and select a case before starting the conversation."
        )
        return {"content": msg, "suggested_action": None}

    view = _effective_case_view(case_row)
    status = view["status"]
    val = view["validation"]
    coding = view["coding"]
    clinical = view["clinical_data"]
    low = user_msg.lower()

    # 1. Check if user is providing verified correction fields in chat
    proposed = _extract_verified_correction_proposal(user_msg)
    if proposed:
        preview = json.dumps(proposed, ensure_ascii=False)
        content = (
            f"รับทราบข้อมูลเพิ่มเติมที่คุณระบุแล้วครับ:\n`{preview}`\n\n"
            "เพื่อความปลอดภัยของเวชระเบียน ระบบจะยังไม่แก้ไขข้อมูลโดยอัตโนมัติ "
            "กรุณากดปุ่ม **ยืนยันอัปเดตข้อมูลและตรวจสอบซ้ำ** ด้านล่างเพื่อบันทึกและรันการตรวจสอบใหม่"
            if lang == "th"
            else f"I captured your verified update:\n`{preview}`\n\nFor record safety, nothing is modified automatically. Click **Confirm Update & Revalidate** below to apply it."
        )
        return {
            "content": content,
            "suggested_action": {
                "type": "apply_correction_and_revalidate",
                "label_th": "ยืนยันอัปเดตข้อมูลและตรวจสอบซ้ำ",
                "label_en": "Confirm Update & Revalidate",
                "corrections": proposed,
            },
        }

    # 2. Check if user asks to revalidate
    if any(k in low for k in ("ตรวจสอบซ้ำ", "ตรวจสอบใหม่", "revalidate", "re-run", "รันใหม่")):
        content = (
            f"สถานะปัจจุบันของ {view['case_id']} คือ `{status}`\n"
            "กดปุ่มด้านล่างเพื่อส่งข้อมูลชุดล่าสุดเข้าสกิล `icd-process-and-code` เพื่อตรวจสอบและคำนวณรหัสใหม่ครับ"
            if lang == "th"
            else f"Current status of {view['case_id']} is `{status}`. Click below to trigger revalidation."
        )
        return {
            "content": content,
            "suggested_action": {
                "type": "revalidate",
                "label_th": "ยืนยันการตรวจสอบซ้ำ (Revalidate)",
                "label_en": "Confirm Revalidation",
            },
        }

    # 3. Check if user requests an authorized reference search
    search_q = _extract_search_query(user_msg)
    if search_q:
        hits10 = search_icd10(search_q, top_k=3, min_score=0.25)
        hits9 = search_icd9(search_q, top_k=3, min_score=0.25)
        lines: List[str] = []
        if lang == "th":
            lines.append(f"ผลการค้นหาจากฐานความรู้ที่ได้รับอนุญาตสำหรับ **\"{search_q}\"** (ไม่สร้างรหัสเอง):")
        else:
            lines.append(f"Authorized reference search results for **\"{search_q}\"**:")

        if hits10:
            lines.append("\n**ICD-10 (`knowledge/V1.pdf`)**")
            for h in hits10:
                lines.append(f"- `{h['code']}` — {h['description']} (หน้า {h['reference_page']}, ความเชื่อมั่น {h['confidence']:.0%})")
        if hits9:
            lines.append("\n**ICD-9 (`knowledge/icd-9.pdf`)**")
            for h in hits9:
                lines.append(f"- `{h['code']}` — {h['description']} (หน้า {h['reference_page']}, ความเชื่อมั่น {h['confidence']:.0%})")
        if not hits10 and not hits9:
            lines.append(
                "\nไม่พบรหัสที่ตรงคำค้นในฐานความรู้ กรุณาลองใช้คำศัพท์ทางการแพทย์ภาษาอังกฤษหรือส่งให้ Coder ตรวจสอบเพิ่มเติม"
                if lang == "th"
                else "\nNo matching authorized codes found. Please try another English clinical term or review manually."
            )
        return {
            "content": "\n".join(lines),
            "suggested_action": (
                {
                    "type": "reference_results",
                    "icd10": hits10,
                    "icd9": hits9,
                }
                if (hits10 or hits9)
                else None
            ),
        }

    # 4. Explain validation / missing fields
    if any(k in low for k in ("ขาด", "ผิดพลาด", "ตรวจสอบ", "validation", "missing", "error", "warning", "ไม่ครบ")):
        errors = val.get("errors") or []
        warnings = val.get("warnings") or []
        v_status = val.get("status", "UNKNOWN")
        parts = [
            f"**ผลการตรวจสอบข้อมูลของ {view['case_id']}** (สถานะเคส: `{status}`, ผลตรวจสอบ: `{v_status}`)",
            f"- **HN**: `{view.get('hn') or '— (ไม่มีข้อมูล)'}`",
            f"- **Principal Diagnosis**: `{clinical.get('principal_diagnosis') or '— (ไม่มีข้อมูล)'}`",
        ]
        if errors:
            parts.append("\n**ข้อผิดพลาดที่ต้องแก้ไขก่อนส่งต่อ (Blocking Errors):**")
            for e in errors:
                parts.append(f"- ⚠️ `{e}`")
            parts.append(
                "\nคุณสามารถพิมพ์ข้อมูลที่ยืนยันแล้วมาในแชทนี้ เช่น `HN: 67-010482` หรือ `Principal Diagnosis: ...` แล้วกดยืนยันเพื่อตรวจสอบซ้ำได้ทันทีครับ"
            )
        else:
            parts.append("\n✅ ฟิลด์บังคับ (HN และ Principal Diagnosis) ครบถ้วนแล้ว")
        if warnings:
            parts.append("\n**คำเตือน (Warnings):**")
            for w in warnings:
                parts.append(f"- ℹ️ `{w}`")
        return {"content": "\n".join(parts), "suggested_action": None}

    # 4b. Explain clinical diagnosis analysis (Skill: icd-process-and-code)
    if any(k in low for k in ("วิเคราะห์", "โรคหลัก", "principal", "external cause", "สาเหตุภายนอก", "analyze", "analysis")):
        analysis = view.get("diagnosis_analysis") or {}
        if analysis:
            sec = analysis.get("secondary_classification") or {}
            lines = [
                f"**ผลการวิเคราะห์คำวินิจฉัยของ {view['case_id']} (Skill: `icd-process-and-code`)**",
                f"- **โรคหลักที่ยืนยัน:** {analysis.get('confirmed_principal') or '—'} (แกนหลัก: `{analysis.get('core_condition')}`)",
                f"- **หมวดหมู่ทางคลินิก:** {analysis.get('clinical_category')}",
            ]
            for rule in analysis.get("coding_rules_applied") or []:
                lines.append(f"- กฎการให้รหัส: {rule}")
            if sec.get("external_causes"):
                lines.append(f"- **สาเหตุภายนอก:** {', '.join(sec['external_causes'])}")
            if sec.get("comorbidities"):
                lines.append(f"- **โรคร่วม:** {', '.join(sec['comorbidities'])}")
            if sec.get("complications"):
                lines.append(f"- **ภาวะแทรกซ้อน:** {', '.join(sec['complications'])}")
            if sec.get("counselling_or_factors"):
                lines.append(f"- **ปัจจัยเสริม/ติดตามผล:** {', '.join(sec['counselling_or_factors'])}")
            return {"content": "\n".join(lines), "suggested_action": None}

    # 4c. Explain code cardinality / limits rule
    if any(k in low for k in ("กี่รหัส", "ไม่เกิน", "สูงสุด", "จำนวนรหัส", "limit", "cardinality", "12", "20")):
        return {
            "content": (
                "**เกณฑ์จำนวนรหัสมาตรฐานต่อ 1 เคส:**\n"
                "- **Principal Diagnosis (ICD-10):** ต้องมีเสมอ และมีได้ **1 รหัสเท่านั้น**\n"
                "- **Secondary Diagnosis (Comorbidity, Complications, Other Diagnosis):** อาจไม่มีเลย (0) หรือมีหลายรหัสได้ แต่ **ต้องไม่เกิน 12 รหัส**\n"
                "- **Procedure (ICD-9):** อาจไม่มี (0) หรือมีหลายรหัสได้ แต่ **ต้องไม่เกิน 20 รหัส**"
                if lang == "th"
                else "**Code cardinality rules per case:** Principal Diagnosis = exactly 1; Secondary Diagnosis = 0–12; Procedure (ICD-9) = 0–20."
            ),
            "suggested_action": None,
        }

    # 4d. Explain Thai audit / coding guidelines (คู่มือแนวทางการตรวจสอบ ปี 2562 & Guideline 2017 status)
    if any(k in low for k in ("แนวทาง", "เกณฑ์", "คู่มือ", "ตรวจสอบ", "2562", "2017", "guideline", "audit")):
        sel_codes = (coding.get("coding") or {}).get("icd10", []) + (coding.get("coding") or {}).get("icd9", [])
        g_query = f"{user_msg} {clinical.get('principal_diagnosis') or ''} {' '.join(clinical.get('procedure') or [])}"
        g_hits = search_guidelines(g_query, codes=sel_codes, top_k=3)
        inv = get_knowledge_inventory()
        lines = ["**ข้อมูลจากคู่มือแนวทางการตรวจสอบและฐานความรู้เพิ่มเติม:**"]
        if g_hits:
            for g in g_hits:
                c_list = ", ".join((g.get("icd10_codes") or []) + (g.get("icd9_codes") or [])) or "—"
                lines.append(
                    f"- **{g['title']}** (`{g['source']}` หน้า {g['page']}) | รหัสที่เกี่ยวข้อง: `{c_list}`\n"
                    f"  > {g['excerpt'][:260]}"
                )
        else:
            lines.append(
                f"- ดัชนี `คู่มือแนวทางการตรวจสอบ-ปี2562.pdf` พร้อมค้นหา ({inv['audit_2562_pages_indexed']} หน้าเนื้อหา)"
            )
        if "2017" in low and inv.get("guideline_2017_present"):
            lines.append(
                "- **หมายเหตุ `Guideline 2017.pdf`:** ไฟล์นี้เป็น PDF ภาพสแกนทั้ง 463 หน้า (ไม่มีข้อความฝังอยู่) "
                "และระบบยังไม่มี Thai OCR จึงยังไม่สามารถสกัดข้อความอัตโนมัติได้ครับ"
            )
        return {"content": "\n".join(lines), "suggested_action": None}

    # 5. Explain why codes were suggested + evidence
    if any(k in low for k in ("ทำไม", "why", "เหตุผล", "หลักฐาน", "evidence", "code", "รหัส", "icd")):
        c10 = coding.get("icd10_candidates") or []
        c9 = coding.get("icd9_candidates") or []
        if not c10 and not c9:
            msg = (
                f"เคส {view['case_id']} ยังไม่มีรหัสที่ระบบเสนอ (สถานะ: `{status}`)"
                + ("\nสาเหตุ: " + coding["manual_review_reason"] if coding.get("manual_review_reason") else "")
                if lang == "th"
                else f"No candidate codes are currently assigned for {view['case_id']} (status: `{status}`)."
            )
            return {"content": msg, "suggested_action": None}

        lines = [f"**เหตุผลและหลักฐานอ้างอิงสำหรับรหัสที่เสนอ ({view['case_id']}):**"]
        if c10:
            lines.append("\n**ICD-10:**")
            for c in c10[:5]:
                sel = "✓ เลือกไว้" if c.get("selected") else "ตัวเลือกเสริม"
                lines.append(
                    f"- `{c['code']}` ({c['description']}) [{sel}] — จับคู่จาก **{c['source_field']}**: "
                    f"\"{c['documented_term']}\" | อ้างอิง `{c['reference_source']}` หน้า {c['reference_page']} "
                    f"(ความเชื่อมั่น {c['confidence']:.0%})\n  > หลักฐาน: {c['evidence_snippet'][:180]}"
                )
        if c9:
            lines.append("\n**ICD-9:**")
            for c in c9[:5]:
                sel = "✓ เลือกไว้" if c.get("selected") else "ตัวเลือกเสริม"
                lines.append(
                    f"- `{c['code']}` ({c['description']}) [{sel}] — จับคู่จาก **procedure**: "
                    f"\"{c['documented_term']}\" | อ้างอิง `{c['reference_source']}` หน้า {c['reference_page']} "
                    f"(ความเชื่อมั่น {c['confidence']:.0%})\n  > หลักฐาน: {c['evidence_snippet'][:180]}"
                )
        return {"content": "\n".join(lines), "suggested_action": None}

    # 6. Optional LLM response if backend API key is configured
    llm_reply = _call_llm_if_configured(view, user_msg, lang)
    if llm_reply:
        return {"content": llm_reply, "suggested_action": None}

    # 7. Default grounded summary + guidance
    pdx = clinical.get("principal_diagnosis") or "ไม่ระบุ"
    procs = ", ".join(clinical.get("procedure") or []) or "ไม่มีหัตถการ"
    default_msg = (
        f"**สรุปบริบทเคส {view['case_id']}** (สถานะ: `{status}`)\n"
        f"- **HN:** `{view.get('hn') or 'ขาดข้อมูล'}`\n"
        f"- **โรคหลัก:** {pdx}\n"
        f"- **หัตถการ:** {procs}\n\n"
        "คุณสามารถถามฉันได้ เช่น:\n"
        "- *\"อธิบายผลการตรวจสอบข้อมูล\"* หรือ *\"มีข้อมูลใดขาดหายบ้าง\"*\n"
        "- *\"ทำไมถึงแนะนำรหัสนี้\"*\n"
        "- *\"ค้นหารหัส Colonic polyp\"*\n"
        "- หรือระบุข้อมูลที่ยืนยันแล้ว เช่น `Principal Diagnosis: ...` เพื่อเตรียมส่งตรวจสอบซ้ำครับ"
    )
    return {"content": default_msg, "suggested_action": None}
