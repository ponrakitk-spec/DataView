"""Step-one acceptance tests. All text and records are invented; no images/PDFs."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from desktop.ocr_benchmark import canonical, report


FIELDS = {"name": "สมมติ ทดสอบ", "address": "99 ถนนสมมติ เขตตัวอย่าง", "taxId": "0012345678909"}
PDF_FIELDS = {**FIELDS, "name": "ตัวอย่าง ทดสอบ", "address": "99 ถนนสมมติ เขตตัวอย่าง หมู่บ้านเพิ่มเติม"}


def case(key="SYNTHETIC-A", split="development"):
    return {"id": key, "split": split, "expected": dict(PDF_FIELDS),
            "cardExpected": dict(FIELDS), "cardReviewed": True}


def result(key="SYNTHETIC-A", fields=None, review=None):
    return {"id": key, "scan": {"fields": dict(FIELDS if fields is None else fields),
                                "review": ["name", "address"] if review is None else review}}


class OCRBenchmarkTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.results = self.folder / "results.json"

    def run_report(self, cases, rows, **kwargs):
        (self.folder / "cases.json").write_text(json.dumps(cases, ensure_ascii=False), encoding="utf-8")
        self.results.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        output = StringIO()
        self.last_output = output
        with redirect_stdout(output), redirect_stderr(output):
            report(self.folder, self.results, **kwargs)
        return output.getvalue()

    def rejected(self, cases, rows, **kwargs):
        with self.assertRaises(ValueError) as error:
            self.run_report(cases, rows, **kwargs)
        message = self.last_output.getvalue() + str(error.exception)
        self.assertNotIn("exact=", message, "Invalid input must not publish a score")
        for private in ("SYNTHETIC-A", "SYNTHETIC-B", FIELDS["name"], FIELDS["address"], FIELDS["taxId"]):
            self.assertNotIn(private, message, "Diagnostics must contain no per-record data")

    def test_default_source_is_reviewed_card_text_even_when_pdf_disagrees(self):
        output = self.run_report([case()], [result()])
        for field in FIELDS:
            self.assertIn(f"{field}: exact=1/1", output)
        self.assertIn("source=card", output)

    def test_pdf_comparison_is_explicit_and_separate(self):
        legacy = case()
        del legacy["cardExpected"]
        del legacy["cardReviewed"]
        output = self.run_report([legacy], [result(fields=PDF_FIELDS)], answer_source="pdf")
        self.assertIn("source=pdf", output)
        self.assertIn("address: exact=1/1", output)

    def test_missing_card_answers_never_fall_back_to_pdf(self):
        item = case()
        del item["cardExpected"]
        self.rejected([item], [result()])

    def test_unreviewed_or_incomplete_card_answers_are_rejected(self):
        for change in ("unreviewed", "missing", "empty"):
            with self.subTest(change=change):
                item = case()
                if change == "unreviewed":
                    item["cardReviewed"] = False
                elif change == "missing":
                    del item["cardExpected"]["address"]
                else:
                    item["cardExpected"]["address"] = ""
                self.rejected([item], [result()])

    def test_missing_results_block_scoring_instead_of_shrinking_denominator(self):
        self.rejected([case(), case("SYNTHETIC-B")], [result()])

    def test_duplicate_or_unknown_result_ids_are_rejected(self):
        for rows in ([result(), result()], [result("SYNTHETIC-B")]):
            with self.subTest(rows=len(rows)):
                self.rejected([case()], rows)

    def test_duplicate_manifest_ids_are_rejected(self):
        self.rejected([case(), case()], [result()])

    def test_failed_ocr_stays_in_denominator_and_counts_as_blank(self):
        output = self.run_report([case(), case("SYNTHETIC-B")],
                                 [result(), {"id": "SYNTHETIC-B", "error": "synthetic failure"}])
        self.assertIn("2/2 measured", output)
        for field in FIELDS:
            self.assertIn(f"{field}: exact=1/2", output)
        self.assertIn("blank=1", output)

    def test_blank_wrong_and_unflagged_fields_are_reported_separately(self):
        fields = {**FIELDS, "name": "", "address": "88 ถนนตัวอย่าง เขตสมมติ"}
        output = self.run_report([case()], [result(fields=fields, review=["name"])])
        lines = output.splitlines()
        name = next(line for line in lines if "name: exact=" in line)
        address = next(line for line in lines if "address: exact=" in line)
        self.assertIn("blank=1", name)
        self.assertIn("wrong without review=1", address)

    def test_default_report_excludes_unseen_holdout(self):
        output = self.run_report([case(), case("SYNTHETIC-B", "holdout")], [result()])
        self.assertIn("name: exact=1/1", output)
        self.assertNotIn("holdout:", output)

    def test_holdout_requires_explicit_selection_and_complete_results(self):
        items = [case(), case("SYNTHETIC-B", "holdout")]
        output = self.run_report(items, [result("SYNTHETIC-B")], split="holdout")
        self.assertIn("holdout: 1/1 measured", output)
        self.rejected(items, [], split="holdout")

    def test_unknown_split_is_rejected(self):
        self.rejected([case(split="typo")], [result()])

    def test_summary_contains_no_answers_ids_or_local_paths(self):
        item = {**case(), "name": str(self.folder / "PRIVATE-SYNTHETIC-IMAGE.png")}
        output = self.run_report([item], [result()])
        for private in (item["id"], item["name"], str(self.folder), *FIELDS.values(), *PDF_FIELDS.values()):
            self.assertNotIn(private, output)

    def test_normalization_ignores_spacing_but_preserves_tones_and_abbreviations(self):
        self.assertEqual(canonical("สมมติ\n ทดสอบ"), canonical("สมมติ ทดสอบ"))
        self.assertNotEqual(canonical("บ้าน"), canonical("บาน"))
        self.assertNotEqual(canonical("ตำบลสมมติ"), canonical("ต.สมมติ"))


if __name__ == "__main__":
    unittest.main()
