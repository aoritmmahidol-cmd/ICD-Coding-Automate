---
name: icd-summarize-and-save
description: >-
  Final workflow skill for ICD Coding Automate (`summarize_and_save`). Takes
  human-approved/completed cases with confirmed ICD-10 and ICD-9 codes, formats
  them into the exact approved tabular layout (1 row per diagnosis/procedure
  grouped by Case), computes coding statistics, and generates export files
  (Excel .xlsx, CSV, printable HTML report, and structured JSON) without
  connecting to any external EMR API.
---

# สรุปผลและส่งออกการให้รหัส (Summarize and Export Confirmed ICD Codes)

Skill ขั้นตอนสุดท้าย (**ขั้นตอนที่ 2**) ของ workflow **ICD Coding Automate** ทำหน้าที่รับเฉพาะเคสที่ได้รับการตรวจสอบและยืนยันรหัสโดยเจ้าหน้าที่สถิติ (Coder) แล้ว (`APPROVED` หรือ `COMPLETED`) เพื่อ:
1. จัดรูปแบบตารางสรุปผลให้เหมือนตารางข้อมูลที่ Coder อนุมัติ (แยกบรรทัดตามคำวินิจฉัยและหัตถการเรียงตาม Case: `Case`, `ICD-10`, `คำวินิจฉัย`, `ICD-9`, `หัตถการ`, `สถานะ`, `HN`, `อ้างอิง`, `หมายเหตุ`, `เวลาอนุมัติ`)
2. สรุปสถิติจำนวนเคสและรหัส ICD-10 / ICD-9 ที่ยืนยันแล้ว
3. สร้างไฟล์ส่งออกมาตรฐานเฉพาะรูปแบบไฟล์ (`.xlsx`, `.csv`, `.html`, `.json`) โดย**ไม่เชื่อมต่อ API ระบบ EMR**
4. คงเกณฑ์จำนวนรหัสต่อเคส: Principal Diagnosis = 1 รหัสเท่านั้น, Secondary Diagnosis = 0–12 รหัส, Procedure = 0–20 รหัส

---

## การรันสคริปต์ (Python)

```powershell
python ".agents/skills/icd-summarize-and-save/scripts/summarize-and-save.py" --input "<confirmed.json>" --output-dir "<export_dir>"
```

## โครงสร้าง Output (`summary_payload.json`)

- `workflow_step`: `"summarize_and_save"`
- `summary_rows`: รายการแถวตารางที่พร้อมแสดงผล/ส่งออก (เหมือนตารางที่อนุมัติ)
- `statistics`: จำนวนเคสทั้งหมด, จำนวนรหัส ICD-10 / ICD-9 และอันดับรหัสที่พบบ่อย
- `export_formats`: `["xlsx", "csv", "json", "html"]`
