# DataView Desktop — By Cheese Ponrakit

Windows app ที่ใช้ React UI เดียวกับ `web/src/app/page.tsx` ผ่าน pywebview / Microsoft Edge WebView2 และแพ็ก Python + ตัวดึง Selenium ไปกับ PyInstaller one-file

## ใช้งาน

เปิด `../release/DataView.exe` ได้โดยตรง หรือแจก ZIP `../release/DataView-Windows-x64.zip` ผู้ใช้ต้องมี Google Chrome, WebView2 Runtime และอินเทอร์เน็ต แต่ไม่ต้องติดตั้ง Python/Node.js หรือตั้งค่า tunnel/worker

ตัวแอปรับส่งงานผ่าน JavaScript–Python bridge ภายในโปรแกรม ฟอนต์และ UI assets รวมในไฟล์ `.exe` จึงเปิดหน้า UI ได้โดยไม่ต้องโหลดจาก Vercel หรือ Google Fonts ข้อมูลแพลตฟอร์มยังต้องใช้อินเทอร์เน็ต

Chrome profile ของผู้ใช้และบันทึกข้อผิดพลาดอยู่ใน `%LOCALAPPDATA%\DataView` โปรแกรมเปิดได้ทีละหน้าต่างเพื่อป้องกันการใช้ Chrome profile เดียวกันพร้อมกัน เมื่อปิดหน้าต่าง แอปจะยกเลิกงานและปิด Chrome ของงานนั้น

## โหมดโพสต์กลุ่ม Facebook

### บัญชีและหน้าต่าง Chrome

- **Log in** ที่มุมล่างซ้าย: เปิด Chrome ของ DataView ให้คุณเข้าสู่ระบบเอง และแสดงสถานะการล็อกอิน โปรแกรมไม่มีช่องรับหรือเก็บรหัสผ่าน Facebook
- **Log out**: ล้างเฉพาะคุกกี้ของโดเมน Facebook ในโปรไฟล์ Chrome ของ DataView แล้วเปิดหน้าเข้าสู่ระบบ ไม่ออกจากบัญชี Chrome ส่วนตัว ไม่ลบคุกกี้ YouTube/TikTok และไม่ลบประวัติโพสต์
- **แสดงการทำงานใน Chrome**: เปิดหรือปิดได้ระหว่างทำงาน ปิดแล้ว Chrome จะถูกย่อ งานยังทำต่อ เปิดแล้วจะเรียกหน้าต่างกลับมา ตัวเลือกนี้ไม่ใช่ headless และโปรแกรมจำค่าที่เลือกไว้

ปุ่ม Log in / Log out จะใช้ไม่ได้ระหว่างส่งงาน เพื่อไม่เปลี่ยนบัญชีกลางการโพสต์ ส่วนสวิตช์แสดง Chrome ยังกดได้

เลือก **โพสต์กลุ่ม Facebook** ในแถบด้านข้าง ใช้ Chrome profile เดียวกับโหมดวิเคราะห์ จึงใช้การล็อกอินที่บันทึกไว้ต่อได้โดยไม่ต้องคัดลอกคุกกี้ หากสถานะล็อกอินหมดอายุ ให้เข้าสู่ระบบเองใน Chrome ที่โปรแกรมเปิด

1. กด **1. เปิด Facebook** แล้วตรวจบัญชีใน Chrome
2. กด **2. อ่านรายชื่อกลุ่ม** โปรแกรมเลื่อนหน้า Your groups และเทียบจำนวนกลุ่มกับหัวข้อก่อนอนุญาตให้เริ่มโพสต์
3. กด **เตรียมตัวอย่าง (ไม่ส่ง)** เพื่อตรวจข้อความและรูปในกลุ่มแรกที่รองรับ Anonymous post โปรแกรมยังไม่กดส่ง กด **ปิดตัวอย่าง / ร่างโพสต์** ก่อนเริ่มจริง
4. กด **3. เริ่มโพสต์ / ทำต่อ** โปรแกรมใช้ Anonymous post ข้ามกลุ่มที่ไม่มีตัวเลือก และบันทึกผลทีละกลุ่ม ปรับระยะรอระหว่างกลุ่มได้

ข้อความและรูปใช้ต้นฉบับเดิมใน `desktop/post_assets` รวมถึงข้อความ 60 วันและอันดับ 1 ทั้งสามบรรทัดตามที่ผู้ใช้ยืนยัน ไม่ได้แก้รูปให้ตรงกับข้อความ

เมื่อพบข้อจำกัดของบัญชีจาก Facebook หรือยืนยันขั้นตอนไม่ได้ โปรแกรมหยุดทั้งงาน ส่วนข้อความ **You're at the limit for pending content in this group** เป็นเพดานโพสต์รออนุมัติของกลุ่มนั้น โปรแกรมจะบันทึก **ข้าม: โพสต์รออนุมัติเต็ม** ปิดแท็บ แล้วไปกลุ่มถัดไปโดยไม่ลองส่งในกลุ่มนั้น

หลังส่งสำเร็จ โปรแกรมคงแท็บไว้ **2 วินาที** ก่อนปิด เพื่อให้ดูผลได้ ระยะนี้แยกจากระยะเว้นระหว่างกลุ่มที่คุณตั้งไว้ รายการที่ส่งแล้ว รออนุมัติ หรือผลยังไม่ชัดเจนจะไม่ถูกส่งซ้ำอัตโนมัติ การปิดหน้าต่างร่างหลังส่งจะรายงานว่า **ส่งแล้ว—ตรวจการเผยแพร่** จนกว่าจะมีข้อความยืนยันการเผยแพร่จริง

ประวัติอยู่ใน `%LOCALAPPDATA%\DataView\post-history.sqlite3` ผลตารางใน `post-results.csv` และรายชื่อที่อ่านครบใน `post-groups.json` ไฟล์เหล่านี้ไม่อยู่ในไฟล์แจก อย่าลบประวัติหากต้องการทำต่อโดยไม่ส่งซ้ำ

งานวิเคราะห์และงานโพสต์ใช้ Chrome ทีละงาน เมื่อสลับกลับไปวิเคราะห์ โปรแกรมปิด Chrome ของโหมดโพสต์ก่อน โดยรักษาข้อมูลล็อกอินไว้ โหมดโพสต์รับคำสั่งผ่าน bridge ภายในแอปเท่านั้น ไม่เพิ่ม API โพสต์บนเว็บ Vercel หรือตัว worker ที่เปิด tunnel

การทดสอบอัตโนมัติใช้หน้าเว็บจำลองและ Chrome profile ชั่วคราว ไม่อ่านคุกกี้ผู้ใช้หรือส่งโพสต์จริง ความสำเร็จกับ Facebook จริงยังต้องทดสอบกับบัญชีและหน้าต่างที่ใช้งานจริง

## พัฒนา / build

ใช้ Windows x64, Python 3.12 และ Node.js 24 สำหรับ build:

```powershell
python -m venv .venv-desktop
.\.venv-desktop\Scripts\python.exe -m pip install -r desktop/requirements.txt
.\.venv-desktop\Scripts\python.exe desktop/build.py
```

ไฟล์ที่ได้:

- `release/DataView.exe` — โปรแกรม portable ที่รวม Python และไลบรารี
- `release/DataView-Windows-x64.zip` — โปรแกรมพร้อมคู่มือภาษาไทยสำหรับแจก

สำหรับพัฒนา UI แยก: `cd desktop`, `npm ci`, `npm run build` แล้วรัน `..\.venv-desktop\Scripts\python.exe app.py`

`desktop/build.py --package-only` ใช้แพ็กซ้ำหลัง build UI แล้ว โดยไม่เรียก npm ใหม่

## ตรวจสอบ

```powershell
.\.venv-desktop\Scripts\python.exe -m unittest desktop.test_bridge -v
.\.venv-desktop\Scripts\python.exe -m unittest desktop.test_posting -v
.\.venv-desktop\Scripts\python.exe -m unittest discover -s worker -p test_server.py -v
cd web
npm test
npm run typecheck
```

ตรวจ UI โหมดโพสต์หลัง build ด้วย `node desktop/test-ui.mjs` (ต้องติดตั้ง dependencies ของ `web` ด้วย) สคริปต์ใช้ native bridge จำลอง ตรวจข้อความ รูป ลำดับปุ่ม สถานะกลุ่ม การหยุด และการสลับกลับหน้าเดิม โดยไม่ส่งคำขอไป Facebook ภาพตรวจหน้าจออยู่ใน `desktop/test-results`

ตรวจไฟล์ `.exe` หลังแพ็กด้วย `node desktop/test-native.mjs <path-to-DataView.exe>` สคริปต์เปิดแอปด้วยโฟลเดอร์ข้อมูลทดสอบแยก ตรวจ bridge Python และเนื้อหาที่แพ็กจริง โดยไม่เปิด Chrome หรือส่งโพสต์ไป Facebook

ตัว bridge ทดสอบการเริ่มงาน การคัดเลือกข้อมูลเดิม การยกเลิก การปิดแอป และการปฏิเสธคำขอที่อยู่นอก API

สวิตช์ `--debug-port <port>` มีไว้สำหรับ QA ด้วย WebView2 DevTools เท่านั้น โปรแกรมที่เปิดปกติไม่เปิด debug port

ไฟล์ใช้งานล่าสุดใน `release/` ที่นำขึ้น Git มี DataView.exe, DataView-Windows-x64.zip และคู่มือภาษาไทย ส่วน UI ที่ build แล้ว, virtualenv, test outputs และข้อมูลล็อกอินเก็บไว้ในเครื่อง โปรแกรม Tkinter รุ่นก่อนอยู่ใน `dist/DataView.exe`

สถานะโหมดหัก ณ ที่จ่าย ผลทดสอบ OCR วิธีทำ benchmark และแนวทางส่งต่อให้ Openbot / Claude Code อยู่ใน [PROJECT_HANDOFF.md](../PROJECT_HANDOFF.md)
