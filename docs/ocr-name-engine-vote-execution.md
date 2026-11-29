# ตัวรันและตัวให้คะแนนของการทดลอง engine-vote

ต่อจาก[แผนที่ล็อกไว้](ocr-name-engine-vote-plan.md) **ยังไม่ได้วัดจริง** ไม่ได้อ่าน OCR หรือให้คะแนนกับ fresh-v3 และแอปไม่เปลี่ยน กติกาและเกณฑ์ใช้ตามที่ล็อกทุกข้อ

## ขั้นตอน

รันจาก root ด้วย `.venv-desktop` ต้องให้ Node 24.11.0 อยู่แรกใน PATH

```powershell
$d = 'build/ocr-synthetic/fresh-v3-seed-20261130'
$p = 'build/ocr-name-engine-vote-trial/prereg'
$e = 'build/ocr-name-engine-vote-trial/execution-1'
.\.venv-desktop\Scripts\python.exe -X utf8 -m desktop.ocr_name_engine_vote_run prepare $d $p $e
.\.venv-desktop\Scripts\python.exe -X utf8 -m desktop.ocr_name_engine_vote_run verify $d $p $e
# ต่อไปนี้ทำได้หลังรีวิวอนุมัติเท่านั้น และรันได้ครั้งเดียว
.\.venv-desktop\Scripts\python.exe -X utf8 -m desktop.ocr_name_engine_vote_run run $d $p $e
.\.venv-desktop\Scripts\python.exe -X utf8 -m desktop.ocr_name_engine_vote_run score $d $p $e docs/reports/ocr-name-engine-vote-result.json
```

- `prepare` ตรวจล็อกแม่ คัดลอกแผนของตัวอ่านแบบไบต์ต่อไบต์ และเขียน `execution-lock.json` ซึ่งผูก hash ล็อกแม่ แผน ไฟล์กำกับชุดข้อมูล โค้ดตัวรันและเครื่องมือที่ใช้ ไฟล์ OCR และแพ็กเกจต้นทาง `package-lock.json` พารามิเตอร์ Paddle รุ่นแพ็กเกจ และรุ่นที่ใช้รันจริง (Edge, Node, Python ทั้งสองสภาพแวดล้อม)
- `run` ตรวจล็อกก่อนเปิดเบราว์เซอร์ โมเดล หรือเขียนผล และตรวจซ้ำระหว่างขั้น รุ่น Edge อ่านจากไฟล์โปรแกรมโดยไม่เปิด และตรวจซ้ำกับรุ่นที่เบราว์เซอร์รายงานหลังจับภาพ ถ้าไม่ตรงจะหยุด
- ลำดับ: จับผลแอปและภาพตัดชื่อด้วยเครื่องมือเดิม → Paddle อ่านครั้งเดียว → ค่าและกติกาแต้มปัจจุบันด้วยเครื่องมือเดิม → `chooseName` จากการอ่านและค่าชุดเดียวกัน
- `score` ตรวจว่าโฟลเดอร์คำตอบคือชุดที่ล็อกก่อนเปิดไฟล์ใด ตรวจ hash ของผลทุกไฟล์ id ครบ 72 ตามลำดับทุกขั้น คำนวณผลของทั้งสองกติกาซ้ำจากการอ่านและกล่องข้อความที่บันทึก แล้วจึงอ่านคำตอบ

คอนโซลแสดงเฉพาะผลรวม ข้อความของแต่ละขั้นอยู่ใน `EXEC/logs/` ซึ่ง Git ignore

## เทสต์

`desktop.test_ocr_name_engine_vote_run` 25 ข้อ และ `node --test desktop/test-ocr-name-engine-vote-run.mjs` 8 ข้อ ใช้ JSON สังเคราะห์กับขั้นจำลอง ไม่เปิด OCR โมเดล หรือเบราว์เซอร์

## ข้อจำกัด

- ถ้าแอปอ่านภาพใดไม่สำเร็จในขั้นจับผล เครื่องมือเดิมจะหยุดทั้งรอบ จึงไม่มีคะแนน ส่วนที่มีแถวระบุเหตุและใช้ค่าเดิมคือขั้น Paddle (`error`, `noBoxes`, `noAcceptedLine`) ไม่มีการตัดภาพออกจากตัวหาร
- รอบที่เริ่มแล้วล้มกลางทางจะไม่รันต่อ ต้องรีวิวสาเหตุก่อนสร้างโฟลเดอร์ใหม่
- จับผลใน Microsoft Edge แบบ headless ไม่ใช่ WebView2 ใน EXE
- เวลาของ Paddle กับของแอปวัดคนละขั้น
