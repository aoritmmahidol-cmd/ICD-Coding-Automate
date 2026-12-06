# Workflow Context & Handoff Schema

เอกสารอ้างอิงนี้สรุปโครงสร้าง Workflow จากแผนภาพระบบ **ICD Coding Automate** การจับคู่ฟิลด์จาก **Outpatient Summary Sheet** และโครงสร้าง JSON มาตรฐานสำหรับส่งต่อให้ `SKILL.md` ถัดไป

---

## 1. ภาพรวม Workflow ทั้งระบบ (3 Swimlanes)

```mermaid
flowchart TD
    subgraph S1["เจ้าหน้าที่ธุรการ"]
        Start(["เริ่ม"]) --> PrintEMR["พิมพ์หน้าสรุปเวชระเบียนผู้ป่วยนอก<br/>จากระบบ EMR"]
    end

    subgraph S2["เจ้าหน้าที่สถิติ (Coder)"]
        Join((" "))
        CoderFallback["สรุปรหัสโรค (ICD-10) และรหัสหัตถการ (ICD-9)<br/>ลงในเวชระเบียนผู้ป่วยนอก"]
        CoderVerify["ตรวจสอบความถูกต้อง"]
        AllCorrect{"ข้อมูลถูกต้อง<br/>ทั้งหมด"}
        AddCondition["ระบุเงื่อนไขเพิ่มเติมและ<br/>เริ่มต้นกำหนดรหัสโรคใหม่"]
    end

    subgraph S3["ICD Coding Automate"]
        Step1["1. รับไฟล์ ตรวจความสมบูรณ์ วิเคราะห์โรค และเติมรหัส ICD<br/>(icd-process-and-code)"]
        Triage{"สรุปผลรวม 3 กลุ่ม<br/>ให้ Coder ตรวจทีเดียว"}
        AutoSummary["2. สรุปตารางและส่งออกไฟล์<br/>(icd-summarize-and-save)"]
        EndNode(["จบ"])
    end

    PrintEMR --> Join
    AddCondition --> Join
    Join --> Step1
    Step1 --> Triage
    Triage -->|"ครบถ้วน + AI รู้ / ไม่รู้รหัส / ไม่สมบูรณ์"| CoderVerify
    CoderVerify --> AllCorrect
    AllCorrect -->|Yes| AutoSummary
    AutoSummary --> EndNode
    AllCorrect -->|No| AddCondition
```

### จุดเชื่อมต่อสำคัญของ Skill นี้ (Step 1)
1. **Input จาก `เจ้าหน้าที่ธุรการ`**: `source_type = "emr_summary"` — ข้อมูลดิบจาก Outpatient Summary Sheet
2. **Input จาก `เจ้าหน้าที่สถิติ (Coder)` (Loop-back)**: `source_type = "coder_resubmission"` — เกิดขึ้นเมื่อ Coder แก้ไขข้อมูลที่ขาดหรือระบุเงื่อนไขเพิ่มเติม (`coder_additional_conditions`) แล้วสั่งประมวลผลซ้ำ
3. **Unified Single-Pass Triage Output**: ส่งออกครบทั้ง 3 กลุ่มพร้อมกัน (`ready_for_approval` พร้อมรหัส AI, `manual_review_required` รอ Coder กรอก, `incomplete_data` พร้อมฟิลด์ที่ขาด) เพื่อตรวจสอบในหน้าเดียวก่อนส่งต่อไปยัง Skill 2 (`icd-summarize-and-save`)

---

## 2. การจับคู่ฟิลด์จาก Outpatient Summary Sheet

อ้างอิงจากแบบฟอร์ม `Outpatient Summary Sheet: Case <N>` (ตาราง 3 คอลัมน์):

| ตำแหน่งในแบบฟอร์ม | ชื่อฟิลด์ต้นฉบับ | Key ใน JSON | บังคับ | หมายเหตุการแปลงข้อมูล |
| :--- | :--- | :--- | :---: | :--- |
| แถบหัวเรื่องสีน้ำเงิน | `Outpatient Summary Sheet: Case X` | `case_id` | No | เก็บเป็น `"Case X"` หรือรหัสอ้างอิงหน้า |
| แถวข้อมูลผู้ป่วย (ซ้าย) | `HN: XX-XXXXXX` | `hn` | **Yes** | ตัดคำนำหน้า `HN:` และ whitespace ออก เหลือเฉพาะรหัส เช่น `"67-010482"` |
| แถวข้อมูลผู้ป่วย (กลาง) | `ชื่อ-นามสกุล: ...` | `patient.full_name` | No | ตัดคำนำหน้า `ชื่อ-นามสกุล:` และตรวจแก้ Thai OCR artifact ถ้ามี |
| แถวข้อมูลผู้ป่วย (ขวา) | `<เพศ> อายุ <N> ปี` | `patient.gender`, `patient.age_years` | No | แยกเพศ (`ชาย`/`หญิง`) และตัวเลขอายุเป็น integer |
| แถวที่ 1 ของตาราง | `Principal Diagnosis` | `clinical_data.principal_diagnosis` | **Yes** | รวมบรรทัดที่ตัดคำให้เป็นข้อความเดียวที่สมบูรณ์ |
| แถวที่ 2 ของตาราง | `Comorbidity` | `clinical_data.comorbidity` | No | แปลงเป็น array of strings (ว่าง = `[]`) |
| แถวที่ 3 ของตาราง | `Complications` | `clinical_data.complications` | No | แปลงเป็น array of strings (ว่าง = `[]`) |
| แถวที่ 4 ของตาราง | `Other Diagnosis` | `clinical_data.other_diagnosis` | No | แยกเป็นรายการใน array (รักษาข้อความ `(External cause)` ไว้ครบถ้วน) |
| แถวที่ 5 ของตาราง | `Procedure` | `clinical_data.procedure` | No | แยกเป็นรายการใน array; คงลำดับตามเอกสาร |
| คอลัมน์ขวาสุด (ว่าง) | *(ช่องลงรหัส ICD)* | `coding_slot_status` | No | ในขั้น Input จะว่าง (`"empty"`) เพื่อรอเติมในขั้นตอนถัดไป |

---

## 3. กฎการตรวจสอบความครบถ้วน (Validation Rules)

### 3.1 Required Fields (Blocking — ถ้าไม่ผ่านต้องปฏิเสธการส่งต่อ)

| Error Code | เงื่อนไขที่ตรวจ | ผลลัพธ์ |
| :--- | :--- | :--- |
| `MISSING_REQUIRED_FIELD: HN` | ไม่มีฟิลด์ `hn`, เป็น `null`, สตริงว่าง, หรือมีแต่เครื่องหมาย placeholder (`-`, `N/A`, `None`) | `status = "FAIL"`, `handoff_ready = false` |
| `MISSING_REQUIRED_FIELD: Principal Diagnosis` | ไม่มีฟิลด์ `principal_diagnosis`, เป็น `null`, สตริงว่าง, หรือ placeholder | `status = "FAIL"`, `handoff_ready = false` |

### 3.2 Quality & Consistency Checks (Non-Blocking Warnings)

| Warning Code | เงื่อนไขที่ตรวจ | ผลลัพธ์ |
| :--- | :--- | :--- |
| `INVALID_HN_FORMAT` | `hn` มีค่าแต่ไม่ตรงรูปแบบ `^\d{2}-\d{6}$` | `status = "PASS_WITH_WARNINGS"`, `handoff_ready = true` |
| `DUPLICATE_HN_IN_BATCH` | พบ `hn` ซ้ำในชุดข้อมูล Batch เดียวกัน | `status = "PASS_WITH_WARNINGS"`, `handoff_ready = true` |
| `MISSING_DEMOGRAPHICS` | ขาด `patient.gender` หรือ `patient.age_years` | `status = "PASS_WITH_WARNINGS"`, `handoff_ready = true` |
| `SUSPECTED_OCR_ARTIFACT` | พบตัวอักษรไทยผิดรูป/ซ้ำจาก OCR ใน `patient.full_name` หรือข้อความอื่น | `status = "PASS_WITH_WARNINGS"`, `handoff_ready = true` |

---

## 4. Handoff JSON Schema (สำหรับ `SKILL.md` ถัดไป)

Skill ถัดไป (**`icd-analyze-and-assign`**) จะรับ JSON object ตามโครงสร้างนี้:

```json
{
  "workflow_step": "receive_and_validate_data",
  "next_step": "analyze_diagnosis_and_identify_principal_diagnosis",
  "processed_at": "2026-11-28T14:10:00+07:00",
  "summary": {
    "total_cases": 50,
    "passed": 50,
    "passed_with_warnings": 0,
    "failed": 0
  },
  "validated_cases": [
    {
      "case_id": "Case 1",
      "source_page": 1,
      "hn": "67-010482",
      "patient": {
        "full_name": "นายสมชาย วงศ์สุวรรณ",
        "gender": "ชาย",
        "age_years": 55
      },
      "clinical_data": {
        "principal_diagnosis": "Colonic polyp (screening for intestinal neoplasm)",
        "comorbidity": [],
        "complications": [],
        "other_diagnosis": [],
        "procedure": [
          "Colonoscopy",
          "Polypectomy"
        ]
      },
      "workflow_context": {
        "source_type": "emr_summary",
        "iteration": 1,
        "coder_additional_conditions": null
      },
      "validation": {
        "status": "PASS",
        "handoff_ready": true,
        "errors": [],
        "warnings": []
      }
    }
  ],
  "rejected_cases": []
}
```

### ข้อกำหนดสำหรับ Skill ถัดไป (Downstream Contract)
1. อ่านเฉพาะรายการใน `validated_cases` (หรือกรอง `validation.handoff_ready == true`)
2. ใช้ `clinical_data.principal_diagnosis` เป็นข้อมูลตั้งต้นในการวิเคราะห์โรคหลัก และพิจารณาบริบทร่วมจาก `other_diagnosis` (เช่น External cause, Comorbidity/underlying disease ที่แพทย์เขียนปนมาใน Other Diagnosis), `comorbidity`, `complications`, `procedure`, และ `patient.gender` / `patient.age_years`
3. หาก `workflow_context.source_type == "coder_resubmission"` ต้องนำ `workflow_context.coder_additional_conditions` มาใช้เป็นเงื่อนไขบังคับในการวิเคราะห์คำวินิจฉัยใหม่
