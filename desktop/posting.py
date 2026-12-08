"""Native-only posting commands, serialized with DataView's analysis browser."""
import base64
import hashlib
import io
import json
import logging
import os
import queue
import re
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

from selenium import webdriver
from PIL import Image, UnidentifiedImageError
from selenium.common.exceptions import WebDriverException

from desktop.posting_browser import PostingBrowser
from desktop.posting_store import BLOCK_RETRY, STATUS_LABELS, CheckRequired, GroupPendingLimit, Ledger, Restriction, StopRequested, campaign_id
from worker import server


def asset_directory():
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "post-assets"
    return Path(__file__).resolve().parent / "post_assets"


class PostingService:
    def __init__(self, browser_lock, *, factory=None, state=None, assets=None):
        self.browser_lock = browser_lock
        self.factory = factory or server.local_chrome
        self.state = state or server.STATE
        self.assets = assets or asset_directory()
        self.lock = threading.RLock()
        self.cancelled = threading.Event()
        self.stopping = threading.Event()
        self.commands = queue.Queue()
        self.browser = None
        self.owns_lock = False
        self.groups = []
        self.excluded_groups = set()
        self.results = {}
        self.logs = []
        self.busy, self.complete, self.opened, self.has_draft = False, False, False, False
        self.status, self.message = "idle", "พร้อมเปิด Facebook ด้วยบัญชีที่บันทึกไว้ใน DataView"
        self.action = None
        self.desired_visible = True
        try:
            saved = json.loads((self.state / "post-settings.json").read_text(encoding="utf-8"))
            if type(saved.get("chromeVisible")) is bool:
                self.desired_visible = saved["chromeVisible"]
        except (OSError, ValueError, AttributeError):
            pass
        self.chrome_visible = True
        self.visibility_error = ""
        self.auth_status = "unknown"
        self.next_auth_probe = 0
        self.thread = threading.Thread(target=self.run, daemon=True, name="dataview-posting")
        self.thread.start()

    def content(self):
        saved = self.content_metadata()
        include = saved.get("includeImage") is not False  # Content saved before this option attaches an image.
        name, preview = "", ""
        if include:
            image, name, mime = self.selected_image()
            preview = f"data:{mime};base64," + base64.b64encode(image.read_bytes()).decode("ascii")
        return {"message": saved.get("message", (self.assets / "message.txt").read_text(encoding="utf-8").rstrip("\n")),
                "imageName": name, "imagePreview": preview, "includeImage": include}

    def content_metadata(self):
        try:
            saved = json.loads((self.state / "post-content.json").read_text(encoding="utf-8"))
            return saved if isinstance(saved, dict) else {}
        except (OSError, ValueError):
            return {}

    def write_json(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".json.next")
        temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(temp, path)

    def require_content_idle(self):
        if self.busy or self.has_draft or self.stopping.is_set():
            raise OverflowError("กรุณาหยุดงานและปิดร่างโพสต์ก่อนแก้ไขหรือเลือกชุดโพสต์")

    @staticmethod
    def validate_message(message):
        if not isinstance(message, str) or not message.strip() or len(message) > 60000 or "\x00" in message:
            raise ValueError("กรุณากรอกข้อความโพสต์ 1–60,000 ตัวอักษร")
        return message

    def update_message(self, message, *, include_image=None):
        """Save the text and, when given, whether an image is attached. None keeps the current choice."""
        message = self.validate_message(message)
        if include_image is not None and type(include_image) is not bool:
            raise ValueError("ตัวเลือกแนบรูปไม่ถูกต้อง")
        with self.lock:
            self.require_content_idle()
            saved = self.content_metadata()
            current = self.content()
            changed = message != current["message"]
            switched = include_image is not None and include_image != current["includeImage"]
            update = {**saved, "message": message}
            if include_image is not None:
                update["includeImage"] = include_image
            self.write_json(self.state / "post-content.json", update)
            if changed or switched:
                self.results = {}
                self.message = ("ใช้ข้อความใหม่แล้ว ตรวจข้อความและรูปก่อนเริ่มโพสต์" if changed else
                                "แนบรูปภาพแล้ว ตรวจข้อความและรูปก่อนเริ่มโพสต์" if include_image else
                                "จะโพสต์ข้อความอย่างเดียว ไม่แนบรูปภาพ")
            return self.content()

    def read_presets(self):
        try:
            data = json.loads((self.state / "post-presets.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        except (OSError, ValueError) as error:
            raise ValueError("อ่านชุดโพสต์ที่บันทึกไว้ไม่สำเร็จ") from error
        if not isinstance(data, list) or any(not isinstance(p, dict) or not all(isinstance(p.get(k), str) for k in ("id", "name", "message", "file", "imageName")) or type(p.get("includeImage", True)) is not bool for p in data):
            raise ValueError("ข้อมูลชุดโพสต์ที่บันทึกไว้ไม่ถูกต้อง")
        return data

    def presets(self):
        with self.lock:
            return [{"id": p["id"], "name": p["name"]} for p in self.read_presets()]

    def preset_command(self, raw):
        if not isinstance(raw, dict):
            raise ValueError("ข้อมูลชุดโพสต์ไม่ถูกต้อง")
        action = raw.get("action")
        keys = {"save": {"action", "name", "message"}, "load": {"action", "id"}, "delete": {"action", "id"}}
        if action not in keys or set(raw) != keys[action]:
            raise ValueError("คำสั่งชุดโพสต์ไม่ถูกต้อง")
        with self.lock:
            self.require_content_idle()
            presets = self.read_presets()
            selected_id = ""
            if action == "save":
                message = self.validate_message(raw["message"])
                name = raw["name"]
                if not isinstance(name, str) or not name.strip() or len(name.strip()) > 100 or any(ord(c) < 32 for c in name):
                    raise ValueError("กรุณาตั้งชื่อชุดโพสต์ 1–100 ตัวอักษร")
                name = name.strip()
                if any(p["name"].casefold() == name.casefold() for p in presets):
                    raise ValueError("มีชุดโพสต์ชื่อนี้แล้ว กรุณาใช้ชื่ออื่น")
                # The selection is remembered even when it is not attached; its bytes are not read here.
                image, image_name, _ = self.selected_image()
                filename = image.name if image.parent == self.state / "posting-images" else ""
                selected_id = uuid.uuid4().hex
                presets.append({"id": selected_id, "name": name, "message": message, "file": filename, "imageName": image_name,
                                "includeImage": self.content_metadata().get("includeImage") is not False})
                self.write_json(self.state / "post-presets.json", presets)
                self.update_message(message)
                self.message = f"บันทึกชุดโพสต์ {name} แล้ว"
            else:
                preset = next((p for p in presets if p["id"] == raw["id"]), None)
                if preset is None:
                    raise ValueError("ไม่พบชุดโพสต์ที่เลือก กรุณาเลือกใหม่")
                if action == "load":
                    filename = preset["file"]
                    include = preset.get("includeImage", True)
                    if include and filename and (not re.fullmatch(r"[0-9a-f]{64}\.(jpg|png|webp)", filename) or not (self.state / "posting-images" / filename).is_file()):
                        raise ValueError("ไม่พบรูปของชุดโพสต์นี้ กรุณาเลือกรูปและบันทึกใหม่")
                    message = self.validate_message(preset["message"])
                    self.write_json(self.state / "post-content.json",
                                    {"file": filename, "name": preset["imageName"], "message": message, "includeImage": include})
                    selected_id = preset["id"]
                    self.results = {}
                    self.message = f"เลือกชุดโพสต์ {preset['name']} แล้ว ตรวจข้อความและรูปก่อนเริ่ม"
                else:
                    self.write_json(self.state / "post-presets.json", [p for p in presets if p["id"] != preset["id"]])
                    self.message = "ลบชุดออกจากรายการแล้ว ข้อความและรูปที่ใช้อยู่ยังอยู่"
            return {"content": self.content(), "presets": self.presets(), "selectedId": selected_id}

    def selected_image(self):
        try:
            saved = json.loads((self.state / "post-content.json").read_text(encoding="utf-8"))
            filename = saved["file"]
            if isinstance(filename, str) and re.fullmatch(r"[0-9a-f]{64}\.(jpg|png|webp)", filename):
                image = self.state / "posting-images" / filename
                if image.is_file():
                    mime = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}[image.suffix[1:]]
                    return image, str(saved["name"]), mime
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return self.assets / "carslan-original.jpg", "carslan-original.jpg", "image/jpeg"

    def choose_image(self, picker):
        # Reserve the service while the native dialog is open, so a post cannot
        # start with one image and finish with a different selection.
        with self.lock:
            if self.busy or self.has_draft or self.stopping.is_set():
                raise OverflowError("กรุณาหยุดงานและปิดร่างโพสต์ก่อนเปลี่ยนรูป")
            self.busy, self.action = True, "choose_image"
        try:
            selected = picker()
            if not selected:
                return self.content()
            path = Path(selected[0])
            try:
                with path.open("rb") as stream:
                    data = stream.read(20 * 1024 * 1024 + 1)
                if not data or len(data) > 20 * 1024 * 1024:
                    raise ValueError("กรุณาเลือกรูปขนาดไม่เกิน 20 MB")
                with Image.open(io.BytesIO(data)) as image:
                    ext = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}.get(image.format)
                    if not ext:
                        raise ValueError("รองรับรูป JPG, PNG และ WebP")
                    image.verify()
            except (OSError, UnidentifiedImageError, Image.DecompressionBombError) as error:
                raise ValueError("อ่านรูปไม่สำเร็จ กรุณาเลือกไฟล์รูป JPG, PNG หรือ WebP ที่สมบูรณ์") from error
            directory = self.state / "posting-images"
            directory.mkdir(parents=True, exist_ok=True)
            filename = hashlib.sha256(data).hexdigest() + "." + ext
            (directory / filename).write_bytes(data)  # Preserve the selected file bytes.
            self.write_json(self.state / "post-content.json",
                            {**self.content_metadata(), "file": filename, "name": path.name, "includeImage": True})
            with self.lock:
                self.results = {}
                self.message = "เลือกรูปแล้ว รูปที่ต่างจากเดิมถือเป็นงานชุดใหม่และโพสต์กลุ่มเดิมได้อีกครั้ง"
            return self.content()
        finally:
            with self.lock:
                self.busy, self.action = False, None

    def snapshot(self):
        with self.lock:
            return {"status": self.status, "message": self.message, "busy": self.busy,
                    "browserOpen": self.opened, "scanComplete": self.complete, "hasDraft": self.has_draft,
                    "chromeVisible": self.desired_visible, "visibilityPending": self.opened and self.desired_visible != self.chrome_visible,
                    "visibilityError": self.visibility_error, "authStatus": self.auth_status,
                    "groups": [{"url": g.url, "name": g.name, "selected": g.url not in self.excluded_groups, **self.results.get(g.url, {"status": "waiting", "label": "ยังไม่ได้ทำ"})} for g in self.groups],
                    "logs": list(self.logs)}

    def progress(self, message):
        self.check()
        with self.lock:
            self.message = message
            self.logs.append({"time": datetime.now().astimezone().isoformat(timespec="seconds"), "message": message})
            self.logs = self.logs[-200:]

    def check(self):
        if self.cancelled.is_set() or self.stopping.is_set():
            raise StopRequested()
        self.sync_browser()

    def sync_browser(self):
        if not self.browser:
            return
        with self.lock:
            show = self.desired_visible
        try:
            self.browser.set_visible(show)
            with self.lock:
                self.chrome_visible = show
                self.visibility_error = ""
        except WebDriverException:
            with self.lock:
                if not self.visibility_error:
                    logging.warning("Could not change Chrome window visibility", exc_info=True)
                self.visibility_error = "ปรับหน้าต่าง Chrome ไม่สำเร็จ กรุณาตรวจหน้าต่าง Chrome"
                self.desired_visible = self.chrome_visible
        if time.monotonic() >= self.next_auth_probe:
            self.next_auth_probe = time.monotonic() + 1
            try:
                auth = self.browser.auth_status()
                if auth in {"logged_in", "logged_out"}:
                    with self.lock:
                        self.auth_status = auth
            except WebDriverException:
                pass

    def pause(self, seconds):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            self.check()
            self.cancelled.wait(min(.2, max(0, until - time.monotonic())))

    def save_visibility(self):
        self.state.mkdir(parents=True, exist_ok=True)
        path = self.state / "post-settings.json"
        temp = path.with_suffix(".json.next")
        temp.write_text(json.dumps({"chromeVisible": self.desired_visible}), encoding="utf-8")
        os.replace(temp, path)

    def command(self, raw):
        if not isinstance(raw, dict) or set(raw) - {"action", "interval", "visible", "url", "selected"}:
            raise ValueError("ข้อมูลคำขอไม่ถูกต้อง")
        action = raw.get("action")
        if action not in {"open", "login", "logout", "visibility", "selection", "scan", "preview", "post", "close_draft", "close", "stop"}:
            raise ValueError("ไม่รองรับคำสั่งนี้")
        if (action == "visibility" and type(raw.get("visible")) is not bool) or (action != "visibility" and "visible" in raw):
            raise ValueError("ตัวเลือกแสดง Chrome ไม่ถูกต้อง")
        if action == "selection":
            if set(raw) != {"action", "url", "selected"} or not isinstance(raw["url"], str) or type(raw["selected"]) is not bool:
                raise ValueError("ตัวเลือกกลุ่มไม่ถูกต้อง")
        elif "url" in raw or "selected" in raw:
            raise ValueError("ตัวเลือกกลุ่มใช้ได้เฉพาะคำสั่งเลือกกลุ่ม")
        interval = raw.get("interval", 120)
        if type(interval) is not int or not 1 <= interval <= 3600:
            raise ValueError("ระยะรอต้องเป็นจำนวนเต็ม 1–3600 วินาที")
        with self.lock:
            if self.stopping.is_set():
                raise ValueError("กำลังปิดโปรแกรม")
            if action == "visibility":
                self.desired_visible = raw["visible"]
                self.visibility_error = ""
                self.save_visibility()
                return self.snapshot()
            if action == "stop":
                self.cancelled.set()
                return self.snapshot()
            if self.busy:
                raise OverflowError("กำลังทำงาน กรุณารอหรือกดหยุดก่อน")
            if action == "selection":
                self.require_content_idle()
                if not self.complete or raw["url"] not in {g.url for g in self.groups}:
                    raise ValueError("กรุณาอ่านรายชื่อให้ครบและเลือกกลุ่มจากรายการ")
                if raw["selected"]:
                    self.excluded_groups.discard(raw["url"])
                else:
                    self.excluded_groups.add(raw["url"])
                return self.snapshot()
            if action in {"scan", "preview", "post"} and not self.opened:
                raise ValueError("กรุณาเปิด Facebook ก่อน")
            if action in {"preview", "post"} and (not self.complete or not self.groups):
                raise ValueError("กรุณาอ่านรายชื่อกลุ่มให้ครบก่อน")
            if action in {"preview", "post", "scan"} and self.has_draft:
                raise ValueError("กรุณาปิดตัวอย่างก่อนเริ่มขั้นตอนใหม่")
            if action in {"preview", "post"} and not any(g.url not in self.excluded_groups for g in self.groups):
                raise ValueError("กรุณาเลือกอย่างน้อยหนึ่งกลุ่มก่อนเริ่ม")
            if action in {"open", "login", "logout", "scan"}:
                self.complete = False
                self.groups, self.results = [], {}
                self.excluded_groups.clear()
            if action in {"login", "logout"}:
                self.desired_visible = True
                self.save_visibility()
            self.busy, self.status = True, "running"
            self.action = action
            self.message = {"open": "กำลังเปิด Chrome ของ DataView…", "login": "กำลังเปิด Facebook ให้เข้าสู่ระบบ…", "logout": "กำลังล้างคุกกี้ Facebook เฉพาะใน DataView…", "scan": "กำลังอ่านรายชื่อกลุ่มทั้งหมด…", "preview": "กำลังเตรียมตัวอย่างโดยไม่กดส่ง…", "post": "กำลังเริ่มโพสต์…", "close": "กำลังปิด Chrome และบันทึกการล็อกอิน…", "close_draft": "กำลังปิดตัวอย่าง…"}[action]
            self.cancelled.clear()
            self.commands.put((action, interval))
            return self.snapshot()

    def close_if_idle(self):
        with self.lock:
            if self.busy:
                if self.action == "close":
                    return  # Analysis waits for the shared lock until quit finishes.
                raise OverflowError("กรุณารอหรือหยุดงานโพสต์ก่อนเริ่มวิเคราะห์")
            if self.opened:
                self.command({"action": "close"})

    def close_browser(self):
        try:
            if self.browser:
                self.browser.driver.quit()
        finally:
            self.browser = None
            with self.lock:
                self.opened = self.complete = self.has_draft = False
            if self.owns_lock:
                self.browser_lock.release()
                self.owns_lock = False

    def launch_browser(self):
        self.close_browser()
        while not self.browser_lock.acquire(timeout=.25):
            self.check()
        self.owns_lock = True
        self.check()
        options = webdriver.ChromeOptions()
        options.add_argument("--start-maximized")
        options.page_load_strategy = "eager"  # A stalled Facebook image must not hold up navigation.
        driver = self.factory(options=options)
        self.browser = PostingBrowser(driver, self.check, self.progress)
        driver.set_page_load_timeout(60)
        with self.lock:
            self.opened = True
        self.sync_browser()

    def result(self, group, status, detail=""):
        with self.lock:
            self.results[group.url] = {"status": status, "label": STATUS_LABELS[status], "detail": detail}

    def posts(self, interval, preview):
        with self.lock:
            groups = [g for g in self.groups if g.url not in self.excluded_groups]
        if not groups:
            raise ValueError("กรุณาเลือกอย่างน้อยหนึ่งกลุ่มก่อนเริ่ม")
        content = self.content()
        message, image = content["message"], self.selected_image()[0] if content["includeImage"] else None
        campaign = campaign_id(message, image)
        ledger = Ledger(self.state / "post-history.sqlite3")
        try:
            for number, group in enumerate(groups, 1):
                self.check()
                previous = ledger.record(campaign, group.url)
                if previous and previous["status"] in BLOCK_RETRY:
                    self.result(group, previous["status"], previous["detail"])
                    continue
                self.progress(f"[{number}/{len(groups)}] {group.name}")
                attempted = False
                keep = False
                completed = False
                capacity_skip = False
                try:
                    self.browser.new_group(group)
                    dialog = self.browser.prepare(message, image)
                    if dialog is None:
                        status = "no_anonymous"
                    elif preview:
                        keep = True
                        self.progress("เตรียมตัวอย่างแล้ว ยังไม่ได้กดส่ง ตรวจใน Chrome แล้วกดปิดตัวอย่างก่อนเริ่มโพสต์")
                        return
                    else:
                        self.check()
                        ledger.set(campaign, group, "sending", "บันทึกก่อนกดส่ง; ห้ามส่งซ้ำอัตโนมัติ")
                        attempted = True
                        status = self.browser.submit(dialog)
                    if not preview:
                        ledger.set(campaign, group, status)
                    self.result(group, status)
                    completed = status in {"published", "pending", "submitted"}
                except GroupPendingLimit as error:
                    if attempted:
                        ledger.set(campaign, group, "needs_review", str(error))
                        self.result(group, "needs_review", str(error))
                        keep = True
                        raise CheckRequired("เริ่มส่งแล้วแต่กลุ่มแจ้งข้อจำกัด กรุณาตรวจผลก่อนส่งซ้ำ") from error
                    if not preview:
                        ledger.set(campaign, group, "pending_limit", str(error))
                    self.result(group, "pending_limit", str(error))
                    self.progress(f"ข้าม {group.name}: โพสต์รออนุมัติเต็ม")
                    capacity_skip = True
                except Exception as error:
                    status = "needs_review" if attempted else "restricted" if isinstance(error, Restriction) else "stopped" if isinstance(error, StopRequested) else "error"
                    if not preview:
                        ledger.set(campaign, group, status, str(error))
                    self.result(group, status, str(error))
                    keep = True
                    raise
                finally:
                    try:
                        if not keep:
                            try:
                                if completed:
                                    self.progress("ส่งแล้ว รอ 2 วินาทีก่อนปิดแท็บกลุ่ม")
                                    self.pause(2)
                            finally:
                                self.browser.close_draft()
                    finally:
                        ledger.export(self.state / "post-results.csv")
                if capacity_skip:
                    continue
                if number < len(groups):
                    self.progress(f"รอ {interval} วินาทีก่อนกลุ่มถัดไป")
                    self.pause(interval)
            self.progress("ตรวจรายการกลุ่มที่เลือกครบแล้ว ดูผลในตารางและ post-results.csv")
        finally:
            ledger.close()

    def run(self):
        try:
            while not self.stopping.is_set():
                try:
                    action, interval = self.commands.get(timeout=.25)
                except queue.Empty:
                    self.sync_browser()
                    continue
                try:
                    self.check()
                    if action in {"open", "login"}:
                        self.launch_browser()
                        self.browser.open()
                        self.sync_browser()
                        self.progress("เปิด Facebook แล้ว หากยังไม่ได้เข้าสู่ระบบ ให้ล็อกอินใน Chrome จากนั้นกดอ่านรายชื่อกลุ่ม")
                    elif action == "logout":
                        if self.browser is None:
                            self.launch_browser()
                        self.browser.close_draft()
                        self.browser.clear_facebook_cookies()
                        self.browser.driver.get("https://www.facebook.com/login/")
                        self.next_auth_probe = 0
                        self.sync_browser()
                        self.progress("ล้างคุกกี้ Facebook ใน DataView แล้ว การล็อกอินแพลตฟอร์มอื่นและประวัติโพสต์ยังอยู่")
                    elif action == "scan":
                        groups, expected = self.browser.scan()
                        with self.lock:
                            self.groups, self.complete = groups, True
                        self.state.mkdir(parents=True, exist_ok=True)
                        (self.state / "post-groups.json").write_text(json.dumps({"expected": expected, "groups": [{"url": g.url, "name": g.name} for g in groups]}, ensure_ascii=False, indent=2), encoding="utf-8")
                        self.progress(f"อ่านครบ {len(groups)} กลุ่มแล้ว พร้อมเตรียมตัวอย่างหรือเริ่มโพสต์")
                    elif action in {"preview", "post"}:
                        self.posts(interval, action == "preview")
                    elif action == "close_draft":
                        self.browser.close_draft()
                        self.progress("ปิดตัวอย่างแล้ว พร้อมเริ่มโพสต์")
                    elif action == "close":
                        self.close_browser()
                        self.progress("ปิด Chrome แล้ว การล็อกอินยังเก็บอยู่ใน DataView")
                    with self.lock:
                        self.status = "idle"
                except StopRequested:
                    with self.lock:
                        self.status, self.message = "stopped", "หยุดแล้ว เก็บประวัติกลุ่มที่ส่งไว้เพื่อป้องกันส่งซ้ำ"
                except Exception as error:
                    logging.exception("Facebook posting action %s failed", action)
                    with self.lock:
                        self.status = "error"
                        self.message = str(error) if isinstance(error, (ValueError, CheckRequired, Restriction)) else f"หยุดระหว่าง{self.browser.phase if self.browser else 'เปิด Chrome'} กรุณาดูรายละเอียดในบันทึกการทำงาน"
                        self.logs.append({"time": datetime.now().astimezone().isoformat(timespec="seconds"), "message": self.message})
                        self.logs = self.logs[-200:]
                    if action in {"open", "login", "logout"}:
                        try:
                            self.close_browser()
                        except Exception:
                            pass
                finally:
                    with self.lock:
                        self.has_draft = bool(self.browser and self.browser.draft)
                        self.busy = False
                        self.action = None
        finally:
            self.close_browser()

    def stop(self):
        self.stopping.set()
        self.cancelled.set()
