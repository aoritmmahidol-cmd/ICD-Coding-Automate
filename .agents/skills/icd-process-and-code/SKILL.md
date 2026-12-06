---
name: icd-process-and-code
description: >-
  Unified Step-1 skill for ICD Coding Automate. Receives Outpatient Summary Sheet
  files (PDF, image, TXT, JSON, or Coder resubmissions), validates required fields
  (HN and Principal Diagnosis), analyzes clinical diagnoses under WHO/Thai morbidity
  and cardinality rules (Principal = 1, Secondary = 0–12, Procedure = 0–20), and
  immediately assigns candidate ICD-10 and ICD-9 codes with PDF evidence for complete
  cases while flagging manual-review and incomplete cases together in one pass.
---

# รับข้อมูล ตรวจสอบความครบถ้วน วิเคราะห์โรค และกำหนดรหัส ICD (`icd-process-and-code`)

Skill ขั้นตอนที่ **1** ของ workflow **ICD Coding Automate** (รวมขั้นตอนรับไฟล์ ตรวจสอบความสมบูรณ์ วิเคราะห์คำวินิจฉัย และกำหนดรหัส ICD-10 / ICD-9 เบื้องต้นไว้ในรอบเดียว) อยู่ระหว่าง:
- **ต้นทาง (Upstream Input)**:
  1. **เจ้าหน้าที่ธุรการ**: อัปโหลดหน้าสรุปเวชระเบียนผู้ป่วยนอก (Outpatient Summary Sheet — PDF, รูปภาพ, TXT, JSON แบบ 1 เคสหรือ Batch)
  2. **เจ้าหน้าที่สถิติ (Coder) [Retry Loop]**: แก้ไขข้อมูลที่ขาด/เพิ่มเงื่อนไขทางคลินิกแล้วส่งประมวลผลใหม่
- **ปลายทาง (Downstream Triage Output → Coder & `icd-summarize-and-save`)**: แสดงผลรวมทุกเคสพร้อมกันในครั้งเดียวเป็น 3 กลุ่ม:
  1. **ข้อมูลสมบูรณ์ + AI รู้รหัส (`PENDING_APPROVAL`)**: เติมรหัส ICD-10 / ICD-9 พร้อมหลักฐาน PDF ให้ทันที รอ Coder ตรวจยืนยัน
  2. **ข้อมูลสมบูรณ์ + AI ไม่มั่นใจ (`MANUAL_REVIEW_REQUIRED`)**: แจ้งเตือนจุดที่ต้องตรวจสอบเพื่อให้ Coder กรอก/เลือกเอง
  3. **ข้อมูลไม่สมบูรณ์ (`INCOMPLETE_DATA`)**: แจ้งฟิลด์บังคับที่ขาด (`HN`, `Principal Diagnosis`) พร้อมกันทันทีเพื่อแก้ไขและประมวลผลซ้ำ

ดูแผนภาพ Workflow แบบ 2 สกิลและ JSON Schema ใน [workflow-and-schema.md](./references/workflow-and-schema.md)

---

## 1. เกณฑ์การสกัดและตรวจสอบความสมบูรณ์ (Data Extraction & Validation)

1. **Required Fields (Blocking Error เมื่อขาด)**:
   - `hn`: รหัสผู้ป่วย ต้องไม่ว่างหรือเป็น placeholder (`-`, `N/A`, `None`, `null`) → หากขาดแจ้ง `MISSING_REQUIRED_FIELD: HN`
   - `principal_diagnosis`: คำวินิจฉัยหลัก ต้องไม่ว่าง → หากขาดแจ้ง `MISSING_REQUIRED_FIELD: Principal Diagnosis`
2. **Non-Blocking Warnings**:
   - `INVALID_HN_FORMAT`, `DUPLICATE_HN_IN_BATCH`, `MISSING_DEMOGRAPHICS`, `SUSPECTED_OCR_ARTIFACT`
3. **Deterministic Validation Check (PowerShell)**:
   ```powershell
   powershell -ExecutionPolicy Bypass -File ".agents/skills/icd-process-and-code/scripts/validate-opd-json.ps1" -InputPath "<extracted.json>"
   ```

---

## 2. เกณฑ์การวิเคราะห์คำวินิจฉัยและจำนวนรหัสต่อเคส

1. **เกณฑ์จำนวนรหัสมาตรฐานต่อ 1 เคส (Cardinality Rules)**:
   - **Principal Diagnosis (ICD-10)**: ต้องมีเสมอ และมีได้ **1 รหัสเท่านั้น** (`= 1`)
   - **Secondary Diagnosis** (`Comorbidity`, `Complications`, `Other Diagnosis`, `External Cause`, `Counselling / Factor`): อาจไม่มีเลย หรือมีหลายรหัสก็ได้ แต่ **ต้องไม่เกิน 12 รหัส** (`0–12`)
   - **Procedure (ICD-9)**: อาจไม่มี หรือมีหลายรหัสก็ได้ แต่ **ต้องไม่เกิน 20 รหัส** (`0–20`)
2. **กฎการวิเคราะห์ทางคลินิก**:
   - ยืนยันโรคหลักจาก `clinical_data.principal_diagnosis` และแยกข้อความบริบทในวงเล็บ (เช่นคัดกรอง/ติดตามผล/หลังผ่าตัด) โดยคงข้อความต้นฉบับไว้
   - **กลุ่มสูติกรรม (Obstetric / Pregnancy)**: จัดหมวดหมู่ให้ใช้รหัส Chapter XV (`O`-chapter) ร่วมกับภาวะเฉพาะ
   - **อาการไม่พึงประสงค์จากยา (Adverse Drug Effect)**: แยกอาการแสดงหลัก (`manifestation`) ออกจากสาเหตุภายนอกจากยา (`external_cause`) และโรคประจำตัวต้นเหตุ
   - จำแนก `other_diagnosis` เป็น `comorbidities`, `complications`, `external_causes`, `counselling_or_factors`
   - นำ `coder_additional_conditions` (กรณี `coder_resubmission`) มาบังคับใช้ในการวิเคราะห์

---

## 3. การกำหนดรหัส ICD-10 / ICD-9 จากฐานความรู้มาตรฐาน

- **ใช้เอกสารอ้างอิงที่อนุญาตเท่านั้น**:
  - ICD-10 (Thai): [V1.pdf](../../../knowledge/V1.pdf) (สำเนา `resources/V1_compressed.pdf`, ดัชนี `knowledge_base/icd10_index.json`)
  - ICD-9 (Thai): [icd-9.pdf](../../../knowledge/icd-9.pdf) (สำเนา `resources/icd-9.pdf`, ดัชนี `knowledge_base/icd9_index.json`)
- สำหรับเคสที่สมบูรณ์ (`handoff_ready == true`) ระบบจะวิเคราะห์และจับคู่รหัสพร้อมเลขหน้า/ข้อความหลักฐานทันที (ร่วมกับประวัติ `coding_feedback` จาก Coder) โดยคุมไม่เกินโควตา `1 / ≤12 / ≤20`

---

## 4. การรันสคริปต์ (Python)

```powershell
python ".agents/skills/icd-process-and-code/scripts/process-and-code.py" --input "<opd_file_or_json>" --output "<triaged_coded.json>"
```

- รับได้ทั้งไฟล์เวชระเบียนต้นฉบับ (`.pdf`, `.txt`, `.json`) หรือไฟล์ `validated.json`
- รองรับ `--mode full` (ค่าเริ่มต้น: ตรวจ + วิเคราะห์ + กำหนดรหัสครบชุด), `--mode analyze` และ `--mode triage`
