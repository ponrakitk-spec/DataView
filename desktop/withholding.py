"""Fill the selected Excel form and export a separate PDF for each recipient."""

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from threading import Lock

from pypdf import PdfReader, PdfWriter
from pypdf.errors import PdfReadError


BOOK_NUMBER = re.compile(r"(0?[1-9]|1[0-2])/(\d{2})", re.ASCII)
CERTIFICATE_NUMBER = re.compile(r"\d{1,9}", re.ASCII)
MONEY = re.compile(r"\d{1,12}(?:\.\d{1,2})?", re.ASCII)
PDF_IDENTIFIER = re.compile(r"([0-9]{1,2})-([0-9]{2})_([0-9]{1,2})-([0-9]+)")
PDF_IDENTIFIER_FIELD = "/DataViewWithholdingNumber"
WINDOWS_DEVICE_NAME = re.compile(r"CON|PRN|AUX|NUL|(?:COM|LPT)[1-9¹²³]", re.I)
OCR_PROFILES = {"original", "contrast", "right", "left", "upsideDown", "card", "cardContrast", "numberLine", "nameLine", "addressBlock"}
OCR_FIELDS = {"name", "taxId", "address"}
THAI_MONTHS = ("ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.",
               "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค.")


class WithholdingError(ValueError):
    pass


@dataclass(frozen=True)
class Recipient:
    key: str
    name: str
    tax_id: str
    address: str
    amount: Decimal
    sequence: int


def read_recipient(row):
    if not isinstance(row, dict):
        raise WithholdingError("ข้อมูลผู้ถูกหักภาษีไม่ถูกต้อง")
    key, name, tax_id, address, amount, sequence = (
        row.get(field) for field in ("key", "name", "taxId", "address", "amount", "sequence")
    )
    if not all(isinstance(value, str) for value in (key, name, tax_id, address, amount, sequence)):
        raise WithholdingError("กรุณาตรวจข้อมูลผู้ถูกหักภาษีและเลขลำดับ")
    name, address = (" ".join(value.split()) for value in (name, address))
    if not 1 <= len(key) <= 100 or not 1 <= len(name) <= 160 or not 1 <= len(address) <= 400:
        raise WithholdingError("กรุณากรอกชื่อและที่อยู่ในรายการที่เลือก")
    if not re.fullmatch(r"[0-9]{13}", tax_id):
        raise WithholdingError("เลขประจำตัวผู้เสียภาษีต้องมี 13 หลัก")
    if not MONEY.fullmatch(amount) or Decimal(amount) <= 0:
        raise WithholdingError("ยอดจ่ายต้องมากกว่า 0 บาทและมีทศนิยมไม่เกิน 2 ตำแหน่ง")
    if not CERTIFICATE_NUMBER.fullmatch(sequence) or int(sequence) < 1:
        raise WithholdingError("เลขลำดับต้องเป็นจำนวนเต็มตั้งแต่ 1")
    return Recipient(key, name, tax_id, address, Decimal(amount), int(sequence))


@contextmanager
def open_excel(path):
    import pythoncom
    from pywintypes import com_error
    from win32com.client import DispatchEx

    pythoncom.CoInitialize()
    app = None
    try:
        try:
            app = DispatchEx("Excel.Application")
        except com_error as error:
            raise WithholdingError("เปิด Microsoft Excel ไม่ได้ กรุณาเปิด Excel บนเครื่องให้พร้อมใช้งาน") from error
        app.Visible = False
        app.DisplayAlerts = False
        app.EnableEvents = False
        app.ScreenUpdating = False
        app.AutomationSecurity = 3  # msoAutomationSecurityForceDisable
        opened = app.Workbooks.Open(
            str(path), UpdateLinks=0, ReadOnly=True, Password="", AddToMru=False,
            IgnoreReadOnlyRecommended=True,
        )
        yield app, opened
    except com_error as error:
        raise WithholdingError("เปิดหรืออ่านแม่แบบ Excel ไม่สำเร็จ กรุณาตรวจไฟล์แล้วลองอีกครั้ง") from error
    finally:
        try:
            if app is not None:
                app.Quit()
        finally:
            pythoncom.CoUninitialize()


def workbook_forms(workbook):
    sheets = []
    issued = set()
    for sheet in workbook.Worksheets:
        if sheet.Visible != -1:
            continue
        book_text, number_text = (str(row[0] or "") for row in sheet.Range("J3:J4").Value2)
        if "เล่มที่" not in book_text or "เลขที่" not in number_text:
            continue
        if "ผู้ถูกหักภาษี" not in str(sheet.Range("B11").Value2 or ""):
            continue
        sheets.append(sheet.Name)
        book = re.search(r"([0-9]{1,2})\s*/\s*([0-9]{2})(?![0-9])", book_text)
        number = re.search(r"([0-9]{1,2})\s*-\s*([0-9]+)", number_text)
        if book and number:
            issued.add(tuple(map(int, (*book.groups(), *number.groups()))))
    return sheets, issued


def set_text(sheet, address, value):
    cell = sheet.Range(address)
    cell.NumberFormat = "@"
    cell.Value2 = value


def recipient_filename(name, occupied_names):
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .") or "ผู้ถูกหักภาษี"
    if WINDOWS_DEVICE_NAME.fullmatch(base.split(".", 1)[0]):
        base = "_" + base
    filename = f"{base}.pdf"
    suffix = 2
    while filename.casefold() in occupied_names:
        filename = f"{base} ({suffix}).pdf"
        suffix += 1
    occupied_names.add(filename.casefold())
    return filename


def known_pdf_numbers(files):
    numbers = set()
    for item in files:
        if item.suffix.lower() != ".pdf" or not item.is_file():
            continue
        # Older DataView releases encoded the certificate number in the filename.
        match = PDF_IDENTIFIER.fullmatch(item.stem)
        try:
            with item.open("rb") as source:
                metadata = PdfReader(source).metadata or {}
                embedded = PDF_IDENTIFIER.fullmatch(str(metadata.get(PDF_IDENTIFIER_FIELD, "")))
                if embedded:
                    match = embedded
        except (OSError, PdfReadError, ValueError):
            pass
        if match:
            numbers.add(tuple(map(int, match.groups())))
    return numbers


def label_pdf(generated, destination, identifier):
    with generated.open("rb") as source:
        writer = PdfWriter(clone_from=source)
        if len(writer.pages) != 1:
            raise WithholdingError("แม่แบบต้องส่งออกได้หนึ่งหน้า กรุณาตรวจการตั้งค่าหน้าพิมพ์")
        writer.add_metadata({PDF_IDENTIFIER_FIELD: identifier})
        writer.write(destination)


def export_certificate(app, source, book_number, number, payment_date, issue_date, row, path):
    source.Copy()  # No destination means a new workbook in this Excel instance.
    draft = app.ActiveWorkbook
    try:
        sheet = draft.Worksheets.Item(1)
        copy_labels = [sheet.Range(cell).Value2 for cell in ("A1", "A2")]
        if not all(isinstance(label, str) and "ฉบับที่" in label for label in copy_labels):
            raise WithholdingError("ชีตแม่แบบต้องมีข้อความกำกับฉบับที่ 1 และ 2")

        set_text(sheet, "J3", f"เล่มที่ …{book_number}………..")
        set_text(sheet, "J4", f"เลขที่……{number}………")
        for cell, value in (("C12", row.name), ("H12", row.tax_id), ("C14", row.address)):
            set_text(sheet, cell, value)
        epoch = date(1904, 1, 1) if draft.Date1904 else date(1899, 12, 30)
        sheet.Range("G39").Value2 = (payment_date - epoch).days
        sheet.Range("H39").Value2 = float(row.amount)
        sheet.Range("J39").Formula = "=H39*3%"
        description = sheet.Range("B40")
        label = description.Value2
        if isinstance(label, str):
            description.Value2 = re.sub(r"(?<=_)[^_]+(?=_)", "________", label)
        for cell in ("G40", "H40", "J40"):
            sheet.Range(cell).ClearContents()
        sheet.Range("H41").Formula = "=H39"
        sheet.Range("J41").Formula = "=J39"
        set_text(sheet, "B49", f"……{issue_date.day:02d}…/………{THAI_MONTHS[issue_date.month - 1]}………/……{(issue_date.year + 543) % 100:02d}……")

        page = sheet.PageSetup
        page.Zoom = False
        page.FitToPagesWide = 1
        page.FitToPagesTall = 1
        sheet.Calculate()
        draft.ExportAsFixedFormat(Type=0, Filename=str(path), IncludeDocProperties=False, IgnorePrintAreas=False)
    finally:
        draft.Close(SaveChanges=False)


class WithholdingService:
    def __init__(self, data=None):
        self._lock = Lock()
        self._ocr_lock = Lock()
        self._ocr_file = data / "withholding-ocr.json" if data else None
        self._template = None
        self._folder = None

    def _ocr_feedback(self, body):
        with self._ocr_lock:
            results = {}
            if self._ocr_file and self._ocr_file.is_file():
                try:
                    results = json.loads(self._ocr_file.read_text(encoding="utf-8"))
                    if not isinstance(results, dict):
                        results = {}
                except (ValueError, OSError):
                    pass
            if body is None:
                return results
            if not isinstance(body, list) or len(body) > len(OCR_PROFILES) * len(OCR_FIELDS):
                raise WithholdingError("ผลตรวจ OCR ไม่ถูกต้อง")
            for record in body:
                if not isinstance(record, list) or len(record) != 3:
                    raise WithholdingError("ผลตรวจ OCR ไม่ถูกต้อง")
                profile, field, matched = record
                if not isinstance(profile, str) or not isinstance(field, str) or profile not in OCR_PROFILES or field not in OCR_FIELDS or type(matched) is not bool:
                    raise WithholdingError("ผลตรวจ OCR ไม่ถูกต้อง")
                counts = results.setdefault(profile, {}).setdefault(field, [0, 0])
                counts[0] += int(matched)
                counts[1] += 1
            if self._ocr_file and body:
                temporary = self._ocr_file.with_suffix(".tmp")
                temporary.write_text(json.dumps(results), encoding="utf-8")
                os.replace(temporary, self._ocr_file)
            return results

    def command(self, path, body, pick_workbook, pick_folder):
        if path == "/api/withholding/ocr":
            return self._ocr_feedback(body)
        if not self._lock.acquire(blocking=False):
            raise WithholdingError("กำลังทำงานในโหมดออกหนังสือรับรอง กรุณารอสักครู่")
        try:
            if path == "/api/withholding/export":
                return self._export(body)
            if body not in (None, {}):
                raise WithholdingError("กรุณาเลือกไฟล์หรือโฟลเดอร์ผ่านหน้าต่างของโปรแกรม")
            if path == "/api/withholding/template":
                chosen = pick_workbook()
                if not chosen:
                    return {"cancelled": True}
                candidate = Path(chosen[0]).resolve()
                if candidate.suffix.lower() != ".xlsx" or not candidate.is_file():
                    raise WithholdingError("กรุณาเลือกแม่แบบ Excel นามสกุล .xlsx")
                with open_excel(candidate) as (_, workbook):
                    sheets, _ = workbook_forms(workbook)
                if not sheets:
                    raise WithholdingError("ไม่พบชีตที่มีตำแหน่งเล่มที่ เลขที่ และข้อมูลผู้ถูกหักภาษีตามแม่แบบ")
                self._template = candidate
                return {"name": candidate.name, "sheets": sheets}
            chosen = pick_folder()
            if not chosen:
                return {"cancelled": True}
            candidate = Path(chosen[0]).resolve()
            if not candidate.is_dir():
                raise WithholdingError("ไม่พบโฟลเดอร์เก็บ PDF")
            self._folder = candidate
            return {"folder": str(self._folder)}
        finally:
            self._lock.release()

    def _export(self, body):
        if not self._template or not self._folder:
            raise WithholdingError("กรุณาเลือกแม่แบบ Excel และโฟลเดอร์เก็บ PDF")
        if not isinstance(body, dict) or not isinstance(body.get("rows"), list) or not body["rows"]:
            raise WithholdingError("กรุณายืนยันผู้ถูกหักภาษีอย่างน้อย 1 คน")
        book_number = body.get("book")
        book = BOOK_NUMBER.fullmatch(book_number) if isinstance(book_number, str) else None
        if not book:
            raise WithholdingError("กรุณากรอกเล่มที่แบบ เดือน/ปี เช่น 10/69")
        try:
            payment_date = date.fromisoformat(body["paymentDate"])
            issue_date = date.fromisoformat(body["issueDate"])
        except (KeyError, TypeError, ValueError) as error:
            raise WithholdingError("กรุณาเลือกวันจ่ายและวันออกหนังสือรับรอง") from error

        month, year = book.groups()
        rows = [read_recipient(value) for value in body["rows"]]
        sequences = {row.sequence for row in rows}
        if len(sequences) != len(rows) or len({row.key for row in rows}) != len(rows):
            raise WithholdingError("มีเลขที่เอกสารซ้ำในรายการที่เลือก")

        folder_items = list(self._folder.iterdir())
        occupied_names = {item.name.casefold() for item in folder_items}
        names = [(f"{month}-{row.sequence}", recipient_filename(row.name, occupied_names)) for row in rows]
        folder_numbers = known_pdf_numbers(folder_items)
        files = []
        with open_excel(self._template) as (app, workbook):
            sheets, issued = workbook_forms(workbook)
            if body.get("sheet") not in sheets:
                raise WithholdingError("กรุณาเลือกชีตแม่แบบอีกครั้ง")
            occupied = issued | folder_numbers
            for row, (number, _) in zip(rows, names):
                if (int(month), int(year), int(month), row.sequence) in occupied:
                    raise WithholdingError(f"เล่ม {book_number} เลขที่ {number} มีอยู่แล้วใน Excel หรือโฟลเดอร์ PDF")
            source = workbook.Worksheets.Item(body["sheet"])
            with TemporaryDirectory(prefix=".dataview-pdf-", dir=self._folder) as temporary:
                for row, (number, filename) in zip(rows, names):
                    try:
                        generated = Path(temporary) / "excel.pdf"
                        labeled = Path(temporary) / "certificate.pdf"
                        export_certificate(app, source, book_number, number, payment_date, issue_date, row, generated)
                        label_pdf(generated, labeled, f"{month}-{year}_{number}")
                        generated.unlink()
                        os.rename(labeled, self._folder / filename)  # On Windows this never replaces a file.
                    except WithholdingError as error:
                        return {"files": files, "error": f"เลขที่ {number} {error}"}
                    except (OSError, RuntimeError):
                        return {"files": files, "error": f"บันทึก PDF เลขที่ {number} ไม่สำเร็จ กรุณาตรวจโฟลเดอร์ปลายทาง"}
                    except Exception:
                        return {"files": files, "error": f"Excel ส่งออก PDF เลขที่ {number} ไม่สำเร็จ กรุณาตรวจชีตแม่แบบ"}
                    files.append({"key": row.key, "book": book_number, "number": number, "filename": filename})
        return {"files": files}
