"""SQLite persistence layer for ICD Coding Automate prototype.

Stores documents, per-case extracted payloads, verified user corrections
(separately from original AI extraction), candidate & confirmed ICD-10/ICD-9
codes, workflow status, and per-case chat messages.

Does not log sensitive patient identifiers to stdout or log files.
"""

from __future__ import annotations

import datetime
import json
import pathlib
import sqlite3
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional

BASE_DIR = pathlib.Path(__file__).resolve().parents[1]
DB_PATH = BASE_DIR / "icd_automate.db"


def resolve_document_path(
    file_path: str,
    base_dir: Optional[pathlib.Path] = None,
) -> pathlib.Path:
    """Resolve stored document paths across Windows, macOS, and Linux deployments.

    Supports absolute paths on the same host, portable relative paths such as
    ``uploads/<file>``, and legacy Windows/POSIX paths stored by another host.
    """
    raw = str(file_path or "").strip()
    root = base_dir or BASE_DIR
    if not raw:
        return root / "__missing__"

    direct = pathlib.Path(raw)
    if direct.exists():
        return direct

    posix_like = raw.replace("\\", "/")
    if not direct.is_absolute():
        rel_candidate = root / posix_like.lstrip("./")
        if rel_candidate.exists():
            return rel_candidate

    if "/uploads/" in posix_like:
        subpath = posix_like.split("/uploads/", 1)[-1].lstrip("/")
        upload_sub = root / "uploads" / subpath
        if upload_sub.exists():
            return upload_sub

    basename = posix_like.rsplit("/", 1)[-1]
    if basename:
        for folder in ("uploads", "sample_data"):
            candidate = root / folder / basename
            if candidate.exists():
                return candidate

    return (root / posix_like) if not direct.is_absolute() else direct

WORKFLOW_STATUSES = [
    "UPLOADED",
    "VALIDATING",
    "INCOMPLETE_DATA",
    "VALIDATED",
    "CODING_IN_PROGRESS",
    "MANUAL_REVIEW_REQUIRED",
    "PENDING_APPROVAL",
    "APPROVED",
    "COMPLETED",
    "ERROR",
]


def _utc_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


@contextmanager
def get_conn(db_path: Optional[pathlib.Path] = None) -> Iterator[sqlite3.Connection]:
    target = db_path or DB_PATH
    conn = sqlite3.connect(str(target), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db(db_path: Optional[pathlib.Path] = None) -> None:
    with get_conn(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS documents (
                doc_id TEXT PRIMARY KEY,
                filename TEXT NOT NULL,
                file_type TEXT NOT NULL,
                file_size INTEGER NOT NULL,
                file_path TEXT NOT NULL,
                page_count INTEGER DEFAULT 1,
                status TEXT NOT NULL DEFAULT 'UPLOADED',
                error_message TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS cases (
                record_key TEXT PRIMARY KEY,
                doc_id TEXT NOT NULL,
                case_index INTEGER NOT NULL,
                case_id TEXT NOT NULL,
                source_page INTEGER,
                status TEXT NOT NULL DEFAULT 'UPLOADED',
                original_extracted_json TEXT,
                user_corrections_json TEXT,
                validation_json TEXT,
                analysis_json TEXT,
                coding_json TEXT,
                confirmed_codes_json TEXT,
                summary_json TEXT,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (doc_id) REFERENCES documents(doc_id)
            );

            CREATE TABLE IF NOT EXISTS chat_messages (
                msg_id TEXT PRIMARY KEY,
                record_key TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                suggested_action_json TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS coding_feedback (
                term_key TEXT NOT NULL,
                system TEXT NOT NULL,
                code TEXT NOT NULL,
                description TEXT,
                reference TEXT,
                confirm_count INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (term_key, system, code)
            );
            """
        )
        # Safe migration for existing prototype SQLite databases
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(cases)").fetchall()}
        if "analysis_json" not in cols:
            conn.execute("ALTER TABLE cases ADD COLUMN analysis_json TEXT")


def save_document(
    doc_id: str,
    filename: str,
    file_type: str,
    file_size: int,
    file_path: str,
    page_count: int = 1,
    status: str = "UPLOADED",
    db_path: Optional[pathlib.Path] = None,
) -> None:
    now = _utc_now()
    with get_conn(db_path) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO documents
            (doc_id, filename, file_type, file_size, file_path, page_count, status, error_message, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, NULL, COALESCE((SELECT created_at FROM documents WHERE doc_id = ?), ?), ?)
            """,
            (doc_id, filename, file_type, file_size, file_path, page_count, status, doc_id, now, now),
        )


def update_document_status(
    doc_id: str,
    status: str,
    error_message: Optional[str] = None,
    db_path: Optional[pathlib.Path] = None,
) -> None:
    now = _utc_now()
    with get_conn(db_path) as conn:
        conn.execute(
            "UPDATE documents SET status = ?, error_message = ?, updated_at = ? WHERE doc_id = ?",
            (status, error_message, now, doc_id),
        )


def list_documents(db_path: Optional[pathlib.Path] = None) -> List[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        rows = conn.execute("SELECT * FROM documents ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]


def get_document(doc_id: str, db_path: Optional[pathlib.Path] = None) -> Optional[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        row = conn.execute("SELECT * FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()
        return dict(row) if row else None


def upsert_case(
    record_key: str,
    doc_id: str,
    case_index: int,
    case_id: str,
    source_page: Optional[int],
    status: str,
    original_extracted: Optional[Dict[str, Any]] = None,
    user_corrections: Optional[Dict[str, Any]] = None,
    validation: Optional[Dict[str, Any]] = None,
    analysis: Optional[Dict[str, Any]] = None,
    coding: Optional[Dict[str, Any]] = None,
    confirmed_codes: Optional[Dict[str, Any]] = None,
    summary: Optional[Dict[str, Any]] = None,
    db_path: Optional[pathlib.Path] = None,
) -> None:
    now = _utc_now()
    with get_conn(db_path) as conn:
        existing = conn.execute("SELECT * FROM cases WHERE record_key = ?", (record_key,)).fetchone()
        if existing:
            conn.execute(
                """
                UPDATE cases SET
                    status = ?,
                    original_extracted_json = COALESCE(?, original_extracted_json),
                    user_corrections_json = CASE WHEN ? IS NOT NULL THEN ? ELSE user_corrections_json END,
                    validation_json = CASE WHEN ? IS NOT NULL THEN ? ELSE validation_json END,
                    analysis_json = CASE WHEN ? IS NOT NULL THEN ? ELSE analysis_json END,
                    coding_json = CASE WHEN ? IS NOT NULL THEN ? ELSE coding_json END,
                    confirmed_codes_json = CASE WHEN ? IS NOT NULL THEN ? ELSE confirmed_codes_json END,
                    summary_json = CASE WHEN ? IS NOT NULL THEN ? ELSE summary_json END,
                    updated_at = ?
                WHERE record_key = ?
                """,
                (
                    status,
                    json.dumps(original_extracted, ensure_ascii=False) if original_extracted is not None else None,
                    json.dumps(user_corrections, ensure_ascii=False) if user_corrections is not None else None,
                    json.dumps(user_corrections, ensure_ascii=False) if user_corrections is not None else None,
                    json.dumps(validation, ensure_ascii=False) if validation is not None else None,
                    json.dumps(validation, ensure_ascii=False) if validation is not None else None,
                    json.dumps(analysis, ensure_ascii=False) if analysis is not None else None,
                    json.dumps(analysis, ensure_ascii=False) if analysis is not None else None,
                    json.dumps(coding, ensure_ascii=False) if coding is not None else None,
                    json.dumps(coding, ensure_ascii=False) if coding is not None else None,
                    json.dumps(confirmed_codes, ensure_ascii=False) if confirmed_codes is not None else None,
                    json.dumps(confirmed_codes, ensure_ascii=False) if confirmed_codes is not None else None,
                    json.dumps(summary, ensure_ascii=False) if summary is not None else None,
                    json.dumps(summary, ensure_ascii=False) if summary is not None else None,
                    now,
                    record_key,
                ),
            )
        else:
            conn.execute(
                """
                INSERT INTO cases (
                    record_key, doc_id, case_index, case_id, source_page, status,
                    original_extracted_json, user_corrections_json, validation_json,
                    analysis_json, coding_json, confirmed_codes_json, summary_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record_key,
                    doc_id,
                    case_index,
                    case_id,
                    source_page,
                    status,
                    json.dumps(original_extracted, ensure_ascii=False) if original_extracted is not None else None,
                    json.dumps(user_corrections, ensure_ascii=False) if user_corrections is not None else None,
                    json.dumps(validation, ensure_ascii=False) if validation is not None else None,
                    json.dumps(analysis, ensure_ascii=False) if analysis is not None else None,
                    json.dumps(coding, ensure_ascii=False) if coding is not None else None,
                    json.dumps(confirmed_codes, ensure_ascii=False) if confirmed_codes is not None else None,
                    json.dumps(summary, ensure_ascii=False) if summary is not None else None,
                    now,
                ),
            )


def _decode_case_row(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    for col, key in [
        ("original_extracted_json", "original_extracted"),
        ("user_corrections_json", "user_corrections"),
        ("validation_json", "validation"),
        ("analysis_json", "analysis"),
        ("coding_json", "coding"),
        ("confirmed_codes_json", "confirmed_codes"),
        ("summary_json", "summary"),
    ]:
        raw = d.pop(col, None)
        d[key] = json.loads(raw) if raw else None
    return d


def list_cases_for_document(doc_id: str, db_path: Optional[pathlib.Path] = None) -> List[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM cases WHERE doc_id = ? ORDER BY case_index ASC",
            (doc_id,),
        ).fetchall()
        return [_decode_case_row(r) for r in rows]


def get_case(record_key: str, db_path: Optional[pathlib.Path] = None) -> Optional[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        row = conn.execute("SELECT * FROM cases WHERE record_key = ?", (record_key,)).fetchone()
        return _decode_case_row(row) if row else None


def get_dashboard_metrics(db_path: Optional[pathlib.Path] = None) -> Dict[str, int]:
    with get_conn(db_path) as conn:
        docs = conn.execute("SELECT status FROM documents").fetchall()
        cases = conn.execute("SELECT status FROM cases").fetchall()
    total_docs = len(docs)
    processing = sum(1 for d in docs if d["status"] in {"VALIDATING", "CODING_IN_PROGRESS"})
    review_docs = sum(
        1
        for d in docs
        if d["status"] in {"INCOMPLETE_DATA", "MANUAL_REVIEW_REQUIRED", "PENDING_APPROVAL"}
    )
    completed_docs = sum(1 for d in docs if d["status"] in {"APPROVED", "COMPLETED"})
    total_cases = len(cases)
    review_cases = sum(
        1
        for c in cases
        if c["status"] in {"INCOMPLETE_DATA", "MANUAL_REVIEW_REQUIRED", "PENDING_APPROVAL"}
    )
    completed_cases = sum(1 for c in cases if c["status"] in {"APPROVED", "COMPLETED"})
    return {
        "total_documents": total_docs,
        "processing": processing,
        "requiring_review": review_docs,
        "completed_documents": completed_docs,
        "total_cases": total_cases,
        "review_cases": review_cases,
        "completed_cases": completed_cases,
    }


def add_db_chat_message(
    msg_id: str,
    record_key: str,
    role: str,
    content: str,
    suggested_action: Optional[Dict[str, Any]] = None,
    db_path: Optional[pathlib.Path] = None,
) -> Dict[str, Any]:
    now = _utc_now()
    with get_conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO chat_messages (msg_id, record_key, role, content, suggested_action_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                msg_id,
                record_key,
                role,
                content,
                json.dumps(suggested_action, ensure_ascii=False) if suggested_action else None,
                now,
            ),
        )
    return {
        "id": msg_id,
        "case_id": record_key,
        "role": role,
        "content": content,
        "suggested_action": suggested_action,
        "timestamp": now,
    }


def load_db_chat_messages(record_key: str, db_path: Optional[pathlib.Path] = None) -> List[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM chat_messages WHERE record_key = ? ORDER BY created_at ASC",
            (record_key,),
        ).fetchall()
    out: List[Dict[str, Any]] = []
    for r in rows:
        raw_act = r["suggested_action_json"]
        out.append(
            {
                "id": r["msg_id"],
                "case_id": r["record_key"],
                "role": r["role"],
                "content": r["content"],
                "suggested_action": json.loads(raw_act) if raw_act else None,
                "timestamp": r["created_at"],
            }
        )
    return out


def _normalize_term_key(term: str) -> str:
    return " ".join((term or "").lower().strip().split())


def record_coding_feedback(
    term: str,
    system: str,
    code: str,
    description: str = "",
    reference: str = "",
    db_path: Optional[pathlib.Path] = None,
) -> None:
    """Persist de-identified clinical-term -> confirmed-code feedback for future accuracy."""
    t_key = _normalize_term_key(term)
    c_val = (code or "").strip()
    if not t_key or not c_val:
        return
    now = _utc_now()
    with get_conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO coding_feedback (term_key, system, code, description, reference, confirm_count, updated_at)
            VALUES (?, ?, ?, ?, ?, 1, ?)
            ON CONFLICT(term_key, system, code) DO UPDATE SET
                confirm_count = confirm_count + 1,
                description = CASE WHEN excluded.description != '' THEN excluded.description ELSE coding_feedback.description END,
                reference = CASE WHEN excluded.reference != '' THEN excluded.reference ELSE coding_feedback.reference END,
                updated_at = excluded.updated_at
            """,
            (t_key, system, c_val, description, reference, now),
        )


def lookup_coding_feedback(
    term: str,
    system: str,
    db_path: Optional[pathlib.Path] = None,
) -> List[Dict[str, Any]]:
    """Retrieve Coder-verified code mappings for a clinical term, ordered by frequency."""
    t_key = _normalize_term_key(term)
    if not t_key:
        return []
    with get_conn(db_path) as conn:
        rows = conn.execute(
            """
            SELECT term_key, system, code, description, reference, confirm_count, updated_at
            FROM coding_feedback
            WHERE term_key = ? AND system = ?
            ORDER BY confirm_count DESC, updated_at DESC
            """,
            (t_key, system),
        ).fetchall()
    return [dict(r) for r in rows]
