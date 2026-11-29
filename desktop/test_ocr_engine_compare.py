"""Local engine comparison guards; invented text only, no images or model imports."""
from pathlib import Path
from contextlib import redirect_stdout
from io import StringIO
import base64
import hashlib
import json
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

try:
    from desktop.ocr_engine_compare import select_development_cases, score_results
except ModuleNotFoundError as import_error:
    if import_error.name != "desktop.ocr_engine_compare":
        raise
    def not_implemented(*args, **kwargs):
        raise NotImplementedError("Builder must implement the isolated comparison helper")
    select_development_cases = score_results = not_implemented


ROOT = Path("SYNTHETIC-DATASET-ONLY").resolve()
FIELDS = {"name": "สมมติ ทดสอบน้ำ", "address": "99 ถนนสมมติ ตำบลทดสอบ"}


def case(key="SYN-A", split="development"):
    return {"id": key, "split": split, "name": str(ROOT / "images" / (key + ".png")),
            "synthetic": True, "origin": "invented", "cardReviewed": True,
            "cardExpected": {**FIELDS, "taxId": "0000000000000"}}


def row(key="SYN-A", fields=None):
    return {"id": key, "fields": dict(FIELDS if fields is None else fields), "ms": 10}


class EngineComparisonTests(unittest.TestCase):
    def select(self, items, metadata=None):
        return select_development_cases(items, ROOT, {"synthetic": True} if metadata is None else metadata)

    def reject(self, function, *args):
        with self.assertRaises(ValueError) as caught:
            function(*args)
        for private in ("SYN-A", "SYN-B", str(ROOT), *FIELDS.values()):
            self.assertNotIn(private, str(caught.exception))

    def test_only_development_is_selected(self):
        selected = self.select([case(), case("SYN-B", "validation"), case("SYN-C", "holdout")])
        self.assertEqual([item["id"] for item in selected], ["SYN-A"])

    def test_non_synthetic_metadata_or_record_is_rejected(self):
        self.reject(self.select, [case()], {"synthetic": False})
        self.reject(self.select, [{**case(), "synthetic": False}])

    def test_image_paths_outside_generated_root_are_rejected_before_reads(self):
        self.reject(self.select, [{**case(), "name": str(ROOT.parent / "OUTSIDE.png")}])

    def test_duplicate_manifest_or_no_development_is_rejected(self):
        self.reject(self.select, [case(), case()])
        self.reject(self.select, [case(split="holdout")])

    def test_unknown_split_or_unreviewed_reference_is_rejected(self):
        self.reject(self.select, [case(split="typo")])
        self.reject(self.select, [{**case(), "cardReviewed": False}])

    def test_missing_results_do_not_shrink_the_denominator(self):
        self.reject(score_results, [case(), case("SYN-B")], [row()])

    def test_duplicate_unknown_or_outside_split_results_are_rejected(self):
        self.reject(score_results, [case()], [row(), row()])
        self.reject(score_results, [case()], [row("SYN-B")])

    def test_failed_read_remains_in_the_total_as_blank(self):
        result = score_results([case(), case("SYN-B")], [row(), {"id": "SYN-B", "error": "invented failure", "ms": 10}])
        self.assertEqual(result["total"], 2)
        for field in FIELDS:
            self.assertEqual(result["fields"][field]["exact"], 1)
            self.assertEqual(result["fields"][field]["blank"], 1)

    def test_common_name_comparison_omits_titles_and_whitespace(self):
        for title in ("นาย", "นางสาว", "นาง"):
            with self.subTest(title=title):
                result = score_results([case()], [row(fields={**FIELDS, "name": title + " " + FIELDS["name"]})])
                self.assertEqual(result["fields"]["name"]["exact"], 1)

    def test_tone_changes_and_address_abbreviations_remain_differences(self):
        result = score_results([case()], [row(fields={"name": "สมมติ ทดสอบนำ", "address": "99 ถนนสมมติ ต.ทดสอบ"})])
        self.assertEqual(result["fields"]["name"]["exact"], 0)
        self.assertEqual(result["fields"]["address"]["exact"], 0)

    def run_without_models(self, work, output, download=False):
        from desktop import ocr_engine_compare as comparison
        calls = []
        self.model_calls = calls

        def factory(*args):
            calls.append("model initialized")
            return lambda field, image: calls.append(field) or FIELDS[field]

        fake_psutil = SimpleNamespace(Process=lambda: SimpleNamespace(
            memory_info=lambda: SimpleNamespace(peak_wset=0)))
        with patch.dict(comparison.ADAPTERS, {"paddle": factory}), \
                patch.object(comparison, "block_network", lambda: None), \
                patch.dict("os.environ", {}), \
                patch.dict("sys.modules", {"psutil": fake_psutil}), redirect_stdout(StringIO()):
            comparison.run("paddle", work, work / "models", output, 1, download)
        return calls

    def test_run_rejects_unmarked_or_holdout_plan_before_model_or_output(self):
        for record in ({"id": "SYN-A"}, {"id": "SYN-A", "split": "holdout", "synthetic": False}):
            with self.subTest(record=record), TemporaryDirectory() as temporary:
                work = Path(temporary)
                (work / "plan.json").write_text(json.dumps([record]), encoding="utf-8")
                output = work / "result.json"
                self.reject(self.run_without_models, work, output)
                self.assertEqual(self.model_calls, [])
                self.assertFalse(output.exists())
                self.assertFalse((work / "models").exists())

    def test_run_rejects_empty_plan_before_model_or_output(self):
        with TemporaryDirectory() as temporary:
            work = Path(temporary)
            (work / "plan.json").write_text("[]", encoding="utf-8")
            self.reject(self.run_without_models, work, work / "result.json")
            self.assertEqual(self.model_calls, [])
            self.assertFalse((work / "models").exists())

    def test_download_mode_also_rejects_unvalidated_plan(self):
        with TemporaryDirectory() as temporary:
            work = Path(temporary)
            (work / "plan.json").write_text(json.dumps([{"id": "SYN-A", "split": "validation"}]), encoding="utf-8")
            self.reject(self.run_without_models, work, work / "result.json", True)
            self.assertEqual(self.model_calls, [])
            self.assertFalse((work / "models").exists())

    def prepared_work(self, root):
        from desktop import ocr_engine_compare as comparison
        dataset, work = root / "dataset", root / "work"
        dataset.mkdir()
        # An invented transparent pixel, never a document or personal image.
        pixels = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j0X8AAAAASUVORK5CYII=")
        image = dataset / "synthetic.png"
        image.write_bytes(pixels)
        fingerprint = hashlib.sha256(pixels).hexdigest()
        item = {**case(), "name": str(image), "imageSha256": fingerprint, "width": 1, "height": 1}
        annotation = {"id": item["id"], "reviewed": True, "imageSha256": fingerprint,
                      "boxes": {field: [0, 0, 1, 1] for field in FIELDS}}
        for filename, content in (("dataset.json", {"synthetic": True}), ("cases.json", [item]), ("boxes.json", [annotation])):
            (dataset / filename).write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")
        with redirect_stdout(StringIO()):
            comparison.plan(dataset, work)
        crops = work / "crops"
        crops.mkdir(exist_ok=True)
        for field in FIELDS:
            (crops / f"{item['id']}-{field}.png").write_bytes(pixels)
        # The producer's ledger binds these exact crop bytes to this exact plan.
        recorded = {"planSha256": hashlib.sha256((work / "plan.json").read_bytes()).hexdigest(),
                    "files": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in crops.iterdir()}}
        (work / "crops.json").write_text(json.dumps(recorded), encoding="utf-8")
        return work

    def assert_rejected_before_model(self, work):
        output = work / "result.json"
        self.reject(self.run_without_models, work, output)
        self.assertEqual(self.model_calls, [])
        self.assertFalse((work / "models").exists())
        self.assertFalse(output.exists())

    def test_plan_created_from_reviewed_synthetic_development_can_be_run(self):
        with TemporaryDirectory() as temporary:
            work = self.prepared_work(Path(temporary))
            output = work / "result.json"
            calls = self.run_without_models(work, output)
            self.assertEqual(calls, ["model initialized", "name", "address"])
            self.assertEqual(len(json.loads(output.read_text(encoding="utf-8"))["rows"]), 1)

    def test_missing_crop_ledger_is_rejected_before_model(self):
        with TemporaryDirectory() as temporary:
            work = self.prepared_work(Path(temporary))
            (work / "crops.json").unlink()  # Only a file created by this test.
            self.assert_rejected_before_model(work)

    def test_crop_ledger_for_a_different_plan_is_rejected_before_model(self):
        with TemporaryDirectory() as temporary:
            work = self.prepared_work(Path(temporary))
            filename = work / "crops.json"
            recorded = json.loads(filename.read_text(encoding="utf-8"))
            recorded["planSha256"] = "0" * 64
            filename.write_text(json.dumps(recorded), encoding="utf-8")
            self.assert_rejected_before_model(work)

    def test_changed_crop_bytes_are_rejected_before_model(self):
        with TemporaryDirectory() as temporary:
            work = self.prepared_work(Path(temporary))
            (work / "crops" / "SYN-A-name.png").write_bytes(b"invented replacement crop")
            self.assert_rejected_before_model(work)

    def test_crop_ledger_must_list_exactly_the_required_files(self):
        for change in ("missing", "extra"):
            with self.subTest(change=change), TemporaryDirectory() as temporary:
                work = self.prepared_work(Path(temporary))
                filename = work / "crops.json"
                recorded = json.loads(filename.read_text(encoding="utf-8"))
                if change == "missing":
                    del recorded["files"]["SYN-A-name.png"]
                else:
                    recorded["files"]["unexpected.png"] = "0" * 64
                filename.write_text(json.dumps(recorded), encoding="utf-8")
                self.assert_rejected_before_model(work)


if __name__ == "__main__":
    unittest.main()
