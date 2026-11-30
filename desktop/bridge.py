"""Native-only API used by the bundled DataView interface."""
import json
import re
import threading

from desktop.withholding import WithholdingError, WithholdingService
from worker.server import Jobs, local_analyze

JOB_PATH = re.compile(r"^/api/analyze/([0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12})$", re.I)
WITHHOLDING_PATHS = {"/api/withholding/template", "/api/withholding/folder", "/api/withholding/export", "/api/withholding/ocr"}


class DesktopAPI:
    def __init__(self, jobs=None, posting=None, withholding_data=None):
        self._browser_lock = threading.Lock()
        self._posting = posting
        self._posting_lock = threading.Lock()
        self._jobs = jobs or Jobs(self._analyze)
        self._withholding = WithholdingService(withholding_data)
        self._window = None

    def _pick_image(self):
        if self._window is None:
            raise ValueError("ไม่พบหน้าต่างสำหรับเลือกรูป")
        import webview
        return self._window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=False,
                                               file_types=("Image files (*.jpg;*.jpeg;*.png;*.webp)",))

    def _posts(self):
        with self._posting_lock:
            if self._posting is None:
                from desktop.posting import PostingService
                self._posting = PostingService(self._browser_lock)
            return self._posting

    def _pick_tax_workbook(self):
        if self._window is None:
            raise WithholdingError("ไม่พบหน้าต่างสำหรับเลือกแม่แบบ")
        import webview
        return self._window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=False,
                                               file_types=("Excel workbook (*.xlsx)",))

    def _pick_tax_folder(self):
        if self._window is None:
            raise WithholdingError("ไม่พบหน้าต่างสำหรับเลือกโฟลเดอร์")
        import webview
        return self._window.create_file_dialog(webview.FileDialog.FOLDER, allow_multiple=False)

    def _analyze(self, *args, **kwargs):
        progress, check = args[4], args[5]
        progress("กำลังเตรียม Chrome ของ DataView…")
        while not self._browser_lock.acquire(timeout=.25):
            check()
        try:
            check()
            return local_analyze(*args, **kwargs)
        finally:
            self._browser_lock.release()

    def request(self, method, path, body=None):
        try:
            if method == "GET" and path == "/api/worker":
                return {"status": 200, "body": {"status": "online", "name": "DataView Desktop"}}
            if method == "POST" and isinstance(path, str) and path in WITHHOLDING_PATHS:
                try:
                    result = self._withholding.command(path, body, self._pick_tax_workbook, self._pick_tax_folder)
                    return {"status": 200, "body": result}
                except WithholdingError as error:
                    return {"status": 400, "body": {"error": str(error)}}
                except OSError:
                    return {"status": 400, "body": {"error": "อ่านแม่แบบหรือโฟลเดอร์เก็บ PDF ไม่ได้"}}
            if path == "/api/posting" and method == "GET":
                return {"status": 200, "body": self._posts().snapshot()}
            if path == "/api/posting/content" and method == "GET":
                return {"status": 200, "body": self._posts().content()}
            if path == "/api/posting/presets" and method == "GET":
                return {"status": 200, "body": {"presets": self._posts().presets()}}
            if method == "POST" and path in {"/api/posting/content", "/api/posting/presets"}:
                try:
                    if len(json.dumps(body, ensure_ascii=False)) > 370000:
                        raise ValueError("ข้อมูลชุดโพสต์มีขนาดใหญ่เกินไป")
                    if path.endswith("/content"):
                        if (not isinstance(body, dict) or "message" not in body or set(body) - {"message", "includeImage"}
                                or ("includeImage" in body and type(body["includeImage"]) is not bool)):
                            raise ValueError("ข้อมูลข้อความโพสต์ไม่ถูกต้อง")
                        result = self._posts().update_message(body["message"], include_image=body.get("includeImage"))
                    else:
                        result = self._posts().preset_command(body)
                    return {"status": 200, "body": result}
                except ValueError as error:
                    return {"status": 400, "body": {"error": str(error)}}
            if path == "/api/posting/image" and method == "POST":
                if body not in (None, {}):
                    raise ValueError("ต้องเลือกรูปผ่านหน้าต่างเลือกไฟล์เท่านั้น")
                try:
                    return {"status": 200, "body": self._posts().choose_image(self._pick_image)}
                except ValueError as error:
                    return {"status": 400, "body": {"error": str(error)}}
            if path == "/api/posting" and method == "POST":
                if len(json.dumps(body, ensure_ascii=False)) > 4096:
                    raise ValueError("ข้อมูลคำขอมีขนาดใหญ่เกินไป")
                return {"status": 202, "body": self._posts().command(body)}
            if method == "POST" and path == "/api/analyze":
                if len(json.dumps(body, ensure_ascii=False)) > 4096:
                    raise ValueError("ข้อมูลคำขอมีขนาดใหญ่เกินไป")
                if self._posting is not None:
                    self._posting.close_if_idle()
                return {"status": 202, "body": self._jobs.create(body)}
            match = JOB_PATH.fullmatch(path) if isinstance(path, str) else None
            if match and method == "GET":
                return {"status": 200, "body": self._jobs.snapshot(match[1].lower())}
            if match and method == "DELETE":
                return {"status": 200, "body": self._jobs.cancel(match[1].lower())}
            return {"status": 404, "body": {"error": "ไม่พบคำขอนี้"}}
        except KeyError:
            return {"status": 404, "body": {"error": "ไม่พบงานนี้ กรุณาเริ่มวิเคราะห์ใหม่"}}
        except OverflowError as error:
            return {"status": 429, "body": {"error": str(error)}}
        except (ValueError, TypeError):
            return {"status": 400, "body": {"error": "ข้อมูลคำขอไม่ถูกต้อง กรุณาตรวจสอบลิงก์และตัวเลือก"}}

    def _stop(self):
        self._jobs.stop()
        if self._posting is not None:
            self._posting.stop()

    def _join(self, timeout=35):
        self._jobs.thread.join(timeout=timeout)
        if self._posting is not None:
            self._posting.thread.join(timeout=timeout)
