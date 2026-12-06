"""Workflow state transition, error handling, and chat safety tests."""

import pathlib

import pytest

import pandas as pd

from components.batch_workbench import evaluate_batch_completion_readiness
from components.ui_helpers import filter_cases_by_query
from services.chat_controller import add_chat_message, generate_assistant_reply, get_chat_history
from services.database import get_case, get_document, lookup_coding_feedback
from services.knowledge_indexer import lookup_code_entry
from services.skill_runner import assign_codes_for_case, validate_code_cardinality
from services.workflow_controller import (
    approve_case_codes,
    batch_approve_cases,
    process_record,
    revalidate_case_with_corrections,
)

BASE_DIR = pathlib.Path(__file__).resolve().parents[1]
SAMPLE_VALID = BASE_DIR / "sample_data" / "synthetic_valid_case.txt"
SAMPLE_INCOMPLETE = BASE_DIR / "sample_data" / "synthetic_incomplete_case.txt"


def test_incomplete_to_revalidation_to_approved_and_completed(tmp_path):
    db_path = tmp_path / "wf.db"
    res = process_record("doc_inc", str(SAMPLE_INCOMPLETE), db_path=db_path)
    assert res["status"] == "INCOMPLETE_DATA"
    rkey = res["cases"][0]["record_key"]

    # Provide verified corrections and revalidate
    updated = revalidate_case_with_corrections(
        rkey,
        {
            "hn": "67-099999",
            "clinical_data": {
                "principal_diagnosis": "Phimosis",
                "procedure": ["Circumcision"],
            },
        },
        db_path=db_path,
    )
    assert updated["status"] == "PENDING_APPROVAL"
    # Original AI extraction must remain preserved and untouched
    assert updated["original_extracted"]["hn"] == ""
    assert updated["user_corrections"]["hn"] == "67-099999"

    # Human confirmation -> APPROVED -> COMPLETED
    approved = approve_case_codes(
        rkey,
        confirmed_icd10=[{"code": "N47", "description": "Redundant prepuce, phimosis and paraphimosis"}],
        confirmed_icd9=[{"code": "64.0", "description": "Circumcision"}],
        reviewer_note="Verified by coder",
        finalize_completed=True,
        db_path=db_path,
    )
    assert approved["status"] == "COMPLETED"
    assert approved["summary"]["total_confirmed_cases"] == 1
    assert get_document("doc_inc", db_path=db_path)["status"] == "COMPLETED"


def test_manual_review_routing_when_no_supported_code(tmp_path):
    db_path = tmp_path / "manual.db"
    custom_txt = tmp_path / "unknown_dx.txt"
    custom_txt.write_text(
        "Outpatient Summary Sheet: Case 1\n"
        "HN: 67-111222\n"
        "Principal Diagnosis: Zxqvqwerty unknown condition xyzzy\n"
        "Procedure: Qwertyuiop unknown procedure\n",
        encoding="utf-8",
    )
    res = process_record("doc_manual", str(custom_txt), db_path=db_path)
    assert res["status"] == "MANUAL_REVIEW_REQUIRED"
    assert res["cases"][0]["coding"]["manual_review_required"] is True


def test_error_handling_for_missing_file_and_unreadable_image(tmp_path):
    db_path = tmp_path / "err.db"
    res_missing = process_record("doc_missing", str(tmp_path / "does_not_exist.pdf"), db_path=db_path)
    assert res_missing["status"] == "ERROR"
    assert get_document("doc_missing", db_path=db_path)["status"] == "ERROR"

    img_file = tmp_path / "scan.png"
    img_file.write_bytes(b"\x89PNG\r\n\x1a\n")
    res_img = process_record("doc_img", str(img_file), db_path=db_path)
    assert res_img["status"] == "ERROR"


def test_chat_per_case_isolation_and_no_auto_modification(tmp_path):
    db_path = tmp_path / "chat.db"
    res = process_record("doc_chat", str(SAMPLE_INCOMPLETE), db_path=db_path)
    case_row = res["cases"][0]
    rkey = case_row["record_key"]

    # User sends verified HN via chat -> assistant proposes action, does NOT mutate DB
    reply = generate_assistant_reply(case_row, "HN: 67-888888", lang="th")
    assert reply["suggested_action"] is not None
    assert reply["suggested_action"]["type"] == "apply_correction_and_revalidate"

    # Verify DB record is unchanged until explicit confirmation
    unchanged = get_case(rkey, db_path=db_path)
    assert unchanged["status"] == "INCOMPLETE_DATA"
    assert unchanged["user_corrections"] is None

    # Per-case chat history isolation
    add_chat_message(rkey, "user", "Explain validation", db_path=db_path)
    add_chat_message("other::case_1", "user", "Other case msg", db_path=db_path)
    assert len(get_chat_history(rkey, db_path=db_path)) == 1
    assert len(get_chat_history("other::case_1", db_path=db_path)) == 1


def test_batch_approve_multiple_cases_at_once(tmp_path):
    db_path = tmp_path / "batch.db"
    batch_txt = tmp_path / "two_cases.txt"
    batch_txt.write_text(
        "Outpatient Summary Sheet: Case 1\n"
        "HN: 67-010482\n"
        "Principal Diagnosis: Phimosis\n"
        "Procedure: Circumcision\n"
        "Outpatient Summary Sheet: Case 2\n"
        "HN: 67-038764\n"
        "Principal Diagnosis: Essential hypertension\n"
        "Procedure:\n",
        encoding="utf-8",
    )
    res = process_record("doc_batch", str(batch_txt), db_path=db_path)
    assert len(res["cases"]) == 2
    ref = lookup_code_entry("icd10", "I10")
    assert ref is not None and ref["code"] == "I10"

    count = batch_approve_cases(
        [
            {
                "record_key": res["cases"][0]["record_key"],
                "confirmed_icd10": [{"code": "N47", "description": "Phimosis"}],
                "confirmed_icd9": [{"code": "64.0", "description": "Circumcision"}],
                "reviewer_note": "Batch OK",
            },
            {
                "record_key": res["cases"][1]["record_key"],
                "confirmed_icd10": [{"code": "I10", "description": ref["description"]}],
                "confirmed_icd9": [],
                "reviewer_note": "Batch OK",
            },
        ],
        finalize_completed=True,
        db_path=db_path,
    )
    assert count == 2
    assert get_document("doc_batch", db_path=db_path)["status"] == "COMPLETED"


def test_coder_feedback_learning_and_completion_lock(tmp_path):
    db_path = tmp_path / "fb.db"
    sample_txt = tmp_path / "case_fb.txt"
    sample_txt.write_text(
        "Outpatient Summary Sheet: Case 1\n"
        "HN: 67-010482\n"
        "Principal Diagnosis: Colonic polyp (screening for intestinal neoplasm)\n"
        "Procedure: Colonoscopy\n",
        encoding="utf-8",
    )
    res1 = process_record("doc_fb_1", str(sample_txt), db_path=db_path)
    rkey1 = res1["cases"][0]["record_key"]

    # Coder corrects ICD-10 to K63.5 and approves -> stored in coding_feedback
    approve_case_codes(
        rkey1,
        confirmed_icd10=[{"code": "K63.5", "description": "Polyp of colon", "documented_term": "Colonic polyp (screening for intestinal neoplasm)"}],
        confirmed_icd9=[{"code": "45.23", "description": "Colonoscopy", "documented_term": "Colonoscopy"}],
        db_path=db_path,
    )
    learned = lookup_coding_feedback("Colonic polyp (screening for intestinal neoplasm)", "ICD-10", db_path=db_path)
    assert learned and learned[0]["code"] == "K63.5"

    # Next case with same clinical text should prioritize Coder-verified K63.5
    res2 = process_record("doc_fb_2", str(sample_txt), db_path=db_path)
    selected_icd10 = res2["cases"][0]["coding"]["coding"]["icd10"]
    assert "K63.5" in selected_icd10

    # Completion readiness lock checks
    df_locked = pd.DataFrame([
        {"_rkey": "k1", "อนุมัติ": True, "ICD-10": "K63.5", "ICD-9": "", "หัตถการ": "Colonoscopy", "หมายเหตุ": ""},
    ])
    ok_locked, reason = evaluate_batch_completion_readiness(df_locked, {"k1": {"status": "MANUAL_REVIEW_REQUIRED"}})
    assert ok_locked is False and reason != ""

    df_ready = pd.DataFrame([
        {"_rkey": "k1", "อนุมัติ": True, "ICD-10": "K63.5", "ICD-9": "45.23", "หัตถการ": "Colonoscopy", "หมายเหตุ": ""},
    ])
    ok_ready, _ = evaluate_batch_completion_readiness(df_ready, {"k1": {"status": "PENDING_APPROVAL"}})
    assert ok_ready is True


def test_hn_search_filter():
    cases = [
        {
            "case_id": "Case 1",
            "original_extracted": {"hn": "67-010482", "patient": {"full_name": "สมชาย"}, "clinical_data": {"principal_diagnosis": "Phimosis"}},
            "user_corrections": None,
        },
        {
            "case_id": "Case 2",
            "original_extracted": {"hn": "", "patient": {"full_name": "สมหญิง"}, "clinical_data": {"principal_diagnosis": "Hypertension"}},
            "user_corrections": {"hn": "67-099999"},
        },
    ]
    assert len(filter_cases_by_query(cases, "67-010482")) == 1
    assert len(filter_cases_by_query(cases, "010482")) == 1
    assert len(filter_cases_by_query(cases, "67099999")) == 1
    assert filter_cases_by_query(cases, "67-999111") == []


def test_code_cardinality_rules_and_enforcement(tmp_path):
    # 1) Direct cardinality validator: 0 principal -> invalid
    ok_zero, errs_zero, _ = validate_code_cardinality([], [])
    assert ok_zero is False
    assert errs_zero

    # 2) Direct cardinality validator: 2 principals -> invalid
    ok_two_pdx, errs_two_pdx, _ = validate_code_cardinality(
        [
            {"code": "K63.5", "role": "principal_diagnosis"},
            {"code": "Z12.1", "role": "principal_diagnosis"},
        ],
        [],
    )
    assert ok_two_pdx is False
    assert errs_two_pdx

    # 3) Boundary valid: exactly 1 principal + 12 secondary + 20 procedures -> valid
    sec_12 = [{"code": f"E11.{i % 9}", "role": "comorbidity"} for i in range(12)]
    proc_20 = [{"code": f"45.{10 + i}", "role": "procedure"} for i in range(20)]
    ok_bound, errs_bound, counts_bound = validate_code_cardinality(
        [{"code": "K63.5", "role": "principal_diagnosis"}, *sec_12],
        proc_20,
    )
    assert ok_bound is True
    assert errs_bound == []
    assert counts_bound == {"principal": 1, "secondary": 12, "procedure": 20}

    # 4) Exceeding secondary (>12) or procedure (>20) -> invalid
    ok_sec13, _, _ = validate_code_cardinality(
        [{"code": "K63.5", "role": "principal_diagnosis"}, *sec_12, {"code": "I10", "role": "other_diagnosis"}],
        [],
    )
    assert ok_sec13 is False
    ok_proc21, _, _ = validate_code_cardinality(
        [{"code": "K63.5", "role": "principal_diagnosis"}],
        [*proc_20, {"code": "45.42", "role": "procedure"}],
    )
    assert ok_proc21 is False

    # 5) Backend approval rejects cardinality violations
    db_path = tmp_path / "card.db"
    res = process_record("doc_card", str(SAMPLE_VALID), db_path=db_path)
    rkey = res["cases"][0]["record_key"]
    with pytest.raises(ValueError, match="Principal Diagnosis"):
        approve_case_codes(rkey, [], [], db_path=db_path)
    with pytest.raises(ValueError, match="Principal Diagnosis"):
        approve_case_codes(
            rkey,
            [
                {"code": "K63.5", "role": "principal_diagnosis"},
                {"code": "Z12.1", "role": "principal_diagnosis"},
            ],
            [],
            db_path=db_path,
        )
    with pytest.raises(ValueError, match="Secondary Diagnosis"):
        approve_case_codes(
            rkey,
            [{"code": "K63.5", "role": "principal_diagnosis"}, *sec_12, {"code": "I10", "role": "other_diagnosis"}],
            [],
            db_path=db_path,
        )
    with pytest.raises(ValueError, match="Procedure"):
        approve_case_codes(
            rkey,
            [{"code": "K63.5", "role": "principal_diagnosis"}],
            [*proc_20, {"code": "45.42", "role": "procedure"}],
            db_path=db_path,
        )

    # 6) Batch readiness enforces Principal=1 / Secondary<=12 / Procedure<=20
    df_two_pdx = pd.DataFrame([
        {"_rkey": "k1", "อนุมัติ": True, "ICD-10": "K63.5, Z12.1", "ICD-9": "", "หัตถการ": "", "หมายเหตุ": ""},
    ])
    ok_batch_two, _ = evaluate_batch_completion_readiness(df_two_pdx, {"k1": {"status": "PENDING_APPROVAL"}})
    assert ok_batch_two is False

    # 7) AI assign_codes_for_case enforces selection caps and flags manual review when documented > limits
    over_case = {
        "case_id": "Case-Card",
        "hn": "67-888888",
        "patient": {"gender": "Male"},
        "clinical_data": {
            "principal_diagnosis": "Phimosis",
            "comorbidity": [f"Essential hypertension {i}" for i in range(14)],
            "complications": [],
            "other_diagnosis": [],
            "procedure": [f"Colonoscopy {i}" for i in range(22)],
        },
    }
    coded_over = assign_codes_for_case(over_case, db_path=db_path)
    assert coded_over["manual_review_required"] is True
    assert len(coded_over["coding"]["icd10"]) <= 13
    assert len(coded_over["coding"]["icd9"]) <= 20


def test_cross_platform_document_path_resolution(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Stored Windows or relative uploads/ paths must resolve across OSes."""
    from components.document_viewer import get_document_preview
    from services import database as db_mod

    uploads_dir = tmp_path / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    target = uploads_dir / "demo_opd.txt"
    target.write_text("HN: 67-000111\nPrincipal Diagnosis: Acute gastritis", encoding="utf-8")

    monkeypatch.setattr(db_mod, "BASE_DIR", tmp_path)

    # 1) Relative portable path
    resolved_rel = db_mod.resolve_document_path("uploads/demo_opd.txt")
    assert resolved_rel == target

    # 2) Foreign Windows absolute path (e.g. saved on Windows PC, opened on Linux Cloud)
    foreign_win = r"C:\Users\another_user\Desktop\ICD Coding Automate\uploads\demo_opd.txt"
    resolved_win = db_mod.resolve_document_path(foreign_win)
    assert resolved_win == target

    # 3) Document preview helper works seamlessly with the foreign path
    preview = get_document_preview(foreign_win)
    assert preview["filename"] == "demo_opd.txt"
    assert preview["size"] > 0



