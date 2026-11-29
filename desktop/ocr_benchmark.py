"""Prepare local photo/PDF answers and report actual OCR results.

Install desktop/requirements-ocr-benchmark.txt in the desktop virtual environment.
prepare SOURCE OUTPUT creates a private cases.json for this certificate template.
report DATASET RESULTS prints aggregate scores for development and validation.
It scores against user-reviewed card text (cardExpected with cardReviewed true);
--answer-source pdf compares with the certificate answers instead, and
--split holdout is the only way to score the holdout set.
Raw answers and OCR output belong under the ignored build directory.
"""
import argparse
import hashlib
from io import BytesIO
import json
from pathlib import Path
import re
import unicodedata

from pypdf import PdfReader
from pypdf.generic import DecodedStreamObject, NameObject
from fontTools.ttLib import TTFont


FIELD_NAMES = ("taxId", "name", "address")
SPLITS = ("development", "validation", "holdout")


def canonical(value):
    return "".join(unicodedata.normalize("NFKC", value).split())


def similarity(actual, expected):
    actual, expected = canonical(actual), canonical(expected)
    if not actual:
        return 0.0
    previous = list(range(len(expected) + 1))
    for index, letter in enumerate(actual, 1):
        current = [index]
        for column, target in enumerate(expected, 1):
            current.append(min(current[-1] + 1, previous[column] + 1,
                               previous[column - 1] + (letter != target)))
        previous = current
    return 1 - previous[-1] / max(len(actual), len(expected))


def certificate_answers(path):
    chunks = []

    def collect(text, matrix, position, font, size):
        if text.strip():
            chunks.append((position[4], position[5], text))

    page = PdfReader(path).pages[0]
    # Some supplied PDFs map the visible Thai sara-aa glyph to sara-am in ToUnicode.
    # Rebuild those mappings from each embedded TrueType font's own Unicode cmap.
    # This changes only this in-memory reader, preserving the original certificate.
    for reference in page["/Resources"]["/Font"].values():
        font = reference.get_object()
        if font.get("/Subtype") != "/Type0":
            continue
        descendant = font["/DescendantFonts"][0].get_object()
        if descendant.get("/CIDToGIDMap") != "/Identity":
            raise ValueError("Unsupported certificate font glyph mapping")
        embedded = descendant["/FontDescriptor"]["/FontFile2"].get_data()
        with TTFont(BytesIO(embedded)) as face:
            cmap = face.getBestCmap()
            entries = [f"<{face.getGlyphID(glyph):04X}> <{letter:04X}>"
                       for letter, glyph in cmap.items() if letter <= 0xFFFF]
        mapping = []
        for start in range(0, len(entries), 100):
            batch = entries[start:start + 100]
            mapping.extend([f"{len(batch)} beginbfchar", *batch, "endbfchar"])
        original = font["/ToUnicode"].get_data().decode("ascii")
        corrected = original.replace("endcmap", "\n".join(mapping) + "\nendcmap")
        stream = DecodedStreamObject()
        stream.set_data(corrected.encode("ascii"))
        font[NameObject("/ToUnicode")] = stream
    page.extract_text(visitor_text=collect)
    chunks.sort(key=lambda item: (-round(item[1]), item[0]))

    def region(bottom, top, left, right):
        return "".join(text for x, y, text in chunks
                       if bottom <= y <= top and left <= x < right).strip()

    # Coordinates belong to the supplied A4 certificate, in PDF points.
    fields = {
        "name": region(638, 646, 90, 380),
        "taxId": re.sub(r"\D", "", region(638, 646, 395, 500)),
        "address": region(590, 616, 90, 380),
    }
    label = region(638, 646, 75, 90)
    if not re.search(r"ช[ื่ี]+อ", label) or not all(fields.values()) or len(fields["taxId"]) != 13:
        raise ValueError("Certificate layout differs or required answers are incomplete")
    return fields


def prepare(source, output):
    images = sorted((path for path in source.iterdir()
                     if path.suffix.lower() in {".png", ".jpg", ".jpeg"}),
                    key=lambda path: int(path.stem))
    if not images:
        raise ValueError("No numbered photo/PDF pairs found")
    cases = []
    seen_images = set()
    for index, image in enumerate(images, 1):
        pdf = image.with_suffix(".pdf")
        if not pdf.is_file():
            raise ValueError(f"Missing PDF for sample {index}")
        fingerprint = hashlib.sha256(image.read_bytes()).hexdigest()
        if fingerprint in seen_images:
            raise ValueError(f"Duplicate photo at sample {index}. Keep a photo in one split only")
        seen_images.add(fingerprint)
        cases.append({
            "id": f"N{index:02}",
            "name": str(image.resolve()),
            "expected": certificate_answers(pdf),
            "split": "validation" if index % 3 == 0 else "development",
            "imageSha256": fingerprint,
            "answerSha256": hashlib.sha256(pdf.read_bytes()).hexdigest(),
        })
    output.mkdir(parents=True, exist_ok=True)
    target = output / "cases.json"
    if target.exists():
        raise ValueError("Dataset already exists. Use a new output directory")
    target.write_text(json.dumps(cases, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Prepared {len(cases)} local pairs. Every third pair is reserved for validation.")


def read_records(path):
    """Load a list of records keyed by ID. Messages never quote file content or paths."""
    try:
        records = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ValueError("Cannot read an input JSON file") from None
    if not isinstance(records, list) or not all(
            isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"]
            for item in records):
        raise ValueError("Input must be a list of records with text IDs")
    keyed = {item["id"]: item for item in records}
    if len(keyed) != len(records):
        raise ValueError("Input contains duplicate record IDs")
    return keyed


def reference_answers(case, answer_source):
    answers = case.get("cardExpected" if answer_source == "card" else "expected")
    if answer_source == "card" and case.get("cardReviewed") is not True:
        raise ValueError("Card answers must be reviewed before scoring")
    if not isinstance(answers, dict) or not all(
            isinstance(answers.get(field), str) and canonical(answers[field])
            for field in FIELD_NAMES):
        raise ValueError("Reference answers are missing or incomplete")
    return answers


def measured_values(row, fields, raw):
    """Return (values, fields flagged for review). A failed read is blank everywhere."""
    if "error" in row:
        if not isinstance(row["error"], str) or not row["error"] or "scan" in row or "rawFields" in row:
            raise ValueError("A result has an invalid error record")
        return dict.fromkeys(fields, ""), []
    scan = row.get("scan")
    if not isinstance(scan, dict):
        raise ValueError("A result has no scan")
    values = row.get("rawFields") if raw else scan.get("fields")
    review = scan.get("review")
    if (not isinstance(values, dict) or not all(isinstance(values.get(field), str) for field in fields)
            or not isinstance(review, list) or not all(isinstance(item, str) for item in review)):
        raise ValueError("A result has missing or invalid values")
    return values, review


def report(dataset, results, fields=("taxId", "name", "address"), raw=False, *,
           answer_source="card", split=None):
    """Print aggregate scores only, after every selected record has been validated."""
    if answer_source not in ("card", "pdf") or split not in (None, *SPLITS):
        raise ValueError("Unknown answer source or split")
    if not fields or any(field not in FIELD_NAMES for field in fields):
        raise ValueError("Unknown field selection")
    cases = read_records(dataset / "cases.json")
    if any(case.get("split") not in SPLITS for case in cases.values()):
        raise ValueError("Dataset contains a missing or unknown split")
    rows = read_records(results)
    if any(key not in cases for key in rows):
        raise ValueError("Results contain unknown record IDs")
    # The holdout split is scored only on request.
    chosen = (split,) if split else ("development", "validation")
    selected = {key: case for key, case in cases.items() if case["split"] in chosen}
    if not selected:
        raise ValueError("The selected split is empty")
    if any(key not in rows for key in selected):
        raise ValueError("Results are incomplete for the selected split")

    lines = []
    for name in chosen:
        pairs = [(reference_answers(case, answer_source), *measured_values(rows[key], fields, raw))
                 for key, case in selected.items() if case["split"] == name]
        total = len(pairs)
        lines.append(f"{name}: {total}/{total} measured, source={answer_source}")
        if not total:
            continue
        for field in fields:
            exact, scores, blank, unflagged = 0, [], 0, 0
            for answers, values, review in pairs:
                actual, expected = values[field], answers[field]
                matched = canonical(actual) == canonical(expected)
                empty = not canonical(actual)
                exact += matched
                scores.append(similarity(actual, expected))
                blank += empty
                unflagged += not empty and not matched and field not in review
            lines.append(f"  {field}: exact={exact}/{total}, "
                         f"character similarity={100 * sum(scores) / total:.1f}%, "
                         f"blank={blank}, wrong without review={unflagged}")
    lines.append("Comparison normalizes Unicode and whitespace. Spelling and address abbreviations remain literal.")
    if answer_source == "pdf":
        lines.append("PDF answers measure the certificate output, not the accuracy of reading card text.")
    print("\n".join(lines))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare_args = commands.add_parser("prepare")
    prepare_args.add_argument("source", type=Path)
    prepare_args.add_argument("output", type=Path)
    report_args = commands.add_parser("report")
    report_args.add_argument("dataset", type=Path)
    report_args.add_argument("results", type=Path)
    report_args.add_argument("--fields", nargs="+", choices=("taxId", "name", "address"),
                             default=("taxId", "name", "address"))
    report_args.add_argument("--raw", action="store_true",
                             help="Measure diagnostic text before field acceptance")
    report_args.add_argument("--answer-source", choices=("card", "pdf"), default="card",
                             help="Reviewed card text (default) or certificate PDF answers")
    report_args.add_argument("--split", choices=SPLITS,
                             help="Score one split; the default is development and validation")
    args = parser.parse_args()
    if args.command == "prepare":
        prepare(args.source, args.output)
    else:
        try:
            report(args.dataset, args.results, args.fields, args.raw,
                   answer_source=args.answer_source, split=args.split)
        except ValueError as error:
            parser.exit(1, f"error: {error}\n")
