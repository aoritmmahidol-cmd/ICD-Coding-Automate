"""Document preview & metadata viewer component."""

from __future__ import annotations

import pathlib
from typing import Any, Dict

import pymupdf
import streamlit as st

from services.database import resolve_document_path


def get_document_preview(file_path: str) -> Dict[str, Any]:
    p = resolve_document_path(file_path)
    if not p.exists():
        raise FileNotFoundError(f"Document not found: {file_path}")
    return {"filename": p.name, "size": p.stat().st_size, "path": str(p)}


def render_document_preview(
    doc_row: Dict[str, Any],
    default_page: int = 1,
    lang: str = "th",
    key_suffix: str = "",
) -> None:
    """Render file metadata and visual preview for PDF, image, text, or JSON."""
    file_path = resolve_document_path(doc_row["file_path"])
    if not file_path.exists():
        st.error(
            "ไม่พบไฟล์ต้นฉบับในพื้นที่จัดเก็บ" if lang == "th" else "Source file not found.",
            icon=":material/error:",
        )
        return

    ext = file_path.suffix.lower()
    size_kb = doc_row.get("file_size", 0) / 1024
    pages = doc_row.get("page_count", 1)

    with st.container(horizontal=True, vertical_alignment="center"):
        st.badge(ext.upper().lstrip(".") or "FILE", icon=":material/description:", color="blue")
        st.caption(
            f"**{doc_row['filename']}** · {size_kb:.1f} KB · {pages} หน้า"
            if lang == "th"
            else f"**{doc_row['filename']}** · {size_kb:.1f} KB · {pages} page(s)"
        )

    if ext == ".pdf":
        doc = pymupdf.open(file_path)
        total_pages = len(doc)
        safe_default = max(1, min(default_page or 1, total_pages))
        widget_key = f"pdf_page_{doc_row['doc_id']}_{key_suffix}" if key_suffix else f"pdf_page_{doc_row['doc_id']}"
        page_num = st.number_input(
            "หน้าที่แสดงตัวอย่าง" if lang == "th" else "Preview page",
            min_value=1,
            max_value=total_pages,
            value=safe_default,
            step=1,
            key=widget_key,
        )
        page = doc[int(page_num) - 1]
        pix = page.get_pixmap(dpi=130)
        st.image(
            pix.tobytes("png"),
            width="stretch",
            alt=f"Document preview page {int(page_num)} of {doc_row['filename']}",
        )
        with st.expander(
            "ดูข้อความที่อ่านได้จากหน้านี้" if lang == "th" else "Extracted page text",
            icon=":material/text_snippet:",
        ):
            st.text(page.get_text("text") or ("(ไม่มีชั้นข้อความในหน้านี้)" if lang == "th" else "(No text layer)"))

    elif ext in {".png", ".jpg", ".jpeg"}:
        st.image(
            str(file_path),
            width="stretch",
            alt=f"Uploaded medical record image {doc_row['filename']}",
        )

    elif ext in {".txt", ".json"}:
        raw = file_path.read_text(encoding="utf-8-sig", errors="replace")
        st.code(raw[:4000], language="json" if ext == ".json" else "text")
