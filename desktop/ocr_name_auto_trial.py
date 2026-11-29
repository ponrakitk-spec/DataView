"""Experiment: PaddleOCR Thai reads the name crop that the application located by itself.

Synthetic development images only. Not part of the application.
The command line is described in docs/ocr-name-auto-trial.md.
"""
import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys
import time

from desktop.ocr_engine_compare import block_network, build_plan, digest, write_new

SCHEMA = "name-auto-1"
MODEL = "th_PP-OCRv5_mobile_rec"
THREADS = 4
REPOSITORY = Path(__file__).resolve().parents[1]
# The same leading titles the application removes.
TITLE = re.compile(r"^(?:นาง\s*สาว|นา\s*ย|นาง|น\s*\.\s*ส\s*\.|เด็ก\s*ชาย|เด็ก\s*หญิง)\s*")


def apply_name_candidate(baseline_scan, parsed_name):
    """A copy of the scan with only the name replaced, when there is a usable candidate."""
    if not isinstance(parsed_name, str):
        raise ValueError("The name candidate must be text")
    scan = deepcopy(baseline_scan)
    candidate = TITLE.sub("", parsed_name.strip()).strip()
    if candidate:
        scan["fields"]["name"] = candidate
    if "name" not in scan["review"]:
        scan["review"].append("name")
    return scan


def describe(dataset):
    """What the reader may know: ID, path and image hash. No expected text and no boxes."""
    checked = build_plan(dataset)  # Validates the synthetic development manifests.
    return {"schema": SCHEMA, "origin": "automatic", "dataset": checked["dataset"], "sources": checked["sources"],
            "entries": [{key: entry[key] for key in ("id", "image", "imageSha256")} for entry in checked["entries"]]}


def verify_plan(text):
    try:
        plan = json.loads(text)
        if (not isinstance(plan, dict) or plan.get("schema") != SCHEMA
                or not isinstance(plan.get("dataset"), str) or describe(plan["dataset"]) != plan):
            raise ValueError
    except Exception:
        raise ValueError("The trial plan is not verifiable. Create a new plan") from None
    return plan["entries"]


def verified_entries(plan_bytes):
    """Verify in a separate process, so the reader never loads the answer manifests."""
    checked = subprocess.run(
        [str(REPOSITORY / ".venv-desktop/Scripts/python.exe"), "-B", "-X", "utf8", "-m",
         "desktop.ocr_name_auto_trial", "verify"], cwd=REPOSITORY, input=plan_bytes, capture_output=True)
    if checked.returncode:
        raise ValueError("The trial plan is not verifiable. Create a new plan")
    return json.loads(checked.stdout.decode("utf-8"))


def load_capture(work, entries):
    """The crop ledger must bind this plan, the capture record and every automatic crop."""
    try:
        ledger = json.loads((work / "crops.json").read_text(encoding="utf-8"))
        record = (work / "capture.json").read_bytes()
        capture = json.loads(record.decode("utf-8"))
        rows = capture["rows"]
        folder = work.resolve() / "crops"
        files = {}
        for row in rows:
            if row["crop"] is None:
                continue
            path = folder / f"{row['id']}.png"
            if path.resolve() != path or row["crop"]["file"] != path.name:
                raise ValueError
            files[path.name] = digest(path.read_bytes())
        if ([row["id"] for row in rows] != [entry["id"] for entry in entries] or capture["origin"] != "automatic"
                or ledger != {"origin": "automatic", "planSha256": digest((work / "plan.json").read_bytes()),
                              "captureSha256": digest(record), "files": files}):
            raise ValueError
    except Exception:
        raise ValueError("The automatic crops do not match the verified plan") from None
    return capture


def paddle_reader(models):
    os.environ["PADDLE_PDX_CACHE_HOME"] = str(models)
    from paddleocr import TextRecognition

    recognizer = TextRecognition(model_name=MODEL, device="cpu", cpu_threads=THREADS, enable_mkldnn=False)

    def read(path):
        import numpy
        from PIL import Image

        image = numpy.asarray(Image.open(path).convert("RGB"))[:, :, ::-1].copy()
        return next(iter(recognizer.predict(image)))["rec_text"]

    return read


def predict(work, models, output):
    entries = verified_entries((work / "plan.json").read_bytes())
    if output.exists():
        raise ValueError("Results already exist. Choose a new output path")
    capture = load_capture(work, entries)
    if not (models / "official_models" / MODEL).is_dir():
        raise ValueError("The Thai model is not in the model folder")
    block_network()
    started = time.perf_counter()
    read = paddle_reader(models.resolve())
    cold = round((time.perf_counter() - started) * 1000)
    rows = []
    for item in capture["rows"]:
        row = {"id": item["id"]}
        if item["crop"] is not None:
            started = time.perf_counter()
            try:
                row["raw"] = read(work / "crops" / item["crop"]["file"])
            except Exception as error:  # Stays in the denominator and falls back.
                row["error"] = type(error).__name__
            row["ms"] = round((time.perf_counter() - started) * 1000, 1)
        rows.append(row)
    import psutil

    write_new(output, {"ledgerSha256": digest((work / "crops.json").read_bytes()), "model": MODEL,
                       "threads": THREADS, "coldInitMs": cold,
                       "peakWorkingSetBytes": getattr(psutil.Process().memory_info(), "peak_wset", None),
                       "rows": rows})
    print(f"Read {sum('raw' in row for row in rows)} of {len(rows)} automatic crops.")


def timing(values):
    ordered = sorted(values)
    if not ordered:
        return None
    return {"mean": round(statistics.fmean(ordered)), "median": round(statistics.median(ordered)),
            "p95": round(ordered[max(0, -(-95 * len(ordered) // 100) - 1)])}


def score(dataset, work, predictions, parsed):
    """Join predictions with the answers only after reading is finished. Aggregates only."""
    from desktop.ocr_benchmark import canonical, similarity

    entries = verify_plan((work / "plan.json").read_text(encoding="utf-8"))
    if Path(entries[0]["image"]).parents[1] != dataset.resolve():
        raise ValueError("The plan belongs to another dataset")
    capture = load_capture(work, entries)
    read = json.loads(predictions.read_text(encoding="utf-8"))
    names = json.loads(parsed.read_text(encoding="utf-8"))
    ids = [entry["id"] for entry in entries]
    if (read["ledgerSha256"] != digest((work / "crops.json").read_bytes())
            or names["predictionsSha256"] != digest(predictions.read_bytes())
            or [row["id"] for row in read["rows"]] != ids or list(names["names"]) != ids):
        raise ValueError("Predictions do not match the automatic crops")
    expected = {case["id"]: case["cardExpected"]
                for case in json.loads((dataset / "cases.json").read_text(encoding="utf-8"))}

    counts = dict.fromkeys(("frameFound", "cropFound", "rowCrop", "bandCrop", "attempted", "readSucceeded",
                            "candidateUsed", "missingCrop", "engineError", "emptyRead", "parseRejected"), 0)
    scored = {key: [] for key in ("baseline", "paddleOnly", "proposed")}
    unchanged = {"address": 0, "taxId": 0}
    exact_other = {key: {"baseline": 0, "proposed": 0, "previouslyExactLost": 0} for key in unchanged}
    for item, row in zip(capture["rows"], read["rows"]):
        key = item["id"]
        candidate = names["names"][key]
        crop = item["crop"]
        counts["frameFound"] += item["nameRow"] is not None
        if crop is None:
            counts["missingCrop"] += 1
        else:
            counts["cropFound"] += 1
            counts["attempted"] += 1
            counts["rowCrop" if item["nameRow"]["kind"] == "row" else "bandCrop"] += 1
            if "error" in row:
                counts["engineError"] += 1
            else:
                counts["readSucceeded"] += bool(row["raw"].strip())
                counts["emptyRead"] += not row["raw"].strip()
                counts["parseRejected"] += bool(row["raw"].strip()) and not candidate
        baseline = item["scan"]
        proposed = apply_name_candidate(baseline, candidate)
        counts["candidateUsed"] += bool(TITLE.sub("", candidate.strip()).strip())
        target = canonical(expected[key]["name"])
        for label, value in (("baseline", baseline["fields"]["name"]), ("paddleOnly", candidate),
                             ("proposed", proposed["fields"]["name"])):
            actual = canonical(value)
            scored[label].append((actual == target, similarity(actual, target), not actual))
        for field in unchanged:
            unchanged[field] += proposed["fields"][field] == baseline["fields"][field]
            before = canonical(baseline["fields"][field]) == canonical(expected[key][field])
            after = canonical(proposed["fields"][field]) == canonical(expected[key][field])
            exact_other[field]["baseline"] += before
            exact_other[field]["proposed"] += after
            exact_other[field]["previouslyExactLost"] += before and not after
    counts["fallbackToBaseline"] = len(ids) - counts["candidateUsed"]
    name = {label: {"exact": sum(v[0] for v in values), "similarity": round(100 * statistics.fmean(v[1] for v in values), 1),
                    "blank": sum(v[2] for v in values)} for label, values in scored.items()}
    pairs = list(zip(scored["baseline"], scored["proposed"]))
    paddle_ms = [row.get("ms", 0) for row in read["rows"]]
    base_ms = [item["ms"] for item in capture["rows"]]
    print(json.dumps({
        "total": len(ids), "name": name,
        "matchedNames": {"gained": sum(not b[0] and p[0] for b, p in pairs),
                         "previouslyExactLost": sum(b[0] and not p[0] for b, p in pairs),
                         "keptExact": sum(b[0] and p[0] for b, p in pairs)},
        "otherFields": {field: {**exact_other[field], "unchangedImages": unchanged[field]} for field in unchanged},
        "counts": counts,
        "msPerImage": {"baseline": timing(base_ms), "paddleNameRead": timing(paddle_ms),
                       "proposed": timing([a + b for a, b in zip(base_ms, paddle_ms)])},
        "coldInitMs": read["coldInitMs"], "peakWorkingSetBytesPaddle": read["peakWorkingSetBytes"],
        "threads": read["threads"], "edge": capture["edge"], "sourceSha256": capture["sourceSha256"],
    }, ensure_ascii=False, indent=2))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command, arguments in (("plan", ("dataset", "work")), ("verify", ()),
                               ("predict", ("work", "models", "output")),
                               ("score", ("dataset", "work", "predictions", "parsed"))):
        sub = commands.add_parser(command)
        for argument in arguments:
            sub.add_argument(argument, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "plan":
            planned = describe(args.dataset.resolve())
            args.work.mkdir(parents=True, exist_ok=True)
            write_new(args.work / "plan.json", planned)
            print(f"Planned {len(planned['entries'])} development images.")
        elif args.command == "verify":
            print(json.dumps(verify_plan(sys.stdin.buffer.read().decode("utf-8"))))
        elif args.command == "predict":
            predict(args.work, args.models, args.output)
        else:
            score(args.dataset.resolve(), args.work, args.predictions, args.parsed)
    except Exception as error:
        # Only messages written for this tool are shown; others could quote records.
        parser.exit(1, f"error: {error if type(error) is ValueError else 'The trial failed'}\n")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
