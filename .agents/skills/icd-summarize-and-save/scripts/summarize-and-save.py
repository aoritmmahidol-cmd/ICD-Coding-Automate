"""Executable Python runtime for Skill: icd-summarize-and-save (file export only)."""

from __future__ import annotations

import argparse
import csv
import datetime
import html
import io
import json
import pathlib
from collections import Counter
from typing import Any, Dict, List, Optional


SUMMARY_COLUMNS = [
    "Case",
    "ICD-10",
    "คำวินิจฉัย",
    "ICD-9",
    "หัตถการ",
    "สถานะ",
    "HN",
    "อ้างอิง",
    "หมายเหตุ",
    "เวลาอนุมัติ",
]


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec="seconds")


def _clean_text(val: Any) -> str:
    if val is None:
        return ""
    s = str(val).strip()
    return "" if s.lower() in {"nan", "none", "null"} else s


def build_summary_rows(confirmed_cases: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Expand confirmed cases into the exact multi-row structure used in the approved table."""
    rows: List[Dict[str, Any]] = []
    for case in confirmed_cases:
        case_id = _clean_text(case.get("case_id")) or "Case"
        hn = _clean_text(case.get("hn")) or "—"
        status = _clean_text(case.get("status")) or "APPROVED"
        conf = case.get("confirmed_codes") or {}
        icd10_items = conf.get("icd10") or []
        icd9_items = conf.get("icd9") or []
        note = _clean_text(conf.get("reviewer_note")) or "—"
        approved_at = _clean_text(conf.get("approved_at"))
        if approved_at and "T" in approved_at:
            approved_at = approved_at[:19].replace("T", " ")

        clinical = case.get("clinical_data") or {}
        if not icd10_items and clinical.get("principal_diagnosis"):
            dx_pairs = [("", _clean_text(clinical.get("principal_diagnosis")), "")]
        else:
            dx_pairs = [
                (
                    _clean_text(x.get("code")),
                    _clean_text(x.get("documented_term")) or _clean_text(x.get("description")),
                    _clean_text(x.get("reference")),
                )
                for x in icd10_items
            ]

        if not icd9_items and (clinical.get("procedure") or []):
            proc_pairs = [("", _clean_text(p), "") for p in (clinical.get("procedure") or []) if _clean_text(p)]
        else:
            proc_pairs = [
                (
                    _clean_text(x.get("code")),
                    _clean_text(x.get("documented_term")) or _clean_text(x.get("description")),
                    _clean_text(x.get("reference")),
                )
                for x in icd9_items
            ]

        num_rows = max(len(dx_pairs), len(proc_pairs), 1)
        for idx in range(num_rows):
            c10, dx_term, ref10 = dx_pairs[idx] if idx < len(dx_pairs) else ("", "", "")
            c9, proc_term, ref9 = proc_pairs[idx] if idx < len(proc_pairs) else ("", "", "")
            refs = [r for r in (ref10, ref9) if r]
            rows.append({
                "Case": case_id,
                "ICD-10": c10,
                "คำวินิจฉัย": dx_term,
                "ICD-9": c9,
                "หัตถการ": proc_term,
                "สถานะ": status,
                "HN": hn,
                "อ้างอิง": " | ".join(refs) or "—",
                "หมายเหตุ": note,
                "เวลาอนุมัติ": approved_at,
            })
    return rows


def build_summary_csv_bytes(summary_rows: List[Dict[str, Any]]) -> bytes:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=SUMMARY_COLUMNS)
    writer.writeheader()
    for row in summary_rows:
        writer.writerow({col: row.get(col, "") for col in SUMMARY_COLUMNS})
    return buf.getvalue().encode("utf-8-sig")


def build_summary_excel_bytes(summary_rows: List[Dict[str, Any]]) -> Optional[bytes]:
    try:
        import openpyxl
        from openpyxl.styles import Alignment, Font, PatternFill
    except ImportError:
        return None

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "ICD Coding Summary"

    header_fill = PatternFill(start_color="0F766E", end_color="0F766E", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF")

    ws.append(SUMMARY_COLUMNS)
    for col_idx in range(1, len(SUMMARY_COLUMNS) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for row in summary_rows:
        ws.append([row.get(col, "") for col in SUMMARY_COLUMNS])

    for col_idx, col_name in enumerate(SUMMARY_COLUMNS, start=1):
        max_len = max([len(col_name)] + [len(str(r.get(col_name, ""))) for r in summary_rows])
        ws.column_dimensions[openpyxl.utils.get_column_letter(col_idx)].width = min(max(max_len + 4, 12), 48)

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def build_summary_html(summary_payload: Dict[str, Any]) -> str:
    rows = summary_payload.get("summary_rows") or []
    stats = summary_payload.get("statistics") or {}
    trs: List[str] = []
    for row in rows:
        tds = "".join(f"<td>{html.escape(str(row.get(col, '')))}</td>" for col in SUMMARY_COLUMNS)
        trs.append(f"<tr>{tds}</tr>")
    headers = "".join(f"<th>{html.escape(col)}</th>" for col in SUMMARY_COLUMNS)
    return (
        "<html><head><meta charset='utf-8'><title>ICD Coding Summary</title>"
        "<style>"
        "body{font-family:'Noto Sans Thai',sans-serif;padding:24px;color:#0f172a;}"
        "h2{color:#0f766e;margin-bottom:4px;}"
        ".meta{color:#475569;font-size:13px;margin-bottom:16px;}"
        "table{border-collapse:collapse;width:100%;font-size:13px;}"
        "th,td{border:1px solid #cbd5e1;padding:8px 10px;text-align:left;vertical-align:top;}"
        "th{background:#0f766e;color:#ffffff;}"
        "tr:nth-child(even){background:#f8fafc;}"
        "</style></head><body>"
        "<h2>ICD Coding Automate — รายงานสรุปผลการให้รหัส (Coding Summary)</h2>"
        f"<div class='meta'>สร้างเมื่อ: {html.escape(str(summary_payload.get('generated_at', '')))} | "
        f"จำนวนเคส: {stats.get('total_cases', 0)} | "
        f"รหัส ICD-10 รวม: {stats.get('total_icd10_codes', 0)} | "
        f"รหัส ICD-9 รวม: {stats.get('total_icd9_codes', 0)}</div>"
        f"<table><thead><tr>{headers}</tr></thead><tbody>{''.join(trs)}</tbody></table>"
        "</body></html>"
    )


def summarize_and_save(
    confirmed_cases: List[Dict[str, Any]],
    output_dir: Optional[pathlib.Path] = None,
) -> Dict[str, Any]:
    """Run final skill: generate approved-table rows, statistics, and export files."""
    rows = build_summary_rows(confirmed_cases)

    c10_counter: Counter = Counter()
    c9_counter: Counter = Counter()
    approved_cnt = 0
    completed_cnt = 0
    for c in confirmed_cases:
        if c.get("status") == "COMPLETED":
            completed_cnt += 1
        else:
            approved_cnt += 1
        conf = c.get("confirmed_codes") or {}
        for x in conf.get("icd10") or []:
            if x.get("code"):
                c10_counter[x["code"]] += 1
        for x in conf.get("icd9") or []:
            if x.get("code"):
                c9_counter[x["code"]] += 1

    now_iso = _now_iso()
    payload: Dict[str, Any] = {
        "workflow_step": "summarize_and_save",
        "skill_name": "icd-summarize-and-save",
        "skill_status": "ACTIVE",
        "generated_at": now_iso,
        "total_confirmed_cases": len(confirmed_cases),
        "columns": SUMMARY_COLUMNS,
        "summary_rows": rows,
        "statistics": {
            "total_cases": len(confirmed_cases),
            "approved_cases": approved_cnt,
            "completed_cases": completed_cnt,
            "total_icd10_codes": sum(c10_counter.values()),
            "total_icd9_codes": sum(c9_counter.values()),
            "top_icd10": [{"code": k, "count": v} for k, v in c10_counter.most_common(10)],
            "top_icd9": [{"code": k, "count": v} for k, v in c9_counter.most_common(10)],
        },
        "confirmed_cases": confirmed_cases,
        "export_formats": ["xlsx", "csv", "json", "html"],
    }

    if output_dir is not None:
        out = pathlib.Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)
        (out / "summary_payload.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        (out / "icd_coding_summary.csv").write_bytes(build_summary_csv_bytes(rows))
        xlsx_bytes = build_summary_excel_bytes(rows)
        if xlsx_bytes is not None:
            (out / "icd_coding_summary.xlsx").write_bytes(xlsx_bytes)
        (out / "icd_coding_summary_report.html").write_text(build_summary_html(payload), encoding="utf-8")

    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description="Summarize and export human-confirmed ICD cases.")
    parser.add_argument("--input", required=True, help="Path to confirmed cases JSON")
    parser.add_argument("--output-dir", required=True, help="Directory to write summary exports")
    args = parser.parse_args()

    in_path = pathlib.Path(args.input)
    raw = json.loads(in_path.read_text(encoding="utf-8-sig"))
    confirmed_cases = raw.get("confirmed_cases", raw if isinstance(raw, list) else [])
    result = summarize_and_save(
        confirmed_cases=confirmed_cases,
        output_dir=pathlib.Path(args.output_dir),
    )
    print(f"Summary generated: {result['total_confirmed_cases']} case(s), {len(result['summary_rows'])} row(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
