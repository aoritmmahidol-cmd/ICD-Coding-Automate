"""Integration tests for AI Skills and authorized knowledge indexing."""

import json
import pathlib

import pytest

from services.knowledge_indexer import ensure_indexes, get_knowledge_inventory, search_guidelines, search_icd10, search_icd9
from services.skill_runner import (
    analyze_and_assign_case,
    analyze_diagnosis_for_case,
    assign_codes_for_case,
    extract_cases_from_file,
    extract_cases_from_text,
    run_analyze_and_assign,
    run_analyze_diagnosis,
    run_assign_codes,
    run_process_and_code,
    run_summarize_and_save,
    run_validate,
)

BASE_DIR = pathlib.Path(__file__).resolve().parents[1]
SAMPLE_VALID = BASE_DIR / "sample_data" / "synthetic_valid_case.txt"
SAMPLE_INCOMPLETE = BASE_DIR / "sample_data" / "synthetic_incomplete_case.txt"
SAMPLE_50_PDF = BASE_DIR / "sample_data" / "จำลองข้อมูลผู้ป่วยนอก_50เคส_EN.pdf"


def test_knowledge_indexes_exist_and_search():
    counts = ensure_indexes(force_rebuild=False)
    assert counts["icd10"] > 1000
    assert counts["icd9"] > 500

    res10 = search_icd10("Colonic polyp", top_k=3)
    assert any(r["code"] == "K63.5" for r in res10)
    assert all(r["reference_source"].endswith("V1.pdf") for r in res10)

    res9 = search_icd9("Colonoscopy", top_k=3)
    assert any(r["code"] == "45.23" for r in res9)
    assert all(r["reference_source"].endswith("icd-9.pdf") for r in res9)

    inv = get_knowledge_inventory()
    if inv["audit_2562_present"]:
        assert counts.get("guidelines", 0) > 200
        tpn_hits = search_guidelines("Total Parenteral Nutrition", codes=["99.15"], top_k=2)
        assert tpn_hits and tpn_hits[0]["page"] == 189
        assert "99.15" in tpn_hits[0]["icd9_codes"]
        assert "XXMOX" not in tpn_hits[0]["excerpt"]


def test_skill1_validate_valid_and_incomplete(tmp_path):
    out_valid = tmp_path / "valid_out.json"
    res_valid = run_validate(str(SAMPLE_VALID), str(out_valid), tag="t_valid")
    assert res_valid["summary"]["passed"] == 1
    assert res_valid["summary"]["failed"] == 0
    assert res_valid["validated_cases"][0]["hn"] == "67-010482"

    out_inc = tmp_path / "inc_out.json"
    res_inc = run_validate(str(SAMPLE_INCOMPLETE), str(out_inc), tag="t_inc")
    assert res_inc["summary"]["failed"] == 1
    errors = res_inc["rejected_cases"][0]["validation"]["errors"]
    assert "MISSING_REQUIRED_FIELD: HN" in errors
    assert "MISSING_REQUIRED_FIELD: Principal Diagnosis" in errors


def test_skill2_assign_codes_from_authorized_pdfs(tmp_path):
    val_out = tmp_path / "val.json"
    cod_out = tmp_path / "cod.json"
    run_validate(str(SAMPLE_VALID), str(val_out), tag="t_assign")
    coded = run_analyze_and_assign(str(val_out), str(cod_out))

    assert coded["workflow_step"] == "analyze_and_assign"
    assert coded["summary"]["total_analyzed"] == 1
    assert len(coded["coded_cases"]) == 1
    case0 = coded["coded_cases"][0]
    assert case0["diagnosis_analysis"]["confirmed_principal"]
    assert "K63.5" in [c["code"] for c in case0["icd10_candidates"]]
    assert "45.23" in [c["code"] for c in case0["icd9_candidates"]]
    assert "45.42" in case0["coding"]["icd9"]
    assert case0["manual_review_required"] is False

    # Backward-compatible wrapper remains functional
    compat_coded = run_assign_codes(str(val_out), str(tmp_path / "compat_cod.json"))
    assert compat_coded["workflow_step"] == "assign_codes"
    assert "45.42" in compat_coded["coded_cases"][0]["coding"]["icd9"]


def test_50_case_pdf_extraction_and_validation(tmp_path):
    if not SAMPLE_50_PDF.exists():
        pytest.skip("50-case sample PDF not present")
    out_pdf = tmp_path / "pdf50.json"
    res = run_validate(str(SAMPLE_50_PDF), str(out_pdf), tag="t_50pdf")
    assert res["summary"]["total_cases"] == 50
    assert res["summary"]["passed"] + res["summary"]["passed_with_warnings"] == 50

    # Verify wrapped multi-line procedures/diagnoses are merged cleanly
    cases, _ = extract_cases_from_file(str(SAMPLE_50_PDF))
    case5 = next(c for c in cases if c["case_id"] == "Case 5")
    assert case5["clinical_data"]["procedure"] == ["Marsupialization of Bartholin's abscess"]
    case10 = next(c for c in cases if c["case_id"] == "Case 10")
    assert case10["clinical_data"]["other_diagnosis"] == ["Bitten by dog on street during leisure activity (External cause)"]
    assert case10["clinical_data"]["procedure"] == ["Wound debridement and suture of right leg"]


def test_skill_analyze_diagnosis_classification_and_script(tmp_path):
    # Case with Adverse Drug Effect + Comorbidity + External Cause
    val_payload = {
        "validated_cases": [
            {
                "case_id": "Case 6",
                "hn": "67-038764",
                "patient": {"gender": "ชาย", "age_years": 58},
                "clinical_data": {
                    "principal_diagnosis": "Chronic cough due to ACE inhibitor",
                    "comorbidity": [],
                    "complications": [],
                    "other_diagnosis": ["Essential hypertension", "Adverse effect of ACE inhibitor"],
                    "procedure": [],
                },
                "workflow_context": {"source_type": "coder_resubmission", "iteration": 2, "coder_additional_conditions": "ยืนยันผลข้างเคียงจากยา"},
                "validation": {"status": "PASS", "handoff_ready": True, "errors": [], "warnings": []},
            },
            {
                "case_id": "Case 5",
                "hn": "67-031105",
                "patient": {"gender": "หญิง", "age_years": 28},
                "clinical_data": {
                    "principal_diagnosis": "Bartholin's abscess in pregnancy (3 months gestation)",
                    "comorbidity": [],
                    "complications": [],
                    "other_diagnosis": [],
                    "procedure": ["Marsupialization of Bartholin's abscess"],
                },
                "workflow_context": {"source_type": "emr_summary", "iteration": 1, "coder_additional_conditions": None},
                "validation": {"status": "PASS", "handoff_ready": True, "errors": [], "warnings": []},
            },
        ]
    }
    in_json = tmp_path / "validated.json"
    out_json = tmp_path / "analyzed.json"
    in_json.write_text(json.dumps(val_payload, ensure_ascii=False), encoding="utf-8")

    analyzed_res = run_analyze_diagnosis(str(in_json), str(out_json))
    assert analyzed_res["workflow_step"] == "analyze_diagnosis_and_identify_principal_diagnosis"
    assert analyzed_res["summary"]["total_analyzed"] == 2

    a6 = analyzed_res["analyzed_cases"][0]["diagnosis_analysis"]
    assert a6["clinical_category"] == "Adverse Drug Effect"
    assert "Essential hypertension" in a6["secondary_classification"]["comorbidities"]
    assert "Adverse effect of ACE inhibitor" in a6["secondary_classification"]["external_causes"]
    assert a6["coder_conditions_applied"] == "ยืนยันผลข้างเคียงจากยา"

    a5 = analyzed_res["analyzed_cases"][1]["diagnosis_analysis"]
    assert a5["pregnancy_context"] is True
    assert a5["clinical_category"] == "Obstetric / Pregnancy Care"
    assert analyze_diagnosis_for_case(val_payload["validated_cases"][0])["clinical_category"] == "Adverse Drug Effect"

    # Unified Skill 1 CLI execution (--mode full)
    full_out = tmp_path / "full_coded.json"
    import subprocess, sys
    script = BASE_DIR / ".agents" / "skills" / "icd-process-and-code" / "scripts" / "process-and-code.py"
    proc = subprocess.run(
        [sys.executable, str(script), "--input", str(in_json), "--output", str(full_out), "--mode", "full"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "Analyze & assign complete" in proc.stdout
    full_payload = json.loads(full_out.read_text(encoding="utf-8"))
    assert full_payload["workflow_step"] == "analyze_and_assign"
    assert len(full_payload["coded_cases"]) == 2
    assert analyze_and_assign_case(val_payload["validated_cases"][0])["diagnosis_analysis"]["clinical_category"] == "Adverse Drug Effect"


def test_unified_skill1_process_and_code_triage(tmp_path):
    mixed_file = tmp_path / "mixed_triage.json"
    mixed_file.write_text(
        json.dumps(
            {
                "cases": [
                    {
                        "case_id": "Case 1",
                        "hn": "67-010482",
                        "patient": {"full_name": "สมชาย", "gender": "ชาย", "age_years": 55},
                        "clinical_data": {
                            "principal_diagnosis": "Colonic polyp (screening for intestinal neoplasm)",
                            "comorbidity": [],
                            "complications": [],
                            "other_diagnosis": [],
                            "procedure": ["Colonoscopy", "Polypectomy"],
                        },
                    },
                    {
                        "case_id": "Case 2",
                        "hn": "67-020001",
                        "patient": {"full_name": "สมหญิง", "gender": "หญิง", "age_years": 40},
                        "clinical_data": {
                            "principal_diagnosis": "Zyxelonia rare syndrome X99",
                            "comorbidity": [],
                            "complications": [],
                            "other_diagnosis": [],
                            "procedure": ["Unknown experimental robot therapy"],
                        },
                    },
                    {
                        "case_id": "Case 3",
                        "hn": "",
                        "patient": {"full_name": "ไม่สมบูรณ์"},
                        "clinical_data": {
                            "principal_diagnosis": "",
                            "comorbidity": [],
                            "complications": [],
                            "other_diagnosis": [],
                            "procedure": [],
                        },
                    },
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    out_json = tmp_path / "triaged.json"
    res = run_process_and_code(str(mixed_file), str(out_json), tag="t_mixed", db_path=tmp_path / "t.db")
    assert res["workflow_step"] == "process_and_code"
    assert res["summary"] == {
        "total": 3,
        "ready_for_approval": 1,
        "manual_review_required": 1,
        "incomplete_data": 1,
    }
    by_id = {c["case_id"]: c for c in res["cases"]}
    assert by_id["Case 1"]["triage_status"] == "PENDING_APPROVAL"
    assert "K63.5" in by_id["Case 1"]["coding"]["coding"]["icd10"]
    assert by_id["Case 2"]["triage_status"] == "MANUAL_REVIEW_REQUIRED"
    assert by_id["Case 3"]["triage_status"] == "INCOMPLETE_DATA"
    assert "MISSING_REQUIRED_FIELD: HN" in by_id["Case 3"]["validation"]["errors"]


def test_skill_summarize_and_save_approved_table_and_exports(tmp_path):
    confirmed_cases = [
        {
            "record_key": "d1::case_1",
            "case_id": "Case 1",
            "hn": "67-010482",
            "status": "COMPLETED",
            "confirmed_codes": {
                "icd10": [
                    {
                        "code": "K63.5",
                        "description": "Polyp of colon",
                        "documented_term": "Colonic polyp (screening for intestinal neoplasm)",
                        "reference": "knowledge/V1.pdf (หน้า 522)",
                    }
                ],
                "icd9": [
                    {
                        "code": "45.23",
                        "description": "Colonoscopy",
                        "documented_term": "Colonoscopy",
                        "reference": "knowledge/icd-9.pdf (หน้า 130)",
                    },
                    {
                        "code": "45.42",
                        "description": "Endoscopic polypectomy of large intestine",
                        "documented_term": "Polypectomy",
                        "reference": "knowledge/icd-9.pdf (หน้า 131)",
                    },
                ],
                "reviewer_note": "Verified",
                "approved_at": "2026-12-02T22:20:00+07:00",
            },
        }
    ]
    out_dir = tmp_path / "exports"
    result = run_summarize_and_save(confirmed_cases, output_dir=str(out_dir))
    assert result["workflow_step"] == "summarize_and_save"
    assert result["skill_status"] == "ACTIVE"
    assert result["columns"] == [
        "Case", "ICD-10", "คำวินิจฉัย", "ICD-9", "หัตถการ", "สถานะ", "HN", "อ้างอิง", "หมายเหตุ", "เวลาอนุมัติ"
    ]
    rows = result["summary_rows"]
    assert len(rows) == 2
    assert rows[0]["Case"] == "Case 1"
    assert rows[0]["ICD-10"] == "K63.5"
    assert rows[0]["ICD-9"] == "45.23"
    assert rows[1]["Case"] == "Case 1"
    assert rows[1]["HN"] == "67-010482"
    assert rows[1]["สถานะ"] == "COMPLETED"
    assert rows[1]["ICD-9"] == "45.42"
    assert rows[1]["หัตถการ"] == "Polypectomy"

    assert (out_dir / "icd_coding_summary.xlsx").exists()
    assert (out_dir / "icd_coding_summary.csv").exists()
    assert (out_dir / "icd_coding_summary_report.html").exists()
    assert (out_dir / "summary_payload.json").exists()


def test_opd_summary_sheet_inline_demographics_and_footer_filtering():
    sample_text = (
        "OPD Summary Sheet: Case 044\n"
        "ชื่อ-นามสกุล: พิมพ์ชนก บุญธาร    HN: 68000044    เพศ: หญิง    อายุ: 1 เดือน\n"
        "Principal Diagnosis\n"
        "CA Lt. breast, central portion\n"
        "Comorbidity\n"
        "Bone metastasis\n"
        "Comorbidity\n"
        "For RT\n"
        "Procedure\n"
        "External beam RT (linac, photons)\n"
        "ข้อมูลสมมติส ำหรับฝึกลงรหัส | แบบฝึกหัด\n"
    )
    cases = extract_cases_from_text(sample_text, page_map=[(44, sample_text)])
    assert len(cases) == 1
    c = cases[0]
    assert c["case_id"] == "Case 044"
    assert c["hn"] == "68000044"
    assert c["patient"]["full_name"] == "พิมพ์ชนก บุญธาร"
    assert c["patient"]["gender"] == "หญิง"
    assert c["patient"]["age_years"] == 0
    assert c["clinical_data"]["principal_diagnosis"] == "CA Lt. breast, central portion"
    assert c["clinical_data"]["comorbidity"] == ["Bone metastasis", "For RT"]
    assert c["clinical_data"]["procedure"] == ["External beam RT (linac, photons)"]


def test_python_validation_fallback_cross_platform(tmp_path, monkeypatch):
    from services import skill_runner

    monkeypatch.setattr(skill_runner.shutil, "which", lambda _cmd: None)
    out_json = tmp_path / "fallback_val.json"
    res = skill_runner.run_validate_cases(
        [
            {
                "case_id": "Case 1",
                "hn": "68000001",
                "patient": {"full_name": "ทดสอบ", "gender": "ชาย", "age_years": 40},
                "clinical_data": {"principal_diagnosis": "Renal stone", "procedure": []},
            },
            {
                "case_id": "Case 2",
                "hn": "",
                "patient": {},
                "clinical_data": {"principal_diagnosis": ""},
            },
        ],
        str(out_json),
        tag="t_py_fallback",
    )
    assert res["_validator_runtime"] == "python_fallback"
    assert res["summary"]["total_cases"] == 2
    assert res["summary"]["passed_with_warnings"] == 1
    assert res["summary"]["failed"] == 1
    assert res["validated_cases"][0]["validation"]["handoff_ready"] is True
    assert "MISSING_REQUIRED_FIELD: HN" in res["rejected_cases"][0]["validation"]["errors"]
    assert "MISSING_REQUIRED_FIELD: Principal Diagnosis" in res["rejected_cases"][0]["validation"]["errors"]


