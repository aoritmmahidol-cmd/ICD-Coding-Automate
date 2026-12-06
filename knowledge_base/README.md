# Knowledge Base (ฐานความรู้ ICD-10 และ ICD-9)

โฟลเดอร์นี้เก็บเอกสารอ้างอิงมาตรฐานและไฟล์ดัชนีที่สกัดจาก PDF เพื่อใช้ค้นหารหัสอย่างรวดเร็วและแม่นยำ:

- `V1.pdf` — WHO ICD-10 Volume 1 Tabular List (ต้นฉบับอ้างอิงรหัสโรค)
- `icd-9.pdf` — ICD-9-CM Procedures (ต้นฉบับอ้างอิงรหัสหัตถการ)
- `คู่มือแนวทางการตรวจสอบ-ปี2562.pdf` — แนวทางปฏิบัติในการตรวจสอบเอกสารหลักฐานและการให้รหัส (404 หน้า · สกัดข้อความได้ 310 หน้าเนื้อหา)
- `Guideline 2017.pdf` — Standard Coding Guidelines 2017 (463 หน้า · ไฟล์ภาพสแกนล้วน 0 หน้าข้อความ จำเป็นต้องใช้ Thai OCR ก่อนสกัดดัชนีอัตโนมัติ)
- `icd10_index.json` — ดัชนีรหัส ICD-10 ที่สกัดและถอดรหัสฟอนต์จาก Tabular List ของ `V1.pdf` แล้ว
- `icd9_index.json` — ดัชนีรหัส ICD-9 ที่สกัดจาก `icd-9.pdf` แล้ว
- `audit_guidelines_index.json` — ดัชนีแนวทางการตรวจสอบและให้รหัสจาก `คู่มือแนวทางการตรวจสอบ-ปี2562.pdf`
- `coding-cardinality-rules.md` — เกณฑ์จำนวนรหัสมาตรฐาน (Principal = 1 รหัส, Secondary = 0–12 รหัส, Procedure = 0–20 รหัส)

> หากมีการอัปเดตไฟล์ PDF ต้นฉบับ สามารถสร้างดัชนีใหม่ได้ด้วยคำสั่ง:
> ```powershell
> python -c "from services.knowledge_indexer import ensure_indexes; print(ensure_indexes(force_rebuild=True))"
> ```
