"""Local engine comparison guards; invented text only, no images or model imports."""
from pathlib import Path
import unittest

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


if __name__ == "__main__":
    unittest.main()
