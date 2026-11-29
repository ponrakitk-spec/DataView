# เทียบตัวอ่าน OCR ในเครื่อง

การทดลองนี้แยกจากโปรแกรม ใช้ภาพสังเคราะห์ชุด development 72 ใบ (seed 20261129) และกรอบชื่อกับที่อยู่ที่ตัวสร้างภาพรู้ล่วงหน้า จึงวัดเฉพาะการอ่านตัวอักษรในกรอบ ไม่ใช่ผลของทั้งแอป ไม่ได้วัด validation, holdout หรือบัตรจริง

## ผล (CPU, AMD Ryzen 7 7700)

| ตัวอ่าน | ชื่อตรง | ที่อยู่ตรง | ความใกล้เคียง ชื่อ / ที่อยู่ | ช่องว่าง | เวลาต่อภาพ เฉลี่ย / p95 | เริ่มครั้งแรก | RAM สูงสุด | โมเดล |
|---|---|---|---|---|---|---|---|---|
| Tesseract.js 7.0.0 (เดิม, 1 thread) | 55/72 | 12/72 | 98.2% / 96.9% | 0 | 0.14 / 0.19 วินาที | 0.10 วินาที | ไม่ได้วัด | 0.9 MB |
| PaddleOCR 3.7.0 ไทย (4 threads) | 63/72 | 21/72 | 99.4% / 94.0% | ที่อยู่ 1 | 0.59 / 0.72 วินาที | 1.8 วินาที | 460 MB | 13 MB |
| EasyOCR 1.7.2 (4 threads) | 38/72 | 22/72 | 96.9% / 94.4% | 0 | 2.28 / 2.71 วินาที | 4.4 วินาที | 1.33 GB | 299 MB |

ไม่มีภาพที่ error รุ่น hash license และวิธีวัดอยู่ใน [reports/ocr-engine-comparison.json](reports/ocr-engine-comparison.json)

ขนาด venv (สภาพแวดล้อม Python ที่ติดตั้งทั้งชุด) คือ PaddleOCR 889 MB และ EasyOCR 1.06 GB ตัวเลขนี้ไม่ใช่ขนาดไฟล์ EXE ส่วนไฟล์ทำงานของ Tesseract.js ในแอป (worker และ core 3 แบบ) รวมราว 11.8 MB

## ข้อจำกัด

- คะแนนที่อยู่สูงสุดคือ 22/72 ยังห่างจากสัดส่วนเป้า 17/24 (ราว 71%) มาก
- กรอบมาจากตำแหน่งที่รู้ล่วงหน้า แอปจริงต้องหากรอบเอง
- ภาพสังเคราะห์ง่ายกว่าบัตรจริงมาก ใช้ยืนยันความแม่นยำจริงไม่ได้
- จับเวลารอบเดียว และจำนวน thread ของแต่ละตัวไม่เท่ากัน
- PaddleOCR รันโดยปิด oneDNN (ตัวเร่ง CPU) เวลาอาจต่างเมื่อเปิด
- การปิดเครือข่ายของ Python ทำที่ระดับ socket ของ Python ไม่ได้ตัดเครือข่ายระดับระบบ
- ยังไม่ได้ประเมินการแพ็ก PaddleOCR หรือ EasyOCR เข้าแอป Windows

## ตัวกันข้อมูล

- `plan` สร้าง `plan.json` (schema 2) ที่อ้างชุดต้นทางพร้อม hash ของ `dataset.json`, `cases.json`, `boxes.json` และเฉพาะภาพ development
- `run` (รวม `--download`) และตัวอ่าน Tesseract สร้าง plan ซ้ำจากชุดต้นทางแล้วต้องตรงกันทุกค่า ก่อนโหลดโมเดล เปิด browser หรือสร้างผล `plan.json` แบบเก่าถูกปฏิเสธ ต้องสร้างใหม่
- Tesseract บันทึก hash ของ plan และภาพตัดใน `crops.json` ส่วน `run` ที่อ่านภาพตัดบังคับให้มีบันทึกนี้และตรงทุกไฟล์ จึงต้องรัน Tesseract ก่อนเสมอ (`--download` ไม่อ่านภาพตัด จึงตรวจเฉพาะ plan)
- เทสต์ตัวกัน: `desktop.test_ocr_engine_compare` 18 ข้อ และ `node --test desktop/test-ocr-engine-tesseract.mjs` 4 ข้อ
- คำว่า synthetic มาจากค่าที่ระบุในชุดข้อมูลเอง ตัวกันจึงป้องกันการใช้ผิดชุดโดยไม่ตั้งใจ ไม่ได้พิสูจน์ที่มาของชุดที่มีคนปลอมขึ้น

## ทำซ้ำ

รันจาก root ต้องมีชุดสังเคราะห์ตาม [ocr-synthetic.md](ocr-synthetic.md), `desktop/ui-dist` ที่ build แล้ว, Node.js 24, Microsoft Edge และ Python 3.12 สิ่งที่ติดตั้งทั้งหมดอยู่ใต้ `build/ocr-engine-comparison/` ซึ่ง Git ignore ไว้ รายการ package ครบอยู่ที่ `pipFreeze` ในรายงาน ใช้โฟลเดอร์ `work` และไฟล์ผลใหม่ทุกครั้ง

```powershell
$r = 'build/ocr-engine-comparison'
py -3.12 -m venv $r/vp
py -3.12 -m venv $r/ve
& $r/vp/Scripts/python.exe -m pip --cache-dir $r/pip-cache install paddlepaddle==3.3.1 paddleocr==3.7.0 psutil==7.2.2
& $r/ve/Scripts/python.exe -m pip --cache-dir $r/pip-cache install torch==2.15.0 torchvision==0.29.2 --index-url https://download.pytorch.org/whl/cpu
& $r/ve/Scripts/python.exe -m pip --cache-dir $r/pip-cache install easyocr==1.7.2 psutil==7.2.2

# สร้างรายการภาพ development และภาพตัดชุดเดียวกัน แล้ววัด Tesseract
.\.venv-desktop\Scripts\python.exe -X utf8 -m desktop.ocr_engine_compare plan build/ocr-synthetic/seed-20261129 $r/work
node desktop/ocr-engine-tesseract.mjs $r/work $r/tesseract.json

# ดาวน์โหลดโมเดลทางการครั้งเดียว
$env:HF_HOME = "$PWD/$r/hf"; $env:MODELSCOPE_CACHE = "$PWD/$r/modelscope"
& $r/vp/Scripts/python.exe -X utf8 -m desktop.ocr_engine_compare run paddle $r/work $r/models-paddle $r/paddle.json --download
& $r/ve/Scripts/python.exe -X utf8 -m desktop.ocr_engine_compare run easyocr $r/work $r/models-easyocr $r/easyocr.json --download

# วัดแบบปิดการดาวน์โหลด
$env:HF_HUB_OFFLINE = '1'; $env:PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK = 'True'
& $r/vp/Scripts/python.exe -X utf8 -m desktop.ocr_engine_compare run paddle $r/work $r/models-paddle $r/paddle.json
& $r/ve/Scripts/python.exe -X utf8 -m desktop.ocr_engine_compare run easyocr $r/work $r/models-easyocr $r/easyocr.json
.\.venv-desktop\Scripts\python.exe -X utf8 -m desktop.ocr_engine_compare score build/ocr-synthetic/seed-20261129 $r/tesseract.json $r/paddle.json $r/easyocr.json
```
