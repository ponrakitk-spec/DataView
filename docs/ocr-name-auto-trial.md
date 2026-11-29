# ทดลอง PaddleOCR อ่านชื่อจากกรอบที่ระบบหาเอง

การทดลองแยกจากโปรแกรม ใช้ภาพสังเคราะห์ development 72 ใบ (seed 20261129) ไม่ได้ใช้ validation, holdout หรือบัตรจริง OCR ของแอปไม่เปลี่ยน

## ผล

ไม่ดีขึ้นและถดถอย จึงไม่ควรนำค่านี้เข้าแอป

| ชื่อ (72 ใบ) | ตรงทั้งช่อง | ความใกล้เคียง | ช่องว่าง |
|---|---|---|---|
| OCR เดิมของแอป | 54 | 97.2% | 1 |
| Paddle อย่างเดียว (ผ่านตัวกรองชื่อเดิม) | 0 | 6.7% | 59 |
| ข้อเสนอ: ใช้ Paddle เมื่อผ่านตัวกรอง ไม่เช่นนั้นใช้ชื่อเดิม | 46 | 86.2% | 1 |

- เทียบกับเดิม: ได้ถูกเพิ่ม 0 ใบ และที่เคยถูกกลายเป็นผิด 8 ใบ
- เลขบัตร 72/72 และที่อยู่ 24/72 เท่าเดิม ค่าของสองช่องไม่เปลี่ยนแม้แต่ใบเดียว
- หากรอบพบและมีภาพตัดครบ 72 ใบ (กรอบแถวชื่อ 60, แถบกว้างสำรอง 12) Paddle อ่านได้ข้อความทั้ง 72 ใบ ตัวกรองรับ 13 ใบ ที่เหลือ 59 ใบใช้ชื่อเดิม ไม่มี error
- เวลาเฉลี่ยต่อภาพ: เดิม 2.20 วินาที, Paddle เพิ่ม 0.10 วินาที โหลดโมเดลครั้งแรก 1.7 วินาที RAM สูงสุดของส่วน Paddle ราว 413 MB (ไม่ได้วัด RAM ของ OCR เดิม)

ตัวเลข 63/72 จาก [การเทียบตัวอ่าน](ocr-engine-comparison.md) มาจากกรอบเฉลยที่ตัดพอดีค่าชื่อ ใช้แทนผลของเส้นทางอัตโนมัตินี้ไม่ได้

## สิ่งที่เห็นจากภาพตัด (ข้อสันนิษฐาน ยังไม่ได้พิสูจน์ด้วยการทดลองแยก)

- กรอบแถวชื่อรวมคำกำกับ "ชื่อตัวและชื่อสกุล" และมีขอบบนล่างกว้าง ตัวอักษรจึงเล็กเมื่อย่อเข้าตัวอ่านแบบบรรทัดเดียว คำกำกับที่อ่านเพี้ยนทำให้ตัวกรองปฏิเสธ
- แถบสำรอง 12 ใบ ตัวอย่างที่เปิดดู (ภาพเอียง) ครอบบริเวณหัวบัตรและเลขบัตร ไม่ใช่บรรทัดชื่อ

## ค่าที่ประกาศก่อนวัด (ค่าเดียว ไม่ได้ปรับตามผล)

- ภาพตัด: ภาพแรกที่ `readCardText` ส่งให้ Tesseract สำหรับชื่อ (แถวชื่อ หรือแถบสำรอง) ตามขนาดจริงของแอป
- ตัวอ่าน: `th_PP-OCRv5_mobile_rec` อย่างเดียว, CPU 4 threads, oneDNN ปิด
- ตัวกรอง: `extractNameLine` และ `withoutCardTitle` เดิม โดยค่า located ตามกติกาของแอป ถ้าผลว่างใช้ชื่อเดิม ชื่อยังต้องให้ผู้ใช้ตรวจเสมอ

## วิธีดักภาพตัดและข้อจำกัด

- `ocr-name-auto-trial.mjs` build หน้าจอเดสก์ท็อปลง `WORK/ui` โดยแทรกจุดสังเกต 2 จุดใน `card-text.ts` ตอน build เท่านั้น ไม่แก้ไฟล์ source พิกัด ค่า หรือการเรียก Tesseract
- รันใน Microsoft Edge แบบ headless ไม่ใช่ WebView2 ใน EXE ผลชื่อ เลขบัตร และที่อยู่ของเส้นทางเดิมตรงกับ EXE ของ source เดียวกันครบ 72/72
- `plan.json` ของการทดลองมีเฉพาะ id, path และ hash ของภาพ ส่วนคำตอบถูกอ่านตอนให้คะแนนเท่านั้น
- เวลาของข้อเสนอคือเวลา OCR เดิมบวกเวลา Paddle ต่อภาพ ไม่รวมการส่งภาพตัดระหว่างโปรแกรม

## ทำซ้ำ

ต้องมีชุดสังเคราะห์, `desktop/ui-dist` ที่ build แล้ว และ `build/ocr-engine-comparison/vp` กับ `models-paddle` ใช้โฟลเดอร์ใหม่ทุกครั้ง

```powershell
$w = 'build/ocr-name-auto-trial/work'
$d = 'build/ocr-synthetic/seed-20261129'
.\.venv-desktop\Scripts\python.exe -X utf8 -m desktop.ocr_name_auto_trial plan $d $w
node desktop/ocr-name-auto-trial.mjs capture $w
$env:HF_HUB_OFFLINE = '1'; $env:PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK = 'True'
build/ocr-engine-comparison/vp/Scripts/python.exe -X utf8 -m desktop.ocr_name_auto_trial predict $w build/ocr-engine-comparison/models-paddle build/ocr-name-auto-trial/predictions.json
node desktop/ocr-name-auto-trial.mjs parse $w build/ocr-name-auto-trial/predictions.json build/ocr-name-auto-trial/parsed.json
.\.venv-desktop\Scripts\python.exe -X utf8 -m desktop.ocr_name_auto_trial score $d $w build/ocr-name-auto-trial/predictions.json build/ocr-name-auto-trial/parsed.json
```

รายงานตัวเลขและ hash อยู่ใน [reports/ocr-name-auto-trial.json](reports/ocr-name-auto-trial.json)
