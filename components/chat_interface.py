"""Interactive AI Chat Assistant component."""

from __future__ import annotations

import pathlib
from typing import Any, Dict, List, Optional

import streamlit as st

from services.chat_controller import add_chat_message, generate_assistant_reply, get_chat_history
from services.workflow_controller import revalidate_case_with_corrections


def save_chat_message(case_id: str, role: str, content: str, db_path: Optional[pathlib.Path] = None) -> dict:
    return add_chat_message(case_id, role, content, db_path=db_path)


def load_chat_history(case_id: str, db_path: Optional[pathlib.Path] = None) -> list:
    return get_chat_history(case_id, db_path=db_path)


def render_chat_panel(
    case_row: Optional[Dict[str, Any]],
    lang: str = "th",
    container_height: int = 400,
) -> bool:
    """Render context-aware chat assistant with suggested actions and explicit confirmation."""
    if not case_row:
        st.info(
            "อัปโหลดและเลือกเคสจากเมนูด้านซ้ายก่อนเริ่มสนทนากับผู้ช่วย AI"
            if lang == "th"
            else "Upload and select a case before starting the conversation.",
            icon=":material/smart_toy:",
        )
        return False

    rkey = case_row["record_key"]
    status = case_row.get("status", "UPLOADED")

    with st.container(horizontal=True, vertical_alignment="center"):
        st.badge(case_row["case_id"], icon=":material/folder_shared:", color="primary")
        st.badge(status, color="blue")

    with st.container(horizontal=True):
        quick_prompt: Optional[str] = None
        if st.button("อธิบายผลตรวจ" if lang == "th" else "Explain validation", icon=":material/fact_check:", key=f"q_val_{rkey}"):
            quick_prompt = "อธิบายผลการตรวจสอบข้อมูล มีข้อมูลใดขาดหายบ้าง"
        if st.button("เหตุผลของรหัส" if lang == "th" else "Why these codes", icon=":material/help:", key=f"q_why_{rkey}"):
            quick_prompt = "ทำไมถึงแนะนำรหัสนี้ และมีหลักฐานอะไร"
        if st.button("ตรวจสอบซ้ำ" if lang == "th" else "Revalidate", icon=":material/refresh:", key=f"q_reval_{rkey}"):
            quick_prompt = "ขอตรวจสอบซ้ำ (revalidate)"
        if st.button("ค้นหาโรคหลัก" if lang == "th" else "Search principal Dx", icon=":material/search:", key=f"q_search_{rkey}"):
            pdx = ((case_row.get("original_extracted") or {}).get("clinical_data") or {}).get("principal_diagnosis") or ""
            quick_prompt = f"ค้นหารหัส {pdx}" if pdx else "ค้นหารหัส"

    history: List[Dict[str, Any]] = get_chat_history(rkey)
    chat_box = st.container(height=container_height, border=True)
    with chat_box:
        if not history:
            st.caption(
                "ถามเกี่ยวกับผลตรวจ ข้อมูลที่ขาด เหตุผลของรหัส หรือแจ้งข้อมูลเพิ่มเติมที่ยืนยันแล้ว (ระบบจะไม่แก้ข้อมูลจนกว่าคุณจะกดยืนยัน)"
                if lang == "th"
                else "Ask about validation, missing fields, code evidence, or provide verified updates."
            )
        for msg in history:
            avatar = ":material/smart_toy:" if msg["role"] == "assistant" else ":material/person:"
            with st.chat_message(msg["role"], avatar=avatar):
                st.markdown(msg["content"])
                action = msg.get("suggested_action")
                if action and action.get("type") == "apply_correction_and_revalidate":
                    lbl = action.get("label_th" if lang == "th" else "label_en", "Confirm update")
                    if st.button(lbl, icon=":material/check_circle:", type="primary", key=f"act_{msg['id']}"):
                        revalidate_case_with_corrections(rkey, action["corrections"])
                        add_chat_message(
                            rkey,
                            "assistant",
                            "บันทึกข้อมูลที่คุณยืนยันและดำเนินการตรวจสอบซ้ำเรียบร้อยแล้วครับ"
                            if lang == "th"
                            else "Confirmed update applied and revalidation completed.",
                        )
                        return True
                elif action and action.get("type") == "revalidate":
                    lbl = action.get("label_th" if lang == "th" else "label_en", "Confirm revalidation")
                    if st.button(lbl, icon=":material/refresh:", type="primary", key=f"act_{msg['id']}"):
                        revalidate_case_with_corrections(rkey, case_row.get("user_corrections") or {})
                        add_chat_message(
                            rkey,
                            "assistant",
                            "ดำเนินการตรวจสอบซ้ำเรียบร้อยแล้วครับ" if lang == "th" else "Revalidation completed.",
                        )
                        return True

    user_input = st.chat_input(
        "ถาม AI หรือระบุข้อมูล เช่น HN: 67-010482 หรือ ค้นหารหัส ..."
        if lang == "th"
        else "Ask AI or provide verified info (e.g., HN: 67-010482)...",
        key=f"chat_in_{rkey}",
    )

    active_msg = quick_prompt or user_input
    if active_msg:
        add_chat_message(rkey, "user", active_msg)
        reply = generate_assistant_reply(case_row, active_msg, lang=lang)
        add_chat_message(
            rkey,
            "assistant",
            reply["content"],
            suggested_action=reply.get("suggested_action"),
        )
        return True

    return False
