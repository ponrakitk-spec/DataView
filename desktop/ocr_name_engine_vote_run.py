"""Execution lock, single run and three-way score for the preregistered engine-vote measurement.

python -m desktop.ocr_name_engine_vote_run prepare DATASET PARENT EXEC   (EXEC must not exist)
python -m desktop.ocr_name_engine_vote_run verify  DATASET PARENT EXEC
python -m desktop.ocr_name_engine_vote_run run     DATASET PARENT EXEC   (once; starts browser and models)
python -m desktop.ocr_name_engine_vote_run score   DATASET PARENT EXEC [REPORT.json]

PARENT is the preregistration folder and stays unchanged. Run with .venv-desktop. Console output is
aggregate only; stage logs stay in EXEC/logs.
"""
import ctypes
import json
import os
from pathlib import Path
import platform
import shutil
import statistics
import subprocess
import sys

from desktop import ocr_name_engine_vote_lock as parent_lock
from desktop.ocr_engine_compare import digest, write_new
from desktop.ocr_name_auto_trial import apply_name_candidate, load_capture, timing

REPOSITORY = Path(__file__).resolve().parents[1]
CODE = ("desktop/ocr_name_engine_vote_run.py", "desktop/ocr-name-engine-vote-run.mjs")
PADDLE_PYTHON = "build/ocr-engine-comparison/vp/Scripts/python.exe"
MODELS = "build/ocr-engine-comparison/models-paddle"
COHORT = 72
FIELDS = ("name", "address", "taxId")
# UI assets and the packages they are copied from when the observer UI is built.
ASSET_SOURCES = {
    "opencv.js": "@techstark/opencv-js/dist/opencv.js", "worker.min.js": "tesseract.js/dist/worker.min.js",
    **{name: f"tesseract.js-core/{name}" for name in (
        "tesseract-core-lstm.wasm.js", "tesseract-core-simd-lstm.wasm.js",
        "tesseract-core-relaxedsimd-lstm.wasm.js")},
    **{f"{language}.traineddata.gz": f"@tesseract.js-data/{language}/4.0.0_best_int/{language}.traineddata.gz"
       for language in ("tha", "eng")},
}
ARTIFACTS = ("work/plan.json", "work/capture.json", "work/crops.json", "config.json", "segments.json",
             "decisions.json", "votes.json", "execution-lock.json")


def edge_version():
    """File version of the installed Microsoft Edge, read without starting it."""
    for root in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        path = Path(os.environ.get(root, "")) / "Microsoft/Edge/Application/msedge.exe"
        if not path.is_file():
            continue
        api = ctypes.windll.version
        size = api.GetFileVersionInfoSizeW(str(path), None)
        data = ctypes.create_string_buffer(size)
        pointer, length = ctypes.c_void_p(), ctypes.c_uint()
        if not size or not api.GetFileVersionInfoW(str(path), 0, size, data) or not api.VerQueryValueW(
                data, "\\", ctypes.byref(pointer), ctypes.byref(length)):
            break
        info = ctypes.cast(pointer, ctypes.POINTER(ctypes.c_uint32))
        high, low = info[2], info[3]  # VS_FIXEDFILEINFO file version words.
        return f"{high >> 16}.{high & 0xFFFF}.{low >> 16}.{low & 0xFFFF}"
    raise ValueError("Microsoft Edge version cannot be read")


def tool_version(command):
    done = subprocess.run([*command, "--version"], capture_output=True, encoding="utf-8")
    if done.returncode:
        raise ValueError("A required runtime is not available")
    return done.stdout.strip()


def runtime():
    node = shutil.which("node")
    if not node or tool_version([node]) != "v24.11.0":
        raise ValueError("Node 24.11.0 must be first on PATH")
    return {"edge": edge_version(), "node": tool_version([node]), "pythonDesktop": platform.python_version(),
            "pythonPaddle": tool_version([str(REPOSITORY / PADDLE_PYTHON)])}


def check_dataset(dataset, parent):
    """Refuse any other folder before a file in it is opened."""
    locked = json.loads((parent / "lock.json").read_text(encoding="utf-8"))
    if Path(dataset).resolve() != (REPOSITORY / locked["dataset"]["folder"]).resolve():
        raise ValueError("This is not the preregistered dataset")
    return locked


def build_execution(parent, execution):
    locked = json.loads((parent / "lock.json").read_text(encoding="utf-8"))
    plan = digest((execution / "work/plan.json").read_bytes())
    if plan != locked["cohort"]["planSha256"]:
        raise ValueError("The execution plan differs from the preregistered plan")
    assets = {}
    for name, source in ASSET_SOURCES.items():
        served = digest((REPOSITORY / "desktop/ui-dist/ocr" / name).read_bytes())
        if served != digest((REPOSITORY / "desktop/node_modules" / source).read_bytes()):
            raise ValueError("A built OCR asset differs from its package")
        assets[name] = served
    return {
        "parentLockSha256": digest((parent / "lock.json").read_bytes()),
        "planSha256": plan,
        "datasetManifestSha256": locked["dataset"]["manifestSha256"],
        "codeSha256LfNormalized": {name: parent_lock.source_hash(name) for name in (*CODE, *parent_lock.SOURCES)},
        "paddle": locked["paddle"], "assetSha256": assets,
        "packageLockSha256LfNormalized": {name: parent_lock.source_hash(name)
                                          for name in ("desktop/package-lock.json", "web/package-lock.json")},
        "versions": locked["versions"], "runtime": runtime(), "runs": 1,
    }


def prepare(dataset, parent, execution):
    if execution.exists():
        raise ValueError("The execution folder already exists")
    check_dataset(dataset, parent)
    parent_lock.verify(Path(dataset), parent)
    (execution / "work").mkdir(parents=True)
    (execution / "work/plan.json").write_bytes((parent / "work/plan.json").read_bytes())
    write_new(execution / "execution-lock.json", build_execution(parent, execution))
    return digest((execution / "execution-lock.json").read_bytes())


def verify(dataset, parent, execution):
    check_dataset(dataset, parent)
    parent_lock.verify(Path(dataset), parent)
    locked = json.loads((execution / "execution-lock.json").read_text(encoding="utf-8"))
    if build_execution(parent, execution) != locked:
        raise ValueError("Code, runtime or assets changed after the execution lock")
    return locked


def stage(label, command, logs):
    """Run one external step. Its output goes to a log, never to the console."""
    environment = {**os.environ, "HF_HUB_OFFLINE": "1", "PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK": "True",
                   "HF_HOME": str(REPOSITORY / "build/ocr-engine-comparison/hf")}
    done = subprocess.run(command, cwd=REPOSITORY, env=environment, capture_output=True)
    (logs / f"{label}.log").write_bytes(done.stdout + done.stderr)
    if done.returncode:
        raise ValueError(f"The {label} stage failed")


def run(dataset, parent, execution):
    locked = verify(dataset, parent, execution)  # Before any browser, model or output.
    produced = [execution / name for name in ("run-started.json", "run.json", "config.json", "segments.json",
                                              "decisions.json", "votes.json", "work/capture.json", "work/crops")]
    if any(path.exists() for path in produced):
        raise ValueError("This execution was already started. A measurement runs once")
    write_new(execution / "run-started.json", {"runs": 1})
    logs = execution / "logs"
    logs.mkdir()
    work, models = execution / "work", REPOSITORY / MODELS
    node, config, segments = shutil.which("node"), execution / "config.json", execution / "segments.json"
    decisions, votes = execution / "decisions.json", execution / "votes.json"
    desktop_python, paddle_python = sys.executable, str(REPOSITORY / PADDLE_PYTHON)
    value = ["-B", "-X", "utf8", "-m", "desktop.ocr_name_value_trial"]

    stage("capture", [node, "desktop/ocr-name-auto-trial.mjs", "capture", str(work)], logs)
    if json.loads((work / "capture.json").read_text(encoding="utf-8"))["edge"] != locked["runtime"]["edge"]:
        raise ValueError("The browser that scanned is not the locked Edge version")
    verify(dataset, parent, execution)
    stage("paddle-lock", [desktop_python, *value, "lock", str(work), str(models), str(config)], logs)
    stage("paddle-read", [paddle_python, *value, "read", str(work), str(models), str(config), str(segments)], logs)
    verify(dataset, parent, execution)
    stage("decisions", [node, "desktop/ocr-name-value-trial.mjs", str(work), str(segments), str(decisions)], logs)
    stage("votes", [node, "desktop/ocr-name-engine-vote-run.mjs", "votes", str(work), str(segments),
                    str(decisions), str(votes)], logs)
    verify(dataset, parent, execution)
    write_new(execution / "run.json", {name: digest((execution / name).read_bytes()) for name in ARTIFACTS})


def valid_record(record):
    """The structure and types aggregate() reads, checked before any of it is used."""
    expected, baseline = record.get("expected"), record.get("baseline")
    if not isinstance(expected, dict) or not isinstance(baseline, dict):
        return False
    fields, review = baseline.get("fields"), baseline.get("review")
    return (isinstance(fields, dict) and isinstance(review, list) and all(isinstance(item, str) for item in review)
            and all(isinstance(fields.get(name), str) for name in FIELDS)
            and all(isinstance(expected.get(name), str) and expected[name] for name in FIELDS)
            and all(isinstance(record.get(key), str) for key in ("profileName", "engineName"))
            and (record.get("error") is None or isinstance(record["error"], str)))


def aggregate(records):
    """Pure three-way comparison of 72 records:
    {"id", "baseline": {"fields": {name,address,taxId}, "review": [...]}, "expected": {name,address,taxId},
     "profileName": str, "engineName": str, "error": str | None}
    """
    from desktop.ocr_benchmark import canonical, similarity

    ids = [record.get("id") if isinstance(record, dict) else None for record in records]
    if len(records) != COHORT or not all(isinstance(i, str) and i for i in ids) or len(set(ids)) != COHORT:
        raise ValueError("Scoring needs 72 complete and unique records")
    if not all(valid_record(record) for record in records):
        raise ValueError("A record has missing or invalid values")
    scans = {
        "app": [record["baseline"] for record in records],
        "profileVote": [apply_name_candidate(r["baseline"], r["profileName"]) for r in records],
        "engineVote": [apply_name_candidate(r["baseline"], r["engineName"]) for r in records],
    }
    exact, summary = {}, {}
    for label, chosen in scans.items():
        names = [canonical(scan["fields"]["name"]) for scan in chosen]
        targets = [canonical(r["expected"]["name"]) for r in records]
        exact[label] = [name == target for name, target in zip(names, targets)]
        summary[label] = {
            "exact": sum(exact[label]), "blank": sum(not name for name in names),
            "similarity": statistics.fmean(similarity(n, t) for n, t in zip(names, targets)),
            "needsReview": sum("name" in scan["review"] for scan in chosen),
            "addressAndTaxIdUnchanged": sum(all(scan["fields"][f] == r["baseline"]["fields"][f]
                                                for f in ("address", "taxId")) for scan, r in zip(chosen, records)),
        }

    def change(new, old):
        pairs = list(zip(exact[new], exact[old]))
        return {"gained": sum(n and not o for n, o in pairs), "previouslyExactLost": sum(o and not n for n, o in pairs),
                "keptExact": sum(n and o for n, o in pairs)}

    engine, profile, app = summary["engineVote"], summary["profileVote"], summary["app"]
    against_app, against_profile = change("engineVote", "app"), change("engineVote", "profileVote")
    criteria = {
        "exactNamesAboveProfileVote": engine["exact"] > profile["exact"],
        "noPreviouslyExactNameLost": against_app["previouslyExactLost"] == 0
        and against_profile["previouslyExactLost"] == 0,
        "similarityNotBelowBoth": engine["similarity"] >= app["similarity"]
        and engine["similarity"] >= profile["similarity"],
        "blankNotAboveBoth": engine["blank"] <= app["blank"] and engine["blank"] <= profile["blank"],
        "addressAndTaxIdUnchanged": engine["addressAndTaxIdUnchanged"] == COHORT,
        "everyNameNeedsReview": engine["needsReview"] == COHORT,
    }
    for values in summary.values():  # Criteria compare unrounded values; the report shows percent.
        values["similarity"] = round(100 * values["similarity"], 1)
    errors = {}
    for record in records:
        if record.get("error"):
            errors[record["error"]] = errors.get(record["error"], 0) + 1
    return {"images": COHORT, "names": summary,
            "engineVoteAgainstApp": against_app, "engineVoteAgainstProfileVote": against_profile,
            "profileVoteAgainstApp": change("profileVote", "app"),
            "fallbackReasons": dict(sorted(errors.items())), "criteria": criteria,
            "criteriaMet": all(criteria.values())}


def load_run(parent, execution):
    """Bind capture, crop ledger, segments, decisions and votes to the execution lock, complete and in order."""
    record = json.loads((execution / "run.json").read_text(encoding="utf-8"))
    if set(record) != set(ARTIFACTS) or any(digest((execution / name).read_bytes()) != record[name]
                                            for name in ARTIFACTS):
        raise ValueError("A saved result changed after the run")
    read = lambda name: json.loads((execution / name).read_text(encoding="utf-8"))
    ids = json.loads((parent / "lock.json").read_text(encoding="utf-8"))["cohort"]["ids"]
    work = execution / "work"
    capture = load_capture(work, [{"id": key} for key in ids])  # Plan, ledger, crops and order.
    segments, decisions, votes = read("segments.json"), read("decisions.json"), read("votes.json")
    if (segments["configSha256"] != record["config.json"]
            or decisions["segmentsSha256"] != record["segments.json"]
            or votes["decisionsSha256"] != record["decisions.json"]
            or any([row["id"] for row in rows] != ids
                   for rows in (segments["rows"], decisions["decisions"], votes["rows"]))
            or capture["edge"] != read("execution-lock.json")["runtime"]["edge"]):
        raise ValueError("The saved results do not belong together")
    return capture, segments, votes


def replay_check(execution):
    done = subprocess.run(
        [shutil.which("node"), "desktop/ocr-name-engine-vote-run.mjs", "check", str(execution / "work"),
         *(str(execution / name) for name in ("segments.json", "decisions.json", "votes.json"))],
        cwd=REPOSITORY, capture_output=True)
    if done.returncode:
        raise ValueError("The production replay does not reproduce the saved votes")


def score(dataset, parent, execution):
    locked = verify(dataset, parent, execution)  # Also refuses a foreign answer folder first.
    capture, segments, votes = load_run(parent, execution)
    replay_check(execution)
    cases = {case["id"]: case for case in json.loads((Path(dataset) / "cases.json").read_text(encoding="utf-8"))}
    records = [{"id": row["id"], "baseline": row["scan"], "expected": cases[row["id"]]["cardExpected"],
                "profileName": vote["profileVote"], "engineName": vote["engineVote"], "error": vote["error"]}
               for row, vote in zip(capture["rows"], votes["rows"])]
    return {"synthetic": True, "split": "development", "corpusId": "fresh-v3",
            "stage": "experiment only; the application is unchanged",
            **aggregate(records),
            "msPerImage": {"appBaseline": timing([row["ms"] for row in capture["rows"]]),
                           "paddleDetectAndRead": timing([row["ms"] for row in segments["rows"]])},
            "coldInitMs": segments["coldInitMs"], "peakWorkingSetBytesPaddle": segments["peakWorkingSetBytes"],
            "executionLockSha256": digest((execution / "execution-lock.json").read_bytes()),
            "parentLockSha256": locked["parentLockSha256"], "runtime": locked["runtime"]}


def main(argv):
    try:
        command, paths = argv[0], [Path(value).resolve() for value in argv[1:]]
        if command in ("prepare", "verify", "run") and len(paths) == 3:
            value = {"prepare": prepare, "verify": verify, "run": run}[command](*paths)
            print(f"{command} ok" + (f"; execution-lock.json sha256 {value}" if command == "prepare" else ""))
        elif command == "score" and len(paths) in (3, 4):
            text = json.dumps(score(*paths[:3]), indent=2) + "\n"
            if len(paths) == 4:
                with open(paths[3], "x", encoding="utf-8", newline="\n") as output:
                    output.write(text)
            print(text)
        else:
            raise ValueError("Expected: prepare|verify|run|score DATASET PARENT EXEC [REPORT]")
    except Exception as error:
        raise SystemExit(f"error: {error if type(error) is ValueError else 'The step failed'}") from None


if __name__ == "__main__":
    main(sys.argv[1:])
