"""Offline competition analysis: invented JSON and scores only, no images or OCR."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from desktop import ocr_name_competition_analysis as subject
from desktop.ocr_engine_compare import digest


NAME = "กิ่งแก้ว สมมติ"
WRONG = "กิงแก้ว สมมติ"


def option(index, value=NAME, score=120, profile="nameLine"):
    return {"index": index, "value": value, "score": score, "profile": profile,
            "confidence": score - 25, "agreeing": 1}


class CompactTests(unittest.TestCase):
    def test_removes_every_ecmascript_whitespace_character(self):
        spaces = ("\t\n\v\f\r \u00a0\u1680" +
                  "".join(chr(code) for code in range(0x2000, 0x200b)) +
                  "\u2028\u2029\u202f\u205f\u3000\ufeff")
        for character in spaces:
            with self.subTest(codepoint=f"U+{ord(character):04X}"):
                self.assertEqual(subject.compact("a" + character + "b"), "ab")

    def test_preserves_controls_and_format_characters_not_removed_by_javascript(self):
        for character in "\u001c\u001d\u001e\u001f\u0085\u180e\u200b":
            with self.subTest(codepoint=f"U+{ord(character):04X}"):
                self.assertEqual(subject.compact("a" + character + "b"), "a" + character + "b")

    def test_normalizes_nfc_without_compatibility_folding(self):
        self.assertEqual(subject.compact("e\u0301"), "\u00e9")
        self.assertEqual(subject.compact("\uff21"), "\uff21")
        self.assertNotEqual(subject.compact("\uff21"), subject.compact("A"))
        self.assertEqual(subject.compact("\u0e33"), "\u0e33")


class ContestTests(unittest.TestCase):
    def test_no_different_name_has_no_opponent_or_margin(self):
        item = {"before": [option(0)], "after": [option(1, score=121), option(0)], "appendedIndex": 1}
        result = subject.contest(item)
        self.assertIsNone(result["opponent"])
        self.assertIsNone(result["margin"])

    def test_spacing_variants_are_not_different_names_in_a_contest(self):
        item = {"before": [option(0)], "after": [option(1, "กิ่งแก้ว  สมมติ", 121), option(0)], "appendedIndex": 1}
        result = subject.contest(item)
        self.assertIsNone(result["opponent"])
        self.assertIsNone(result["margin"])

    def test_summary_partition_covers_all_correct_candidates_on_wrong_baselines(self):
        records = []
        for gained in (False, True):
            old, added = option(0, WRONG, 120, "original"), option(1, NAME, 125 if gained else 110)
            records.append({"id": f"SYN-{gained}", "target": NAME,
                            "outcome": "replacedBaseline" if gained else "lostCompetition",
                            "candidateClass": "exact", "baselineExact": False, "finalExact": gained,
                            "baselineName": WRONG, "candidateName": NAME, "finalName": NAME if gained else WRONG,
                            "before": [old], "after": [added, old] if gained else [old, added], "appendedIndex": 1})
        result = subject.summarise(records, {})["correctCandidateWhereBaselineWrong"]
        self.assertEqual(result["images"], 2)
        self.assertEqual(result["becameExact"], 1)
        self.assertEqual(result["notChosen"]["images"], 1)


class SavedInputTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory(prefix="dataview-competition-test-")
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.dataset, self.work, self.trial = [root / name for name in ("dataset", "work", "trial")]
        for folder in (self.dataset, self.work, self.trial):
            folder.mkdir()
        fields = {"name": NAME, "address": "99 ถนนสมมติ", "taxId": "0000000000000"}
        ids = ["SYN-1", "SYN-2"]
        self.data = {
            "cases.json": [{"id": key, "split": "development", "synthetic": True,
                            "cardExpected": fields} for key in ids],
            "dataset.json": {"synthetic": True},
            "plan.json": {"dataset": str(self.dataset), "entries": [{"id": key} for key in ids]},
            "capture.json": {"synthetic": True, "rows": [{"id": key, "scan": {"fields": fields, "attempts": []},
                                                            "nameRow": {"located": True}} for key in ids]},
            "segments.json": {"rows": [{"id": key, "segments": []} for key in ids]},
            "decisions.json": {"decisions": [{"id": key, "candidate": "", "confidence": None,
                                                "combined": NAME, "reason": "noAcceptedLine"} for key in ids]},
        }
        self.replayed = [{"baselineFields": deepcopy(fields), "candidate": None, "combined": None,
                          "before": [option(0)], "after": [option(0)], "appendedIndex": None} for _ in ids]
        self.flush()

    def flush(self):
        def write(folder, name, value):
            (folder / name).write_text(json.dumps(value), encoding="utf-8")
        for name in ("cases.json", "dataset.json"):
            write(self.dataset, name, self.data[name])
        plan = {**self.data["plan.json"], "sources": {name: digest((self.dataset / name).read_bytes())
                                                       for name in ("cases.json", "dataset.json")}}
        write(self.work, "plan.json", plan)
        write(self.work, "capture.json", self.data["capture.json"])
        write(self.work, "crops.json", {"planSha256": digest((self.work / "plan.json").read_bytes()),
                                        "captureSha256": digest((self.work / "capture.json").read_bytes())})
        write(self.trial, "config.json", {"inputSha256": {name: digest((self.work / name).read_bytes())
                                                          for name in ("plan.json", "capture.json", "crops.json")},
                                          "codeSha256": {name: digest((subject.REPOSITORY / name).read_bytes())
                                                         for name in (subject.PARSER, subject.RULES)}})
        write(self.trial, "segments.json", {**self.data["segments.json"],
                                            "configSha256": digest((self.trial / "config.json").read_bytes())})
        write(self.trial, "decisions.json", {**self.data["decisions.json"],
                                             "segmentsSha256": digest((self.trial / "segments.json").read_bytes())})

    def analyse(self):
        return subject.analyse(self.dataset, self.work, self.trial)

    def test_consistent_complete_inputs_pass(self):
        with patch.object(subject, "replay", return_value=self.replayed):
            records, _ = self.analyse()
        self.assertEqual(len(records), 2)

    def test_changed_hash_chain_is_rejected_before_replay(self):
        with (self.trial / "segments.json").open("a", encoding="utf-8") as output:
            output.write(" ")
        with patch.object(subject, "replay") as replay:
            with self.assertRaises(ValueError):
                self.analyse()
            replay.assert_not_called()

    def test_duplicate_ids_are_rejected_even_with_consistent_hashes(self):
        self.data["plan.json"]["entries"].append({"id": "SYN-1"})
        self.flush()
        with patch.object(subject, "replay") as replay:
            with self.assertRaises(ValueError):
                self.analyse()
            replay.assert_not_called()

    def test_missing_ids_are_rejected_even_with_consistent_hashes(self):
        self.data["segments.json"]["rows"].pop()
        self.flush()
        with patch.object(subject, "replay") as replay:
            with self.assertRaises(ValueError):
                self.analyse()
            replay.assert_not_called()

    def test_foreign_dataset_is_rejected_before_replay(self):
        self.data["plan.json"]["dataset"] = str(self.dataset.parent / "foreign")
        self.flush()
        with patch.object(subject, "replay") as replay:
            with self.assertRaises(ValueError):
                self.analyse()
            replay.assert_not_called()

    def test_replay_disagreement_stops_attribution(self):
        wrong = deepcopy(self.replayed)
        wrong[0]["baselineFields"]["name"] = WRONG
        with patch.object(subject, "replay", return_value=wrong):
            with self.assertRaises(ValueError):
                self.analyse()

    def test_missing_replay_result_cannot_shrink_the_denominator(self):
        with patch.object(subject, "replay", return_value=self.replayed[:1]):
            with self.assertRaises(ValueError):
                self.analyse()

    def test_extra_replay_result_is_not_silently_ignored(self):
        with patch.object(subject, "replay", return_value=self.replayed + self.replayed[:1]):
            with self.assertRaises(ValueError):
                self.analyse()


if __name__ == "__main__":
    unittest.main()
