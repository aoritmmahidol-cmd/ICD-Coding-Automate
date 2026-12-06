"""Skill integration layer for ICD Coding Automate.

Connects the 2 unified AI Skills aligned with the single human review gate:
1. ``icd-process-and-code``:
   - Extracts Outpatient Summary Sheet cases (PDF / TXT / JSON / Vision LLM),
     runs ``validate-opd-json.ps1`` to check completeness, analyzes clinical
     diagnoses under 1 / 12 / 20 cardinality rules, and immediately assigns
     candidate ICD-10 & ICD-9 codes over ``knowledge/V1.pdf`` and
     ``knowledge/icd-9.pdf`` for complete cases — returning ready, manual-review,
     and incomplete cases together in a single pass.
2. ``icd-summarize-and-save``:
   - Executes ``summarize-and-save.py`` to format human-approved/completed cases
     into the standardized tabular layout and export Excel/CSV/JSON/HTML files
     without external EMR API calls.
"""

from __future__ import annotations

import base64
import datetime
import json
import os
import pathlib
import re
import shutil
import subprocess
from typing import Any, Dict, List, Optional, Tuple

import pymupdf

from services.database import init_db, lookup_coding_feedback
from services.knowledge_indexer import ensure_indexes, lookup_code_entry, search_guidelines, search_icd10, search_icd9

BASE_DIR = pathlib.Path(__file__).resolve().parents[1]
WORK_DIR = BASE_DIR / "sample_data" / "runtime_artifacts"

VALIDATE_SCRIPT_CANDIDATES = [
    BASE_DIR / ".agents" / "skills" / "icd-process-and-code" / "scripts" / "validate-opd-json.ps1",
    BASE_DIR / "skills" / "icd-process-and-code" / "scripts" / "validate-opd-json.ps1",
]
PROCESS_AND_CODE_SCRIPT_CANDIDATES = [
    BASE_DIR / ".agents" / "skills" / "icd-process-and-code" / "scripts" / "process-and-code.py",
    BASE_DIR / "skills" / "icd-process-and-code" / "scripts" / "process-and-code.py",
]
ANALYZE_AND_ASSIGN_SCRIPT_CANDIDATES = PROCESS_AND_CODE_SCRIPT_CANDIDATES
ANALYZE_SCRIPT_CANDIDATES = PROCESS_AND_CODE_SCRIPT_CANDIDATES
SUMMARIZE_SCRIPT_CANDIDATES = [
    BASE_DIR / ".agents" / "skills" / "icd-summarize-and-save" / "scripts" / "summarize-and-save.py",
    BASE_DIR / "skills" / "icd-summarize-and-save" / "scripts" / "summarize-and-save.py",
]

_SCRIPT_MODULE_CACHE: Dict[str, Any] = {}

SECTION_LABELS = {
    "principal diagnosis": "principal_diagnosis",
    "comorbidity": "comorbidity",
    "complications": "complications",
    "other diagnosis": "other_diagnosis",
    "procedure": "procedure",
}

PLACEHOLDER_VALUES = {"", "-", "--", "n/a", "na", "none", "null"}

MAX_PRINCIPAL_CODES = 1
MAX_SECONDARY_CODES = 12
MAX_PROCEDURE_CODES = 20


def validate_code_cardinality(
    confirmed_icd10: List[Dict[str, Any]],
    confirmed_icd9: List[Dict[str, Any]],
) -> Tuple[bool, List[str], Dict[str, int]]:
    """Enforce Principal=1, Secondary=0..12, Procedure=0..20 rules."""
    has_explicit_role = any(
        bool(item.get("role") or item.get("source_field"))
        for item in confirmed_icd10
    )

    if not has_explicit_role:
        principal_count = 1 if len(confirmed_icd10) >= 1 else 0
        secondary_count = max(0, len(confirmed_icd10) - 1)
    else:
        principal_count = sum(
            1
            for item in confirmed_icd10
            if (item.get("role") or item.get("source_field")) == "principal_diagnosis"
        )
        secondary_count = len(confirmed_icd10) - principal_count

    procedure_count = len(confirmed_icd9)
    errors: List[str] = []

    if principal_count == 0:
        errors.append("Principal Diagnosis จะต้องมีเสมอและมีได้ 1 รหัสเท่านั้น (ปัจจุบันยังไม่มีรหัสหลัก)")
    elif principal_count > MAX_PRINCIPAL_CODES:
        errors.append(f"Principal Diagnosis มีได้ 1 รหัสเท่านั้น (ปัจจุบันเลือก {principal_count} รหัส)")

    if secondary_count > MAX_SECONDARY_CODES:
        errors.append(f"Secondary Diagnosis ต้องไม่เกิน {MAX_SECONDARY_CODES} รหัส (ปัจจุบันเลือก {secondary_count} รหัส)")

    if procedure_count > MAX_PROCEDURE_CODES:
        errors.append(f"Procedure (ICD-9) ต้องไม่เกิน {MAX_PROCEDURE_CODES} รหัส (ปัจจุบันเลือก {procedure_count} รหัส)")

    counts = {
        "principal": principal_count,
        "secondary": secondary_count,
        "procedure": procedure_count,
    }
    return (len(errors) == 0), errors, counts


def _resolve_validate_script() -> pathlib.Path:
    for candidate in VALIDATE_SCRIPT_CANDIDATES:
        if candidate.exists():
            return candidate
    raise FileNotFoundError("Cannot locate validate-opd-json.ps1 in .agents/skills or skills directory.")


def _resolve_process_and_code_script() -> pathlib.Path:
    for candidate in PROCESS_AND_CODE_SCRIPT_CANDIDATES:
        if candidate.exists():
            return candidate
    raise FileNotFoundError("Cannot locate process-and-code.py in .agents/skills or skills directory.")


_resolve_analyze_and_assign_script = _resolve_process_and_code_script
_resolve_analyze_script = _resolve_process_and_code_script


def _load_python_module(cache_key: str, script_path: pathlib.Path):
    cached = _SCRIPT_MODULE_CACHE.get(cache_key)
    if cached is not None:
        return cached
    import importlib.util

    spec = importlib.util.spec_from_file_location(cache_key, str(script_path))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Failed to load script: {script_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _SCRIPT_MODULE_CACHE[cache_key] = mod
    return mod


def _resolve_summarize_script() -> pathlib.Path:
    for candidate in SUMMARIZE_SCRIPT_CANDIDATES:
        if candidate.exists():
            return candidate
    raise FileNotFoundError("Cannot locate summarize-and-save.py in .agents/skills or skills directory.")


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec="seconds")


def _clean_line(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _is_placeholder(value: Optional[str]) -> bool:
    if value is None:
        return True
    return value.strip().lower() in PLACEHOLDER_VALUES


def _detect_thai_ocr_artifact(text: Optional[str]) -> bool:
    """Heuristic check for duplicated Thai tone marks or stray OCR prefixes."""
    if not text:
        return False
    if re.search(r"[\u0E31\u0E34-\u0E3A\u0E47-\u0E4E]{2,}", text):
        return True
    return False


def _parse_single_case_block(block: str, default_case_num: int, source_page: Optional[int]) -> Dict[str, Any]:
    lines = [ln.strip() for ln in block.splitlines() if ln.strip()]

    case_id = f"Case {default_case_num}"
    hn: Optional[str] = None
    full_name: Optional[str] = None
    gender: Optional[str] = None
    age_years: Optional[int] = None

    sections: Dict[str, List[str]] = {
        "principal_diagnosis": [],
        "comorbidity": [],
        "complications": [],
        "other_diagnosis": [],
        "procedure": [],
    }
    current_section: Optional[str] = None

    for line in lines:
        low = line.lower()

        # Skip synthetic exercise footer lines so they never leak into sections
        if "ข้อมูลสมมติ" in low and "แบบฝึกหัด" in low:
            continue

        m_case = re.match(r"(?:outpatient|opd)\s+summary\s+sheet:\s*(.+)", line, flags=re.IGNORECASE)
        if m_case:
            case_id = m_case.group(1).strip()
            current_section = None
            continue

        # Handle inline demographics row:
        # e.g. "ชื่อ-นามสกุล: นภัสสร แก้ววารี    HN: 68000001    เพศ: หญิง    อายุ: 52 ปี"
        if re.search(r"\bhn\s*:", line, flags=re.IGNORECASE) and (
            "ชื่อ-นามสกุล:" in line or "เพศ:" in line or "อายุ:" in line
        ):
            m_in_name = re.search(
                r"(?:ชื่อ-นามสกุล|patient\s*name|name)\s*:\s*(.+?)(?=\s+(?:hn|เพศ|gender|อายุ|age)\s*:|$)",
                line,
                flags=re.IGNORECASE,
            )
            if m_in_name:
                val = m_in_name.group(1).strip()
                full_name = None if _is_placeholder(val) else val

            m_in_hn = re.search(
                r"\bhn\s*:\s*(.+?)(?=\s+(?:ชื่อ-นามสกุล|patient\s*name|name|เพศ|gender|อายุ|age)\s*:|$)",
                line,
                flags=re.IGNORECASE,
            )
            if m_in_hn:
                val = m_in_hn.group(1).strip()
                hn = None if _is_placeholder(val) else val

            m_in_gender = re.search(
                r"(?:เพศ|gender)\s*:\s*(ชาย|หญิง|male|female)",
                line,
                flags=re.IGNORECASE,
            )
            if m_in_gender:
                gender = m_in_gender.group(1).strip()

            m_in_age = re.search(
                r"(?:อายุ|age)\s*:\s*(\d{1,3})\s*(ปี|เดือน|years?|months?)?",
                line,
                flags=re.IGNORECASE,
            )
            if m_in_age:
                num = int(m_in_age.group(1))
                unit = (m_in_age.group(2) or "ปี").lower()
                age_years = 0 if unit.startswith(("เดือน", "month")) else num

            current_section = None
            continue

        m_hn = re.match(r"^hn\s*:\s*(.*)$", line, flags=re.IGNORECASE)
        if m_hn:
            val = m_hn.group(1).strip()
            hn = None if _is_placeholder(val) else val
            current_section = None
            continue

        m_name = re.match(r"^(?:ชื่อ-นามสกุล|patient\s*name|name)\s*:\s*(.*)$", line, flags=re.IGNORECASE)
        if m_name:
            val = m_name.group(1).strip()
            full_name = None if _is_placeholder(val) else val
            current_section = None
            continue

        m_demo = re.match(r"^(ชาย|หญิง|male|female)\s*(?:อายุ|age)?\s*(\d{1,3})\s*(?:ปี|เดือน|years?|months?)?$", line, flags=re.IGNORECASE)
        if m_demo:
            gender = m_demo.group(1)
            age_years = 0 if ("เดือน" in low or "month" in low) else int(m_demo.group(2))
            current_section = None
            continue

        matched_heading = False
        for label, key in SECTION_LABELS.items():
            if low == label:
                current_section = key
                matched_heading = True
                break
            m_inline = re.match(rf"^{re.escape(label)}\s*:\s*(.+)$", line, flags=re.IGNORECASE)
            if m_inline:
                current_section = key
                val = m_inline.group(1).strip()
                if not _is_placeholder(val):
                    sections[key].append(val)
                matched_heading = True
                break
        if matched_heading:
            continue

        if current_section and not _is_placeholder(line):
            sections[current_section].append(line)

    principal_dx = _clean_line(" ".join(sections["principal_diagnosis"])) if sections["principal_diagnosis"] else None

    def _split_items(items: List[str]) -> List[str]:
        out: List[str] = []
        for item in items:
            for part in re.split(r"\s*;\s*", item):
                cleaned = _clean_line(part)
                if _is_placeholder(cleaned):
                    continue
                # Merge PDF line-wrapped continuations (starting with lowercase or opening paren)
                if out and re.match(r"^[a-z\(]", cleaned):
                    out[-1] = _clean_line(f"{out[-1]} {cleaned}")
                else:
                    out.append(cleaned)
        return out

    return {
        "case_id": case_id,
        "source_page": source_page,
        "hn": hn,
        "patient": {
            "full_name": full_name,
            "gender": gender,
            "age_years": age_years,
        },
        "clinical_data": {
            "principal_diagnosis": principal_dx,
            "comorbidity": _split_items(sections["comorbidity"]),
            "complications": _split_items(sections["complications"]),
            "other_diagnosis": _split_items(sections["other_diagnosis"]),
            "procedure": _split_items(sections["procedure"]),
        },
        "workflow_context": {
            "source_type": "emr_summary",
            "iteration": 1,
            "coder_additional_conditions": None,
        },
    }


def extract_cases_from_text(text: str, page_map: Optional[List[Tuple[int, str]]] = None) -> List[Dict[str, Any]]:
    """Parse one or multiple Outpatient / OPD Summary Sheet cases from extracted text."""
    split_pat = r"(?=(?:Outpatient|OPD)\s+Summary\s+Sheet:\s*Case\s+\d+)"
    if page_map:
        cases: List[Dict[str, Any]] = []
        counter = 0
        for page_num, page_text in page_map:
            blocks = re.split(split_pat, page_text, flags=re.IGNORECASE)
            blocks = [b.strip() for b in blocks if b.strip()]
            for blk in blocks:
                blk_low = blk.lower()
                if (
                    "outpatient summary sheet" not in blk_low
                    and "opd summary sheet" not in blk_low
                    and "hn:" not in blk_low
                    and "principal diagnosis" not in blk_low
                ):
                    continue
                counter += 1
                cases.append(_parse_single_case_block(blk, counter, page_num))
        if cases:
            return cases

    blocks = re.split(split_pat, text, flags=re.IGNORECASE)
    blocks = [b.strip() for b in blocks if b.strip()]
    if not blocks:
        return [_parse_single_case_block(text, 1, 1)]
    return [_parse_single_case_block(blk, idx + 1, 1) for idx, blk in enumerate(blocks)]


def _extract_image_with_llm(image_path: pathlib.Path) -> Optional[List[Dict[str, Any]]]:
    """Optional Vision LLM extraction for image inputs when backend API key is configured."""
    openai_key = os.getenv("OPENAI_API_KEY")
    if not openai_key:
        return None
    try:
        import requests

        b64 = base64.b64encode(image_path.read_bytes()).decode("ascii")
        ext = image_path.suffix.lstrip(".").lower() or "png"
        prompt = (
            "Extract Outpatient Summary Sheet records from this image as a JSON array. "
            "Each object must use keys: case_id, hn, patient {full_name, gender, age_years}, "
            "clinical_data {principal_diagnosis, comorbidity, complications, other_diagnosis, procedure}. "
            "Do not invent missing fields; use null or [] when absent."
        )
        resp = requests.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {openai_key}", "Content-Type": "application/json"},
            json={
                "model": os.getenv("OPENAI_VISION_MODEL", "gpt-4o-mini"),
                "temperature": 0,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {"type": "image_url", "image_url": {"url": f"data:image/{ext};base64,{b64}"}},
                        ],
                    }
                ],
                "response_format": {"type": "json_object"},
            },
            timeout=45,
        )
        if resp.ok:
            data = json.loads(resp.json()["choices"][0]["message"]["content"])
            if isinstance(data, dict) and "cases" in data:
                return data["cases"]
            if isinstance(data, list):
                return data
    except Exception:
        return None
    return None


def extract_cases_from_file(input_path: str) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Extract structured case records from PDF, TXT, JSON, or Image."""
    path = pathlib.Path(input_path)
    if not path.exists():
        raise FileNotFoundError(f"Input file not found: {input_path}")

    ext = path.suffix.lower()
    meta: Dict[str, Any] = {"extraction_mode": "deterministic", "ocr_warnings": []}

    if ext == ".json":
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(raw, list):
            return raw, meta
        if isinstance(raw, dict):
            if "cases" in raw:
                return list(raw["cases"]), meta
            if "validated_cases" in raw or "rejected_cases" in raw:
                return list(raw.get("validated_cases", [])) + list(raw.get("rejected_cases", [])), meta
            return [raw], meta
        raise ValueError("Unsupported JSON structure for OPD input.")

    if ext == ".txt":
        text = path.read_text(encoding="utf-8-sig")
        return extract_cases_from_text(text), meta

    if ext == ".pdf":
        doc = pymupdf.open(path)
        page_map: List[Tuple[int, str]] = []
        total_chars = 0
        for idx in range(len(doc)):
            t = doc[idx].get_text("text")
            total_chars += len(t.strip())
            page_map.append((idx + 1, t))
        if total_chars == 0:
            raise RuntimeError(
                "ไฟล์ PDF นี้เป็นภาพสแกนที่ไม่มีชั้นข้อความ (scanned image PDF) และระบบยังไม่มี OCR engine "
                "หรือ Vision API key (OPENAI_API_KEY) ใน backend กรุณากรอกข้อมูลในฟอร์มแก้ไขหรือใช้ PDF ที่มีข้อความ"
            )
        cases = extract_cases_from_text("", page_map=page_map)
        for c in cases:
            if _detect_thai_ocr_artifact(c.get("patient", {}).get("full_name")):
                meta["ocr_warnings"].append(c["case_id"])
        return cases, meta

    if ext in {".png", ".jpg", ".jpeg"}:
        llm_cases = _extract_image_with_llm(path)
        if llm_cases is not None:
            meta["extraction_mode"] = "vision_llm"
            return llm_cases, meta
        raise RuntimeError(
            "ไฟล์รูปภาพต้องการ Vision AI (OPENAI_API_KEY) หรือ OCR engine เพื่อสกัดข้อความอัตโนมัติ "
            "ขณะนี้ backend ยังไม่ได้ตั้งค่า API Key จึงไม่สามารถสกัดข้อความจากรูปภาพโดยตรงได้ "
            "(คุณสามารถกรอกข้อมูลผู้ป่วยและคำวินิจฉัยในแผงตรวจสอบเพื่อดำเนินการต่อได้)"
        )

    raise ValueError(f"Unsupported file format: {ext}")


def _validate_cases_python(cases_payload: List[Dict[str, Any]], output_path: str) -> Dict[str, Any]:
    """Cross-platform Python validation fallback matching ``validate-opd-json.ps1`` rules."""
    def _is_missing(val: Any) -> bool:
        if val is None:
            return True
        s = str(val).strip()
        return not s or s.lower() in {"-", "--", "n/a", "na", "none", "null"}

    def _to_str_array(val: Any) -> List[str]:
        if val is None:
            return []
        if isinstance(val, (list, tuple)):
            return [str(x).strip() for x in val if not _is_missing(x)]
        return [] if _is_missing(val) else [str(val).strip()]

    hn_counts: Dict[str, int] = {}
    for c in cases_payload:
        hn_val = c.get("hn") if c.get("hn") is not None else c.get("HN")
        if not _is_missing(hn_val):
            norm_hn = str(hn_val).strip()
            hn_counts[norm_hn] = hn_counts.get(norm_hn, 0) + 1

    validated_cases: List[Dict[str, Any]] = []
    rejected_cases: List[Dict[str, Any]] = []
    passed_clean = 0
    passed_warnings = 0
    failed_count = 0

    for idx, case in enumerate(cases_payload, start=1):
        errors: List[str] = []
        warnings: List[str] = []

        case_id = case.get("case_id") or f"Case {idx}"
        source_page = case.get("source_page")
        hn_raw = case.get("hn") if case.get("hn") is not None else case.get("HN")
        hn = "" if _is_missing(hn_raw) else str(hn_raw).strip()

        patient_obj = case.get("patient") or {}
        full_name = patient_obj.get("full_name", case.get("full_name"))
        gender = patient_obj.get("gender", case.get("gender"))
        age_years = patient_obj.get("age_years", case.get("age_years"))

        clinical_obj = case.get("clinical_data") or case
        pdx_raw = clinical_obj.get("principal_diagnosis", case.get("Principal Diagnosis"))
        pdx = None if _is_missing(pdx_raw) else str(pdx_raw).strip()

        comorbidity = _to_str_array(clinical_obj.get("comorbidity", case.get("Comorbidity")))
        complications = _to_str_array(clinical_obj.get("complications", case.get("Complications")))
        other_dx = _to_str_array(clinical_obj.get("other_diagnosis", case.get("Other Diagnosis")))
        procedure = _to_str_array(clinical_obj.get("procedure", case.get("Procedure")))

        wf_obj = case.get("workflow_context") or {}
        source_type = wf_obj.get("source_type") or "emr_summary"
        iteration = wf_obj.get("iteration") or 1
        coder_notes = wf_obj.get("coder_additional_conditions")

        if _is_missing(hn):
            errors.append("MISSING_REQUIRED_FIELD: HN")
        else:
            if not re.match(r"^\d{2}-\d{6}$", hn):
                warnings.append(f"INVALID_HN_FORMAT: '{hn}' does not match XX-XXXXXX")
            if hn_counts.get(hn, 0) > 1:
                warnings.append(f"DUPLICATE_HN_IN_BATCH: '{hn}' appears {hn_counts[hn]} times")

        if _is_missing(pdx):
            errors.append("MISSING_REQUIRED_FIELD: Principal Diagnosis")

        if _is_missing(gender) or age_years is None:
            warnings.append("MISSING_DEMOGRAPHICS: gender or age_years is missing")

        handoff_ready = len(errors) == 0
        if not handoff_ready:
            status = "FAIL"
        elif warnings:
            status = "PASS_WITH_WARNINGS"
        else:
            status = "PASS"

        normalized_case = {
            "case_id": case_id,
            "source_page": source_page,
            "hn": hn,
            "patient": {
                "full_name": None if _is_missing(full_name) else str(full_name).strip(),
                "gender": None if _is_missing(gender) else str(gender).strip(),
                "age_years": age_years,
            },
            "clinical_data": {
                "principal_diagnosis": pdx,
                "comorbidity": comorbidity,
                "complications": complications,
                "other_diagnosis": other_dx,
                "procedure": procedure,
            },
            "workflow_context": {
                "source_type": source_type,
                "iteration": iteration,
                "coder_additional_conditions": coder_notes,
            },
            "validation": {
                "status": status,
                "handoff_ready": handoff_ready,
                "errors": errors,
                "warnings": warnings,
            },
        }
        if handoff_ready:
            validated_cases.append(normalized_case)
            if status == "PASS_WITH_WARNINGS":
                passed_warnings += 1
            else:
                passed_clean += 1
        else:
            rejected_cases.append(normalized_case)
            failed_count += 1

    payload: Dict[str, Any] = {
        "workflow_step": "receive_and_validate_data",
        "next_step": "analyze_diagnosis_and_identify_principal_diagnosis",
        "processed_at": datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec="seconds"),
        "summary": {
            "total_cases": len(cases_payload),
            "passed": passed_clean,
            "passed_with_warnings": passed_warnings,
            "failed": failed_count,
        },
        "validated_cases": validated_cases,
        "rejected_cases": rejected_cases,
        "_validator_runtime": "python_fallback",
    }
    out_file = pathlib.Path(output_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def run_validate_cases(cases_payload: List[Dict[str, Any]], output_path: str, tag: str = "case") -> Dict[str, Any]:
    """Execute ``validate-opd-json.ps1`` on Windows or fallback cleanly to Python on macOS/Linux."""
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    extracted_json_path = WORK_DIR / f"{tag}_extracted_input.json"
    extracted_json_path.write_text(
        json.dumps({"cases": cases_payload}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    ps_exe = shutil.which("powershell") or shutil.which("pwsh")
    script = _resolve_validate_script()
    if ps_exe and script.exists():
        cmd = [
            ps_exe,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script),
            "-InputPath",
            str(extracted_json_path),
            "-OutputPath",
            str(output_path),
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            out_file = pathlib.Path(output_path)
            if proc.returncode in (0, 1) and out_file.exists():
                payload = json.loads(out_file.read_text(encoding="utf-8-sig"))
                payload["_ps_stdout"] = proc.stdout.strip()
                return payload
        except OSError:
            pass

    return _validate_cases_python(cases_payload, output_path)


def run_validate(input_path: str, output_path: str, tag: str = "upload") -> Dict[str, Any]:
    """Execute Skill 1 (``icd-receive-validate-data``) end-to-end on an uploaded document."""
    extracted_cases, meta = extract_cases_from_file(input_path)
    payload = run_validate_cases(extracted_cases, output_path, tag=tag)
    payload["_extraction_meta"] = meta
    return payload


def _build_search_queries(term: str) -> List[Tuple[str, float]]:
    """Generate weighted primary & fallback search terms without altering documented text."""
    cleaned = _clean_line(term)
    no_parens = _clean_line(re.sub(r"\([^)]*\)", "", cleaned))
    queries: List[Tuple[str, float]] = []
    if no_parens and no_parens != cleaned:
        # Primary condition outside parentheses gets full weight
        queries.append((no_parens, 1.0))
        queries.append((cleaned, 0.92))
    else:
        queries.append((cleaned, 1.0))
    for inside in re.findall(r"\(([^)]+)\)", cleaned):
        inside_clean = _clean_line(inside)
        if len(inside_clean.split()) >= 2 and inside_clean.lower() not in {"external cause", "postoperative"}:
            queries.append((inside_clean, 0.85))
    return queries


def _dedupe_candidates(candidates: List[Dict[str, Any]], source_field: str, documented_term: str) -> List[Dict[str, Any]]:
    seen: Dict[str, Dict[str, Any]] = {}
    for item in candidates:
        code = item["code"]
        raw_sc = float(item.get("_raw_score", item["confidence"]))
        enriched = {
            **item,
            "source_field": source_field,
            "documented_term": documented_term,
            "selected": item["confidence"] >= 0.55,
            "reviewer_status": "suggested",
        }
        if code not in seen or raw_sc > float(seen[code].get("_raw_score", seen[code]["confidence"])):
            seen[code] = enriched
    ranked = sorted(
        seen.values(),
        key=lambda x: (-float(x.get("_raw_score", x["confidence"])), -len(x["code"])),
    )
    for idx, c in enumerate(ranked):
        c["selected"] = idx == 0 and c["confidence"] >= 0.52
    return ranked


def _feedback_hits_for_term(
    term: str,
    kind: str,
    db_path: Optional[pathlib.Path] = None,
) -> List[Dict[str, Any]]:
    """Return high-confidence candidates learned from prior verified Coder approvals."""
    sys_name = "ICD-10" if kind == "icd10" else "ICD-9"
    learned = lookup_coding_feedback(term, sys_name, db_path=db_path)
    hits: List[Dict[str, Any]] = []
    for row in learned[:2]:
        ref = lookup_code_entry(kind, row["code"])
        if not ref:
            continue
        cnt = int(row.get("confirm_count") or 1)
        hits.append({
            "code": ref["code"],
            "description": ref["description"],
            "evidence_snippet": f"เคยได้รับการยืนยันจาก Coder ({cnt} ครั้ง) · {ref['description']}",
            "reference_source": ref["reference"].split(" (หน้า")[0],
            "reference_page": int(ref["reference"].split("หน้า ")[1].rstrip(")")) if "หน้า " in ref["reference"] else 1,
            "system": sys_name,
            "confidence": min(0.99, 0.92 + 0.02 * min(cnt, 3)),
            "matched_term": term.strip(),
        })
    return hits


def analyze_diagnosis_for_case(case_payload: Dict[str, Any]) -> Dict[str, Any]:
    """Execute clinical diagnosis analysis from Skill ``icd-process-and-code`` on a single validated case."""
    mod = _load_python_module("icd_process_and_code_script", _resolve_process_and_code_script())
    return mod.analyze_cases([case_payload])["analyzed_cases"][0]["diagnosis_analysis"]


def run_analyze_diagnosis(input_path: str, output_path: str) -> Dict[str, Any]:
    """Execute diagnosis analysis mode of Skill ``icd-process-and-code`` via subprocess."""
    import sys

    script = _resolve_process_and_code_script()
    proc = subprocess.run(
        [sys.executable, str(script), "--input", input_path, "--output", output_path, "--mode", "analyze"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"process-and-code.py failed: {proc.stderr.strip() or proc.stdout.strip()}")
    return json.loads(pathlib.Path(output_path).read_text(encoding="utf-8-sig"))


def assign_codes_for_case(
    case_payload: Dict[str, Any],
    db_path: Optional[pathlib.Path] = None,
) -> Dict[str, Any]:
    """Run Skill ``icd-process-and-code`` code lookup over ``diagnosis_analysis`` and authorized PDFs."""
    if db_path is not None:
        init_db(db_path)
    ensure_indexes(force_rebuild=False)
    clinical = case_payload.get("clinical_data") or {}
    patient = case_payload.get("patient") or {}
    wf = case_payload.get("workflow_context") or {}
    analysis = case_payload.get("diagnosis_analysis") or analyze_diagnosis_for_case(case_payload)

    context_parts = [
        str(patient.get("gender") or ""),
        str(clinical.get("principal_diagnosis") or ""),
        " ".join(clinical.get("other_diagnosis") or []),
        " ".join(clinical.get("procedure") or []),
        str(wf.get("coder_additional_conditions") or ""),
    ]
    context_text = " ".join(context_parts)

    icd10_candidates: List[Dict[str, Any]] = []
    targets = analysis.get("icd10_targets") or []
    if not targets:
        dx_fields = [
            ("principal_diagnosis", [clinical.get("principal_diagnosis")] if clinical.get("principal_diagnosis") else []),
            ("comorbidity", clinical.get("comorbidity") or []),
            ("complications", clinical.get("complications") or []),
            ("other_diagnosis", clinical.get("other_diagnosis") or []),
        ]
        targets = [
            {"term": t, "raw_term": t, "role": fname}
            for fname, tlist in dx_fields
            for t in tlist
            if t and not _is_placeholder(t)
        ]

    principal_has_strong_match = False
    for tgt in targets:
        search_term = tgt.get("term") or ""
        raw_term = tgt.get("raw_term") or search_term
        role = tgt.get("role") or "other_diagnosis"
        if not search_term or _is_placeholder(search_term):
            continue
        raw_hits: List[Dict[str, Any]] = _feedback_hits_for_term(raw_term, "icd10", db_path=db_path)
        query_list = (
            [(search_term, 1.0), (raw_term, 0.72)]
            if search_term != raw_term
            else _build_search_queries(search_term)
        )
        for q, weight in query_list:
            hits = search_icd10(q, top_k=3, min_score=0.30, context_text=context_text)
            for h in hits:
                h_copy = dict(h)
                h_copy["confidence"] = round(h["confidence"] * weight, 4)
                h_copy["_raw_score"] = round(float(h.get("_raw_score", h["confidence"])) * weight, 4)
                raw_hits.append(h_copy)
        deduped = _dedupe_candidates(raw_hits, role, raw_term)[:5]
        if role == "principal_diagnosis" and any(c["confidence"] >= 0.45 for c in deduped):
            principal_has_strong_match = True
        icd10_candidates.extend(deduped)

    icd9_candidates: List[Dict[str, Any]] = []
    procedures = [p for p in (clinical.get("procedure") or []) if p and not _is_placeholder(p)]
    missing_proc_match = False
    for proc in procedures:
        raw_hits = _feedback_hits_for_term(proc, "icd9", db_path=db_path)
        for q, weight in _build_search_queries(proc):
            hits = search_icd9(q, top_k=3, min_score=0.30, context_text=context_text)
            for h in hits:
                h_copy = dict(h)
                h_copy["confidence"] = round(h["confidence"] * weight, 4)
                h_copy["_raw_score"] = round(float(h.get("_raw_score", h["confidence"])) * weight, 4)
                raw_hits.append(h_copy)
        deduped = _dedupe_candidates(raw_hits, "procedure", proc)[:5]
        if not deduped or all(c["confidence"] < 0.45 for c in deduped):
            missing_proc_match = True
        icd9_candidates.extend(deduped)

    # Enforce code cardinality caps on automatic pre-selections:
    # Principal = max 1, Secondary = max 12, Procedure = max 20
    p_sel = 0
    s_sel = 0
    for c in icd10_candidates:
        if not c.get("selected"):
            continue
        if c.get("source_field") == "principal_diagnosis":
            if p_sel >= MAX_PRINCIPAL_CODES:
                c["selected"] = False
            else:
                p_sel += 1
        else:
            if s_sel >= MAX_SECONDARY_CODES:
                c["selected"] = False
            else:
                s_sel += 1

    proc_sel = 0
    for c in icd9_candidates:
        if not c.get("selected"):
            continue
        if proc_sel >= MAX_PROCEDURE_CODES:
            c["selected"] = False
        else:
            proc_sel += 1

    card_warnings = ((analysis.get("cardinality_limits") or {}).get("warnings")) or []
    manual_review_required = (not principal_has_strong_match) or missing_proc_match or bool(card_warnings)

    sel10 = [c["code"] for c in icd10_candidates if c.get("selected")]
    sel9 = [c["code"] for c in icd9_candidates if c.get("selected")]
    guideline_hints = search_guidelines(context_text, codes=sel10 + sel9, top_k=3)

    return {
        "case_id": case_payload.get("case_id"),
        "hn": case_payload.get("hn"),
        "clinical_data": clinical,
        "diagnosis_analysis": analysis,
        "coding": {
            "icd10": sel10,
            "icd9": sel9,
        },
        "icd10_candidates": icd10_candidates,
        "icd9_candidates": icd9_candidates,
        "guideline_hints": guideline_hints,
        "manual_review_required": manual_review_required,
        "manual_review_reason": (
            " · ".join(card_warnings)
            if card_warnings
            else (
                "ไม่พบรหัสอ้างอิงที่มีความมั่นใจเพียงพอสำหรับโรคหลักหรือหัตถการ กรุณาตรวจสอบและค้นหาเพิ่มเติมด้วยตนเอง"
                if manual_review_required
                else None
            )
        ),
        "reference_sources": ["knowledge/V1.pdf", "knowledge/icd-9.pdf", "knowledge_base/คู่มือแนวทางการตรวจสอบ-ปี2562.pdf"],
    }


def analyze_and_assign_case(
    case_payload: Dict[str, Any],
    db_path: Optional[pathlib.Path] = None,
) -> Dict[str, Any]:
    """Execute unified Skill 2 (``icd-analyze-and-assign``) on a single validated case."""
    analysis_data = case_payload.get("diagnosis_analysis") or analyze_diagnosis_for_case(case_payload)
    enriched_case = dict(case_payload)
    enriched_case["diagnosis_analysis"] = analysis_data
    return assign_codes_for_case(enriched_case, db_path=db_path)


def run_analyze_and_assign(
    input_path: str,
    output_path: str,
    db_path: Optional[pathlib.Path] = None,
) -> Dict[str, Any]:
    """Execute unified Skill 2 (``icd-analyze-and-assign``) across all ``validated_cases``."""
    in_file = pathlib.Path(input_path)
    if not in_file.exists():
        raise FileNotFoundError(f"Validation payload not found: {input_path}")
    payload = json.loads(in_file.read_text(encoding="utf-8-sig"))
    validated_cases = payload.get("validated_cases", [])

    coded_cases: List[Dict[str, Any]] = []
    manual_count = 0
    for case in validated_cases:
        coded = analyze_and_assign_case(case, db_path=db_path)
        if coded["manual_review_required"]:
            manual_count += 1
        coded_cases.append(coded)

    result = {
        "workflow_step": "analyze_and_assign",
        "next_step": "summarize_and_save",
        "processed_at": _now_iso(),
        "execution_note": (
            "Executed via unified Skill 2 runtime (icd-analyze-and-assign) over authorized PDF indexes."
        ),
        "coded_cases": coded_cases,
        "summary": {
            "total": len(validated_cases),
            "total_analyzed": len(coded_cases),
            "coded": len(coded_cases) - manual_count,
            "manual_review_required": manual_count,
        },
    }

    out_file = pathlib.Path(output_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def run_assign_codes(input_path: str, output_path: str) -> Dict[str, Any]:
    """Backward-compatible wrapper executing unified Skill 2 (``icd-analyze-and-assign``)."""
    res = run_analyze_and_assign(input_path, output_path)
    res["workflow_step"] = "assign_codes"
    pathlib.Path(output_path).write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    return res


def _load_summarize_module():
    return _load_python_module("icd_summarize_and_save_script", _resolve_summarize_script())


def run_process_and_code(
    input_path: str,
    output_path: Optional[str] = None,
    tag: str = "upload",
    db_path: Optional[pathlib.Path] = None,
) -> Dict[str, Any]:
    """Execute unified Skill 1 (``icd-process-and-code``): ingest, validate, analyze, and pre-code in one pass.

    Returns ALL cases together across 3 triage states:
    - ``PENDING_APPROVAL``: complete data + AI-assigned ICD codes ready for review
    - ``MANUAL_REVIEW_REQUIRED``: complete data + Coder input needed
    - ``INCOMPLETE_DATA``: missing required fields reported immediately alongside the rest
    """
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    val_out = WORK_DIR / f"{tag}_validation.json"
    validation_result = run_validate(input_path, str(val_out), tag=tag)

    all_cases: List[Dict[str, Any]] = []
    ready_cnt = 0
    manual_cnt = 0
    incomplete_cnt = 0

    for c in validation_result.get("validated_cases", []):
        coded = analyze_and_assign_case(c, db_path=db_path)
        triage_status = "MANUAL_REVIEW_REQUIRED" if coded.get("manual_review_required") else "PENDING_APPROVAL"
        if triage_status == "MANUAL_REVIEW_REQUIRED":
            manual_cnt += 1
        else:
            ready_cnt += 1
        all_cases.append({
            **c,
            "triage_status": triage_status,
            "diagnosis_analysis": coded.get("diagnosis_analysis"),
            "coding": coded,
        })

    for c in validation_result.get("rejected_cases", []):
        incomplete_cnt += 1
        all_cases.append({
            **c,
            "triage_status": "INCOMPLETE_DATA",
            "diagnosis_analysis": None,
            "coding": None,
        })

    all_cases.sort(key=lambda x: (x.get("source_page") or 0, str(x.get("case_id") or "")))

    result = {
        "workflow_step": "process_and_code",
        "next_step": "summarize_and_save",
        "processed_at": _now_iso(),
        "validation_summary": validation_result.get("summary", {}),
        "summary": {
            "total": len(all_cases),
            "ready_for_approval": ready_cnt,
            "manual_review_required": manual_cnt,
            "incomplete_data": incomplete_cnt,
        },
        "cases": all_cases,
    }
    if output_path:
        out_file = pathlib.Path(output_path)
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def run_summarize_and_save(
    confirmed_cases: List[Dict[str, Any]],
    output_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """Execute Skill ``icd-summarize-and-save`` on human-confirmed cases."""
    mod = _load_summarize_module()
    out_path = pathlib.Path(output_dir) if output_dir else None
    return mod.summarize_and_save(
        confirmed_cases=confirmed_cases,
        output_dir=out_path,
    )


def build_coding_summary_payload(confirmed_cases: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Build structured summary via Skill ``icd-summarize-and-save``."""
    return run_summarize_and_save(confirmed_cases)


__all__ = [
    "MAX_PRINCIPAL_CODES",
    "MAX_SECONDARY_CODES",
    "MAX_PROCEDURE_CODES",
    "validate_code_cardinality",
    "extract_cases_from_file",
    "extract_cases_from_text",
    "run_validate",
    "run_validate_cases",
    "run_process_and_code",
    "analyze_and_assign_case",
    "run_analyze_and_assign",
    "analyze_diagnosis_for_case",
    "run_analyze_diagnosis",
    "assign_codes_for_case",
    "run_assign_codes",
    "run_summarize_and_save",
    "build_coding_summary_payload",
]
