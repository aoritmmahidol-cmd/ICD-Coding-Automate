"""Workflow controller for ICD Coding Automate.

Implements the end-to-end state machine:
UPLOADED -> VALIDATING -> INCOMPLETE_DATA | VALIDATED -> CODING_IN_PROGRESS
-> PENDING_APPROVAL | MANUAL_REVIEW_REQUIRED -> APPROVED -> COMPLETED (or ERROR).

Preserves original AI-extracted fields separately from verified Coder
corrections and persists state in SQLite via ``services.database``.
"""

from __future__ import annotations

import copy
import datetime
import pathlib
from typing import Any, Dict, List, Optional

from services.database import (
    get_case,
    get_document,
    init_db,
    list_cases_for_document,
    record_coding_feedback,
    resolve_document_path,
    save_document,
    update_document_status,
    upsert_case,
)
from services.skill_runner import (
    analyze_and_assign_case,
    build_coding_summary_payload,
    run_process_and_code,
    run_validate_cases,
    validate_code_cardinality,
)

BASE_DIR = pathlib.Path(__file__).resolve().parents[1]
ARTIFACT_DIR = BASE_DIR / "sample_data" / "runtime_artifacts"


def _make_record_key(doc_id: str, case_index: int) -> str:
    return f"{doc_id}::case_{case_index}"


def register_uploaded_document(
    doc_id: str,
    filename: str,
    file_type: str,
    file_size: int,
    file_path: str,
    page_count: int = 1,
    db_path: Optional[pathlib.Path] = None,
) -> None:
    init_db(db_path)
    save_document(
        doc_id=doc_id,
        filename=filename,
        file_type=file_type,
        file_size=file_size,
        file_path=file_path,
        page_count=page_count,
        status="UPLOADED",
        db_path=db_path,
    )


def _merge_corrections(original: Dict[str, Any], corrections: Dict[str, Any]) -> Dict[str, Any]:
    """Return a merged case payload without mutating ``original``."""
    merged = copy.deepcopy(original)
    if "hn" in corrections:
        merged["hn"] = corrections["hn"]
    if "patient" in corrections:
        merged.setdefault("patient", {})
        for k, v in corrections["patient"].items():
            merged["patient"][k] = v
    if "clinical_data" in corrections:
        merged.setdefault("clinical_data", {})
        for k, v in corrections["clinical_data"].items():
            merged["clinical_data"][k] = v
    merged.setdefault("workflow_context", {})
    merged["workflow_context"]["source_type"] = "coder_resubmission"
    merged["workflow_context"]["iteration"] = int(merged["workflow_context"].get("iteration", 1)) + 1
    if "coder_additional_conditions" in corrections:
        merged["workflow_context"]["coder_additional_conditions"] = corrections["coder_additional_conditions"]
    return merged


def _derive_document_status(case_statuses: List[str]) -> str:
    if not case_statuses:
        return "UPLOADED"
    if any(s == "ERROR" for s in case_statuses):
        return "ERROR"
    if any(s == "INCOMPLETE_DATA" for s in case_statuses):
        return "INCOMPLETE_DATA"
    if any(s == "MANUAL_REVIEW_REQUIRED" for s in case_statuses):
        return "MANUAL_REVIEW_REQUIRED"
    if any(s == "PENDING_APPROVAL" for s in case_statuses):
        return "PENDING_APPROVAL"
    if all(s == "COMPLETED" for s in case_statuses):
        return "COMPLETED"
    if all(s in {"APPROVED", "COMPLETED"} for s in case_statuses):
        return "APPROVED"
    if all(s == "VALIDATED" for s in case_statuses):
        return "VALIDATED"
    return case_statuses[0]


def process_document(
    doc_id: str,
    input_file: str,
    db_path: Optional[pathlib.Path] = None,
) -> Dict[str, Any]:
    """Run unified Step 1 (Skill: ``icd-process-and-code``) across all cases in one pass."""
    init_db(db_path)
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    update_document_status(doc_id, "CODING_IN_PROGRESS", None, db_path=db_path)

    resolved_input = str(resolve_document_path(input_file))
    proc_out = ARTIFACT_DIR / f"{doc_id}_process_and_code.json"
    try:
        proc_result = run_process_and_code(resolved_input, str(proc_out), tag=doc_id, db_path=db_path)
    except Exception as exc:
        update_document_status(doc_id, "ERROR", str(exc), db_path=db_path)
        return {"status": "ERROR", "error": str(exc), "cases": []}

    case_statuses: List[str] = []
    processed_cases: List[Dict[str, Any]] = []

    for idx, case_obj in enumerate(proc_result.get("cases", []), start=1):
        record_key = _make_record_key(doc_id, idx)
        status = case_obj.get("triage_status") or "INCOMPLETE_DATA"
        analysis_data = case_obj.get("diagnosis_analysis")
        coding_data = case_obj.get("coding")
        original_case = {k: v for k, v in case_obj.items() if k not in {"triage_status", "diagnosis_analysis", "coding"}}

        upsert_case(
            record_key=record_key,
            doc_id=doc_id,
            case_index=idx,
            case_id=str(case_obj.get("case_id") or f"Case {idx}"),
            source_page=case_obj.get("source_page"),
            status=status,
            original_extracted=original_case,
            validation=case_obj.get("validation"),
            analysis=analysis_data,
            coding=coding_data,
            db_path=db_path,
        )
        case_statuses.append(status)
        processed_cases.append(get_case(record_key, db_path=db_path))

    doc_status = _derive_document_status(case_statuses)
    update_document_status(doc_id, doc_status, None, db_path=db_path)

    return {
        "status": doc_status,
        "validation_summary": proc_result.get("validation_summary", {}),
        "triage_summary": proc_result.get("summary", {}),
        "cases": processed_cases,
    }


def revalidate_case_with_corrections(
    record_key: str,
    corrections: Dict[str, Any],
    db_path: Optional[pathlib.Path] = None,
) -> Dict[str, Any]:
    """Save verified Coder corrections separately, revalidate via Skill 1, and run Skill 2 if valid."""
    init_db(db_path)
    case_row = get_case(record_key, db_path=db_path)
    if not case_row:
        raise KeyError(f"Case not found: {record_key}")

    original = case_row.get("original_extracted") or {}
    merged = _merge_corrections(original, corrections)

    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = ARTIFACT_DIR / f"{record_key.replace(':', '_')}_revalidation.json"
    upsert_case(
        record_key=record_key,
        doc_id=case_row["doc_id"],
        case_index=case_row["case_index"],
        case_id=case_row["case_id"],
        source_page=case_row["source_page"],
        status="VALIDATING",
        user_corrections=corrections,
        db_path=db_path,
    )

    val_payload = run_validate_cases([merged], str(out_path), tag=record_key.replace(":", "_"))
    validated_list = val_payload.get("validated_cases", [])
    rejected_list = val_payload.get("rejected_cases", [])

    if rejected_list:
        reval_case = rejected_list[0]
        new_status = "INCOMPLETE_DATA"
        analysis_data = None
        coding_data = None
    else:
        reval_case = validated_list[0]
        coding_data = analyze_and_assign_case(reval_case, db_path=db_path)
        analysis_data = coding_data.get("diagnosis_analysis")
        new_status = "MANUAL_REVIEW_REQUIRED" if coding_data.get("manual_review_required") else "PENDING_APPROVAL"

    upsert_case(
        record_key=record_key,
        doc_id=case_row["doc_id"],
        case_index=case_row["case_index"],
        case_id=case_row["case_id"],
        source_page=case_row["source_page"],
        status=new_status,
        user_corrections=corrections,
        validation=reval_case.get("validation"),
        analysis=analysis_data,
        coding=coding_data,
        db_path=db_path,
    )

    sibling_cases = list_cases_for_document(case_row["doc_id"], db_path=db_path)
    doc_status = _derive_document_status([c["status"] for c in sibling_cases])
    update_document_status(case_row["doc_id"], doc_status, None, db_path=db_path)

    return get_case(record_key, db_path=db_path) or {}


def _store_case_feedback(
    case_row: Dict[str, Any],
    confirmed_icd10: List[Dict[str, Any]],
    confirmed_icd9: List[Dict[str, Any]],
    db_path: Optional[pathlib.Path] = None,
) -> None:
    """Persist de-identified clinical-term -> confirmed-code mappings for future runs."""
    orig = case_row.get("original_extracted") or {}
    corr = case_row.get("user_corrections") or {}
    clinical = dict(orig.get("clinical_data") or {})
    clinical.update(corr.get("clinical_data") or {})

    pdx = clinical.get("principal_diagnosis") or ""
    for item in confirmed_icd10:
        term = item.get("documented_term") or ""
        if not term or term == "Coder manual entry":
            term = pdx
        if term:
            record_coding_feedback(
                term=term,
                system="ICD-10",
                code=item.get("code", ""),
                description=item.get("description", ""),
                reference=item.get("reference", ""),
                db_path=db_path,
            )

    procs = clinical.get("procedure") or []
    proc_fallback = procs[0] if len(procs) == 1 else "; ".join(procs)
    for item in confirmed_icd9:
        term = item.get("documented_term") or ""
        if not term or term == "Coder manual entry":
            term = proc_fallback
        if term:
            record_coding_feedback(
                term=term,
                system="ICD-9",
                code=item.get("code", ""),
                description=item.get("description", ""),
                reference=item.get("reference", ""),
                db_path=db_path,
            )


def approve_case_codes(
    record_key: str,
    confirmed_icd10: List[Dict[str, Any]],
    confirmed_icd9: List[Dict[str, Any]],
    reviewer_note: str = "",
    finalize_completed: bool = False,
    db_path: Optional[pathlib.Path] = None,
) -> Dict[str, Any]:
    """Record human-confirmed ICD-10 & ICD-9 codes and transition to APPROVED / COMPLETED."""
    init_db(db_path)
    case_row = get_case(record_key, db_path=db_path)
    if not case_row:
        raise KeyError(f"Case not found: {record_key}")

    ok_card, card_errors, _ = validate_code_cardinality(confirmed_icd10, confirmed_icd9)
    if not ok_card:
        raise ValueError(f"{case_row['case_id']}: {'; '.join(card_errors)}")

    status = "COMPLETED" if finalize_completed else "APPROVED"
    confirmed_payload = {
        "icd10": confirmed_icd10,
        "icd9": confirmed_icd9,
        "reviewer_note": reviewer_note,
        "approved_at": datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec="seconds"),
    }
    summary_payload = build_coding_summary_payload([{
        "record_key": record_key,
        "case_id": case_row["case_id"],
        "confirmed_codes": confirmed_payload,
    }])

    upsert_case(
        record_key=record_key,
        doc_id=case_row["doc_id"],
        case_index=case_row["case_index"],
        case_id=case_row["case_id"],
        source_page=case_row["source_page"],
        status=status,
        confirmed_codes=confirmed_payload,
        summary=summary_payload,
        db_path=db_path,
    )

    sibling_cases = list_cases_for_document(case_row["doc_id"], db_path=db_path)
    doc_status = _derive_document_status([c["status"] for c in sibling_cases])
    update_document_status(case_row["doc_id"], doc_status, None, db_path=db_path)
    _store_case_feedback(case_row, confirmed_icd10, confirmed_icd9, db_path=db_path)

    return get_case(record_key, db_path=db_path) or {}


def batch_approve_cases(
    approvals: List[Dict[str, Any]],
    finalize_completed: bool = False,
    db_path: Optional[pathlib.Path] = None,
) -> int:
    """Approve multiple cases in a single batch and recompute document status once.

    Each item in ``approvals`` must contain:
    ``record_key``, ``confirmed_icd10``, ``confirmed_icd9``, and optional ``reviewer_note``.
    """
    init_db(db_path)
    validated_items: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
    for item in approvals:
        rkey = item["record_key"]
        case_row = get_case(rkey, db_path=db_path)
        if not case_row:
            continue
        c10 = item.get("confirmed_icd10", [])
        c9 = item.get("confirmed_icd9", [])
        ok_card, card_errors, _ = validate_code_cardinality(c10, c9)
        if not ok_card:
            raise ValueError(f"{case_row['case_id']}: {'; '.join(card_errors)}")
        validated_items.append((item, case_row))

    touched_docs = set()
    now_iso = datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec="seconds")
    status = "COMPLETED" if finalize_completed else "APPROVED"

    for item, case_row in validated_items:
        rkey = item["record_key"]
        c10 = item.get("confirmed_icd10", [])
        c9 = item.get("confirmed_icd9", [])
        confirmed_payload = {
            "icd10": item.get("confirmed_icd10", []),
            "icd9": item.get("confirmed_icd9", []),
            "reviewer_note": item.get("reviewer_note", ""),
            "approved_at": now_iso,
        }
        summary_payload = build_coding_summary_payload([{
            "record_key": rkey,
            "case_id": case_row["case_id"],
            "confirmed_codes": confirmed_payload,
        }])
        upsert_case(
            record_key=rkey,
            doc_id=case_row["doc_id"],
            case_index=case_row["case_index"],
            case_id=case_row["case_id"],
            source_page=case_row["source_page"],
            status=status,
            confirmed_codes=confirmed_payload,
            summary=summary_payload,
            db_path=db_path,
        )
        _store_case_feedback(
            case_row,
            confirmed_payload["icd10"],
            confirmed_payload["icd9"],
            db_path=db_path,
        )
        touched_docs.add(case_row["doc_id"])

    for doc_id in touched_docs:
        sibling_cases = list_cases_for_document(doc_id, db_path=db_path)
        doc_status = _derive_document_status([c["status"] for c in sibling_cases])
        update_document_status(doc_id, doc_status, None, db_path=db_path)

    return len(approvals)


def process_record(record_id: str, input_file: str, db_path: Optional[pathlib.Path] = None) -> Dict[str, Any]:
    """Backward-compatible helper for single-record execution & tests."""
    init_db(db_path)
    p = pathlib.Path(input_file)
    if not get_document(record_id, db_path=db_path):
        register_uploaded_document(
            doc_id=record_id,
            filename=p.name,
            file_type=p.suffix.lower().lstrip("."),
            file_size=p.stat().st_size if p.exists() else 0,
            file_path=str(p),
            db_path=db_path,
        )
    return process_document(record_id, input_file, db_path=db_path)


__all__ = [
    "register_uploaded_document",
    "process_document",
    "revalidate_case_with_corrections",
    "approve_case_codes",
    "batch_approve_cases",
    "process_record",
]
