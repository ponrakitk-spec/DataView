"""Offline error-analysis contracts: invented JSON/text only, no images or OCR."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from desktop import ocr_name_error_analysis as subject
from desktop.ocr_benchmark import canonical
from desktop.ocr_engine_compare import digest


class CharacterAnalysisTests(unittest.TestCase):
    def test_identical_text_has_no_edits(self):
        self.assertEqual(subject.edits("กิ่งแก้ว", "กิ่งแก้ว"), [])

    def test_missing_tone_mark_is_not_a_consonant_replacement(self):
        self.assertEqual(subject.edits("แกว", "แก้ว"), [("missing", "้", "")])

    def test_replaced_vowel_and_extra_consonant_have_the_right_direction(self):
        self.assertEqual(subject.edits("ปิยะ", "ปียะ"), [("replaced", "ี", "ิ")])
        self.assertEqual(subject.edits("กผาน", "กาน"), [("extra", "", "ผ")])

    def test_nfkc_sara_am_decomposition_counts_the_missing_mark_once(self):
        target = canonical("กำ")
        self.assertEqual(target, "ก\u0e4dา")
        self.assertEqual(subject.edits(canonical("กา"), target), [("missing", "\u0e4d", "")])

    def test_base_with_following_combining_marks_stays_together(self):
        self.assertEqual(subject.clusters("กิ้ข"), ["กิ้", "ข"])
        self.assertEqual(subject.clusters(canonical("กำ")), ["ก\u0e4d", "า"])


class SavedAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory(prefix="dataview-name-analysis-test-")
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.dataset, self.work, self.deskew = [root / name for name in ("dataset", "work", "deskew")]
        for folder in (self.dataset, self.work, self.deskew):
            folder.mkdir()
        targets = ["กิ่งแก้ว สมมติ", "ปิยะ สมมติ", "กานต์ สมมติ"]
        winners = ["กิงแก้ว สมมติ", "ปียะ สมมติ", targets[2]]
        cases, rows, trial, self.replayed = [], [], [], []
        for index, (target, winner) in enumerate(zip(targets, winners)):
            key = f"SYN-{index}"
            fields = {"name": winner, "address": "99 ถนนสมมติ", "taxId": "0000000000000"}
            values = [("original", winner, 99)]
            values += [("contrast", target, 10)] if index == 0 else [("nameLine", "", 10)]
            attempts = [{"profile": profile, "confidence": confidence, "fields": {**fields, "name": name}}
                        for profile, name, confidence in values]
            rows.append({"id": key, "scan": {"fields": fields, "attempts": attempts}})
            self.replayed.append({"fields": deepcopy(fields), "names": [a["fields"]["name"] for a in attempts]})
            trial.append({"id": key})
            cases.append({"id": key, "split": "development", "synthetic": True, "variant": "clear",
                          "templateId": key, "cardExpected": {**fields, "name": target}})
        self.write(self.dataset, "cases.json", cases)
        self.write(self.dataset, "dataset.json", {"synthetic": True})
        self.write(self.work, "plan.json", {"entries": [{"id": row["id"]} for row in rows],
                   "sources": {name: digest((self.dataset / name).read_bytes()) for name in ("cases.json", "dataset.json")}})
        self.write(self.work, "capture.json", {"synthetic": True, "rows": rows,
                   "sourceSha256": {"web/src/lib/withholding-ocr.ts": digest(subject.PARSER.read_bytes())}})
        self.write(self.work, "crops.json", {"planSha256": digest((self.work / "plan.json").read_bytes()),
                   "captureSha256": digest((self.work / "capture.json").read_bytes())})
        self.write(self.deskew, "config.json", {"planSha256": digest((self.work / "plan.json").read_bytes())})
        self.write(self.deskew, "trial.json", {"configSha256": digest((self.deskew / "config.json").read_bytes()), "rows": trial})

    def write(self, folder, name, value):
        (folder / name).write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")

    def test_summary_partition_counts_every_wrong_name_once(self):
        with patch.object(subject, "replay", return_value=self.replayed):
            records, hashes, matches = subject.analyse(self.dataset, self.work, self.deskew)
        result = subject.summarise(records, hashes, matches)
        self.assertEqual(matches, 3)
        self.assertEqual(result["wrong"]["total"], 2)
        self.assertEqual(result["selection"]["correctCandidateExistsButNotChosen"], 1)
        self.assertEqual(result["selection"]["noCandidateCorrect"], 1)
        self.assertEqual(sum(result["correctSources"]["all72"].values()), 3)

    def test_changed_capture_is_rejected_before_replay(self):
        with (self.work / "capture.json").open("a", encoding="utf-8") as output:
            output.write(" ")
        with patch.object(subject, "replay") as replay:
            with self.assertRaisesRegex(ValueError, "do not belong together"):
                subject.analyse(self.dataset, self.work, self.deskew)
            replay.assert_not_called()

    def test_changed_config_is_rejected_before_replay(self):
        with (self.deskew / "config.json").open("a", encoding="utf-8") as output:
            output.write(" ")
        with patch.object(subject, "replay") as replay:
            with self.assertRaisesRegex(ValueError, "do not belong together"):
                subject.analyse(self.dataset, self.work, self.deskew)
            replay.assert_not_called()

    def test_replay_disagreement_blocks_selection_attribution(self):
        replayed = deepcopy(self.replayed)
        replayed[0]["fields"]["name"] = "ชื่ออื่น สมมติ"
        with patch.object(subject, "replay", return_value=replayed):
            with self.assertRaisesRegex(ValueError, "replay does not reproduce"):
                subject.analyse(self.dataset, self.work, self.deskew)


if __name__ == "__main__":
    unittest.main()
