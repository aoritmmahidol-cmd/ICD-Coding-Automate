"""Unified executable Python runtime for Skill 1: icd-process-and-code.

Combines:
1. Ingestion & completeness validation (via validate-opd-json.ps1)
2. Clinical diagnosis analysis (WHO/Thai morbidity & 1 / 12 / 20 cardinality rules)
3. ICD-10 / ICD-9 reference-index code assignment for complete cases
4. Unified single-pass triage output (PENDING_APPROVAL / MANUAL_REVIEW_REQUIRED / INCOMPLETE_DATA)
"""

from __future__ import annotations

import argparse
import datetime
import json
import pathlib
import re
import sys
from typing import Any, Dict, List, Optional

CHRONIC_COMORBIDITY_KEYWORDS = (
    "hypertension",
    "diabetes",
    "asthma",
    "copd",
    "dyslipidaemia",
    "dyslipidemia",
    "hyperlipidaemia",
    "hyperlipidemia",
    "chronic kidney",
    "heart failure",
    "coronary",
    "atrial fibrillation",
    "cirrhosis",
    "hypothyroid",
    "hyperthyroid",
    "osteoarthritis",
    "rheumatoid",
    "epilepsy",
    "gout",
)

COMPLICATION_KEYWORDS = (
    "anaemia",
    "anemia",
    "hearing loss",
    "blindness",
    "angiopathy",
    "neuropathy",
    "nephropathy",
    "retinopathy",
    "abscess",
    "infection",
    "haemorrhage",
    "hemorrhage",
    "postoperative",
    "sepsis",
)

COUNSELLING_FACTOR_KEYWORDS = (
    "counselling",
    "counseling",
    "screening",
    "follow-up",
    "follow up",
    "aftercare",
    "attention to",
    "fitting and adjustment",
    "removal of",
    "change of",
    "vaccination",
    "prophylactic",
)


def _clean(text: Optional[str]) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _strip_parens(text: str) -> str:
    return _clean(re.sub(r"\([^)]*\)", "", text))


def _extract_parens(text: str) -> List[str]:
    return [_clean(x) for x in re.findall(r"\(([^)]+)\)", text) if _clean(x)]


def _classify_secondary_term(term: str) -> str:
    low = term.lower()
    if "(external cause)" in low or "adverse effect" in low or "bitten by" in low or "fall " in low or "accident" in low or "poisoning" in low:
        return "external_causes"
    if any(k in low for k in COUNSELLING_FACTOR_KEYWORDS):
        return "counselling_or_factors"
    if any(k in low for k in CHRONIC_COMORBIDITY_KEYWORDS):
        return "comorbidities"
    if any(k in low for k in COMPLICATION_KEYWORDS):
        return "complications"
    return "comorbidities"


def _analyze_case_deterministic(case_obj: Dict[str, Any]) -> Dict[str, Any]:
    clinical = case_obj.get("clinical_data") or {}
    patient = case_obj.get("patient") or {}
    wf = case_obj.get("workflow_context") or {}

    pdx = _clean(clinical.get("principal_diagnosis"))
    pdx_low = pdx.lower()
    gender = _clean(patient.get("gender"))
    age = patient.get("age_years")
    coder_note = _clean(wf.get("coder_additional_conditions"))

    comorbidities: List[str] = [_clean(x) for x in (clinical.get("comorbidity") or []) if _clean(x)]
    complications: List[str] = [_clean(x) for x in (clinical.get("complications") or []) if _clean(x)]
    external_causes: List[str] = []
    counselling_or_factors: List[str] = []

    for term in clinical.get("other_diagnosis") or []:
        t_clean = _clean(term)
        if not t_clean:
            continue
        bucket = _classify_secondary_term(t_clean)
        if bucket == "external_causes" and t_clean not in external_causes:
            external_causes.append(t_clean)
        elif bucket == "counselling_or_factors" and t_clean not in counselling_or_factors:
            counselling_or_factors.append(t_clean)
        elif bucket == "complications" and t_clean not in complications:
            complications.append(t_clean)
        elif t_clean not in comorbidities:
            comorbidities.append(t_clean)

    all_text_low = " ".join([pdx_low] + [x.lower() for x in (comorbidities + complications + external_causes + counselling_or_factors)])
    pregnancy_context = any(k in all_text_low for k in ("pregnan", "gestation", "obstetric", "postpartum", "puerper"))

    rules_applied: List[str] = []
    clinical_category = "General Outpatient Diagnosis"
    confirmed_principal = pdx

    if pregnancy_context:
        clinical_category = "Obstetric / Pregnancy Care"
        rules_applied.append("ตรวจพบบริบทการตั้งครรภ์ — ใช้เกณฑ์รหัสกลุ่มสูติกรรม (Chapter XV) ร่วมกับภาวะเฉพาะที่เป็นเหตุให้มารับบริการ")
    elif "due to " in pdx_low or external_causes:
        if any("adverse effect" in e.lower() for e in external_causes) or "inhibitor" in pdx_low or "drug" in pdx_low:
            clinical_category = "Adverse Drug Effect"
            rules_applied.append("แยกอาการแสดงหลักออกจากสาเหตุภายนอกจากยา (Adverse effect) และโรคประจำตัวต้นเหตุ")
        else:
            clinical_category = "Injury & External Cause"
            rules_applied.append("จับคู่การบาดเจ็บ/ภาวะหลักร่วมกับรหัสสาเหตุภายนอก (Chapter XX External Cause)")
    elif any(k in pdx_low for k in COUNSELLING_FACTOR_KEYWORDS):
        clinical_category = "Follow-up / Aftercare / Health Status"
        rules_applied.append("จัดกลุ่มการตรวจติดตาม/หัตถการต่อเนื่อง/คัดกรอง (Chapter XXI Z-codes) ตามเหตุผลหลักของการมาพบแพทย์")
    elif complications:
        clinical_category = "Diagnosis with Secondary Complications"
        rules_applied.append("ยืนยันโรคหลักและแยกภาวะแทรกซ้อนเป็นรหัสร่วม")
    else:
        rules_applied.append("ยืนยันคำวินิจฉัยหลักตามข้อมูลทางคลินิกที่บันทึกในเวชระเบียน")

    paren_notes = _extract_parens(pdx)
    core_pdx = _strip_parens(pdx) or pdx
    for note in paren_notes:
        n_low = note.lower()
        if any(k in n_low for k in ("screening", "follow-up", "aftercare", "counselling")):
            if note not in counselling_or_factors:
                counselling_or_factors.append(note)
            rules_applied.append(f"แยกเหตุผลประกอบในวงเล็บ '{note}' เป็นปัจจัยเสริม (Z-factor) โดยคงโรคหลัก '{core_pdx}'")
        elif "post-orif" in n_low or "postoperative" in n_low:
            rules_applied.append(f"ตรวจพบประวัติหลังผ่าตัด ({note}) เพื่อใช้พิจารณาความจำเพาะของรหัสติดตามผล")

    demo_notes: List[str] = []
    if pregnancy_context and gender in {"ชาย", "male", "Male"}:
        demo_notes.append("⚠️ พบคำวินิจฉัยกลุ่มตั้งครรภ์ในผู้ป่วยเพศชาย กรุณาตรวจสอบข้อมูลเพศหรือคำวินิจฉัย")
    elif not gender or age is None:
        demo_notes.append("ข้อมูลเพศหรืออายุไม่ครบ อาจต้องใช้ตรวจสอบความจำเพาะของรหัส ICD-10")
    else:
        demo_notes.append(f"ข้อมูลประชากรสอดคล้อง ({gender}, {age} ปี)")

    if wf.get("source_type") == "coder_resubmission" and coder_note:
        rules_applied.append(f"นำเงื่อนไขเพิ่มเติมจาก Coder มาประกอบการวิเคราะห์: {coder_note}")

    icd10_targets: List[Dict[str, str]] = []
    if pdx:
        if " due to " in pdx_low and clinical_category == "Adverse Drug Effect":
            manifestation = _clean(re.split(r"\bdue to\b", pdx, flags=re.IGNORECASE)[0])
            icd10_targets.append({"term": manifestation, "role": "principal_diagnosis", "raw_term": pdx})
        else:
            icd10_targets.append({"term": core_pdx, "role": "principal_diagnosis", "raw_term": pdx})

    for item in comorbidities:
        icd10_targets.append({"term": _strip_parens(item) or item, "role": "comorbidity", "raw_term": item})
    for item in complications:
        icd10_targets.append({"term": _strip_parens(item) or item, "role": "complication", "raw_term": item})
    for item in external_causes:
        icd10_targets.append({"term": _strip_parens(item) or item, "role": "external_cause", "raw_term": item})
    for item in counselling_or_factors:
        icd10_targets.append({"term": _strip_parens(item) or item, "role": "counselling_or_factor", "raw_term": item})

    icd9_targets = [
        {"term": _clean(p), "role": "procedure"}
        for p in (clinical.get("procedure") or [])
        if _clean(p)
    ]

    raw_secondary_count = (
        len([x for x in (clinical.get("comorbidity") or []) if _clean(x)])
        + len([x for x in (clinical.get("complications") or []) if _clean(x)])
        + len([x for x in (clinical.get("other_diagnosis") or []) if _clean(x)])
    )
    proc_count = len(icd9_targets)

    cardinality_warnings: List[str] = []
    if not pdx:
        cardinality_warnings.append("Principal Diagnosis จะต้องมีเสมอและมีได้ 1 รหัสเท่านั้น")
    if raw_secondary_count > 12:
        cardinality_warnings.append(
            f"พบ Secondary Diagnosis {raw_secondary_count} รายการ (เกณฑ์กำหนดไม่เกิน 12 รหัส)"
        )
    if proc_count > 20:
        cardinality_warnings.append(
            f"พบ Procedure {proc_count} รายการ (เกณฑ์กำหนดไม่เกิน 20 รหัส)"
        )
    rules_applied.append("เกณฑ์จำนวนรหัส: Principal Diagnosis 1 รหัสเท่านั้น · Secondary Diagnosis 0–12 รหัส · Procedure 0–20 รหัส")

    return {
        "documented_principal": pdx,
        "confirmed_principal": confirmed_principal,
        "core_condition": core_pdx,
        "clinical_category": clinical_category,
        "pregnancy_context": pregnancy_context,
        "demographics_check": demo_notes,
        "coding_rules_applied": rules_applied,
        "cardinality_limits": {
            "principal_required": 1,
            "secondary_max": 12,
            "procedure_max": 20,
            "documented_secondary_count": raw_secondary_count,
            "documented_procedure_count": proc_count,
            "warnings": cardinality_warnings,
        },
        "secondary_classification": {
            "comorbidities": comorbidities,
            "complications": complications,
            "external_causes": external_causes,
            "counselling_or_factors": counselling_or_factors,
        },
        "coder_conditions_applied": coder_note or None,
        "icd10_targets": icd10_targets,
        "icd9_targets": icd9_targets,
    }


def analyze_cases(validated_cases: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Run diagnosis analysis step across ``validated_cases``."""
    analyzed: List[Dict[str, Any]] = []
    for case in validated_cases:
        if not (case.get("validation") or {}).get("handoff_ready", True):
            continue
        enriched = dict(case)
        enriched["diagnosis_analysis"] = _analyze_case_deterministic(case)
        analyzed.append(enriched)

    return {
        "workflow_step": "analyze_diagnosis_and_identify_principal_diagnosis",
        "next_step": "assign_codes",
        "processed_at": datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec="seconds"),
        "summary": {
            "total_analyzed": len(analyzed),
        },
        "analyzed_cases": analyzed,
    }


def _ensure_project_root() -> None:
    project_root = pathlib.Path(__file__).resolve().parents[4]
    if str(project_root) not in sys.path:
        sys.path.insert(0, str(project_root))


def analyze_and_assign_cases(validated_cases: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Run diagnosis analysis + ICD-10/ICD-9 code assignment across ``validated_cases``."""
    _ensure_project_root()
    from services.skill_runner import assign_codes_for_case

    analyzed_res = analyze_cases(validated_cases)
    coded_cases: List[Dict[str, Any]] = []
    manual_count = 0
    for case in analyzed_res["analyzed_cases"]:
        coded = assign_codes_for_case(case)
        coded["diagnosis_analysis"] = case["diagnosis_analysis"]
        if coded.get("manual_review_required"):
            manual_count += 1
        coded_cases.append(coded)

    return {
        "workflow_step": "analyze_and_assign",
        "next_step": "summarize_and_save",
        "processed_at": datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec="seconds"),
        "coded_cases": coded_cases,
        "summary": {
            "total": len(validated_cases),
            "total_analyzed": len(analyzed_res["analyzed_cases"]),
            "coded": len(coded_cases) - manual_count,
            "manual_review_required": manual_count,
        },
    }


def process_and_code_payload(validation_payload: Dict[str, Any]) -> Dict[str, Any]:
    """Produce unified single-pass triage output covering complete + manual + incomplete cases."""
    _ensure_project_root()
    from services.skill_runner import assign_codes_for_case

    validated = validation_payload.get("validated_cases") or []
    rejected = validation_payload.get("rejected_cases") or []

    all_cases: List[Dict[str, Any]] = []
    ready_cnt = 0
    manual_cnt = 0
    incomplete_cnt = 0

    for c in validated:
        analysis = _analyze_case_deterministic(c)
        enriched = dict(c)
        enriched["diagnosis_analysis"] = analysis
        coded = assign_codes_for_case(enriched)
        triage_status = "MANUAL_REVIEW_REQUIRED" if coded.get("manual_review_required") else "PENDING_APPROVAL"
        if triage_status == "MANUAL_REVIEW_REQUIRED":
            manual_cnt += 1
        else:
            ready_cnt += 1
        all_cases.append({
            **enriched,
            "triage_status": triage_status,
            "coding": coded["coding"],
            "icd10_candidates": coded["icd10_candidates"],
            "icd9_candidates": coded["icd9_candidates"],
            "manual_review_required": coded["manual_review_required"],
            "manual_review_reason": coded["manual_review_reason"],
        })

    for c in rejected:
        incomplete_cnt += 1
        all_cases.append({
            **dict(c),
            "triage_status": "INCOMPLETE_DATA",
            "diagnosis_analysis": None,
            "coding": None,
            "icd10_candidates": [],
            "icd9_candidates": [],
            "manual_review_required": True,
            "manual_review_reason": "; ".join((c.get("validation") or {}).get("errors") or []),
        })

    all_cases.sort(key=lambda x: (x.get("source_page") or 0, str(x.get("case_id") or "")))
    return {
        "workflow_step": "process_and_code",
        "next_step": "summarize_and_save",
        "processed_at": datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec="seconds"),
        "cases": all_cases,
        "summary": {
            "total": len(all_cases),
            "ready_for_approval": ready_cnt,
            "manual_review_required": manual_cnt,
            "incomplete_data": incomplete_cnt,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Unified Skill 1: ingest/validate OPD cases, analyze diagnoses, and assign ICD-10/ICD-9 codes.")
    parser.add_argument("--input", required=True, help="Path to OPD file (.pdf/.txt/.json) or validated JSON")
    parser.add_argument("--output", required=True, help="Path to output JSON")
    parser.add_argument("--mode", choices=["full", "triage", "analyze"], default="triage", help="Execution mode")
    args = parser.parse_args()

    in_path = pathlib.Path(args.input)
    out_path = pathlib.Path(args.output)

    if args.mode == "analyze":
        payload = json.loads(in_path.read_text(encoding="utf-8-sig"))
        result = analyze_cases(payload.get("validated_cases", []))
        msg = f"Diagnosis analysis complete: {len(result['analyzed_cases'])} case(s) analyzed."
    elif args.mode == "full":
        payload = json.loads(in_path.read_text(encoding="utf-8-sig"))
        result = analyze_and_assign_cases(payload.get("validated_cases", []))
        msg = f"Analyze & assign complete: {len(result['coded_cases'])} case(s) processed."
    else:
        _ensure_project_root()
        if in_path.suffix.lower() == ".json":
            raw = json.loads(in_path.read_text(encoding="utf-8-sig"))
            if "validated_cases" in raw or "rejected_cases" in raw:
                val_payload = raw
            else:
                from services.skill_runner import run_validate

                val_tmp = out_path.with_name(f"{out_path.stem}_validated.json")
                val_payload = run_validate(str(in_path), str(val_tmp), tag=out_path.stem)
        else:
            from services.skill_runner import run_validate

            val_tmp = out_path.with_name(f"{out_path.stem}_validated.json")
            val_payload = run_validate(str(in_path), str(val_tmp), tag=out_path.stem)

        result = process_and_code_payload(val_payload)
        msg = (
            f"Process & code complete: {result['summary']['total']} case(s) "
            f"(ready={result['summary']['ready_for_approval']}, "
            f"manual={result['summary']['manual_review_required']}, "
            f"incomplete={result['summary']['incomplete_data']})."
        )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(msg)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
