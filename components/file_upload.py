"""File upload handling component for Streamlit left panel."""

from __future__ import annotations

import pathlib
import uuid
from typing import Any, Dict

import pymupdf

from services.workflow_controller import register_uploaded_document

BASE_DIR = pathlib.Path(__file__).resolve().parents[1]
UPLOAD_DIR = BASE_DIR / "uploads"


def handle_file_upload(file_bytes: bytes, filename: str, db_path: pathlib.Path | None = None) -> Dict[str, Any]:
    """Persist uploaded document safely and register it in SQLite as UPLOADED."""
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    doc_id = str(uuid.uuid4())[:12]
    safe_orig = pathlib.Path(filename).name
    dest = UPLOAD_DIR / f"{doc_id}_{safe_orig}"
    dest.write_bytes(file_bytes)

    ext = dest.suffix.lower().lstrip(".")
    page_count = 1
    if ext == "pdf":
        try:
            doc = pymupdf.open(dest)
            page_count = len(doc)
        except Exception:
            page_count = 1

    register_uploaded_document(
        doc_id=doc_id,
        filename=safe_orig,
        file_type=ext,
        file_size=len(file_bytes),
        file_path=f"uploads/{dest.name}",
        page_count=page_count,
        db_path=db_path,
    )
    return {
        "doc_id": doc_id,
        "filename": safe_orig,
        "file_type": ext,
        "size": len(file_bytes),
        "page_count": page_count,
        "path": str(dest),
    }
