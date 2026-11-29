"""Name-value trial scoring and reader guards using invented JSON only."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from desktop import ocr_name_value_trial as subject
from desktop.ocr_engine_compare import digest


NAME = "กิ่งแก้ว สมมติ" + "ทดสอบ" * 20
WRONG = NAME[:-1] + "ข"


class NameValueTrialTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory(prefix="dataview-name-value-test-")
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.work, self.dataset = root / "work", root / "dataset"
        self.work.mkdir()
        self.dataset.mkdir()
        self.config, self.segments, self.decisions = [root / f"{name}.json" for name in ("config", "segments", "decisions")]
        self.entries, self.capture, self.rows, self.choices, cases = [], {"rows": []}, [], [], []
        for index in range(72):
            key = f"SYN-{index:02d}"
            expected = {"name": NAME, "address": "99 ถนนสมมติ", "taxId": "0000000000000"}
            fields = {**expected, "name": NAME if index < 56 else WRONG}
            self.entries.append({"id": key})
            self.capture["rows"].append({"id": key, "nameRow": {"kind": "row"}, "ms": 100,
                                        "scan": {"fields": fields, "review": ["name"], "attempts": []}})
            self.rows.append({"id": key, "ms": 10})
            self.choices.append({"id": key, "candidate": NAME, "combined": NAME, "reason": None, "kinds": ["value"]})
            cases.append({"id": key, "variant": "clear", "cardExpected": expected})
        self.write(self.work / "plan.json", {"dataset": str(self.dataset.resolve())})
        self.write(self.dataset / "cases.json", cases)
        self.write(self.config, {})
        self.save_results()

    def write(self, path, data):
        path.write_text(json.dumps(data), encoding="utf-8")

    def save_results(self):
        self.write(self.segments, {"configSha256": digest(self.config.read_bytes()), "rows": self.rows,
                                   "coldInitMs": 0, "peakWorkingSetBytes": 0})
        self.write(self.decisions, {"segmentsSha256": digest(self.segments.read_bytes()),
                                    "replayEqualsBaseline": 72, "decisions": self.choices})

    def score(self, dataset=None):
        with patch.object(subject, "verify_plan", return_value=self.entries), \
                patch.object(subject, "load_capture", return_value=self.capture):
            return subject.score(dataset or self.dataset, self.work, self.config, self.segments, self.decisions)

    def test_successful_criteria_have_a_positive_control(self):
        self.assertTrue(self.score()["criteriaMet"])

    def test_loss_rejects_even_a_large_increase_in_total_exact_names(self):
        self.choices[0]["candidate"] = self.choices[0]["combined"] = WRONG
        self.save_results()
        result = self.score()
        self.assertEqual(result["results"]["all"]["previouslyExactLost"], 1)
        self.assertEqual(result["results"]["all"]["competed"]["exact"], 71)
        self.assertTrue(result["criteria"]["nameExactAbove54"])
        self.assertFalse(result["criteriaMet"])

    def test_foreign_answer_dataset_is_rejected_before_answers_are_read(self):
        foreign = self.dataset.parent / "foreign-dataset"
        foreign.mkdir()
        self.write(foreign / "cases.json", json.loads((self.dataset / "cases.json").read_text(encoding="utf-8")))
        with self.assertRaises(ValueError):
            self.score(foreign)

    def test_reader_cannot_replace_verified_ids_with_capture_ids(self):
        # A self-consistent capture/ledger may still belong to a different cohort.
        capture = {"origin": "automatic", "rows": [{"id": "OTHER", "crop": None}]}
        self.write(self.work / "capture.json", capture)
        self.write(self.work / "crops.json", {"origin": "automatic", "planSha256": digest((self.work / "plan.json").read_bytes()),
                                               "captureSha256": digest((self.work / "capture.json").read_bytes()), "files": {}})
        models, output = self.work.parent / "models", self.work.parent / "output.json"
        fake_psutil = SimpleNamespace(Process=lambda: SimpleNamespace(memory_info=lambda: SimpleNamespace(peak_wset=0)))
        with patch.object(subject, "verified_entries", return_value=[{"id": "SYN-VERIFIED"}]), \
                patch.object(subject, "locked"), patch.object(subject, "block_network"), \
                patch.object(subject, "paddle_reader", return_value=lambda path: []) as reader, \
                patch.object(subject, "write_new") as write, patch.dict("sys.modules", {"psutil": fake_psutil}):
            with self.assertRaises(ValueError):
                subject.read_crops(self.work, models, self.config, output)
            reader.assert_not_called()
            write.assert_not_called()


if __name__ == "__main__":
    unittest.main()
