"""Deskew acceptance and fallback contracts using invented JSON, without images or OCR."""
from contextlib import ExitStack
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from desktop import ocr_name_deskew_trial as subject
from desktop.ocr_engine_compare import digest


IDENTITY = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
NAME = "กิ่งแก้ว สมมติวงศ์" + "ทดสอบ" * 20
WRONG = NAME[:-1] + "ข"


class DeskewScoringTests(unittest.TestCase):
    def evaluate(self, *, lose_correct=False, fallback=None):
        with TemporaryDirectory(prefix="dataview-deskew-test-") as temporary:
            root = Path(temporary)
            work, layouts, trial, dataset = [root / name for name in ("work", "layouts", "trial", "dataset")]
            for folder in (work, layouts, trial, dataset):
                folder.mkdir()

            def write(folder, name, value):
                (folder / name).write_text(json.dumps(value), encoding="utf-8")

            entries, cases, boxes, scans, layout_rows, trial_rows = [], [], [], [], [], []
            for index in range(72):
                key = f"SYN-{index:02d}"
                skew = index < 12
                expected = {"name": NAME, "address": "99 ถนนสมมติ", "taxId": "0000000000000"}
                correct = index < 10 if skew else index < 58
                scan = {"fields": {**expected, "name": NAME if correct else WRONG},
                        "review": ["name", "address", "taxId"], "attempts": [{"profile": "invented"}]}
                entries.append({"id": key})
                cases.append({"id": key, "templateId": "SYN", "variant": "skew" if skew else "clear",
                              "width": 10, "height": 10, "cardExpected": expected})
                boxes.append({"id": key, "boxes": {"name": [0, 0, 10, 10]}})
                scans.append({"id": key, "scan": scan})
                layout_rows.append({"id": key, "layout": {"matrix": IDENTITY},
                                    "region": {"left": 0, "top": 0, "width": 5 if skew else 10, "height": 10}})
                row = {"id": key, "triggered": skew, "baselineMs": 100}
                if skew:
                    row["trial"] = {"matrix": IDENTITY, "region": {"left": 0, "top": 0, "width": 10, "height": 10},
                                    "error": "InventedFailure" if fallback == "error" else None,
                                    "stillSkewed": fallback == "stillSkewed", "ms": 10,
                                    "name": "  " if fallback == "emptyName" else WRONG if lose_correct and index == 0 else NAME,
                                    "address": "99 ถนนสมมติ", "thaiRows": 1, "kind": "row"}
                trial_rows.append(row)
            original_scans = deepcopy(scans)
            write(work, "plan.json", {"dataset": str(dataset)})
            write(dataset, "cases.json", cases)
            write(dataset, "boxes.json", boxes)
            write(dataset, "dataset.json", {"seed": 123, "templates": [{"templateId": "SYN", "skewDegrees": 3}],
                                            "variants": {"skew": {}, "clear": {}}, "layout": {"canvas": [10, 10]}})
            write(layouts, "capture.json", {"rows": layout_rows})
            config = {key: None for key in ("limitRadians", "rotationsPerImage", "sign", "angleSource", "result",
                                            "harnessSha256", "instrumented", "calibration")}
            config["layoutsSha256"] = digest((layouts / "capture.json").read_bytes())
            write(trial, "config.json", config)
            write(trial, "trial.json", {"configSha256": digest((trial / "config.json").read_bytes()),
                                        "rows": trial_rows, "edge": "synthetic-test"})
            diagnosis = {"control": {"total": 72}, "sourceSha256": {}}
            with ExitStack() as stack:
                for name, value in (("check", (diagnosis, [])), ("verify_plan", entries),
                                    ("load_capture", {"rows": scans}), ("correlation", 1.0),
                                    ("reference_quad", [(0, 0), (10, 0), (10, 10), (0, 10)])):
                    stack.enter_context(patch.object(subject, name, return_value=value))
                result = subject.score(work, layouts, trial)
            self.assertEqual(scans, original_scans, "Scoring must not mutate the baseline")
            return result

    def test_accepts_when_all_declared_criteria_are_satisfied(self):
        result = self.evaluate()
        self.assertEqual(result["results"]["all"]["before"]["exact"], 56)
        self.assertEqual(result["results"]["all"]["after"]["exact"], 58)
        self.assertTrue(result["criteriaMet"])

    def test_rejects_loss_even_when_total_exact_and_similarity_still_pass(self):
        result = self.evaluate(lose_correct=True)
        self.assertEqual(result["results"]["all"]["previouslyExactLost"], 1)
        self.assertEqual(result["results"]["all"]["after"]["exact"], 57)
        self.assertTrue(result["criteria"]["nameExactAbove54"])
        self.assertTrue(result["criteria"]["similarityNotBelow97_2"])
        self.assertFalse(result["criteria"]["noPreviouslyExactNameLost"])
        self.assertFalse(result["criteriaMet"])

    def assert_fallback(self, reason):
        result = self.evaluate(fallback=reason)
        self.assertEqual(result["counts"]["fallback"][reason], 12)
        self.assertEqual(result["counts"]["candidateUsed"], 0)
        self.assertEqual(result["results"]["all"]["unchanged"], {"name": 72, "address": 72, "taxId": 72})
        self.assertEqual(result["results"]["skew"]["after"]["coverage"],
                         result["results"]["skew"]["before"]["coverage"])
        self.assertEqual(result["results"]["skew"]["after"]["coverageFull"], 0)
        self.assertFalse(result["criteriaMet"])

    def test_error_keeps_baseline_name_and_coverage(self):
        self.assert_fallback("error")

    def test_still_skewed_keeps_baseline_name_and_coverage(self):
        self.assert_fallback("stillSkewed")

    def test_empty_name_keeps_baseline_name_and_coverage(self):
        self.assert_fallback("emptyName")


if __name__ == "__main__":
    unittest.main()
