"""Selected groups are enforced before opening a tab; no Facebook access."""
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from desktop.posting import PostingService
from desktop.posting_store import Group, Ledger, campaign_id


class GroupSelectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.service = PostingService(threading.Lock(), state=Path(self.temp.name))
        self.groups = [Group(f"https://www.facebook.com/groups/{number}/", name)
                       for number, name in enumerate(("รีวิวสินค้า", "บิวตี้", "ครีเอเตอร์"), 1)]
        self.service.groups = list(self.groups)
        self.service.complete = self.service.opened = True
        self.service.browser = MagicMock()
        self.service.browser.draft = None
        self.service.browser.submit.return_value = "published"
        self.service.pause = lambda _: None

    def tearDown(self):
        self.service.stop()
        self.service.thread.join(3)
        self.temp.cleanup()

    def select(self, index, selected):
        return self.service.command({"action": "selection", "url": self.groups[index].url, "selected": selected})

    def test_default_all_and_unchecking_does_not_modify_existing_results(self):
        self.assertTrue(all(group["selected"] for group in self.service.snapshot()["groups"]))
        self.service.result(self.groups[0], "published")
        snapshot = self.select(0, False)
        self.assertEqual([g["selected"] for g in snapshot["groups"]], [False, True, True])
        self.assertEqual(snapshot["groups"][0]["status"], "published")
        self.assertTrue(self.select(0, True)["groups"][0]["selected"])

    def test_only_checked_groups_are_opened_sent_and_written_to_history(self):
        self.select(0, False)
        self.select(2, False)
        self.service.posts(1, False)
        self.service.browser.new_group.assert_called_once_with(self.groups[1])
        self.service.browser.submit.assert_called_once()
        content = self.service.content()
        campaign = campaign_id(content["message"], self.service.selected_image()[0])
        ledger = Ledger(Path(self.temp.name) / "post-history.sqlite3")
        try:
            self.assertIsNone(ledger.status(campaign, self.groups[0].url))
            self.assertEqual(ledger.status(campaign, self.groups[1].url), "published")
            self.assertIsNone(ledger.status(campaign, self.groups[2].url))
        finally:
            ledger.close()

    def test_preview_uses_first_checked_group_without_sending(self):
        self.select(0, False)
        self.service.posts(1, True)
        self.service.browser.new_group.assert_called_once_with(self.groups[1])
        self.service.browser.submit.assert_not_called()

    def test_no_selection_rejects_preview_and_post_without_opening_tabs(self):
        for index in range(3):
            self.select(index, False)
        for action in ("preview", "post"):
            with self.assertRaises(ValueError):
                self.service.command({"action": action})
            with self.assertRaises(ValueError):
                self.service.posts(1, action == "preview")
        self.service.browser.new_group.assert_not_called()
        self.assertFalse((Path(self.temp.name) / "post-history.sqlite3").exists())

    def test_new_scan_defaults_to_all_groups_selected(self):
        self.select(0, False)
        self.service.browser.scan.return_value = (list(self.groups), 3)
        self.service.command({"action": "scan"})
        until = time.monotonic() + 3
        while self.service.snapshot()["busy"] and time.monotonic() < until:
            time.sleep(.01)
        snapshot = self.service.snapshot()
        self.assertTrue(snapshot["scanComplete"])
        self.assertTrue(all(group["selected"] for group in snapshot["groups"]))

    def test_rejects_unknown_groups_bad_types_and_changes_during_work_or_draft(self):
        for raw in ({"action": "selection", "url": "https://www.facebook.com/groups/999/", "selected": False},
                    {"action": "selection", "url": self.groups[0].url, "selected": "false"},
                    {"action": "selection", "url": self.groups[0].url},
                    {"action": "post", "url": self.groups[0].url, "selected": False}):
            with self.assertRaises(ValueError):
                self.service.command(raw)
        self.service.complete = False
        with self.assertRaises(ValueError):
            self.select(0, False)
        self.service.complete = True
        for flag in ("busy", "has_draft"):
            setattr(self.service, flag, True)
            with self.assertRaises(OverflowError):
                self.select(0, False)
            setattr(self.service, flag, False)
        self.assertTrue(all(group["selected"] for group in self.service.snapshot()["groups"]))


if __name__ == "__main__":
    unittest.main()
