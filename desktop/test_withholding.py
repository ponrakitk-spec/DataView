from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from pypdf import PdfWriter

from desktop.withholding import WithholdingError, WithholdingService, read_recipient


def recipient(key, sequence):
    return {
        "key": key, "name": "Example Person", "taxId": "0012345678901",
        "address": "Example Address", "amount": "1000.50", "sequence": sequence,
    }


def blank_pdf(path, pages=1):
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=595, height=842)
    writer.write(path)


class WithholdingTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.service = WithholdingService()
        self.service._template = self.folder / "book.xlsx"
        self.service._folder = self.folder
        self.body = {
            "book": "10/69", "sheet": "Form", "paymentDate": "2026-10-21", "issueDate": "2026-11-06",
            "rows": [recipient("a", "01"), recipient("b", "2")],
        }
        workbook = Mock()
        opener = patch("desktop.withholding.open_excel", side_effect=lambda _: nullcontext((Mock(), workbook)))
        forms = patch("desktop.withholding.workbook_forms", return_value=(["Form"], set()))
        self.addCleanup(opener.stop)
        self.addCleanup(forms.stop)
        opener.start()
        self.forms = forms.start()

    def run_export(self):
        return self.service.command("/api/withholding/export", self.body, None, None)

    def test_recipient_preserves_tax_id_leading_zeros(self):
        row = read_recipient(recipient("a", "01"))
        self.assertEqual(row.tax_id, "0012345678901")
        self.assertEqual(row.sequence, 1)

    def test_existing_excel_number_blocks_the_batch(self):
        self.forms.return_value = (["Form"], {(10, 69, 10, 2)})
        with patch("desktop.withholding.export_certificate") as writer:
            with self.assertRaisesRegex(WithholdingError, "10-2"):
                self.run_export()
            writer.assert_not_called()

    def test_existing_pdf_in_folder_is_never_overwritten(self):
        output = self.folder / "10-69_10-1.pdf"
        blank_pdf(output)
        before = output.read_bytes()
        with patch("desktop.withholding.export_certificate") as writer:
            with self.assertRaisesRegex(WithholdingError, "10-1"):
                self.run_export()
            writer.assert_not_called()
        self.assertEqual(output.read_bytes(), before)

    def test_named_files_preserve_duplicate_certificate_checks(self):
        existing = self.folder / "Example Person.pdf"
        blank_pdf(existing)
        before = existing.read_bytes()
        with patch("desktop.withholding.export_certificate", side_effect=lambda *args: blank_pdf(args[-1])):
            result = self.run_export()
            self.assertEqual([file["filename"] for file in result["files"]], [
                "Example Person (2).pdf", "Example Person (3).pdf",
            ])
            self.assertEqual(existing.read_bytes(), before)
            with self.assertRaisesRegex(WithholdingError, "10-1"):
                self.run_export()

    def test_multi_page_pdf_is_not_published(self):
        with patch("desktop.withholding.export_certificate", side_effect=lambda *args: blank_pdf(args[-1], pages=2)):
            result = self.run_export()
        self.assertFalse(result["files"])
        self.assertFalse(list(self.folder.glob("*.pdf")))

    def test_partial_export_only_reports_files_actually_written(self):
        def write(_app, _sheet, _book, number, _paid, _issued, _row, path):
            if number == "10-2":
                raise OSError()
            blank_pdf(path)
        with patch("desktop.withholding.export_certificate", side_effect=write):
            result = self.run_export()
        self.assertEqual(result["files"], [{"key": "a", "book": "10/69", "number": "10-1", "filename": "Example Person.pdf"}])
        self.assertIn("10-2", result["error"])
        self.assertTrue((self.folder / "Example Person.pdf").is_file())
        self.assertFalse((self.folder / "Example Person (2).pdf").exists())

    def test_ocr_feedback_persists_only_method_and_field_counts(self):
        service = WithholdingService(self.folder)
        service.command("/api/withholding/ocr", [["contrast", "taxId", True], ["original", "taxId", False]], None, None)
        restarted = WithholdingService(self.folder)
        counts = restarted.command("/api/withholding/ocr", None, None, None)
        self.assertEqual(counts, {"contrast": {"taxId": [1, 1]}, "original": {"taxId": [0, 1]}})
        with self.assertRaises(WithholdingError):
            restarted.command("/api/withholding/ocr", [["contrast", "name", "Private Example"]], None, None)
