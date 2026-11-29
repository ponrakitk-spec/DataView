"""Offline analysis of wrong names from saved synthetic development results.

python -m desktop.ocr_name_error_analysis DATASET WORK DESKEW_RUN DETAILS.json REPORT.json

Reads JSON and TypeScript source only: no image or crop is opened, no OCR, browser or model runs.
Image bytes are therefore not revalidated here. Needs Node on PATH for the production replay.
"""
from collections import Counter
import json
from pathlib import Path
import subprocess
import sys
import unicodedata

from desktop.ocr_benchmark import canonical, similarity
from desktop.ocr_engine_compare import digest

REPOSITORY = Path(__file__).resolve().parents[1]
PARSER = REPOSITORY / "web/src/lib/withholding-ocr.ts"
WHOLE_PHOTO = ("original", "contrast", "right", "left", "upsideDown")
NEAR = 2  # "Near" means one or two code point edits from the expected name.

# Replays the unchanged combineCardAttempts with empty statistics.
REPLAY = r"""
const { createRequire } = require("node:module");
const fs = require("node:fs");
const ts = createRequire(process.cwd() + "/web/package.json")("typescript");
const code = ts.transpileModule(fs.readFileSync("web/src/lib/withholding-ocr.ts", "utf8"),
  { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ES2022 } }).outputText;
(async () => {
  const parser = await import("data:text/javascript;base64," + Buffer.from(code).toString("base64"));
  const rows = JSON.parse(fs.readFileSync(0, "utf8"));
  process.stdout.write(JSON.stringify(rows.map(attempts => ({
    fields: parser.combineCardAttempts(attempts, {}).fields,
    names: attempts.map(item => parser.withoutCardTitle(item.fields.name)),
  }))));
})();
"""


def edits(actual, expected):
    """Levenshtein alignment from expected to actual: (kind, expected_char, actual_char)."""
    table = [[0] * (len(actual) + 1) for _ in range(len(expected) + 1)]
    for i in range(len(expected) + 1):
        table[i][0] = i
    for j in range(len(actual) + 1):
        table[0][j] = j
    for i in range(1, len(expected) + 1):
        for j in range(1, len(actual) + 1):
            table[i][j] = min(table[i - 1][j] + 1, table[i][j - 1] + 1,
                              table[i - 1][j - 1] + (expected[i - 1] != actual[j - 1]))
    i, j, found = len(expected), len(actual), []
    while i or j:
        if i and j and table[i][j] == table[i - 1][j - 1] + (expected[i - 1] != actual[j - 1]):
            if expected[i - 1] != actual[j - 1]:
                found.append(("replaced", expected[i - 1], actual[j - 1]))
            i, j = i - 1, j - 1
        elif i and table[i][j] == table[i - 1][j] + 1:
            found.append(("missing", expected[i - 1], ""))
            i -= 1
        else:
            found.append(("extra", "", actual[j - 1]))
            j -= 1
    return found[::-1]


def clusters(text):
    """A base character with its following combining marks."""
    groups = []
    for letter in text:
        if groups and unicodedata.category(letter) == "Mn":
            groups[-1] += letter
        else:
            groups.append(letter)
    return groups


def kind_of(letter):
    code = ord(letter)
    if 0x0E48 <= code <= 0x0E4B:
        return "tone mark"
    if code == 0x0E31 or 0x0E34 <= code <= 0x0E3A or code in (0x0E47, 0x0E4D):
        return "above or below vowel mark"
    if code in (0x0E4C, 0x0E4E):
        return "other combining mark"
    if 0x0E01 <= code <= 0x0E2E:
        return "consonant"
    if code in (0x0E30, 0x0E32, 0x0E33) or 0x0E40 <= code <= 0x0E46:
        return "spacing vowel or sign"
    return "other"


def label(letter):
    return f"U+{ord(letter):04X}" if letter else "none"


def replay(attempt_lists):
    done = subprocess.run(["node", "-e", REPLAY], cwd=REPOSITORY, input=json.dumps(attempt_lists).encode("utf-8"),
                          capture_output=True, check=True)
    return json.loads(done.stdout.decode("utf-8"))


def analyse(dataset, work, deskew):
    inputs = {name: work / name for name in ("plan.json", "capture.json", "crops.json")}
    inputs.update({name: dataset / name for name in ("cases.json", "dataset.json")})
    inputs.update({"deskew trial.json": deskew / "trial.json", "deskew config.json": deskew / "config.json"})
    raw = {name: path.read_bytes() for name, path in inputs.items()}
    data = {name: json.loads(value.decode("utf-8")) for name, value in raw.items()}
    plan, capture, ledger = data["plan.json"], data["capture.json"], data["crops.json"]
    trial = data["deskew trial.json"]
    if (data["dataset.json"].get("synthetic") is not True or capture.get("synthetic") is not True
            or ledger["planSha256"] != digest(raw["plan.json"]) or ledger["captureSha256"] != digest(raw["capture.json"])
            or any(plan["sources"][name] != digest(raw[name]) for name in ("cases.json", "dataset.json"))
            or trial["configSha256"] != digest(raw["deskew config.json"])
            or data["deskew config.json"]["planSha256"] != digest(raw["plan.json"])
            or capture["sourceSha256"]["web/src/lib/withholding-ocr.ts"] != digest(PARSER.read_bytes())):
        raise ValueError("The saved results do not belong together")
    cases = {case["id"]: case for case in data["cases.json"]}
    rows = capture["rows"]
    ids = [entry["id"] for entry in plan["entries"]]
    if ([row["id"] for row in rows] != ids or [row["id"] for row in trial["rows"]] != ids
            or any(cases[key]["split"] != "development" or cases[key]["synthetic"] is not True for key in ids)):
        raise ValueError("Only the planned synthetic development records are accepted")

    replayed = replay([row["scan"]["attempts"] for row in rows])
    matches = sum(result["fields"] == row["scan"]["fields"] for result, row in zip(replayed, rows))
    if matches != len(rows):
        raise ValueError("The replay does not reproduce the saved results; selection cannot be explained")

    records, formula_matches = [], 0
    for row, result, deskewed in zip(rows, replayed, trial["rows"]):
        case = cases[row["id"]]
        target = canonical(case["cardExpected"]["name"])
        winner = row["scan"]["fields"]["name"]
        compact = lambda value: "".join(unicodedata.normalize("NFC", value).split())
        attempts = [{"profile": item["profile"], "confidence": item["confidence"], "value": value}
                    for item, value in zip(row["scan"]["attempts"], result["names"])
                    if item.get("field") in (None, "name")]
        named = [item for item in attempts if item["value"]]
        for item in named:
            # The production name score with empty statistics, to attribute the winner to a pass.
            agreeing = len({other["profile"] for other in named if compact(other["value"]) == compact(item["value"])})
            item["score"] = item["confidence"] + 10 * agreeing + 30 * 0.5
        best = max(named, key=lambda item: item["score"]) if named else None
        formula_matches += (best["value"] if best else "") == winner
        for item in attempts:
            actual = canonical(item["value"])
            distance = len(edits(actual, target))
            item.update(exact=actual == target, blank=not actual, near=bool(actual) and 0 < distance <= NEAR)
        actual = canonical(winner)
        records.append({
            "id": row["id"], "variant": case["variant"], "template": case["templateId"],
            "exact": actual == target, "blank": not actual, "winnerProfile": best["profile"] if best else None,
            "winnerSupport": sorted({item["profile"] for item in named if compact(item["value"]) == compact(winner)}),
            "attempts": attempts, "edits": edits(actual, target) if actual else [],
            "clusters": (clusters(target), clusters(actual)), "similarity": similarity(actual, target),
            "deskewName": deskewed.get("trial", {}).get("name"), "target": target, "winner": winner,
        })
    if formula_matches != len(rows):
        raise ValueError("Winner attribution does not match the production result")
    return records, {name: digest(value) for name, value in raw.items()}, matches


def summarise(records, hashes, matches):
    wrong = [item for item in records if not item["exact"]]
    filled = [item for item in wrong if not item["blank"]]
    has_correct = [item for item in wrong if any(a["exact"] for a in item["attempts"])]
    count = lambda values: dict(sorted(Counter(values).items(), key=lambda pair: (-pair[1], str(pair[0]))))

    def profiles(group):
        table = {}
        for name in (*WHOLE_PHOTO, "nameLine"):
            found = [a for item in group for a in item["attempts"] if a["profile"] == name]
            table[name] = {"attempts": len(found), "empty": sum(a["blank"] for a in found),
                           "exact": sum(a["exact"] for a in found), "near": sum(a["near"] for a in found),
                           "otherWrong": sum(not (a["blank"] or a["exact"] or a["near"]) for a in found)}
        return table

    def sources(group):
        whole = lambda item: any(a["exact"] and a["profile"] in WHOLE_PHOTO for a in item["attempts"])
        line = lambda item: any(a["exact"] and a["profile"] == "nameLine" for a in item["attempts"])
        return {"wholePhotoAndNameLine": sum(whole(i) and line(i) for i in group),
                "wholePhotoOnly": sum(whole(i) and not line(i) for i in group),
                "nameLineOnly": sum(line(i) and not whole(i) for i in group),
                "neither": sum(not whole(i) and not line(i) for i in group)}

    operations = [edit for item in filled for edit in item["edits"]]
    cluster_errors = Counter()
    for item in filled:
        expected, actual = item["clusters"]
        for operation, before, after in edits(actual, expected):
            same_base = operation == "replaced" and before[0] == after[0]
            cluster_errors["same base, marks differ" if same_base else f"{operation} cluster"] += 1
    marks_only = sum(all(kind_of(e or a) in ("tone mark", "above or below vowel mark", "other combining mark")
                         for _, e, a in item["edits"]) for item in filled)

    # The earlier deskew experiment, from its saved candidate names.
    lost, gained = [], []
    for item in records:
        if item["deskewName"] is None or not item["deskewName"].strip():
            continue
        after = canonical(item["deskewName"]) == item["target"]
        if item["exact"] and not after:
            lost.append(item)
        if after and not item["exact"]:
            gained.append(item)

    return {
        "synthetic": True, "split": "development", "images": len(records),
        "stage": "offline analysis of saved results; nothing was read again and the application is unchanged",
        "control": {"productionReplayEqualsSaved": matches, "winnerAttributionEqualsSaved": len(records),
                    "total": len(records), "imageBytesRevalidated": False},
        "wrong": {"total": len(wrong), "blank": len(wrong) - len(filled), "nonBlank": len(filled),
                  "byVariant": count(item["variant"] for item in wrong),
                  "countsPerTemplate": sorted((sum(i["template"] == t for i in wrong)
                                               for t in {i["template"] for i in records}), reverse=True),
                  "winnerPass": count(str(item["winnerProfile"]) for item in wrong),
                  "winnerSupportedBy": count("+".join(item["winnerSupport"]) or "none" for item in wrong)},
        "selection": {"correctCandidateExistsButNotChosen": len(has_correct),
                      "noCandidateCorrect": len(wrong) - len(has_correct),
                      "profilesHoldingTheCorrectCandidate": count(
                          a["profile"] for item in has_correct for a in item["attempts"] if a["exact"])},
        "candidates": {"all72": profiles(records), "wrong18": profiles(wrong)},
        "correctSources": {"all72": sources(records), "wrong18": sources(wrong)},
        "characters": {
            "scope": "non-blank wrong names, NFKC without whitespace (sara am splits into U+0E4D U+0E32)",
            "names": len(filled), "codePointEditsPerName": count(len(item["edits"]) for item in filled),
            "operations": count(operation for operation, _, _ in operations),
            "operationByCharacterKind": count(f"{op} {kind_of(e or a)}" for op, e, a in operations),
            "pairsExpectedToRead": count(f"{label(e)} -> {label(a)}" for _, e, a in operations),
            "namesWithOnlyCombiningMarkErrors": marks_only, "graphemeClusterErrors": dict(cluster_errors)},
        "deskewFromSavedResults": {
            "lost": {"images": len(lost), "baselineWinnerPass": count(str(i["winnerProfile"]) for i in lost),
                     "baselineWinnerSupportedBy": count("+".join(i["winnerSupport"]) for i in lost),
                     "replacedBy": "name candidate of the rotated pass, which overrode the baseline"},
            "gained": {"images": len(gained), "baselineHadACorrectCandidate": sum(
                any(a["exact"] for a in i["attempts"]) for i in gained),
                "baselineWinnerPass": count(str(i["winnerProfile"]) for i in gained)}},
        "unknown": {
            "rawTextSaved": False,
            "emptyCandidates": sum(a["blank"] for item in records for a in item["attempts"]),
            "meaning": "whether an empty candidate was not read, or read and then rejected by a filter"},
        "inputSha256": hashes,
        "sourceSha256": {"web/src/lib/withholding-ocr.ts": digest(PARSER.read_bytes())},
    }


def main(argv):
    if len(argv) != 5:
        raise SystemExit("Expected DATASET WORK DESKEW_RUN DETAILS.json REPORT.json")
    dataset, work, deskew, details, report = (Path(value).resolve() for value in argv)
    try:
        records, hashes, matches = analyse(dataset, work, deskew)
        summary = summarise(records, hashes, matches)
        details.parent.mkdir(parents=True, exist_ok=True)
        with open(details, "x", encoding="utf-8") as output:  # Never overwrite an earlier audit.
            json.dump({"synthetic": True, "records": records}, output, ensure_ascii=False, indent=1)
        text = json.dumps(summary, indent=2) + "\n"
        report.write_text(text, encoding="utf-8", newline="\n")
        print(text)
    except Exception as error:
        raise SystemExit(f"error: {error if type(error) is ValueError else 'The analysis failed'}") from None


if __name__ == "__main__":
    main(sys.argv[1:])
