"""Compare local OCR readers on the generated development split only.

Not part of the application. The command line is described in docs/ocr-engine-comparison.md.
Engine libraries are imported only inside their own adapter, from their own virtual environment.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import statistics
import sys
import time

FIELDS = ("name", "address")
SPLITS = ("development", "validation", "holdout")
TITLES = ("นางสาว", "นาง", "นาย")
PLAN_SCHEMA = 2
SOURCES = ("dataset.json", "cases.json", "boxes.json")
SAFE_ID = re.compile(r"[A-Za-z0-9_-]+")


def select_development_cases(cases, dataset_root, metadata):
    """Validate the whole manifest without opening an image, then keep development."""
    if not isinstance(metadata, dict) or metadata.get("synthetic") is not True:
        raise ValueError("Only a generated synthetic dataset is accepted")
    if not isinstance(cases, list) or not all(isinstance(item, dict) for item in cases):
        raise ValueError("The dataset manifest is invalid")
    root = Path(dataset_root).resolve()
    seen = set()
    for item in cases:
        expected = item.get("cardExpected")
        if (not isinstance(item.get("id"), str) or not item["id"] or item["id"] in seen
                or item.get("split") not in SPLITS or item.get("synthetic") is not True
                or item.get("origin") != "invented" or item.get("cardReviewed") is not True
                or not isinstance(item.get("name"), str)
                or root not in Path(item["name"]).resolve().parents
                or not isinstance(expected, dict)
                or not all(isinstance(expected.get(field), str) and expected[field] for field in FIELDS)):
            raise ValueError("The dataset manifest has an unacceptable record")
        seen.add(item["id"])
    selected = [item for item in cases if item["split"] == "development"]
    if not selected:
        raise ValueError("The dataset has no development records")
    return selected


def common_text(field, value):
    """The one post-process applied to every engine: NFKC, no whitespace, no leading title."""
    from desktop.ocr_benchmark import canonical

    value = canonical(value)
    if field == "name":
        for title in TITLES:
            if value.startswith(title):
                return value[len(title):]
    return value


def score_results(selected_cases, rows):
    """Aggregate scores over every selected case. A failed read counts as blank."""
    from desktop.ocr_benchmark import canonical, similarity

    expected = {item["id"]: item["cardExpected"] for item in selected_cases}
    keys = [row.get("id") if isinstance(row, dict) else None for row in rows]
    if (not expected or not all(isinstance(key, str) for key in keys)
            or len(keys) != len(set(keys)) or set(keys) != set(expected)):
        raise ValueError("Results do not match the selected records exactly")
    totals = {field: {"exact": 0, "blank": 0, "similarity": 0.0} for field in FIELDS}
    errors = 0
    for row in rows:
        if "error" in row:
            errors += 1
            values = dict.fromkeys(FIELDS, "")
        else:
            values = row.get("fields")
            if not isinstance(values, dict) or not all(isinstance(values.get(field), str) for field in FIELDS):
                raise ValueError("A result has missing or invalid values")
        for field in FIELDS:
            actual = common_text(field, values[field])
            target = canonical(expected[row["id"]][field])
            totals[field]["exact"] += actual == target
            totals[field]["blank"] += not actual
            totals[field]["similarity"] += similarity(actual, target)
    for counts in totals.values():
        counts["similarity"] = round(100 * counts["similarity"] / len(rows), 1)
    times = sorted(row["ms"] for row in rows if isinstance(row.get("ms"), (int, float)))
    timing = None
    if times:
        timing = {"mean": round(statistics.fmean(times)), "median": round(statistics.median(times)),
                  "p95": round(times[max(0, -(-95 * len(times) // 100) - 1)])}
    return {"total": len(rows), "errors": errors, "fields": totals, "msPerImage": timing}


def load_selection(dataset):
    read = lambda name: json.loads((dataset / name).read_text(encoding="utf-8"))
    return select_development_cases(read("cases.json"), dataset, read("dataset.json"))


def write_new(path, value):
    with open(path, "x", encoding="utf-8") as output:
        json.dump(value, output, ensure_ascii=False, indent=2)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def build_plan(dataset):
    """Validate the source manifests, then the development images, and describe them."""
    dataset = Path(dataset).resolve()
    raw = {name: (dataset / name).read_bytes() for name in SOURCES}
    metadata, cases, boxes = (json.loads(raw[name].decode("utf-8")) for name in SOURCES)
    selected = select_development_cases(cases, dataset, metadata)
    annotations = {item["id"]: item for item in boxes}
    if len(annotations) != len(boxes):
        raise ValueError("The box manifest has duplicate records")
    entries = []
    for item in selected:
        box = annotations.get(item["id"])
        if (not SAFE_ID.fullmatch(item["id"]) or not box or box.get("reviewed") is not True
                or box.get("imageSha256") != item.get("imageSha256")):
            raise ValueError("A development record has an unsafe ID or no matching box")
        rectangles = {field: box["boxes"][field] for field in FIELDS}
        for rectangle in rectangles.values():
            if (len(rectangle) != 4 or not all(type(v) in (int, float) and math.isfinite(v) for v in rectangle)
                    or not (0 <= rectangle[0] < rectangle[2] and 0 <= rectangle[1] < rectangle[3])):
                raise ValueError("A development record has an invalid box")
        entries.append({"id": item["id"], "image": str(Path(item["name"]).resolve()),
                        "imageSha256": item["imageSha256"], "boxes": rectangles})
    # Image bytes are read only after every manifest check has passed.
    if any(digest(Path(entry["image"]).read_bytes()) != entry["imageSha256"] for entry in entries):
        raise ValueError("A source image does not match its manifest")
    return {"schema": PLAN_SCHEMA, "dataset": str(dataset),
            "sources": {name: digest(data) for name, data in raw.items()}, "entries": entries}


def verify_plan(text):
    """Accept a plan only if rebuilding it from its source dataset gives the same plan."""
    try:
        plan = json.loads(text)
        if (not isinstance(plan, dict) or plan.get("schema") != PLAN_SCHEMA
                or not isinstance(plan.get("dataset"), str) or build_plan(plan["dataset"]) != plan):
            raise ValueError
    except Exception:  # Never echo record content or paths.
        raise ValueError("The comparison plan is not verifiable. Create a new plan") from None
    return plan["entries"]


def load_plan(work):
    try:
        text = (work / "plan.json").read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        raise ValueError("The comparison plan cannot be read") from None
    return verify_plan(text)


def verify_crops(work, entries):
    """Require both crops per image, and their recorded hashes when the crop step recorded them."""
    try:
        folder = work.resolve() / "crops"
        paths = [folder / f"{entry['id']}-{field}.png" for entry in entries for field in FIELDS]
        if any(path.resolve() != path or not path.is_file() for path in paths):
            raise ValueError
        record = work / "crops.json"
        if record.exists():
            recorded = json.loads(record.read_text(encoding="utf-8"))
            if (recorded["planSha256"] != digest((work / "plan.json").read_bytes())
                    or recorded["files"] != {path.name: digest(path.read_bytes()) for path in paths}):
                raise ValueError
    except Exception:
        raise ValueError("The crops do not match the verified plan") from None


def plan(dataset, work):
    """Record the verified development images and their drawn boxes for the crop step."""
    try:
        planned = build_plan(dataset)
    except Exception:
        raise ValueError("The dataset cannot be verified as synthetic development data") from None
    work.mkdir(parents=True, exist_ok=True)
    write_new(work / "plan.json", planned)
    print(f"Planned {len(planned['entries'])} development images.")


def block_network():
    """Fail any Python-level connection so inference cannot use a service."""
    import socket

    def refuse(*args, **kwargs):
        raise OSError("Network is disabled during measurement")

    socket.socket.connect = socket.socket.connect_ex = refuse
    socket.create_connection = socket.getaddrinfo = refuse


def reading_order(items):
    """items: (left, top, bottom, text). Group into lines, top to bottom, left to right."""
    lines = []
    for item in sorted(items, key=lambda entry: (entry[1] + entry[2]) / 2):
        centre = (item[1] + item[2]) / 2
        if lines and centre < lines[-1][0][2]:
            lines[-1].append(item)
        else:
            lines.append([item])
    return "\n".join(" ".join(entry[3] for entry in sorted(line)) for line in lines)


def paddle_adapter(models, threads):
    """Name: recognizer on the whole one-line crop. Address: PaddleOCR detector, then recognizer."""
    os.environ["PADDLE_PDX_CACHE_HOME"] = str(models)
    from paddleocr import TextDetection, TextRecognition

    options = {"device": "cpu", "cpu_threads": threads, "enable_mkldnn": False}
    recognizer = TextRecognition(model_name="th_PP-OCRv5_mobile_rec", **options)
    detector = TextDetection(model_name="PP-OCRv5_mobile_det", **options)
    recognize = lambda image: next(iter(recognizer.predict(image)))["rec_text"]

    def read(field, path):
        import numpy
        from PIL import Image

        image = numpy.asarray(Image.open(path).convert("RGB"))[:, :, ::-1].copy()
        if field == "name":
            return recognize(image)
        found = []
        for polygon in next(iter(detector.predict(image)))["dt_polys"]:
            xs, ys = [int(point[0]) for point in polygon], [int(point[1]) for point in polygon]
            left, top = max(0, min(xs)), max(0, min(ys))
            piece = image[top:max(ys), left:max(xs)]
            if piece.size:
                found.append((left, top, max(ys), recognize(piece.copy())))
        return reading_order(found)

    return read


def easyocr_adapter(models, threads):
    """Name: recognizer on the whole one-line crop. Address: EasyOCR detector and recognizer."""
    import torch
    import easyocr

    torch.set_num_threads(threads)
    # The first run downloads the official weights; measurement runs with downloads off.
    reader = easyocr.Reader(["th", "en"], gpu=False, model_storage_directory=str(models),
                            user_network_directory=str(models / "user"),
                            download_enabled=os.environ.get("OCR_COMPARE_DOWNLOAD") == "1", verbose=False)

    def read(field, path):
        import numpy
        from PIL import Image

        picture = Image.open(path)
        if field == "name":
            found = reader.recognize(numpy.asarray(picture.convert("L")), detail=1)
        else:
            found = reader.readtext(numpy.asarray(picture.convert("RGB")), detail=1)
        return reading_order([(min(p[0] for p in box), min(p[1] for p in box), max(p[1] for p in box), text)
                              for box, text, _confidence in found])

    return read


ADAPTERS = {"paddle": paddle_adapter, "easyocr": easyocr_adapter}


def run(engine, work, models, output, threads, download):
    """Read the prepared crops with one engine, in that engine's environment."""
    entries = load_plan(work)  # Before any model folder, model or output exists.
    if not download:
        if output.exists():
            raise ValueError("Results already exist. Choose a new output path")
        verify_crops(work, entries)
    models.mkdir(parents=True, exist_ok=True)
    if download:
        os.environ["OCR_COMPARE_DOWNLOAD"] = "1"
        ADAPTERS[engine](models.resolve(), threads)
        print("Models are ready.")
        return
    block_network()
    started = time.perf_counter()
    read = ADAPTERS[engine](models.resolve(), threads)
    cold = round((time.perf_counter() - started) * 1000)
    rows = []
    for entry in entries:
        started = time.perf_counter()
        try:
            row = {"id": entry["id"], "fields": {
                field: read(field, work / "crops" / f"{entry['id']}-{field}.png") for field in FIELDS}}
        except Exception as error:  # A failed image stays in the denominator.
            row = {"id": entry["id"], "error": type(error).__name__}
        row["ms"] = round((time.perf_counter() - started) * 1000, 1)
        rows.append(row)
    import psutil

    memory = psutil.Process().memory_info()
    write_new(output, {"engine": engine, "threads": threads, "coldInitMs": cold,
                       "peakWorkingSetBytes": getattr(memory, "peak_wset", None), "rows": rows})
    print(f"Read {len(rows)} images; {sum('error' in row for row in rows)} errors.")


def score(dataset, results):
    selected = load_selection(dataset)
    report = {}
    for path in results:
        measured = json.loads(path.read_text(encoding="utf-8"))
        report[measured["engine"]] = {
            **score_results(selected, measured["rows"]),
            **{key: measured.get(key) for key in ("threads", "coldInitMs", "peakWorkingSetBytes")}}
    print(json.dumps(report, ensure_ascii=False, indent=2))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    planner = commands.add_parser("plan")
    planner.add_argument("dataset", type=Path)
    planner.add_argument("work", type=Path)
    runner = commands.add_parser("run")
    runner.add_argument("engine", choices=ADAPTERS)
    runner.add_argument("work", type=Path)
    runner.add_argument("models", type=Path)
    runner.add_argument("output", type=Path)
    runner.add_argument("--threads", type=int, default=4)
    runner.add_argument("--download", action="store_true", help="Only fetch the official models")
    commands.add_parser("verify", help="Check a plan from standard input and print its entries")
    scorer = commands.add_parser("score")
    scorer.add_argument("dataset", type=Path)
    scorer.add_argument("results", type=Path, nargs="+")
    args = parser.parse_args(argv)
    try:
        if args.command == "plan":
            plan(args.dataset.resolve(), args.work)
        elif args.command == "verify":
            print(json.dumps(verify_plan(sys.stdin.buffer.read().decode("utf-8"))))
        elif args.command == "run":
            run(args.engine, args.work, args.models, args.output, args.threads, args.download)
        else:
            score(args.dataset.resolve(), args.results)
    except ValueError as error:
        # Decoder errors are subclasses and can quote input; show only messages written here.
        parser.exit(1, f"error: {error if type(error) is ValueError else 'Invalid input'}\n")
    except Exception:
        parser.exit(1, "error: The comparison failed\n")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
