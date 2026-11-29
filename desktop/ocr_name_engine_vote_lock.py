"""Preregister the engine-vote-v1 trial on the fresh-v3 development split. Nothing is read by OCR.

python -m desktop.ocr_name_engine_vote_lock prepare DATASET OUTPUT   (OUTPUT must not exist)
python -m desktop.ocr_name_engine_vote_lock verify  DATASET OUTPUT

"prepare" makes the reader plan in a separate process (IDs, paths and image hashes only) and writes
OUTPUT/lock.json. No model, browser or download is started. Answers and boxes are hashed, not copied.
"""
from importlib.metadata import distributions
import json
from pathlib import Path
import subprocess
import sys

from desktop.ocr_engine_compare import digest, write_new
from desktop.ocr_name_auto_trial import verify_plan

REPOSITORY = Path(__file__).resolve().parents[1]
CORPUS, SEED, COHORT = "fresh-v3", 20261130, 72
ACCEPTED = "docs/reports/ocr-synthetic-balanced-dataset.json"
MODELS = "build/ocr-engine-comparison/models-paddle/official_models"
ENVIRONMENT = "build/ocr-engine-comparison/vp/Lib/site-packages"
SOURCES = (
    "desktop/ocr-name-engine-vote.mjs", "desktop/ocr-name-value-trial.mjs", "web/src/lib/withholding-ocr.ts",
    "desktop/src/card-text.ts", "desktop/src/card-ocr.ts", "desktop/src/card-frame.ts", "desktop/src/main.tsx",
    "desktop/vite.config.mjs", "desktop/ocr-name-auto-trial.mjs", "desktop/ocr_name_auto_trial.py",
    "desktop/ocr_name_value_trial.py", "desktop/ocr_engine_compare.py", "desktop/ocr_benchmark.py",
    "desktop/ocr_name_engine_vote_lock.py")
ASSETS = ("tha.traineddata.gz", "eng.traineddata.gz", "opencv.js", "worker.min.js", "tesseract-core-lstm.wasm.js",
          "tesseract-core-simd-lstm.wasm.js", "tesseract-core-relaxedsimd-lstm.wasm.js")

RULE = {
    "id": "engine-vote-v1",
    "inputs": "baseline app attempts (tesseract) and the parsed PaddleOCR candidate or null",
    "engineOf": "by argument source: baseline=tesseract, candidate=paddle",
    "sameText": "withoutCardTitle, then NFC without JavaScript whitespace; no NFKC",
    "score": "confidence + 10 * distinct engines with the same text (max 2) + 30 * profileScore({}, profile, name)",
    "ties": "attempt order, candidate last",
    "fallback": "no candidate or empty after title: combineCardAttempts(baseline, {}).fields.name",
    "candidateConfidence": "finite 0..100, otherwise rejected",
    "calibration": "none; the engines' confidences are not assumed comparable",
}
MEASUREMENT = {
    "split": "development", "images": COHORT, "runs": 1,
    "compare": ["baseline app", "current profile vote with the Paddle candidate", "engine-vote-v1 with the same candidate"],
    "shared": "both rules receive the same attempts and the same candidate; Paddle parameters unchanged; no deskew",
    "criteria": {
        "exactNames": "engine vote is greater than the current profile vote",
        "previouslyExactLost": "0 against the baseline app and 0 against the current profile vote",
        "similarity": "not below either comparison",
        "blank": "not above either comparison",
        "addressAndTaxId": "every record keeps the baseline values",
        "review": "name needs review on all 72",
        "denominator": "all 72, errors included",
    },
    "onFailure": "stop and report; no tuning on this dataset",
    "notAClaim": "development results alone do not meet the step 3 target or release readiness; "
                 "figures from the first corpus are not a base for this one",
}


def source_hash(name):
    return digest((REPOSITORY / name).read_bytes().replace(b"\r\n", b"\n"))


def versions():
    wanted = {"paddleocr", "paddlepaddle", "paddlex", "numpy", "pillow"}
    found = {d.metadata["Name"].lower(): d.version for d in distributions(path=[str(REPOSITORY / ENVIRONMENT)])
             if d.metadata["Name"].lower() in wanted}
    package = lambda name: json.loads((REPOSITORY / name / "package.json").read_text(encoding="utf-8"))["version"]
    return {**dict(sorted(found.items())), "tesseract.js": package("desktop/node_modules/tesseract.js"),
            "tesseract.js-core": package("desktop/node_modules/tesseract.js-core"),
            "vite": package("desktop/node_modules/vite"), "playwright-core": package("web/node_modules/playwright-core"),
            "node": "24.11.0 required"}


def build_lock(dataset, work):
    """Everything the later measurement must match. Raises ValueError for any unexpected input."""
    dataset = Path(dataset).resolve()
    metadata = json.loads((dataset / "dataset.json").read_text(encoding="utf-8"))
    accepted = json.loads((REPOSITORY / ACCEPTED).read_text(encoding="utf-8"))
    plan = json.loads((work / "plan.json").read_text(encoding="utf-8"))
    cases = json.loads((dataset / "cases.json").read_text(encoding="utf-8"))
    verify_plan((work / "plan.json").read_text(encoding="utf-8"))  # Rechecks development image hashes.
    ids = [entry["id"] for entry in plan["entries"]]
    portable = json.dumps([{**case, "name": Path(case["name"]).name} for case in cases], ensure_ascii=False,
                          sort_keys=True).encode("utf-8")
    development = [case["id"] for case in cases if case["split"] == "development"]
    if (metadata.get("synthetic") is not True or metadata.get("corpusId") != CORPUS or metadata.get("seed") != SEED
            or digest(portable) != accepted["sha256"]["casesWithoutDirectories"]
            or any(metadata.get(key) != accepted[key] for key in ("corpusSha256", "splitPolicySha256"))
            or any(digest((dataset / name).read_bytes()) != accepted["sha256"][name]
                   for name in ("boxes.json", "dataset.json"))
            or Path(plan["dataset"]).resolve() != dataset or ids != development
            or len(ids) != COHORT or len(set(ids)) != COHORT):
        raise ValueError("The dataset is not the accepted fresh-v3 development set")
    models = {f"{path.parent.name}/{path.name}": digest(path.read_bytes())
              for model in ("PP-OCRv5_mobile_det", "th_PP-OCRv5_mobile_rec")
              for path in sorted((REPOSITORY / MODELS / model).iterdir())
              if path.suffix in (".json", ".yml", ".pdiparams")}
    return {
        "rule": RULE, "measurement": MEASUREMENT,
        "dataset": {
            "folder": dataset.relative_to(REPOSITORY).as_posix(), "corpusId": CORPUS, "seed": SEED,
            "corpusSha256": metadata["corpusSha256"], "splitPolicySha256": metadata["splitPolicySha256"],
            "renderer": metadata["renderer"],
            "manifestSha256": {name: digest((dataset / name).read_bytes())
                               for name in ("cases.json", "boxes.json", "dataset.json")},
        },
        "cohort": {"planSha256": digest((work / "plan.json").read_bytes()), "ids": ids,
                   "imageHashesSha256": digest("".join(e["imageSha256"] for e in plan["entries"]).encode())},
        "paddle": {"detector": "PP-OCRv5_mobile_det", "recognizer": "th_PP-OCRv5_mobile_rec", "device": "cpu",
                   "cpuThreads": 4, "oneDnn": False, "otherParameters": "defaults", "modelSha256": models},
        "sourceSha256LfNormalized": {name: source_hash(name) for name in SOURCES},
        "assetSha256": {name: digest((REPOSITORY / "desktop/ui-dist/ocr" / name).read_bytes()) for name in ASSETS},
        "versions": versions(),
        "notYetBound": "the measurement runner and scorer do not exist; they must not change anything above",
    }


def prepare(dataset, output):
    if output.exists():
        raise ValueError("The lock folder already exists. Locks are never overwritten")
    planned = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", "-m", "desktop.ocr_name_auto_trial", "plan",
         str(Path(dataset).resolve()), str(output / "work")], cwd=REPOSITORY, capture_output=True)
    if planned.returncode:
        raise ValueError("The reader plan could not be verified")
    write_new(output / "lock.json", build_lock(dataset, output / "work"))
    return digest((output / "lock.json").read_bytes())


def verify(dataset, output):
    locked = json.loads((output / "lock.json").read_text(encoding="utf-8"))
    if build_lock(dataset, output / "work") != locked:
        raise ValueError("The inputs or code changed after the lock")
    return digest((output / "lock.json").read_bytes())


def main(argv):
    try:
        if len(argv) != 3 or argv[0] not in ("prepare", "verify"):
            raise ValueError("Expected: prepare|verify DATASET OUTPUT")
        value = {"prepare": prepare, "verify": verify}[argv[0]](Path(argv[1]), Path(argv[2]).resolve())
        print(f"{argv[0]} ok; lock.json sha256 {value}")
    except Exception as error:
        raise SystemExit(f"error: {error if type(error) is ValueError else 'The lock step failed'}") from None


if __name__ == "__main__":
    main(sys.argv[1:])
