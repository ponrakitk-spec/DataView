"""Automatic-name-crop trial contracts; invented text only, no image/model inputs."""
from copy import deepcopy
import unittest

try:
    from desktop.ocr_name_auto_trial import apply_name_candidate
except ModuleNotFoundError as import_error:
    if import_error.name != "desktop.ocr_name_auto_trial":
        raise

    def apply_name_candidate(*args, **kwargs):
        raise NotImplementedError("Builder must implement the isolated name trial helper")


def scan():
    return {"fields": {"name": "ตัวอย่าง สมมติ", "address": "99 ถนนทดสอบ ตำบลสมมติ", "taxId": "0000000000000"},
            "review": ["address", "taxId"], "attempts": [{"profile": "original", "confidence": 80}]}


class AutomaticNameTrialTests(unittest.TestCase):
    def test_candidate_changes_only_name_fields(self):
        baseline = scan()
        proposed = apply_name_candidate(baseline, "กิ่งแก้ว สังเคราะห์")
        self.assertEqual(proposed["fields"]["name"], "กิ่งแก้ว สังเคราะห์")
        self.assertEqual(proposed["fields"]["address"], baseline["fields"]["address"])
        self.assertEqual(proposed["fields"]["taxId"], baseline["fields"]["taxId"])
        self.assertEqual(proposed["attempts"], baseline["attempts"])

    def test_empty_candidate_keeps_the_original_name(self):
        for candidate in ("", "  \n "):
            with self.subTest(candidate=candidate):
                baseline = scan()
                self.assertEqual(apply_name_candidate(baseline, candidate)["fields"], baseline["fields"])

    def test_name_always_needs_review_and_existing_review_flags_are_preserved(self):
        proposed = apply_name_candidate(scan(), "กิ่งแก้ว สังเคราะห์")
        self.assertEqual(set(proposed["review"]), {"name", "address", "taxId"})
        self.assertEqual(len(proposed["review"]), 3)

    def test_baseline_is_not_mutated(self):
        baseline = scan()
        original = deepcopy(baseline)
        proposed = apply_name_candidate(baseline, "กิ่งแก้ว สังเคราะห์")
        self.assertEqual(baseline, original)
        proposed["fields"]["address"] = "invented replacement"
        self.assertEqual(baseline, original)

    def test_leading_titles_are_omitted_without_removing_tone_marks_or_name_spaces(self):
        for title in ("นาย", "นางสาว", "นาง"):
            with self.subTest(title=title):
                proposed = apply_name_candidate(scan(), title + " กิ่งแก้ว สมมติรุ่งเรือง")
                self.assertEqual(proposed["fields"]["name"], "กิ่งแก้ว สมมติรุ่งเรือง")

    def test_non_text_candidate_is_rejected(self):
        with self.assertRaises(ValueError):
            apply_name_candidate(scan(), None)


if __name__ == "__main__":
    unittest.main()
