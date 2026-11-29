# ชุดทดสอบ OCR สังเคราะห์

ข้อมูลทุกอย่างในชุดนี้แต่งขึ้น ไม่ใช้ภาพบัตร PDF หรือข้อมูลบุคคลจริง ผลคะแนนบอกพฤติกรรมของ OCR บนแบบจำลองเท่านั้น ใช้รับรองความแม่นยำบนบัตรจริงไม่ได้

## สร้างและวัด

รันจาก root ด้วย Node.js 24 ต้องมี Microsoft Edge, `web/node_modules`, `desktop/node_modules` และ `.venv-desktop` ผลอยู่ใต้ `build/` ซึ่ง Git ignore ไว้ ใช้ path ใหม่ทุกครั้ง

```powershell
$d = 'build/ocr-synthetic/seed-20261129'
node desktop/generate-ocr-synthetic.mjs $d --seed 20261129
node desktop/benchmark-ocr-synthetic.mjs text $d "$d/text-baseline.json"
node desktop/benchmark-ocr-synthetic.mjs images $d release/DataView.exe "$d/results-baseline.json"
.\.venv-desktop\Scripts\python.exe -B -X utf8 -m desktop.ocr_benchmark report $d "$d/results-baseline.json"
node --test desktop/test-ocr-synthetic.mjs
```

## ชุดข้อมูล

- ภาพ 120 ใบ จาก 20 แบบ แบบละ 6 สภาพ: `clear`, `small` (ย่อเหลือ 45%), `skew` (เอียง 2.5–4.5 องศา), `faint` (จาง), `blur` (เบลอ 1.6px), `compressed` (JPEG คุณภาพ 0.2)
- แบ่งทั้งแบบเข้าชุดเดียว: development 12 แบบ (72 ภาพ), validation 4 แบบ (24), holdout 4 แบบ (24) การแบ่งขึ้นกับ seed
- ข้อความ 48 ข้อ 8 กลุ่ม กลุ่มละ 6 คำตอบเขียนจากกติกาของช่อง ไม่ได้สร้างจากผลของ parser
- seed และสภาพแวดล้อมเดิม (รุ่น Edge, playwright-core, ฟอนต์) ให้ไฟล์ภาพและคำตอบเดิม รุ่นที่ใช้บันทึกใน `dataset.json`
- holdout สร้างไว้แต่ยังไม่วัด และห้ามใช้ปรับวิธีอ่าน ตัววัดภาพสังเคราะห์ไม่มีตัวเลือก holdout

## วิธีวัด

- ภาพ: ส่งเข้า `readCard` ของ EXE ผ่าน `benchmark-ocr.mjs` แล้วให้คะแนนด้วย `ocr_benchmark report` (NFKC และไม่นับช่องว่าง)
- ข้อความ: เรียก `extractNameLine`, `extractAddressBlock`, `readTaxIdLine` จาก `web/src/lib/withholding-ocr.ts` ตามช่อง สถานะเตือนใช้ `combineCardAttempts` แบบอ่านครั้งเดียว และกติกาของ `readCard` ที่ให้ตรวจชื่อกับที่อยู่เสมอ
- ด้วยกติกานี้ ทุกข้อใน 48 ข้อคาดหวังสถานะเตือน คะแนนสถานะเตือนจึงยังแยกความต่างระหว่างวิธีไม่ได้

เป้าของขั้นถัดไป: ข้อความตรง 48/48, ชื่ออย่างน้อย 20/24 ภาพ, ที่อยู่อย่างน้อย 17/24 ภาพ ผลฐานอยู่ใน [reports/ocr-synthetic-baseline.json](reports/ocr-synthetic-baseline.json)
