import pathlib
import sys

BASE_DIR = pathlib.Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from services.skill_runner import run_assign_codes, run_validate

input_path = BASE_DIR / "sample_data" / "จำลองข้อมูลผู้ป่วยนอก_50เคส_EN.pdf"
validation_output = BASE_DIR / "sample_data" / "validation_test.json"

try:
    val_res = run_validate(str(input_path), str(validation_output))
    print("Validation completed. Keys:", list(val_res.keys()))
except Exception as e:
    print("Validation error:", e)

if validation_output.exists():
    try:
        coding_output = BASE_DIR / "sample_data" / "coding_test.json"
        cod_res = run_assign_codes(str(validation_output), str(coding_output))
        print("Assign codes completed. Keys:", list(cod_res.keys()))
    except Exception as e:
        print("Assign codes error:", e)
else:
    print("No validation output to feed into assign-codes")
