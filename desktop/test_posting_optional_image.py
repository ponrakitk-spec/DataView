"""Optional attachments using temporary files and a fake posting browser; never contact Facebook."""
import hashlib
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from PIL import Image

from desktop.bridge import DesktopAPI
from desktop.posting import PostingService
from desktop.posting_store import Group, Ledger, campaign_id


class OptionalImageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.state = Path(self.temp.name) / "state"
        self.service = PostingService(threading.Lock(), state=self.state)
        self.api = DesktopAPI(posting=self.service)
        self.image = Path(self.temp.name) / "optional.png"
        Image.new("RGB", (30, 20), "blue").save(self.image)
        self.group = Group("https://www.facebook.com/groups/123/", "Synthetic test group")

    def tearDown(self):
        self.api._stop()
        self.api._join(3)
        self.temp.cleanup()

    def mode(self, enabled, message="Synthetic posting message"):
        result = self.api.request("POST", "/api/posting/content", {"message": message, "includeImage": enabled})
        self.assertEqual(result["status"], 200, result)
        return result["body"]

    def fake_browser(self):
        self.service.groups = [self.group]
        self.service.browser = MagicMock()
        self.service.browser.draft = None
        self.service.browser.submit.return_value = "published"
        self.service.pause = lambda _: None
        return self.service.browser

    def test_old_content_defaults_to_an_attachment_and_preserves_old_image_campaign_keys(self):
        content = self.service.content()
        self.assertIs(content["includeImage"], True)
        image = self.service.selected_image()[0]
        expected = hashlib.sha256(content["message"].encode("utf-8") + b"\0" + image.read_bytes()).hexdigest()
        self.assertEqual(campaign_id(content["message"], image), expected)

    def test_text_only_campaign_is_stable_and_distinct_from_each_image_campaign(self):
        first = campaign_id("Synthetic message", None)
        self.assertEqual(first, campaign_id("Synthetic message", None))
        self.assertNotEqual(first, campaign_id("Different message", None))
        self.assertNotEqual(first, campaign_id("Synthetic message", self.image))
        self.assertNotEqual(first, campaign_id("Synthetic message", self.service.selected_image()[0]))

    def test_disabling_hides_the_attachment_without_deleting_selected_bytes(self):
        self.service.choose_image(lambda: [str(self.image)])
        selected = self.service.selected_image()[0]
        before = selected.read_bytes()
        content = self.mode(False)
        self.assertIs(content["includeImage"], False)
        self.assertEqual(content["imagePreview"], "")
        self.assertEqual(content["imageName"], "")
        self.assertEqual(selected.read_bytes(), before)
        content = self.mode(True)
        self.assertIs(content["includeImage"], True)
        self.assertEqual(content["imageName"], self.image.name)
        self.assertTrue(content["imagePreview"].startswith("data:image/png;base64,"))

    def test_disabled_mode_survives_restart_and_legacy_message_edit_does_not_reenable_it(self):
        self.mode(False)
        other = PostingService(threading.Lock(), state=self.state)
        try:
            self.assertIs(other.content()["includeImage"], False)
            self.assertIs(other.update_message("Edited after restart")["includeImage"], False)
        finally:
            other.stop()
            other.thread.join(3)
        self.assertIs(self.service.content()["includeImage"], False)

    def test_text_only_content_does_not_require_a_bundled_image_file(self):
        self.mode(False)
        assets = Path(self.temp.name) / "text-only-assets"
        assets.mkdir()
        (assets / "message.txt").write_text("Default test text", encoding="utf-8")
        self.service.assets = assets
        self.assertIs(self.service.content()["includeImage"], False)
        browser = self.fake_browser()
        self.service.posts(1, False)
        browser.prepare.assert_called_once_with("Synthetic posting message", None)

    def test_text_only_preview_never_submits_or_marks_a_group_sent(self):
        self.mode(False)
        browser = self.fake_browser()
        self.service.posts(1, True)
        browser.prepare.assert_called_once_with("Synthetic posting message", None)
        browser.submit.assert_not_called()
        ledger = Ledger(self.state / "post-history.sqlite3")
        try:
            self.assertIsNone(ledger.status(campaign_id("Synthetic posting message", None), self.group.url))
        finally:
            ledger.close()

    def test_text_only_duplicate_is_skipped_and_mode_changes_do_not_erase_image_history(self):
        browser = self.fake_browser()
        self.mode(True)
        self.service.posts(1, False)
        self.assertEqual(browser.submit.call_count, 1)
        self.mode(False)
        self.service.posts(1, False)
        self.assertEqual(browser.submit.call_count, 2)
        self.assertIsNone(browser.prepare.call_args.args[1])
        self.service.posts(1, False)
        self.mode(True)
        self.service.posts(1, False)
        self.mode(False)
        self.service.posts(1, False)
        self.assertEqual(browser.submit.call_count, 2)

    def test_text_only_preset_restores_its_mode_even_after_selecting_an_image(self):
        self.mode(False, "Saved without image")
        saved = self.service.preset_command({"action": "save", "name": "Text only", "message": "Saved without image"})
        self.service.choose_image(lambda: [str(self.image)])
        self.assertIs(self.service.content()["includeImage"], True)
        loaded = self.service.preset_command({"action": "load", "id": saved["selectedId"]})
        self.assertIs(loaded["content"]["includeImage"], False)
        self.assertEqual(loaded["content"]["imagePreview"], "")
        self.assertEqual(loaded["content"]["message"], "Saved without image")

    def test_legacy_preset_without_mode_still_restores_its_image(self):
        self.state.mkdir(exist_ok=True)
        old = {"id": "legacy", "name": "Legacy", "message": "Legacy text", "file": "", "imageName": "carslan-original.jpg"}
        (self.state / "post-presets.json").write_text(json.dumps([old]), encoding="utf-8")
        self.mode(False)
        loaded = self.service.preset_command({"action": "load", "id": "legacy"})
        self.assertIs(loaded["content"]["includeImage"], True)
        self.assertTrue(loaded["content"]["imagePreview"].startswith("data:image/"))

    def test_disabled_preset_can_load_without_the_unused_image_file(self):
        self.state.mkdir(exist_ok=True)
        preset = {"id": "text", "name": "Text", "message": "Only text", "file": "a" * 64 + ".png",
                  "imageName": "missing.png", "includeImage": False}
        (self.state / "post-presets.json").write_text(json.dumps([preset]), encoding="utf-8")
        loaded = self.service.preset_command({"action": "load", "id": "text"})
        self.assertIs(loaded["content"]["includeImage"], False)

    def test_selecting_an_image_reenables_it_but_cancelling_does_not(self):
        self.mode(False)
        self.assertIs(self.service.choose_image(lambda: None)["includeImage"], False)
        chosen = self.service.choose_image(lambda: [str(self.image)])
        self.assertIs(chosen["includeImage"], True)
        self.assertEqual(chosen["imageName"], self.image.name)

    def test_nonboolean_modes_and_untrusted_paths_are_rejected_without_changes(self):
        before = self.service.content()
        for value in [0, 1, "false", None, [], {}]:
            with self.subTest(value=value):
                response = self.api.request("POST", "/api/posting/content", {"message": "Changed", "includeImage": value})
                self.assertEqual(response["status"], 400)
                self.assertEqual(self.service.content(), before)
        response = self.api.request("POST", "/api/posting/content",
                                    {"message": "Changed", "includeImage": False, "file": "C:/secret.jpg"})
        self.assertEqual(response["status"], 400)
        self.assertEqual(self.service.content(), before)

    def test_busy_or_draft_blocks_mode_changes_and_empty_text_is_still_invalid(self):
        before = self.service.content()
        for flag in ["busy", "has_draft"]:
            setattr(self.service, flag, True)
            try:
                response = self.api.request("POST", "/api/posting/content", {"message": "Changed", "includeImage": False})
                self.assertEqual(response["status"], 429)
                self.assertEqual(self.service.content(), before)
            finally:
                setattr(self.service, flag, False)
        response = self.api.request("POST", "/api/posting/content", {"message": " ", "includeImage": False})
        self.assertEqual(response["status"], 400)
        self.assertEqual(self.service.content(), before)


if __name__ == "__main__":
    unittest.main()
