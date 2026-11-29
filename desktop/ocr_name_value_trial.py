"""Experiment: detect and read text inside the automatic name crop, then let it compete.

python -m desktop.ocr_name_value_trial lock  WORK MODELS CONFIG.json
python -m desktop.ocr_name_value_trial read  WORK MODELS CONFIG.json SEGMENTS.json   (Paddle environment)
node desktop/ocr-name-value-trial.mjs WORK SEGMENTS.json DECISIONS.json
python -m desktop.ocr_name_value_trial score DATASET WORK CONFIG.json SEGMENTS.json DECISIONS.json [REPORT.json]

Synthetic development only; the application is unchanged. The reader sees no answers or boxes.
Output is aggregate only.
"""
import json
import os
from pathlib import Path
import statistics
import sys
import time

from desktop.ocr_engine_compare import block_network, digest, write_new
from desktop.ocr_name_auto_trial import (apply_name_candidate, load_capture, timing, verified_entries,
                                         verify_plan)

REPOSITORY = Path(__file__).resolve().parents[1]
DETECTOR, RECOGNIZER = "PP-OCRv5_mobile_det", "th_PP-OCRv5_mobile_rec"
SETTINGS = {"device": "cpu", "cpu_threads": 4, "enable_mkldnn": False}
CODE = ("desktop/ocr_name_value_trial.py", "desktop/ocr-name-value-trial.mjs", "web/src/lib/withholding-ocr.ts")


def configuration(work, models):
    files = {}
    for name in (DETECTOR, RECOGNIZER):
        folder = models / "official_models" / name
        for filename in ("config.json", "inference.json", "inference.pdiparams", "inference.yml"):
            files[f"{name}/{filename}"] = digest((folder / filename).read_bytes())
    return {"detector": DETECTOR, "recognizer": RECOGNIZER, "settings": SETTINGS, "detectorParameters": "defaults",
            "crops": "the earlier automatic name crops; no deskew",
            "candidateRules": "as written at the top of desktop/ocr-name-value-trial.mjs",
            "modelSha256": files, "codeSha256": {name: digest((REPOSITORY / name).read_bytes()) for name in CODE},
            "inputSha256": {name: digest((work / name).read_bytes())
                            for name in ("plan.json", "capture.json", "crops.json")}}


def locked(work, models, config):
    if json.loads(config.read_text(encoding="utf-8")) != configuration(work, models):
        raise ValueError("The configuration changed after it was locked")


def paddle_reader(models):
    os.environ["PADDLE_PDX_CACHE_HOME"] = str(models)
    from paddleocr import TextDetection, TextRecognition

    folder = models / "official_models"
    recognizer = TextRecognition(model_name=RECOGNIZER, model_dir=str(folder / RECOGNIZER), **SETTINGS)
    detector = TextDetection(model_name=DETECTOR, model_dir=str(folder / DETECTOR), **SETTINGS)

    def read(path):
        import numpy
        from PIL import Image

        image = numpy.asarray(Image.open(path).convert("RGB"))[:, :, ::-1].copy()
        segments = []
        for polygon in next(iter(detector.predict(image)))["dt_polys"]:
            xs, ys = [int(point[0]) for point in polygon], [int(point[1]) for point in polygon]
            left, top, right, bottom = max(0, min(xs)), max(0, min(ys)), max(xs), max(ys)
            piece = image[top:bottom, left:right]
            if piece.size:
                result = next(iter(recognizer.predict(piece.copy())))
                segments.append({"box": [left, top, right, bottom], "text": result["rec_text"],
                                 "score": float(result["rec_score"])})
        return segments

    return read


def read_crops(work, models, config, output):
    entries = verified_entries((work / "plan.json").read_bytes())  # Separate process: no answers loaded here.
    if output.exists():
        raise ValueError("Results already exist. Choose a new output path")
    capture = load_capture(work, entries)  # The capture must cover exactly the verified records.
    models = models.resolve()
    locked(work, models, config)
    block_network()
    started = time.perf_counter()
    read = paddle_reader(models)
    cold = round((time.perf_counter() - started) * 1000)
    rows = []
    for item in capture["rows"]:
        row = {"id": item["id"]}
        started = time.perf_counter()
        try:
            if item["crop"] is None:
                raise FileNotFoundError
            row["segments"] = read(work / "crops" / item["crop"]["file"])
        except Exception as error:  # Stays in the denominator and falls back.
            row["error"] = type(error).__name__
        row["ms"] = round((time.perf_counter() - started) * 1000, 1)
        rows.append(row)
    import psutil

    write_new(output, {"configSha256": digest(config.read_bytes()), "coldInitMs": cold,
                       "peakWorkingSetBytes": getattr(psutil.Process().memory_info(), "peak_wset", None),
                       "rows": rows})
    print(f"Read {sum('segments' in row for row in rows)} of {len(rows)} automatic crops.")


def score(dataset, work, config, segments, decisions):
    from desktop.ocr_benchmark import canonical, similarity

    plan = (work / "plan.json").read_text(encoding="utf-8")
    entries = verify_plan(plan)
    if Path(dataset).resolve() != Path(json.loads(plan)["dataset"]).resolve():
        raise ValueError("The answers must come from the plan's dataset")
    capture = load_capture(work, entries)
    read = json.loads(segments.read_text(encoding="utf-8"))
    decided = json.loads(decisions.read_text(encoding="utf-8"))
    ids = [entry["id"] for entry in entries]
    if (read["configSha256"] != digest(config.read_bytes()) or decided["segmentsSha256"] != digest(segments.read_bytes())
            or [row["id"] for row in read["rows"]] != ids or [row["id"] for row in decided["decisions"]] != ids
            or decided["replayEqualsBaseline"] != len(ids)):
        raise ValueError("The results do not belong together")
    cases = {case["id"]: case for case in json.loads((dataset / "cases.json").read_text(encoding="utf-8"))}

    items = []
    for item, result, decision in zip(capture["rows"], read["rows"], decided["decisions"]):
        baseline, expected = item["scan"], cases[item["id"]]["cardExpected"]
        proposed = apply_name_candidate(baseline, decision["combined"])

        def measure(value, field="name"):
            actual, target = canonical(value), canonical(expected[field])
            return {"exact": actual == target, "similarity": similarity(actual, target), "blank": not actual}

        candidate = decision["candidate"]
        if decision["reason"]:
            outcome = decision["reason"]
        elif canonical(decision["combined"]) != canonical(candidate):
            outcome = "lostCompetition"
        elif canonical(candidate) == canonical(baseline["fields"]["name"]):
            outcome = "sameAsBaseline"
        else:
            outcome = "replacedBaseline"
        items.append({
            "skew": cases[item["id"]]["variant"] == "skew", "crop": item["nameRow"]["kind"], "outcome": outcome,
            "before": measure(baseline["fields"]["name"]), "candidate": measure(candidate),
            "after": measure(proposed["fields"]["name"]), "review": "name" in proposed["review"],
            "boxes": len(decision["kinds"]), "merged": "merged" in decision["kinds"],
            "labelOnly": "label" in decision["kinds"],
            "same": {f: proposed["fields"][f] == baseline["fields"][f] for f in ("address", "taxId")},
            "exactOther": {f: canonical(baseline["fields"][f]) == canonical(expected[f]) for f in ("address", "taxId")},
            "baselineMs": item["ms"], "readMs": result["ms"],
        })

    def summarise(group):
        if not group:
            return None

        def names(side):
            values = [item[side] for item in group]
            return {"exact": sum(v["exact"] for v in values), "blank": sum(v["blank"] for v in values),
                    "similarity": round(100 * statistics.fmean(v["similarity"] for v in values), 1)}

        tally = lambda key: {str(v): sum(i[key] == v for i in group) for v in sorted({i[key] for i in group}, key=str)}
        return {"images": len(group), "baseline": names("before"), "candidateOnly": names("candidate"),
                "competed": names("after"),
                "gained": sum(not i["before"]["exact"] and i["after"]["exact"] for i in group),
                "previouslyExactLost": sum(i["before"]["exact"] and not i["after"]["exact"] for i in group),
                "kept": sum(i["before"]["exact"] and i["after"]["exact"] for i in group),
                "candidateExactWhereBaselineWrong": sum(not i["before"]["exact"] and i["candidate"]["exact"] for i in group),
                "outcomes": tally("outcome"), "needsReview": sum(i["review"] for i in group),
                "detector": {"boxesPerCrop": tally("boxes"), "cropsWithMergedLabelAndValue": sum(i["merged"] for i in group),
                             "cropsWithLabelOnlyBox": sum(i["labelOnly"] for i in group)},
                "addressAndTaxIdUnchanged": {f: sum(i["same"][f] for i in group) for f in ("address", "taxId")},
                "addressAndTaxIdExact": {f: sum(i["exactOther"][f] for i in group) for f in ("address", "taxId")}}

    results = {"all": summarise(items), "skew": summarise([i for i in items if i["skew"]]),
               "other": summarise([i for i in items if not i["skew"]]),
               "rowCrop": summarise([i for i in items if i["crop"] == "row"]),
               "bandCrop": summarise([i for i in items if i["crop"] == "band"])}
    overall = results["all"]
    criteria = {
        "nameExactAbove54": overall["competed"]["exact"] > 54,
        "noPreviouslyExactNameLost": overall["previouslyExactLost"] == 0,
        "similarityNotBelow97_2": overall["competed"]["similarity"] >= 97.2,
        "blankAtMost1": overall["competed"]["blank"] <= 1,
        "addressAndTaxIdUnchanged": all(v == len(items) for v in overall["addressAndTaxIdUnchanged"].values()),
        "everyNameNeedsReview": overall["needsReview"] == len(items),
    }
    return {
        "synthetic": True, "split": "development", "images": len(items),
        "stage": "experiment only; the application is unchanged",
        "baselineReplayEqualsSaved": decided["replayEqualsBaseline"], "results": results,
        "criteria": criteria, "criteriaMet": all(criteria.values()),
        "msPerImage": {"baseline": timing([i["baselineMs"] for i in items]),
                       "paddleDetectAndRead": timing([i["readMs"] for i in items]),
                       "proposed": timing([i["baselineMs"] + i["readMs"] for i in items])},
        "coldInitMs": read["coldInitMs"], "peakWorkingSetBytesPaddle": read["peakWorkingSetBytes"],
        "config": json.loads(config.read_text(encoding="utf-8")),
    }


def main(argv):
    try:
        command, paths = argv[0], [Path(value) for value in argv[1:]]
        if command == "lock" and len(paths) == 3:
            work, models, config = paths
            config.parent.mkdir(parents=True, exist_ok=True)
            write_new(config, configuration(work, models.resolve()))
            print("Configuration locked.")
        elif command == "read" and len(paths) == 4:
            read_crops(*paths)
        elif command == "score" and len(paths) in (5, 6):
            text = json.dumps(score(paths[0].resolve(), *paths[1:5]), indent=2) + "\n"
            if len(paths) == 6:
                paths[5].write_text(text, encoding="utf-8", newline="\n")
            print(text)
        else:
            raise ValueError("Unknown command or arguments")
    except Exception as error:
        raise SystemExit(f"error: {error if type(error) is ValueError else 'The trial failed'}") from None


if __name__ == "__main__":
    main(sys.argv[1:])
