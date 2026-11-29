"""Image selection, named presets, and compatible posting history."""
import base64
import csv
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from PIL import Image

from desktop.bridge import DesktopAPI
from desktop.posting import PostingService, asset_directory
from desktop.posting_store import Group, Ledger, campaign_id

GROUP = "https://www.facebook.com/groups/123/"


class HistoryCompatibilityTests(unittest.TestCase):
    def test_legacy_link_column_does_not_reset_history_or_appear_in_api_and_csv(self):
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp)
            service = PostingService(threading.Lock(), state=state)
            try:
                campaign = campaign_id(service.content()['message'], service.selected_image()[0])
                path = state / 'post-history.sqlite3'
                db = sqlite3.connect(path)
                db.execute("CREATE TABLE results(campaign TEXT,url TEXT,name TEXT,status TEXT,detail TEXT,updated TEXT,post_url TEXT NOT NULL DEFAULT '',PRIMARY KEY(campaign,url))")
                db.execute("INSERT INTO results VALUES(?,?,'Old','published','keep','2026-11-27','https://www.facebook.com/share/p/example/')", (campaign, GROUP))
                db.commit(); db.close()
                service.groups = [Group(GROUP, 'Old')]
                service.browser = MagicMock()
                service.posts(1, False)
                service.browser.new_group.assert_not_called()
                row = service.snapshot()['groups'][0]
                self.assertEqual(row['status'], 'published')
                self.assertEqual(row['detail'], 'keep')
                self.assertNotIn('postUrl', row)
                ledger = Ledger(path)
                try:
                    self.assertEqual(ledger.record(campaign, GROUP), {'status': 'published', 'detail': 'keep'})
                    ledger.set('new', Group(GROUP, 'New'), 'pending')
                    ledger.export(state / 'results.csv')
                finally:
                    ledger.close()
                with (state / 'results.csv').open(encoding='utf-8-sig', newline='') as stream:
                    reader = csv.DictReader(stream)
                    self.assertNotIn('post_url', reader.fieldnames)
                    rows = list(reader)
                self.assertEqual({row['status'] for row in rows}, {'published', 'pending'})
            finally:
                service.stop(); service.thread.join(3)


class ImageSelectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.state = Path(self.temp.name) / "state"
        self.service = PostingService(threading.Lock(), state=self.state)
        self.image = Path(self.temp.name) / "ภาพใหม่.png"
        Image.new("RGB", (90, 70), "blue").save(self.image)

    def tearDown(self):
        self.service.stop()
        self.service.thread.join(3)
        self.temp.cleanup()

    def test_selection_preserves_file_bytes_and_changes_campaign_and_survives_restart(self):
        original = self.service.selected_image()[0]
        self.service.results = {GROUP: {"status": "published"}}
        content = self.service.choose_image(lambda: [str(self.image)])
        chosen = self.service.selected_image()[0]
        self.assertEqual(chosen.read_bytes(), self.image.read_bytes())
        self.assertEqual(base64.b64decode(content["imagePreview"].split(",")[1]), self.image.read_bytes())
        self.assertEqual(content["imageName"], self.image.name)
        self.assertNotEqual(campaign_id(content["message"], original), campaign_id(content["message"], chosen))
        self.assertEqual(self.service.results, {})
        other = PostingService(threading.Lock(), state=self.state)
        try:
            self.assertEqual(other.content(), content)
        finally:
            other.stop(); other.thread.join(3)
        self.service.command({"action": "visibility", "visible": False})
        self.assertEqual(self.service.selected_image()[0], chosen)

    def test_cancel_and_invalid_image_preserve_previous_selection(self):
        previous = self.service.choose_image(lambda: [str(self.image)])
        self.assertEqual(self.service.choose_image(lambda: None), previous)
        invalid = Path(self.temp.name) / "bad.jpg"
        invalid.write_text("not a picture")
        with self.assertRaises(ValueError):
            self.service.choose_image(lambda: [str(invalid)])
        self.assertEqual(self.service.content(), previous)
        self.assertFalse(self.service.busy)

    def test_cannot_change_during_job_or_with_existing_draft(self):
        picker = MagicMock()
        for flag in ("busy", "has_draft"):
            setattr(self.service, flag, True)
            with self.assertRaises(OverflowError):
                self.service.choose_image(picker)
            setattr(self.service, flag, False)
        picker.assert_not_called()

    def test_bridge_uses_native_picker_and_rejects_frontend_file_paths(self):
        api = DesktopAPI(posting=self.service)
        api._window = MagicMock()
        api._window.create_file_dialog.return_value = [str(self.image)]
        try:
            rejected = api.request("POST", "/api/posting/image", {"path": str(self.image)})
            self.assertEqual(rejected["status"], 400)
            api._window.create_file_dialog.assert_not_called()
            selected = api.request("POST", "/api/posting/image", {})
            self.assertEqual(selected["status"], 200)
            self.assertEqual(selected["body"]["imageName"], self.image.name)
            self.assertFalse(api._window.create_file_dialog.call_args.kwargs["allow_multiple"])
        finally:
            api._stop(); api._join(3)



    def test_named_presets_restore_both_text_and_image_after_restart_and_delete_keeps_content(self):
        original = self.service.content()
        first = self.service.preset_command({"action": "save", "name": "ชุดต้นฉบับ", "message": original["message"]})
        self.service.choose_image(lambda: [str(self.image)])
        text = "✨ ข้อความใหม่\nบรรทัดที่สอง พร้อมลิงก์ https://example.com/\n"
        second = self.service.preset_command({"action": "save", "name": "งานใหม่", "message": text})
        custom = self.service.content()
        self.assertEqual(custom["message"], text)
        other = PostingService(threading.Lock(), state=self.state)
        try:
            self.assertEqual(len(other.presets()), 2)
            self.assertEqual(other.content(), custom)
            loaded = other.preset_command({"action": "load", "id": first["selectedId"]})
            self.assertEqual(loaded["content"], original)
            loaded = other.preset_command({"action": "load", "id": second["selectedId"]})
            self.assertEqual(loaded["content"], custom)
            deleted = other.preset_command({"action": "delete", "id": second["selectedId"]})
            self.assertEqual(deleted["content"], custom)
            self.assertEqual([p["name"] for p in deleted["presets"]], ["ชุดต้นฉบับ"])
        finally:
            other.stop(); other.thread.join(3)

    def test_new_message_is_used_and_renaming_or_deleting_preset_does_not_reset_history(self):
        group = Group(GROUP, "One")
        self.service.groups = [group]
        self.service.browser = MagicMock()
        self.service.browser.submit.return_value = "published"
        self.service.pause = lambda _: None
        self.service.posts(1, False)
        text = "ข้อความที่แก้ไขใหม่ 💄\nสำหรับทดสอบ"
        saved = self.service.preset_command({"action": "save", "name": "งาน A", "message": text})
        self.service.posts(1, False)
        self.assertEqual(self.service.browser.prepare.call_args.args[0], text)
        self.assertEqual(self.service.browser.submit.call_count, 2)
        self.service.preset_command({"action": "save", "name": "งาน A อีกชื่อ", "message": text})
        self.service.preset_command({"action": "load", "id": saved["selectedId"]})
        self.service.preset_command({"action": "delete", "id": saved["selectedId"]})
        self.service.posts(1, False)
        self.assertEqual(self.service.browser.submit.call_count, 2)

    def test_invalid_presets_and_busy_changes_are_rejected_without_altering_saved_content(self):
        saved = self.service.preset_command({"action": "save", "name": "Valid", "message": "Keep this text"})
        invalid = [{"action": "save", "name": "Valid", "message": "Overwrite"},
                   {"action": "save", "name": "", "message": "x"},
                   {"action": "save", "name": "x", "message": " "},
                   {"action": "save", "name": "x", "message": "x" * 60001},
                   {"action": "load", "id": "missing"},
                   {"action": "load", "id": saved["selectedId"], "file": "C:/secret.jpg"}]
        for raw in invalid:
            with self.subTest(raw=str(raw)[:100]), self.assertRaises(ValueError):
                self.service.preset_command(raw)
        self.assertEqual(self.service.content()["message"], "Keep this text")
        self.assertEqual(len(self.service.presets()), 1)
        for flag in ("busy", "has_draft"):
            setattr(self.service, flag, True)
            with self.assertRaises(OverflowError):
                self.service.update_message("Changed")
            with self.assertRaises(OverflowError):
                self.service.preset_command({"action": "delete", "id": saved["selectedId"]})
            setattr(self.service, flag, False)

    def test_bridge_edits_and_lists_named_presets_without_accepting_paths(self):
        api = DesktopAPI(posting=self.service)
        try:
            self.assertEqual(api.request("POST", "/api/posting/content", {"message": "ทดสอบข้อความใหม่"})["status"], 200)
            self.assertEqual(api.request("POST", "/api/posting/content", {"message": "x", "file": "C:/secret"})["status"], 400)
            result = api.request("POST", "/api/posting/presets", {"action": "save", "name": "ชื่อชุด", "message": "ทดสอบข้อความใหม่"})
            self.assertEqual(result["status"], 200)
            self.assertEqual(api.request("GET", "/api/posting/presets")["body"]["presets"][0]["name"], "ชื่อชุด")
        finally:
            api._stop(); api._join(3)


if __name__ == "__main__":
    unittest.main()
