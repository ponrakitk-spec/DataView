"""Check inputs for, and score, the name deskew experiment (synthetic development only).

python -m desktop.ocr_name_deskew_trial check WORK LAYOUTS
python -m desktop.ocr_name_deskew_trial score WORK LAYOUTS TRIAL [REPORT.json]
Answers and reference boxes are used only here, never by the reader. Output is aggregate only.
"""
import json
from pathlib import Path
import statistics
import sys

from desktop.ocr_engine_compare import digest
from desktop.ocr_name_auto_trial import apply_name_candidate, load_capture, timing, verify_plan
from desktop.ocr_name_geometry_diagnostic import (FULL, analyse, correlation, coverage_fraction, project_points,
                                                  reference_quad, spread)

REPOSITORY = Path(__file__).resolve().parents[1]


def dataset_of(work):
    return Path(json.loads((work / "plan.json").read_text(encoding="utf-8"))["dataset"])


def check(work, layouts):
    """The layouts must reproduce the earlier capture, match their images and use the current source."""
    report, items = analyse(dataset_of(work), work, layouts)
    total = report["control"]["total"]
    current = all(digest((REPOSITORY / name).read_bytes()) == value
                  for name, value in report["sourceSha256"].items() if not name.startswith("instrumented"))
    if (set(report["control"]["equalToEarlierCapture"].values()) != {total} or not current
            or report["checks"]["matrixPixelCorrelation"]["min"] < 0.99):
        raise ValueError("The layouts do not pass their controls")
    return report, items


def multiply(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def score(work, layouts, trial):
    from desktop.ocr_benchmark import canonical, similarity

    diagnosis, _ = check(work, layouts)
    dataset = dataset_of(work)
    entries = verify_plan((work / "plan.json").read_text(encoding="utf-8"))
    earlier = {row["id"]: row["scan"] for row in load_capture(work, entries)["rows"]}
    layout_rows = {row["id"]: row for row in json.loads((layouts / "capture.json").read_text(encoding="utf-8"))["rows"]}
    config = json.loads((trial / "config.json").read_text(encoding="utf-8"))
    record = json.loads((trial / "trial.json").read_text(encoding="utf-8"))
    if (record["configSha256"] != digest((trial / "config.json").read_bytes())
            or config["layoutsSha256"] != digest((layouts / "capture.json").read_bytes())
            or [row["id"] for row in record["rows"]] != [entry["id"] for entry in entries]):
        raise ValueError("The trial does not belong to these inputs")
    read = lambda name: json.loads((dataset / name).read_text(encoding="utf-8"))
    cases = {case["id"]: case for case in read("cases.json")}
    boxes = {box["id"]: box["boxes"]["name"] for box in read("boxes.json")}
    metadata = read("dataset.json")
    degrees = {item["templateId"]: item["skewDegrees"] for item in metadata["templates"]}
    clear = {case["templateId"]: boxes[case["id"]] for case in cases.values() if case["variant"] == "clear"}

    items, alignment = [], []
    for row in record["rows"]:
        key = row["id"]
        case, scan, base = cases[key], earlier[key], layout_rows[key]
        quad = reference_quad(case, clear[case["templateId"]], degrees[case["templateId"]],
                              metadata["variants"][case["variant"]], metadata["layout"]["canvas"])

        def covered(matrix, region):
            rectangle = [region["left"], region["top"], region["left"] + region["width"], region["top"] + region["height"]]
            return coverage_fraction(project_points(quad, matrix), rectangle)

        before_coverage = covered(base["layout"]["matrix"], base["region"])
        trial_row, candidate, reason, after_coverage = row.get("trial"), "", None, before_coverage
        if trial_row:
            matrix = multiply(trial_row["matrix"], base["layout"]["matrix"])
            # The layout canvas itself is already matched to the original; this checks the rotation step.
            alignment.append(correlation(layouts / "layouts" / f"{key}.png",
                                         trial / "rotated" / f"{key}.png", trial_row["matrix"]))
            if trial_row["error"]:
                reason = "error"
            elif trial_row["stillSkewed"]:
                reason = "stillSkewed"
            elif not trial_row["name"].strip():
                reason = "emptyName"
            else:
                candidate = trial_row["name"]
                after_coverage = covered(matrix, trial_row["region"])
        proposed = apply_name_candidate(scan, candidate)
        expected = case["cardExpected"]

        def measure(value, field):
            actual, target = canonical(value), canonical(expected[field])
            return {"exact": actual == target, "similarity": similarity(actual, target), "blank": not actual}

        items.append({
            "skew": case["variant"] == "skew", "triggered": row["triggered"], "reason": reason,
            "usedCandidate": bool(candidate), "coverageBefore": before_coverage, "coverageAfter": after_coverage,
            "before": measure(scan["fields"]["name"], "name"), "after": measure(proposed["fields"]["name"], "name"),
            "reviewBefore": "name" in scan["review"], "reviewAfter": "name" in proposed["review"],
            "same": {field: proposed["fields"][field] == scan["fields"][field] for field in ("name", "address", "taxId")},
            "exactOther": {field: canonical(scan["fields"][field]) == canonical(expected[field])
                           for field in ("address", "taxId")},
            "trialAddress": trial_row and canonical(trial_row["address"]) == canonical(expected["address"]),
            "baselineMs": row["baselineMs"], "extraMs": trial_row["ms"] if trial_row else 0,
            "rows": trial_row and (trial_row.get("thaiRows"), trial_row.get("kind")),
        })

    def summarise(group):
        def names(side):
            values = [item[side] for item in group]
            return {"exact": sum(v["exact"] for v in values), "blank": sum(v["blank"] for v in values),
                    "similarity": round(100 * statistics.fmean(v["similarity"] for v in values), 1),
                    "needsReview": sum(item["review" + side.title()] for item in group),
                    "coverageFull": sum(item["coverage" + side.title()] >= FULL for item in group),
                    "coverage": spread([item["coverage" + side.title()] for item in group])}

        return {"images": len(group), "before": names("before"), "after": names("after"),
                "gained": sum(not i["before"]["exact"] and i["after"]["exact"] for i in group),
                "previouslyExactLost": sum(i["before"]["exact"] and not i["after"]["exact"] for i in group),
                "unchanged": {field: sum(i["same"][field] for i in group) for field in ("name", "address", "taxId")},
                "exactAddressAndTaxId": {field: sum(i["exactOther"][field] for i in group)
                                         for field in ("address", "taxId")}}

    skew = [item for item in items if item["skew"]]
    other = [item for item in items if not item["skew"]]
    triggered = [item for item in items if item["triggered"]]
    result = {"all": summarise(items), "skew": summarise(skew), "other": summarise(other)}
    reasons = {name: sum(item["reason"] == name for item in items) for name in ("error", "stillSkewed", "emptyName")}
    overall, rest = result["all"], result["other"]
    criteria = {
        "skewReferenceFullyCovered": result["skew"]["after"]["coverageFull"] == len(skew),
        "noPreviouslyExactNameLost": overall["previouslyExactLost"] == 0,
        "nameExactAbove54": overall["after"]["exact"] > 54,
        "similarityNotBelow97_2": overall["after"]["similarity"] >= 97.2,
        "blankAtMost1": overall["after"]["blank"] <= 1,
        "otherImagesUnchanged": all(count == len(other) for count in rest["unchanged"].values()),
        "addressAndTaxIdUnchanged": all(overall["unchanged"][f] == len(items) for f in ("address", "taxId")),
    }
    return {
        "synthetic": True, "split": "development", "seed": metadata["seed"], "images": len(items),
        "stage": "experiment only; the application is unchanged",
        "baselineControl": diagnosis["control"], "results": result, "criteria": criteria,
        "criteriaMet": all(criteria.values()),
        "counts": {"triggered": len(triggered), "rotations": len(triggered), "extraReadingPasses": len(triggered),
                   "candidateUsed": sum(i["usedCandidate"] for i in items), "fallback": reasons,
                   "rotatedPassKind": {kind: sum(i["rows"] is not None and i["rows"][1] == kind for i in triggered)
                                       for kind in ("row", "band")}},
        "rotatedPassAddressNotUsed": {"images": len(triggered), "exact": sum(bool(i["trialAddress"]) for i in triggered),
                                      "baselineExactOnSameImages": sum(i["exactOther"]["address"] for i in triggered)},
        "msPerImage": {"baseline": timing([i["baselineMs"] for i in items]),
                       "proposed": timing([i["baselineMs"] + i["extraMs"] for i in items]),
                       "extraOnTriggered": timing([i["extraMs"] for i in triggered])},
        "checks": {"rotatedMatrixPixelCorrelation": spread(alignment)},
        "config": {key: config[key] for key in ("limitRadians", "rotationsPerImage", "sign", "angleSource", "result",
                                                "harnessSha256", "instrumented", "calibration")},
        "sourceSha256": diagnosis["sourceSha256"], "edge": record["edge"],
    }


def main(argv):
    try:
        command, work, layouts = argv[0], Path(argv[1]).resolve(), Path(argv[2]).resolve()
        if command == "check" and len(argv) == 3:
            check(work, layouts)
            print("Controls passed.")
        elif command == "score" and len(argv) in (4, 5):
            text = json.dumps(score(work, layouts, Path(argv[3]).resolve()), indent=2) + "\n"
            if len(argv) == 5:
                Path(argv[4]).write_text(text, encoding="utf-8", newline="\n")
            print(text)
        else:
            raise ValueError
    except Exception:
        raise SystemExit("error: The deskew check or scoring failed. Check the verified inputs.") from None


if __name__ == "__main__":
    main(sys.argv[1:])
