"""Prepare local photo/PDF answers and report actual OCR results.

Install desktop/requirements-ocr-benchmark.txt in the desktop virtual environment.
prepare SOURCE OUTPUT creates a private cases.json for this certificate template.
report DATASET RESULTS prints aggregate scores, including the reserved validation set.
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


def report(dataset, results, fields=("taxId", "name", "address"), raw=False):
    cases = json.loads((dataset / "cases.json").read_text(encoding="utf-8"))
    answers = {case["id"]: case for case in cases}
    rows = json.loads(results.read_text(encoding="utf-8"))
    ids = [row["id"] for row in rows]
    if len(ids) != len(set(ids)) or any(key not in answers for key in ids):
        raise ValueError("Results contain duplicate or unknown sample IDs")
    for split in ("development", "validation"):
        selected = [row for row in rows if answers[row["id"]]["split"] == split]
        expected_count = sum(case["split"] == split for case in cases)
        print(f"{split}: {len(selected)}/{expected_count} measured")
        if not selected:
            continue
        for field in fields:
            exact, scores, unflagged = 0, [], 0
            for row in selected:
                actual = row["rawFields"][field] if raw else row["scan"]["fields"][field]
                expected = answers[row["id"]]["expected"][field]
                matched = canonical(actual) == canonical(expected)
                exact += matched
                scores.append(similarity(actual, expected))
                unflagged += bool(actual and not matched and field not in row["scan"]["review"])
            print(f"  {field}: exact={exact}/{len(selected)}, "
                  f"character similarity={100 * sum(scores) / len(scores):.1f}%, "
                  f"wrong without review={unflagged}")
    print("Comparison normalizes Unicode and whitespace. Spelling and address abbreviations remain literal.")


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
    args = parser.parse_args()
    if args.command == "prepare":
        prepare(args.source, args.output)
    else:
        report(args.dataset, args.results, args.fields, args.raw)
