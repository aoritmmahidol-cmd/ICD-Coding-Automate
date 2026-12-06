# ICD Coding Automate

เว็บแอปพลิเคชัน **ICD Coding Automate** พัฒนาด้วย **Streamlit + Python** เพื่อสนับสนุนเจ้าหน้าที่สถิติทางการแพทย์ (Coder) ในการประมวลผลเวชระเบียนผู้ป่วยนอก (Outpatient Summary Sheet) โดยเชื่อมต่อครบทั้ง **2 Skills** ตามหลัก Human-in-the-Loop พร้อมหน้าจอตรวจสอบ 2 ฝั่งสำหรับแก้ไขและอนุมัติรหัสโดยมนุษย์ และส่งออกเป็นไฟล์มาตรฐาน (ไม่เชื่อมต่อ API ระบบ EMR)

---

## โครงสร้างโปรเจค

```text
ICD Coding Automate/
├── streamlit_app.py              # หน้าหลัก + เมนูนำทางด้านซ้าย (st.navigation)
├── .streamlit/config.toml        # ธีมสีทางการแพทย์และฟอนต์ Noto Sans Thai
├── app_pages/
│   ├── dashboard.py              # ภาพรวมระบบ: KPI และกราฟวิเคราะห์สถานะ/รหัส ICD
│   ├── upload.py                 # อัปโหลดและดูเอกสาร + ประวัติรายการเอกสารในระบบ
│   └── coding.py                 # หน้าจอตรวจสอบ 2 ฝั่ง (ซ้าย: ตัวเคส | ขวา: Control Panel) + สรุปและส่งออก
├── components/
│   ├── ui_helpers.py             # ป้ายสถานะ ตัวกรองสถานะ และตัวช่วยนำทาง
│   ├── file_upload.py            # จัดการการอัปโหลดและบันทึกไฟล์ต้นฉบับอย่างปลอดภัย
│   ├── document_viewer.py        # แสดงตัวอย่าง PDF / รูปภาพ / ข้อความ
│   ├── batch_workbench.py        # ตารางรวมแก้ไขและอนุมัติหลายเคสพร้อมกัน
│   ├── validation_panel.py       # แสดงผลตรวจสอบข้อมูล + แก้ไขข้อมูลที่ยืนยันแล้ว (ไม่ทับต้นฉบับ)
│   ├── coding_table.py           # Control Panel: เกณฑ์ THCC, ค้นหารหัส, แก้ไข ICD-10/ICD-9 และ Approve
│   └── summary_panel.py          # ตารางสรุปผลตามสกิล icd-summarize-and-save + ปุ่มส่งออกไฟล์
├── services/
│   ├── database.py               # SQLite persistence + ตาราง coding_feedback (ไม่เก็บข้อมูลระบุตัวตน)
│   ├── knowledge_indexer.py      # สร้างดัชนีและค้นหารหัสจาก V1.pdf, icd-9.pdf และคู่มือปี 2562
│   ├── skill_runner.py           # ตัวเชื่อมทั้ง 2 Skills (รองรับ PowerShell บน Windows และ Python fallback บน macOS/Linux)
│   └── workflow_controller.py    # ควบคุมสถานะ Workflow และบันทึก Feedback จากการอนุมัติ
├── .agents/skills/               # Skills ทั้ง 2 ขั้นตอน (และสำเนาใน skills/)
│   ├── icd-process-and-code/
│   └── icd-summarize-and-save/
├── knowledge/                    # เอกสารอ้างอิงมาตรฐาน (V1.pdf, icd-9.pdf)
├── knowledge_base/               # ดัชนีความรู้ที่สกัดแล้ว (icd10_index.json, icd9_index.json, audit_guidelines_index.json)
├── sample_data/                  # ไฟล์ข้อมูลสังเคราะห์สำหรับทดสอบ
├── tests/                        # ชุดทดสอบอัตโนมัติ (pytest)
└── requirements.txt
```

---

## Skills ทั้ง 2 ขั้นตอนและฐานความรู้

1. **`icd-process-and-code`** (รับไฟล์ + ตรวจความครบถ้วน + วิเคราะห์คำวินิจฉัย + กำหนดรหัส ICD-10/ICD-9 ในรอบเดียว)
   - แยกเคสและสกัดฟิลด์จาก PDF (`pymupdf`), TXT หรือ JSON แล้วตรวจสอบความครบถ้วน (`HN`, `Principal Diagnosis`) ผ่าน `validate-opd-json.ps1` (บน Windows) หรือ Python validator อัตโนมัติ (บน macOS/Linux)
   - รัน `.agents/skills/icd-process-and-code/scripts/process-and-code.py` เพื่อวิเคราะห์โรคหลัก/โรคร่วม/ภาวะแทรกซ้อน/สาเหตุภายนอก/ปัจจัยเสริม (Z-factors) พร้อมจับคู่รหัสจากดัชนีใน `knowledge_base/` (`icd10_index.json`, `icd9_index.json`, `audit_guidelines_index.json`) และ `coding_feedback`
   - **เกณฑ์จำนวนรหัสมาตรฐาน** (`knowledge_base/coding-cardinality-rules.md`): Principal Diagnosis ต้องมีเสมอ **1 รหัสเท่านั้น**, Secondary Diagnosis มี **0–12 รหัส**, และ Procedure (ICD-9) มี **0–20 รหัส**
   - **การทำงานฝั่ง Coder (Split Checkpoint)**: หน้าจอแบ่งเป็น 2 ฝั่ง (**ซ้าย:** ตัวเคสและเอกสาร PDF พร้อมแก้ไข `user_corrections` โดยไม่ทับ `original_extracted`, **ขวา:** Control Panel ตรวจเกณฑ์ THCC ค้นหา/แก้ไขรหัส ICD-10 และ ICD-9 ให้ถูกต้องก่อนกด `Approve`)
2. **`icd-summarize-and-save`** (สรุปผลและส่งออกไฟล์หลัง Coder อนุมัติ)
   - รันสคริปต์ `.agents/skills/icd-summarize-and-save/scripts/summarize-and-save.py` จัดรูปตารางสรุปผลและส่งออกเฉพาะไฟล์มาตรฐาน ได้แก่ **Excel (`.xlsx`)**, **CSV**, **JSON** และ **รายงานพิมพ์ HTML** (ไม่เชื่อมต่อ API ระบบ EMR)

---

## วิธีติดตั้งและรันใช้งาน (Windows / macOS / Linux)

ต้องใช้ **Python 3.10 – 3.12** และติดตั้งแพ็กเกจจาก `requirements.txt`:

```bash
# 1. เข้าไปที่โฟลเดอร์โปรเจค
cd "ICD Coding Automate"

# 2. ติดตั้งแพ็กเกจที่จำเป็น
python -m pip install -r requirements.txt

# 3. (ทางเลือก) ตรวจความพร้อมระบบทั้งหมดด้วย pytest
python -m pytest -v

# 4. เปิดเว็บแอปพลิเคชัน Streamlit
python -m streamlit run streamlit_app.py --server.port 8501
```

เปิดเบราว์เซอร์ที่ `http://localhost:8501` แล้วเลือกเอกสารที่นำเข้าแล้วจากแถบด้านข้าง หรือไปที่เมนู **อัปโหลดและดูเอกสาร** เพื่อโหลดไฟล์ทดสอบมาตรฐาน (50 เคส PDF) / อัปโหลดไฟล์เวชระเบียนเพิ่มเติมได้ทันที

> **หมายเหตุสำหรับไฟล์รูปภาพ (`.png`, `.jpg`):** หากต้องการให้ Vision AI อ่านข้อความจากรูปภาพอัตโนมัติ ให้ตั้งค่า `OPENAI_API_KEY` ใน Environment Variable ก่อนรัน `streamlit run streamlit_app.py` (หากไม่มี API Key สามารถใช้งานกับ PDF ที่มีข้อความ, TXT, JSON หรือกรอกข้อมูลในฟอร์มแก้ไขฝั่งซ้ายได้ตามปกติ)
