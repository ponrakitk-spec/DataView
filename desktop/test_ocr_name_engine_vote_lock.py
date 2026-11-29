"""Preregistration guards with invented manifests, byte fixtures and fake model files only."""
from contextlib import ExitStack
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from desktop import ocr_name_engine_vote_lock as subject
from desktop.ocr_engine_compare import digest
from desktop.ocr_name_auto_trial import describe


class EngineVoteLockTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory(prefix="dataview-vote-lock-test-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.dataset, self.output = self.root / "dataset", self.root / "prereg"
        self.work = self.output / "work"
        self.dataset.mkdir()
        self.work.mkdir(parents=True)
        self.cases, boxes = [], []
        for index in range(73):
            image = self.dataset / f"SYN-{index}.bin"
            image.write_bytes(f"invented byte fixture {index}".encode())
            image_hash = digest(image.read_bytes())
            self.cases.append({"id": f"SYN-{index}", "name": str(image), "imageSha256": image_hash,
                               "split": "development" if index < 72 else "holdout",
                               "synthetic": True, "origin": "invented", "cardReviewed": True,
                               "cardExpected": {"name": "กิ่งแก้ว สมมติ", "address": "99 ถนนสมมติ", "taxId": "0000000000000"}})
            boxes.append({"id": f"SYN-{index}", "imageSha256": image_hash, "reviewed": True,
                          "boxes": {"name": [1, 1, 8, 8], "address": [1, 9, 8, 16]}})
        metadata = {"synthetic": True, "corpusId": "fresh-v3", "seed": 20261130,
                    "corpusSha256": "c" * 64, "splitPolicySha256": "d" * 64, "renderer": "invented-unit-fixture"}
        self.write(self.dataset / "cases.json", self.cases)
        self.write(self.dataset / "boxes.json", boxes)
        self.write(self.dataset / "dataset.json", metadata)
        portable = json.dumps([{**c, "name": Path(c["name"]).name} for c in self.cases], ensure_ascii=False,
                              sort_keys=True).encode("utf-8")
        accepted = {"corpusSha256": metadata["corpusSha256"], "splitPolicySha256": metadata["splitPolicySha256"],
                    "sha256": {"casesWithoutDirectories": digest(portable),
                               **{n: digest((self.dataset / n).read_bytes()) for n in ("boxes.json", "dataset.json")}}}
        self.write(self.root / "accepted.json", accepted)
        self.write(self.work / "plan.json", describe(self.dataset))
        (self.root / "rule.mjs").write_text("export const rule = 'invented';\n", encoding="utf-8")
        asset = self.root / "desktop/ui-dist/ocr/worker.js"
        asset.parent.mkdir(parents=True)
        asset.write_bytes(b"invented worker fixture")
        for model in ("PP-OCRv5_mobile_det", "th_PP-OCRv5_mobile_rec"):
            directory = self.root / "models" / model
            directory.mkdir(parents=True)
            (directory / "config.json").write_bytes(b"{}")
            (directory / "inference.pdiparams").write_bytes(b"invented weights, never imported")
        stack = ExitStack()
        self.addCleanup(stack.close)
        for name, value in (("REPOSITORY", self.root), ("ACCEPTED", "accepted.json"),
                            ("MODELS", "models"), ("SOURCES", ("rule.mjs",)), ("ASSETS", ("worker.js",))):
            stack.enter_context(patch.object(subject, name, value))
        stack.enter_context(patch.object(subject, "versions", return_value={"environment": "invented"}))

    def write(self, path, data):
        path.write_text(json.dumps(data), encoding="utf-8")

    def lock(self):
        result = subject.build_lock(self.dataset, self.work)
        self.write(self.output / "lock.json", result)
        return result

    def test_valid_lock_and_reader_plan_have_only_the_selected_cohort(self):
        locked = self.lock()
        self.assertEqual(len(locked["cohort"]["ids"]), 72)
        self.assertNotIn("SYN-72", locked["cohort"]["ids"])
        plan = json.loads((self.work / "plan.json").read_text())
        self.assertTrue(all(set(entry) == {"id", "image", "imageSha256"} for entry in plan["entries"]))
        forbidden = {"cardExpected", "boxes", "addressLines", "taxId"}

        def keys(value):
            if isinstance(value, dict):
                return set(value) | set().union(*(keys(v) for v in value.values()))
            if isinstance(value, list):
                return set().union(*(keys(v) for v in value))
            return set()
        self.assertFalse(keys(locked) & forbidden)
        self.assertEqual(subject.verify(self.dataset, self.output), digest((self.output / "lock.json").read_bytes()))

    def test_changed_cases_cannot_be_accepted_even_with_a_rebuilt_reader_plan(self):
        self.cases[0]["cardExpected"]["name"] = "ข้อความอื่น สมมติ"
        self.write(self.dataset / "cases.json", self.cases)
        self.write(self.work / "plan.json", describe(self.dataset))
        with self.assertRaises(ValueError):
            subject.build_lock(self.dataset, self.work)

    def test_changed_image_bytes_are_rejected(self):
        Path(self.cases[0]["name"]).write_bytes(b"changed invented bytes")
        with self.assertRaises(ValueError):
            subject.build_lock(self.dataset, self.work)

    def test_changed_source_after_lock_is_rejected(self):
        self.lock()
        (self.root / "rule.mjs").write_text("export const rule = 'changed';", encoding="utf-8")
        with self.assertRaises(ValueError):
            subject.verify(self.dataset, self.output)

    def test_changed_model_after_lock_is_rejected(self):
        self.lock()
        (self.root / "models/PP-OCRv5_mobile_det/inference.pdiparams").write_bytes(b"changed fake weights")
        with self.assertRaises(ValueError):
            subject.verify(self.dataset, self.output)

    def test_holdout_cannot_be_inserted_into_reader_plan(self):
        plan = json.loads((self.work / "plan.json").read_text())
        case = self.cases[-1]
        plan["entries"].append({"id": case["id"], "image": case["name"], "imageSha256": case["imageSha256"]})
        self.write(self.work / "plan.json", plan)
        with self.assertRaises(ValueError):
            subject.build_lock(self.dataset, self.work)

    def test_a_different_dataset_folder_is_rejected(self):
        other = self.root / "other-dataset"
        other.mkdir()
        for name in ("cases.json", "dataset.json", "boxes.json"):
            (other / name).write_bytes((self.dataset / name).read_bytes())
        with self.assertRaises(ValueError):
            subject.build_lock(other, self.work)

    def test_changed_seed_is_rejected(self):
        metadata = json.loads((self.dataset / "dataset.json").read_text())
        metadata["seed"] += 1
        self.write(self.dataset / "dataset.json", metadata)
        self.write(self.work / "plan.json", describe(self.dataset))
        with self.assertRaises(ValueError):
            subject.build_lock(self.dataset, self.work)

    def test_existing_output_is_rejected_before_starting_the_plan_process(self):
        with patch.object(subject.subprocess, "run") as run:
            with self.assertRaises(ValueError):
                subject.prepare(self.dataset, self.output)
            run.assert_not_called()

    def test_changed_lock_criteria_are_rejected(self):
        self.lock()
        locked = json.loads((self.output / "lock.json").read_text())
        locked["measurement"]["runs"] = 2
        self.write(self.output / "lock.json", locked)
        with self.assertRaises(ValueError):
            subject.verify(self.dataset, self.output)


if __name__ == "__main__":
    unittest.main()
